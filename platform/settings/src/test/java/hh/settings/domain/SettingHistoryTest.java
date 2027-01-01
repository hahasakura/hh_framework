package hh.settings.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.settings.domain.SettingHistory.Actor;
import hh.settings.domain.SettingHistory.ChangeResult;
import hh.settings.domain.SettingHistory.EffectiveValue;
import hh.settings.domain.SettingHistory.Layer;
import hh.settings.domain.SettingHistory.Mode;
import hh.settings.domain.SettingHistory.PublishedSnapshot;
import hh.settings.domain.SettingHistory.SettingException;
import hh.settings.domain.SettingHistory.SnapshotReader;
import hh.settings.domain.SettingHistory.ValueType;
import org.junit.jupiter.api.Test;

class SettingHistoryTest {
    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (SettingException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01LayerPrecedenceRemoveOverrideFallsBackAndHistoryRemainsResolvable() {
        SettingHistory history = SettingHistory.open("T1", "A");
        Actor admin = Actor.admin("T1");

        ChangeResult base = history.change(admin, "feature.name", Layer.DEFAULT, ValueType.STRING, "base",
                Mode.APPLY, 0L);
        assertEquals(1, base.version());
        history.change(admin, "feature.name", Layer.TENANT, ValueType.STRING, "tenant", Mode.APPLY, 1L);
        ChangeResult app = history.change(admin, "feature.name", Layer.APP, ValueType.STRING, "app",
                Mode.APPLY, 2L);
        assertEquals(3, app.version());
        assertEquals("app", history.read(admin, "feature.name").value());
        assertEquals("APP", history.read(admin, "feature.name").source());

        // 删除产品覆盖后回退到租户覆盖
        ChangeResult removedApp = history.removeOverride(admin, "feature.name", Layer.APP, 3L);
        assertEquals(4, removedApp.version());
        EffectiveValue tenantEffective = history.read(admin, "feature.name");
        assertEquals("tenant", tenantEffective.value());
        assertEquals("TENANT", tenantEffective.source());

        // 删除租户覆盖后回退到默认值
        ChangeResult removedTenant = history.removeOverride(admin, "feature.name", Layer.TENANT, 4L);
        assertEquals(5, removedTenant.version());
        EffectiveValue defaultEffective = history.read(admin, "feature.name");
        assertEquals("base", defaultEffective.value());
        assertEquals("DEFAULT", defaultEffective.source());

        // 旧版本仍可解析，历史与审计只追加
        assertEquals("app", history.resolveAt("feature.name", 3L).value());
        assertEquals("APP", history.resolveAt("feature.name", 3L).source());
        assertEquals(5, history.history("feature.name").size());
        assertTrue(history.history("feature.name").stream().anyMatch(item -> item.removed()));
        assertEquals(5, history.auditTrail().size());
    }

    @Test
    void ac01PreviewDoesNotMutateAndRestoreAppendsHigherVersionWithoutOverwritingHistory() {
        SettingHistory history = SettingHistory.open("T1", "A");
        Actor admin = Actor.admin("T1");
        history.change(admin, "limit.retry", Layer.DEFAULT, ValueType.INT, "0010", Mode.APPLY, 0L);

        // 预览只返回前后差异，不改版本、历史与审计
        ChangeResult preview = history.change(admin, "limit.retry", Layer.APP, ValueType.INT, "20",
                Mode.PREVIEW, 1L);
        assertTrue(preview.preview());
        assertEquals("10", preview.previous());
        assertEquals("20", preview.next());
        assertEquals("APP", preview.source());
        assertEquals(1, history.version());
        assertEquals(1, history.auditTrail().size());
        assertEquals("10", history.read(admin, "limit.retry").value());

        history.change(admin, "limit.retry", Layer.APP, ValueType.INT, "20", Mode.APPLY, 1L);
        assertEquals("20", history.read(admin, "limit.retry").value());
        assertEquals(2, history.version());

        // 回退到版本 1：追加更高版本并删除当时的 APP 覆盖
        long restored = history.restore(admin, 1L, 2L);
        assertEquals(3, restored);
        EffectiveValue afterRestore = history.read(admin, "limit.retry");
        assertEquals("10", afterRestore.value());
        assertEquals("DEFAULT", afterRestore.source());
        assertEquals(3, history.history("limit.retry").size());
        assertEquals("APPLY", history.history("limit.retry").get(1).action());
        assertEquals("RESTORE", history.history("limit.retry").get(2).action());

        // 恢复到版本 2：再次追加新版本，旧修订仍保持原值
        assertEquals(4, history.restore(admin, 2L, 3L));
        assertEquals("20", history.read(admin, "limit.retry").value());
        assertEquals(4, history.history("limit.retry").size());
        assertEquals("RESTORE", history.history("limit.retry").get(3).action());
        assertEquals("20", history.resolveAt("limit.retry", 2L).value());
        assertEquals("10", history.resolveAt("limit.retry", 3L).value());
        assertEquals(4, history.auditTrail().size());
        assertEquals("RESTORE", history.auditTrail().get(2).action());
    }

    @Test
    void ac01TwoReaderInstancesReadSamePublishedVersionAndStayStable() {
        SettingHistory history = SettingHistory.open("T1", "A");
        Actor admin = Actor.admin("T1");
        history.change(admin, "feature.flag", Layer.DEFAULT, ValueType.BOOL, "false", Mode.APPLY, 0L);
        history.change(admin, "feature.flag", Layer.TENANT, ValueType.BOOL, "TRUE", Mode.APPLY, 1L);
        history.change(admin, "feature.flag", Layer.APP, ValueType.BOOL, "true", Mode.APPLY, 2L);

        PublishedSnapshot snapshot = history.publish();
        assertEquals(3, snapshot.version());
        SnapshotReader readerA = history.newReader();
        SnapshotReader readerB = history.newReader();
        assertEquals(3, readerA.version());
        assertEquals(3, readerB.version());
        assertEquals("true", readerA.read("feature.flag").orElseThrow().value());
        assertEquals("true", readerB.read("feature.flag").orElseThrow().value());
        assertEquals("APP", readerA.read("feature.flag").orElseThrow().source());

        // 快照发布后的新写入不影响既有读取器
        history.change(admin, "feature.flag", Layer.APP, ValueType.BOOL, "false", Mode.APPLY, 3L);
        assertEquals("true", readerA.read("feature.flag").orElseThrow().value());
        assertEquals("true", readerB.read("feature.flag").orElseThrow().value());
        assertEquals("false", history.newReader().read("feature.flag").orElseThrow().value());
        assertEquals(4, history.newReader().version());
    }

    @Test
    void ac02RejectsStaleOverwriteCrossTenantSecretTypeMismatchAndUnauthorizedClient() {
        SettingHistory history = SettingHistory.open("T1", "A");
        Actor admin = Actor.admin("T1");
        history.change(admin, "limit.retry", Layer.DEFAULT, ValueType.INT, "3", Mode.APPLY, 0L);

        // 旧版本覆盖拒绝
        assertReason("VERSION_CONFLICT", () -> history.change(admin, "limit.retry", Layer.APP,
                ValueType.INT, "99", Mode.APPLY, 0L));
        // 跨租户编辑拒绝
        assertReason("CROSS_TENANT", () -> history.change(Actor.admin("T2"), "limit.retry", Layer.APP,
                ValueType.INT, "99", Mode.APPLY, 1L));
        // 明文凭据键与凭据值均拒绝
        assertReason("SECRET_FORBIDDEN", () -> history.change(admin, "db.password", Layer.DEFAULT,
                ValueType.STRING, "p@ssw0rd", Mode.APPLY, 1L));
        assertReason("SECRET_FORBIDDEN", () -> history.change(admin, "client.header", Layer.DEFAULT,
                ValueType.STRING, "Bearer eyJhbGciOiJIUzI1NiJ9.demo", Mode.APPLY, 1L));
        assertReason("SECRET_FORBIDDEN", () -> history.change(admin, "db.url", Layer.DEFAULT,
                ValueType.STRING, "postgresql://user:plain@db.internal/app", Mode.APPLY, 1L));
        // 类型错不改生效值
        assertReason("TYPE_MISMATCH", () -> history.change(admin, "limit.retry", Layer.APP,
                ValueType.STRING, "five", Mode.APPLY, 1L));
        assertReason("INVALID_VALUE", () -> history.change(admin, "limit.retry", Layer.APP,
                ValueType.INT, "not-a-number", Mode.APPLY, 1L));
        // 普通客户端不能以开关写入绕开授权
        assertReason("FORBIDDEN", () -> history.change(Actor.client("T1"), "limit.retry", Layer.APP,
                ValueType.INT, "99", Mode.APPLY, 1L));
        // 无默认值不允许直接建立覆盖
        assertReason("DEFAULT_REQUIRED", () -> history.change(admin, "new.key", Layer.APP,
                ValueType.INT, "7", Mode.APPLY, 1L));
        // 预览也必须通过凭据与旧版本校验，且不改变状态
        assertReason("VERSION_CONFLICT", () -> history.change(admin, "limit.retry", Layer.APP,
                ValueType.INT, "5", Mode.PREVIEW, 0L));
        assertReason("SECRET_FORBIDDEN", () -> history.change(admin, "api.token", Layer.DEFAULT,
                ValueType.STRING, "plain", Mode.PREVIEW, 1L));

        assertEquals(1, history.version());
        EffectiveValue effective = history.read(admin, "limit.retry");
        assertEquals("3", effective.value());
        assertEquals("DEFAULT", effective.source());
        assertEquals(1, history.auditTrail().size());
        assertTrue(history.history("new.key").isEmpty());
    }

    @Test
    void ac02ReadAndRestoreEnforcePermissionsTenantBoundaryAndValidRevision() {
        SettingHistory history = SettingHistory.open("T1", "A");
        Actor admin = Actor.admin("T1");
        history.change(admin, "feature.flag", Layer.DEFAULT, ValueType.BOOL, "true", Mode.APPLY, 0L);

        assertEquals("true", history.read(Actor.reader("T1"), "feature.flag").value());
        assertReason("FORBIDDEN", () -> history.read(new Actor("T1", false, false), "feature.flag"));
        assertReason("CROSS_TENANT", () -> history.read(Actor.reader("T2"), "feature.flag"));
        assertReason("CROSS_TENANT", () -> history.restore(Actor.admin("T2"), 1L, 1L));
        assertReason("FORBIDDEN", () -> history.restore(Actor.reader("T1"), 1L, 1L));
        assertReason("REVISION_NOT_FOUND", () -> history.restore(admin, 99L, 1L));
        assertReason("VERSION_CONFLICT", () -> history.restore(admin, 1L, 0L));
        assertReason("INVALID_LAYER", () -> history.removeOverride(admin, "feature.flag", Layer.DEFAULT, 1L));
        assertReason("OVERRIDE_NOT_FOUND", () -> history.removeOverride(admin, "feature.flag", Layer.APP, 1L));
        assertReason("KEY_NOT_FOUND", () -> history.read(admin, "missing.key"));

        assertEquals(1, history.version());
        assertFalse(history.auditTrail().isEmpty());
    }
}
