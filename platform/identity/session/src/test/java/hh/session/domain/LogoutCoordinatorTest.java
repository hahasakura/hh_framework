package hh.session.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.session.domain.LogoutCoordinator.Denial;
import hh.session.domain.LogoutCoordinator.EndSessionResult;
import hh.session.domain.LogoutCoordinator.LogoutException;
import hh.session.domain.LogoutCoordinator.LogoutNotification;
import hh.session.domain.LogoutCoordinator.NotificationOutcome;
import hh.session.domain.LogoutCoordinator.Principal;
import hh.session.domain.LogoutCoordinator.Receipt;
import hh.session.domain.LogoutCoordinator.RevokeResponse;
import hh.session.domain.LogoutCoordinator.Session;
import hh.session.domain.LogoutCoordinator.SessionView;
import hh.session.domain.LogoutCoordinator.Store;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class LogoutCoordinatorTest {
    private static final String ISSUER_A = "https://idp-a.example";
    private static final String ISSUER_B = "https://idp-b.example";
    private static final String AUD_A = "rp-a.example";
    private static final String AUD_B = "rp-b.example";
    private static final String CB_A = "https://rp-a.example/logout-cb";
    private static final String CB_B = "https://rp-b.example/logout-cb";

    private Store store;
    private LogoutCoordinator coordinator;
    private Principal p;
    private Principal q;
    private Principal admin;

    @BeforeEach
    void setUp() {
        // 夹具：P/Q 同手机号、同名部门，A 池仅 P，B 池为 P+Q
        store = new Store();
        coordinator = new LogoutCoordinator(store);
        p = Principal.of("pool-A", "P", "13800000000", "研发部");
        q = Principal.of("pool-B", "Q", "13800000000", "研发部");
        admin = Principal.of("pool-A", "admin", "13900000000", "安全部");
    }

    private void registerRpA() {
        coordinator.registerClient("rp-a", "sec-a");
        coordinator.registerCallback("rp-a", ISSUER_A, AUD_A, CB_A);
    }

    private void registerRpB() {
        coordinator.registerClient("rp-b", "sec-b");
        coordinator.registerCallback("rp-b", ISSUER_B, AUD_B, CB_B);
    }

    private Session loginP(String device, String ssoGroup, int generation, String token) {
        return coordinator.login("pool-A", p.phone(), p.subjectId(), p.department(), ssoGroup,
                "rp-a", device, generation, "bff-" + device, "SID_" + device, token, Set.of("grant-" + device));
    }

    private static void expectDenied(Denial expected, Runnable call) {
        LogoutException e = assertThrows(LogoutException.class, call::run);
        assertEquals(expected, e.reason());
    }

    @Test
    void ac01LocalSsoAndAllDevicesRespectScopeAndPoolBoundary() {
        registerRpA();
        registerRpB();
        Session pDev1 = loginP("dev-1", "sso-p", 1, "tok-p1");
        Session pDev2 = loginP("dev-2", "sso-p", 1, "tok-p2");
        Session pDev3 = loginP("dev-3", "sso-p-other", 1, "tok-p3");
        Session qDev1 = coordinator.login("pool-B", q.phone(), q.subjectId(), q.department(), "sso-q",
                "rp-b", "dev-q1", 1, "bff-q1", "SID_Q1", "tok-q1", Set.of("grant-q1"));

        // 本端退出：只撤销 dev-1，同 SSO 组的 dev-2 与另一关联组 dev-3 仍可用
        Receipt local = coordinator.logoutLocal(p, pDev1.sidHash(), "home");
        assertEquals(LogoutCoordinator.Scope.LOCAL, local.scope());
        assertTrue(local.allConfirmed());
        assertEquals("COMPLETE", local.status());
        assertFalse(coordinator.isActive(pDev1.sidHash()));
        assertTrue(coordinator.isActive(pDev2.sidHash()));
        assertTrue(coordinator.isActive(pDev3.sidHash()));

        // 单点退出：只清理同一 SSO 关联组，不波及另一关联组与另一池同手机号主体
        Receipt sso = coordinator.logoutSso(p, pDev2.sidHash(), "home");
        assertEquals(LogoutCoordinator.Scope.SSO, sso.scope());
        assertFalse(coordinator.isActive(pDev2.sidHash()));
        assertTrue(coordinator.isActive(pDev3.sidHash()));
        assertTrue(coordinator.isActive(qDev1.sidHash()));

        // 全设备撤销：无独立高权限被拒绝且不产生撤销增量
        expectDenied(Denial.PRIVILEGE_REQUIRED, () -> coordinator.revokeAllDevices(p, "pool-A", "P", "home"));
        assertTrue(coordinator.isActive(pDev3.sidHash()));

        // 独立高权限管理员执行：只撤销 pool-A 内 P 的所有设备，不越池影响 pool-B 同手机号的 Q
        Receipt all = coordinator.revokeAllDevices(admin.withRole(LogoutCoordinator.ALL_DEVICES_ROLE),
                "pool-A", "P", "home");
        assertEquals(LogoutCoordinator.Scope.ALL_DEVICES, all.scope());
        assertFalse(coordinator.isActive(pDev3.sidHash()));
        assertTrue(coordinator.isActive(qDev1.sidHash()));
    }

    @Test
    void ac02PersonalPortClearsBffCookieTokenGrantsSurvivesRestartAndValidatesNotification() {
        registerRpA();
        Session pDev1 = loginP("dev-1", "sso-p", 1, "tok-p1");
        Session pDev2 = loginP("dev-2", "sso-p", 1, "tok-p2");
        Session other = coordinator.login("pool-A", "13800000001", "S", "研发部", "sso-s",
                "rp-a", "dev-s", 1, "bff-s", "SID_S", "tok-s", Set.of("grant-s"));

        // 个人中心端口只能查看/注销本人会话，不能列出或注销其他主体会话
        expectDenied(Denial.FORBIDDEN, () -> coordinator.listSessions(p, "pool-A", "S"));
        expectDenied(Denial.FORBIDDEN, () -> coordinator.logoutLocal(p, other.sidHash(), "home"));
        assertTrue(coordinator.isActive(other.sidHash()));
        List<SessionView> own = coordinator.listSessions(p, "pool-A", "P");
        assertEquals(2, own.size());
        assertTrue(own.stream().allMatch(view -> view.sidHash().startsWith("sid-pool-A-P-")));

        // 退出清除对应 BFF 会话、Cookie、服务端令牌记录，并撤销关联授权
        coordinator.logoutSso(p, pDev1.sidHash(), "home");
        Session revoked = coordinator.find(pDev1.sidHash());
        assertFalse(revoked.active());
        assertNull(revoked.bffSessionId());
        assertNull(revoked.cookieName());
        assertNull(revoked.tokenRef());
        assertTrue(revoked.activeGrants().isEmpty());
        assertFalse(coordinator.tokenActive("tok-p1"));
        assertFalse(coordinator.isActive(pDev2.sidHash()));

        // 重建 Pod（新协调器共享同一权威状态）后旧会话不得恢复，其他主体不受影响
        LogoutCoordinator rebuilt = new LogoutCoordinator(store);
        assertFalse(rebuilt.isActive(pDev1.sidHash()));
        assertFalse(rebuilt.isActive(pDev2.sidHash()));
        assertTrue(rebuilt.isActive(other.sidHash()));

        // 后台退出通知校验签发方、受众与会话绑定
        Session fresh = loginP("dev-9", "sso-p", 2, "tok-p9");
        expectDenied(Denial.INVALID_NOTIFICATION, () -> coordinator.handleBackendNotification(
                new LogoutNotification("evt-x1", "rp-a", "https://evil.example", AUD_A, "pool-A", "P", fresh.sidHash(), 2)));
        expectDenied(Denial.INVALID_NOTIFICATION, () -> coordinator.handleBackendNotification(
                new LogoutNotification("evt-x2", "rp-a", ISSUER_A, "evil.example", "pool-A", "P", fresh.sidHash(), 2)));
        expectDenied(Denial.INVALID_NOTIFICATION, () -> coordinator.handleBackendNotification(
                new LogoutNotification("evt-x3", "rp-a", ISSUER_A, AUD_A, "pool-B", "Q", fresh.sidHash(), 2)));
        assertTrue(coordinator.isActive(fresh.sidHash()));
        NotificationOutcome accepted = coordinator.handleBackendNotification(
                new LogoutNotification("evt-ok-1", "rp-a", ISSUER_A, AUD_A, "pool-A", "P", fresh.sidHash(), 2));
        assertEquals(NotificationOutcome.ACCEPTED, accepted);
        assertFalse(coordinator.isActive(fresh.sidHash()));
    }

    @Test
    void ac03RejectsUnregisteredCallbacksInvalidNotificationsAndLateNotificationsKeepNewLogin() {
        registerRpA();
        // 未登记回调与非法地址拒绝
        expectDenied(Denial.INVALID_REDIRECT,
                () -> coordinator.registerCallback("rp-x", ISSUER_A, AUD_A, "http://rp-x.example/cb"));
        expectDenied(Denial.INVALID_REDIRECT,
                () -> coordinator.registerCallback("rp-y", ISSUER_A, AUD_A, "javascript:alert(1)"));
        Session pDev1 = loginP("dev-1", "sso-p", 1, "tok-p1");
        Session unregistered = coordinator.login("pool-A", p.phone(), p.subjectId(), p.department(), "sso-none",
                "rp-none", "dev-none", 1, "bff-none", "SID_NONE", "tok-none", Set.of("g-none"));
        expectDenied(Denial.UNREGISTERED_CALLBACK, () -> coordinator.endSession(p, unregistered.sidHash(), "rp-none",
                "https://rp-none.example/cb", "csrf", "csrf", true, "home"));
        assertTrue(coordinator.isActive(unregistered.sidHash()));
        assertTrue(coordinator.isActive(pDev1.sidHash()));

        // 旧会话迟到通知不清除新登录
        coordinator.logoutLocal(p, pDev1.sidHash(), "home");
        Session relogin = loginP("dev-1", "sso-p", 2, "tok-p1b");
        NotificationOutcome stale = coordinator.handleBackendNotification(
                new LogoutNotification("evt-old", "rp-a", ISSUER_A, AUD_A, "pool-A", "P", pDev1.sidHash(), 1));
        assertEquals(NotificationOutcome.STALE_IGNORED, stale);
        assertTrue(coordinator.isActive(relogin.sidHash()));

        // 无权撤销拒绝：普通主体不能执行全设备撤销
        expectDenied(Denial.PRIVILEGE_REQUIRED, () -> coordinator.revokeAllDevices(p, "pool-B", "Q", "home"));

        // 未确认不得报告全部成功：rp-a 已登记回调，rp-b 未登记回调 → 逐端 PENDING/RETRY 可追踪
        Session a = coordinator.login("pool-A", p.phone(), p.subjectId(), p.department(), "sso-mix",
                "rp-a", "dev-a", 1, "bff-a", "SID_A", "tok-a", Set.of("ga"));
        Session b = coordinator.login("pool-A", p.phone(), p.subjectId(), p.department(), "sso-mix",
                "rp-b", "dev-b", 1, "bff-b", "SID_B", "tok-b", Set.of("gb"));
        Receipt partial = coordinator.logoutSso(p, a.sidHash(), "home");
        assertEquals(1, partial.pending());
        assertEquals(1, partial.confirmed());
        assertFalse(partial.allConfirmed());
        assertEquals("PARTIAL", partial.status());
        assertTrue(partial.pendingEndpoints().contains("rp-b#dev-b"));
        assertFalse(coordinator.isActive(a.sidHash()));
        assertFalse(coordinator.isActive(b.sidHash()));

        // 登记回调后重试未确认端 → 全部确认，尝试次数递增
        registerRpB();
        Receipt complete = coordinator.retryNotifications(partial.receiptId());
        assertTrue(complete.allConfirmed());
        assertEquals("COMPLETE", complete.status());
        assertEquals(0, complete.pending());
        assertEquals(2, coordinator.endpointAttempts(partial.receiptId()).get("rp-b#dev-b"));
    }

    @Test
    void v3a02TwoEndpointsSamePoolLogoutMatrixAndIllegalCallbackRejected() {
        registerRpA();
        registerRpB();
        // 两端同池登录
        Session endA = loginP("browser-1", "sso-twin", 1, "tok-t1");
        Session endB = loginP("browser-2", "sso-twin", 1, "tok-t2");
        Session second = coordinator.login("pool-A", p.phone(), p.subjectId(), p.department(), "sso-device",
                "rp-a", "phone-2", 1, "bff-phone", "SID_P2", "tok-p2", Set.of("g-p2"));

        // 1) 本地退出只影响本端
        coordinator.logoutLocal(p, endA.sidHash(), "home");
        assertFalse(coordinator.isActive(endA.sidHash()));
        assertTrue(coordinator.isActive(endB.sidHash()));
        assertTrue(coordinator.isActive(second.sidHash()));

        // 2) 单点退出跟踪同 SSO 关联会话，不清理另一关联会话
        Receipt sso = coordinator.logoutSso(p, endB.sidHash(), "home");
        assertEquals(0, sso.pending());
        assertFalse(coordinator.isActive(endB.sidHash()));
        assertTrue(coordinator.isActive(second.sidHash()));

        // 3) 全设备撤销不越池
        Session otherPool = coordinator.login("pool-B", q.phone(), q.subjectId(), q.department(), "sso-q",
                "rp-b", "dev-q", 1, "bff-q", "SID_Q", "tok-q", Set.of("g-q"));
        coordinator.revokeAllDevices(admin.withRole(LogoutCoordinator.ALL_DEVICES_ROLE), "pool-A", "P", "home");
        assertFalse(coordinator.isActive(second.sidHash()));
        assertTrue(coordinator.isActive(otherPool.sidHash()));

        // 4) 非法回调地址在登记和结束会话时都拒绝且不跳转
        expectDenied(Denial.INVALID_REDIRECT,
                () -> coordinator.registerCallback("rp-evil", ISSUER_A, AUD_A, "https://evil.example/cb#frag"));
        Session fresh = loginP("browser-3", "sso-twin", 2, "tok-t3");
        expectDenied(Denial.INVALID_REDIRECT, () -> coordinator.endSession(p, fresh.sidHash(), "rp-a",
                "https://evil.example/cb", "csrf", "csrf", true, "home"));
        assertTrue(coordinator.isActive(fresh.sidHash()));
    }

    @Test
    void oi08OAuthRevokeIsIdempotentRejectsBadClientAndDoesNotLeakLiveness() {
        registerRpA();
        registerRpB();
        Session a = loginP("dev-a", "sso-a", 1, "tok-a");
        Session b = coordinator.login("pool-B", q.phone(), q.subjectId(), q.department(), "sso-b",
                "rp-b", "dev-b", 1, "bff-b", "SID_B", "tok-b", Set.of("g-b"));

        // 客户端凭据错误拒绝
        expectDenied(Denial.INVALID_CLIENT, () -> coordinator.oauthRevoke("rp-a", "wrong", "tok-a"));
        expectDenied(Denial.INVALID_CLIENT, () -> coordinator.oauthRevoke("unknown-client", "sec", "tok-a"));
        assertTrue(coordinator.tokenActive("tok-a"));

        // 有效令牌撤销：成功并清理绑定
        RevokeResponse first = coordinator.oauthRevoke("rp-a", "sec-a", "tok-a");
        assertEquals(200, first.status());
        assertFalse(coordinator.tokenActive("tok-a"));
        assertNull(coordinator.find(a.sidHash()).bffSessionId());
        assertNull(coordinator.find(a.sidHash()).cookieName());
        assertTrue(coordinator.find(a.sidHash()).activeGrants().isEmpty());

        // 已失效令牌重复提交：幂等且响应完全一致
        RevokeResponse again = coordinator.oauthRevoke("rp-a", "sec-a", "tok-a");
        assertEquals(first, again);

        // 未知令牌：响应一致，不暴露存活性
        RevokeResponse unknown = coordinator.oauthRevoke("rp-a", "sec-a", "tok-unknown");
        assertEquals(first, unknown);

        // 其他客户端令牌：响应一致且不得误撤销
        RevokeResponse other = coordinator.oauthRevoke("rp-a", "sec-a", "tok-b");
        assertEquals(first, other);
        assertTrue(coordinator.tokenActive("tok-b"));
        assertTrue(coordinator.isActive(b.sidHash()));
    }

    @Test
    void oi09EndSessionEnforcesConfirmationCsrfRegisteredCallbackAndDedupesNotifications() {
        registerRpA();
        Session dev1 = loginP("dev-1", "sso-e", 1, "tok-e1");
        Session dev2 = loginP("dev-2", "sso-e", 1, "tok-e2");

        // 错误 CSRF、未确认、错误客户端、错误回调均拒绝，且不清除会话
        expectDenied(Denial.CSRF_FAILED, () -> coordinator.endSession(p, dev1.sidHash(), "rp-a", CB_A,
                "bad", "csrf-1", true, "home"));
        expectDenied(Denial.CONFIRMATION_REQUIRED, () -> coordinator.endSession(p, dev1.sidHash(), "rp-a", CB_A,
                "csrf-1", "csrf-1", false, "home"));
        expectDenied(Denial.FORBIDDEN, () -> coordinator.endSession(p, dev1.sidHash(), "rp-b", CB_B,
                "csrf-1", "csrf-1", true, "home"));
        expectDenied(Denial.INVALID_REDIRECT, () -> coordinator.endSession(p, dev1.sidHash(), "rp-a",
                "https://evil.example/cb", "csrf-1", "csrf-1", true, "home"));
        assertTrue(coordinator.isActive(dev1.sidHash()));
        assertTrue(coordinator.isActive(dev2.sidHash()));

        // 合法结束会话：关联退出回执与登记回调跳转
        EndSessionResult result = coordinator.endSession(p, dev1.sidHash(), "rp-a", CB_A,
                "csrf-1", "csrf-1", true, "home");
        assertNotNull(result.redirectUrl());
        assertTrue(result.redirectUrl().startsWith(CB_A + "?receipt_id=rcpt-"));
        assertTrue(result.redirectUrl().contains("pending=0"));
        assertEquals(LogoutCoordinator.Scope.SSO, result.receipt().scope());
        assertFalse(coordinator.isActive(dev1.sidHash()));
        assertFalse(coordinator.isActive(dev2.sidHash()));

        // 关联退出通知逐端验证并去重
        Session fresh = loginP("dev-3", "sso-e", 2, "tok-e3");
        LogoutNotification notification = new LogoutNotification("evt-e-1", "rp-a", ISSUER_A, AUD_A,
                "pool-A", "P", fresh.sidHash(), 2);
        assertEquals(NotificationOutcome.ACCEPTED, coordinator.handleBackendNotification(notification));
        assertFalse(coordinator.isActive(fresh.sidHash()));
        assertEquals(NotificationOutcome.DUPLICATE, coordinator.handleBackendNotification(notification));
    }
}
