package hh.fieldpolicy.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.fieldpolicy.domain.FieldPolicy.FieldPolicyException;
import hh.fieldpolicy.domain.FieldPolicy.FieldResult;
import hh.fieldpolicy.domain.FieldPolicy.RenderedResult;
import hh.fieldpolicy.domain.FieldPolicy.RenderedRow;
import hh.fieldpolicy.domain.FieldPolicy.Row;
import hh.fieldpolicy.domain.FieldPolicy.Rule;
import hh.fieldpolicy.domain.FieldPolicy.Scope;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

/** P08 字段策略与写入检查集成测试：按行明文/脱敏、来源保留、探测拒绝与写入防护。 */
class FieldPolicyTest {
    private static final String RES = "docList";
    private static final String READ = "doc.read";
    private static final String EDIT = "doc.edit";
    private FieldPolicy policy;
    private List<Row> rows;

    @BeforeEach
    void setUp() {
        policy = new FieldPolicy();
        policy.addRule(new Rule("pol-name", "m1", RES, READ, "name", Scope.ALL, true, false));
        policy.addRule(new Rule("pol-self-phone", "m1", RES, READ, "phone", Scope.SELF, true, false));
        policy.addRule(new Rule("pol-mask-phone", "m1", RES, READ, "phone", Scope.ALL, false, true));
        policy.addRule(new Rule("pol-self-salary", "m1", RES, READ, "salary", Scope.SELF, true, false));
        policy.allowWrite(RES, EDIT, "name");
        rows = List.of(
                new Row(1, "m1", Map.of("name", "张三", "phone", "13800000001", "salary", "100")),
                new Row(2, "m2", Map.of("name", "李四", "phone", "13800000002", "salary", "200")));
    }

    private static void assertReason(String expected, Executable call) {
        try {
            call.execute();
        } catch (FieldPolicyException error) {
            assertEquals(expected, error.reason());
            return;
        } catch (Throwable other) {
            throw new AssertionError("unexpected exception", other);
        }
        throw new AssertionError("expected FieldPolicyException " + expected);
    }

