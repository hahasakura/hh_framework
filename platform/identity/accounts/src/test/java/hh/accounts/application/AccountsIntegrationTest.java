package hh.accounts.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.accounts.application.Accounts.AccountState;
import hh.accounts.application.Accounts.AccountsException;
import hh.accounts.application.Accounts.Caller;
import hh.accounts.application.Accounts.CreateReceipt;
import hh.accounts.application.Accounts.ErrorCode;
import hh.accounts.application.Accounts.ExternalIdentity;
import hh.accounts.application.Accounts.MappingView;
import hh.accounts.application.Accounts.Verification;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

/** H02 真实 PostgreSQL 集成测试：池内账号、登录标识、状态迁移与外部映射边界。 */
class AccountsIntegrationTest {
    private static final String ROOT = env("HH_H02_ROOT", ".");
    private static final String M_URL = env("HH_H02_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H02_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H02_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H02_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H02_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H02_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/accounts/src/main/resources/db/migration/iam");
    private static final String P = "P";
    private static final String Q = "Q";
    private static final Caller ADMIN_P = Caller.of("admin-p", P, "account:create", "account:activate", "account:lock",
            "account:unlock", "account:disable", "account:close", "account:first-admin", "mapping:link", "mapping:unbind");
    private static final Caller ADMIN_Q = Caller.of("admin-q", Q, "account:create", "account:activate", "account:disable",
            "account:first-admin");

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

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "h02_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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

    private static void grantRuntime(String schema) throws Exception {
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static Accounts prepare(String schema) throws Exception {
        AccountMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        grantRuntime(schema);
        return Accounts.of(R_URL, R_USER, R_PASS, schema);
    }

    private static AccountsException expectError(ErrorCode code, Runnable action) {
        AccountsException error = assertThrows(AccountsException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static final Verification VERIFIED = new Verification("DIRECTORY_VERIFIED", "sec-reviewer", "ev-001");

    @Test
    void ac01SamePoolDuplicateConcurrentSingleRow() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                List<Future<String>> futures = List.of(
                        pool.submit(() -> tryCreate(accounts, start, "Alice@Example.com")),
                        pool.submit(() -> tryCreate(accounts, start, " alice@example.com ")));
                start.countDown();
                int ok = 0;
                int duplicate = 0;
                for (Future<String> f : futures) {
                    String value = f.get(10, TimeUnit.SECONDS);
                    if ("OK".equals(value)) {
                        ok++;
                    } else if ("DUPLICATE_IDENTIFIER".equals(value)) {
                        duplicate++;
                    }
                }
                assertEquals(1, ok);
                assertEquals(1, duplicate);
            } finally {
                pool.shutdownNow();
            }
            assertEquals(1, accounts.tableCount(P, "account"));
            assertEquals(1, accounts.tableCount(P, "login_identifier"));
            assertEquals("alice@example.com", accounts.findIdentifier(P, "ALICE@EXAMPLE.COM").normalized());
        } finally {
            dropSchema(schema);
        }
    }

    private static String tryCreate(Accounts accounts, CountDownLatch start, String identifier) throws Exception {
        start.await();
        try {
            accounts.createAccount(P, identifier, ADMIN_P, null);
            return "OK";
        } catch (AccountsException error) {
            return error.errorCode().name();
        }
    }

