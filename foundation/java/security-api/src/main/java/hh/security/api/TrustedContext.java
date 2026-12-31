package hh.security.api;

import java.time.Instant;
import java.util.Objects;
import java.util.regex.Pattern;

/**
 * 跨模块传播的可信上下文值对象。
 *
 * <p>只携带已核验的主体、池、租户、用途、版本与追踪标识，不携带密码、令牌或原始凭据。
 * USER 必须具有完整身份字段；SERVICE 只能携带服务身份相关字段，禁止伪装为用户。</p>
 */
public record TrustedContext(
        String requestId,
        String traceId,
        String appId,
        String entryId,
        String clientId,
        String issuer,
        String poolId,
        String userId,
        PrincipalKind principalKind,
        String tenantId,
        String memberId,
        String orgId,
        String purpose,
        long revision,
        String contextRef,
        Instant expiresAt) {

    private static final Pattern ID = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$");

    public TrustedContext {
        requireText(requestId, "requestId");
        requireText(traceId, "traceId");
        requireText(appId, "appId");
        requireText(entryId, "entryId");
        requireText(clientId, "clientId");
        requireText(purpose, "purpose");
        requireText(contextRef, "contextRef");
        Objects.requireNonNull(principalKind, "principalKind");
        Objects.requireNonNull(expiresAt, "expiresAt");
        if (revision < 0) {
            throw new IllegalArgumentException("INVALID_CONTEXT: revision must be >= 0");
        }
        if (principalKind == PrincipalKind.USER) {
            requireText(issuer, "issuer");
            requireId(poolId, "poolId");
            requireId(userId, "userId");
            requireId(tenantId, "tenantId");
            requireId(memberId, "memberId");
            requireId(orgId, "orgId");
        } else {
            if (hasText(issuer) || hasText(poolId) || hasText(userId)
                    || hasText(tenantId) || hasText(memberId) || hasText(orgId)) {
                throw new IllegalArgumentException("SERVICE_AS_USER_REJECTED: SERVICE context must not contain user fields");
            }
        }
    }

    /** 仅允许 USER 上下文进入用户会话与标签上下文流程。 */
    public void requireUser() {
        if (principalKind != PrincipalKind.USER) {
            throw new IllegalArgumentException("SERVICE_AS_USER_REJECTED");
        }
    }

    public boolean isUser() {
        return principalKind == PrincipalKind.USER;
    }

    private static void requireText(String value, String field) {
        if (!hasText(value)) {
            throw new IllegalArgumentException("INVALID_CONTEXT: " + field + " is required");
        }
    }

    private static void requireId(String value, String field) {
        requireText(value, field);
        if (!ID.matcher(value).matches()) {
            throw new IllegalArgumentException("INVALID_CONTEXT: " + field + " has invalid format");
        }
    }

    private static boolean hasText(String value) {
        return value != null && !value.isBlank();
    }
}
