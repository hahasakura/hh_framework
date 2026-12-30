package hh.events;

import static org.junit.jupiter.api.Assertions.*;

import hh.database.api.DatabasePorts;
import hh.database.api.MigrationSupport;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Instant;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

class EventsIntegrationTest {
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

    static String newSchema() throws SQLException {
        String schema = "f08_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try (Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
             Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION hh_migrator");
        }
        return schema;
    }

    static void setup(String schema) throws SQLException {
        MigrationSupport.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        try (Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
             Statement s = c.createStatement()) {
            s.execute("SET search_path TO " + schema);
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO hh_app");
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO hh_app");
        }
    }

    static Connection runtime(String schema) throws SQLException {
        Connection c = DriverManager.getConnection(R_URL, props(R_USER, R_PASS));
        try (Statement s = c.createStatement()) { s.execute("SET search_path TO " + schema); }
        return c;
    }

    static void drop(String schema) {
        try (Connection c = DriverManager.getConnection(M_URL, props(M_USER, M_PASS));
             Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (SQLException ignored) { }
    }

    static long count(Connection c, String sql) throws SQLException {
        try (Statement s = c.createStatement(); ResultSet rs = s.executeQuery(sql)) {
            rs.next();
            return rs.getLong(1);
        }
    }

    @Test
    void ac03CommitAndRollbackFactWithOutbox() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                try (Statement s = c.createStatement()) {
                    s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','k1','v',1)");
                }
                assertEquals(1, JdbcEvents.append(c, new EventEnvelope("ev-1", "t1", "fact.changed", "{\"v\":1}", 1, Instant.now())));
                c.commit();
            }
            try (Connection c = runtime(schema)) {
                assertEquals(1, count(c, "SELECT count(*) FROM hh_fact WHERE tenant_id='t1' AND business_key='k1'"));
                assertEquals(1, count(c, "SELECT count(*) FROM hh_outbox WHERE event_id='ev-1'"));
                c.setAutoCommit(false);
                try (Statement s = c.createStatement()) {
                    s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','k2','v',1)");
                }
                assertEquals(1, JdbcEvents.append(c, new EventEnvelope("ev-2", "t1", "fact.changed", "{}", 2, Instant.now())));
                c.rollback();
                assertEquals(0, count(c, "SELECT count(*) FROM hh_fact WHERE tenant_id='t1' AND business_key='k2'"));
                assertEquals(0, count(c, "SELECT count(*) FROM hh_outbox WHERE event_id='ev-2'"));
            }
        } finally { drop(schema); }
    }

    @Test
    void ac03PostCommitScanRecoveryDedupe() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                assertEquals(1, JdbcEvents.append(c, new EventEnvelope("ev-scan-1", "t1", "fact.created", "{\"k\":\"v\"}", 7, Instant.now())));
                c.commit();
            }
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                List<EventEnvelope> pending = JdbcEvents.claimPending(c, 10);
                assertEquals(1, pending.size());
                assertEquals("ev-scan-1", pending.get(0).eventId());
                c.commit();
                assertTrue(JdbcEvents.recoverByEventId(c, "ev-scan-1").isPresent());
                assertTrue(JdbcEvents.dedupe(c, "consumer-a", "ev-scan-1"));
                assertFalse(JdbcEvents.dedupe(c, "consumer-a", "ev-scan-1"));
                assertEquals(0, JdbcEvents.append(c, new EventEnvelope("ev-scan-1", "t1", "fact.created", "{}", 7, Instant.now())));
                assertEquals(1, JdbcEvents.markPublished(c, "ev-scan-1"));
                assertEquals(0, JdbcEvents.markPublished(c, "ev-scan-1"));
                assertTrue(JdbcEvents.recoverByEventId(c, "ev-scan-1").isPresent());
                c.commit();
            }
            try (Connection c = runtime(schema)) {
                assertTrue(JdbcEvents.claimPending(c, 10).isEmpty());
            }
        } finally { drop(schema); }
    }

    @Test
    void ac03TenantUniqueConstraint() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('tenant-a','same-key','a',1)");
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('tenant-b','same-key','b',1)");
                SQLException error = assertThrows(SQLException.class, () ->
                        s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('tenant-a','same-key','dup',1)"));
                assertEquals("23505", error.getSQLState());
                assertEquals(2, count(c, "SELECT count(*) FROM hh_fact WHERE business_key='same-key'"));
            }
        } finally { drop(schema); }
    }

    @Test
    void ac03FailureAfterInsertRollsBackFactAndOutbox() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                try (Statement s = c.createStatement()) {
                    s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','rollback','v',1)");
                }
                assertEquals(1, JdbcEvents.append(c, new EventEnvelope("ev-rollback", "t1", "fact.created", "{}", 1, Instant.now())));
                try (Statement s = c.createStatement()) {
                    assertThrows(SQLException.class, () -> s.execute(
                            "INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','rollback','v2',1)"));
                }
                c.rollback();
                assertEquals(0, count(c, "SELECT count(*) FROM hh_fact WHERE business_key='rollback'"));
                assertEquals(0, count(c, "SELECT count(*) FROM hh_outbox WHERE event_id='ev-rollback'"));
            }
        } finally { drop(schema); }
    }

    @Test
    void ac03CasWithOutboxReceipt() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            try (Connection c = runtime(schema); Statement s = c.createStatement()) {
                s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','cas-outbox','v0',1)");
            }
            var dialect = new DatabasePorts.PostgresDialect();
            DatabasePorts.MutationResult result;
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                result = dialect.conditionalUpdate(c, "hh_fact",
                        new DatabasePorts.MutationCommand("t1", "cas-outbox", 1, "ev-cas-outbox", 5), "v1");
                assertEquals(1, result.affected());
                assertNotNull(result.receipt());
                assertEquals("t1", result.receipt().tenantId());
                assertEquals("ev-cas-outbox", result.receipt().eventId());
                assertEquals(5, result.receipt().seq());
                assertEquals(2, result.receipt().version());
                assertEquals(1, JdbcEvents.append(c, new EventEnvelope(result.receipt().eventId(),
                        result.receipt().tenantId(), "fact.changed", "{\"version\":2}", result.receipt().seq(), Instant.now())));
                c.commit();
            }
            try (Connection c = runtime(schema)) {
                c.setAutoCommit(false);
                var stale = dialect.conditionalUpdate(c, "hh_fact",
                        new DatabasePorts.MutationCommand("t1", "cas-outbox", 1, "ev-stale", 6), "v-stale");
                assertEquals(0, stale.affected());
                assertNull(stale.receipt());
                c.commit();
                assertEquals(1, count(c, "SELECT count(*) FROM hh_outbox WHERE event_id='ev-cas-outbox'"));
                assertEquals(0, count(c, "SELECT count(*) FROM hh_outbox WHERE event_id='ev-stale'"));
            }
            try (Connection c = runtime(schema)) {
                try (ResultSet rs = c.createStatement().executeQuery(
                        "SELECT version, value FROM hh_fact WHERE tenant_id='t1' AND business_key='cas-outbox'")) {
                    rs.next();
                    assertEquals(2, rs.getLong(1));
                    assertEquals("v1", rs.getString(2));
                }
            }
        } finally { drop(schema); }
    }

    @Test
    void ac03InTransactionRollbackHelper() throws Exception {
        String schema = newSchema();
        try {
            setup(schema);
            var ds = new DriverManagerDataSource(R_URL + "?currentSchema=" + schema, R_USER, R_PASS);
            assertThrows(IllegalStateException.class, () -> DatabasePorts.inTransaction(ds, connection -> {
                try (Statement s = connection.createStatement()) {
                    s.execute("INSERT INTO hh_fact(tenant_id,business_key,value,version) VALUES ('t1','tx-fail','v',1)");
                } catch (SQLException e) { throw new RuntimeException(e); }
                throw new IllegalStateException("simulated mid-transaction failure");
            }));
            try (Connection c = runtime(schema)) {
                assertEquals(0, count(c, "SELECT count(*) FROM hh_fact WHERE business_key='tx-fail'"));
            }
        } finally { drop(schema); }
    }
}