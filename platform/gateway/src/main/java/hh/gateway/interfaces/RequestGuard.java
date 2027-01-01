package hh.gateway.interfaces;

import hh.gateway.state.CachedGatewayAuthority;
import hh.gateway.state.GatewayAuthority;
import hh.gateway.state.GatewayAuthority.EntryView;
import hh.gateway.state.GatewayAuthority.MemberView;
import hh.gateway.state.GatewayAuthority.SessionView;
import hh.gateway.state.GatewayAuthority.SigningKeyView;
import hh.gateway.state.GatewayStateStore;
import hh.gateway.state.GatewayStateStore.ContextData;
import hh.gateway.state.GatewayStateStore.OperationData;
import hh.gateway.state.GatewayStateStore.StateUnavailable;
import hh.gateway.state.InMemoryGatewayAuthority;
import hh.gateway.state.InMemoryGatewayStateStore;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.Signature;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * P06 请求认证与入口隔离入口：服务端可信上下文解析、资源服务独立令牌校验（RS256/JWKS 轮换）、
 * 标签页操作上下文与版本、入口/身份类别分流、ThreadLocal 请求态 finally 清理，以及操作结果五态与原键幂等查询。
 *
 * <p>状态归属（R04）：
 * <ul>
 *   <li>本地可重建缓存：签名公钥（TTL 到期按原键重载）；</li>
 *   <li>权威业务状态：令牌撤销、共享会话版本、成员、应用入口，经 {@link GatewayAuthority} 公开端口读取；</li>
 *   <li>运行时共享状态：标签页操作上下文与操作结果，经 {@link GatewayStateStore} 跨副本共享（PostgreSQL）；</li>
 *   <li>测试/本地适配器：{@link InMemoryGatewayAuthority} 与 {@link InMemoryGatewayStateStore}，明确不跨副本。</li>
 * </ul>
 * 禁止凭据/成员/租户状态仅依赖本地 Map；权威源或共享存储不可用一律失败关闭。
 */
public final class RequestGuard {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Pattern STRING_FIELD = Pattern.compile("\"%s\"\\s*:\\s*\"([^\"]*)\"");
    private static final Pattern NUMBER_FIELD = Pattern.compile("\"%s\"\\s*:\\s*(\\d+)");
    private static final Set<String> TERMINAL = Set.of("APPLIED", "FAILED", "EXPIRED");
    private static final Duration DEFAULT_MAX_STALENESS = Duration.ofSeconds(5);

    public enum IdentityClass {
        MEMBER, TERMINAL, SERVICE
    }

    public enum KeyState {
        ACTIVE, RETIRING, REVOKED
    }

    public static final class GuardException extends RuntimeException {
        private final String reason;

        public GuardException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public record Member(String memberId, String subject, String poolId, String tenantId, String orgId, boolean disabled) {
    }

    public record Entry(String entryId, String appId, String tenantId, String memberId, String orgId) {
    }

    /** 访问令牌验证结果：仅包含签名保护的登录身份与授权事实，不包含租户/企业归属。 */
    public record Claims(String subject, String poolId, String clientId, String jti,
                         Set<String> scopes, String tokenUse, String typ) {
    }

    public record TrustedContext(String subject, String poolId, String tenantId, String memberId, String appId,
                                 String contextRef, int revision) {
    }

    public record ContextView(String contextRef, int revision, Instant expiresAt, String appId, String tenantId) {
    }

    public record SubmitResult(String tenantId, String subject, String contextRef, int revision, boolean applied) {
    }

    public record ResultView(String state, String resultRef, boolean terminal) {
    }

    private final String issuer;
    private final String resourceAudience;
    private final CachedGatewayAuthority authority;
    private final GatewayStateStore store;
    private final ThreadLocal<TrustedContext> requestContext = new ThreadLocal<>();

    /** 本地单机/测试构造：使用内存权威与内存共享状态适配器（明确非多副本生产实现）。 */
    public RequestGuard(String issuer, String resourceAudience) {
        this(issuer, resourceAudience, new InMemoryGatewayAuthority(), new InMemoryGatewayStateStore(),
                DEFAULT_MAX_STALENESS);
    }

