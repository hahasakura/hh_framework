package hh.pools.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.TreeSet;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import hh.pools.application.Pools.PoolSpec;
import hh.pools.application.Pools.PoolView;
import org.junit.jupiter.api.Test;

class PoolsIntegrationTest {
    private static final String ROOT = env("HH_H01_ROOT", ".");
    private static final String M_URL = env("HH_H01_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H01_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H01_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H01_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H01_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H01_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/pools/src/main/resources/db/migration/iam");
    private static final String ISSUER_P = "https://id.example.invalid/P";
    private static final String ISSUER_Q = "https://id.example.invalid/Q";
    private static final String KEY_P = "vault://iam/pools/P/signing-key";
    private static final String TRUST_P = "vault://iam/pools/P/trust";
    private static final String KEY_Q = "vault://iam/pools/Q/signing-key";
    private static final String TRUST_Q = "vault://iam/pools/Q/trust";

    private static String env(String name, String fallback) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            if (fallback != null) return fallback;
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static Properties props(String user, String password) {
        Properties p = new Properties();
        p.setProperty("user", user);
        p.setProperty("password", password);
        return p;
    }

    private static Connection migrator() throws SQLException {
        return DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
    }

    private static Connection runtime() throws SQLException {
        return DriverManager.getConnection(R_URL, props(R_USER, R_PASS));
    }

    private static Pools pools(String schema) {
        return Pools.of(R_URL, R_USER, R_PASS, schema);
    }

