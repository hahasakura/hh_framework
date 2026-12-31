package hh.accountweb.application;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.LongSupplier;

/**
 * H11 本人安全中心：按可信主体展示资料、设备、本人登录记录，接入改密、MFA 管理、
 * 当前应用与关联会话退出。退出后的响应一律不缓存，强制全设备撤销仍需独立高权限。
 * 纯 JDK 实现，时间由注入时钟提供，便于用确定性夹具验证近期验证窗口。
 */
public final class AccountWeb {
    /** 改密/变更因子要求的近期验证窗口（5 分钟）。 */
    public static final long RECENT_WINDOW_MS = 5 * 60_000L;
    /** 管理端口所需角色。 */
    public static final String ADMIN_ROLE = "identity:admin";
    /** 强制全设备撤销所需独立高权限角色。 */
    public static final String ALL_DEVICES_ROLE = "security:revoke-all";

    /** 业务拒绝原因码。 */
    public enum Denial {
        UNAUTHENTICATED, FORBIDDEN, FORGED_SUBJECT, REQUIRE_RECENT_VERIFICATION,
        WEAK_PASSWORD, INVALID_CREDENTIALS, NOT_FOUND
    }

    /** 会话退出范围。 */
    public enum LogoutScope { LOCAL, SSO, ALL_DEVICES }

    /** 业务拒绝异常。 */
    public static final class AccessDeniedException extends RuntimeException {
        private final Denial reason;

        public AccessDeniedException(Denial reason) {
            super(reason.name());
            this.reason = reason;
        }

        public Denial reason() {
            return reason;
        }
    }

    /** 可信主体：由服务端会话解析，不能由请求参数伪造。 */
    public record Actor(String pool, String subjectId, Set<String> roles) {
        public static Actor of(String pool, String subjectId, String... roles) {
            return new Actor(pool, subjectId, Set.of(roles));
        }

        public boolean hasRole(String role) {
            return roles.contains(role);
        }
    }

    /** 响应：安全中心响应统一携带 no-store 头，避免退出后后退看到缓存敏感数据。 */
    public record Response(int status, Map<String, String> headers, String body) {}

    /** 设备/当前应用视图。 */
    public record DeviceView(String sid, String clientId, String device) {}

    /** 管理端口可查的审计事件视图。 */
    public record AuditView(String id, String pool, String subjectId, String action, String outcome,
                            String detail, String requestId) {}

    private static final class Account {
        final String pool;
        final String subjectId;
        final String phone;
        final String displayName;
        String password;
        final Map<String, String> factors = new LinkedHashMap<>();

        Account(String pool, String subjectId, String phone, String displayName, String password) {
            this.pool = pool;
            this.subjectId = subjectId;
            this.phone = phone;
            this.displayName = displayName;
            this.password = password;
        }
    }

    private static final class Session {
        final String sid;
        final String token;
        final String pool;
        final String subjectId;
        final String ssoGroup;
        final String clientId;
        final String device;
        boolean active = true;

        Session(String sid, String token, String pool, String subjectId, String ssoGroup,
                String clientId, String device) {
            this.sid = sid;
            this.token = token;
            this.pool = pool;
            this.subjectId = subjectId;
            this.ssoGroup = ssoGroup;
            this.clientId = clientId;
            this.device = device;
        }
    }

    private final LongSupplier clock;
    private final Map<String, Account> accounts = new LinkedHashMap<>();
    private final Map<String, Session> sessionsByToken = new LinkedHashMap<>();
    private final Map<String, Session> sessionsBySid = new LinkedHashMap<>();
    private final Map<String, Set<String>> grantedRoles = new LinkedHashMap<>();
    private final List<AuditView> audits = new ArrayList<>();
    private int tokenSeq;
    private int auditSeq;

    public AccountWeb() {
        this(System::currentTimeMillis);
    }

    public AccountWeb(LongSupplier clock) {
        this.clock = Objects.requireNonNull(clock, "clock");
    }

