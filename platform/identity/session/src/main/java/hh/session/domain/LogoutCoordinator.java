package hh.session.domain;

import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * P16 退出协调器：区分本端退出、同一 SSO 关联会话退出与池内全设备撤销。
 * 只依赖 JDK，所有方法使用合成主体/会话数据；持久状态放在共享 {@link Store} 中，
 * 重建协调器实例（模拟 Pod 重建）不会恢复已撤销会话。
 */
public final class LogoutCoordinator {
    /** 全设备撤销需要的独立高权限角色。 */
    public static final String ALL_DEVICES_ROLE = "security:revoke-all";

    /** 退出范围：仅本端、同一 SSO 关联会话、池内该主体所有设备。 */
    public enum Scope { LOCAL, SSO, ALL_DEVICES }

    /** 业务拒绝原因码。 */
    public enum Denial {
        NOT_FOUND, FORBIDDEN, PRIVILEGE_REQUIRED, UNREGISTERED_CALLBACK, INVALID_REDIRECT,
        INVALID_NOTIFICATION, CSRF_FAILED, CONFIRMATION_REQUIRED, INVALID_CLIENT
    }

    /** 逐端退出通知状态。 */
    public enum NotificationState { CONFIRMED, PENDING, RETRY }

    /** 后台退出通知处理结果。 */
    public enum NotificationOutcome { ACCEPTED, DUPLICATE, STALE_IGNORED }

    /** 业务拒绝异常。 */
    public static final class LogoutException extends RuntimeException {
        private final Denial reason;

        public LogoutException(Denial reason) {
            super(reason.name());
            this.reason = reason;
        }

        public Denial reason() {
            return reason;
        }
    }

    /** 可信主体：来自服务端操作上下文；同手机号在不同池、同名部门之间不合并。 */
    public record Principal(String pool, String subjectId, String phone, String department, Set<String> roles) {
        public static Principal of(String pool, String subjectId, String phone, String department) {
            return new Principal(pool, subjectId, phone, department, Set.of());
        }

        /** 附加角色，返回新的可信主体。 */
        public Principal withRole(String role) {
            Set<String> next = new HashSet<>(roles == null ? Set.of() : roles);
            next.add(role);
            return new Principal(pool, subjectId, phone, department, Set.copyOf(next));
        }

        public boolean hasRole(String role) {
            return roles != null && roles.contains(role);
        }
    }

    /** 预登记的退出回调（客户端、签发方、受众、回调地址）。 */
    public record Callback(String clientId, String issuer, String audience, URI redirectUri) {}

    /** 后台退出通知：携带签发方、受众、主体与会话代数绑定。 */
    public record LogoutNotification(String eventId, String clientId, String issuer, String audience,
                                     String pool, String subjectId, String sidHash, int generation) {}

    /** 个人中心会话视图（不暴露令牌等敏感值）。 */
    public record SessionView(String sidHash, String deviceId, String clientId, int generation) {}

    /** 退出回执：逐端确认与待重试数量；存在未确认端时不得报告全部成功。 */
    public record Receipt(String receiptId, Scope scope, int pending, int confirmed, List<String> pendingEndpoints) {
        public boolean allConfirmed() {
            return pending == 0;
        }

        public String status() {
            return allConfirmed() ? "COMPLETE" : "PARTIAL";
        }
    }

    /** OI09 结束会话结果：仅在合法回调时返回跳转地址。 */
    public record EndSessionResult(String redirectUrl, Receipt receipt) {}

    /** OI08 令牌撤销响应：不暴露令牌存活性。 */
    public record RevokeResponse(int status, String body) {}

    /** 可注入的通知通道，返回 false 表示该端暂未确认。 */
    @FunctionalInterface
    public interface Notifier {
        boolean deliver(LogoutNotification notification);
    }

    /** 会话记录：持有 BFF 会话、Cookie、令牌与授权关联。 */
    public static final class Session {
        private final String sidHash;
        private final String pool;
        private final String phone;
        private final String subjectId;
        private final String department;
        private final String ssoGroup;
        private final String clientId;
        private final String deviceId;
        private final int generation;
        private String bffSessionId;
        private String cookieName;
        private String tokenRef;
        private final Set<String> grants = new HashSet<>();
        private boolean active = true;

