package hh.accountweb.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.accountweb.application.AccountWeb.AccessDeniedException;
import hh.accountweb.application.AccountWeb.AuditView;
import hh.accountweb.application.AccountWeb.Denial;
import hh.accountweb.application.AccountWeb.LogoutScope;
import hh.accountweb.application.AccountWeb.Response;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class AccountWebTest {
    private long now;
    private AccountWeb web;
    private String adminToken;

    @BeforeEach
    void setUp() {
        now = 1_000_000L;
        web = new AccountWeb(() -> now);
        // 夹具：pool-A 有 P、S 与管理员 admin；pool-B 有同主体名/同手机号的 P
        web.registerAccount("pool-A", "P", "13800000000", "张三", "Passw0rd!P");
        web.registerAccount("pool-A", "S", "13800000001", "李四", "Passw0rd!S");
        web.registerAccount("pool-B", "P", "13800000000", "另一池P", "Passw0rd!Q");
        web.registerAccount("pool-A", "admin", "13900000000", "管理员", "Passw0rd!A");
        web.grantRole("pool-A", "admin", AccountWeb.ADMIN_ROLE);
        web.grantRole("pool-A", "admin", AccountWeb.ALL_DEVICES_ROLE);
        adminToken = web.login("pool-A", "admin", "Passw0rd!A", "sso-admin", "rp-admin", "Admin-Console");
    }

    private static void expectDenied(Denial expected, Runnable call) {
        AccessDeniedException e = assertThrows(AccessDeniedException.class, call::run);
        assertEquals(expected, e.reason());
    }

    private static String factorIdOf(Response response) {
        String body = response.body();
        int start = body.indexOf("factorId\":\"") + "factorId\":\"".length();
        return body.substring(start, body.indexOf('"', start));
    }

    @Test
    void ac01NormalUserOnlyReadsOwnDevicesAndRecordsForgedSubjectAndCrossPoolDenied() {
        String pToken = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Chrome-Win");
        web.login("pool-A", "P", "Passw0rd!P", "sso-p2", "rp-a", "Safari-iOS");
        web.login("pool-A", "S", "Passw0rd!S", "sso-s", "rp-a", "S-Device");
        web.login("pool-B", "P", "Passw0rd!Q", "sso-b", "rp-b", "OtherPool-Edge");

        // 普通用户只读本人资料、设备与本人登录记录，敏感值脱敏且不回传口令
        Response mine = web.overview(pToken, null);
        assertEquals(200, mine.status());
        assertTrue(mine.body().contains("张三"));
        assertTrue(mine.body().contains("138****00"));
        assertTrue(mine.body().contains("Chrome-Win"));
        assertTrue(mine.body().contains("Safari-iOS"));
        assertFalse(mine.body().contains("S-Device"));
        assertFalse(mine.body().contains("OtherPool-Edge"));
        assertFalse(mine.body().contains("Passw0rd"));
        assertFalse(mine.body().contains("13800000000"));
        assertTrue(mine.headers().get("Cache-Control").contains("no-store"));

        // 伪造主体无效：带入他人 subject 直接拒绝并留痕
        expectDenied(Denial.FORGED_SUBJECT, () -> web.overview(pToken, "S"));
        expectDenied(Denial.FORGED_SUBJECT, () -> web.overview(pToken, "P".equals("S") ? "P" : "S"));

        // 跨池数据不可见：pool-A 的 P 与管理端口都只能看到各自池内数据
        Response otherPool = web.adminDevices(adminToken, "pool-B", "P");
        assertTrue(otherPool.body().contains("OtherPool-Edge"));
        assertFalse(otherPool.body().contains("Chrome-Win"));

        // 管理 API 拒绝无权用户并留痕
        expectDenied(Denial.FORBIDDEN, () -> web.adminDevices(pToken, "pool-A", "P"));
        expectDenied(Denial.FORBIDDEN, () -> web.adminAudits(pToken, "pool-A", "P"));

        List<AuditView> audits = web.adminAudits(adminToken, "pool-A", "P");
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("OVERVIEW_FORGED_SUBJECT")
                && a.outcome().equals("DENIED") && a.detail().contains("claimed=S")));
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("ADMIN_DEVICES")
                && a.outcome().equals("DENIED")));
    }

    @Test
    void ac02PasswordAndFactorChangesRequireRecentVerificationInvalidateSessionsAndAudit() {
        String tok1 = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Chrome-Win");
        String tok2 = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Safari-iOS");

        // 未通过近期验证：拒绝且不产生状态变化
        expectDenied(Denial.REQUIRE_RECENT_VERIFICATION, () -> web.changePassword(tok1, "Passw0rd!P",
                "NewPassw0rd!P", now - 10 * 60_000L, "req-pw-stale"));
        web.authenticate(tok1);
        // 弱口令拒绝
        expectDenied(Denial.WEAK_PASSWORD, () -> web.changePassword(tok1, "Passw0rd!P", "short", now, "req-pw-weak"));
        // 旧密码错误拒绝并留痕
        expectDenied(Denial.INVALID_CREDENTIALS, () -> web.changePassword(tok1, "wrong", "NewPassw0rd!P",
                now, "req-pw-badold"));

        // 近期验证通过：改密成功、旧会话全部失效、旧密码不可登录、新密码可登录
        Response changed = web.changePassword(tok1, "Passw0rd!P", "NewPassw0rd!P", now - 60_000L, "req-pw-1");
        assertEquals(200, changed.status());
        assertTrue(changed.headers().get("Cache-Control").contains("no-store"));
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(tok1));
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(tok2));
        expectDenied(Denial.INVALID_CREDENTIALS, () -> web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "X"));
        String tok3 = web.login("pool-A", "P", "NewPassw0rd!P", "sso-p", "rp-a", "Chrome-Win");

        // 变更因子：未通过近期验证拒绝；通过后旧会话失效、新登录可用；关闭因子同样校验
        expectDenied(Denial.REQUIRE_RECENT_VERIFICATION, () -> web.enrollFactor(tok3, "totp",
                now - 10 * 60_000L, "req-mfa-stale"));
        web.authenticate(tok3);
        Response enrolled = web.enrollFactor(tok3, "totp", now - 30_000L, "req-mfa-1");
        assertEquals(200, enrolled.status());
        String factorId = factorIdOf(enrolled);
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(tok3));
        String tok4 = web.login("pool-A", "P", "NewPassw0rd!P", "sso-p", "rp-a", "Chrome-Win");
        expectDenied(Denial.NOT_FOUND, () -> web.disableFactor(tok4, "mfa-missing", now, "req-mfa-off-missing"));
        expectDenied(Denial.REQUIRE_RECENT_VERIFICATION, () -> web.disableFactor(tok4, factorId,
                now - 10 * 60_000L, "req-mfa-off-stale"));
        web.authenticate(tok4);
        Response disabled = web.disableFactor(tok4, factorId, now, "req-mfa-off-1");
        assertEquals(200, disabled.status());
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(tok4));
        String tok5 = web.login("pool-A", "P", "NewPassw0rd!P", "sso-p", "rp-a", "Chrome-Win");

        // 审计关联：改密/因子变更/拒绝均按池与主体留痕并可关联 requestId
        List<AuditView> audits = web.adminAudits(adminToken, "pool-A", "P");
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("PASSWORD_CHANGE")
                && a.outcome().equals("DENIED") && "req-pw-stale".equals(a.requestId())));
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("PASSWORD_CHANGED")
                && a.outcome().equals("ALLOWED") && "req-pw-1".equals(a.requestId())));
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("FACTOR_ENROLL")
                && a.outcome().equals("DENIED") && "req-mfa-stale".equals(a.requestId())));
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("FACTOR_ENROLLED")
                && a.outcome().equals("ALLOWED") && "req-mfa-1".equals(a.requestId())));
        assertTrue(audits.stream().anyMatch(a -> a.action().equals("FACTOR_DISABLED")
                && a.outcome().equals("ALLOWED") && "req-mfa-off-1".equals(a.requestId())));

        // 退出后不缓存敏感数据：响应 no-store，旧会话访问一律未认证
        Response page = web.overview(tok5, null);
        assertTrue(page.headers().get("Cache-Control").contains("no-store"));
        Response out = web.logout(tok5, LogoutScope.LOCAL, "req-out-1");
        assertEquals(200, out.status());
        assertTrue(out.headers().get("Cache-Control").contains("no-store"));
        expectDenied(Denial.UNAUTHENTICATED, () -> web.overview(tok5, null));
    }

    @Test
    void v3e04PersonalSecurityCenterMatrixDeniesUnauthorizedAndLinksAudits() {
        String pToken = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Chrome-Win");
        String qToken = web.login("pool-B", "P", "Passw0rd!Q", "sso-b", "rp-b", "OtherPool-Edge");
        String sToken = web.login("pool-A", "S", "Passw0rd!S", "sso-s", "rp-a", "S-Device");

        // 越权矩阵：伪造主体、跨主体、跨池、无权管理 API 全部拒绝
        expectDenied(Denial.FORGED_SUBJECT, () -> web.overview(pToken, "S"));
        expectDenied(Denial.FORGED_SUBJECT, () -> web.overview(qToken, "P".equals("Q") ? "P" : "S"));
        expectDenied(Denial.FORBIDDEN, () -> web.adminDevices(pToken, "pool-A", "S"));
        expectDenied(Denial.FORBIDDEN, () -> web.adminAudits(qToken, "pool-A", "P"));
        expectDenied(Denial.INVALID_CREDENTIALS, () -> web.login("pool-A", "S", "Passw0rd!P", "sso-x", "rp-a", "X"));

        // 改密 + 因子变更：近期验证、旧会话失效、审计关联
        String pToken2 = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Safari-iOS");
        expectDenied(Denial.REQUIRE_RECENT_VERIFICATION, () -> web.enrollFactor(pToken, "totp",
                now - 600_000L, "req-m1"));
        web.enrollFactor(pToken, "totp", now, "req-m2");
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(pToken2));
        String pToken3 = web.login("pool-A", "P", "Passw0rd!P", "sso-p", "rp-a", "Chrome-Win");

        // 退出范围与高权限：普通主体不能强制全设备撤销；SSO 退出仅影响同关联组
        expectDenied(Denial.FORBIDDEN, () -> web.logout(pToken3, LogoutScope.ALL_DEVICES, "req-all-denied"));
        web.authenticate(pToken3);
        String otherGroup = web.login("pool-A", "P", "Passw0rd!P", "sso-p-other", "rp-a", "Tablet");
        web.logout(pToken3, LogoutScope.SSO, "req-sso");
        expectDenied(Denial.UNAUTHENTICATED, () -> web.authenticate(pToken3));
        web.authenticate(otherGroup);

        // 退出后后退不显示缓存敏感数据：no-store + 已失效会话不可再读
        assertTrue(AccountWeb.noStoreHeaders().get("Cache-Control").contains("no-store"));
        expectDenied(Denial.UNAUTHENTICATED, () -> web.overview(pToken3, null));

        // 管理审计关联：越权拒绝与变更均落盘到对应池主体
        List<AuditView> pAudits = web.adminAudits(adminToken, "pool-A", "P");
        assertTrue(pAudits.stream().anyMatch(a -> a.action().equals("OVERVIEW_FORGED_SUBJECT")
                && a.outcome().equals("DENIED")));
        assertTrue(pAudits.stream().anyMatch(a -> a.action().equals("FACTOR_ENROLLED")
                && "req-m2".equals(a.requestId())));
        assertTrue(pAudits.stream().anyMatch(a -> a.action().equals("LOGOUT")
                && "req-all-denied".equals(a.requestId()) && a.outcome().equals("DENIED")));
        assertTrue(pAudits.stream().anyMatch(a -> a.action().equals("LOGOUT")
                && "req-sso".equals(a.requestId()) && a.outcome().equals("ALLOWED")));
        // 池隔离：pool-A S 的审计不混入 P 的事件
        assertTrue(web.adminAudits(adminToken, "pool-A", "S").stream().noneMatch(a -> a.subjectId().equals("P")));
        web.authenticate(sToken);
    }
}