    /** 合成账户登记（仅夹具入口）。 */
    public void registerAccount(String pool, String subjectId, String phone, String displayName, String password) {
        accounts.put(key(pool, subjectId), new Account(pool, subjectId, phone, displayName, password));
    }

    /** 授予管理/高权限角色（合成夹具入口，真实环境由授权域下发）。 */
    public void grantRole(String pool, String subjectId, String role) {
        grantedRoles.computeIfAbsent(key(pool, subjectId), k -> new java.util.LinkedHashSet<>()).add(role);
    }

    /** 校验凭据并创建会话，返回会话令牌。 */
    public String login(String pool, String subjectId, String password, String ssoGroup, String clientId, String device) {
        Account account = accounts.get(key(pool, subjectId));
        if (account == null || !account.password.equals(password)) {
            throw new AccessDeniedException(Denial.INVALID_CREDENTIALS);
        }
        String sid = "sid-" + (++tokenSeq);
        String token = "tok-" + tokenSeq;
        Session session = new Session(sid, token, pool, subjectId, ssoGroup, clientId, device);
        sessionsByToken.put(token, session);
        sessionsBySid.put(sid, session);
        audit(pool, subjectId, "LOGIN_SUCCESS", "ALLOWED", "client=" + clientId, "login");
        return token;
    }

    /** 由当前会话令牌解析可信主体；失效会话一律未认证。 */
    public Actor authenticate(String token) {
        Session session = token == null ? null : sessionsByToken.get(token);
        if (session == null || !session.active) {
            throw new AccessDeniedException(Denial.UNAUTHENTICATED);
        }
        return new Actor(session.pool, session.subjectId,
                Set.copyOf(grantedRoles.getOrDefault(key(session.pool, session.subjectId), Set.of())));
    }

    /** 本人安全中心主页：仅返回本人池内主体的资料、设备与本人登录记录；伪造主体直接拒绝并留痕。 */
    public Response overview(String token, String claimedSubject) {
        Actor actor = authenticate(token);
        if (claimedSubject != null && !claimedSubject.equals(actor.subjectId())) {
            audit(actor.pool(), actor.subjectId(), "OVERVIEW_FORGED_SUBJECT", "DENIED",
                    "claimed=" + claimedSubject, "overview");
            throw new AccessDeniedException(Denial.FORGED_SUBJECT);
        }
        Account account = accounts.get(key(actor.pool(), actor.subjectId()));
        if (account == null) {
            throw new AccessDeniedException(Denial.NOT_FOUND);
        }
        String devices = devicesJson(actor.pool(), actor.subjectId());
        long loginCount = audits.stream().filter(a -> a.pool().equals(actor.pool())
                && a.subjectId().equals(actor.subjectId()) && a.action().equals("LOGIN_SUCCESS")).count();
        String body = "{\"displayName\":\"" + account.displayName + "\",\"phoneMasked\":\"" + mask(account.phone)
                + "\",\"devices\":" + devices + ",\"loginRecords\":" + loginCount + "}";
        return new Response(200, noStoreHeaders(), body);
    }

    /** 管理端口：仅持身份管理角色可查询指定池主体的设备列表，越权拒绝并留痕。 */
    public Response adminDevices(String token, String pool, String subjectId) {
        Actor actor = authenticate(token);
        if (!actor.hasRole(ADMIN_ROLE)) {
            audit(actor.pool(), actor.subjectId(), "ADMIN_DEVICES", "DENIED", "target=" + pool + "/" + subjectId, "admin");
            throw new AccessDeniedException(Denial.FORBIDDEN);
        }
        audit(actor.pool(), actor.subjectId(), "ADMIN_DEVICES", "ALLOWED", "target=" + pool + "/" + subjectId, "admin");
        return new Response(200, noStoreHeaders(), devicesJson(pool, subjectId));
    }