        Session(String sidHash, String pool, String phone, String subjectId, String department, String ssoGroup,
                String clientId, String deviceId, int generation, String bffSessionId, String cookieName,
                String tokenRef, Set<String> grants) {
            this.sidHash = sidHash;
            this.pool = pool;
            this.phone = phone;
            this.subjectId = subjectId;
            this.department = department;
            this.ssoGroup = ssoGroup;
            this.clientId = clientId;
            this.deviceId = deviceId;
            this.generation = generation;
            this.bffSessionId = bffSessionId;
            this.cookieName = cookieName;
            this.tokenRef = tokenRef;
            if (grants != null) {
                this.grants.addAll(grants);
            }
        }

        public String sidHash() { return sidHash; }
        public String pool() { return pool; }
        public String phone() { return phone; }
        public String subjectId() { return subjectId; }
        public String department() { return department; }
        public String ssoGroup() { return ssoGroup; }
        public String clientId() { return clientId; }
        public String deviceId() { return deviceId; }
        public int generation() { return generation; }
        public boolean active() { return active; }
        public String bffSessionId() { return bffSessionId; }
        public String cookieName() { return cookieName; }
        public String tokenRef() { return tokenRef; }
        public Set<String> activeGrants() { return Set.copyOf(grants); }
    }

    /** 逐端通知状态记录。 */
    static final class Endpoint {
        final LogoutNotification notification;
        NotificationState state;
        int attempts;

        Endpoint(LogoutNotification notification, NotificationState state) {
            this.notification = notification;
            this.state = state;
            this.attempts = 1;
        }
    }

    /** 持久状态容器：多个协调器实例（重建 Pod）共享同一份权威状态。 */
    public static final class Store {
        final Map<String, Session> sessions = new LinkedHashMap<>();
        final Map<String, String> tokenOwner = new LinkedHashMap<>();
        final Map<String, Callback> callbacks = new LinkedHashMap<>();
        final Map<String, String> clientSecrets = new LinkedHashMap<>();
        final Set<String> processedEvents = new HashSet<>();
        final Map<String, Map<String, Endpoint>> receipts = new LinkedHashMap<>();
        final Map<String, Scope> receiptScopes = new LinkedHashMap<>();
        int receiptSeq;
    }

    private final Store store;
    private final Notifier notifier;

    public LogoutCoordinator() {
        this(new Store(), n -> true);
    }

    public LogoutCoordinator(Store store) {
        this(store, n -> true);
    }

    public LogoutCoordinator(Store store, Notifier notifier) {
        this.store = Objects.requireNonNull(store, "store");
        this.notifier = Objects.requireNonNull(notifier, "notifier");
    }

    /** 登记认证客户端凭据（OI08 使用）；密钥错误或未知客户端均拒绝。 */
    public void registerClient(String clientId, String clientSecret) {
        store.clientSecrets.put(clientId, clientSecret);
    }

