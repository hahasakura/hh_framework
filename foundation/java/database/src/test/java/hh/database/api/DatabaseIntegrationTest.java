package hh.database.api;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class DatabaseIntegrationTest {
    private static final String ROOT = System.getenv().getOrDefault("HH_F08_ROOT", ".");
    private static final String M_URL = env("HH_F08_MIGRATOR_JDBC_URL");
    private static final String M_USER = env("HH_F08_MIGRATOR_USER");
    private static final String M_PASS = env("HH_F08_MIGRATOR_PASSWORD");
    private static final String R_URL = env("HH_F08_RUNTIME_JDBC_URL");
    private static final String R_USER = env("HH_F08_RUNTIME_USER");
    private static final String R_PASS = env("HH_F08_RUNTIME_PASSWORD");
    private static final Path MIGRATIONS = Path.of(ROOT, "engineering/fixtures/database/migrations");

    static String env(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) throw new IllegalStateException("missing env " + name);
        return value;
    }

    static Properties props(String user, String password) {
        Properties p = new Properties();
        p.setProperty("user", user);
        p.setProperty("password", password);
        return p;
    }

    static Connection migrator(String schema) throws SQLException {
        Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
        try (Statement s = c.createStatement()) { s.execute("SET search_path TO " + schema); }
        return c;
    }

    static Connection runtime(String schema) throws SQLException {
        Connection c = DriverManager.getConnection(R_URL, props(R_USER, R_PASS));
        try (Statement s = c.createStatement()) { s.execute("SET search_path TO " + schema); }
        return c;
    }

    static String newSchema() throws SQLException {
        String schema = "f08_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try (Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
             Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION hh_migrator");
        }
        return schema;
    }

    static void grantRuntime(String schema) throws SQLException {
        try (Connection c = migrator(schema); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO hh_app");
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO hh_app");
        }
    }

    static void dropSchema(String schema) {
        try (Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
             Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (SQLException ignored) { }
    }

    static MigrationSupport.MigrationResult migrate(String schema, Path location, String target) {
        return MigrationSupport.migrate(M_URL, M_USER, M_PASS, schema, location.toString(), target);
    }

    static void copyDir(Path source, Path target) throws Exception {
        Files.createDirectories(target);
        try (var stream = Files.list(source)) {
            for (Path file : stream.toList()) Files.copy(file, target.resolve(file.getFileName()));
        }
    }

    @Test
    void ac01EmptyDatabaseMigrate() throws Exception {
        String schema = newSchema();
        try {
            var result = migrate(schema, MIGRATIONS, null);
            assertEquals(2, result.applied());
            assertEquals(2, result.historyRows());
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                try (ResultSet rs = s.executeQuery("SELECT count(*) FROM hh_fact")) { rs.next(); assertEquals(0, rs.getInt(1)); }
                try (ResultSet rs = s.executeQuery("SELECT count(*) FROM hh_outbox")) { rs.next(); assertEquals(0, rs.getInt(1)); }
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac01UpgradeWithOldData() throws Exception {
        String schema = newSchema();
        try {
            assertEquals(1, migrate(schema, MIGRATIONS, "1").applied());
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t-old','k-old','kept',1)");
            }
            assertEquals(1, migrate(schema, MIGRATIONS, null).applied());
            try (Connection c = runtime(schema); Statement s = c.createStatement();
                 ResultSet rs = s.executeQuery("SELECT value, category FROM hh_fact WHERE tenant_id='t-old' AND business_key='k-old'")) {
                assertTrue(rs.next());
                assertEquals("kept", rs.getString(1));
                assertEquals("general", rs.getString(2));
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac01RepeatStartIdempotent() throws Exception {
        String schema = newSchema();
        try {
            assertEquals(2, migrate(schema, MIGRATIONS, null).applied());
            var again = migrate(schema, MIGRATIONS, null);
            assertEquals(0, again.applied());
            assertEquals(2, again.historyRows());
        } finally { dropSchema(schema); }
    }

    @Test
    void ac01ConcurrentCasSameVersionSingleWinner() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','cas','v0',1)");
            }
            int workers = 8;
            var start = new CountDownLatch(1);
            var pool = Executors.newFixedThreadPool(workers);
            List<java.util.concurrent.Future<DatabasePorts.MutationResult>> futures = new ArrayList<>();
            for (int i = 0; i < workers; i++) {
                final int n = i;
                futures.add(pool.submit(() -> {
                    start.await();
                    try (Connection c = runtime(schema)) {
                        return new DatabasePorts.PostgresDialect().conditionalUpdate(c, "hh_fact",
                                new DatabasePorts.MutationCommand("t1", "cas", 1, "ev-cas-" + n, 10 + n), "v" + n);
                    }
                }));
            }
            start.countDown();
            int winners = 0;
            for (var future : futures) if (future.get(15, TimeUnit.SECONDS).affected() == 1) winners++;
            pool.shutdown();
            assertEquals(1, winners);
            try (Connection c = runtime(schema); Statement s = c.createStatement();
                 ResultSet rs = s.executeQuery("SELECT version FROM hh_fact WHERE tenant_id='t1' AND business_key='cas'")) {
                rs.next();
                assertEquals(2, rs.getLong(1));
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac02ChecksumTamperRejected() throws Exception {
        String schema = newSchema();
        Path temp = Files.createTempDirectory("hh-f08-tamper-");
        try {
            copyDir(MIGRATIONS, temp);
            migrate(schema, temp, null);
            Path v1 = temp.resolve("V1__init.sql");
            Files.writeString(v1, Files.readString(v1) + "\n-- modified after execution\n");
            RuntimeException error = assertThrows(RuntimeException.class, () -> migrate(schema, temp, null));
            String message = String.valueOf(error.getMessage()).toLowerCase();
            assertTrue(message.contains("checksum") || message.contains("validate"), message);
        } finally {
            dropSchema(schema);
            try (var stream = Files.walk(temp)) { stream.sorted(java.util.Comparator.reverseOrder()).forEach(p -> { try { Files.deleteIfExists(p); } catch (Exception ignored) { } }); }
        }
    }

    @Test
    void ac02RuntimeCannotAlterTable() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                SQLException error = assertThrows(SQLException.class, () -> s.execute("ALTER TABLE hh_fact ADD COLUMN illegal varchar(10)"));
                assertEquals("42501", error.getSQLState());
            }
            try (Connection c = migrator(schema); Statement s = c.createStatement();
                 ResultSet rs = s.executeQuery("SELECT count(*) FROM information_schema.columns WHERE table_schema='" + schema + "' AND table_name='hh_fact' AND column_name='illegal'")) {
                rs.next();
                assertEquals(0, rs.getInt(1));
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac02InterruptedMigrationLeavesNoPartialHistory() throws Exception {
        String schema = newSchema();
        Path temp = Files.createTempDirectory("hh-f08-fail-");
        try {
            copyDir(MIGRATIONS, temp);
            Files.deleteIfExists(temp.resolve("V2__outbox_note.sql"));
            Files.copy(Path.of(ROOT, "engineering/fixtures/database/failing-migrations/V2__fail.sql"), temp.resolve("V2__fail.sql"));
            assertThrows(RuntimeException.class, () -> migrate(schema, temp, null));
            try (Connection c = migrator(schema); Statement s = c.createStatement()) {
                try (ResultSet rs = s.executeQuery("SELECT to_regclass('hh_partial') IS NULL")) { rs.next(); assertTrue(rs.getBoolean(1)); }
                try (ResultSet rs = s.executeQuery("SELECT count(*) FROM flyway_schema_history WHERE version='2'")) { rs.next(); assertEquals(0, rs.getInt(1)); }
                try (ResultSet rs = s.executeQuery("SELECT count(*) FROM flyway_schema_history WHERE version='1' AND success")) { rs.next(); assertEquals(1, rs.getInt(1)); }
            }
        } finally {
            dropSchema(schema);
            try (var stream = Files.walk(temp)) { stream.sorted(java.util.Comparator.reverseOrder()).forEach(p -> { try { Files.deleteIfExists(p); } catch (Exception ignored) { } }); }
        }
    }

    @Test
    void ac04StablePaginationSameTimestamp() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                for (int i = 1; i <= 20; i++) s.execute("INSERT INTO hh_page_item(id,created_at,value) VALUES ('a" + String.format("%02d", i) + "',1000,'v')");
            }
            var dialect = new DatabasePorts.PostgresDialect();
            List<String> seen = new ArrayList<>();
            long afterTime = 0;
            String afterId = "";
            try (Connection c = runtime(schema)) {
                while (true) {
                    var page = dialect.pageAfter(c, "hh_page_item", afterTime, afterId, 7);
                    if (page.isEmpty()) break;
                    for (var row : page) seen.add(row.id());
                    var last = page.get(page.size() - 1);
                    afterTime = last.createdAt();
                    afterId = last.id();
                }
            }
            assertEquals(20, seen.size());
            assertEquals(seen.stream().distinct().count(), seen.size());
            List<String> sorted = new ArrayList<>(seen);
            sorted.sort(String::compareTo);
            assertEquals(sorted, seen);
        } finally { dropSchema(schema); }
    }

    @Test
    void ac04ConcurrentClaimEachRowOnce() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                for (int i = 1; i <= 12; i++) s.execute("INSERT INTO hh_job(id,state,worker) VALUES ('j" + String.format("%02d", i) + "','PENDING',NULL)");
            }
            int workers = 12;
            var start = new CountDownLatch(1);
            var pool = Executors.newFixedThreadPool(workers);
            List<java.util.concurrent.Future<Integer>> futures = new ArrayList<>();
            for (int i = 0; i < workers; i++) {
                final int n = i;
                futures.add(pool.submit(() -> {
                    start.await();
                    try (Connection c = runtime(schema)) {
                        c.setAutoCommit(false);
                        int claimed = new DatabasePorts.PostgresDialect().claim(c, "hh_job", "worker-" + n, 1);
                        c.commit();
                        return claimed;
                    }
                }));
            }
            start.countDown();
            int total = 0;
            for (var future : futures) total += future.get(15, TimeUnit.SECONDS);
            pool.shutdown();
            assertEquals(12, total);
            try (Connection c = runtime(schema); Statement s = c.createStatement();
                 ResultSet rs = s.executeQuery("SELECT count(DISTINCT worker), count(*) FROM hh_job WHERE state='CLAIMED'")) {
                rs.next();
                assertEquals(12, rs.getInt(1));
                assertEquals(12, rs.getInt(2));
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac04DuplicateKeyConcurrentAndTenantScoped() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            int workers = 8;
            var start = new CountDownLatch(1);
            var pool = Executors.newFixedThreadPool(workers);
            List<java.util.concurrent.Future<Boolean>> futures = new ArrayList<>();
            for (int i = 0; i < workers; i++) {
                final int n = i;
                futures.add(pool.submit(() -> {
                    start.await();
                    try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                        s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','dup','v" + n + "',1)");
                        return true;
                    } catch (SQLException error) {
                        return false;
                    }
                }));
            }
            start.countDown();
            int successes = 0;
            for (var future : futures) if (future.get(15, TimeUnit.SECONDS)) successes++;
            pool.shutdown();
            assertEquals(1, successes);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t2','dup','other',1)");
                try (ResultSet rs = s.executeQuery("SELECT count(*) FROM hh_fact WHERE business_key='dup'")) { rs.next(); assertEquals(2, rs.getInt(1)); }
            }
        } finally { dropSchema(schema); }
    }

    static Connection proxyReporting(Connection real, String product, int major, AtomicInteger statements) {
        DatabaseMetaData realMeta;
        try { realMeta = real.getMetaData(); } catch (SQLException e) { throw new RuntimeException(e); }
        DatabaseMetaData meta = (DatabaseMetaData) Proxy.newProxyInstance(DatabaseMetaData.class.getClassLoader(),
                new Class<?>[]{DatabaseMetaData.class}, (proxy, method, args) -> {
                    switch (method.getName()) {
                        case "getDatabaseProductName": return product;
                        case "getDatabaseMajorVersion": return major;
                        case "getDatabaseMinorVersion": return 0;
                        default:
                            try { return method.invoke(realMeta, args); }
                            catch (InvocationTargetException e) { throw e.getCause(); }
                    }
                });
        return (Connection) Proxy.newProxyInstance(Connection.class.getClassLoader(), new Class<?>[]{Connection.class},
                (proxy, method, args) -> {
                    String name = method.getName();
                    if (name.equals("getMetaData")) return meta;
                    if (name.startsWith("prepare")) statements.incrementAndGet();
                    try { return method.invoke(real, args); }
                    catch (InvocationTargetException e) { throw e.getCause(); }
                });
    }

    @Test
    void ac04MissingCapabilityNoFallbackSql() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection real = runtime(schema)) {
                AtomicInteger statements = new AtomicInteger();
                Connection proxy = proxyReporting(real, "PostgreSQL", 9, statements);
                var dialect = new DatabasePorts.PostgresDialect();
                var error = assertThrows(DatabasePorts.CapabilityUnavailableException.class, () -> dialect.discover(proxy));
                assertTrue(error.code.startsWith("UNSUPPORTED_DATABASE_VERSION"));
                var claimError = assertThrows(DatabasePorts.CapabilityUnavailableException.class, () -> dialect.claim(proxy, "hh_job", "w", 1));
                assertTrue(claimError.code.startsWith("UNSUPPORTED_DATABASE_VERSION"));
                assertEquals(0, statements.get());
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ac04MigrationOwnerConflictRejected() throws Exception {
        String a = Files.readString(Path.of(ROOT, "engineering/fixtures/database/owner-a/V1__owner_a.sql"));
        String b = Files.readString(Path.of(ROOT, "engineering/fixtures/database/owner-b/V1__owner_b.sql"));
        var ownership = new MigrationSupport.MigrationOwnership();
        ownership.register("domain-a", a);
        var error = assertThrows(MigrationSupport.MigrationOwnershipException.class, () -> ownership.register("domain-b", b));
        assertTrue(error.getMessage().contains("MIGRATION_TABLE_CONFLICT:hh_shared_owner_test"));
    }

    @Test
    void ec331RealDatabaseCapabilityMatrix() throws Exception {
        String schema = newSchema();
        try {
            migrate(schema, MIGRATIONS, null);
            grantRuntime(schema);
            try (Connection c = runtime(schema)) {
                var dialect = new DatabasePorts.PostgresDialect();
                var identity = dialect.identity(c);
                assertTrue(identity.product().toLowerCase().contains("postgresql"));
                assertEquals(16, identity.majorVersion());
                assertTrue(identity.versionText().contains("PostgreSQL 16"));
                var matrix = dialect.discover(c);
                for (var capability : DatabasePorts.Capability.values()) {
                    assertEquals(DatabasePorts.Status.PASS, matrix.get(capability).status());
                }
                assertDoesNotThrow(() -> matrix.requireAll(Set.of(DatabasePorts.Capability.values())));
            }
        } finally { dropSchema(schema); }
    }

    @Test
    void ec331DisconnectNoFallback() throws Exception {
        Connection closed = DriverManager.getConnection(R_URL, props(R_USER, R_PASS));
        closed.close();
        var dialect = new DatabasePorts.PostgresDialect();
        var error = assertThrows(DatabasePorts.CapabilityUnavailableException.class, () -> dialect.claim(closed, "hh_job", "w", 1));
        assertEquals("DATABASE_UNREACHABLE", error.code);
    }
}