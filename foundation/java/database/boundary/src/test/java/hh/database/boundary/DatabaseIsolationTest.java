package hh.database.boundary;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * F12 真实 PostgreSQL 隔离验证：每个用例创建两个独立 owner 角色与两个独立 runtime 角色，
 * 分属 schema A/B，验证越权读写/DDL/跨域外键/共享事务被数据库拒绝，
 * 并验证调用方回滚不会撤销另一上下文的已提交事实与待处理发件箱。
 * 连接参数来自 check.py 注入的 HH_F12_ADMIN_* 环境变量，口令不写入日志或证据。
 */
class DatabaseIsolationTest {
    private static final String URL = env("HH_F12_ADMIN_JDBC_URL");
    private static final String ADMIN_USER = env("HH_F12_ADMIN_USER");
    private static final String ADMIN_PASSWORD = env("HH_F12_ADMIN_PASSWORD");
    private static final String DENIED_STATE = "42501";

    private Fixture fixture;

    private static String env(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static String randomHex(int length) {
        return UUID.randomUUID().toString().replace("-", "").substring(0, length);
    }

    private static Connection connect(String user, String password) throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(URL, props);
    }

    /** 断言数据库拒绝访问：SQLState 必须是 42501（insufficient_privilege）。 */
    private static SQLException expectDenied(Executable action, String label) {
        SQLException error = assertThrows(SQLException.class, action, label);
        assertEquals(DENIED_STATE, error.getSQLState(),
                label + ": sqlstate=" + error.getSQLState() + " message=" + error.getMessage());
        return error;
    }

    /** 隔离证据断言：两个上下文必须使用不同账号，共用账号不能充当隔离证据。 */
    static final class IsolationAssertion {
        private IsolationAssertion() {}

        static void requireDistinctAccounts(String accountA, String accountB) {
            if (accountA == null || accountB == null || accountA.isBlank() || accountB.isBlank()
                    || accountA.equalsIgnoreCase(accountB)) {
                throw new IllegalArgumentException("SHARED_ACCOUNT_NOT_EVIDENCE");
            }
        }
    }

    /** 双角色双 schema 夹具：owner_a/owner_b 各自拥有 schema 并建表，runtime_a/runtime_b 只获本域权限。 */
    private static final class Fixture implements AutoCloseable {
        final String schemaA;
        final String schemaB;
        final String ownerA;
        final String ownerB;
        final String runtimeA;
        final String runtimeB;
        final Map<String, String> passwords = new HashMap<>();