    /** 预登记退出回调：仅接受无用户信息的 https 地址，地址非法直接拒绝。 */
    public void registerCallback(String clientId, String issuer, String audience, String redirectUri) {
        if (clientId == null || issuer == null || audience == null || redirectUri == null) {
            throw new LogoutException(Denial.INVALID_REDIRECT);
        }
        URI uri;
        try {
            uri = URI.create(redirectUri);
        } catch (IllegalArgumentException e) {
            throw new LogoutException(Denial.INVALID_REDIRECT);
        }
        if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getUserInfo() != null
                || uri.getFragment() != null) {
            throw new LogoutException(Denial.INVALID_REDIRECT);
        }
        store.callbacks.put(clientId, new Callback(clientId, issuer, audience, uri));
    }

    /** 登录并登记会话（合成夹具入口）。 */
    public Session login(String pool, String phone, String subjectId, String department, String ssoGroup,
                         String clientId, String deviceId, int generation, String bffSessionId,
                         String cookieName, String tokenRef, Set<String> grants) {
        Session session = new Session("sid-" + pool + "-" + subjectId + "-" + deviceId + "-" + generation,
                pool, phone, subjectId, department, ssoGroup, clientId, deviceId, generation,
                bffSessionId, cookieName, tokenRef, grants);
        store.sessions.put(session.sidHash(), session);
        if (tokenRef != null) {
            store.tokenOwner.put(tokenRef, session.sidHash());
        }
        return session;
    }

    /** 只读查询会话（不存在返回 null）。 */
    public Session find(String sidHash) {
        return store.sessions.get(sidHash);
    }

    public boolean isActive(String sidHash) {
        Session session = store.sessions.get(sidHash);
        return session != null && session.active;
    }

    /** 本端退出：只撤销该端会话，同 SSO 组的其他端保持可用。 */
    public Receipt logoutLocal(Principal actor, String sidHash, String returnKey) {
        Session session = requireOwned(actor, sidHash);
        return dispatch(Scope.LOCAL, List.of(session));
    }

    /** 单点退出：只清理同一 SSO 关联组的会话，逐端记录确认/重试。 */
    public Receipt logoutSso(Principal actor, String sidHash, String returnKey) {
        Session session = requireOwned(actor, sidHash);
        if (!store.callbacks.containsKey(session.clientId())) {
            throw new LogoutException(Denial.UNREGISTERED_CALLBACK);
        }
        List<Session> targets = new ArrayList<>();
        for (Session s : store.sessions.values()) {
            if (s.active && s.pool().equals(session.pool()) && s.subjectId().equals(session.subjectId())
                    && s.ssoGroup().equals(session.ssoGroup())) {
                targets.add(s);
            }
        }
        return dispatch(Scope.SSO, targets);
    }

    /** 全设备撤销：要求独立高权限，只影响目标池内该主体，不越池影响同手机号的其他主体。 */
    public Receipt revokeAllDevices(Principal actor, String targetPool, String targetSubjectId, String returnKey) {
        if (actor == null || !actor.hasRole(ALL_DEVICES_ROLE)) {
            throw new LogoutException(Denial.PRIVILEGE_REQUIRED);
        }
        List<Session> targets = new ArrayList<>();
        for (Session s : store.sessions.values()) {
            if (s.active && s.pool().equals(targetPool) && s.subjectId().equals(targetSubjectId)) {
                targets.add(s);
            }
        }
        return dispatch(Scope.ALL_DEVICES, targets);
    }

    /** 个人中心会话查询：只能查看本人会话，越权拒绝。 */
    public List<SessionView> listSessions(Principal actor, String targetPool, String targetSubjectId) {
        if (actor == null || !actor.pool().equals(targetPool) || !actor.subjectId().equals(targetSubjectId)) {
            throw new LogoutException(Denial.FORBIDDEN);
        }
        List<SessionView> views = new ArrayList<>();
        for (Session s : store.sessions.values()) {
            if (s.active && s.pool().equals(actor.pool()) && s.subjectId().equals(actor.subjectId())) {
                views.add(new SessionView(s.sidHash(), s.deviceId(), s.clientId(), s.generation()));
            }
        }
        return views;
    }

    /** 重试未确认端的退出通知，返回更新后的回执。 */
    public Receipt retryNotifications(String receiptId) {
        Map<String, Endpoint> endpoints = store.receipts.get(receiptId);
        if (endpoints == null) {
            throw new LogoutException(Denial.NOT_FOUND);
        }
        for (Endpoint endpoint : endpoints.values()) {
            if (endpoint.state != NotificationState.CONFIRMED) {
                endpoint.attempts++;
                boolean delivered = store.callbacks.containsKey(endpoint.notification.clientId())
                        && notifier.deliver(endpoint.notification);
                endpoint.state = delivered ? NotificationState.CONFIRMED : NotificationState.RETRY;
            }
        }
        return buildReceipt(receiptId, store.receiptScopes.get(receiptId), endpoints);
    }

    /** 查看回执当前各端通知状态与尝试次数。 */
    public Map<String, Integer> endpointAttempts(String receiptId) {
        Map<String, Endpoint> endpoints = store.receipts.get(receiptId);
        Map<String, Integer> result = new LinkedHashMap<>();
        if (endpoints != null) {
            endpoints.forEach((key, value) -> result.put(key, value.attempts));
        }
        return result;
    }

    /** OI08 POST /oauth2/revoke：客户端错误拒绝；其余一律返回相同成功响应，不暴露令牌存活性。 */
    public RevokeResponse oauthRevoke(String clientId, String clientSecret, String tokenRef) {
        String secret = clientId == null ? null : store.clientSecrets.get(clientId);
        if (secret == null || !secret.equals(clientSecret)) {
            throw new LogoutException(Denial.INVALID_CLIENT);
        }
        if (tokenRef != null) {
            String sid = store.tokenOwner.get(tokenRef);
            Session session = sid == null ? null : store.sessions.get(sid);
            // 仅撤销本客户端所属且仍有效的令牌；未知、已失效或属于其他客户端的令牌保持静默
            if (session != null && clientId.equals(session.clientId()) && session.active) {
                session.tokenRef = null;
                store.tokenOwner.remove(tokenRef);
                session.bffSessionId = null;
                session.cookieName = null;
                session.grants.clear();
            }
        }
        return new RevokeResponse(200, "{\"revoked\":true}");
    }

    /** 令牌记录是否仍有效（用于验证撤销与不误伤其他客户端）。 */
    public boolean tokenActive(String tokenRef) {
        String sid = store.tokenOwner.get(tokenRef);
        if (sid == null) {
            return false;
        }
        Session session = store.sessions.get(sid);
        return session != null && session.active && tokenRef.equals(session.tokenRef());
    }

    /** OI09 POST /oauth2/end-session：可信会话 + 退出确认 + 防 CSRF + 已登记回调。 */
    public EndSessionResult endSession(Principal actor, String sidHash, String clientId, String redirectUri,
                                       String csrfToken, String expectedCsrf, boolean confirmed, String returnKey) {
        Session session = requireOwned(actor, sidHash);
        if (clientId == null || !clientId.equals(session.clientId())) {
            throw new LogoutException(Denial.FORBIDDEN);
        }
        if (csrfToken == null || expectedCsrf == null || !csrfToken.equals(expectedCsrf)) {
            throw new LogoutException(Denial.CSRF_FAILED);
        }
        if (!confirmed) {
            throw new LogoutException(Denial.CONFIRMATION_REQUIRED);
        }
        Callback callback = store.callbacks.get(clientId);
        if (callback == null) {
            throw new LogoutException(Denial.UNREGISTERED_CALLBACK);
        }
        if (redirectUri == null || !callback.redirectUri().toString().equals(redirectUri)) {
            throw new LogoutException(Denial.INVALID_REDIRECT);
        }
        Receipt receipt = logoutSso(actor, sidHash, returnKey);
        String key = returnKey == null || returnKey.isBlank() ? "home" : returnKey;
        // 回调地址可能已带查询参数；对参数值编码，避免 returnKey 注入额外参数或片段
        String base = callback.redirectUri().toString();
        String separator = base.contains("?") ? (base.endsWith("?") || base.endsWith("&") ? "" : "&") : "?";
        String url = base + separator + "receipt_id=" + URLEncoder.encode(receipt.receiptId(), StandardCharsets.UTF_8)
                + "&pending=" + receipt.pending()
                + "&return_key=" + URLEncoder.encode(key, StandardCharsets.UTF_8);
        return new EndSessionResult(url, receipt);
    }

    /** 后台退出通知：校验签发方、受众与会话绑定，重复幂等，迟到通知不清除新登录。 */
    public NotificationOutcome handleBackendNotification(LogoutNotification notification) {
        if (notification == null || notification.clientId() == null || notification.sidHash() == null
                || notification.eventId() == null || notification.issuer() == null || notification.audience() == null) {
            throw new LogoutException(Denial.INVALID_NOTIFICATION);
        }
        Callback callback = store.callbacks.get(notification.clientId());
        if (callback == null || !callback.issuer().equals(notification.issuer())
                || !callback.audience().equals(notification.audience())) {
            throw new LogoutException(Denial.INVALID_NOTIFICATION);
        }
        Session session = store.sessions.get(notification.sidHash());
        if (session == null || !session.clientId().equals(notification.clientId())
                || !session.pool().equals(notification.pool())
                || !session.subjectId().equals(notification.subjectId())) {
            throw new LogoutException(Denial.INVALID_NOTIFICATION);
        }
        if (store.processedEvents.contains(notification.eventId())) {
            return NotificationOutcome.DUPLICATE;
        }
        // 迟到通知：代数落后于会话当前代次，或同一设备已有更新的活跃登录 → 忽略
        if (notification.generation() < session.generation() || hasNewerActiveSession(session, notification.generation())) {
            return NotificationOutcome.STALE_IGNORED;
        }
        store.processedEvents.add(notification.eventId());
        if (session.active) {
            revoke(session);
        }
        return NotificationOutcome.ACCEPTED;
    }

    private boolean hasNewerActiveSession(Session session, int notificationGeneration) {
        for (Session other : store.sessions.values()) {
            if (other.active && !other.sidHash().equals(session.sidHash())
                    && other.pool().equals(session.pool()) && other.subjectId().equals(session.subjectId())
                    && other.clientId().equals(session.clientId()) && other.deviceId().equals(session.deviceId())
                    && other.generation() > notificationGeneration) {
                return true;
            }
        }
        return false;
    }

    private Session requireOwned(Principal actor, String sidHash) {
        Session session = sidHash == null ? null : store.sessions.get(sidHash);
        if (session == null) {
            throw new LogoutException(Denial.NOT_FOUND);
        }
        if (actor == null || !session.pool().equals(actor.pool()) || !session.subjectId().equals(actor.subjectId())) {
            throw new LogoutException(Denial.FORBIDDEN);
        }
        return session;
    }

    /** 撤销会话并清除 BFF 会话、Cookie、服务端令牌记录与关联授权。 */
    private void revoke(Session session) {
        session.active = false;
        if (session.tokenRef != null) {
            store.tokenOwner.remove(session.tokenRef);
            session.tokenRef = null;
        }
        session.bffSessionId = null;
        session.cookieName = null;
        session.grants.clear();
    }

    private Receipt dispatch(Scope scope, List<Session> targets) {
        String receiptId = "rcpt-" + (++store.receiptSeq);
        Map<String, Endpoint> endpoints = new LinkedHashMap<>();
        for (Session s : targets) {
            LogoutNotification notification = new LogoutNotification(
                    "evt-" + s.sidHash() + "-" + s.generation(), s.clientId(),
                    callbackValue(s.clientId(), true), callbackValue(s.clientId(), false),
                    s.pool(), s.subjectId(), s.sidHash(), s.generation());
            revoke(s);
            boolean delivered = store.callbacks.containsKey(s.clientId()) && notifier.deliver(notification);
            Endpoint endpoint = new Endpoint(notification,
                    delivered ? NotificationState.CONFIRMED : NotificationState.RETRY);
            endpoints.put(s.clientId() + "#" + s.deviceId(), endpoint);
        }
        store.receipts.put(receiptId, endpoints);
        store.receiptScopes.put(receiptId, scope);
        return buildReceipt(receiptId, scope, endpoints);
    }

    private String callbackValue(String clientId, boolean issuer) {
        Callback callback = store.callbacks.get(clientId);
        if (callback == null) {
            return null;
        }
        return issuer ? callback.issuer() : callback.audience();
    }

    private Receipt buildReceipt(String receiptId, Scope scope, Map<String, Endpoint> endpoints) {
        List<String> pendingEndpoints = new ArrayList<>();
        int confirmed = 0;
        for (Map.Entry<String, Endpoint> entry : endpoints.entrySet()) {
            if (entry.getValue().state == NotificationState.CONFIRMED) {
                confirmed++;
            } else {
                pendingEndpoints.add(entry.getKey());
            }
        }
        return new Receipt(receiptId, scope, pendingEndpoints.size(), confirmed, List.copyOf(pendingEndpoints));
    }
}
