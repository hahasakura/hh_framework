package hh.dictionary.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.dictionary.domain.Dictionary.DictionaryException;
import hh.dictionary.domain.Dictionary.Item;
import java.util.List;
import org.junit.jupiter.api.Test;

class DictionaryTest {
    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (DictionaryException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01TwoTenantsSameCodeDifferentLabelsDisableHidesOptionButHistoryResolves() {
        Dictionary t1 = Dictionary.of("T1", "A", "status");
        Dictionary t2 = Dictionary.of("T2", "A", "status");
        t1.revise("T1", "m1", "启用", 1, true, 0);
        t2.revise("T2", "m1", "停用", 1, true, 0);
        assertEquals("启用", t1.resolveLabel("m1").orElseThrow());
        assertEquals("停用", t2.resolveLabel("m1").orElseThrow());

        // 停用后新选择项消失，但旧记录与历史版本仍能解析标签
        long v2 = t1.revise("T1", "m1", "已启用", 2, false, 1);
        assertTrue(t1.options().isEmpty());
        assertEquals("已启用", t1.resolveLabel("m1").orElseThrow());
        assertEquals("启用", t1.resolveLabelAt("m1", 1).orElseThrow());
        assertEquals(List.of("启用", "已启用"), t1.history("m1").stream().map(h -> h.item().label()).toList());

        // 恢复到历史版本只追加新修订，不改写历史
        long v3 = t1.restore("T1", 1, v2);
        assertTrue(t1.options().stream().map(Item::code).anyMatch("m1"::equals));
        assertEquals("启用", t1.resolveLabel("m1").orElseThrow());
        assertEquals(3, v3);
        assertEquals(3, t1.history("m1").size());
        // 缓存键按租户、产品、版本隔离
        assertNotEquals(t1.cacheKey(), t2.cacheKey());
        assertNotEquals(Dictionary.cacheKey("T1", "A", "status", 1), Dictionary.cacheKey("T1", "A", "status", 2));
        assertNotEquals(Dictionary.cacheKey("T1", "A", "status", 1), Dictionary.cacheKey("T2", "A", "status", 1));
    }

    @Test
    void ac02DuplicateCodeUnknownKindCrossTenantAndStaleVersionRejected() {
        assertReason("UNKNOWN_KIND", () -> Dictionary.of("T1", "A", "secret-kind"));
        Dictionary d = Dictionary.of("T1", "A", "status");
        d.revise("T1", "item1", "标签一", 1, true, 0);
        // 大小写重复编码拒绝且不改变版本
        assertReason("DUPLICATE_CODE", () -> d.revise("T1", "ITEM1", "重复", 2, true, 1));
        assertEquals(1, d.revision());
        // 越权跨租户写入拒绝，其他租户数据不变
        assertReason("CROSS_TENANT", () -> d.revise("T2", "item2", "越权", 2, true, 1));
        assertEquals(1, d.revision());
        assertTrue(d.resolveLabel("item2").isEmpty());
        // 旧版本覆盖拒绝
        assertReason("VERSION_CONFLICT", () -> d.revise("T1", "item1", "过期", 1, true, 0));
        // 非法输入拒绝
        assertReason("INVALID_CODE", () -> d.revise("T1", "  ", "空", 1, true, 1));
        assertReason("INVALID_LABEL", () -> d.revise("T1", "item2", " ", 1, true, 1));
        assertReason("INVALID_ORDINAL", () -> d.revise("T1", "item2", "负序号", -1, true, 1));
        assertReason("REVISION_NOT_FOUND", () -> d.restore("T1", 99, 1));
    }
}
