package hh.query.interfaces;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.Method;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

import hh.query.interfaces.VersionQuery.Principal;

/**
 * BC-015 版本中心只读查询测试：AC01 覆盖筛选、双环境对比、缺失声明、详情三列、混合不关单、
 * 升级逾期与灰度不关单及契约字段；AC02 覆盖无权限/跨范围拒绝、只读面无写入口、零增量、
 * 缺回执不得成功、过期/无策略只读观测不放行。
 */
class VersionQueryTest {

    private static final Instant CLOCK = Instant.parse("2027-01-01T00:00:00Z");
    private static final Set<String> ALLOWED = Set.of("A", "B");

    private static VersionQuery query() {
        return new VersionQuery(CLOCK);
    }

    private static Principal reader() {
        return new Principal("reader", Set.of(VersionQuery.PERMISSION_READ), ALLOWED);
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> items(Map<String, Object> body) {
        return (List<Map<String, Object>>) body.get("items");
    }

    // ---------- AC01 ----------

    @Test
    void ac01ListFiltersByAppEnvOwnerCapabilityStatus() {
        VersionQuery q = query();
        Principal p = reader();

        Map<String, Object> all = q.listVersions(p, null, null, null, null, null, null, null);
        assertEquals(4, all.get("total"));
        assertEquals(1, all.get("unknown"));
        assertEquals(4, items(all).size());

        assertEquals(2, q.listVersions(p, "A", null, null, null, null, null, null).get("total"));
        assertEquals(2, q.listVersions(p, "B", null, null, null, null, null, null).get("total"));
        assertEquals(2, q.listVersions(p, null, "prod", null, null, null, null, null).get("total"));
        assertEquals(2, q.listVersions(p, null, null, "team1", null, null, null, null).get("total"));
        assertEquals(2, q.listVersions(p, null, null, null, "messages.bulk", null, null, null).get("total"));
        assertEquals(1, q.listVersions(p, null, null, null, null, "ROLLED_BACK", null, null).get("total"));
        assertEquals(2, q.listVersions(p, null, null, null, null, "UNVERIFIED", null, null).get("total"));
        assertEquals(1, q.listVersions(p, null, null, null, null, "MIXED", null, null).get("total"));

        Map<String, Object> aProd = q.listVersions(p, "A", "prod", null, null, null, null, null);
        assertEquals(1, aProd.get("total"));
        assertEquals("ROLLED_BACK", items(aProd).get(0).get("status"));
    }

    @Test
    void ac01ListTwoEnvironmentsCompareOldInstanceAndAffectedCapability() {
        VersionQuery q = query();
        Principal p = reader();
        Map<String, Object> body = q.listVersions(p, "A", null, null, null, null, null, null);
        Map<String, Object> test = items(body).stream().filter(r -> "test".equals(r.get("env"))).findFirst().orElseThrow();
        Map<String, Object> prod = items(body).stream().filter(r -> "prod".equals(r.get("env"))).findFirst().orElseThrow();

        assertEquals("1.0.0", test.get("baseline"));
        assertEquals("MIXED", test.get("status"));
        assertEquals(List.of("messages.bulk"), test.get("capabilities"));

        assertEquals("1.0.0", prod.get("baseline"));
        assertEquals("ROLLED_BACK", prod.get("status"));
        assertEquals(List.of("messages.bulk"), prod.get("capabilities"));
        assertTrue(String.valueOf(prod.get("note")).contains("旧实例/回退"));
        assertTrue(String.valueOf(prod.get("note")).contains("messages.bulk"));
    }

    @Test
    void ac01ListMissingDeclarationMarkedAndUnknownCount() {
        VersionQuery q = query();
        Principal p = reader();
        Map<String, Object> body = q.listVersions(p, "B", "prod", null, null, null, null, null);
        assertEquals(1, body.get("total"));
        assertEquals(1, body.get("unknown"));
        Map<String, Object> row = items(body).get(0);
        assertEquals(Boolean.FALSE, row.get("declared"));
        assertNull(row.get("baseline"));
        assertTrue(String.valueOf(row.get("note")).contains("声明缺失"));

        Map<String, Object> all = q.listVersions(p, null, null, null, null, null, null, null);
        assertEquals(1, all.get("unknown"));
    }

    @Test
    void ac01DetailTargetsBuildsBatchesAndMissingReceiptUnverified() {
        VersionQuery q = query();
        Principal p = reader();
        Map<String, Object> detail = q.detail(p, "B", "test");

        assertEquals(1, ((List<?>) detail.get("targets")).size());
        assertEquals(1, ((List<?>) detail.get("builds")).size());
        assertEquals(1, ((List<?>) detail.get("batches")).size());
        assertEquals("UNVERIFIED", detail.get("confidence"));

        @SuppressWarnings("unchecked")
        Map<String, Object> batch = ((List<Map<String, Object>>) detail.get("batches")).get(0);
        assertEquals(Boolean.TRUE, batch.get("receipt_missing"));
        assertNull(batch.get("evidence_ref"));
        assertEquals("cfg3", batch.get("config_ver"));
        assertEquals("V1", batch.get("migration"));
        assertTrue((Double) batch.get("traffic") > 0);
        assertEquals(Boolean.TRUE, batch.get("healthy"));
        assertNotNull(batch.get("observed_at"));

        @SuppressWarnings("unchecked")
        Map<String, Object> build = ((List<Map<String, Object>>) detail.get("builds")).get(0);
        assertNotNull(build.get("digest"));
        assertEquals("rev2", build.get("revision_id"));
        assertNotNull(build.get("built_at"));
        assertNotNull(build.get("resolved"));
    }

    @Test
    void ac01DetailMixedBatchDoesNotClose() {
        VersionQuery q = query();
        Principal p = reader();
        Map<String, Object> detail = q.detail(p, "A", "test");
        assertEquals("MIXED", detail.get("confidence"));
        assertFalse("VERIFIED".equals(detail.get("confidence")));

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> batches = (List<Map<String, Object>>) detail.get("batches");
        Map<String, Object> settled = batches.stream().filter(b -> Boolean.FALSE.equals(b.get("mixed"))).findFirst().orElseThrow();
        Map<String, Object> mixed = batches.stream().filter(b -> Boolean.TRUE.equals(b.get("mixed"))).findFirst().orElseThrow();
        assertEquals(Boolean.FALSE, settled.get("receipt_missing"));
        assertNotNull(settled.get("evidence_ref"));
        assertEquals(Boolean.TRUE, mixed.get("mixed"));
        assertEquals(Boolean.TRUE, mixed.get("receipt_missing"));
        assertNull(mixed.get("evidence_ref"));
    }

    @Test
    void ac01UpgradesFilterOverdueByServerClockAndGrayNotClosed() {
        VersionQuery q = query();
        Principal p = reader();

        Map<String, Object> gray = q.upgrades(p, "B", "test", null, null, null, null);
        assertEquals(1, gray.get("total"));
        assertEquals(1, gray.get("pending"));
        Map<String, Object> row = items(gray).get(0);
        assertEquals("PENDING", row.get("status"));
        assertEquals("PENDING", row.get("decision"));
        assertEquals(Boolean.FALSE, row.get("overdue"));
        assertNull(row.get("evidence_ref"));

        // 逾期条目按服务端时钟判定：A/prod 回退与 B/prod 阻塞均已逾期，且不进入 pending
        List<Map<String, Object>> overdue = new java.util.ArrayList<>();
        overdue.addAll(items(q.upgrades(p, "A", "prod", null, Boolean.TRUE, null, null)));
        overdue.addAll(items(q.upgrades(p, "B", "prod", null, Boolean.TRUE, null, null)));
        assertEquals(2, overdue.size());
        for (Map<String, Object> entry : overdue) {
            assertEquals(Boolean.TRUE, entry.get("overdue"));
            assertFalse("PENDING".equals(entry.get("status")));
        }

        List<Map<String, Object>> notOverdue = new java.util.ArrayList<>();
        notOverdue.addAll(items(q.upgrades(p, "A", "test", null, Boolean.FALSE, null, null)));
        notOverdue.addAll(items(q.upgrades(p, "B", "test", null, Boolean.FALSE, null, null)));
        assertEquals(2, notOverdue.size());
        assertEquals(1, notOverdue.stream().filter(r -> "PENDING".equals(r.get("status"))).count());

        Map<String, Object> rolledBack = q.upgrades(p, "A", "prod", null, null, null, null);
        assertEquals(1, rolledBack.get("total"));
        assertEquals("ROLLED_BACK", items(rolledBack).get(0).get("status"));
    }

    @Test
    void ac01ApiResponsesContractFieldsAndCounts() {
        VersionQuery q = query();
        Principal p = reader();

        Map<String, Object> list = q.listVersions(p, null, null, null, null, null, null, null);
        assertTrue(list.keySet().containsAll(Set.of("items", "unknown", "total", "request_id")));
        Map<String, Object> listRow = items(list).get(0);
        assertTrue(listRow.keySet().containsAll(Set.of("app_id", "env", "baseline", "owner_id",
                "capabilities", "revision_id", "status")));

        Map<String, Object> detail = q.detail(p, "A", "test");
        assertTrue(detail.keySet().containsAll(Set.of("targets", "builds", "batches", "confidence", "request_id")));
        @SuppressWarnings("unchecked")
        Map<String, Object> batch = ((List<Map<String, Object>>) detail.get("batches")).get(0);
        assertTrue(batch.keySet().containsAll(Set.of("app_id", "env", "batch", "digest", "config_ver",
                "migration", "traffic", "healthy", "observed_at", "evidence_ref")));
        @SuppressWarnings("unchecked")
        Map<String, Object> build = ((List<Map<String, Object>>) detail.get("builds")).get(0);
        assertTrue(build.keySet().containsAll(Set.of("digest", "revision_id", "resolved", "evidence_ref", "built_at")));

        Map<String, Object> upgrades = q.upgrades(p, "A", "test", null, null, null, null);
        assertTrue(upgrades.keySet().containsAll(Set.of("items", "pending", "total", "request_id")));
        Map<String, Object> upgradeRow = items(upgrades).get(0);
        assertTrue(upgradeRow.keySet().containsAll(Set.of("upgrade_id", "status", "decision", "rule_id",
                "owner_id", "reason", "target", "affected", "deadline", "evidence_ref", "overdue")));
    }

    // ---------- AC02 ----------

    @Test
    void ac02MissingReadPermissionRejectedWithoutData() {
        VersionQuery q = query();
        Principal anonymous = new Principal("anon", Set.of(), ALLOWED);
        VersionQuery.RejectedException e1 = assertThrows(VersionQuery.RejectedException.class,
                () -> q.listVersions(anonymous, null, null, null, null, null, null, null));
        assertEquals(VersionQuery.Reason.UNAUTHORIZED, e1.reason());
        VersionQuery.RejectedException e2 = assertThrows(VersionQuery.RejectedException.class,
                () -> q.detail(anonymous, "A", "test"));
        assertEquals(VersionQuery.Reason.UNAUTHORIZED, e2.reason());
        VersionQuery.RejectedException e3 = assertThrows(VersionQuery.RejectedException.class,
                () -> q.upgrades(anonymous, "A", "test", null, null, null, null));
        assertEquals(VersionQuery.Reason.UNAUTHORIZED, e3.reason());
        assertEquals(0, q.servedRecords());
    }

    @Test
    void ac02CrossAppScopeDetailRejectedWithoutData() {
        VersionQuery q = query();
        Principal scoped = new Principal("reader", Set.of(VersionQuery.PERMISSION_READ), Set.of("A"));

        VersionQuery.RejectedException e = assertThrows(VersionQuery.RejectedException.class,
                () -> q.detail(scoped, "B", "test"));
        assertEquals(VersionQuery.Reason.FORBIDDEN, e.reason());
        VersionQuery.RejectedException e2 = assertThrows(VersionQuery.RejectedException.class,
                () -> q.upgrades(scoped, "B", "test", null, null, null, null));
        assertEquals(VersionQuery.Reason.FORBIDDEN, e2.reason());

        // 授权范围内可读；跨范围条目不进入清单
        Map<String, Object> list = q.listVersions(scoped, null, null, null, null, null, null, null);
        assertEquals(2, list.get("total"));
        assertEquals(1, ((List<?>) q.detail(scoped, "A", "test").get("targets")).size());
    }

    @Test
    void ac02ReadOnlySurfaceHasNoWriteEntrypoints() {
        Set<String> forbidden = Set.of("register", "publish", "approve", "policy", "exempt", "rollback",
                "update", "create", "delete", "write", "save", "apply", "submit", "reopen", "reject",
                "close", "merge", "modify", "remove", "grant", "revoke");
        for (Method method : VersionQuery.class.getMethods()) {
            String name = method.getName().toLowerCase();
            for (String token : forbidden) {
                assertFalse(name.contains(token), "write entrypoint exposed: " + method.getName());
            }
        }
    }

    @Test
    void ac02UnknownRouteAndRejectedCallsZeroRowIncrement() {
        VersionQuery q = query();
        Principal p = reader();
        int before = q.servedRecords();

        VersionQuery.RejectedException missing = assertThrows(VersionQuery.RejectedException.class,
                () -> q.detail(p, "", "test"));
        assertEquals(VersionQuery.Reason.INVALID_INPUT, missing.reason());
        VersionQuery.RejectedException unknown = assertThrows(VersionQuery.RejectedException.class,
                () -> q.detail(p, "A", "ghost-env"));
        assertEquals(VersionQuery.Reason.NOT_FOUND, unknown.reason());

        assertEquals(before, q.servedRecords());

        Map<String, Object> ok = q.listVersions(p, "B", "prod", null, null, null, null, null);
        assertTrue(q.servedRecords() >= before + (Integer) ok.get("total"));
    }

    @Test
    void ac02MissingReceiptNeverYieldsVerifiedStatus() {
        VersionQuery q = query();
        Principal p = reader();
        for (String[] key : new String[][]{{"A", "test"}, {"A", "prod"}, {"B", "test"}, {"B", "prod"}}) {
            Map<String, Object> detail = q.detail(p, key[0], key[1]);
            String confidence = String.valueOf(detail.get("confidence"));
            assertFalse(Set.of("VERIFIED", "ALLOW", "SUCCESS", "OK", "CLOSED").contains(confidence));
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> batches = (List<Map<String, Object>>) detail.get("batches");
            for (Map<String, Object> batch : batches) {
                if (Boolean.TRUE.equals(batch.get("receipt_missing"))) {
                    assertNull(batch.get("evidence_ref"));
                    assertFalse(Boolean.TRUE.equals(batch.get("healthy")) && "VERIFIED".equals(confidence));
                }
            }
        }
    }

    @Test
    void ac02ExpiredOrNoPolicyObservationNeverAllowsSuccess() {
        VersionQuery q = query();
        Principal p = reader();
        Set<String> successDecisions = Set.of("ALLOW", "ALLOWED", "SUCCESS", "CLOSED", "COMPLETED");
        List<Map<String, Object>> all = new java.util.ArrayList<>();
        for (String[] key : new String[][]{{"A", "test"}, {"A", "prod"}, {"B", "test"}, {"B", "prod"}}) {
            all.addAll(items(q.upgrades(p, key[0], key[1], null, null, null, null)));
        }
        assertEquals(4, all.size());
        for (Map<String, Object> row : all) {
            assertFalse(successDecisions.contains(String.valueOf(row.get("decision"))));
            assertFalse(successDecisions.contains(String.valueOf(row.get("status"))));
            if (Boolean.TRUE.equals(row.get("overdue"))) {
                assertTrue("BLOCKED".equals(row.get("status")) || "ROLLED_BACK".equals(row.get("status")));
            }
        }
        // 缺有效策略声明的阻塞条目不得给出成功放行
        Map<String, Object> blocked = q.upgrades(p, "B", "prod", null, null, null, null);
        assertEquals("BLOCK", items(blocked).get(0).get("decision"));
        assertEquals(Boolean.TRUE, items(blocked).get(0).get("overdue"));
    }
}