    /** 生产/集成构造：注入领域权威端口与共享状态存储，缓存失效上限默认 5 秒。 */
    public RequestGuard(String issuer, String resourceAudience, GatewayAuthority authoritySource, GatewayStateStore store) {
        this(issuer, resourceAudience, authoritySource, store, DEFAULT_MAX_STALENESS);
    }

    public RequestGuard(String issuer, String resourceAudience, GatewayAuthority authoritySource, GatewayStateStore store,
                        Duration maxStaleness) {
        if (isBlank(issuer) || isBlank(resourceAudience) || authoritySource == null || store == null) {
            throw new GuardException("INVALID_INPUT");
        }
        this.issuer = issuer;
        this.resourceAudience = resourceAudience;
        this.authority = new CachedGatewayAuthority(authoritySource, maxStaleness == null ? DEFAULT_MAX_STALENESS : maxStaleness);
        this.store = store;
    }

    // ---------- 签名密钥与 JWKS 轮换（本地可重建缓存） ----------

    public void registerKey(String kid, java.security.PublicKey key, KeyState state, Instant overlapUntil) {
        if (isBlank(kid) || key == null || state == null) {
            throw new GuardException("INVALID_INPUT");
        }
        mutableAuthority().registerKey(kid, key, state.name(), overlapUntil);
        authority.invalidateAll();
    }

    /** 轮换密钥：旧 ACTIVE 密钥转为 RETIRING，仅在过渡窗口内仍可核验旧令牌；新密钥生效。 */
    public void rotateKey(String newKid, java.security.PublicKey newKey, Instant now, Duration overlap) {
        if (isBlank(newKid) || newKey == null || now == null || overlap == null || overlap.isNegative()) {
            throw new GuardException("INVALID_INPUT");
        }
        mutableAuthority().rotateKey(newKid, newKey, now, overlap);
        authority.invalidateAll();
    }

    public void revokeKey(String kid) {
        mutableAuthority().revokeKey(kid);
        authority.invalidateAll();
    }

    public void revokeToken(String jti) {
        if (!isBlank(jti)) {
            mutableAuthority().revokeToken(jti);
            authority.invalidateAll();
        }
    }

    /** 仅内存测试适配器支持本地写入；生产运行由各领域权威端口提供，禁止网关反向写权威状态。 */
    private InMemoryGatewayAuthority mutableAuthority() {
        if (authority.source() instanceof InMemoryGatewayAuthority memory) {
            return memory;
        }
        throw new GuardException("AUTHORITY_READ_ONLY");
    }

    // ---------- 测试与上游签发辅助 ----------

