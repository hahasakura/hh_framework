package hh.hhauthbffstarter.application;

import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P02 同源 BFF 会话聚合：服务端仅保存主体、池、展示名、CSRF 令牌与时限；
 * 访问令牌、ID 令牌、PKCE verifier 与客户端机密永不进入会话、Cookie、前端存储或日志。
 */
public final class BffSession {
    private static final SecureRandom RANDOM = new SecureRandom();

    private final String sessionId;
    private final String poolId;
    private final String subject;
    private final String displayName;
    private final Instant authTime;
    private final Instant createdAt;
    private final String csrfToken;
    private volatile Instant lastSeenAt;
    private volatile Instant expiresAt;
    private volatile boolean invalidated;
    /** 服务端凭据代次：登录与每次成功续期递增，用于拒绝迟到/落后续期结果覆盖新会话状态。 */
    private volatile int credentialRevision;

    private BffSession(String sessionId, String poolId, String subject, String displayName, Instant authTime,
                       Instant createdAt, Instant expiresAt, String csrfToken) {
        this.sessionId = sessionId;
        this.poolId = poolId;
        this.subject = subject;
        this.displayName = displayName;
        this.authTime = authTime;
        this.createdAt = createdAt;
        this.lastSeenAt = createdAt;
        this.expiresAt = expiresAt;
        this.csrfToken = csrfToken;
    }

    /** 创建新会话：生成不可猜的会话标识与 CSRF 令牌。 */
    public static BffSession create(String poolId, String subject, String displayName, Instant authTime,
                                    Instant now, Duration ttl) {
        return new BffSession(randomToken(32), poolId, subject, displayName == null ? "" : displayName, authTime,
                now, now.plus(ttl), randomToken(24));
    }

    /** 从服务端持久化存储恢复会话（仅由受信任的 SessionStore 适配器调用，禁止从 Cookie/前端字段恢复）。 */
    public static BffSession restore(String sessionId, String poolId, String subject, String displayName,
                                     Instant authTime, Instant createdAt, Instant lastSeenAt, Instant expiresAt,
                                     String csrfToken, boolean invalidated, int credentialRevision) {
        if (sessionId == null || sessionId.isBlank() || poolId == null || poolId.isBlank()
                || subject == null || subject.isBlank() || authTime == null || createdAt == null
                || lastSeenAt == null || expiresAt == null || csrfToken == null || csrfToken.isBlank()
                || credentialRevision < 0) {
            throw new IllegalArgumentException("invalid persisted session");
        }
        BffSession restored = new BffSession(sessionId, poolId, subject, displayName == null ? "" : displayName,
                authTime, createdAt, expiresAt, csrfToken);
        restored.lastSeenAt = lastSeenAt;
        restored.invalidated = invalidated;
        restored.credentialRevision = credentialRevision;
        return restored;
    }

    public String sessionId() {
        return sessionId;
    }

    public String poolId() {
        return poolId;
    }

    public String subject() {
        return subject;
    }

    public String displayName() {
        return displayName;
    }

    public Instant authTime() {
        return authTime;
    }

    public Instant createdAt() {
        return createdAt;
    }

    public Instant expiresAt() {
        return expiresAt;
    }

    public Instant lastSeenAt() {
        return lastSeenAt;
    }

    public String csrfToken() {
        return csrfToken;
    }

    public boolean invalidated() {
        return invalidated;
    }

    /** 会话是否已过期（到期时刻及之后视为过期）或已失效。 */
    public boolean expired(Instant now) {
        return invalidated || now == null || !now.isBefore(expiresAt);
    }

    /** 预置 H09 续期协同端口：仅在续期端口给出新到期时间时延长，且不允许缩短到当前时刻之前。 */
    public void extendTo(Instant newExpiresAt, Instant now) {
        if (newExpiresAt != null && newExpiresAt.isAfter(expiresAt)) {
            this.expiresAt = newExpiresAt;
        }
        this.lastSeenAt = now;
    }

    /** 当前服务端凭据代次：续期端口在其上做 CAS，迟到结果只能忽略。 */
    public int credentialRevision() {
        return credentialRevision;
    }

