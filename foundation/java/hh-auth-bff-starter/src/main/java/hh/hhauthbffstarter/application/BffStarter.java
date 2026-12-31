package hh.hhauthbffstarter.application;

import hh.hhauthbffstarter.application.BffSession.InMemorySessionStore;
import hh.hhauthbffstarter.application.BffSession.RenewalDecision;
import hh.hhauthbffstarter.application.BffSession.SessionRenewalPort;
import hh.hhauthbffstarter.application.BffSession.SessionStore;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;

/**
 * P02 同源 BFF Starter：两个独立机密客户端（池 P / 池 Q）接入 H06 授权码与 H07 令牌/用户信息。
 * 实现登录事务（state/nonce/PKCE S256）、换码前强制匹配响应 iss、令牌验签校验 nonce/aud/iss/exp、
 * 同源服务端会话 Cookie、防 CSRF、退出与可信代理白名单；敏感令牌与 verifier 只存在于服务端瞬时内存。
 */
public final class BffStarter {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Set<String> WRITE_METHODS = Set.of("POST", "PUT", "PATCH", "DELETE");

    /** 单池机密客户端配置：回调路径固定，issuer 仅取服务端配置，绝不接受前端自报。 */
    public record PoolConfig(String poolId, String issuer, String clientId, String clientSecret, String callbackPath) {
    }

    public record Config(String publicOrigin, Map<String, PoolConfig> pools, Set<String> trustedProxies,
                         Set<String> allowedProxyHosts, Set<String> allowedOrigins, Set<String> allowedReturnPrefixes,
                         Duration sessionTtl, Duration transactionTtl) {
    }

    /** 简单 HTTP 响应（供前端同源路由或测试适配器映射）。 */
    public record Response(int status, Map<String, String> headers, String body) {
    }

    /**
     * P15 应用与用户池绑定的生产只读端口（R13）：登录发起与回调前确认当前池/客户端存在有效绑定；
     * 由集成装配的 P15 适配器实现，默认静态配置模式仅用于既有单测/参考场景。
     */
    public interface PoolBindingDirectory {
        boolean clientPoolBound(String poolId, String clientId);

        PoolBindingDirectory ALLOW_CONFIGURED = (poolId, clientId) -> true;
    }

    private static final class LoginTransaction {
        final String poolId;
        final String state;
        final String nonce;
        final String verifier;
        final String returnTo;
        final String redirectUri;
        final Instant createdAt;
        final Instant expiresAt;
        boolean consumed;

        LoginTransaction(String poolId, String state, String nonce, String verifier, String returnTo, String redirectUri,
                         Instant createdAt, Instant expiresAt) {
            this.poolId = poolId;
            this.state = state;
            this.nonce = nonce;
            this.verifier = verifier;
            this.returnTo = returnTo;
            this.redirectUri = redirectUri;
            this.createdAt = createdAt;
            this.expiresAt = expiresAt;
        }
    }

    private final Config config;
    private final OidcClient oidc;
    private final SessionStore sessions;
    private final SessionRenewalPort renewalPort;
    private final PoolBindingDirectory bindingDirectory;
    private final Map<String, LoginTransaction> transactions = new ConcurrentHashMap<>();
    /** 同一会话并发续期合并：同会话只允许一个在途上游续期，其余请求等待并复用结果。 */
    private final Map<String, CompletableFuture<RenewalDecision>> inflightRenewals = new ConcurrentHashMap<>();
    private final Map<String, OidcClient.Discovery> discoveries = new ConcurrentHashMap<>();
    private final List<String> logs = Collections.synchronizedList(new ArrayList<>());

    public BffStarter(Config config, OidcClient oidc) {
        this(config, oidc, new InMemorySessionStore(), SessionRenewalPort.KEEP);
    }

    public BffStarter(Config config, OidcClient oidc, SessionStore sessions, SessionRenewalPort renewalPort) {
        this(config, oidc, sessions, renewalPort, PoolBindingDirectory.ALLOW_CONFIGURED);
    }

    public BffStarter(Config config, OidcClient oidc, SessionStore sessions, SessionRenewalPort renewalPort,
                      PoolBindingDirectory bindingDirectory) {
        if (config == null || oidc == null || sessions == null || renewalPort == null || bindingDirectory == null) {
            throw new IllegalArgumentException("bff dependencies required");
        }
        this.config = config;
        this.oidc = oidc;
        this.sessions = sessions;
        this.renewalPort = renewalPort;
        this.bindingDirectory = bindingDirectory;
    }