    /** 以给定私钥签发紧凑 JWT（供测试身份源模拟签发端；alg 可被测试改为 none 等以验证拒绝）。 */
    public static String signJwt(java.security.PrivateKey privateKey, String kid, String alg, String typ, String payloadJson) {
        try {
            String header = "{\"alg\":\"" + alg + "\",\"typ\":\"" + typ + "\",\"kid\":\"" + kid + "\"}";
            String input = b64(header.getBytes(StandardCharsets.UTF_8)) + "." + b64(payloadJson.getBytes(StandardCharsets.UTF_8));
            if ("RS256".equals(alg)) {
                Signature signer = Signature.getInstance("SHA256withRSA");
                signer.initSign(privateKey);
                signer.update(input.getBytes(StandardCharsets.US_ASCII));
                return input + "." + b64(signer.sign());
            }
            byte[] sig = MessageDigest.getInstance("SHA-256").digest(input.getBytes(StandardCharsets.US_ASCII));
            return input + "." + b64(sig);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    /** 资源服务独立校验访问令牌：类型/算法/签名/JWKS/iss/aud/exp/调用方/scope/撤销/pool 声明逐项检查。 */
    public Claims verifyAccessToken(String token, Instant now, String requiredScope, String expectedClientId) {
        if (isBlank(token) || now == null) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        String[] parts = token.split("\\.");
        if (parts.length != 3) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        String header;
        String payload;
        try {
            header = new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8);
            payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
        } catch (RuntimeException error) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        String alg = text(header, "alg");
        String kid = text(header, "kid");
        String headerTyp = text(header, "typ");
        if (!"RS256".equals(alg)) {
            throw new GuardException("ALG_NOT_ALLOWED");
        }
        SigningKeyView key = null;
        for (SigningKeyView candidate : loadSigningKeys(now)) {
            if (candidate.kid().equals(kid)) {
                key = candidate;
                break;
            }
        }
        if (key == null || "REVOKED".equals(key.state())
                || ("RETIRING".equals(key.state()) && key.overlapUntil() != null && !now.isBefore(key.overlapUntil()))) {
            throw new GuardException("KEY_UNVERIFIABLE");
        }
        try {
            Signature verifier = Signature.getInstance("SHA256withRSA");
            verifier.initVerify(key.key());
            verifier.update((parts[0] + "." + parts[1]).getBytes(StandardCharsets.US_ASCII));
            if (!verifier.verify(Base64.getUrlDecoder().decode(parts[2]))) {
                throw new GuardException("SIGNATURE_INVALID");
            }
        } catch (GuardException error) {
            throw error;
        } catch (Exception error) {
            throw new GuardException("SIGNATURE_INVALID");
        }
        String tokenUse = text(payload, "token_use");
        if (!"access".equals(tokenUse) || !"at+jwt".equals(headerTyp)) {
            throw new GuardException("WRONG_TOKEN_TYPE");
        }
        if (!issuer.equals(text(payload, "iss"))) {
            throw new GuardException("ISSUER_MISMATCH");
        }
        if (!resourceAudience.equals(text(payload, "aud"))) {
            throw new GuardException("AUDIENCE_MISMATCH");
        }
        Long exp = number(payload, "exp");
        if (exp == null || exp <= now.getEpochSecond()) {
            throw new GuardException("TOKEN_EXPIRED");
        }
        String sub = text(payload, "sub");
        String jti = text(payload, "jti");
        String clientId = text(payload, "client_id");
        String poolId = text(payload, "pool");
        if (isBlank(sub) || isBlank(jti) || isBlank(clientId)) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        // R01：用户池身份必须来自签发端签名保护的 pool 声明；缺失即拒（含未携带 pool 的旧格式令牌），
        // 不从浏览器头、租户字段或“第一个企业”推断。
        if (isBlank(poolId)) {
            throw new GuardException("POOL_CLAIM_MISSING");
        }
        if (expectedClientId != null && !expectedClientId.equals(clientId)) {
            throw new GuardException("CALLER_MISMATCH");
        }
        if (isTokenRevoked(poolId, jti, now)) {
            throw new GuardException("TOKEN_REVOKED");
        }
        String scopeText = text(payload, "scope");
        Set<String> scopes = new LinkedHashSet<>();
        if (scopeText != null) {
            for (String item : scopeText.trim().split("\\s+")) {
                if (!item.isEmpty()) {
                    scopes.add(item);
                }
            }
        }
        if (requiredScope != null && !requiredScope.isBlank() && !scopes.contains(requiredScope)) {
            throw new GuardException("INSUFFICIENT_SCOPE");
        }
        return new Claims(sub, poolId, clientId, jti, Set.copyOf(scopes), tokenUse, headerTyp);
    }

    private List<SigningKeyView> loadSigningKeys(Instant now) {
        try {
            return authority.signingKeys(now);
        } catch (GatewayAuthority.AuthorityUnavailable failure) {
            throw new GuardException("AUTHORITY_UNAVAILABLE");
        }
    }

    private boolean isTokenRevoked(String poolId, String jti, Instant now) {
        try {
            return authority.tokenRevoked(poolId, jti, now);
        } catch (GatewayAuthority.AuthorityUnavailable failure) {
            throw new GuardException("AUTHORITY_UNAVAILABLE");
        }
    }

    // ---------- 网关入口分流与上下文解析 ----------

    /** 入口守卫：统一路径语义与身份类别分流，拒绝外部声称的内部身份、伪造租户头与身份类别混用。 */
    public TrustedContext enter(String token, String rawPath, IdentityClass identity, Map<String, String> headers,
                                boolean externalSource, Instant now, String requiredScope, String expectedClientId) {
        if (identity == null || rawPath == null || now == null) {
            throw new GuardException("INVALID_INPUT");
        }
        Map<String, String> h = normalizeHeaders(headers);
        if (externalSource && h.containsKey("x-internal-source")) {
            throw new GuardException("FORGED_INTERNAL_IDENTITY");
        }
        String ambiguities = rawPath.toLowerCase(Locale.ROOT);
        if (rawPath.contains("//") || rawPath.contains("\\") || ambiguities.contains("%2f") || ambiguities.contains("%2e")
                || rawPath.contains("/../") || rawPath.contains("/./") || rawPath.endsWith("/..") || rawPath.endsWith("/.")) {
            throw new GuardException("PATH_AMBIGUOUS");
        }
        boolean internal = rawPath.equals("/internal") || rawPath.startsWith("/internal/");
        if (rawPath.startsWith("/oauth2/")) {
            // 协议端点独立校验：只做令牌验证，不依赖标签页上下文
            Claims claims = verifyAccessToken(token, now, requiredScope, expectedClientId);
            return new TrustedContext(claims.subject(), claims.poolId(), "-", "-", "protocol", "-", 0);
        }
        if (internal && identity != IdentityClass.SERVICE) {
            throw new GuardException("INTERNAL_PATH_FORBIDDEN");
        }
        if (identity == IdentityClass.TERMINAL && rawPath.startsWith("/v1/member")) {
            throw new GuardException("IDENTITY_CLASS_MISMATCH");
        }
        Claims claims = verifyAccessToken(token, now, requiredScope, expectedClientId);
        // 终端客户端令牌（登记前缀 terminal）不得进入成员接口，防止身份类别混用
        if (identity == IdentityClass.MEMBER && claims.clientId() != null && claims.clientId().startsWith("terminal")) {
            throw new GuardException("IDENTITY_CLASS_MISMATCH");
        }
        String tenantHeader = h.get("x-tenant-id");
        String contextRef = h.get("x-hh-context");
        if (identity != IdentityClass.MEMBER) {
            // 服务/终端令牌只代表登录主体或服务身份，不携带企业操作上下文；浏览器头不得切换租户
            if (tenantHeader != null && !tenantHeader.isBlank()) {
                throw new GuardException("FORGED_TENANT_HEADER");
            }
            if (contextRef != null && !contextRef.isBlank()) {
                throw new GuardException("CONTEXT_FORBIDDEN");
            }
            return new TrustedContext(claims.subject(), claims.poolId(), "-", "-", "-", "-", 0);
        }
        // 共享会话权威状态：退出/撤销/过期按缓存失效上限生效，缺失会话失败关闭
        SessionView session = requireActiveSession(claims.poolId(), claims.subject(), now);
        if (contextRef != null && !contextRef.isBlank()) {
            String tabId = h.get("x-hh-tab");
            if (isBlank(tabId)) {
                throw new GuardException("TAB_MISMATCH");
            }
            // 操作上下文由服务端按标签签发并校验：租户、成员、应用与入口全部取自服务端记录
            ContextData ctx = requireUsableContext(contextRef, claims, tabId, now, session);
            if (tenantHeader != null && !tenantHeader.isBlank() && !tenantHeader.equals(ctx.tenantId())) {
                throw new GuardException("FORGED_TENANT_HEADER");
            }
            MemberView member = findMember(ctx.poolId(), ctx.subject(), ctx.memberId(), now);
            if (member == null || !member.subject().equals(claims.subject()) || !member.poolId().equals(claims.poolId())
                    || !member.tenantId().equals(ctx.tenantId())) {
                throw new GuardException("MEMBER_NOT_FOUND");
            }
            if (member.disabled()) {
                throw new GuardException("MEMBER_DISABLED");
            }
            return new TrustedContext(claims.subject(), claims.poolId(), ctx.tenantId(), ctx.memberId(), ctx.appId(),
                    ctx.contextRef(), ctx.revision());
        }
        // 尚未选择企业：合法登录状态，不默认挑第一个企业/成员/组织，也不信任浏览器直接提供的归属头
        if (tenantHeader != null && !tenantHeader.isBlank()) {
            throw new GuardException("FORGED_TENANT_HEADER");
        }
        List<MemberView> own = members(claims.poolId(), claims.subject(), now);
        if (!own.isEmpty() && own.stream().allMatch(MemberView::disabled)) {
            throw new GuardException("MEMBER_DISABLED");
        }
        return new TrustedContext(claims.subject(), claims.poolId(), "-", "-", "-", "-", 0);
    }

    /** 需要企业操作上下文的路由在取得可信上下文后显式要求租户；未选企业不得静默选中。 */
    public TrustedContext requireTenantContext(TrustedContext context) {
        if (context == null || isBlank(context.tenantId()) || "-".equals(context.tenantId())
                || isBlank(context.contextRef()) || "-".equals(context.contextRef())) {
            throw new GuardException("TENANT_NOT_SELECTED");
        }
        return context;
    }

    // ---------- 标签页操作上下文（跨副本共享存储） ----------

    /** 按标签签发操作上下文：绑定租户、成员、应用、客户端与池，独立于登录会话，重新登录不得静默选企业。 */
    public ContextView createContext(String token, String entryId, String tenantId, String memberId, String orgId,
                                     String tabId, Instant now, Duration ttl) {
        if (isBlank(tabId) || ttl == null || ttl.isZero() || ttl.isNegative()) {
            throw new GuardException("INVALID_INPUT");
        }
        Claims claims = verifyAccessToken(token, now, "openid", null);
        EntryView entry = entry(entryId, now);
        if (entry == null) {
            throw new GuardException("ENTRY_FORBIDDEN");
        }
        MemberView member = findMember(claims.poolId(), claims.subject(), memberId, now);
        if (member == null) {
            // 入口指向的成员不属于当前令牌的池/主体：按入口越权拒绝，不泄露其他主体成员是否存在
            throw new GuardException("ENTRY_FORBIDDEN");
        }
        if (member.disabled()) {
            throw new GuardException("MEMBER_DISABLED");
        }
        // 入口是应用级配置：租户必须精确匹配；成员/组织固定值用于登记绑定，"-" 表示应用级通配（由成员关系单独校验）
        boolean entryMemberMatches = isBlank(entry.memberId()) || "-".equals(entry.memberId())
                || entry.memberId().equals(memberId);
        boolean entryOrgMatches = isBlank(entry.orgId()) || "-".equals(entry.orgId()) || entry.orgId().equals(orgId);
        if (!member.subject().equals(claims.subject()) || !member.poolId().equals(claims.poolId())
                || !member.tenantId().equals(tenantId) || !member.orgId().equals(orgId)
                || !entryMemberMatches || !entryOrgMatches || !entry.tenantId().equals(tenantId)) {
            throw new GuardException("ENTRY_FORBIDDEN");
        }
        SessionView session = requireActiveSession(claims.poolId(), claims.subject(), now);
        String ref = "ctx-" + randomToken(16);
        ContextData record = new ContextData(ref, claims.subject(), claims.poolId(), entry.appId(), entryId, tenantId,
                memberId, orgId, tabId, 1, now.plus(ttl), false, session.version());
        saveContext(record);
        return new ContextView(ref, record.revision(), record.expiresAt(), record.appId(), record.tenantId());
    }

    /** 切换企业/租户：为当前标签签发新上下文并作废旧上下文；其他标签页上下文保持不变。 */
    public ContextView switchTenant(String token, String currentContextRef, String newEntryId, String newTenantId,
                                    String newMemberId, String newOrgId, String tabId, Instant now, Duration ttl) {
        requireUsableContext(currentContextRef, token, tabId, now);
        ContextView view = createContext(token, newEntryId, newTenantId, newMemberId, newOrgId, tabId, now, ttl);
        boolean superseded;
        try {
            superseded = store.supersedeContext(currentContextRef);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
        if (!superseded) {
            throw new GuardException("CONTEXT_STALE");
        }
        return view;
    }

    /** 标签页表单提交：必须携带服务端校验过的上下文标识、标签与版本；伪造租户头不能切换；失效/陈旧拒绝刷新。 */
    public SubmitResult submitForm(String token, String contextRef, String tabId, int expectedRevision,
                                   String forgedTenantHeader, Instant now) {
        ContextData ctx = requireUsableContext(contextRef, token, tabId, now);
        if (forgedTenantHeader != null && !forgedTenantHeader.isBlank() && !forgedTenantHeader.equals(ctx.tenantId())) {
            throw new GuardException("FORGED_TENANT_HEADER");
        }
        if (expectedRevision != ctx.revision()) {
            throw new GuardException("CONTEXT_STALE");
        }
        return new SubmitResult(ctx.tenantId(), ctx.subject(), ctx.contextRef(), ctx.revision(), true);
    }

    /** 迟到响应落库：仅当原标签上下文仍有效且版本一致时生效，否则拒绝，避免旧响应串租户或覆盖新状态。 */
    public String applyLateResponse(String contextRef, String tabId, int expectedRevision, Instant now) {
        ContextData ctx = findContext(contextRef);
        if (ctx == null || ctx.superseded() || !now.isBefore(ctx.expiresAt()) || !ctx.tabId().equals(tabId)
                || ctx.revision() != expectedRevision) {
            throw new GuardException("CONTEXT_STALE");
        }
        SessionView session = sessionOrNull(ctx.poolId(), ctx.subject(), now);
        if (session == null || session.revoked() || !now.isBefore(session.expiresAt())
                || session.version() != ctx.sessionVersion()) {
            throw new GuardException("CONTEXT_STALE");
        }
        return ctx.tenantId();
    }

    /** 在可信上下文中执行：ThreadLocal 绑定当前请求态，finally 必然清理，异步/连接复用不串租户。 */
    public String runInContext(String contextRef, String token, String tabId, Instant now, Supplier<String> work) {
        ContextData ctx = requireUsableContext(contextRef, token, tabId, now);
        TrustedContext trusted = new TrustedContext(ctx.subject(), ctx.poolId(), ctx.tenantId(), ctx.memberId(),
                ctx.appId(), ctx.contextRef(), ctx.revision());
        requestContext.set(trusted);
        try {
            return work.get();
        } finally {
            requestContext.remove();
        }
    }

    /** 跨模块本地调用检查可信上下文：缺失即拒绝，不信任外部传入的身份声明。 */
    public TrustedContext requireTrustedContext() {
        TrustedContext ctx = requestContext.get();
        if (ctx == null) {
            throw new GuardException("CONTEXT_MISSING");
        }
        return ctx;
    }

    public TrustedContext currentThreadContext() {
        return requestContext.get();
    }

    // ---------- 操作结果五态与原键幂等查询（API-086 / EC331 / EC332） ----------

    public void registerMember(String memberId, String subject, String poolId, String tenantId, String orgId, boolean disabled) {
        mutableAuthority().registerMember(memberId, subject, poolId, tenantId, orgId, disabled);
        authority.invalidateAll();
    }

    public void registerEntry(String entryId, String appId, String tenantId, String memberId, String orgId) {
        mutableAuthority().registerEntry(entryId, appId, tenantId, memberId, orgId);
        authority.invalidateAll();
    }

    /** 创建操作原键（初始 PROCESSING），用于模拟服务端异步处理与未知结果。 */
    public void startOperation(String actor, String tenantId, String action, String idemKey, Instant now, Duration ttl) {
        if (isBlank(actor) || isBlank(tenantId) || isBlank(action) || isBlank(idemKey) || now == null || ttl == null) {
            throw new GuardException("INVALID_INPUT");
        }
        try {
            store.saveOperation(new OperationData(actor, tenantId, action, idemKey, "PROCESSING", null, now.plus(ttl)));
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
    }

    /** 推进原键状态：PROCESSING→APPLIED/FAILED/UNKNOWN，UNKNOWN→APPLIED/FAILED；终态与过期不可变。 */
    public ResultView advanceOperation(String actor, String tenantId, String action, String idemKey, String newState,
                                       String resultRef, Instant now) {
        OperationData op = requireOperation(actor, tenantId, action, idemKey);
        String state = effectiveState(op, now);
        if (TERMINAL.contains(state)) {
            throw new GuardException("TERMINAL_IMMUTABLE");
        }
        boolean allowed = ("PROCESSING".equals(state) && Set.of("APPLIED", "FAILED", "UNKNOWN").contains(newState))
                || ("UNKNOWN".equals(state) && Set.of("APPLIED", "FAILED").contains(newState));
        if (!allowed) {
            throw new GuardException("INVALID_TRANSITION");
        }
        if ("APPLIED".equals(newState) && isBlank(resultRef)) {
            throw new GuardException("INVALID_INPUT");
        }
        OperationData next = new OperationData(op.actor(), op.tenantId(), op.action(), op.idemKey(), newState,
                "APPLIED".equals(newState) ? resultRef : null, op.expiresAt());
        boolean changed;
        try {
            changed = store.compareAndSetOperation(idemKey, state, op.resultRef(), next);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
        if (!changed) {
            // 其他副本并发推进了同一原键：拒绝覆盖，调用方按原键重查
            throw new GuardException("CONCURRENT_UPDATE");
        }
        return view(next, now);
    }

    /**
     * 按同主体原键查询结果：返回 processing/unknown/applied/failed/expired 五态与终态字段；
     * 换租户、换入口、错主体或无权均拒绝；未决未知不得换键重试。
     */
    public ResultView queryResult(String actor, String tenantId, String action, String idemKey, String entryId, Instant now) {
        if (isBlank(actor) || isBlank(tenantId) || isBlank(action) || isBlank(idemKey) || now == null) {
            throw new GuardException("INVALID_INPUT");
        }
        if (entryId != null) {
            EntryView entry = entry(entryId, now);
            if (entry == null) {
                throw new GuardException("ENTRY_FORBIDDEN");
            }
            if (!entry.tenantId().equals(tenantId) || !entry.memberId().equals(actor)) {
                throw new GuardException("WRONG_CALLER");
            }
        }
        OperationData op = findOperation(idemKey);
        if (op == null) {
            boolean openUnknown;
            try {
                openUnknown = store.hasOpenUnknown(actor, tenantId, action, now);
            } catch (StateUnavailable failure) {
                throw new GuardException("STATE_UNAVAILABLE");
            }
            if (openUnknown) {
                // 原键结果未知时只能按原键对账，禁止换键重试造成重复执行
                throw new GuardException("UNKNOWN_KEY_MUST_RECONCILE");
            }
            throw new GuardException("RESULT_NOT_FOUND");
        }
        if (!op.actor().equals(actor) || !op.tenantId().equals(tenantId) || !op.action().equals(action)) {
            throw new GuardException("WRONG_CALLER");
        }
        return view(op, now);
    }

    private OperationData requireOperation(String actor, String tenantId, String action, String idemKey) {
        OperationData op = findOperation(idemKey);
        if (op == null) {
            throw new GuardException("RESULT_NOT_FOUND");
        }
        if (!op.actor().equals(actor) || !op.tenantId().equals(tenantId) || !op.action().equals(action)) {
            throw new GuardException("WRONG_CALLER");
        }
        return op;
    }

    private static String effectiveState(OperationData op, Instant now) {
        if (TERMINAL.contains(op.state())) {
            // 已终结结果保留可查；未决结果超过保留期进入 EXPIRED 终态
            return op.state();
        }
        return now.isBefore(op.expiresAt()) ? op.state() : "EXPIRED";
    }

    private static ResultView view(OperationData op, Instant now) {
        String state = effectiveState(op, now);
        boolean terminal = TERMINAL.contains(state);
        String ref = "APPLIED".equals(state) ? op.resultRef() : null;
        return new ResultView(state, ref, terminal);
    }

    // ---------- 权威端口与共享存储访问（失败关闭） ----------

    private SessionView requireActiveSession(String poolId, String subject, Instant now) {
        SessionView session = sessionOrNull(poolId, subject, now);
        if (session == null || session.revoked() || !now.isBefore(session.expiresAt())) {
            throw new GuardException("SESSION_REVOKED");
        }
        return session;
    }

    private SessionView sessionOrNull(String poolId, String subject, Instant now) {
        try {
            return authority.session(poolId, subject, now);
        } catch (GatewayAuthority.AuthorityUnavailable failure) {
            throw new GuardException("AUTHORITY_UNAVAILABLE");
        }
    }

    private List<MemberView> members(String poolId, String subject, Instant now) {
        try {
            List<MemberView> loaded = authority.members(poolId, subject, now);
            return loaded == null ? List.of() : loaded;
        } catch (GatewayAuthority.AuthorityUnavailable failure) {
            throw new GuardException("AUTHORITY_UNAVAILABLE");
        }
    }

    private MemberView findMember(String poolId, String subject, String memberId, Instant now) {
        for (MemberView member : members(poolId, subject, now)) {
            if (member.memberId().equals(memberId)) {
                return member;
            }
        }
        return null;
    }

    private EntryView entry(String entryId, Instant now) {
        try {
            return authority.entry(entryId, now);
        } catch (GatewayAuthority.AuthorityUnavailable failure) {
            throw new GuardException("AUTHORITY_UNAVAILABLE");
        }
    }

    private ContextData findContext(String contextRef) {
        if (isBlank(contextRef)) {
            return null;
        }
        try {
            return store.findContext(contextRef);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
    }

    private void saveContext(ContextData context) {
        try {
            store.saveContext(context);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
    }

    private OperationData findOperation(String idemKey) {
        try {
            return store.findOperation(idemKey);
        } catch (StateUnavailable failure) {
            throw new GuardException("STATE_UNAVAILABLE");
        }
    }

    // ---------- 内部工具 ----------

    private ContextData requireUsableContext(String contextRef, String token, String tabId, Instant now) {
        if (isBlank(contextRef) || isBlank(tabId) || token == null || now == null) {
            throw new GuardException("INVALID_INPUT");
        }
        ContextData ctx = findContext(contextRef);
        if (ctx == null || ctx.superseded()) {
            throw new GuardException("CONTEXT_STALE");
        }
        if (!now.isBefore(ctx.expiresAt())) {
            throw new GuardException("CONTEXT_EXPIRED");
        }
        if (!ctx.tabId().equals(tabId)) {
            throw new GuardException("TAB_MISMATCH");
        }
        Claims claims = verifyAccessToken(token, now, "openid", null);
        if (!ctx.subject().equals(claims.subject()) || !ctx.poolId().equals(claims.poolId())) {
            throw new GuardException("CONTEXT_FORBIDDEN");
        }
        SessionView session = requireActiveSession(claims.poolId(), claims.subject(), now);
        return requireCurrentContext(ctx, now, session);
    }

    private ContextData requireUsableContext(String contextRef, Claims claims, String tabId, Instant now, SessionView session) {
        if (isBlank(contextRef) || isBlank(tabId) || claims == null || now == null) {
            throw new GuardException("INVALID_INPUT");
        }
        ContextData ctx = findContext(contextRef);
        if (ctx == null || ctx.superseded()) {
            throw new GuardException("CONTEXT_STALE");
        }
        if (!now.isBefore(ctx.expiresAt())) {
            throw new GuardException("CONTEXT_EXPIRED");
        }
        if (!ctx.tabId().equals(tabId)) {
            throw new GuardException("TAB_MISMATCH");
        }
        if (!ctx.subject().equals(claims.subject()) || !ctx.poolId().equals(claims.poolId())) {
            throw new GuardException("CONTEXT_FORBIDDEN");
        }
        return requireCurrentContext(ctx, now, session);
    }

    /** 共享会话版本与成员状态以权威端口为准：退出/重登/停用在缓存失效上限内使旧上下文失效。 */
    private ContextData requireCurrentContext(ContextData ctx, Instant now, SessionView session) {
        if (session == null || session.revoked() || !now.isBefore(session.expiresAt())) {
            throw new GuardException("SESSION_REVOKED");
        }
        if (session.version() != ctx.sessionVersion()) {
            // 会话版本推进（退出后重新登录）后旧标签页上下文失效，必须重新选择企业，禁止静默恢复
            throw new GuardException("CONTEXT_STALE");
        }
        MemberView member = findMember(ctx.poolId(), ctx.subject(), ctx.memberId(), now);
        if (member == null) {
            throw new GuardException("MEMBER_NOT_FOUND");
        }
        if (member.disabled()) {
            throw new GuardException("MEMBER_DISABLED");
        }
        return ctx;
    }

    private static Map<String, String> normalizeHeaders(Map<String, String> headers) {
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

    private static String text(String json, String field) {
        Matcher matcher = Pattern.compile(String.format(STRING_FIELD.pattern(), Pattern.quote(field))).matcher(json);
        return matcher.find() ? matcher.group(1) : null;
    }

    private static Long number(String json, String field) {
        Matcher matcher = Pattern.compile(String.format(NUMBER_FIELD.pattern(), Pattern.quote(field))).matcher(json);
        return matcher.find() ? Long.parseLong(matcher.group(1)) : null;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private static String randomToken(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    private static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