    /**
     * 应用续期结果：仅当会话未被撤销且凭据代次仍等于 baseRevision 时生效（防迟到覆盖），
     * 成功续期推进代次并只允许延长有效期。返回 false 表示结果已过时并被忽略。
     */
    public synchronized boolean applyRenewal(int baseRevision, Instant newExpiresAt, Instant now) {
        if (invalidated || credentialRevision != baseRevision) {
            return false;
        }
        if (newExpiresAt != null && newExpiresAt.isAfter(expiresAt)) {
            this.expiresAt = newExpiresAt;
        }
        this.lastSeenAt = now;
        this.credentialRevision = baseRevision + 1;
        return true;
    }

    public void invalidate() {
        this.invalidated = true;
    }

    /** 只读会话视图：供前端会话接口使用，不含令牌、verifier 或客户端机密。 */
    public Map<String, Object> publicView() {
        Map<String, Object> view = new java.util.LinkedHashMap<>();
        view.put("authenticated", true);
        view.put("subject", subject);
        view.put("displayName", displayName);
        view.put("poolId", poolId);
        view.put("expiresAt", expiresAt.toString());
        return view;
    }

    /** 常量时间比较 CSRF 令牌。 */
    public boolean csrfMatches(String candidate) {
        if (candidate == null) {
            return false;
        }
        return MessageDigest.isEqual(csrfToken.getBytes(java.nio.charset.StandardCharsets.UTF_8),
                candidate.getBytes(java.nio.charset.StandardCharsets.UTF_8));
    }

    private static String randomToken(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    /** 会话存储端口：生产环境由服务端会话存储实现，本 Starter 提供内存实现。 */
    public interface SessionStore {
        void save(BffSession session);

        Optional<BffSession> find(String sessionId);

        void remove(String sessionId);
    }

    /** 默认内存会话存储。 */
    public static final class InMemorySessionStore implements SessionStore {
        private final Map<String, BffSession> sessions = new ConcurrentHashMap<>();

        @Override
        public void save(BffSession session) {
            sessions.put(session.sessionId(), session);
        }

        @Override
        public Optional<BffSession> find(String sessionId) {
            return Optional.ofNullable(sessions.get(sessionId));
        }

        @Override
        public void remove(String sessionId) {
            sessions.remove(sessionId);
        }

        public int size() {
            return sessions.size();
        }
    }

    /**
     * H09 会话续期协同端口：生产运行由集成装配连接 H09 刷新族/共享会话；
     * KEEP 仅用于未接入续期的测试或本地场景，不代表真实续期能力。
     */
    public interface SessionRenewalPort {
        RenewalDecision renew(BffSession session, Instant now);

        /**
         * 登录成功后的服务端凭据登记钩子：续期实现把刷新族/令牌保存在服务端保险库（按会话标识），
         * 绝不写入 Cookie、前端存储、日志或会话公开视图。默认不启用。
         */
        default void issued(BffSession session, String accessToken, String refreshToken, String scope, Instant now) {
        }

        /** 退出/会话终结钩子：撤销共享会话、刷新族与访问令牌；默认无操作。 */
        default void ended(BffSession session, Instant now) {
        }

        SessionRenewalPort KEEP = new SessionRenewalPort() {
            @Override
            public RenewalDecision renew(BffSession session, Instant now) {
                return RenewalDecision.keep();
            }
        };
    }

    /**
     * 续期决策：区分 KEEP（无需续期/暂时故障保留）、RENEW（延长到期时间）、END（授权失效结束会话）。
     * reason 为脱敏枚举码，仅用于服务端审计日志。
     */
    public record RenewalDecision(Action action, Instant newExpiresAt, String reason) {
        public enum Action {
            KEEP, RENEW, END
        }

        public static RenewalDecision keep() {
            return new RenewalDecision(Action.KEEP, null, "KEEP");
        }

        public static RenewalDecision keep(String reason) {
            return new RenewalDecision(Action.KEEP, null, reason);
        }

        public static RenewalDecision renew(Instant newExpiresAt) {
            return new RenewalDecision(Action.RENEW, newExpiresAt, "RENEWED");
        }

        public static RenewalDecision renew(Instant newExpiresAt, String reason) {
            return new RenewalDecision(Action.RENEW, newExpiresAt, reason);
        }

        public static RenewalDecision end() {
            return new RenewalDecision(Action.END, null, "RENEWAL_REJECTED");
        }

        public static RenewalDecision end(String reason) {
            return new RenewalDecision(Action.END, null, reason);
        }
    }
}
