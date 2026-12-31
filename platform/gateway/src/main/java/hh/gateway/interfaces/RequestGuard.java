package hh.gateway.interfaces;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.PublicKey;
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
import java.util.Objects;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * P06 请求认证与入口隔离入口：服务端可信上下文解析、资源服务独立令牌校验（RS256/JWKS 轮换）、
 * 标签页操作上下文与版本、入口/身份类别分流、ThreadLocal 请求态 finally 清理，以及操作结果五态与原键幂等查询。
 * 伪造租户头不能切换上下文；未知结果不得换键；终态不可变；内部路径不对外发布。
 */
public final class RequestGuard {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Pattern STRING_FIELD = Pattern.compile("\"%s\"\\s*:\\s*\"([^\"]*)\"");
    private static final Pattern NUMBER_FIELD = Pattern.compile("\"%s\"\\s*:\\s*(\\d+)");
    private static final Set<String> TERMINAL = Set.of("APPLIED", "FAILED", "EXPIRED");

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

    private record SigningKey(PublicKey key, KeyState state, Instant overlapUntil) {
    }

    public record Member(String memberId, String subject, String poolId, String tenantId, String orgId, boolean disabled) {
    }

    public record Entry(String entryId, String appId, String tenantId, String memberId, String orgId) {
    }

