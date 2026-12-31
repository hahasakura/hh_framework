package hh.diagnostics.infrastructure;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.diagnostics.infrastructure.EpochReader.AuthResult;
import hh.diagnostics.infrastructure.EpochReader.DiagnosticsException;
import hh.diagnostics.infrastructure.EpochReader.Diagnosis;
import hh.diagnostics.infrastructure.EpochReader.Resource;
import hh.diagnostics.infrastructure.EpochReader.Store;
import java.time.Instant;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** P09 撤权及授权诊断集成测试：撤权提交后首个请求、跨实例与旧缓存拒绝、失败关闭与高风险写入再校验。 */
class EpochReaderTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final String T = "T1";
    private Store store;
    private EpochReader replicaA;
    private EpochReader replicaB;

    @BeforeEach
    void setUp() {
        store = new Store();
        store.ensure(T, 3L);
        replicaA = new EpochReader(store);
        replicaB = new EpochReader(store);
    }

    @Test
    void ac01FirstRequestAfterRevokeCommitRejectedOnOldPageAndSecondInstanceAndTransferKeepsCreator() {
        long oldEpoch = store.state(T).epoch();
        AuthResult before = replicaB.authorizeRequest(T, "m1", "read", "doc1", oldEpoch, T0);
        assertTrue(before.allowed());
        long newEpoch = replicaA.revokeCommit(T, 4L);
        assertTrue(newEpoch > oldEpoch);
        // 撤权提交后首个新请求被拒：旧页面 + 第二运行实例，延迟非负且有记录
        AuthResult firstRead = replicaB.authorizeRequest(T, "m1", "read", "doc1", oldEpoch, T0.plusMillis(1));
        assertFalse(firstRead.allowed());
        assertEquals("REVOKED", firstRead.reason());
        assertEquals(newEpoch, firstRead.epoch());
        assertTrue(firstRead.latencyMillis() >= 0);
        assertFalse(replicaB.authorizeRequest(T, "m1", "update", "doc1", oldEpoch, T0.plusMillis(2)).allowed());
        // 新纪元请求允许
        assertTrue(replicaB.authorizeRequest(T, "m1", "read", "doc1", newEpoch, T0.plusMillis(3)).allowed());
        // 调岗不改历史创建人
        Resource doc = new Resource("doc1", "creator-m5", "m5");
        Resource transferred = replicaA.transfer(T, doc, "m6", newEpoch, T0.plusMillis(4));
        assertEquals("creator-m5", transferred.creator());
        assertEquals("m6", transferred.owner());
        DiagnosticsException old = assertThrows(DiagnosticsException.class,
                () -> replicaA.transfer(T, doc, "m6", oldEpoch, T0.plusMillis(5)));
        assertEquals("REVOKED", old.reason());
        assertTrue(store.latencies(T).size() >= 1);
    }

    @Test
    void ac02OrdinaryMemberCannotDiagnoseOtherAndUnknownPolicyVersionFailsReadWrite() {
        DiagnosticsException denied = assertThrows(DiagnosticsException.class,
                () -> replicaA.diagnose(T, "m1", "member", "m2", T0));
        assertEquals("FORBIDDEN_DIAGNOSIS", denied.reason());
        Diagnosis self = replicaA.diagnose(T, "m1", "member", "m1", T0);
        assertTrue(self.available());
        assertEquals(3L, self.policyVersion());
        Diagnosis admin = replicaA.diagnose(T, "ops-admin", "auth-admin", "m2", T0);
        assertTrue(admin.available());
        assertEquals("OK", admin.reason());
        // 无法确认策略版本：诊断不可用，读与写授权均失败
        store.setPolicyVersion(T, null);
        Diagnosis unknown = replicaA.diagnose(T, "m1", "member", "m1", T0);
        assertFalse(unknown.available());
        assertEquals("POLICY_VERSION_UNKNOWN", unknown.reason());
        long epoch = store.state(T).epoch();
        assertFalse(replicaB.authorizeRequest(T, "m1", "read", "doc1", epoch, T0).allowed());
        assertFalse(replicaB.authorizeRequest(T, "m1", "write", "doc1", epoch, T0).allowed());
        assertEquals("POLICY_VERSION_UNKNOWN", replicaB.authorizeRequest(T, "m1", "read", "doc1", epoch, T0).reason());
    }

    @Test
    void ac03DelayedNotificationStaleCacheAuthoritativeUnavailableAndHighRiskRecheck() {
        long epoch = store.state(T).epoch();
        // 撤权前 B 缓存允许结论
        replicaB.cacheAllow(T, "m1", "write", "doc1", epoch, 3L);
        long newEpoch = replicaA.revokeCommit(T, 4L);
        // 延迟通知/保留旧缓存：第二实例首个读、写、下载均拒绝（读权威纪元而非旧缓存）
        for (String action : new String[]{"read", "write", "download"}) {
            AuthResult res = replicaB.authorizeRequest(T, "m1", action, "doc1", epoch, T0.plusMillis(1));
            assertFalse(res.allowed());
            assertEquals("REVOKED", res.reason());
        }
        // 提交前已受理的高风险写入在生效前再校验：期间撤权则拒绝生效
        long acceptedEpoch = newEpoch;
        replicaA.revokeCommit(T, 4L);
        AuthResult recheck = replicaB.recheckHighRiskBeforeEffect(T, "m1", "doc1", acceptedEpoch, T0.plusMillis(2));
        assertFalse(recheck.allowed());
        assertEquals("REVOKED", recheck.reason());
        // 权威状态不可用时不使用旧的允许结论
        replicaB.cacheAllow(T, "m1", "read", "doc1", store.state(T).epoch(), 4L);
        store.setAvailable(T, false);
        AuthResult unavailable = replicaB.authorizeRequest(T, "m1", "read", "doc1", store.state(T).epoch(), T0.plusMillis(3));
        assertFalse(unavailable.allowed());
        assertEquals("AUTHORITATIVE_UNAVAILABLE", unavailable.reason());
        assertEquals("AUTHORITATIVE_UNAVAILABLE", replicaB.recheckHighRiskBeforeEffect(T, "m1", "doc1", store.state(T).epoch(), T0.plusMillis(4)).reason());
    }

    @Test
    void ec332P09_01NotificationLossStaleCacheAndDiagnosis() {
        long epoch = store.state(T).epoch();
        // stale-cache：撤权前实例缓存允许结论
        replicaB.cacheAllow(T, "m1", "read", "doc1", epoch, 3L);
        long newEpoch = replicaA.revokeCommit(T, 4L);
        // notification-loss：实例 B 未收到/延迟收到通知，仍以权威纪元拒绝读写
        assertEquals("REVOKED", replicaB.authorizeRequest(T, "m1", "read", "doc1", epoch, T0.plusMillis(1)).reason());
        assertEquals("REVOKED", replicaB.authorizeRequest(T, "m1", "write", "doc1", epoch, T0.plusMillis(2)).reason());
        assertTrue(replicaB.authorizeRequest(T, "m1", "read", "doc1", newEpoch, T0.plusMillis(3)).allowed());
        // diagnosis：普通成员不可诊断他人；管理员可诊断；权威不可用返回不可用
        assertEquals("FORBIDDEN_DIAGNOSIS", assertThrows(DiagnosticsException.class,
                () -> replicaA.diagnose(T, "m1", "member", "m2", T0)).reason());
        Diagnosis admin = replicaA.diagnose(T, "ops-admin", "auth-admin", "m2", T0);
        assertTrue(admin.available());
        assertEquals(newEpoch, admin.epoch());
        store.setAvailable(T, false);
        Diagnosis unavailable = replicaA.diagnose(T, "ops-admin", "auth-admin", "m2", T0);
        assertFalse(unavailable.available());
        assertEquals("AUTHORITATIVE_UNAVAILABLE", unavailable.reason());
    }
}
