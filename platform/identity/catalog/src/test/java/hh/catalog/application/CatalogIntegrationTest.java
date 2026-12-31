package hh.catalog.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.catalog.application.CatalogService.AppView;
import hh.catalog.application.CatalogService.BindingStatus;
import hh.catalog.application.CatalogService.Caller;
import hh.catalog.application.CatalogService.CatalogException;
import hh.catalog.application.CatalogService.ErrorCode;
import hh.catalog.application.CatalogService.ExitImpact;
import hh.catalog.application.CatalogService.ExitIntentPort;
import hh.catalog.application.CatalogService.GrantBinding;
import hh.catalog.application.CatalogService.ImportResult;
import hh.catalog.application.CatalogService.LoginResolution;
import hh.catalog.application.CatalogService.ProductSpec;
import hh.catalog.application.CatalogService.ResourceItem;
import hh.catalog.application.CatalogService.ResourcesView;
import hh.catalog.application.CatalogService.SaveResult;
import hh.catalog.application.CatalogService.SyncRequest;
import hh.catalog.application.CatalogService.SyncResult;
import hh.catalog.domain.Application;
import hh.catalog.domain.Application.ClientPolicy;
import hh.catalog.domain.Application.ResourceInput;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

/** P04 真实 PostgreSQL 集成测试：产品/入口登记、资源目录同步、预览绑定、幂等回执、退出意图与候选代次。 */
class CatalogIntegrationTest {
    private static final String ROOT = env("HH_P04_ROOT", ".");
    private static final String M_URL = env("HH_P04_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_P04_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_P04_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_P04_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_P04_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_P04_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/catalog/src/main/resources/db/migration/catalog");
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final Caller MGR = Caller.manage("mgr-a", "T1");
    private static final Caller OTHER = Caller.manage("mgr-b", "T1");
    private static final Caller MGR_T2 = Caller.manage("mgr-t2", "T2");
    private static final Caller VIEW = Caller.viewer("viewer-1", "T1");