    public record Claims(String subject, String poolId, String tenantId, String clientId, String jti,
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

    private static final class ContextRecord {
        final String contextRef;
        final String subject;
        final String poolId;
        final String appId;
        final String entryId;
        final String tenantId;
        final String memberId;
        final String orgId;
        final String tabId;
        final int revision;
        final Instant expiresAt;
        boolean superseded;

        ContextRecord(String contextRef, String subject, String poolId, String appId, String entryId, String tenantId,
                      String memberId, String orgId, String tabId, int revision, Instant expiresAt) {
            this.contextRef = contextRef;
            this.subject = subject;
            this.poolId = poolId;
            this.appId = appId;
            this.entryId = entryId;
            this.tenantId = tenantId;
            this.memberId = memberId;
            this.orgId = orgId;
            this.tabId = tabId;
            this.revision = revision;
            this.expiresAt = expiresAt;
        }
    }

    private static final class Operation {
        final String actor;
        final String tenantId;
        final String action;
        final String idemKey;
        String state;
        String resultRef;
        final Instant expiresAt;

        Operation(String actor, String tenantId, String action, String idemKey, String state, String resultRef,
                  Instant expiresAt) {
            this.actor = actor;
            this.tenantId = tenantId;
            this.action = action;
            this.idemKey = idemKey;
            this.state = state;
            this.resultRef = resultRef;
            this.expiresAt = expiresAt;
        }
    }

    private final String issuer;
    private final String resourceAudience;
    private final Map<String, SigningKey> keys = new LinkedHashMap<>();
    private final Set<String> revokedJtis = new LinkedHashSet<>();
    private final Map<String, Member> members = new LinkedHashMap<>();
    private final Map<String, Entry> entries = new LinkedHashMap<>();
    private final Map<String, ContextRecord> contexts = new LinkedHashMap<>();
    private final Map<String, Operation> operations = new LinkedHashMap<>();
    private final ThreadLocal<TrustedContext> requestContext = new ThreadLocal<>();
    private static final ThreadLocal<TrustedContext> CURRENT = new ThreadLocal<>();

    public RequestGuard(String issuer, String resourceAudience) {
        if (isBlank(issuer) || isBlank(resourceAudience)) {
            throw new GuardException("INVALID_INPUT");
        }
        this.issuer = issuer;
        this.resourceAudience = resourceAudience;
    }

    // ---------- 签名密钥与 JWKS 轮换 ----------

    public void registerKey(String kid, PublicKey key, KeyState state, Instant overlapUntil) {
        if (isBlank(kid) || key == null || state == null) {
            throw new GuardException("INVALID_INPUT");
        }
        keys.put(kid, new SigningKey(key, state, overlapUntil));
    }

    /** 轮换密钥：旧 ACTIVE 密钥转为 RETIRING，仅在过渡窗口内仍可核验旧令牌；新密钥生效。 */
    public void rotateKey(String newKid, PublicKey newKey, Instant now, Duration overlap) {
        if (isBlank(newKid) || newKey == null || now == null || overlap == null || overlap.isNegative()) {
            throw new GuardException("INVALID_INPUT");
        }
        keys.replaceAll((kid, key) -> key.state() == KeyState.ACTIVE
                ? new SigningKey(key.key(), KeyState.RETIRING, now.plus(overlap)) : key);
        keys.put(newKid, new SigningKey(newKey, KeyState.ACTIVE, null));
    }

    public void revokeKey(String kid) {
        SigningKey key = keys.get(kid);
        if (key != null) {
            keys.put(kid, new SigningKey(key.key(), KeyState.REVOKED, null));
        }
    }

    public void revokeToken(String jti) {
        if (!isBlank(jti)) {
            revokedJtis.add(jti);
        }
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

    /** 资源服务独立校验访问令牌：类型/算法/签名/JWKS/iss/aud/exp/调用方/scope/撤销逐项检查。 */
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
        SigningKey key = kid == null ? null : keys.get(kid);
        if (key == null || key.state() == KeyState.REVOKED
                || (key.state() == KeyState.RETIRING && key.overlapUntil() != null && !now.isBefore(key.overlapUntil()))) {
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
        if (isBlank(sub) || isBlank(jti) || isBlank(clientId)) {
            throw new GuardException("TOKEN_MALFORMED");
        }
        if (expectedClientId != null && !expectedClientId.equals(clientId)) {
            throw new GuardException("CALLER_MISMATCH");
        }
        if (revokedJtis.contains(jti)) {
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
        return new Claims(sub, text(payload, "pool"), text(payload, "tenant"), clientId, jti, Set.copyOf(scopes), tokenUse, headerTyp);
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
        if (h.containsKey("x-tenant-id") && !Objects.equals(h.get("x-tenant-id"), claims.tenantId())) {
            throw new GuardException("FORGED_TENANT_HEADER");
        }
        if (identity != IdentityClass.SERVICE) {
            Member member = memberBySubject(claims.tenantId(), claims.subject());
            if (member == null) {
                throw new GuardException("MEMBER_NOT_FOUND");
            }
            if (member.disabled()) {
                throw new GuardException("MEMBER_DISABLED");
            }
            if (!member.poolId().equals(claims.poolId())) {
                throw new GuardException("MEMBER_NOT_FOUND");
            }
        }
        return new TrustedContext(claims.subject(), claims.poolId(), claims.tenantId(), "-", "-", "-", 0);
    }

    // ---------- 标签页操作上下文 ----------

    /** 按标签签发操作上下文：绑定租户、成员、应用、客户端与池，独立于登录会话，重新登录不得静默选企业。 */
    public ContextView createContext(String token, String entryId, String tenantId, String memberId, String orgId,
                                     String tabId, Instant now, Duration ttl) {
        if (isBlank(tabId) || ttl == null || ttl.isZero() || ttl.isNegative()) {
            throw new GuardException("INVALID_INPUT");
        }
        Claims claims = verifyAccessToken(token, now, "openid", null);
        Entry entry = entries.get(entryId);
        if (entry == null) {
            throw new GuardException("ENTRY_FORBIDDEN");
        }
        Member member = members.get(memberId);
        if (member == null || member.disabled()) {
            throw new GuardException(member != null && member.disabled() ? "MEMBER_DISABLED" : "MEMBER_NOT_FOUND");
        }
        if (!member.subject().equals(claims.subject()) || !member.poolId().equals(claims.poolId())
                || !member.tenantId().equals(tenantId) || !member.orgId().equals(orgId)
                || !entry.memberId().equals(memberId) || !entry.tenantId().equals(tenantId)
                || !entry.orgId().equals(orgId)) {
            throw new GuardException("ENTRY_FORBIDDEN");
        }
        String ref = "ctx-" + randomToken(16);
        ContextRecord record = new ContextRecord(ref, claims.subject(), claims.poolId(), entry.appId(), entryId,
                tenantId, memberId, orgId, tabId, 1, now.plus(ttl));
        contexts.put(ref, record);
        return new ContextView(ref, record.revision, record.expiresAt, record.appId, record.tenantId);
    }

    /** 切换企业/租户：为当前标签签发新上下文并作废旧上下文；其他标签页上下文保持不变。 */
    public ContextView switchTenant(String token, String currentContextRef, String newEntryId, String newTenantId,
                                    String newMemberId, String newOrgId, String tabId, Instant now, Duration ttl) {
        ContextRecord old = requireUsableContext(currentContextRef, token, tabId, now);
        ContextView view = createContext(token, newEntryId, newTenantId, newMemberId, newOrgId, tabId, now, ttl);
        old.superseded = true;
        return view;
    }

    /** 标签页表单提交：必须携带服务端校验过的上下文标识、标签与版本；伪造租户头不能切换；失效/陈旧拒绝刷新。 */
    public SubmitResult submitForm(String token, String contextRef, String tabId, int expectedRevision,
                                   String forgedTenantHeader, Instant now) {
        ContextRecord ctx = requireUsableContext(contextRef, token, tabId, now);
        if (forgedTenantHeader != null && !forgedTenantHeader.isBlank() && !forgedTenantHeader.equals(ctx.tenantId)) {
            throw new GuardException("FORGED_TENANT_HEADER");
        }
        if (expectedRevision != ctx.revision) {
            throw new GuardException("CONTEXT_STALE");
        }
        return new SubmitResult(ctx.tenantId, ctx.subject, ctx.contextRef, ctx.revision, true);
    }

    /** 迟到响应落库：仅当原标签上下文仍有效且版本一致时生效，否则拒绝，避免旧响应串租户或覆盖新状态。 */
    public String applyLateResponse(String contextRef, String tabId, int expectedRevision, Instant now) {
        ContextRecord ctx = contexts.get(contextRef);
        if (ctx == null || ctx.superseded || !now.isBefore(ctx.expiresAt) || !ctx.tabId.equals(tabId)
                || ctx.revision != expectedRevision) {
            throw new GuardException("CONTEXT_STALE");
        }
        return ctx.tenantId;
    }

    /** 在可信上下文中执行：ThreadLocal 绑定当前请求态，finally 必然清理，异步/连接复用不串租户。 */
    public String runInContext(String contextRef, String token, String tabId, Instant now, Supplier<String> work) {
        ContextRecord ctx = requireUsableContext(contextRef, token, tabId, now);
        TrustedContext trusted = new TrustedContext(ctx.subject, ctx.poolId, ctx.tenantId, ctx.memberId, ctx.appId,
                ctx.contextRef, ctx.revision);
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
        members.put(memberId, new Member(memberId, subject, poolId, tenantId, orgId, disabled));
    }

    public void registerEntry(String entryId, String appId, String tenantId, String memberId, String orgId) {
        entries.put(entryId, new Entry(entryId, appId, tenantId, memberId, orgId));
    }

    /** 创建操作原键（初始 PROCESSING），用于模拟服务端异步处理与未知结果。 */
    public void startOperation(String actor, String tenantId, String action, String idemKey, Instant now, Duration ttl) {
        if (isBlank(actor) || isBlank(tenantId) || isBlank(action) || isBlank(idemKey) || now == null || ttl == null) {
            throw new GuardException("INVALID_INPUT");
        }
        operations.put(idemKey, new Operation(actor, tenantId, action, idemKey, "PROCESSING", null, now.plus(ttl)));
    }

    /** 推进原键状态：PROCESSING→APPLIED/FAILED/UNKNOWN，UNKNOWN→APPLIED/FAILED；终态与过期不可变。 */
    public ResultView advanceOperation(String actor, String tenantId, String action, String idemKey, String newState,
                                       String resultRef, Instant now) {
        Operation op = requireOperation(actor, tenantId, action, idemKey);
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
        op.state = newState;
        op.resultRef = "APPLIED".equals(newState) ? resultRef : null;
        return view(op, now);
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
            Entry entry = entries.get(entryId);
            if (entry == null) {
                throw new GuardException("ENTRY_FORBIDDEN");
            }
            if (!entry.tenantId().equals(tenantId) || !entry.memberId().equals(actor)) {
                throw new GuardException("WRONG_CALLER");
            }
        }
        Operation op = operations.get(idemKey);
        if (op == null) {
            for (Operation candidate : operations.values()) {
                if (candidate.actor.equals(actor) && candidate.tenantId.equals(tenantId) && candidate.action.equals(action)
                        && "UNKNOWN".equals(effectiveState(candidate, now))) {
                    // 原键结果未知时只能按原键对账，禁止换键重试造成重复执行
                    throw new GuardException("UNKNOWN_KEY_MUST_RECONCILE");
                }
            }
            throw new GuardException("RESULT_NOT_FOUND");
        }
        if (!op.actor.equals(actor) || !op.tenantId.equals(tenantId) || !op.action.equals(action)) {
            throw new GuardException("WRONG_CALLER");
        }
        return view(op, now);
    }

    private Operation requireOperation(String actor, String tenantId, String action, String idemKey) {
        Operation op = operations.get(idemKey);
        if (op == null) {
            throw new GuardException("RESULT_NOT_FOUND");
        }
        if (!op.actor.equals(actor) || !op.tenantId.equals(tenantId) || !op.action.equals(action)) {
            throw new GuardException("WRONG_CALLER");
        }
        return op;
    }

    private static String effectiveState(Operation op, Instant now) {
        if (TERMINAL.contains(op.state)) {
            // 已终结结果保留可查；未决结果超过保留期进入 EXPIRED 终态
            return op.state;
        }
        return now.isBefore(op.expiresAt) ? op.state : "EXPIRED";
    }

    private static ResultView view(Operation op, Instant now) {
        String state = effectiveState(op, now);
        boolean terminal = TERMINAL.contains(state);
        String ref = "APPLIED".equals(state) ? op.resultRef : null;
        return new ResultView(state, ref, terminal);
    }

    // ---------- 内部工具 ----------

    private ContextRecord requireUsableContext(String contextRef, String token, String tabId, Instant now) {
        if (isBlank(contextRef) || isBlank(tabId) || token == null || now == null) {
            throw new GuardException("INVALID_INPUT");
        }
        ContextRecord ctx = contexts.get(contextRef);
        if (ctx == null || ctx.superseded) {
            throw new GuardException("CONTEXT_STALE");
        }
        if (!now.isBefore(ctx.expiresAt)) {
            throw new GuardException("CONTEXT_EXPIRED");
        }
        if (!ctx.tabId.equals(tabId)) {
            throw new GuardException("TAB_MISMATCH");
        }
        Claims claims = verifyAccessToken(token, now, "openid", null);
        if (!ctx.subject.equals(claims.subject()) || !ctx.poolId.equals(claims.poolId())) {
            throw new GuardException("CONTEXT_FORBIDDEN");
        }
        return ctx;
    }

    private Member memberBySubject(String tenantId, String subject) {
        for (Member member : members.values()) {
            if (member.tenantId().equals(tenantId) && member.subject().equals(subject)) {
                return member;
            }
        }
        return null;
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
