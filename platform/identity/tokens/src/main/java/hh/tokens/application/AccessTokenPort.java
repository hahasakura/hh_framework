package hh.tokens.application;

import java.time.Instant;

/**
 * H07 令牌域公开的访问令牌签发与撤销端口。
 * H09 刷新域等上游模块只经此端口复用正式签发能力：不复制 RS256 签发逻辑，不直接读写 oauth_token 表。
 * 签发记录、有效期、声明语义与撤销状态由 H07 本域事务维护。
 */
public interface AccessTokenPort {

    /**
     * 签发命令：范围必须来自原始授权且不得扩大；pool/subject/client 必须与签发端登记一致；
     * issueRef 为幂等关联标识（例如 refresh:&lt;familyId&gt;:&lt;generation&gt;），用于防止重复签发记录；
     * sessionRef 绑定共享会话，退出或撤销时按会话撤销访问令牌。
     */
    record IssueCommand(String issueRef, String poolId, String subject, String clientId, String scope,
                        String sessionRef, Instant now) {
    }

    /** 签发结果：返回访问令牌明文仅交给调用方响应，tokenHash 为 SHA-256 摘要（落库与对账只用摘要）。 */
    record IssuedAccessToken(String accessToken, String jti, String tokenType, long expiresIn, Instant expiresAt,
                             String scope, String audience, String tokenHash) {
    }

    /** 签发拒绝：reason 为稳定脱敏错误码，不携带令牌、密钥或异常细节。 */
    final class IssueRejected extends RuntimeException {
        private final String reason;

        public IssueRejected(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    /** 按正式契约签发并落库一枚访问令牌（RS256 at+jwt，携带 iss/sub/pool/aud/iat/exp/jti/client_id/scope/token_use）。 */
    IssuedAccessToken issue(IssueCommand command);

    /** 按 jti 撤销已签发访问令牌；幂等，仅作用于 access 类型 ACTIVE 记录。 */
    void revokeIssued(String jti, String reason, Instant now);

    /** 按会话撤销访问令牌（退出/会话失效）；仅作用于本池本会话，幂等。 */
    void revokeBySession(String poolId, String sessionRef, String reason, Instant now);
}