    @Test
    void ac01CrossPoolSameIdentifierAllowed() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            CreateReceipt p = accounts.createAccount(P, "dup@example.com", ADMIN_P, null);
            CreateReceipt q = accounts.createAccount(Q, "DUP@example.com", ADMIN_Q, null);
            assertNotEquals(p.account().id(), q.account().id());
            assertEquals("dup@example.com", p.identifier().normalized());
            assertEquals("dup@example.com", q.identifier().normalized());
            assertEquals(1, accounts.tableCount(P, "account"));
            assertEquals(1, accounts.tableCount(Q, "account"));
            assertEquals(AccountState.PENDING_PASSWORD, p.account().state());
            expectError(ErrorCode.UNAUTHORIZED, () -> accounts.createAccount(P, "x@example.com", ADMIN_Q, null));
            assertEquals(1, accounts.tableCount(P, "account"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01DirectoryUnavailableStillCreatesLocalPrincipal() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            Accounts.DirectoryPort broken = identifier -> {
                throw new Accounts.DirectoryUnavailableException("directory down");
            };
            CreateReceipt receipt = accounts.createAccount(P, "local-only@example.com", ADMIN_P, broken);
            assertEquals("unavailable-local-only", receipt.directory());
            assertEquals(AccountState.PENDING_PASSWORD, receipt.account().state());
            assertEquals(0, accounts.tableCount(P, "external_mapping"));
            assertEquals(1, accounts.tableCount(P, "account"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01FirstAdminRestrictedOncePerPool() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            CreateReceipt first = accounts.createFirstAdmin(P, "root@example.com", "inst-001", ADMIN_P, null);
            assertTrue(first.account().admin());
            assertEquals("inst-001", first.firstAdminInstallation());
            expectError(ErrorCode.FIRST_ADMIN_ALREADY_GRANTED,
                    () -> accounts.createFirstAdmin(P, "root2@example.com", "inst-001", ADMIN_P, null));
            assertEquals(1, accounts.tableCount(P, "account"));
            assertEquals(1, accounts.tableCount(P, "admin_bootstrap"));
            expectError(ErrorCode.UNAUTHORIZED,
                    () -> accounts.createFirstAdmin(P, "other@example.com", "inst-002",
                            Caller.of("low", P, "account:create"), null));
            assertEquals(1, accounts.tableCount(P, "account"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02DisableUnlockCloseVersionedWithAudit() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String id = accounts.createAccount(P, "u1@example.com", ADMIN_P, null).account().id();
            assertEquals(2, accounts.activate(P, id, 1, ADMIN_P).version());
            assertEquals(AccountState.LOCKED, accounts.lock(P, id, 2, ADMIN_P).state());
            assertEquals(AccountState.ACTIVE, accounts.unlock(P, id, 3, ADMIN_P).state());
            Accounts.AccountView disabled = accounts.disable(P, id, 4, ADMIN_P);
            assertEquals(AccountState.DISABLED, disabled.state());
            assertEquals(5, disabled.version());
            expectError(ErrorCode.INVALID_TRANSITION, () -> accounts.unlock(P, id, 5, ADMIN_P));
            List<String> audit = accounts.auditRows(P, id);
            assertEquals(5, audit.size());
            assertEquals("ACCOUNT_CREATED|admin-p|- to 1", audit.get(0));
            assertTrue(audit.get(1).startsWith("ACCOUNT_ACTIVATE|admin-p|1 to 2"));
            assertTrue(audit.get(4).startsWith("ACCOUNT_DISABLE|admin-p|4 to 5"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02UnauthorizedTransitionRejected() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String id = accounts.createAccount(P, "u2@example.com", ADMIN_P, null).account().id();
            accounts.activate(P, id, 1, ADMIN_P);
            // 跨池调用方与缺少动作的调用方都被拒绝且零写
            expectError(ErrorCode.UNAUTHORIZED, () -> accounts.disable(P, id, 2, ADMIN_Q));
            expectError(ErrorCode.UNAUTHORIZED, () -> accounts.disable(P, id, 2, Caller.of("ro", P, "account:create")));
            Accounts.AccountView current = accounts.getAccount(P, id);
            assertEquals(AccountState.ACTIVE, current.state());
            assertEquals(2, current.version());
            assertEquals(2, accounts.auditRows(P, id).size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02DuplicateSubmitVersionConflictAndCloseOnce() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String id = accounts.createAccount(P, "u3@example.com", ADMIN_P, null).account().id();
            accounts.activate(P, id, 1, ADMIN_P);
            accounts.disable(P, id, 2, ADMIN_P);
            int auditAfterDisable = accounts.auditRows(P, id).size();
            // 重复提交同一旧版本：版本冲突，不再写审计
            expectError(ErrorCode.VERSION_CONFLICT, () -> accounts.disable(P, id, 2, ADMIN_P));
            assertEquals(auditAfterDisable, accounts.auditRows(P, id).size());
            Accounts.AccountView closed = accounts.close(P, id, 3, ADMIN_P);
            assertEquals(AccountState.CLOSED, closed.state());
            assertEquals(4, closed.version());
            assertEquals("CLOSED", accounts.findIdentifier(P, "u3@example.com").state());
            int auditAfterClose = accounts.auditRows(P, id).size();
            expectError(ErrorCode.ALREADY_CLOSED, () -> accounts.close(P, id, 4, ADMIN_P));
            assertEquals(auditAfterClose, accounts.auditRows(P, id).size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02ClosedIdentifierNotSilentlyReusable() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String id = accounts.createAccount(P, "closed@example.com", ADMIN_P, null).account().id();
            accounts.close(P, id, 1, ADMIN_P);
            int accountsBefore = accounts.tableCount(P, "account");
            int identifiersBefore = accounts.tableCount(P, "login_identifier");
            int auditBefore = accounts.auditRows(P, id).size();
            expectError(ErrorCode.IDENTIFIER_REUSED_AFTER_CLOSED,
                    () -> accounts.createAccount(P, " Closed@Example.COM ", ADMIN_P, null));
            assertEquals(accountsBefore, accounts.tableCount(P, "account"));
            assertEquals(identifiersBefore, accounts.tableCount(P, "login_identifier"));
            assertEquals(auditBefore, accounts.auditRows(P, id).size());
            // 跨池仍可在 Q 独立创建同名
            assertEquals(AccountState.PENDING_PASSWORD,
                    accounts.createAccount(Q, "closed@example.com", ADMIN_Q, null).account().state());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03UnverifiedMergeRejectedZeroWrite() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String id = accounts.createAccount(P, "m1@example.com", ADMIN_P, null).account().id();
            int auditBefore = accounts.auditRows(P, id).size();
            expectError(ErrorCode.UNVERIFIED_MERGE_REJECTED,
                    () -> accounts.linkExternal(P, id, "ldap", "uid=alice", null, ADMIN_P));
            expectError(ErrorCode.UNVERIFIED_MERGE_REJECTED,
                    () -> accounts.linkExternal(P, id, "ldap", "uid=alice",
                            new Verification("DIRECTORY_VERIFIED", " ", "ev-1"), ADMIN_P));
            assertEquals(0, accounts.tableCount(P, "external_mapping"));
            assertEquals(0, accounts.tableCount(P, "external_mapping_history"));
            assertEquals(auditBefore, accounts.auditRows(P, id).size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ImpersonationBlockedKeepsOriginalMappingAndHistory() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String a = accounts.createAccount(P, "owner@example.com", ADMIN_P, null).account().id();
            String b = accounts.createAccount(P, "attacker@example.com", ADMIN_P, null).account().id();
            MappingView mapping = accounts.linkExternal(P, a, "ldap", "uid=alice", VERIFIED, ADMIN_P);
            List<String> historyBefore = accounts.mappingHistory(P, mapping.id());
            int mappingsBefore = accounts.tableCount(P, "external_mapping");
            int historiesBefore = accounts.tableCount(P, "external_mapping_history");
            expectError(ErrorCode.IMPERSONATION_BLOCKED,
                    () -> accounts.linkExternal(P, b, "ldap", "uid=alice", VERIFIED, ADMIN_P));
            assertEquals(mappingsBefore, accounts.tableCount(P, "external_mapping"));
            assertEquals(historiesBefore, accounts.tableCount(P, "external_mapping_history"));
            assertEquals(historyBefore, accounts.mappingHistory(P, mapping.id()));
            assertEquals(1, accounts.mappings(P, a).size());
            assertEquals("VERIFIED", accounts.mappings(P, a).get(0).state());
            assertEquals(0, accounts.mappings(P, b).size());
            assertEquals(AccountState.PENDING_PASSWORD, accounts.getAccount(P, a).state());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03AutoMergeForbiddenAndLastLoginMethodProtected() throws Exception {
        String schema = newSchema();
        try {
            Accounts accounts = prepare(schema);
            String a = accounts.createAccount(P, "auto1@example.com", ADMIN_P, null).account().id();
            MappingView mapping = accounts.linkExternal(P, a, "ldap", "uid=bob", VERIFIED, ADMIN_P);
            // 新建账号与外部 subject 同名不会自动合并或建立映射
            String b = accounts.createAccount(P, "uid=bob", ADMIN_P, null).account().id();
            assertEquals(0, accounts.mappings(P, b).size());
            assertNotEquals(a, b);
            // 待设密（无本地凭据）时禁止解绑最后可登录方式
            expectError(ErrorCode.LAST_LOGIN_METHOD_REQUIRED, () -> accounts.unbindExternal(P, mapping.id(), 1, ADMIN_P));
            assertEquals("VERIFIED", accounts.mappings(P, a).get(0).state());
            assertEquals(List.of("LINKED|admin-p|ldap|DIRECTORY_VERIFIED"), accounts.mappingHistory(P, mapping.id()));
            // 启用后具备本地凭据，允许显式解绑并保留历史
            accounts.activate(P, a, 1, ADMIN_P);
            MappingView unbound = accounts.unbindExternal(P, mapping.id(), 1, ADMIN_P);
            assertEquals("UNBOUND", unbound.state());
            assertEquals(2, unbound.version());
            assertEquals(2, accounts.mappingHistory(P, mapping.id()).size());
            assertTrue(accounts.mappingHistory(P, mapping.id()).get(1).startsWith("UNBOUND|admin-p|ldap"));
            expectError(ErrorCode.MAPPING_UNBOUND, () -> accounts.unbindExternal(P, mapping.id(), 2, ADMIN_P));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03EmptyDatabaseMigrateAndUpgradeKeepsLegacyRows() throws Exception {
        String emptySchema = newSchema();
        String upgradeSchema = newSchema();
        try {
            var fresh = AccountMigrations.migrate(M_URL, M_USER, M_PASS, emptySchema, MIGRATIONS.toString(), null);
            assertEquals(2, fresh.historyRows());
            var v1 = AccountMigrations.migrate(M_URL, M_USER, M_PASS, upgradeSchema, MIGRATIONS.toString(), "1");
            assertEquals(1, v1.applied());
            try (Connection c = migrator(); Statement s = c.createStatement()) {
                s.execute("INSERT INTO " + upgradeSchema + ".account(id, pool_id, state, version) VALUES ('legacy-1', 'P', 'PENDING_PASSWORD', 1)");
                s.execute("INSERT INTO " + upgradeSchema + ".login_identifier(id, pool_id, account_id, normalized, raw_display, state) "
                        + "VALUES ('legacy-lid', 'P', 'legacy-1', 'legacy@example.com', 'legacy@example.com', 'ACTIVE')");
                s.execute("INSERT INTO " + upgradeSchema + ".external_mapping(id, pool_id, account_id, provider, external_subject, state, verified_by, verification_ref) "
                        + "VALUES ('legacy-map', 'P', 'legacy-1', 'ldap', 'uid=legacy', 'VERIFIED', 'sec', 'DIRECTORY_VERIFIED:ev-legacy')");
            }
            var upgraded = AccountMigrations.migrate(M_URL, M_USER, M_PASS, upgradeSchema, MIGRATIONS.toString(), null);
            assertEquals(1, upgraded.applied());
            assertEquals(2, upgraded.historyRows());
            grantRuntime(upgradeSchema);
            Accounts accounts = Accounts.of(R_URL, R_USER, R_PASS, upgradeSchema);
            Accounts.AccountView legacy = accounts.getAccount(P, "legacy-1");
            assertEquals(AccountState.PENDING_PASSWORD, legacy.state());
            assertEquals(1, legacy.version());
            assertFalse(legacy.localCredentialReady());
            assertEquals("legacy@example.com", accounts.findIdentifier(P, "legacy@example.com").normalized());
            assertEquals(1, accounts.mappings(P, "legacy-1").size());
            assertEquals(0, accounts.tableCount(P, "account_audit"));
        } finally {
            dropSchema(emptySchema);
            dropSchema(upgradeSchema);
        }
    }
}
