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

    /** 预置 H09 会话续期协同端口：默认保持原到期时间，由后续 H09 任务提供实现。 */
    public interface SessionRenewalPort {
        RenewalDecision renew(BffSession session, Instant now);

        SessionRenewalPort KEEP = (session, now) -> RenewalDecision.keep();
    }

    public record RenewalDecision(Action action, Instant newExpiresAt) {
        public enum Action {
            KEEP, RENEW, END
        }

        public static RenewalDecision keep() {
            return new RenewalDecision(Action.KEEP, null);
        }

        public static RenewalDecision renew(Instant newExpiresAt) {
            return new RenewalDecision(Action.RENEW, newExpiresAt);
        }

        public static RenewalDecision end() {
            return new RenewalDecision(Action.END, null);
        }
    }
}