    @Test
    void ac01TwoGrantsOnlySelfRowPlaintextAndMaskedBeforeBrowser() {
        RenderedResult result = policy.render("m1", RES, READ, rows, List.of("name", "phone"), null, null, null, null);
        RenderedRow self = result.rows().get(0);
        RenderedRow other = result.rows().get(1);
        assertEquals("13800000001", self.fields().get("phone"));
        assertEquals(List.of("pol-self-phone"), self.sources().get("phone"));
        assertEquals("***", other.fields().get("phone"));
        assertEquals(List.of("pol-mask-phone"), other.sources().get("phone"));
        assertFalse(other.fields().get("phone").contains("138"), "脱敏字段不得包含原文");
        assertEquals("张三", self.fields().get("name"));
        assertEquals("李四", other.fields().get("name"));
        // 未授权字段不返回
        assertReason("FIELD_DENIED", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("salary", "999")));
    }

    @Test
    void ac02SortProbeOwnerChangeAdminFieldAndExportRejected() {
        assertReason("SENSITIVE_SORT_DENIED", () -> policy.render("m1", RES, READ, rows, List.of("name", "phone"), "phone", null, null, null));
        assertReason("OWNER_CHANGE_FORBIDDEN", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("owner", "m2")));
        assertReason("ADMIN_FIELD_REJECTED", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("admin", "true")));
        assertReason("ADMIN_FIELD_REJECTED", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("tenantId", "T2")));
        assertReason("EXPORT_DENIED", () -> policy.render("m1", RES, READ, rows, List.of("name", "phone"), null, null, null, List.of("phone")));
        // 仅非敏感字段排序/导出/筛选正常
        RenderedResult ok = policy.render("m1", RES, READ, rows, List.of("name"), "name", Map.of("name", "张三"), null, List.of("name"));
        assertEquals(2, ok.rows().size());
        // 他人不可修改本人行
        assertReason("FORBIDDEN", () -> policy.update("m2", RES, EDIT, rows.get(0), Map.of("name", "x")));
        // 未授权字段修改拒绝
        assertReason("FIELD_DENIED", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("phone", "1")));
    }

    @Test
    void ac03SameSensitiveFieldDiffersByRowAndAllProbesRejected() {
        FieldResult ownPhone = policy.evaluate("m1", RES, READ, rows.get(0), "phone");
        FieldResult otherPhone = policy.evaluate("m1", RES, READ, rows.get(1), "phone");
        assertEquals("plaintext", ownPhone.mode());
        assertEquals("masked", otherPhone.mode());
        assertEquals("13800000001", ownPhone.value());
        assertEquals("***", otherPhone.value());
        // 同一字段在非本人行受限，借排序/聚合/筛选/导出探测均拒绝
        assertReason("SENSITIVE_SORT_DENIED", () -> policy.render("m1", RES, READ, rows, null, "phone", null, null, null));
        assertReason("SENSITIVE_AGGREGATE_DENIED", () -> policy.render("m1", RES, READ, rows, null, null, null, "phone", null));
        assertReason("SENSITIVE_FILTER_DENIED", () -> policy.render("m1", RES, READ, rows, null, null, Map.of("phone", "13800000002"), null, null));
        assertReason("EXPORT_DENIED", () -> policy.render("m1", RES, READ, rows, null, null, null, null, List.of("phone")));
        // 本人行唯一不存在的 salary 对非本人拒绝且不泄露
        assertEquals("plaintext", policy.evaluate("m1", RES, READ, rows.get(0), "salary").mode());
        assertEquals("denied", policy.evaluate("m1", RES, READ, rows.get(1), "salary").mode());
        assertReason("SENSITIVE_SORT_DENIED", () -> policy.render("m1", RES, READ, rows, null, "salary", null, null, null));
        // 全明文安全字段可聚合/筛选
        assertTrue(policy.render("m1", RES, READ, rows, null, null, Map.of("name", "李四"), "name", null).rows().size() == 2);
    }

    @Test
    void ec332P08_01PlaintextSortWriteAndRowSource() {
        // plaintext：本人明文、非本人脱敏，且渲染裁剪先于返回
        RenderedRow self = policy.render("m1", RES, READ, rows.subList(0, 1), List.of("phone"), null, null, null, null).rows().get(0);
        RenderedRow other = policy.render("m1", RES, READ, rows.subList(1, 2), List.of("phone"), null, null, null, null).rows().get(0);
        assertEquals("13800000001", self.fields().get("phone"));
        assertEquals("***", other.fields().get("phone"));
        // sort：敏感字段排序探测拒绝
        assertReason("SENSITIVE_SORT_DENIED", () -> policy.render("m1", RES, READ, rows, null, "phone", null, null, null));
        // write：允许字段按本人范围写入，额外管理字段/改负责人/越权拒绝
        Row updated = policy.update("m1", RES, EDIT, rows.get(0), Map.of("name", "张三改", "owner", "m1"));
        assertEquals("张三改", updated.values().get("name"));
        assertReason("OWNER_CHANGE_FORBIDDEN", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("owner", "m2")));
        assertReason("ADMIN_FIELD_REJECTED", () -> policy.update("m1", RES, EDIT, rows.get(0), Map.of("role", "admin")));
        assertReason("FORBIDDEN", () -> policy.update("m1", RES, EDIT, rows.get(1), Map.of("name", "x")));
        // row-source：逐行来源与模式准确，不拼额外来源
        FieldResult own = policy.evaluate("m1", RES, READ, rows.get(0), "phone");
        FieldResult otherResult = policy.evaluate("m1", RES, READ, rows.get(1), "phone");
        assertEquals(List.of("pol-self-phone"), own.sources());
        assertEquals(List.of("pol-mask-phone"), otherResult.sources());
        assertEquals("denied", policy.evaluate("m1", RES, READ, rows.get(1), "salary").mode());
        assertEquals(List.of(), policy.evaluate("m1", RES, READ, rows.get(1), "salary").sources());
    }
}
