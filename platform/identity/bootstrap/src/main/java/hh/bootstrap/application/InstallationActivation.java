package hh.bootstrap.application;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * P13 首位管理员安全激活与引导恢复（V3-A06/V3-D05）：MFA 过期/重放拒绝与补充认证、换班旧身份失效；
 * 双副本并发续期仅一次有效，重用旧刷新令牌整族撤销并留审计且不影响其他用户；
 * 机器身份不能打开用户页面、用户令牌不能替代内部授权、撤销后禁止调用；
 * 两端并发激活仅一个成功，过期/重放/升级重跑不得创建第二管理员，激活后引导身份不可用，失败不留下可重复领取的高权凭证。
 */
public final class InstallationActivation {
    public static final class ActivationException extends RuntimeException {
        private final String reason;
        public ActivationException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    private record Challenge(String id, String user, String code, Instant expiresAt, boolean used) {
        Challenge use() { return new Challenge(id, user, code, expiresAt, true); }
    }

    private static final class Family {
        String user;
        long generation = 1;
        String currentRefresh;
        String sessionState = "ACTIVE";
        boolean revoked = false;
    }

    private final Map<String, Challenge> challenges = new LinkedHashMap<>();
    private final Map<String, String> sessions = new LinkedHashMap<>();
    private final Map<String, String> sessionShifts = new LinkedHashMap<>();
    private final Map<String, Family> families = new LinkedHashMap<>();
    private final Map<String, String> refreshIndex = new LinkedHashMap<>();
    private final Map<String, String> everIssued = new LinkedHashMap<>();
    private final List<String> audits = new ArrayList<>();
    private final Set<String> authorizedInternalOps = new LinkedHashSet<>();
    private final Set<String> revokedTokens = new LinkedHashSet<>();
    private String activationToken;
    private Instant activationExpires;
    private boolean bootstrapClosed = false;
    private String adminName;
    private final List<String> activationFailures = new ArrayList<>();
    private int seq = 0;

    public synchronized String createMfaChallenge(String user, String code, Instant now, Duration ttl) {
        if (blank(user) || blank(code) || now == null || ttl == null || ttl.isNegative()) {
            throw new ActivationException("INVALID_INPUT");
        }
        String id = "mfa-" + (++seq);
        challenges.put(id, new Challenge(id, user, code, now.plus(ttl), false));
        return id;
    }

    /** MFA 校验：过期或重放挑战拒绝；成功后可进入高要求入口。 */
    public synchronized boolean verifyMfa(String challengeId, String code, Instant now) {
        Challenge c = challenges.get(challengeId);
        if (c == null) throw new ActivationException("MFA_UNKNOWN");
        if (!now.isBefore(c.expiresAt())) throw new ActivationException("MFA_EXPIRED");
        if (c.used()) throw new ActivationException("MFA_REPLAY");
        if (!c.code().equals(code)) throw new ActivationException("MFA_INVALID");
        challenges.put(challengeId, c.use());
        return true;
    }

    /** 普通会话访问高要求入口触发补充认证；换班后旧身份失效。 */
    public synchronized String requireHighSecurity(String user, String sessionId, String shift, boolean mfaVerified) {
        String state = sessions.get(sessionId);
        if (state == null) throw new ActivationException("NO_SESSION");
        if (!Objects.equals(sessionShifts.get(sessionId), shift)) throw new ActivationException("SHIFT_ENDED");
        if (!"ACTIVE".equals(state)) throw new ActivationException("SESSION_REVOKED");
        if (!mfaVerified) throw new ActivationException("STEP_UP_REQUIRED");
        return "ALLOW";
    }

    public synchronized String createSession(String user, String shift, String refreshToken) {
        String sid = "sess-" + (++seq);
        sessions.put(sid, "ACTIVE");
        sessionShifts.put(sid, shift);
        Family f = new Family();
        f.user = user; f.currentRefresh = refreshToken; f.sessionState = "ACTIVE";
        families.put(user, f);
        refreshIndex.put(refreshToken, user);
        everIssued.put(refreshToken, user);
        // 登记家族曾签发的令牌，供旧令牌重用检测定位并撤销整族
        issuedTokens.computeIfAbsent(user, k -> new LinkedHashSet<>()).add(refreshToken);
        return sid;
    }

    /** 双副本并发续期：仅一次有效刷新；重用旧令牌整族撤销、旧会话失效并审计，其他用户不受影响。 */
    public synchronized String refresh(String token, Instant now) {
        String user = refreshIndex.get(token);
        if (user == null) {
            String owner = everIssued.get(token);
            if (owner != null) {
                Family old = families.get(owner);
                if (old != null && !old.revoked) revokeFamily(old, "REUSED_REFRESH_TOKEN");
                throw new ActivationException("TOKEN_REUSED");
            }
            throw new ActivationException("INVALID_REFRESH_TOKEN");
        }
        Family f = families.get(user);
        if (f.revoked) throw new ActivationException("FAMILY_REVOKED");
        if (!f.currentRefresh.equals(token)) {
            revokeFamily(f, "REUSED_REFRESH_TOKEN");
            throw new ActivationException("TOKEN_REUSED");
        }
        String next = "rt-" + user + "-" + (f.generation + 1) + "-" + (++seq);
        refreshIndex.remove(token); // 旧令牌变为已失效，再次使用即重用
        f.generation++;
        f.currentRefresh = next;
        refreshIndex.put(next, user);
        everIssued.put(next, user);
        issuedTokens.computeIfAbsent(user, k -> new LinkedHashSet<>()).add(next);
        return next;
    }