    /** 改密：核对旧密码与近期验证；成功后旧会话全部失效并写入审计。 */
    public Response changePassword(String token, String oldPassword, String newPassword, long lastVerifiedAtMs,
                                   String requestId) {
        Actor actor = authenticate(token);
        Account account = accounts.get(key(actor.pool(), actor.subjectId()));
        if (account == null) {
            throw new AccessDeniedException(Denial.NOT_FOUND);
        }
        if (!account.password.equals(oldPassword)) {
            audit(actor.pool(), actor.subjectId(), "PASSWORD_CHANGE", "DENIED", "bad_old_password", requestId);
            throw new AccessDeniedException(Denial.INVALID_CREDENTIALS);
        }
        if (newPassword == null || newPassword.length() < 10) {
            throw new AccessDeniedException(Denial.WEAK_PASSWORD);
        }
        if (!recentVerified(lastVerifiedAtMs)) {
            audit(actor.pool(), actor.subjectId(), "PASSWORD_CHANGE", "DENIED", "recent_verification_required", requestId);
            throw new AccessDeniedException(Denial.REQUIRE_RECENT_VERIFICATION);
        }
        account.password = newPassword;
        int invalidated = invalidateSessions(actor.pool(), actor.subjectId());
        audit(actor.pool(), actor.subjectId(), "PASSWORD_CHANGED", "ALLOWED",
                "sessionsInvalidated=" + invalidated, requestId);
        return new Response(200, noStoreHeaders(), "{\"changed\":true}");
    }

    /** 绑定/变更 MFA 因子：要求近期验证，成功后旧会话失效并写入审计。 */
    public Response enrollFactor(String token, String factorType, long lastVerifiedAtMs, String requestId) {
        Actor actor = authenticate(token);
        Account account = accounts.get(key(actor.pool(), actor.subjectId()));
        if (account == null) {
            throw new AccessDeniedException(Denial.NOT_FOUND);
        }
        if (!recentVerified(lastVerifiedAtMs)) {
            audit(actor.pool(), actor.subjectId(), "FACTOR_ENROLL", "DENIED", "recent_verification_required", requestId);
            throw new AccessDeniedException(Denial.REQUIRE_RECENT_VERIFICATION);
        }
        String factorId = "mfa-" + (++tokenSeq);
        account.factors.put(factorId, factorType);
        int invalidated = invalidateSessions(actor.pool(), actor.subjectId());
        audit(actor.pool(), actor.subjectId(), "FACTOR_ENROLLED", "ALLOWED",
                "factor=" + factorType + ";sessionsInvalidated=" + invalidated, requestId);
        return new Response(200, noStoreHeaders(), "{\"factorId\":\"" + factorId + "\"}");
    }

    /** 关闭 MFA 因子：要求近期验证、因子存在；成功后旧会话失效并写入审计。 */
    public Response disableFactor(String token, String factorId, long lastVerifiedAtMs, String requestId) {
        Actor actor = authenticate(token);
        Account account = accounts.get(key(actor.pool(), actor.subjectId()));
        if (account == null || !account.factors.containsKey(factorId)) {
            throw new AccessDeniedException(Denial.NOT_FOUND);
        }
        if (!recentVerified(lastVerifiedAtMs)) {
            audit(actor.pool(), actor.subjectId(), "FACTOR_DISABLE", "DENIED", "recent_verification_required", requestId);
            throw new AccessDeniedException(Denial.REQUIRE_RECENT_VERIFICATION);
        }
        account.factors.remove(factorId);
        int invalidated = invalidateSessions(actor.pool(), actor.subjectId());
        audit(actor.pool(), actor.subjectId(), "FACTOR_DISABLED", "ALLOWED",
                "factorId=" + factorId + ";sessionsInvalidated=" + invalidated, requestId);
        return new Response(200, noStoreHeaders(), "{\"disabled\":true}");
    }