        Fixture() throws SQLException {
            String prefix = "f12_" + randomHex(8);
            schemaA = prefix + "_a";
            schemaB = prefix + "_b";
            ownerA = prefix + "_oa";
            ownerB = prefix + "_ob";
            runtimeA = prefix + "_ra";
            runtimeB = prefix + "_rb";
            for (String role : List.of(ownerA, ownerB, runtimeA, runtimeB)) {
                passwords.put(role, randomHex(24));
            }
            try (Connection admin = connect(ADMIN_USER, ADMIN_PASSWORD); Statement st = admin.createStatement()) {
                for (String role : List.of(ownerA, ownerB, runtimeA, runtimeB)) {
                    st.execute("CREATE ROLE " + role + " LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD '"
                            + passwords.get(role) + "'");
                }
                st.execute("CREATE SCHEMA " + schemaA + " AUTHORIZATION " + ownerA);
                st.execute("CREATE SCHEMA " + schemaB + " AUTHORIZATION " + ownerB);
            }
            try (Connection owner = connect(ownerA, passwords.get(ownerA)); Statement st = owner.createStatement()) {
                st.execute("CREATE TABLE " + schemaA + ".f12_fact (id varchar(64) PRIMARY KEY, "
                        + "value varchar(200) NOT NULL, version bigint NOT NULL)");
                st.execute("CREATE TABLE " + schemaA + ".f12_outbox (event_id varchar(64) PRIMARY KEY, "
                        + "payload varchar(200) NOT NULL, published_at timestamptz)");
                st.execute("GRANT USAGE ON SCHEMA " + schemaA + " TO " + runtimeA);
                st.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schemaA + " TO " + runtimeA);
            }
            try (Connection owner = connect(ownerB, passwords.get(ownerB)); Statement st = owner.createStatement()) {
                st.execute("CREATE TABLE " + schemaB + ".f12_fact (id varchar(64) PRIMARY KEY, "
                        + "value varchar(200) NOT NULL, version bigint NOT NULL)");
                st.execute("CREATE TABLE " + schemaB + ".f12_parent (id int PRIMARY KEY)");
                st.execute("GRANT USAGE ON SCHEMA " + schemaB + " TO " + runtimeB);
                st.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schemaB + " TO " + runtimeB);
            }
        }

        String password(String role) {
            return passwords.get(role);
        }

        @Override
        public void close() {
            try (Connection admin = connect(ADMIN_USER, ADMIN_PASSWORD); Statement st = admin.createStatement()) {
                st.execute("DROP SCHEMA IF EXISTS " + schemaA + " CASCADE");
                st.execute("DROP SCHEMA IF EXISTS " + schemaB + " CASCADE");
                for (String role : List.of(ownerA, ownerB, runtimeA, runtimeB)) {
                    st.execute("DROP ROLE IF EXISTS " + role);
                }
            } catch (SQLException ignored) {
                // 清理失败不掩盖主断言
            }
        }
    }

    @BeforeEach
    void setUp() throws SQLException {
        fixture = new Fixture();
    }

    @AfterEach
    void tearDown() {
        if (fixture != null) {
            fixture.close();
        }
    }

    private static void insertFact(Connection connection, String schema, String id, String value) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "INSERT INTO " + schema + ".f12_fact(id, value, version) VALUES (?, ?, 0)")) {
            ps.setString(1, id);
            ps.setString(2, value);
            ps.executeUpdate();
        }
    }

    private static int count(Connection connection, String sql, String parameter) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(sql)) {
            ps.setString(1, parameter);
            try (ResultSet rs = ps.executeQuery()) {
                assertTrue(rs.next());
                return rs.getInt(1);
            }
        }
    }

    @Test
    void ac02OwnSchemaReadWriteAllowed() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            insertFact(a, fixture.schemaA, "own-1", "v1");
            assertEquals(1, count(a, "SELECT count(*) FROM " + fixture.schemaA + ".f12_fact WHERE id = ?", "own-1"));
            try (PreparedStatement ps = a.prepareStatement(
                    "UPDATE " + fixture.schemaA + ".f12_fact SET value = ?, version = version + 1 WHERE id = ?")) {
                ps.setString(1, "v2");
                ps.setString(2, "own-1");
                assertEquals(1, ps.executeUpdate());
            }
        }
    }

    @Test
    void ac02CrossSchemaReadDenied() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            expectDenied(() -> {
                try (Statement st = a.createStatement();
                     ResultSet rs = st.executeQuery("SELECT count(*) FROM " + fixture.schemaB + ".f12_fact")) {
                    rs.next();
                }
            }, "runtime_a 读取 schema B 私有表");
        }
    }

    @Test
    void ac02CrossSchemaWriteDenied() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            expectDenied(() -> {
                try (Statement st = a.createStatement()) {
                    st.executeUpdate("INSERT INTO " + fixture.schemaB + ".f12_fact(id, value, version) "
                            + "VALUES ('x-1', 'v', 0)");
                }
            }, "runtime_a 越权 INSERT schema B");
            expectDenied(() -> {
                try (Statement st = a.createStatement()) {
                    st.executeUpdate("UPDATE " + fixture.schemaB + ".f12_fact SET value = 'v2' WHERE id = 'x-1'");
                }
            }, "runtime_a 越权 UPDATE schema B");
            expectDenied(() -> {
                try (Statement st = a.createStatement()) {
                    st.executeUpdate("DELETE FROM " + fixture.schemaB + ".f12_fact WHERE id = 'x-1'");
                }
            }, "runtime_a 越权 DELETE schema B");
        }
    }

    @Test
    void ac02CrossDomainForeignKeyDenied() throws Exception {
        try (Connection ownerB = connect(fixture.ownerB, fixture.password(fixture.ownerB))) {
            // 正例：同域外键允许创建
            try (Statement st = ownerB.createStatement()) {
                st.execute("CREATE TABLE " + fixture.schemaB + ".f12_child_ok (id int PRIMARY KEY, "
                        + "parent_id int REFERENCES " + fixture.schemaB + ".f12_parent(id))");
            }
            // 反例：跨域外键因缺少被引用表的 REFERENCES 权限被拒绝
            expectDenied(() -> {
                try (Statement st = ownerB.createStatement()) {
                    st.execute("CREATE TABLE " + fixture.schemaB + ".f12_child_bad (id int PRIMARY KEY, "
                            + "parent_id varchar(64) REFERENCES " + fixture.schemaA + ".f12_fact(id))");
                }
            }, "owner_b 跨域外键引用 schema A");
        }
    }

    @Test
    void ac02SharedTransactionCannotCrossDomains() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            a.setAutoCommit(false);
            insertFact(a, fixture.schemaA, "tx-cross-1", "v");
            expectDenied(() -> {
                try (Statement st = a.createStatement()) {
                    st.executeUpdate("INSERT INTO " + fixture.schemaB + ".f12_fact(id, value, version) "
                            + "VALUES ('tx-cross-2', 'v', 0)");
                }
            }, "单连接事务内跨域写 schema B");
            a.rollback();
            a.setAutoCommit(true);
            assertEquals(0, count(a,
                    "SELECT count(*) FROM " + fixture.schemaA + ".f12_fact WHERE id = ?", "tx-cross-1"));
        }
    }

    @Test
    void ac01CallerRollbackKeepsCommittedFactAndOutboxPending() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            a.setAutoCommit(false);
            insertFact(a, fixture.schemaA, "caller-1", "v1");
            try (PreparedStatement ps = a.prepareStatement(
                    "INSERT INTO " + fixture.schemaA + ".f12_outbox(event_id, payload, published_at) VALUES (?, ?, NULL)")) {
                ps.setString(1, "evt-1");
                ps.setString(2, "order-created");
                ps.executeUpdate();
            }
            a.commit();
            // 调用方上下文（schema B）开启事务后失败回滚，不得影响 A 已提交事实
            try (Connection b = connect(fixture.runtimeB, fixture.password(fixture.runtimeB))) {
                b.setAutoCommit(false);
                insertFact(b, fixture.schemaB, "caller-b-1", "v1");
                b.rollback();
            }
            a.setAutoCommit(true);
            assertEquals(1, count(a,
                    "SELECT count(*) FROM " + fixture.schemaA + ".f12_fact WHERE id = ?", "caller-1"));
            // 调用方自己的回滚只影响其本域行，需由 B 的身份读回确认
            try (Connection b = connect(fixture.runtimeB, fixture.password(fixture.runtimeB))) {
                assertEquals(0, count(b,
                        "SELECT count(*) FROM " + fixture.schemaB + ".f12_fact WHERE id = ?", "caller-b-1"));
            }
            // 待处理发件箱可按事件标识追踪且尚未发布
            try (PreparedStatement ps = a.prepareStatement(
                    "SELECT count(*) FROM " + fixture.schemaA + ".f12_outbox WHERE event_id = ? AND published_at IS NULL")) {
                ps.setString(1, "evt-1");
                try (ResultSet rs = ps.executeQuery()) {
                    assertTrue(rs.next());
                    assertEquals(1, rs.getInt(1));
                }
            }
        }
    }

    @Test
    void ac02SharedAccountNotIsolationEvidence() throws Exception {
        assertNotEquals(fixture.runtimeA, fixture.runtimeB);
        try (Connection admin = connect(ADMIN_USER, ADMIN_PASSWORD)) {
            // 两个运行角色互不拥有对方 schema 的 USAGE 与表权限
            try (PreparedStatement ps = admin.prepareStatement("select has_schema_privilege(?, ?, 'USAGE')")) {
                ps.setString(1, fixture.runtimeA);
                ps.setString(2, fixture.schemaB);
                try (ResultSet rs = ps.executeQuery()) {
                    assertTrue(rs.next());
                    assertFalse(rs.getBoolean(1));
                }
                ps.setString(1, fixture.runtimeB);
                ps.setString(2, fixture.schemaA);
                try (ResultSet rs = ps.executeQuery()) {
                    assertTrue(rs.next());
                    assertFalse(rs.getBoolean(1));
                }
            }
            try (PreparedStatement ps = admin.prepareStatement("select has_table_privilege(?, ?, 'SELECT')")) {
                ps.setString(1, fixture.runtimeA);
                ps.setString(2, fixture.schemaB + ".f12_fact");
                try (ResultSet rs = ps.executeQuery()) {
                    assertTrue(rs.next());
                    assertFalse(rs.getBoolean(1));
                }
            }
            // 运行角色不得具备超级用户、建库或建角色属性
            try (PreparedStatement ps = admin.prepareStatement(
                    "select rolsuper, rolcreatedb, rolcreaterole from pg_roles where rolname = ?")) {
                for (String role : List.of(fixture.runtimeA, fixture.runtimeB)) {
                    ps.setString(1, role);
                    try (ResultSet rs = ps.executeQuery()) {
                        assertTrue(rs.next(), role);
                        assertFalse(rs.getBoolean("rolsuper"), role);
                        assertFalse(rs.getBoolean("rolcreatedb"), role);
                        assertFalse(rs.getBoolean("rolcreaterole"), role);
                    }
                }
            }
        }
        // 共用账号配置必须被隔离断言拒绝，不能充当隔离证据
        IllegalArgumentException shared = assertThrows(IllegalArgumentException.class,
                () -> IsolationAssertion.requireDistinctAccounts(fixture.runtimeA, fixture.runtimeA));
        assertEquals("SHARED_ACCOUNT_NOT_EVIDENCE", shared.getMessage());
        IsolationAssertion.requireDistinctAccounts(fixture.runtimeA, fixture.runtimeB);
    }

    @Test
    void ac03RuntimeDdlDenied() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            expectDenied(() -> {
                try (Statement st = a.createStatement()) {
                    st.execute("CREATE TABLE " + fixture.schemaA + ".f12_tmp (id int)");
                }
            }, "运行角色在自有 schema 建表");
        }
    }

    @Test
    void v3b01PrivateTableDirectReadDenied() throws Exception {
        try (Connection a = connect(fixture.runtimeA, fixture.password(fixture.runtimeA))) {
            expectDenied(() -> {
                try (Statement st = a.createStatement();
                     ResultSet rs = st.executeQuery("SELECT count(*) FROM " + fixture.schemaB + ".f12_fact")) {
                    assertNotNull(rs);
                    rs.next();
                }
            }, "V3-B01 runtime_a 直接读 schema B 私有表");
        }
        try (Connection b = connect(fixture.runtimeB, fixture.password(fixture.runtimeB))) {
            expectDenied(() -> {
                try (Statement st = b.createStatement();
                     ResultSet rs = st.executeQuery("SELECT count(*) FROM " + fixture.schemaA + ".f12_fact")) {
                    assertNotNull(rs);
                    rs.next();
                }
            }, "V3-B01 runtime_b 直接读 schema A 私有表");
        }
    }
}
