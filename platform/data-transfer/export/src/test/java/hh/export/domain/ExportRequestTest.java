package hh.export.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.export.domain.ExportRequest.AuditEvent;
import hh.export.domain.ExportRequest.DownloadDecision;
import hh.export.domain.ExportRequest.ExecutionResult;
import hh.export.domain.ExportRequest.ExportException;
import hh.export.domain.ExportRequest.Page;
import hh.export.domain.ExportRequest.Row;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class ExportRequestTest {
    private static final String T = "T1";
    private static final String M = "m1";

    private ExportRequest exports;

    @BeforeEach
    void setUp() {
        exports = new ExportRequest();
        List<Row> rows = List.of(
                row("r1", "dept-a", "13900000001", "张三", "secret-a1"),
                row("r2", "dept-a", "13900000002", "李四", "secret-a2"),
                row("r3", "dept-b", "13900000003", "王五", "secret-b1"),
                row("r4", "dept-b", "13900000004", "赵六", "secret-b2"),
                row("r5", "dept-c", "13900000005", "钱七", "secret-c1"));
        exports.registerSource(T, "orders", List.of("id", "department", "name", "phone"), rows);
        exports.registerFilter(T, "orders", "active-filter", row -> !row.id().equals("r4"));
        exports.setFieldMasked(T, "orders", "phone", true);
        exports.grant(T, M, "export.create", Set.of("dept-a", "dept-b"));
        exports.grant(T, M, "export.execute", Set.of("dept-a", "dept-b"));
        exports.grant(T, M, "export.download", Set.of("dept-a", "dept-b"));
    }

    private static Row row(String id, String dept, String phone, String name, String ssn) {
        return new Row(id, dept, "2027-01-01T00:00:00Z", Map.of(
                "id", id, "department", dept, "name", name, "phone", phone, "ssn", ssn));
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (ExportException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01FiveRecordsAuthorizedThreeOnlyPhoneMaskedAndUnrequestedFieldAbsent() {
        String job = exports.create(T, M, "app1", "monthly-report", "orders", List.of("name", "phone"), "active-filter");
        ExecutionResult result = exports.execute(T, M, job);
        assertEquals(3, result.rowCount());
        assertEquals(List.of("name", "phone"), result.fields());
        String content = exports.download(T, M, job);
        String[] lines = content.trim().split("\n");
        assertEquals(4, lines.length);
        assertTrue(content.contains("r1") && content.contains("r2") && content.contains("r3"));
        assertFalse(content.contains("r4") && !content.contains("r5"));
        assertTrue(content.contains("139****0001"));
        assertFalse(content.contains("13900000001"));
        assertFalse(content.contains("ssn"));
        assertFalse(content.contains("secret-"));
        List<AuditEvent> audit = exports.auditEvents(T);
        assertTrue(audit.stream().anyMatch(event -> event.action().equals("export.create.success")));
        assertTrue(audit.stream().anyMatch(event -> event.action().equals("export.execute.success")));
        assertTrue(audit.stream().anyMatch(event -> event.action().equals("export.download.success")));
    }

    @Test
    void ac02ThreeAuthorizationsAndSqlOrColumnInputsRejectedWithoutDelivery() {
        String job = exports.create(T, M, "app1", "report", "orders", List.of("name", "phone"), "active-filter");
        exports.revoke(T, M, "export.execute");
        assertReason("UNAUTHORIZED_EXECUTE", () -> exports.execute(T, M, job));
        exports.grant(T, M, "export.execute", null);
        exports.revoke(T, M, "export.download");
        exports.execute(T, M, job);
        assertReason("UNAUTHORIZED_DOWNLOAD", () -> exports.download(T, M, job));
        exports.grant(T, M, "export.download", null);

        exports.revoke(T, M, "export.create");
        assertReason("UNAUTHORIZED_CREATE",
                () -> exports.create(T, M, "app1", "report", "orders", List.of("name"), "active-filter"));
        exports.grant(T, M, "export.create", null);

        assertReason("FIELD_NOT_ALLOWED",
                () -> exports.create(T, M, "app1", "report", "orders", List.of("name", "ssn"), "active-filter"));
        assertReason("INVALID_FIELD",
                () -> exports.create(T, M, "app1", "report", "orders", List.of("name; DROP TABLE orders"), "active-filter"));
        assertReason("INVALID_FILTER",
                () -> exports.create(T, M, "app1", "report", "orders", List.of("name"), "active' OR 1=1"));
        assertReason("UNKNOWN_FILTER",
                () -> exports.create(T, M, "app1", "report", "orders", List.of("name"), "missing-filter"));
        assertReason("UNKNOWN_SOURCE",
                () -> exports.create(T, M, "app1", "report", "unknown", List.of("name"), "active-filter"));
        assertReason("FORBIDDEN", () -> exports.execute(T, "m2", job));
        assertEquals(0, exports.auditEvents(T).stream().filter(event -> event.action().equals("export.download.success")).count());
    }

    @Test
    void ac03V3A12ScopeNarrowedAndFieldPolicyChangedInvalidateOldArtifactsAndRebuildOnlyAllowed() {
        exports.setDepartments(T, M, Set.of("dept-a", "dept-b", "dept-c"));
        exports.setFieldMasked(T, "orders", "phone", false);
        String oldJob = exports.create(T, M, "app1", "report", "orders", List.of("name", "phone"), "active-filter");
        exports.execute(T, M, oldJob);
        String oldRef = exports.auditEvents(T).stream().filter(e -> e.jobId().equals(oldJob) && e.action().equals("export.execute.success"))
                .findFirst().orElseThrow().detail().replace("ref=", "").split(",")[0];
        String oldContent = exports.download(T, M, oldJob);
        assertTrue(oldContent.contains("13900000001"));

        exports.revoke(T, M, "export.download");
        exports.revoke(T, M, "export.execute");
        exports.grant(T, M, "export.download", null);
        exports.grant(T, M, "export.execute", null);
        // 剩余导出权限有效但部门从三个收窄至一个：旧件与历史直链均拒绝
        exports.setDepartments(T, M, Set.of("dept-a"));
        DownloadDecision narrowed = exports.revalidate(T, M, oldJob);
        assertFalse(narrowed.allowed());
        assertEquals("SCOPE_NARROWED", narrowed.reason());
        assertReason("ARTIFACT_REVOKED", () -> exports.download(T, M, oldJob));
        assertReason("ARTIFACT_REVOKED", () -> exports.downloadByRef(T, M, oldRef));
        ExecutionResult rebuilt = exports.execute(T, M, oldJob);
        assertEquals(2, rebuilt.rowCount());
        String rebuiltContent = exports.download(T, M, oldJob);
        assertTrue(rebuiltContent.contains("r1") && rebuiltContent.contains("r2"));
        assertFalse(rebuiltContent.contains("r3") || rebuiltContent.contains("r5"));

        // 字段策略由明文变脱敏：旧制品失效，重建按当前策略脱敏
        String plainJob = exports.create(T, M, "app1", "report", "orders", List.of("name", "phone"), "active-filter");
        exports.execute(T, M, plainJob);
        assertTrue(exports.download(T, M, plainJob).contains("13900000001"));
        exports.setFieldMasked(T, "orders", "phone", true);
        DownloadDecision policy = exports.revalidate(T, M, plainJob);
        assertFalse(policy.allowed());
        assertEquals("POLICY_CHANGED", policy.reason());
        assertReason("ARTIFACT_REVOKED", () -> exports.download(T, M, plainJob));
        exports.execute(T, M, plainJob);
        String masked = exports.download(T, M, plainJob);
        assertTrue(masked.contains("139****0001"));
        assertFalse(masked.contains("13900000001"));
        assertTrue(exports.auditEvents(T).stream().anyMatch(e -> e.action().equals("export.revalidate.stale")));
    }

    @Test
    void ac04SameTimestampCompositeCursorNoGapOrDuplicateAndBoundToSubjectFilterScopePermission() {
        exports.setDepartments(T, M, Set.of("dept-a", "dept-b"));
        exports.grant(T, "m2", "export.execute", Set.of("dept-a", "dept-b"));
        String job = exports.create(T, M, "app1", "report", "orders", List.of("name"), "active-filter");
        Page first = exports.executePage(T, M, job, "active-filter", null, 2);
        assertEquals(2, first.rows().size());
        assertFalse(first.done());
        assertNotNull(first.nextCursor());
        assertEquals(3, first.total());
        Page second = exports.executePage(T, M, job, "active-filter", first.nextCursor(), 2);
        assertEquals(1, second.rows().size());
        assertTrue(second.done());
        assertNull(second.nextCursor());
        List<String> ids = List.of(first.rows().get(0).get("id"), first.rows().get(1).get("id"), second.rows().get(0).get("id"));
        assertEquals(List.of("r1", "r2", "r3"), ids);

        // 换主体
        assertReason("FORBIDDEN", () -> exports.executePage(T, "m2", job, "active-filter", first.nextCursor(), 2));
        // 改筛选
        assertReason("CURSOR_FILTER_MISMATCH", () -> exports.executePage(T, M, job, "other-filter", first.nextCursor(), 2));
        // 权限范围变化不得沿用旧游标
        exports.setDepartments(T, M, Set.of("dept-a"));
        assertReason("CURSOR_SCOPE_CHANGED", () -> exports.executePage(T, M, job, "active-filter", first.nextCursor(), 2));
        // 执行权限撤销后不得继续翻页
        exports.setDepartments(T, M, Set.of("dept-a", "dept-b"));
        exports.revoke(T, M, "export.execute");
        assertReason("UNAUTHORIZED_EXECUTE", () -> exports.executePage(T, M, job, "active-filter", first.nextCursor(), 2));
    }

    @Test
    void ec332DuringGenerationPolicyChangeRebuildUsesNewVersionAndOldFileRejected() {
        exports.setFieldMasked(T, "orders", "phone", false);
        String oldJob = exports.create(T, M, "app1", "report", "orders", List.of("phone"), "active-filter");
        ExecutionResult oldResult = exports.execute(T, M, oldJob);
        exports.setFieldMasked(T, "orders", "phone", true);
        String newJob = exports.create(T, M, "app1", "report", "orders", List.of("phone"), "active-filter");
        ExecutionResult newResult = exports.execute(T, M, newJob);
        assertReason("POLICY_CHANGED", () -> exports.download(T, M, oldJob));
        assertTrue(oldResult.policyVersion() != newResult.policyVersion());
        String newContent = exports.download(T, M, newJob);
        assertTrue(newContent.contains("139****"));
        assertFalse(newContent.contains("13900000001"));
    }

    @Test
    void ec332BeforeDownloadPolicyChangeRevokesOldArtifact() {
        exports.setFieldMasked(T, "orders", "phone", false);
        String job = exports.create(T, M, "app1", "report", "orders", List.of("phone"), "active-filter");
        exports.execute(T, M, job);
        exports.setFieldMasked(T, "orders", "phone", true);
        DownloadDecision decision = exports.revalidate(T, M, job);
        assertFalse(decision.allowed());
        assertEquals("POLICY_CHANGED", decision.reason());
    }

    @Test
    void ec332DirectLinkRejectedAfterPolicyChange() {
        exports.setFieldMasked(T, "orders", "phone", false);
        String job = exports.create(T, M, "app1", "report", "orders", List.of("phone"), "active-filter");
        String ref = exports.execute(T, M, job).refId();
        exports.setFieldMasked(T, "orders", "phone", true);
        assertReason("POLICY_CHANGED", () -> exports.downloadByRef(T, M, ref));
    }
}