    private static String env(String name, String fallback) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            if (fallback != null) {
                return fallback;
            }
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static Instant sec(long value) {
        return T0.plusSeconds(value);
    }

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "p04_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + M_USER);
        }
        return schema;
    }

    private static void dropSchema(String schema) {
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (Exception ignored) {
            // 清理失败不掩盖主断言
        }
    }

    private static void migrateGrant(String schema) throws Exception {
        CatalogMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static CatalogService svc(String schema) {
        return CatalogService.of(R_URL, R_USER, R_PASS, schema);
    }

    private static CatalogException expectError(ErrorCode code, Runnable action) {
        CatalogException error = assertThrows(CatalogException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static Application.RuleException expectDomain(Application.RuleCode code, Runnable action) {
        Application.RuleException error = assertThrows(Application.RuleException.class, action::run);
        assertEquals(code, error.code(), error.getMessage());
        return error;
    }

    private static void importApp(CatalogService s, String appId, String tenantId, List<String> pools, Instant now) {
        s.importProducts(List.of(new ProductSpec(appId, "产品" + appId, "team1", tenantId, pools)),
                Caller.manage("mgr-" + tenantId, tenantId), now);
    }

    private static ClientPolicy bff(String appId, String entryId, String clientId, String callback, List<String> pools) {
        return new ClientPolicy(entryId, clientId, "test", "BFF", appId, List.of(callback),
                List.of(callback.replace("/cb", "/logout")), "hh-api", List.of("openid"), pools,
                List.of("authorization_code"));
    }

    private static ResourceInput page(String id, String name, String parent) {
        return new ResourceInput(id, "PAGE", name, parent, null, null, false);
    }

    private static ResourceInput fn(String id, String name, String parent, boolean candidate) {
        return new ResourceInput(id, "FUNCTION", name, parent, null, null, candidate);
    }

    private static ResourceInput apiInput(String id, String name, String parent, String method, String path) {
        return new ResourceInput(id, "API", name, parent, method, path, false);
    }

    /** 预览 + 应用的一次成功同步（无请求键）。 */
    private static SyncResult syncApply(CatalogService s, String appId, List<ResourceInput> entries, List<String> removed,
                                        long expectedVersion, Caller caller, Instant now) {
        SyncResult preview = s.syncResources(new SyncRequest(null, appId, "PREVIEW", entries, removed, expectedVersion,
                null, null), caller, now);
        return s.syncResources(new SyncRequest(null, appId, "APPLY", entries, removed, expectedVersion,
                preview.manifestDigest(), preview.previewRef()), caller, now);
    }

    // ---------- AC01 ----------

    @Test
    void ac01ImportTwiceNoNewAndExistingGrantsUnchanged() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            List<ProductSpec> specs = List.of(new ProductSpec("A", "产品A", "team1", "T1", List.of("P", "Q")),
                    new ProductSpec("B", "产品B", "team2", "T1", List.of("P", "Q")));
            ImportResult first = s.importProducts(specs, MGR, T0);
            assertEquals(new ImportResult(2, 0, 0), first);
            ImportResult second = s.importProducts(specs, MGR, sec(1));
            assertEquals(new ImportResult(0, 0, 2), second);
            assertEquals(2, s.listApps(MGR).size());
            assertEquals(1, s.getApp("A", MGR).version());
            // 登记入口客户端并同步资源（新增功能）
            SaveResult saved = s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webA", "c1", "https://a.example.invalid/cb", List.of("P")), 1L, MGR, sec(2));
            assertEquals(2, saved.version());
            SyncResult applied = syncApply(s, "A", List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "GET", "/v1/orders")), List.of(), 2, MGR, sec(3));
            assertEquals("APPLIED", applied.status());
            assertEquals(3, applied.version());
            assertEquals(List.of("a1", "f1", "p1"), applied.added());
            // 新增功能后再次导入产品清单：无新增、版本与既有客户端授权保持原样
            ImportResult third = s.importProducts(specs, MGR, sec(4));
            assertEquals(new ImportResult(0, 0, 2), third);
            AppView app = s.getApp("A", MGR);
            assertEquals(3, app.version());
            assertEquals(1, app.clients().size());
            assertEquals(List.of("authorization_code"), app.clients().get(0).grants());
            assertEquals(List.of("P"), app.clients().get(0).poolIds());
            assertEquals(3, s.countRows("resource", "A"));
            assertEquals(1, s.countRows("client_policy", "A"));
            // 变更产品名称才更新版本
            ImportResult changed = s.importProducts(List.of(new ProductSpec("A", "产品A新", "team1", "T1",
                    List.of("P", "Q"))), MGR, sec(5));
            assertEquals(new ImportResult(0, 1, 0), changed);
            assertEquals(4, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ModesTrustedEntriesReadbackAndExternalRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P", "Q"), T0);
            long version = s.setMode("A", "THEME", List.of("https://login.trusted.example.invalid"), 1L, MGR, sec(1));
            assertEquals(2, version);
            AppView themeApp = s.getApp("A", MGR);
            assertEquals("THEME", themeApp.mode());
            assertEquals(List.of("https://login.trusted.example.invalid"), themeApp.trustedEntries());
            assertEquals("THEME", s.resolveLoginEntry("A", "https://login.trusted.example.invalid", VIEW).mode());
            // 未登记外域拒绝
            expectError(ErrorCode.UNTRUSTED_ENTRY,
                    () -> s.resolveLoginEntry("A", "https://evil.example.invalid", VIEW));
            // CUSTOM 模式与可信入口版本读回
            long v3 = s.setMode("A", "CUSTOM", List.of("https://custom.a.example.invalid"), 2L, MGR, sec(2));
            assertEquals(3, v3);
            assertEquals(List.of("https://custom.a.example.invalid"), s.getApp("A", MGR).trustedEntries());
            assertEquals("CUSTOM", s.resolveLoginEntry("A", "https://custom.a.example.invalid", VIEW).mode());
            expectError(ErrorCode.UNTRUSTED_ENTRY,
                    () -> s.resolveLoginEntry("A", "https://login.trusted.example.invalid", VIEW));
            expectError(ErrorCode.UNTRUSTED_ENTRY,
                    () -> s.resolveLoginEntry("A", "https://custom.a.example.invalid/path", VIEW));
            // DEFAULT 模式可切回且任意入口走默认页
            long v4 = s.setMode("A", "DEFAULT", List.of(), 3L, MGR, sec(3));
            assertEquals(4, v4);
            assertEquals(new LoginResolution("DEFAULT", "https://anything.example.invalid", 1),
                    s.resolveLoginEntry("A", "https://anything.example.invalid", VIEW));
            // 非法可信入口与非 https 拒绝；THEME/CUSTOM 无可信入口拒绝；旧版本冲突
            expectError(ErrorCode.INVALID_INPUT,
                    () -> s.setMode("A", "THEME", List.of("http://insecure.example.invalid"), 4L, MGR, sec(4)));
            expectError(ErrorCode.INVALID_INPUT,
                    () -> s.setMode("A", "THEME", List.of("https://*.wild.example.invalid"), 4L, MGR, sec(4)));
            expectError(ErrorCode.UNTRUSTED_ENTRY, () -> s.setMode("A", "CUSTOM", List.of(), 4L, MGR, sec(4)));
            expectError(ErrorCode.VERSION_CONFLICT,
                    () -> s.setMode("A", "THEME", List.of("https://login.trusted.example.invalid"), 1L, MGR, sec(4)));
            assertEquals(4, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01CallbackPoolAndGrantInvariants() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P", "Q"), T0);
            // 客户端池必须 ⊆ 产品池
            expectError(ErrorCode.POOL_NOT_ALLOWED, () -> s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webQ", "cQ", "https://q.cb.example.invalid/cb", List.of("R")), 1L, MGR, sec(1)));
            // 回调非 https 或通配拒绝（领域构造即校验）
            expectDomain(Application.RuleCode.CALLBACK_INVALID, () -> new ClientPolicy("webX", "cX", "test", "BFF", "A",
                    List.of("http://x.example.invalid/cb"), List.of(), "hh-api", List.of("openid"), List.of("P"),
                    List.of("authorization_code")));
            expectDomain(Application.RuleCode.CALLBACK_INVALID, () -> new ClientPolicy("webX", "cX", "test", "BFF", "A",
                    List.of("https://*.example.invalid/cb"), List.of(), "hh-api", List.of("openid"), List.of("P"),
                    List.of("authorization_code")));
            // 禁止隐式/密码/客户端凭据授权；公共客户端仅 authorization_code
            for (String grant : List.of("implicit", "password", "client_credentials")) {
                final String g = grant;
                expectDomain(Application.RuleCode.GRANT_NOT_ALLOWED, () -> new ClientPolicy("webX", "cX", "test", "BFF",
                        "A", List.of("https://x.example.invalid/cb"), List.of(), "hh-api", List.of("openid"),
                        List.of("P"), List.of(g)));
            }
            expectDomain(Application.RuleCode.GRANT_NOT_ALLOWED, () -> new ClientPolicy("pub1", "cpub", "test", "PUBLIC",
                    "A", List.of("https://pub.example.invalid/cb"), List.of(), "", List.of("openid"), List.of("P"),
                    List.of("authorization_code", "refresh_token")));
            assertEquals(0, s.countRows("client_policy", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
            // 合法登记后同回调再登记到其他入口：冲突拒绝且零写
            SaveResult ok = s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webA", "c1", "https://a.example.invalid/cb", List.of("P")), 1L, MGR, sec(2));
            assertEquals(2, ok.version());
            expectError(ErrorCode.CALLBACK_CONFLICT, () -> s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webB", "c2", "https://a.example.invalid/cb", List.of("Q")), 2L, MGR, sec(3)));
            assertEquals(1, s.countRows("client_policy", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
            // 客户端池为产品池子集（Q ⊆ P,Q）且不同回调允许
            SaveResult ok2 = s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webB", "c2", "https://b.example.invalid/cb", List.of("Q")), 2L, MGR, sec(4));
            assertEquals(3, ok2.version());
            // 跨租户调用与旧版本冲突
            expectError(ErrorCode.UNAUTHORIZED, () -> s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webC", "c3", "https://c.example.invalid/cb", List.of("P")), 3L, MGR_T2, sec(5)));
            expectError(ErrorCode.VERSION_CONFLICT, () -> s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webD", "c4", "https://d.example.invalid/cb", List.of("P")), 2L, MGR, sec(5)));
            assertEquals(2, s.countRows("client_policy", "A"));
            assertEquals(3, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01AppAndClientReadback() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P", "Q"), T0);
            s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    new ClientPolicy("webA", "c1", "test", "BFF", "A", List.of("https://a.example.invalid/cb"),
                            List.of("https://a.example.invalid/logout"), "hh-api", List.of("openid"), List.of("P"),
                            List.of("authorization_code")), 1L, MGR, sec(1));
            AppView app = s.getApp("A", MGR);
            assertEquals("A", app.appId());
            assertEquals("产品A", app.name());
            assertEquals("team1", app.ownerId());
            assertEquals("T1", app.tenantId());
            assertEquals(List.of("P", "Q"), app.pools());
            assertEquals("DEFAULT", app.mode());
            assertTrue(app.enabled());
            assertEquals(2, app.version());
            assertEquals(1, app.generation());
            assertEquals(1, app.clients().size());
            ClientPolicy client = app.clients().get(0);
            assertEquals("webA", client.entryId());
            assertEquals("c1", client.clientId());
            assertEquals("test", client.env());
            assertEquals("BFF", client.kind());
            assertEquals(List.of("https://a.example.invalid/cb"), client.callbacks());
            assertEquals(List.of("https://a.example.invalid/logout"), client.logoutUris());
            assertEquals("hh-api", client.audience());
            assertEquals(List.of("openid"), client.scopes());
            assertEquals(List.of("P"), client.poolIds());
            assertEquals(List.of("authorization_code"), client.grants());
            assertEquals(1, s.listApps(VIEW).size());
            assertEquals(0, s.listApps(Caller.viewer("viewer-t2", "T2")).size());
            expectError(ErrorCode.APP_NOT_FOUND, () -> s.getApp("missing", MGR));
            expectError(ErrorCode.UNAUTHORIZED, () -> s.getApp("A", Caller.with("no-action", "T1")));
            expectError(ErrorCode.UNAUTHORIZED, () -> s.getApp("A", MGR_T2));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02UnknownFeatureAndUnboundInterfaceRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            syncApply(s, "A", List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true)), List.of(), 1, MGR, sec(1));
            assertEquals(2, s.getApp("A", MGR).version());
            int previewsBefore = s.countRows("resource_preview", "A");
            // 未知功能：API 引用不存在的功能或引用页面而非功能
            expectError(ErrorCode.UNKNOWN_FEATURE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "未知接口", "f_missing", "GET", "/v1/x")), List.of(), 2L, null, null), MGR, sec(2)));
            expectError(ErrorCode.UNKNOWN_FEATURE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "错挂接口", "p1", "GET", "/v1/x")), List.of(), 2L, null, null), MGR, sec(2)));
            // 未绑定接口：缺方法/缺路径/缺功能/路径不以 / 开头
            expectError(ErrorCode.UNBOUND_INTERFACE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "缺方法", "f1", null, "/v1/x")), List.of(), 2L, null, null), MGR, sec(2)));
            expectError(ErrorCode.UNBOUND_INTERFACE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "缺路径", "f1", "GET", null)), List.of(), 2L, null, null), MGR, sec(2)));
            expectError(ErrorCode.UNBOUND_INTERFACE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "缺功能", null, "GET", "/v1/x")), List.of(), 2L, null, null), MGR, sec(2)));
            expectError(ErrorCode.UNBOUND_INTERFACE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(apiInput("aX", "坏路径", "f1", "GET", "v1/x")), List.of(), 2L, null, null), MGR, sec(2)));
            // 全部拒绝零写：目录、版本、预览表均不变
            assertEquals(2, s.countRows("resource", "A"));
            assertEquals(previewsBefore, s.countRows("resource_preview", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02MethodMismatchRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> initial = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "GET", "/v1/orders"));
            syncApply(s, "A", initial, List.of(), 1, MGR, sec(1));
            // 已绑定 API 修改 HTTP 方法或路径：方法失配拒绝
            List<ResourceInput> changedMethod = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "POST", "/v1/orders"));
            expectError(ErrorCode.METHOD_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    changedMethod, List.of(), 2L, null, null), MGR, sec(2)));
            List<ResourceInput> changedPath = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "GET", "/v1/other"));
            expectError(ErrorCode.METHOD_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    changedPath, List.of(), 2L, null, null), MGR, sec(2)));
            // 非法 HTTP 方法
            List<ResourceInput> invalidMethod = new ArrayList<>(initial);
            invalidMethod.add(apiInput("a2", "非法方法", "f1", "FETCH", "/v1/fetch"));
            expectError(ErrorCode.METHOD_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    invalidMethod, List.of(), 2L, null, null), MGR, sec(2)));
            // 零写：目录与版本保持原样
            assertEquals(3, s.countRows("resource", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
            ResourcesView full = s.listResources("A", "catalog", MGR);
            ResourceItem api = full.items().stream().filter(r -> r.id().equals("a1")).findFirst().orElseThrow();
            assertEquals("GET", api.httpMethod());
            assertEquals("/v1/orders", api.path());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02ImplicitDeleteRejectedExplicitAllowed() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> all = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "GET", "/v1/orders"));
            syncApply(s, "A", all, List.of(), 1, MGR, sec(1));
            // 未显式列入 removed 的缺项即隐式删除：拒绝零写
            List<ResourceInput> omitted = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true));
            expectError(ErrorCode.IMPLICIT_DELETE, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    omitted, List.of(), 2L, null, null), MGR, sec(2)));
            // 显式删除不存在的标识：拒绝零写
            List<ResourceInput> withGhost = new ArrayList<>(omitted);
            expectError(ErrorCode.NOT_FOUND, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    withGhost, List.of("a1", "ghost"), 2L, null, null), MGR, sec(2)));
            // 重复标识与资源类型变更：拒绝零写
            expectError(ErrorCode.INVALID_INPUT, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "订单页", null), page("p1", "重复页", null)), List.of("f1", "a1"), 2L, null, null),
                    MGR, sec(2)));
            expectError(ErrorCode.INVALID_INPUT, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "订单页", null), page("f1", "类型变更", "p1")), List.of("a1"), 2L, null, null),
                    MGR, sec(2)));
            assertEquals(3, s.countRows("resource", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
            // 显式删除无授权影响：允许并实际移除
            SyncResult removed = syncApply(s, "A", omitted, List.of("a1"), 2, MGR, sec(3));
            assertEquals(List.of("a1"), removed.removed());
            assertEquals(3, removed.version());
            assertEquals(List.of("f1", "p1"), s.listResources("A", "catalog", MGR).items().stream()
                    .map(ResourceItem::id).toList());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC03 ----------

    @Test
    void ac03PreviewZeroBusinessWrites() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "订单页", null), fn("f1", "订单查看", "p1", true),
                    apiInput("a1", "订单查询", "f1", "GET", "/v1/orders"));
            SyncRequest previewReq = new SyncRequest("rk-prev-1", "A", "PREVIEW", entries, List.of(), 1L, null, null);
            SyncResult preview = s.syncResources(previewReq, MGR, sec(1));
            assertEquals("PREVIEW", preview.mode());
            assertEquals("PREVIEWED", preview.status());
            assertEquals(List.of("a1", "f1", "p1"), preview.added());
            assertTrue(preview.removed().isEmpty());
            assertTrue(preview.changed().isEmpty());
            assertTrue(preview.blocked().isEmpty());
            assertEquals(0, preview.affectedGrants());
            assertEquals(1, preview.version());
            assertEquals(1, preview.generation());
            assertTrue(preview.manifestDigest().matches("^[0-9a-f]{64}$"));
            assertTrue(preview.previewRef().startsWith("prv_"));
            assertEquals(sec(1).plus(Duration.ofMinutes(10)), preview.expiresAt());
            // 零业务写：无资源、目录版本不变；仅预览记录
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(0, s.countRows("resource_grant", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
            assertEquals(1, s.countRows("resource_preview", "A"));
            // 同键同参重放返回原回执，不新增预览记录
            SyncResult replay = s.syncResources(previewReq, MGR, sec(2));
            assertEquals(preview, replay);
            assertEquals(1, s.countRows("resource_preview", "A"));
            // 同键不同参数冲突
            expectError(ErrorCode.REQUEST_KEY_CONFLICT, () -> s.syncResources(new SyncRequest("rk-prev-1", "A",
                    "PREVIEW", List.of(page("p9", "别的", null)), List.of(), 1L, null, null), MGR, sec(2)));
            assertEquals(1, s.countRows("resource_preview", "A"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ApplyBindingSubjectContentExpiryOldVersionRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "订单页", null));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(1));
            // APPLY 缺绑定：缺 preview_ref 或 manifest_digest
            expectError(ErrorCode.PREVIEW_BINDING_REQUIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), null), MGR, sec(2)));
            expectError(ErrorCode.PREVIEW_BINDING_REQUIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, null, preview.previewRef()), MGR, sec(2)));
            expectError(ErrorCode.PREVIEW_NOT_FOUND, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), "prv_missing"), MGR, sec(2)));
            // 换主体
            expectError(ErrorCode.PREVIEW_SUBJECT_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), OTHER, sec(2)));
            // 改内容（条目变化或摘要被改）
            List<ResourceInput> more = List.of(page("p1", "订单页", null), fn("f1", "新增功能", null, true));
            expectError(ErrorCode.PREVIEW_CONTENT_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    more, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR, sec(2)));
            expectError(ErrorCode.PREVIEW_CONTENT_MISMATCH, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, "0".repeat(64), preview.previewRef()), MGR, sec(2)));
            // 到期时刻与之后拒绝（零写）
            expectError(ErrorCode.PREVIEW_EXPIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR,
                    preview.expiresAt()));
            expectError(ErrorCode.PREVIEW_EXPIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR,
                    preview.expiresAt().plusSeconds(1)));
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
            // 新预览成功应用后，旧预览因目录版本变化被拒绝（旧版本不得覆盖）
            SyncResult fresh = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(3));
            SyncResult applied = s.syncResources(new SyncRequest(null, "A", "APPLY", entries, List.of(), 1L,
                    fresh.manifestDigest(), fresh.previewRef()), MGR, sec(4));
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.version());
            SyncResult laterPreview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 2L, null, null),
                    MGR, sec(5));
            // 旧预览基于 version 1，而当前目录已是 2：旧版本不得覆盖
            expectError(ErrorCode.VERSION_CONFLICT, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR, sec(6)));
            // 陈旧的 expected_version 同步入口也直接冲突
            expectError(ErrorCode.VERSION_CONFLICT, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    entries, List.of(), 1L, null, null), MGR, sec(6)));
            assertEquals(2, s.getApp("A", MGR).version());
            assertEquals(1, s.countRows("resource", "A"));
            assertNotNull(laterPreview.previewRef());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ExplicitDeleteWithImpactBlocksWholeBatch() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> initial = List.of(page("p1", "页面", null), fn("f1", "功能一", "p1", true),
                    fn("f2", "功能二", "p1", true));
            syncApply(s, "A", initial, List.of(), 1, MGR, sec(1));
            GrantBinding binding = s.grantResource("A", "f1", "role:auditor", null, MGR, sec(2));
            assertEquals(1, s.countRows("resource_grant", "A"));
            // 删除有授权影响的功能并同时新增功能：整批阻止（预览可见影响，应用拒绝零写）
            List<ResourceInput> next = List.of(page("p1", "页面", null), fn("f2", "功能二", "p1", true),
                    fn("f3", "新功能", "p1", true));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", next, List.of("f1"), 2L, null, null),
                    MGR, sec(3));
            assertEquals(List.of("f1"), preview.blocked());
            assertEquals(1, preview.affectedGrants());
            assertEquals(List.of("f3"), preview.added());
            expectError(ErrorCode.DELETE_HAS_IMPACT, () -> s.syncResources(new SyncRequest(null, "A", "APPLY", next,
                    List.of("f1"), 2L, preview.manifestDigest(), preview.previewRef()), MGR, sec(4)));
            // 整批零写：f1/f2/p1 仍在，f3 未新增，版本不变，授权绑定仍有效
            assertEquals(3, s.countRows("resource", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
            ResourcesView full = s.listResources("A", "catalog", MGR);
            assertTrue(full.items().stream().anyMatch(r -> r.id().equals("f1")));
            assertFalse(full.items().stream().anyMatch(r -> r.id().equals("f3")));
            assertTrue(s.validateBinding(binding.bindingId(), MGR).valid());
            // 显式删除无授权影响的功能 f2：允许，授权绑定保持有效
            SyncResult okPreview = s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "页面", null), fn("f1", "功能一", "p1", true)), List.of("f2"), 2L, null, null),
                    MGR, sec(5));
            assertTrue(okPreview.blocked().isEmpty());
            assertEquals(0, okPreview.affectedGrants());
            SyncResult removed = s.syncResources(new SyncRequest(null, "A", "APPLY",
                    List.of(page("p1", "页面", null), fn("f1", "功能一", "p1", true)), List.of("f2"), 2L,
                    okPreview.manifestDigest(), okPreview.previewRef()), MGR, sec(6));
            assertEquals(List.of("f2"), removed.removed());
            assertEquals(3, removed.version());
            assertEquals(2, s.countRows("resource", "A"));
            assertTrue(s.validateBinding(binding.bindingId(), MGR).valid());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ConcurrentIntentSingleWinnerAndReplayReceipt() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entriesA = List.of(page("pA", "页面A", null));
            List<ResourceInput> entriesB = List.of(page("pB", "页面B", null));
            SyncResult pvA = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entriesA, List.of(), 1L, null, null),
                    MGR, sec(1));
            SyncResult pvB = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entriesB, List.of(), 1L, null, null),
                    MGR, sec(1));
            SyncRequest reqA = new SyncRequest("rk-concurrent-a", "A", "APPLY", entriesA, List.of(), 1L,
                    pvA.manifestDigest(), pvA.previewRef());
            SyncRequest reqB = new SyncRequest("rk-concurrent-b", "A", "APPLY", entriesB, List.of(), 1L,
                    pvB.manifestDigest(), pvB.previewRef());
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<Object> outcomes = new ArrayList<>();
            try {
                List<Future<Object>> futures = List.of(
                        pool.submit(() -> {
                            start.await();
                            try {
                                return s.syncResources(reqA, MGR, sec(2));
                            } catch (CatalogException error) {
                                return error.errorCode();
                            }
                        }),
                        pool.submit(() -> {
                            start.await();
                            try {
                                return s.syncResources(reqB, MGR, sec(2));
                            } catch (CatalogException error) {
                                return error.errorCode();
                            }
                        }));
                start.countDown();
                for (Future<Object> future : futures) {
                    outcomes.add(future.get(20, TimeUnit.SECONDS));
                }
            } finally {
                pool.shutdownNow();
            }
            long successes = outcomes.stream().filter(o -> o instanceof SyncResult).count();
            long conflicts = outcomes.stream().filter(o -> o == ErrorCode.VERSION_CONFLICT).count();
            assertEquals(1, successes);
            assertEquals(1, conflicts, "outcomes=" + outcomes);
            SyncResult winner = (SyncResult) outcomes.stream().filter(o -> o instanceof SyncResult).findFirst().orElseThrow();
            SyncRequest winnerReq = outcomes.get(0) instanceof SyncResult ? reqA : reqB;
            assertEquals("APPLIED", winner.status());
            assertEquals(2, winner.version());
            // 最终目录仅含胜者内容，版本只提升一次
            ResourcesView full = s.listResources("A", "catalog", MGR);
            assertEquals(1, full.items().size());
            assertEquals(2, s.getApp("A", MGR).version());
            // 同键同参重放返回原回执且不重复写入
            int receiptsBefore = s.countRows("sync_receipt", "A");
            SyncResult replay = s.syncResources(winnerReq, MGR, sec(10));
            assertEquals(winner, replay);
            assertEquals(2, s.getApp("A", MGR).version());
            assertEquals(1, s.countRows("resource", "A"));
            assertEquals(receiptsBefore, s.countRows("sync_receipt", "A"));
            assertEquals(1, receiptsBefore);
            // 同键不同参数冲突
            SyncRequest differentParams = new SyncRequest(winnerReq.requestKey(), "A", "APPLY",
                    List.of(page("pZ", "别的页面", null)), List.of(), 2L, winner.manifestDigest(), winner.previewRef());
            expectError(ErrorCode.REQUEST_KEY_CONFLICT, () -> s.syncResources(differentParams, MGR, sec(11)));
            // 已消费预览换新键重试：拒绝且零写
            expectError(ErrorCode.PREVIEW_ALREADY_USED, () -> s.syncResources(new SyncRequest("rk-new", "A", "APPLY",
                    winnerReq.entries(), List.of(), 2L, winner.manifestDigest(), winner.previewRef()), MGR, sec(12)));
            assertEquals(2, s.getApp("A", MGR).version());
            assertEquals(1, s.countRows("resource", "A"));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- EC331 ----------

    @Test
    void ec331ExitIntentAndResumeIdempotent() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P", "Q"), T0);
            s.saveClient("A", "产品A", "team1", "T1", List.of("P", "Q"),
                    bff("A", "webA", "c1", "https://a.example.invalid/cb", List.of("P")), 1L, MGR, sec(1));
            syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 2, MGR, sec(2));
            s.grantResource("A", "f1", "role:auditor", null, MGR, sec(3));
            // 退出意图端口契约（影响评估）
            ExitIntentPort port = (appId, generation, at) -> new ExitImpact("ext_port", appId, 1, 2, 1, generation);
            ExitImpact viaPort = port.onExit("A", 1, sec(3));
            assertEquals("ext_port", viaPort.intentId());
            // 关闭：评估影响并提升目录代次与版本
            ExitImpact disabled = s.disableApp("A", 3L, MGR, sec(4));
            assertTrue(disabled.intentId().startsWith("ext_"));
            assertEquals("A", disabled.appId());
            assertEquals(1, disabled.affectedClients());
            assertEquals(2, disabled.affectedResources());
            assertEquals(1, disabled.affectedGrants());
            assertEquals(2, disabled.generation());
            AppView afterDisable = s.getApp("A", MGR);
            assertFalse(afterDisable.enabled());
            assertEquals(4, afterDisable.version());
            assertEquals(2, afterDisable.generation());
            assertEquals(1, s.countRows("exit_intent", "A"));
            // 重复关闭幂等：返回同一退出意图，不新增记录、不重复提升代次
            ExitImpact repeatDisable = s.disableApp("A", 4L, MGR, sec(5));
            assertEquals(disabled, repeatDisable);
            assertEquals(1, s.countRows("exit_intent", "A"));
            assertEquals(2, s.getApp("A", MGR).generation());
            assertEquals(4, s.getApp("A", MGR).version());
            // 暂停期间：新同步、授权、登录入口均被拒且零写
            expectError(ErrorCode.APP_DISABLED, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p9", "新页面", null)), List.of(), 4L, null, null), MGR, sec(6)));
            expectError(ErrorCode.APP_DISABLED, () -> s.grantResource("A", "f1", "role:auditor", null, MGR, sec(6)));
            expectError(ErrorCode.APP_DISABLED, () -> s.resolveLoginEntry("A", "https://a.example.invalid/cb", VIEW));
            assertEquals(2, s.countRows("resource", "A"));
            assertEquals(1, s.countRows("resource_grant", "A"));
            // 恢复：提升代次与版本；重复恢复幂等无重复
            AppView enabled = s.enableApp("A", 4L, MGR, sec(7));
            assertTrue(enabled.enabled());
            assertEquals(5, enabled.version());
            assertEquals(3, enabled.generation());
            AppView repeatEnable = s.enableApp("A", 4L, MGR, sec(8));
            assertEquals(5, repeatEnable.version());
            assertEquals(3, repeatEnable.generation());
            assertEquals(2, s.countRows("exit_intent", "A"));
            // 恢复后可继续新操作
            SyncResult afterResume = syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true),
                    fn("f2", "新功能", "p1", true)), List.of(), 5, MGR, sec(9));
            assertEquals(6, afterResume.version());
            assertEquals(List.of("f2"), afterResume.added());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec331BatchLimit101ZeroWriteAndPreviewRejections() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> batch101 = new ArrayList<>();
            for (int i = 0; i < 101; i++) {
                batch101.add(page("p" + String.format("%03d", i), "页面" + i, null));
            }
            expectError(ErrorCode.BATCH_LIMIT_EXCEEDED, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    batch101, List.of(), 1L, null, null), MGR, sec(1)));
            assertEquals(0, s.countRows("resource_preview", "A"));
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
            // 恰好 100 项允许（批量上限边界）
            List<ResourceInput> batch100 = new ArrayList<>(batch101.subList(0, 100));
            SyncResult atLimit = s.syncResources(new SyncRequest(null, "A", "PREVIEW", batch100, List.of(), 1L, null, null),
                    MGR, sec(2));
            assertEquals(100, atLimit.added().size());
            assertEquals(0, s.countRows("resource", "A"));
            // 预览缺引用或已到期：APPLY 拒绝且零写
            expectError(ErrorCode.PREVIEW_BINDING_REQUIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    batch100, List.of(), 1L, atLimit.manifestDigest(), null), MGR, sec(3)));
            expectError(ErrorCode.PREVIEW_EXPIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    batch100, List.of(), 1L, atLimit.manifestDigest(), atLimit.previewRef()), MGR,
                    atLimit.expiresAt()));
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- EC332-P04-01 ----------

    @Test
    void ec332P0401Tree() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(
                    new ResourceInput("m1", "MENU", "菜单", null, null, null, false),
                    page("p1", "页面", "m1"),
                    fn("f1", "候选功能", "p1", true),
                    fn("f2", "非候选功能", "p1", false),
                    apiInput("a1", "接口", "f1", "GET", "/v1/x"));
            syncApply(s, "A", entries, List.of(), 1, MGR, sec(1));
            // 候选视图：仅候选 FUNCTION，其他资源不可见，保留父链
            ResourcesView candidate = s.listResources("A", "candidate", VIEW);
            assertEquals(List.of("f1"), candidate.items().stream().map(ResourceItem::id).toList());
            assertEquals("p1", candidate.items().get(0).parentId());
            assertTrue(candidate.items().get(0).candidate());
            assertEquals(2, candidate.version());
            assertEquals(1, candidate.generation());
            // 完整目录视图（接入管理）可见全部资源
            ResourcesView full = s.listResources("A", "catalog", MGR);
            assertEquals(List.of("a1", "f1", "f2", "m1", "p1"), full.items().stream().map(ResourceItem::id).toList());
            assertEquals("f1", full.items().stream().filter(r -> r.id().equals("a1")).findFirst().orElseThrow().parentId());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0401Clock() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "页面", null));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(100));
            // 时钟偏差超过容差（服务端远早于预览签发时间）：拒绝零写
            expectError(ErrorCode.PREVIEW_CLOCK_SKEW, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR, sec(100 - 31)));
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(1, s.getApp("A", MGR).version());
            // 容差边界内（-30 秒）允许应用
            SyncResult applied = s.syncResources(new SyncRequest(null, "A", "APPLY", entries, List.of(), 1L,
                    preview.manifestDigest(), preview.previewRef()), MGR, sec(100 - 30));
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.version());
            assertEquals(1, s.countRows("resource", "A"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0401Expiry() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "页面", null));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(1));
            // 到期瞬间（now == expires_at）拒绝
            expectError(ErrorCode.PREVIEW_EXPIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR, preview.expiresAt()));
            assertEquals(0, s.countRows("resource", "A"));
            // 到期前 1 秒允许
            SyncResult applied = s.syncResources(new SyncRequest(null, "A", "APPLY", entries, List.of(), 1L,
                    preview.manifestDigest(), preview.previewRef()), MGR, preview.expiresAt().minusSeconds(1));
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.version());
            // 另一预览过期后仍保持零写状态
            SyncResult second = s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 2L, null, null), MGR, sec(2));
            expectError(ErrorCode.PREVIEW_EXPIRED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 2L,
                    second.manifestDigest(), second.previewRef()), MGR, second.expiresAt().plusMillis(1)));
            assertEquals(1, s.countRows("resource", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0401DelayedCancel() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "页面", null));
            // 延迟取消：预览签发后取消，随后到达的 APPLY 被拒且零写
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(1));
            SyncResult cancelled = s.cancelPreview("A", preview.previewRef(), MGR, sec(2));
            assertEquals("CANCELLED", cancelled.status());
            expectError(ErrorCode.PREVIEW_CANCELLED, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, preview.manifestDigest(), preview.previewRef()), MGR, sec(3)));
            // 取消幂等，其他主体不可取消
            SyncResult preview2 = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(4));
            expectError(ErrorCode.PREVIEW_SUBJECT_MISMATCH, () -> s.cancelPreview("A", preview2.previewRef(), OTHER, sec(5)));
            assertEquals("CANCELLED", s.cancelPreview("A", preview2.previewRef(), MGR, sec(5)).status());
            assertEquals("CANCELLED", s.cancelPreview("A", preview2.previewRef(), MGR, sec(6)).status());
            assertEquals(0, s.countRows("resource", "A"));
            // 陈旧意图：预览签发后产品关闭并恢复（代次提升），旧预览与新代次不符拒绝零写
            SyncResult stalePreview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(7));
            s.disableApp("A", 1L, MGR, sec(8));
            s.enableApp("A", 2L, MGR, sec(9));
            AppView resumed = s.getApp("A", MGR);
            assertEquals(3, resumed.version());
            assertEquals(3, resumed.generation());
            expectError(ErrorCode.PREVIEW_STALE_GENERATION, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    entries, List.of(), 1L, stalePreview.manifestDigest(), stalePreview.previewRef()), MGR, sec(10)));
            assertEquals(0, s.countRows("resource", "A"));
            assertEquals(3, s.getApp("A", MGR).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0401Replay() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            List<ResourceInput> entries = List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW", entries, List.of(), 1L, null, null),
                    MGR, sec(1));
            SyncRequest applyReq = new SyncRequest("rk-replay-1", "A", "APPLY", entries, List.of(), 1L,
                    preview.manifestDigest(), preview.previewRef());
            SyncResult applied = s.syncResources(applyReq, MGR, sec(2));
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.version());
            assertEquals(1, s.countRows("sync_receipt", "A"));
            // 同键同参重放（即使超过预览到期时间）：返回原回执，不再写入
            SyncResult replay = s.syncResources(applyReq, MGR, preview.expiresAt().plusSeconds(3600));
            assertEquals(applied, replay);
            assertEquals(2, s.getApp("A", MGR).version());
            assertEquals(2, s.countRows("resource", "A"));
            assertEquals(1, s.countRows("sync_receipt", "A"));
            List<String> receipts = s.receipts("A");
            assertEquals(1, receipts.size());
            assertTrue(receipts.get(0).startsWith("rk-replay-1|APPLY|APPLIED|2|f1,p1|"));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- EC332-P04-02 ----------

    @Test
    void ec332P0402FirstGrant() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "候选功能", "p1", true)), List.of(), 1, MGR, sec(1));
            ResourcesView candidate = s.listResources("A", "candidate", VIEW);
            assertEquals(1, candidate.generation());
            // 首次授权不传代次：取当前代次
            GrantBinding first = s.grantResource("A", "f1", "role:auditor", null, MGR, sec(2));
            assertEquals(candidate.generation(), first.generation());
            assertEquals("f1", first.resourceId());
            assertEquals(1, s.countRows("resource_grant", "A"));
            // 指定错误代次拒绝
            expectError(ErrorCode.STALE_GENERATION,
                    () -> s.grantResource("A", "f1", "role:auditor", 2L, MGR, sec(3)));
            assertEquals(1, s.countRows("resource_grant", "A"));
            assertTrue(s.validateBinding(first.bindingId(), MGR).valid());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0402Tenant() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            importApp(s, "B", "T2", List.of("Q"), T0);
            syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 1, MGR, sec(1));
            // 跨租户读取资源被隐藏
            expectError(ErrorCode.RESOURCES_HIDDEN, () -> s.listResources("A", "catalog", MGR_T2));
            expectError(ErrorCode.RESOURCES_HIDDEN, () -> s.listResources("A", "candidate", Caller.viewer("v-t2", "T2")));
            // 跨租户产品列表仅见本租户；读取/授权/同步均拒绝
            assertEquals(List.of("B"), s.listApps(MGR_T2).stream().map(AppView::appId).toList());
            expectError(ErrorCode.UNAUTHORIZED, () -> s.getApp("A", MGR_T2));
            expectError(ErrorCode.UNAUTHORIZED, () -> s.grantResource("A", "f1", "role:x", null, MGR_T2, sec(2)));
            expectError(ErrorCode.UNAUTHORIZED, () -> s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 2L, null, null),
                    MGR_T2, sec(2)));
            assertEquals(0, s.countRows("resource_grant", "A"));
            assertEquals(2, s.countRows("resource", "A"));
            assertEquals(2, s.getApp("A", MGR).version());
            // 本租户授权管理只读候选视图可用
            assertEquals(1, s.listResources("A", "candidate", VIEW).items().size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0402Feature() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            syncApply(s, "A", List.of(
                    new ResourceInput("m1", "MENU", "菜单", null, null, null, false),
                    page("p1", "页面", "m1"),
                    fn("f1", "候选功能", "p1", true),
                    fn("f2", "非候选功能", "p1", false),
                    apiInput("a1", "接口", "f1", "GET", "/v1/x")), List.of(), 1, MGR, sec(1));
            // 授权管理候选视图：非功能资源（菜单/页面/API）与未候选功能不可见
            ResourcesView candidate = s.listResources("A", "candidate", VIEW);
            assertEquals(List.of("f1"), candidate.items().stream().map(ResourceItem::id).toList());
            // 授权管理不能读取完整目录视图
            expectError(ErrorCode.UNAUTHORIZED, () -> s.listResources("A", "catalog", VIEW));
            // 无任何动作的调用方拒绝
            expectError(ErrorCode.UNAUTHORIZED, () -> s.listResources("A", "candidate", Caller.with("none", "T1")));
            // 接入管理可读取完整视图但同样只能通过候选语义之外的正常授权入口
            assertEquals(5, s.listResources("A", "catalog", MGR).items().size());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- EC332-P04-03 ----------

    @Test
    void ec332P0403Generation() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 1, MGR, sec(1));
            GrantBinding binding = s.grantResource("A", "f1", "role:auditor", null, MGR, sec(2));
            assertEquals(1, binding.generation());
            assertTrue(s.validateBinding(binding.bindingId(), MGR).valid());
            // 关闭 → 代次递增，旧绑定失效
            ExitImpact disabled = s.disableApp("A", 2L, MGR, sec(3));
            assertEquals(2, disabled.generation());
            BindingStatus disabledBinding = s.validateBinding(binding.bindingId(), MGR);
            assertFalse(disabledBinding.valid());
            assertEquals("APP_DISABLED", disabledBinding.reason());
            assertEquals(1, disabledBinding.bindingGeneration());
            assertEquals(2, disabledBinding.currentGeneration());
            // 恢复 → 代次再次递增，旧绑定仍失效（旧代次无效）
            AppView enabled = s.enableApp("A", 3L, MGR, sec(4));
            assertEquals(3, enabled.generation());
            BindingStatus staleBinding = s.validateBinding(binding.bindingId(), MGR);
            assertFalse(staleBinding.valid());
            assertEquals("STALE_GENERATION", staleBinding.reason());
            assertEquals(1, staleBinding.bindingGeneration());
            assertEquals(3, staleBinding.currentGeneration());
            // 恢复后新预览绑定当前代次（3）
            SyncResult newPreview = s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true), fn("f2", "新功能", "p1", true)),
                    List.of(), 4L, null, null), MGR, sec(4));
            assertEquals(3, newPreview.generation());
            assertEquals(4, newPreview.version());
            // 新代次下重新授权：绑定有效
            GrantBinding fresh = s.grantResource("A", "f1", "role:auditor", 3L, MGR, sec(5));
            assertEquals(3, fresh.generation());
            assertTrue(s.validateBinding(fresh.bindingId(), MGR).valid());
            assertNotEquals(binding.bindingId(), fresh.bindingId());
            // 再次关闭并恢复：代次严格递增 3→4→5
            ExitImpact disabled2 = s.disableApp("A", 4L, MGR, sec(6));
            assertEquals(4, disabled2.generation());
            AppView enabled2 = s.enableApp("A", 5L, MGR, sec(7));
            assertEquals(5, enabled2.generation());
            assertFalse(s.validateBinding(fresh.bindingId(), MGR).valid());
            assertEquals(5, s.getApp("A", MGR).generation());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ec332P0403Stale() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CatalogService s = svc(schema);
            importApp(s, "A", "T1", List.of("P"), T0);
            syncApply(s, "A", List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true)), List.of(), 1, MGR, sec(1));
            GrantBinding binding = s.grantResource("A", "f1", "role:auditor", null, MGR, sec(2));
            SyncResult preview = s.syncResources(new SyncRequest(null, "A", "PREVIEW",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true), fn("f2", "功能二", "p1", true)),
                    List.of(), 2L, null, null), MGR, sec(3));
            // 关闭再恢复提升代次
            s.disableApp("A", 2L, MGR, sec(4));
            s.enableApp("A", 3L, MGR, sec(5));
            // 旧绑定无效、旧代次授权拒绝、旧预览拒绝：全部零写
            BindingStatus status = s.validateBinding(binding.bindingId(), MGR);
            assertFalse(status.valid());
            assertEquals("STALE_GENERATION", status.reason());
            int grantsBefore = s.countRows("resource_grant", "A");
            expectError(ErrorCode.STALE_GENERATION, () -> s.grantResource("A", "f1", "role:auditor", 1L, MGR, sec(6)));
            expectError(ErrorCode.PREVIEW_STALE_GENERATION, () -> s.syncResources(new SyncRequest(null, "A", "APPLY",
                    List.of(page("p1", "页面", null), fn("f1", "功能", "p1", true), fn("f2", "功能二", "p1", true)),
                    List.of(), 2L, preview.manifestDigest(), preview.previewRef()), MGR, sec(6)));
            assertEquals(grantsBefore, s.countRows("resource_grant", "A"));
            assertEquals(2, s.countRows("resource", "A"));
            assertEquals(4, s.getApp("A", MGR).version());
            assertEquals(3, s.getApp("A", MGR).generation());
            // 新代次绑定有效
            GrantBinding fresh = s.grantResource("A", "f1", "role:auditor", null, MGR, sec(7));
            assertTrue(s.validateBinding(fresh.bindingId(), MGR).valid());
            assertEquals(3, fresh.generation());
        } finally {
            dropSchema(schema);
        }
    }

}