    public Config config() {
        return config;
    }

    public SessionStore sessions() {
        return sessions;
    }

    /** 脱敏审计日志：仅记录池、主体与稳定原因码，绝不含令牌、授权码、verifier、客户端机密或 Cookie。 */
    public List<String> logs() {
        synchronized (logs) {
            return List.copyOf(logs);
        }
    }

    // ---------- 登录发起 ----------

    /** 发起登录：校验原始入口为允许的同源相对路径，生成 state/nonce/PKCE S256 并重定向至池发现文档中的授权端点。 */
    public Response beginLogin(String poolId, String returnTo, Instant now) {
        PoolConfig pool = config.pools().get(poolId);
        if (pool == null) {
            return error(400, "UNKNOWN_POOL", poolId);
        }
        // R13：生产装配经 P15 正式绑定判定该池/客户端是否有效；默认静态配置仅用于参考场景
        if (!bindingDirectory.clientPoolBound(poolId, pool.clientId())) {
            log("LOGIN_REJECT pool=" + poolId + " reason=POOL_BINDING_DENIED");
            return error(403, "POOL_BINDING_DENIED", poolId);
        }
        String target = returnTo == null || returnTo.isBlank() ? "/" : returnTo;
        if (!safeReturnPath(target)) {
            log("LOGIN_REJECT pool=" + poolId + " reason=INVALID_RETURN_TO");
            return error(400, "INVALID_RETURN_TO", poolId);
        }
        OidcClient.Discovery discovery;
        try {
            discovery = discovery(pool);
        } catch (OidcClient.OidcException failure) {
            log("LOGIN_REJECT pool=" + poolId + " reason=" + failure.reason());
            return error(502, "DISCOVERY_FAILED", poolId);
        }
        String state = randomToken(24);
        String nonce = randomToken(18);
        String verifier = randomToken(48);
        String challenge = base64Url(sha256(verifier));
        String redirectUri = publicOrigin().replaceAll("/+$", "") + pool.callbackPath();
        LoginTransaction txn = new LoginTransaction(poolId, state, nonce, verifier, target, redirectUri, now,
                now.plus(config.transactionTtl()));
        // 清理已过期的登录事务，避免放弃登录或重复发起导致事务表无限增长
        transactions.entrySet().removeIf(entry -> !now.isBefore(entry.getValue().expiresAt));
        transactions.put(state, txn);
        Map<String, String> params = new LinkedHashMap<>();
        params.put("response_type", "code");
        params.put("client_id", pool.clientId());
        params.put("redirect_uri", redirectUri);
        params.put("scope", "openid profile");
        params.put("state", state);
        params.put("nonce", nonce);
        params.put("code_challenge", challenge);
        params.put("code_challenge_method", "S256");
        String location = discovery.authorizationEndpoint() + "?" + encodeForm(params);
        log("LOGIN_BEGIN pool=" + poolId + " transaction=" + Integer.toHexString(state.hashCode()));
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Location", location);
        headers.put("Cache-Control", "no-store");
        headers.put("Pragma", "no-cache");
        return new Response(302, headers, "");
    }

    // ---------- 回调处理 ----------