    private static String newSchema() throws SQLException {
        String schema = "h01_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        String user = M_USER;
        if (!user.matches("^[a-z_][a-z0-9_]*$")) throw new IllegalStateException("unsafe migrator user");
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + user);
        }
        return schema;
    }

    private static void dropSchema(String schema) {
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (SQLException ignored) {
            // 清理失败不掩盖主断言
        }
    }

    private static void grantRuntime(String schema) throws SQLException {
        String user = R_USER;
        if (!user.matches("^[a-z_][a-z0-9_]*$")) throw new IllegalStateException("unsafe runtime user");
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + user);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + user);
        }
    }

    private static PoolMigrations.MigrationResult migrate(String schema, String target) {
        return PoolMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), target);
    }

    private static PoolSpec spec(String poolId, String issuer, String keyRef, String trustRef) {
        return new PoolSpec(poolId, issuer, keyRef, trustRef);
    }

    private static PoolSpec specP() {
        return spec("P", ISSUER_P, KEY_P, TRUST_P);
    }

    private static PoolSpec specQ() {
        return spec("Q", ISSUER_Q, KEY_Q, TRUST_Q);
    }

    private static void assertPoolError(Pools.ErrorCode code, Runnable action) {
        Pools.PoolsException error = assertThrows(Pools.PoolsException.class, action::run);
        assertEquals(code, error.code(), error.getMessage());
    }

    private static int countPools(String schema) throws SQLException {
        try (Connection c = migrator();
             PreparedStatement ps = c.prepareStatement("SELECT count(*) FROM " + schema + ".pool");
             ResultSet rs = ps.executeQuery()) {
            rs.next();
            return rs.getInt(1);
        }
    }

    private static List<String> schemaSignature(String schema) throws SQLException {
        List<String> out = new ArrayList<>();
        try (Connection c = migrator()) {
            try (PreparedStatement ps = c.prepareStatement(
                    "SELECT column_name, data_type, is_nullable, COALESCE(column_default,'') "
                            + "FROM information_schema.columns WHERE table_schema=? AND table_name='pool' "
                            + "ORDER BY ordinal_position")) {
                ps.setString(1, schema);
                try (ResultSet rs = ps.executeQuery()) {
                    while (rs.next()) {
                        out.add("col:" + rs.getString(1) + "|" + rs.getString(2) + "|" + rs.getString(3) + "|" + rs.getString(4));
                    }
                }
            }
            try (PreparedStatement ps = c.prepareStatement(
                    "SELECT conname, contype, pg_get_constraintdef(oid) FROM pg_constraint "
                            + "WHERE conrelid = ?::regclass ORDER BY conname")) {
                ps.setString(1, schema + ".pool");
                try (ResultSet rs = ps.executeQuery()) {
                    while (rs.next()) {
                        out.add("con:" + rs.getString(1) + "|" + rs.getString(2) + "|" + rs.getString(3));
                    }
                }
            }
            try (PreparedStatement ps = c.prepareStatement(
                    "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname=? AND tablename='pool' ORDER BY indexname")) {
                ps.setString(1, schema);
                try (ResultSet rs = ps.executeQuery()) {
                    while (rs.next()) {
                        out.add("idx:" + rs.getString(1) + "|" + rs.getString(2).replace(schema, "<schema>"));
                    }
                }
            }
        }
        return out;
    }

    private static int historyRows(String schema) throws SQLException {
        try (Connection c = migrator(); Statement s = c.createStatement();
             ResultSet rs = s.executeQuery("SELECT count(*) FROM " + schema + ".flyway_schema_history")) {
            rs.next();
            return rs.getInt(1);
        }
    }

    @Test
    void ac01EmptyDatabaseMigrateAndInitializePools() throws Exception {
        String schema = newSchema();
        try {
            var first = migrate(schema, null);
            assertEquals(2, first.applied());
            assertEquals(2, first.historyRows());
            grantRuntime(schema);
            Pools p = pools(schema);
            var receipt = p.initializeInstallation("inst-empty", List.of(specP(), specQ()));
            assertEquals(2, receipt.created());
            assertEquals(0, receipt.existing());
            assertFalse(receipt.idempotentReplay());
            assertEquals(2, countPools(schema));
            PoolView poolP = p.getPool("P");
            assertEquals(ISSUER_P, poolP.issuer());
            assertEquals(KEY_P, poolP.signingKeyRef());
            assertEquals(TRUST_P, poolP.trustRef());
            assertEquals("inst-empty", poolP.installationId());
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, poolP.state());
            assertFalse(poolP.signingConfigVerified());
            assertFalse(poolP.entryOpen());
            assertEquals(1L, poolP.version());
            assertEquals(ISSUER_Q, p.getPool("Q").issuer());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01OldDatabaseUpgradeMatchesEmptyDatabase() throws Exception {
        String fresh = newSchema();
        String old = newSchema();
        try {
            assertEquals(2, migrate(fresh, null).applied());
            grantRuntime(fresh);

            var v1 = migrate(old, "1");
            assertEquals(1, v1.applied());
            assertEquals(1, v1.historyRows());
            // 旧版存在一条历史 OPEN 池记录（旧版本未校验签发配置）；升级必须收回关闭态并保留数据。
            try (Connection c = migrator();
                 PreparedStatement ps = c.prepareStatement(
                         "INSERT INTO " + old + ".pool(id,pool_id,issuer,signing_key_ref,trust_ref,state,version) "
                                 + "VALUES ('legacy-id','P',?,?,?,'OPEN',1)")) {
                ps.setString(1, ISSUER_P);
                ps.setString(2, KEY_P);
                ps.setString(3, TRUST_P);
                assertEquals(1, ps.executeUpdate());
            }
            var upgraded = migrate(old, null);
            assertEquals(1, upgraded.applied());
            assertEquals(2, upgraded.historyRows());
            grantRuntime(old);

            Pools oldPools = pools(old);
            PoolView upgradedP = oldPools.getPool("P");
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, upgradedP.state());
            assertFalse(upgradedP.signingConfigVerified());
            assertFalse(upgradedP.entryOpen());
            assertEquals("legacy", upgradedP.installationId());
            assertEquals("legacy-id", upgradedP.id());
            assertEquals(KEY_P, upgradedP.signingKeyRef());

            assertEquals(schemaSignature(fresh), schemaSignature(old));
            assertEquals(historyRows(fresh), historyRows(old));

            Pools freshPools = pools(fresh);
            freshPools.initializeInstallation("legacy", List.of(specP()));
            PoolView freshP = freshPools.getPool("P");
            assertEquals(freshP.state(), upgradedP.state());
            assertEquals(freshP.signingConfigVerified(), upgradedP.signingConfigVerified());
            assertEquals(freshP.entryOpen(), upgradedP.entryOpen());
            assertEquals(freshP.version(), upgradedP.version());

            assertPoolError(Pools.ErrorCode.DUPLICATE_ISSUER,
                    () -> oldPools.initializeInstallation("inst-new", List.of(spec("Q2", ISSUER_P, KEY_Q, TRUST_Q))));
            assertEquals(1, countPools(old));
        } finally {
            dropSchema(fresh);
            dropSchema(old);
        }
    }

    @Test
    void ac01RepeatInitializationProducesSingleRow() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            var first = p.initializeInstallation("inst-A", List.of(specP(), specQ()));
            assertEquals(2, first.created());
            assertEquals(2, countPools(schema));
            var replay = p.initializeInstallation("inst-A", List.of(specQ(), specP()));
            assertEquals(0, replay.created());
            assertEquals(2, replay.existing());
            assertTrue(replay.idempotentReplay());
            assertEquals(2, countPools(schema));
            assertEquals(2, replay.pools().size());
            assertEquals(1L, p.getPool("P").version());
            var partial = p.initializeInstallation("inst-A", List.of(specQ(),
                    spec("R", "https://id.example.invalid/R", "vault://iam/pools/R/signing-key",
                            "vault://iam/pools/R/trust")));
            assertEquals(1, partial.created());
            assertEquals(1, partial.existing());
            assertEquals(3, countPools(schema));
            assertEquals(3, p.listByInstallation("inst-A").size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01DuplicateIssuerAndPoolConflictRejectedWithRollback() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            p.initializeInstallation("inst-A", List.of(specP()));
            assertEquals(1, countPools(schema));

            assertPoolError(Pools.ErrorCode.DUPLICATE_ISSUER,
                    () -> p.initializeInstallation("inst-B", List.of(spec("Q2", ISSUER_P, KEY_Q, TRUST_Q))));
            assertEquals(1, countPools(schema));

            assertPoolError(Pools.ErrorCode.POOL_CONFLICT,
                    () -> p.initializeInstallation("inst-B", List.of(spec("P", ISSUER_Q, KEY_P, TRUST_P))));
            assertEquals(1, countPools(schema));

            assertPoolError(Pools.ErrorCode.POOL_CONFLICT,
                    () -> p.initializeInstallation("inst-A", List.of(spec("P", ISSUER_Q, KEY_P, TRUST_P))));
            assertEquals(1, countPools(schema));

            // 同批先插入 R 后遇到重复 issuer P，整批回滚，不能留下部分写入。
            assertPoolError(Pools.ErrorCode.DUPLICATE_ISSUER,
                    () -> p.initializeInstallation("inst-B", List.of(
                            spec("R", "https://id.example.invalid/R", "vault://iam/pools/R/signing-key", "vault://iam/pools/R/trust"),
                            spec("S", ISSUER_P, KEY_Q, TRUST_Q))));
            assertEquals(1, countPools(schema));
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, p.getPool("P").state());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ConcurrentSamePoolInitializationSingleRow() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p1 = pools(schema);
            Pools p2 = pools(schema);
            CountDownLatch ready = new CountDownLatch(2);
            CountDownLatch go = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                Future<Pools.InitializationReceipt> f1 = pool.submit(() -> {
                    ready.countDown();
                    go.await(10, TimeUnit.SECONDS);
                    return p1.initializeInstallation("inst-C", List.of(specP(), specQ()));
                });
                Future<Pools.InitializationReceipt> f2 = pool.submit(() -> {
                    ready.countDown();
                    go.await(10, TimeUnit.SECONDS);
                    return p2.initializeInstallation("inst-C", List.of(specP(), specQ()));
                });
                assertTrue(ready.await(10, TimeUnit.SECONDS));
                go.countDown();
                var r1 = f1.get(30, TimeUnit.SECONDS);
                var r2 = f2.get(30, TimeUnit.SECONDS);
                assertEquals(2, countPools(schema));
                assertEquals(2, r1.created() + r2.created());
                assertEquals(2, r1.existing() + r2.existing());
            } finally {
                pool.shutdownNow();
            }
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01IssuerAndReferenceValidation() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            for (String bad : List.of("http://id.example.invalid/P", "https://id.example.invalid/P/",
                    "https://id.example.invalid/P?x=1", "https://id.example.invalid/P*", "https://user@id.example.invalid/P")) {
                assertPoolError(Pools.ErrorCode.INVALID_ISSUER,
                        () -> p.initializeInstallation("inst-X", List.of(spec("P", bad, KEY_P, TRUST_P))));
            }
            assertPoolError(Pools.ErrorCode.INVALID_SECRET_REF,
                    () -> p.initializeInstallation("inst-X",
                            List.of(spec("P", ISSUER_P, "-----BEGIN PRIVATE KEY-----abc", TRUST_P))));
            assertPoolError(Pools.ErrorCode.INVALID_SECRET_REF,
                    () -> p.initializeInstallation("inst-X", List.of(spec("P", ISSUER_P, KEY_P, "plain-trust"))));
            assertPoolError(Pools.ErrorCode.DUPLICATE_ISSUER,
                    () -> p.initializeInstallation("inst-X", List.of(specP(),
                            spec("Q", ISSUER_P, KEY_Q, TRUST_Q))));
            assertEquals(0, countPools(schema));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02UnverifiedPoolStaysClosedUntilVerifiedAndReconciled() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            p.initializeInstallation("inst-A", List.of(specP()));
            PoolView initial = p.getPool("P");
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, initial.state());
            assertFalse(initial.signingConfigVerified());
            assertFalse(p.isEntryOpen("P"));

            assertPoolError(Pools.ErrorCode.SIGNING_CONFIG_UNVERIFIED,
                    () -> p.applyReconcile("P", 1, "reconcile://P15/sync-1"));
            assertEquals(1, countPools(schema));
            PoolView afterReject = p.getPool("P");
            assertEquals(1L, afterReject.version());
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, afterReject.state());
            assertFalse(afterReject.signingConfigVerified());
            assertFalse(afterReject.entryOpen());

            assertPoolError(Pools.ErrorCode.KEY_REF_MISMATCH,
                    () -> p.verifySigningConfig("P", 1, "vault://iam/pools/P/other-key", "verifier-1"));
            assertPoolError(Pools.ErrorCode.VERSION_CONFLICT,
                    () -> p.verifySigningConfig("P", 2, KEY_P, "verifier-1"));
            assertEquals(1L, p.getPool("P").version());

            var verified = p.verifySigningConfig("P", 1, KEY_P, "verifier-1");
            assertEquals(Pools.PoolState.PENDING_RECONCILE, verified.state());
            assertTrue(verified.signingConfigVerified());
            assertFalse(verified.entryOpen());
            assertEquals(2L, verified.version());
            var verifiedAgain = p.verifySigningConfig("P", 2, KEY_P, "verifier-1");
            assertEquals(2L, verifiedAgain.version());
            assertTrue(verifiedAgain.signingConfigVerified());
            assertFalse(p.isEntryOpen("P"));

            assertPoolError(Pools.ErrorCode.RECONCILE_RECEIPT_REQUIRED,
                    () -> p.applyReconcile("P", 2, "plaintext-not-receipt"));
            assertPoolError(Pools.ErrorCode.VERSION_CONFLICT,
                    () -> p.applyReconcile("P", 1, "reconcile://P15/sync-1"));
            assertEquals(Pools.PoolState.PENDING_RECONCILE, p.getPool("P").state());

            var opened = p.applyReconcile("P", 2, "reconcile://P15/sync-1");
            assertEquals(Pools.PoolState.OPEN, opened.state());
            assertEquals(3L, opened.version());
            assertTrue(opened.entryOpen());
            assertEquals("reconcile://P15/sync-1", opened.reconcileReceipt());
            assertTrue(p.isEntryOpen("P"));
            var replay = p.applyReconcile("P", 3, "reconcile://P15/sync-1");
            assertEquals(3L, replay.version());
            assertTrue(replay.entryOpen());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02DatabaseConstraintBlocksDirectOpenWithoutVerification() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            p.initializeInstallation("inst-A", List.of(specP()));
            try (Connection c = migrator(); Statement s = c.createStatement()) {
                SQLException error = assertThrows(SQLException.class,
                        () -> s.executeUpdate("UPDATE " + schema + ".pool SET state='OPEN' WHERE pool_id='P'"));
                assertEquals("23514", error.getSQLState());
            }
            PoolView after = p.getPool("P");
            assertEquals(Pools.PoolState.PENDING_VERIFICATION, after.state());
            assertFalse(after.signingConfigVerified());
            assertFalse(after.entryOpen());

            try (Connection c = runtime(); Statement s = c.createStatement()) {
                SQLException error = assertThrows(SQLException.class,
                        () -> s.executeUpdate("ALTER TABLE " + schema + ".pool ADD COLUMN bypass boolean"));
                assertEquals("42501", error.getSQLState());
            }
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02TenantProvisioningNeverAutoCreatesPool() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, null);
            grantRuntime(schema);
            Pools p = pools(schema);
            p.initializeInstallation("inst-A", List.of(specP()));
            assertEquals(1, countPools(schema));
            assertPoolError(Pools.ErrorCode.POOL_NOT_FOUND,
                    () -> p.requirePoolForTenant("T1", "Q"));
            assertEquals(1, countPools(schema));
            assertPoolError(Pools.ErrorCode.POOL_NOT_FOUND,
                    () -> p.requirePoolForTenant("T2", "not-registered"));
            assertEquals(1, countPools(schema));
            PoolView resolved = p.requirePoolForTenant("T1", "P");
            assertEquals("P", resolved.poolId());
            assertEquals(1, countPools(schema));
            assertPoolError(Pools.ErrorCode.TENANT_ID_REQUIRED,
                    () -> p.requirePoolForTenant("", "P"));
            assertEquals(1, countPools(schema));
            assertPoolError(Pools.ErrorCode.POOL_NOT_FOUND, () -> p.getPool("Q"));
            assertEquals(1, countPools(schema));
        } finally {
            dropSchema(schema);
        }
    }
}