    /** 退出：本端/同一 SSO 关联组/全设备（需要独立高权限）。退出响应不缓存。 */
    public Response logout(String token, LogoutScope scope, String requestId) {
        Actor actor = authenticate(token);
        Session current = sessionsByToken.get(token);
        int revoked;
        switch (scope) {
            case LOCAL -> {
                current.active = false;
                revoked = 1;
            }
            case SSO -> revoked = revokeMatching(actor.pool(), actor.subjectId(), current.ssoGroup);
            case ALL_DEVICES -> {
                if (!actor.hasRole(ALL_DEVICES_ROLE)) {
                    audit(actor.pool(), actor.subjectId(), "LOGOUT", "DENIED", "all_devices_requires_privilege", requestId);
                    throw new AccessDeniedException(Denial.FORBIDDEN);
                }
                revoked = invalidateSessions(actor.pool(), actor.subjectId());
            }
            default -> throw new IllegalArgumentException("unknown scope");
        }
        audit(actor.pool(), actor.subjectId(), "LOGOUT", "ALLOWED", "scope=" + scope + ";revoked=" + revoked, requestId);
        return new Response(200, noStoreHeaders(), "{\"loggedOut\":true,\"scope\":\"" + scope + "\"}");
    }

    /** 管理端口：按池与主体查询审计，仅身份管理角色可用。 */
    public List<AuditView> adminAudits(String token, String pool, String subjectId) {
        Actor actor = authenticate(token);
        if (!actor.hasRole(ADMIN_ROLE)) {
            throw new AccessDeniedException(Denial.FORBIDDEN);
        }
        List<AuditView> result = new ArrayList<>();
        for (AuditView event : audits) {
            if (event.pool().equals(pool) && event.subjectId().equals(subjectId)) {
                result.add(event);
            }
        }
        return result;
    }

    /** no-store 响应头：退出或后退时浏览器不展示缓存的敏感数据。 */
    public static Map<String, String> noStoreHeaders() {
        return Map.of("Cache-Control", "no-store, no-cache, must-revalidate",
                "Pragma", "no-cache", "Expires", "0");
    }

    private boolean recentVerified(long lastVerifiedAtMs) {
        return clock.getAsLong() - lastVerifiedAtMs <= RECENT_WINDOW_MS && lastVerifiedAtMs <= clock.getAsLong();
    }

    private int invalidateSessions(String pool, String subjectId) {
        int revoked = 0;
        for (Session session : sessionsByToken.values()) {
            if (session.active && session.pool.equals(pool) && session.subjectId.equals(subjectId)) {
                session.active = false;
                revoked++;
            }
        }
        return revoked;
    }

    private int revokeMatching(String pool, String subjectId, String ssoGroup) {
        int revoked = 0;
        for (Session session : sessionsByToken.values()) {
            if (session.active && session.pool.equals(pool) && session.subjectId.equals(subjectId)
                    && session.ssoGroup.equals(ssoGroup)) {
                session.active = false;
                revoked++;
            }
        }
        return revoked;
    }

    private String devicesJson(String pool, String subjectId) {
        StringBuilder sb = new StringBuilder("[");
        boolean first = true;
        for (Session session : sessionsBySid.values()) {
            if (session.active && session.pool.equals(pool) && session.subjectId.equals(subjectId)) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                sb.append("{\"sid\":\"").append(session.sid).append("\",\"clientId\":\"")
                        .append(session.clientId).append("\",\"device\":\"").append(session.device).append("\"}");
            }
        }
        return sb.append(']').toString();
    }

    private void audit(String pool, String subjectId, String action, String outcome, String detail, String requestId) {
        audits.add(new AuditView("audit-" + (++auditSeq), pool, subjectId, action, outcome, detail, requestId));
    }

    private static String key(String pool, String subjectId) {
        return pool + "\u0000" + subjectId;
    }

    private static String mask(String phone) {
        if (phone == null || phone.length() < 7) {
            return "***";
        }
        return phone.substring(0, 3) + "****" + phone.substring(phone.length() - 2);
    }
}
