package hh.grants.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.grants.domain.GrantBatch.Decision;
import hh.grants.domain.GrantBatch.Grant;
import hh.grants.domain.GrantBatch.GrantChange;
import hh.grants.domain.GrantBatch.GrantException;
import hh.grants.domain.GrantBatch.GrantsChanged;
import hh.grants.domain.GrantBatch.Ledger;
import hh.grants.domain.GrantBatch.PrincipalKind;
import hh.grants.domain.GrantBatch.Preview;
import hh.grants.domain.GrantBatch.PreviewResult;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

/** P05 授权领域集成测试：预览/APPLY 绑定、互斥整批零写、CAS 版本、授权决策与唯一审计行。 */
class GrantBatchTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final String TENANT = "T1";
    private static final String CTX = "ctx-admin";
    private static final String ACTOR = "admin-P";
    private static final Set<String> CEILING = Set.of("read", "write");

    private Ledger ledger;

    @BeforeEach
    void setUp() {
        ledger = new Ledger();
        ledger.createRole(TENANT, "A", "r1", Set.of("read", "write"), Set.of("r2"), true, 1, null);
        ledger.createRole(TENANT, "A", "r2", Set.of("read"), Set.of(), true, 1, null);
        ledger.createRole("T2", "A", "rOther", Set.of("read"), Set.of(), true, 1, null);
    }

    private static GrantChange change(String op, PrincipalKind kind, String id, String org, String policy,
                                      Set<String> perms, Instant start, Instant end) {
        return new GrantChange(kind, id, org, policy, op, perms, start, end);
    }

    private static GrantChange add(String id, String perm, Instant start, Instant end) {
        return change("ADD", PrincipalKind.MEMBER, id, "o1", "pol1", Set.of(perm), start, end);
    }

    private static GrantChange remove(String id, String perm, Instant start, Instant end) {
        return change("REMOVE", PrincipalKind.MEMBER, id, "o1", "pol1", Set.of(perm), start, end);
    }

    private PreviewResult preview(String tenant, String roleId, int expectedVersion, String reason, List<GrantChange> changes, Instant now, Duration ttl) {
        return ledger.preview(ACTOR, CTX, tenant, roleId, expectedVersion, reason, changes, CEILING, now, ttl);
    }

    private GrantsChanged apply(String tenant, String roleId, int expectedVersion, String reason, List<GrantChange> changes,
                                String previewRef, String idemKey, Instant now) {
        return ledger.apply(ACTOR, CTX, tenant, roleId, expectedVersion, reason, changes, previewRef, idemKey, CEILING, now);
    }

    private static void assertReason(String expected, Executable call) {
        try {
            call.execute();
        } catch (GrantException error) {
            assertEquals(expected, error.reason());
            return;
        } catch (Throwable other) {
            throw new AssertionError("unexpected exception", other);
        }
        throw new AssertionError("expected GrantException " + expected);
    }

    @Test
    void ac01BatchPreviewBoundActorContextVersionReasonAndAtomicApply() {
        List<GrantChange> changes = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(10))));
        PreviewResult pv = preview(TENANT, "r1", 1, "入职授权", changes, T0, Duration.ofMinutes(5));
        assertEquals(List.of("MEMBER:m1:o1:pol1"), pv.added());
        assertTrue(pv.removed().isEmpty() && pv.blocked().isEmpty());
        GrantsChanged done = apply(TENANT, "r1", 1, "入职授权", changes, pv.previewRef(), "idem-1", T0.plusSeconds(1));
        assertEquals(1, done.added().size());
        assertTrue(done.removed().isEmpty());
        assertEquals(2, done.version());
        assertEquals(2, ledger.roleVersion("r1"));
        assertEquals(1, ledger.listGrants(TENANT).size());
        // 另一 actor/context/版本/原因/变更摘要均不能复用预览
        PreviewResult pv2 = preview(TENANT, "r1", 2, "调岗", List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(1)))), T0, Duration.ofMinutes(5));
        assertReason("FORBIDDEN", () -> ledger.apply("admin-Q", CTX, TENANT, "r1", 2, "调岗",
                List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(1)))), pv2.previewRef(), "idem-x", CEILING, T0));
        assertReason("FORBIDDEN", () -> ledger.apply(ACTOR, "ctx-other", TENANT, "r1", 2, "调岗",
                List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(1)))), pv2.previewRef(), "idem-y", CEILING, T0));
        assertReason("PREVIEW_MISMATCH", () -> apply(TENANT, "r1", 2, "其他原因",
                List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(1)))), pv2.previewRef(), "idem-z", T0));
        assertReason("PREVIEW_MISMATCH", () -> apply(TENANT, "r1", 2, "调岗",
                List.of(add("m2", "write", T0, T0.plus(Duration.ofDays(1)))), pv2.previewRef(), "idem-w", T0));
        // 原预览未写入任何额外授权
        assertEquals(1, ledger.listGrants(TENANT).size());
    }

    @Test
    void ac02ConflictBlockedWholeBatchZeroWriteAndTenantCeilingEnforced() {
        List<GrantChange> q = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(10))));
        PreviewResult r2Pv = preview(TENANT, "r2", 1, "基础授权", q, T0, Duration.ofMinutes(5));
        apply(TENANT, "r2", 1, "基础授权", q, r2Pv.previewRef(), "idem-r2", T0.plusSeconds(1));
        // r1 与 r2 互斥：m1 已持 r2，批量中含 m1 与 m2 → 预览 blocked=[m1]，APPLY 整批零写
        List<GrantChange> batch = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(10))),
                add("m2", "write", T0, T0.plus(Duration.ofDays(10))));
        PreviewResult pv = preview(TENANT, "r1", 1, "批量授权", batch, T0.plusSeconds(2), Duration.ofMinutes(5));
        assertEquals(List.of("m1"), pv.blocked());
        assertReason("BLOCKED_CONFLICT", () -> apply(TENANT, "r1", 1, "批量授权", batch, pv.previewRef(), "idem-b", T0.plusSeconds(3)));
        assertEquals(1, ledger.roleVersion("r1"));
        assertEquals(0, ledger.listGrants(TENANT).stream().filter(g -> g.roleId().equals("r1")).count());
        // 剔除受阻对象重新预览后成功
        List<GrantChange> clean = List.of(add("m2", "write", T0, T0.plus(Duration.ofDays(10))));
        PreviewResult pv2 = preview(TENANT, "r1", 1, "批量授权", clean, T0.plusSeconds(4), Duration.ofMinutes(5));
        assertTrue(pv2.blocked().isEmpty());
        GrantsChanged ok = apply(TENANT, "r1", 1, "批量授权", clean, pv2.previewRef(), "idem-b2", T0.plusSeconds(5));
        assertEquals(1, ok.added().size());
        assertEquals(2, ok.version());
        // 租户隔离、授权上限与关闭角色
        assertReason("TENANT_MISMATCH", () -> preview("T2", "r1", 2, "越租户", clean, T0, Duration.ofMinutes(5)));
        assertReason("FORBIDDEN", () -> preview(TENANT, "r1", 2, "超上限",
                List.of(add("m3", "admin", T0, T0.plusSeconds(10))), T0, Duration.ofMinutes(5)));
        ledger.setRoleEnabled(TENANT, "r1", false);
        assertReason("ROLE_CLOSED", () -> preview(TENANT, "r1", 2, "关闭角色授权",
                List.of(add("m3", "read", T0, T0.plusSeconds(10))), T0, Duration.ofMinutes(5)));
    }

    @Test
    void ac03DecisionServiceTimeWindowPermissionGenerationAndClosedRole() {
        List<GrantChange> changes = List.of(add("m1", "read", T0, T0.plus(Duration.ofHours(2))));
        PreviewResult pv = preview(TENANT, "r1", 1, "限时授权", changes, T0, Duration.ofMinutes(5));
        apply(TENANT, "r1", 1, "限时授权", changes, pv.previewRef(), "idem-d", T0.plusSeconds(1));
        assertEquals(new Decision(true, "ALLOW"), ledger.authorize("m1", "r1", "read", T0, 3, 3));
        // 含起不含止：结束时刻不再允许
        assertEquals(new Decision(false, "NO_GRANT"), ledger.authorize("m1", "r1", "read", T0.plus(Duration.ofHours(2)), 3, 3));
        assertEquals(new Decision(false, "NO_GRANT"), ledger.authorize("m1", "r1", "read", T0.minusSeconds(1), 3, 3));
        assertEquals(new Decision(false, "NO_GRANT"), ledger.authorize("m2", "r1", "read", T0, 3, 3));
        assertEquals(new Decision(false, "NO_GRANT"), ledger.authorize("m1", "r2", "read", T0, 3, 3));
        assertEquals(new Decision(false, "PERMISSION_DENIED"), ledger.authorize("m1", "r1", "write", T0, 3, 3));
        assertReason("GENERATION_MISMATCH", () -> ledger.authorize("m1", "r1", "read", T0, 3, 4));
        ledger.setRoleEnabled(TENANT, "r1", false);
        assertEquals(new Decision(false, "ROLE_CLOSED"), ledger.authorize("m1", "r1", "read", T0, 3, 3));
    }

    @Test
    void ec331PreviewReplayExpiryReauthorizeAndIdempotency() {
        List<GrantChange> changes = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(5))));
        PreviewResult pv = preview(TENANT, "r1", 1, "授权", changes, T0, Duration.ofMinutes(5));
        GrantsChanged first = apply(TENANT, "r1", 1, "授权", changes, pv.previewRef(), "idem-replay", T0.plusSeconds(1));
        // 同幂等键同摘要重放返回原结果；不同摘要复用幂等键冲突；已消费预览换新键拒绝
        GrantsChanged replay = apply(TENANT, "r1", 1, "授权", changes, pv.previewRef(), "idem-replay", T0.plusSeconds(2));
        assertEquals(first, replay);
        assertEquals(2, ledger.roleVersion("r1"));
        assertReason("IDEM_KEY_CONFLICT", () -> apply(TENANT, "r1", 1, "授权",
                List.of(add("m1", "write", T0, T0.plus(Duration.ofDays(5)))), pv.previewRef(), "idem-replay", T0.plusSeconds(3)));
        assertReason("PREVIEW_CONSUMED", () -> apply(TENANT, "r1", 1, "授权", changes, pv.previewRef(), "idem-new", T0.plusSeconds(3)));
        // 预览过期
        PreviewResult shortPv = preview(TENANT, "r1", 2, "短预览",
                List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(5)))), T0, Duration.ofSeconds(5));
        assertReason("PREVIEW_EXPIRED", () -> apply(TENANT, "r1", 2, "短预览",
                List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(5)))), shortPv.previewRef(), "idem-short", T0.plusSeconds(6)));
        // 预览后身份/上下文代次变化须重新鉴权
        List<GrantChange> c3 = List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(5))));
        PreviewResult pv3 = preview(TENANT, "r1", 2, "再预览", c3, T0, Duration.ofMinutes(5));
        ledger.touchActor(ACTOR, CTX);
        assertReason("REAUTHORIZE_REQUIRED", () -> apply(TENANT, "r1", 2, "再预览", c3, pv3.previewRef(), "idem-reauth", T0.plusSeconds(1)));
        assertEquals(2, ledger.roleVersion("r1"));
    }

    @Test
    void ec332P05_01MigrationForbiddenConcurrentTenantStaleReauthorize() {
        Ledger migration = new Ledger();
        migration.createRole(TENANT, "A", "rLegacy", Set.of("read"), Set.of(), true, 1,
                Set.of("MEMBER|m1|o1|pol1|2026-01-01T00:00:00Z|2030-01-01T00:00:00Z"));
        assertEquals(1, migration.listGrants(TENANT).size());
        List<GrantChange> c = List.of(add("m2", "read", T0, T0.plus(Duration.ofDays(3))));
        PreviewResult pv = migration.preview(ACTOR, CTX, TENANT, "rLegacy", 1, "迁移后批量", c, CEILING, T0, Duration.ofMinutes(5));
        GrantsChanged done = migration.apply(ACTOR, CTX, TENANT, "rLegacy", 1, "迁移后批量", c, pv.previewRef(), "idem-mig", CEILING, T0.plusSeconds(1));
        assertEquals(1, done.added().size());
        assertEquals(2, migration.listGrants(TENANT).size());
        assertTrue(migration.listGrants(TENANT).stream().anyMatch(g -> g.permissions().equals(Set.of("legacy"))));
        // forbidden（超操作者上限）
        assertReason("FORBIDDEN", () -> migration.preview("limited", CTX, TENANT, "rLegacy", 2, "限制",
                List.of(add("m3", "read", T0, T0.plus(Duration.ofDays(1)))), Set.of(), T0, Duration.ofMinutes(5)));
        // concurrent：两个预览同版本，先提交者成功，后者 STALE_VERSION
        List<GrantChange> ca = List.of(add("m3", "read", T0, T0.plus(Duration.ofDays(1))));
        List<GrantChange> cb = List.of(add("m4", "read", T0, T0.plus(Duration.ofDays(1))));
        PreviewResult pa = preview(TENANT, "r1", 1, "并发A", ca, T0, Duration.ofMinutes(5));
        PreviewResult pb = preview(TENANT, "r1", 1, "并发B", cb, T0, Duration.ofMinutes(5));
        apply(TENANT, "r1", 1, "并发A", ca, pa.previewRef(), "idem-ca", T0.plusSeconds(1));
        assertReason("STALE_VERSION", () -> apply(TENANT, "r1", 1, "并发B", cb, pb.previewRef(), "idem-cb", T0.plusSeconds(2)));
        assertFalse(ledger.listGrants(TENANT).stream().anyMatch(g -> g.principalId().equals("m4")));
        // tenant
        assertReason("TENANT_MISMATCH", () -> preview("T2", "r1", 2, "跨租户", ca, T0, Duration.ofMinutes(5)));
        // stale：旧版本预览
        assertReason("STALE_VERSION", () -> preview(TENANT, "r1", 1, "旧版本", ca, T0, Duration.ofMinutes(5)));
        // reauthorize
        List<GrantChange> cr = List.of(add("m5", "read", T0, T0.plus(Duration.ofDays(1))));
        PreviewResult pr = preview(TENANT, "r1", 2, "重鉴权", cr, T0, Duration.ofMinutes(5));
        ledger.touchActor(ACTOR, CTX);
        assertReason("REAUTHORIZE_REQUIRED", () -> apply(TENANT, "r1", 2, "重鉴权", cr, pr.previewRef(), "idem-r", T0.plusSeconds(1)));
    }

    @Test
    void ec332P05_02DuplicateOppositeChangeAndZeroWrite() {
        List<GrantChange> dup = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(1))),
                add("m1", "read", T0, T0.plus(Duration.ofDays(1))));
        assertReason("DUPLICATE_CHANGE", () -> preview(TENANT, "r1", 1, "重复", dup, T0, Duration.ofMinutes(5)));
        List<GrantChange> opposite = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(1))),
                remove("m1", "read", T0, T0.plus(Duration.ofDays(1))));
        assertReason("OPPOSITE_CHANGE", () -> preview(TENANT, "r1", 1, "相反", opposite, T0, Duration.ofMinutes(5)));
        // zero-write：非法批次不改变角色版本、授权行与审计
        assertEquals(1, ledger.roleVersion("r1"));
        assertTrue(ledger.listGrants(TENANT).isEmpty());
        assertTrue(ledger.audits().isEmpty());
    }

    @Test
    void ec332P05_03MemberRoleGenerationExpiryPermissionAndReplay() {
        List<GrantChange> c = List.of(add("m1", "read", T0, T0.plus(Duration.ofMinutes(30))));
        PreviewResult pv = preview(TENANT, "r1", 1, "短时", c, T0, Duration.ofMinutes(5));
        apply(TENANT, "r1", 1, "短时", c, pv.previewRef(), "idem-s", T0.plusSeconds(1));
        assertEquals("NO_GRANT", ledger.authorize("mX", "r1", "read", T0.plusSeconds(2), 1, 1).reason()); // member
        assertEquals("NO_GRANT", ledger.authorize("m1", "r2", "read", T0.plusSeconds(2), 1, 1).reason()); // role
        assertReason("GENERATION_MISMATCH", () -> ledger.authorize("m1", "r1", "read", T0.plusSeconds(2), 1, 2)); // generation
        assertEquals("NO_GRANT", ledger.authorize("m1", "r1", "read", T0.plus(Duration.ofMinutes(30)), 1, 1).reason()); // expiry
        assertEquals("PERMISSION_DENIED", ledger.authorize("m1", "r1", "write", T0.plusSeconds(2), 1, 1).reason()); // permission
        assertReason("PREVIEW_CONSUMED", () -> apply(TENANT, "r1", 1, "短时", c, pv.previewRef(), "idem-replay-preview", T0.plusSeconds(2))); // replay
    }

    @Test
    void ec332P05_04UniqueGrantRowAuditAndClosedRoleRemoval() {
        List<GrantChange> changes = List.of(add("m1", "read", T0, T0.plus(Duration.ofDays(2))),
                add("m2", "write", T0, T0.plus(Duration.ofDays(2))));
        PreviewResult pv = preview(TENANT, "r1", 1, "双授权", changes, T0, Duration.ofMinutes(5));
        apply(TENANT, "r1", 1, "双授权", changes, pv.previewRef(), "idem-u", T0.plusSeconds(1));
        List<Grant> rows = ledger.listGrants(TENANT);
        assertEquals(2, rows.size());
        assertEquals(2, rows.stream().map(Grant::id).distinct().count());
        assertEquals(1, ledger.auditsFor("r1").size());
        assertEquals("idem-u", ledger.auditsFor("r1").get(0).batchId());
        // 关闭角色后禁止新增，但可撤销既有授权并追加唯一审计
        ledger.setRoleEnabled(TENANT, "r1", false);
        List<GrantChange> rm = List.of(remove("m1", "read", T0, T0.plus(Duration.ofDays(2))));
        PreviewResult pvRm = preview(TENANT, "r1", 2, "撤权", rm, T0.plusSeconds(2), Duration.ofMinutes(5));
        GrantsChanged removed = apply(TENANT, "r1", 2, "撤权", rm, pvRm.previewRef(), "idem-rm", T0.plusSeconds(3));
        assertEquals(1, removed.removed().size());
        assertEquals(1, ledger.listGrants(TENANT).size());
        List<GrantBatch.Audit> audits = ledger.auditsFor("r1");
        assertEquals(2, audits.size());
        assertEquals(audits.size(), audits.stream().map(GrantBatch.Audit::seq).distinct().count());
    }
}