    /**
     * 处理同源回调：按回调路径所属池与 state 绑定的事务核对池归属、一次性消费、换码前强制匹配响应 iss，
     * 再换码、验签 ID Token（iss/aud/nonce/exp/sub）并核对用户信息主体，成功后建立服务端会话并跳回原入口。
     */
    public Response callback(String callbackPoolId, Map<String, String> query, Instant now) {
        PoolConfig pool = config.pools().get(callbackPoolId);
        if (pool == null) {
            return error(400, "UNKNOWN_POOL", callbackPoolId);
        }
        if (!bindingDirectory.clientPoolBound(poolIdOf(pool, callbackPoolId), pool.clientId())) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=POOL_BINDING_DENIED");
            return error(403, "POOL_BINDING_DENIED", callbackPoolId);
        }
        Map<String, String> q = query == null ? Map.of() : query;
        // 拒绝前端自报池归属：回调参数中不允许出现池/issuer 覆盖字段
        if (q.containsKey("pool") || q.containsKey("pool_id") || q.containsKey("issuer")) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=POOL_CLAIM_REJECTED");
            return error(400, "POOL_CLAIM_REJECTED", callbackPoolId);
        }
        String state = q.get("state");
        if (state == null || state.isBlank()) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=STATE_MISMATCH");
            return error(400, "STATE_MISMATCH", callbackPoolId);
        }
        LoginTransaction txn = transactions.get(state);
        if (txn == null) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=STATE_MISMATCH");
            return error(400, "STATE_MISMATCH", callbackPoolId);
        }
        if (!txn.poolId.equals(callbackPoolId)) {
            // 双池回调混用：立即作废事务，换码前终止
            transactions.remove(state);
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=CROSS_POOL_CALLBACK");
            return error(400, "CROSS_POOL_CALLBACK", callbackPoolId);
        }
        synchronized (txn) {
            if (txn.consumed) {
                log("LOGIN_REJECT pool=" + callbackPoolId + " reason=STATE_REPLAY");
                return error(400, "STATE_REPLAY", callbackPoolId);
            }
            txn.consumed = true;
            transactions.remove(state);
        }
        if (now == null || !now.isBefore(txn.expiresAt)) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=TRANSACTION_EXPIRED");
            return error(400, "TRANSACTION_EXPIRED", callbackPoolId);
        }
        if (q.get("error") != null) {
            String reason = "access_denied".equals(q.get("error")) ? "ACCESS_DENIED" : "LOGIN_FAILED";
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=" + reason);
            return error(400, reason, callbackPoolId);
        }
        // 换码前强制匹配响应 iss（RFC 9207）：缺失、不匹配或非本池登记 issuer 一律在换码前终止
        String iss = q.get("iss");
        if (iss == null || iss.isBlank()) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=ISSUER_MISSING");
            return error(400, "ISSUER_MISSING", callbackPoolId);
        }
        if (!pool.issuer().equals(iss)) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=ISSUER_MISMATCH");
            return error(400, "ISSUER_MISMATCH", callbackPoolId);
        }
        String code = q.get("code");
        if (code == null || code.isBlank()) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=INVALID_CALLBACK");
            return error(400, "INVALID_CALLBACK", callbackPoolId);
        }
        OidcClient.Discovery discovery;
        try {
            discovery = discovery(pool);
        } catch (OidcClient.OidcException failure) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=" + failure.reason());
            return error(502, "DISCOVERY_FAILED", callbackPoolId);
        }
        OidcClient.TokenResponse tokens;
        try {
            tokens = oidc.exchangeCode(discovery, pool.clientId(), pool.clientSecret(), code, txn.redirectUri, txn.verifier);
        } catch (OidcClient.OidcException failure) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=" + failure.reason());
            return error(400, "TOKEN_EXCHANGE_FAILED", callbackPoolId);
        }
        Map<String, Object> claims;
        try {
            claims = oidc.verifyIdToken(tokens.idToken(), discovery, pool.clientId(), txn.nonce, now);
        } catch (OidcClient.OidcException failure) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=" + failure.reason());
            return error(400, "TOKEN_VERIFICATION_FAILED", callbackPoolId);
        }
        OidcClient.UserInfo info;
        try {
            info = oidc.userinfo(discovery, tokens.accessToken());
        } catch (OidcClient.OidcException failure) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=" + failure.reason());
            return error(502, "USERINFO_FAILED", callbackPoolId);
        }
        String subject = String.valueOf(claims.get("sub"));
        if (!subject.equals(info.sub())) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=USERINFO_SUBJECT_MISMATCH");
            return error(400, "USERINFO_SUBJECT_MISMATCH", callbackPoolId);
        }
        Instant authTime = claims.get("auth_time") instanceof Number n ? Instant.ofEpochSecond(n.longValue()) : now;
        String displayName = info.name().isBlank() ? info.preferredUsername() : info.name();
        BffSession session = BffSession.create(poolIdOf(pool, callbackPoolId), subject, displayName, authTime, now,
                config.sessionTtl());
        // R05：登录成功时把服务端凭据交给续期端口建立 H09 刷新族/共享会话；失败则不建立会话（失败关闭）
        try {
            renewalPort.issued(session, tokens.accessToken(), null, "openid profile", now);
        } catch (RuntimeException failure) {
            log("LOGIN_REJECT pool=" + callbackPoolId + " reason=CREDENTIAL_PROVISION_FAILED");
            return error(502, "CREDENTIAL_PROVISION_FAILED", callbackPoolId);
        }
        sessions.save(session);
        log("LOGIN_SUCCESS pool=" + callbackPoolId + " subject=" + subject);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Location", txn.returnTo);
        headers.put("Set-Cookie", cookie(session.sessionId(), config.sessionTtl()));
        headers.put("Cache-Control", "no-store");
        headers.put("Pragma", "no-cache");
        return new Response(302, headers, "");
    }

    private static String poolIdOf(PoolConfig pool, String callbackPoolId) {
        return pool.poolId() == null ? callbackPoolId : pool.poolId();
    }

    // ---------- 受限接口、会话、CSRF、退出与可信代理 ----------

    /**
     * 处理同源受限请求：校验可信代理头、服务端会话存活（含 H09 续期端口）、写请求同源 Origin 与 CSRF 令牌；
     * 提供 GET /bff/session、POST /bff/logout 与受保护资源。响应与会话均不含令牌。
     */
    public Response api(String cookieHeader, String method, String path, Map<String, String> headers,
                        String remoteAddr, Instant now) {
        Map<String, String> h = lowerHeaders(headers);
        String proxyError = proxyHeaderError(h, remoteAddr);
        if (proxyError != null) {
            log("REQUEST_REJECT reason=" + proxyError);
            return error(400, proxyError, "-");
        }
        String sid = sessionIdFromCookie(cookieHeader);
        if (sid == null) {
            return error(401, "UNAUTHENTICATED", "-");
        }
        BffSession session = sessions.find(sid).orElse(null);
        if (session == null) {
            return error(401, "SESSION_EXPIRED", "-");
        }
        if (session.expired(now)) {
            session.invalidate();
            sessions.remove(sid);
            log("SESSION_EXPIRED pool=" + session.poolId() + " subject=" + session.subject());
            return error(401, "SESSION_EXPIRED", session.poolId());
        }
        // R05：同一会话并发续期合并；暂时故障保留会话，授权失效才结束；迟到结果不覆盖新状态
        RenewalDecision decision = renewSession(session, now);
        if (decision.action() == RenewalDecision.Action.END || session.invalidated()) {
            session.invalidate();
            sessions.remove(sid);
            log("SESSION_RENEWAL_END pool=" + session.poolId() + " subject=" + session.subject()
                    + " reason=" + safeReason(decision.reason()));
            return error(401, "SESSION_EXPIRED", session.poolId());
        }
        if (session.expired(now)) {
            session.invalidate();
            sessions.remove(sid);
            log("SESSION_EXPIRED pool=" + session.poolId() + " subject=" + session.subject());
            return error(401, "SESSION_EXPIRED", session.poolId());
        }
        String upperMethod = method == null ? "GET" : method.toUpperCase(Locale.ROOT);
        if (WRITE_METHODS.contains(upperMethod)) {
            String origin = h.get("origin");
            if (origin == null || !config.allowedOrigins().contains(origin)) {
                log("REQUEST_REJECT pool=" + session.poolId() + " reason=ORIGIN_NOT_ALLOWED");
                return error(403, "ORIGIN_NOT_ALLOWED", session.poolId());
            }
            if (!session.csrfMatches(h.get("x-hh-csrf"))) {
                log("REQUEST_REJECT pool=" + session.poolId() + " reason=CSRF_FAILED");
                return error(403, "CSRF_FAILED", session.poolId());
            }
            if ("/bff/logout".equals(path)) {
                // 退出先撤销服务端共享会话/刷新族/访问令牌；撤销失败不伪装成功，保留会话供重试
                try {
                    renewalPort.ended(session, now);
                } catch (RuntimeException failure) {
                    log("LOGOUT_REVOKE_FAILED pool=" + session.poolId() + " subject=" + session.subject());
                    return error(503, "LOGOUT_INCOMPLETE", session.poolId());
                }
                session.invalidate();
                sessions.remove(sid);
                log("LOGOUT pool=" + session.poolId() + " subject=" + session.subject());
                Map<String, String> out = new LinkedHashMap<>();
                out.put("Set-Cookie", cookie("", Duration.ZERO));
                out.put("Cache-Control", "no-store");
                return new Response(204, out, "");
            }
            return json(200, Map.of("ok", true, "subject", session.subject(), "pool", session.poolId(),
                    "method", upperMethod, "path", path == null ? "" : path), session.poolId());
        }
        if ("/bff/session".equals(path)) {
            return json(200, session.publicView(), session.poolId());
        }
        return json(200, Map.of("ok", true, "subject", session.subject(), "pool", session.poolId(),
                "path", path == null ? "" : path), session.poolId());
    }

    /**
     * 会话续期合并：每个会话同一时刻只有一个在途上游续期，其余并发请求等待并复用该结果；
     * 续期结果按凭据代次 CAS 应用，迟到/落后响应被忽略；临时故障或未知结果保持会话不结束。
     */
    private RenewalDecision renewSession(BffSession session, Instant now) {
        String key = session.sessionId();
        CompletableFuture<RenewalDecision> mine = new CompletableFuture<>();
        CompletableFuture<RenewalDecision> running = inflightRenewals.putIfAbsent(key, mine);
        if (running != null) {
            try {
                running.get(10, TimeUnit.SECONDS);
            } catch (Exception ignored) {
                // 等待者只合并结果；超时按 KEEP 继续使用尚未过期的原会话
            }
            return RenewalDecision.keep("MERGED");
        }
        int baseRevision = session.credentialRevision();
        try {
            RenewalDecision decision = renewalPort.renew(session, now);
            if (decision == null) {
                decision = RenewalDecision.keep();
            }
            if (decision.action() == RenewalDecision.Action.END) {
                session.invalidate();
            } else if (decision.action() == RenewalDecision.Action.RENEW) {
                boolean applied = session.applyRenewal(baseRevision, decision.newExpiresAt(), now);
                if (!applied) {
                    // 迟到结果：会话已被更新或被撤销，禁止覆盖新状态
                    log("SESSION_RENEWAL_STALE_IGNORED pool=" + session.poolId() + " subject=" + session.subject());
                    decision = RenewalDecision.keep("STALE_RESULT");
                } else {
                    // 持久化续期结果（凭据代次/到期时间），供重启或多副本恢复；存储实现按代次防旧值覆盖
                    sessions.save(session);
                    log("SESSION_RENEWED pool=" + session.poolId() + " subject=" + session.subject()
                            + " reason=" + safeReason(decision.reason()));
                }
            } else {
                log("SESSION_RENEWAL_DEFERRED pool=" + session.poolId() + " subject=" + session.subject()
                        + " reason=" + safeReason(decision.reason()));
            }
            mine.complete(decision);
            return decision;
        } catch (RuntimeException failure) {
            // 暂时故障/响应未知：不结束会话，保留原到期时间待下次请求重试
            log("SESSION_RENEWAL_DEFERRED pool=" + session.poolId() + " subject=" + session.subject()
                    + " reason=PORT_UNAVAILABLE");
            RenewalDecision keep = RenewalDecision.keep("PORT_UNAVAILABLE");
            mine.complete(keep);
            return keep;
        } finally {
            inflightRenewals.remove(key, mine);
        }
    }

    /** 日志原因只允许稳定脱敏枚举码，避免任何上游内容进入日志。 */
    private static String safeReason(String reason) {
        return reason != null && reason.matches("^[A-Z_]{1,40}$") ? reason : "RENEWAL_FAILED";
    }

    /** 解析并校验可信代理链：仅白名单代理可提供转发头，且转发目标主机必须在白名单内。 */
    public Response resolvePublicOrigin(Map<String, String> headers, String remoteAddr) {
        Map<String, String> h = lowerHeaders(headers);
        String proxyError = proxyHeaderError(h, remoteAddr);
        if (proxyError != null) {
            return error(400, proxyError, "-");
        }
        String host = h.get("x-forwarded-host");
        if (host == null || host.isBlank()) {
            return json(200, Map.of("origin", config.publicOrigin()), "-");
        }
        String proto = h.getOrDefault("x-forwarded-proto", "https");
        return json(200, Map.of("origin", proto + "://" + host), "-");
    }

    private String proxyHeaderError(Map<String, String> h, String remoteAddr) {
        boolean hasForwarded = h.keySet().stream().anyMatch(k -> k.startsWith("x-forwarded-"));
        if (!hasForwarded) {
            return null;
        }
        if (remoteAddr == null || !config.trustedProxies().contains(remoteAddr)) {
            return "UNTRUSTED_FORWARDED_HEADER";
        }
        String host = h.get("x-forwarded-host");
        if (host != null && !host.isBlank() && !config.allowedProxyHosts().contains(host)) {
            return "PROXY_TARGET_NOT_ALLOWED";
        }
        String proto = h.get("x-forwarded-proto");
        if (proto != null && !"https".equalsIgnoreCase(proto)) {
            return "PROXY_TARGET_NOT_ALLOWED";
        }
        return null;
    }

    // ---------- 内部工具 ----------

    private OidcClient.Discovery discovery(PoolConfig pool) {
        OidcClient.Discovery cached = discoveries.get(pool.poolId());
        if (cached != null) {
            return cached;
        }
        OidcClient.Discovery discovered = oidc.discover(pool.issuer());
        discoveries.put(pool.poolId(), discovered);
        return discovered;
    }

    private String publicOrigin() {
        return config.publicOrigin();
    }

    /** 原始入口只允许配置白名单前缀下的同源相对路径，拒绝开放重定向。 */
    private boolean safeReturnPath(String path) {
        if (path == null || !path.startsWith("/") || path.startsWith("//") || path.startsWith("/bff/")
                || path.contains("\\") || path.contains("://")) {
            return false;
        }
        for (int i = 0; i < path.length(); i++) {
            char ch = path.charAt(i);
            if (ch < 0x20 || ch == 0x7f || Character.isWhitespace(ch)) {
                return false;
            }
        }
        String pathOnly = path.contains("?") ? path.substring(0, path.indexOf('?')) : path;
        for (String prefix : config.allowedReturnPrefixes()) {
            if ("/".equals(prefix)) {
                // 根路径仅允许精确的 "/"，其余必须命中明确登记的前缀边界
                if ("/".equals(pathOnly)) {
                    return true;
                }
                continue;
            }
            String normalized = prefix.endsWith("/") ? prefix.substring(0, prefix.length() - 1) : prefix;
            if (pathOnly.equals(normalized) || pathOnly.startsWith(normalized + "/")) {
                return true;
            }
        }
        return false;
    }

    private static String cookie(String sessionId, Duration ttl) {
        return "HH_SID=" + sessionId + "; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=" + ttl.toSeconds();
    }

    private static String sessionIdFromCookie(String cookieHeader) {
        if (cookieHeader == null || cookieHeader.isBlank()) {
            return null;
        }
        for (String part : cookieHeader.split(";")) {
            String trimmed = part.trim();
            int eq = trimmed.indexOf('=');
            if (eq > 0 && "HH_SID".equals(trimmed.substring(0, eq).trim())) {
                String value = trimmed.substring(eq + 1).trim();
                return value.isEmpty() ? null : value;
            }
        }
        return null;
    }

    private static Map<String, String> lowerHeaders(Map<String, String> headers) {
        Map<String, String> result = new LinkedHashMap<>();
        if (headers != null) {
            for (Map.Entry<String, String> entry : headers.entrySet()) {
                if (entry.getKey() != null) {
                    result.put(entry.getKey().toLowerCase(Locale.ROOT), entry.getValue());
                }
            }
        }
        return result;
    }

    private void log(String line) {
        logs.add(line);
    }

    private static Response error(int status, String code, String poolId) {
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Content-Type", "application/json; charset=utf-8");
        headers.put("Cache-Control", "no-store");
        headers.put("Pragma", "no-cache");
        return new Response(status, headers, Json.encode(Map.of("error", code)));
    }

    private static Response json(int status, Map<String, ?> body, String poolId) {
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Content-Type", "application/json; charset=utf-8");
        headers.put("Cache-Control", "no-store");
        headers.put("Pragma", "no-cache");
        return new Response(status, headers, Json.encode(body));
    }

    private static String encodeForm(Map<String, String> params) {
        StringBuilder out = new StringBuilder();
        for (Map.Entry<String, String> entry : params.entrySet()) {
            if (out.length() > 0) {
                out.append('&');
            }
            out.append(URLEncoder.encode(entry.getKey(), StandardCharsets.UTF_8)).append('=')
                    .append(URLEncoder.encode(entry.getValue(), StandardCharsets.UTF_8));
        }
        return out.toString();
    }

    private static String randomToken(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    private static byte[] sha256(String text) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static String base64Url(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