    /** 检测到旧刷新令牌重用时撤销整族与旧会话；其他用户族不受影响。 */
    public synchronized void detectReuse(String oldToken, Instant now) {
        String user = refreshIndex.get(oldToken);
        if (user != null) return; // 仍有效不算重用
        // 已失效令牌：找到对应家族（按用户名前缀无法定位时遍历已知用户当前令牌非 oldToken 的族）
        for (Family f : families.values()) {
            if (!f.currentRefresh.equals(oldToken) && tokensEverIssuedContain(f, oldToken)) {
                revokeFamily(f, "REUSED_REFRESH_TOKEN");
                return;
            }
        }
    }

    public synchronized boolean refreshAllowedForUser(String user) {
        Family f = families.get(user);
        return f != null && !f.revoked && "ACTIVE".equals(f.sessionState);
    }

    public synchronized String tryRefreshAndRevokeOnReuse(String token, Instant now) {
        String user = refreshIndexOfToken(token);
        if (user == null) {
            revokeByOldToken(token);
            throw new ActivationException("TOKEN_REUSED");
        }
        return refresh(token, now);
    }

    public synchronized void revokeSession(String user) {
        Family f = families.get(user);
        if (f != null) revokeFamily(f, "SESSION_REVOKED");
    }

    /** 机器身份不能打开用户页面；用户令牌不能替代内部授权；撤销后禁止调用。 */
    public synchronized String openUserPage(String tokenType, String token, Instant now) {
        if (revokedTokens.contains(token)) throw new ActivationException("REVOKED");
        if (!"user".equals(tokenType)) throw new ActivationException("MACHINE_CANNOT_OPEN_USER_PAGE");
        return "USER_PAGE";
    }

    public synchronized String internalAuthorize(String tokenType, String token, String op, Instant now) {
        if (revokedTokens.contains(token)) throw new ActivationException("REVOKED");
        if (!"service".equals(tokenType)) throw new ActivationException("USER_TOKEN_CANNOT_REPLACE_INTERNAL");
        if (!authorizedInternalOps.contains(op)) throw new ActivationException("FORBIDDEN_INTERNAL_OP");
        return "ALLOW";
    }

    public synchronized void authorizeInternalOp(String op) { authorizedInternalOps.add(op); }
    public synchronized void revokeToken(String token) { revokedTokens.add(token); }
    public synchronized List<String> audits() { return List.copyOf(audits); }

    /** 生成引导激活凭据：一次性、有期限；激活成功后引导身份不可用；失败不留下可重复领取的高权凭证。 */
    public synchronized String beginActivation(Instant now, Duration ttl) {
        if (bootstrapClosed) throw new ActivationException("BOOTSTRAP_CLOSED");
        if (activationToken != null && now.isBefore(activationExpires)) {
            return activationToken;
        }
        activationToken = "act-" + (++seq) + "-" + now.toEpochMilli();
        activationExpires = now.plus(ttl);
        return activationToken;
    }

    /** 两端并发激活仅一个成功；过期、重放、升级重跑不得创建第二管理员；失败作废高权凭据。 */
    public synchronized String activate(String token, String candidateAdmin, Instant now) {
        if (bootstrapClosed || adminName != null) {
            activationToken = null;
            throw new ActivationException("SECOND_ADMIN_FORBIDDEN");
        }
        if (activationToken == null || !activationToken.equals(token)) {
            throw new ActivationException("ACTIVATION_REPLAYED");
        }
        if (!now.isBefore(activationExpires)) {
            activationToken = null; // 过期失败后不留下可重复领取的高权凭证
            activationFailures.add("EXPIRED");
            throw new ActivationException("ACTIVATION_EXPIRED");
        }
        if (blank(candidateAdmin)) {
            activationToken = null;
            activationFailures.add("INVALID_ADMIN");
            throw new ActivationException("INVALID_INPUT");
        }
        activationToken = null;
        adminName = candidateAdmin;
        bootstrapClosed = true;
        return adminName;
    }

    public synchronized boolean bootstrapAvailable() { return !bootstrapClosed; }
    public synchronized String adminName() { return adminName; }
    public synchronized List<String> activationFailures() { return List.copyOf(activationFailures); }

    private void revokeFamily(Family f, String reason) {
        f.revoked = true;
        f.sessionState = "REVOKED";
        audits.add(reason + ":" + f.user);
    }

    private String refreshIndexOfToken(String token) {
        return refreshIndex.get(token);
    }

    private final Map<String, Set<String>> issuedTokens = new LinkedHashMap<>();

    private boolean tokensEverIssuedContain(Family f, String token) {
        // 记录每个家族曾签发过的令牌（初始令牌在 createSession 时登记）
        return issuedTokens.getOrDefault(f.user, Set.of()).contains(token);
    }

    private void revokeByOldToken(String oldToken) {
        for (Map.Entry<String, Set<String>> e : issuedTokens.entrySet()) {
            if (e.getValue().contains(oldToken)) {
                Family f = families.get(e.getKey());
                if (f != null && !f.revoked) revokeFamily(f, "REUSED_REFRESH_TOKEN");
                return;
            }
        }
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
