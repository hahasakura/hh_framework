package hh.sso.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.sso.application.Sso.AuditDeliveryPort;
import hh.sso.application.Sso.DeliveryReport;
import hh.sso.application.Sso.ErrorCode;
import hh.sso.application.Sso.SessionGrant;
import hh.sso.application.Sso.SessionPolicy;
import hh.sso.application.Sso.SessionView;
import hh.sso.application.Sso.SsoException;
import hh.sso.application.Sso.Verification;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

/** H05 真实 PostgreSQL 集成测试：全局 SSO 会话复用、到期、撤权、凭据代次、重启与脱敏审计投递。 */
class SsoIntegrationTest {
    private static final String ROOT = env("HH_H05_ROOT", ".");
    private static final String M_URL = env("HH_H05_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H05_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H05_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H05_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H05_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H05_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/sso/src/main/resources/db/migration/iam");
    private static final String P = "P";
    private static final String Q = "Q";
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final SessionPolicy POLICY = new SessionPolicy(Duration.ofMinutes(30), Duration.ofHours(8), 1);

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

    private static Instant at(long minutes) {
        return T0.plus(Duration.ofMinutes(minutes));
    }

    /** 账号状态与凭据代次的可控桩：模拟 H02/H03 公开端口。 */
    static final class StubDirectory implements Sso.AccountStatePort, Sso.CredentialVersionPort {
        final Map<String, String> accounts = new ConcurrentHashMap<>();
        final Map<String, Long> versions = new ConcurrentHashMap<>();
        final Set<String> accountErrors = ConcurrentHashMap.newKeySet();
        final Set<String> versionErrors = ConcurrentHashMap.newKeySet();

        static String key(String pool, String principal) {
            return pool + "/" + principal;
        }

        StubDirectory active(String pool, String principal, long version) {
            accounts.put(key(pool, principal), "ACTIVE");
            versions.put(key(pool, principal), version);
            return this;
        }

        @Override
        public String state(String poolId, String principalId) {
            if (accountErrors.contains(key(poolId, principalId))) {
                throw new IllegalStateException("account port down");
            }
            return accounts.get(key(poolId, principalId));
        }

        @Override
        public Long version(String poolId, String principalId) {
            if (versionErrors.contains(key(poolId, principalId))) {
                throw new IllegalStateException("credential port down");
            }
            return versions.get(key(poolId, principalId));
        }

        void setAccount(String pool, String principal, String state) {
            accounts.put(key(pool, principal), state);
        }

        void removeAccount(String pool, String principal) {
            accounts.remove(key(pool, principal));
        }

        void setVersion(String pool, String principal, long version) {
            versions.put(key(pool, principal), version);
        }

        void removeVersion(String pool, String principal) {
            versions.remove(key(pool, principal));
        }
    }

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "h05_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        SsoMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static Sso sso(String schema, StubDirectory stub, SessionPolicy policy) {
        return Sso.of(R_URL, R_USER, R_PASS, schema, policy, stub, stub);
    }

    private static SsoException expectError(ErrorCode code, Runnable action) {
        SsoException error = assertThrows(SsoException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static String sha256Hex(String text) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static List<String> queryRows(String schema, String sql) throws Exception {
        Properties props = new Properties();
        props.setProperty("user", R_USER);
        props.setProperty("password", R_PASS);
        List<String> values = new ArrayList<>();
        try (Connection c = DriverManager.getConnection(R_URL, props);
             PreparedStatement q = c.prepareStatement(sql.replace("{s}", "\"" + schema + "\""));
             ResultSet rs = q.executeQuery()) {
            while (rs.next()) {
                values.add(rs.getString(1));
            }
        }
        return values;
    }

    @Test
    void ac01SamePoolReuseAndDeviceDigestStored() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 3).active(P, "u2", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant g1 = sso.authenticate(P, "u1", 1, "Chrome/Windows 11", T0);
            assertFalse(g1.reused());
            assertEquals(1, g1.strength());
            assertEquals(T0, g1.authTime());
            assertEquals(at(30), g1.idleExpiresAt());
            assertEquals(at(480), g1.absoluteExpiresAt());
            assertTrue(g1.sessionId().startsWith("ssn_"));
            assertTrue(g1.sessionSecret().length() >= 42);
            assertEquals(1, sso.countRows("sso_session"));
            // 数据库只保存会话密钥哈希与设备摘要，不含原始密钥或原始设备标识
            assertEquals(List.of(sha256Hex(g1.sessionSecret())),
                    queryRows(schema, "SELECT sid_hash FROM {s}.sso_session"));
            assertEquals(List.of(sha256Hex("Chrome/Windows 11")),
                    queryRows(schema, "SELECT device_digest FROM {s}.sso_session"));
            // 同池同主体同设备按策略复用：会话标识不变、密钥轮换、认证时间与绝对期限保留、空闲期限滑动
            SessionGrant g2 = sso.authenticate(P, "u1", 1, "Chrome/Windows 11", at(5));
            assertTrue(g2.reused());
            assertEquals(g1.sessionId(), g2.sessionId());
            assertNotEquals(g1.sessionSecret(), g2.sessionSecret());
            assertEquals(T0, g2.authTime());
            assertEquals(at(35), g2.idleExpiresAt());
            assertEquals(at(480), g2.absoluteExpiresAt());
            assertEquals(1, sso.countRows("sso_session"));
            // 旧密钥在轮换后立即不可用，新密钥可核验并滑动空闲期限
            assertEquals(new Verification(false, "UNKNOWN", null, 0), sso.verifySession(P, g1.sessionSecret(), at(5)));
            assertEquals(new Verification(true, "ALLOWED", g1.sessionId(), 3), sso.verifySession(P, g2.sessionSecret(), at(5)));
            SessionView slid = sso.getSession(g1.sessionId());
            assertEquals(at(35), slid.idleExpiresAt());
            assertTrue(sso.verifySession(P, g2.sessionSecret(), at(6)).allowed());
            assertEquals(at(36), sso.getSession(g1.sessionId()).idleExpiresAt());
            // 不同设备不复用，不同主体同一设备标签也不复用
            SessionGrant g3 = sso.authenticate(P, "u1", 1, "Firefox/Windows", at(7));
            assertFalse(g3.reused());
            assertNotEquals(g1.sessionId(), g3.sessionId());
            SessionGrant g4 = sso.authenticate(P, "u2", 1, "Chrome/Windows 11", at(7));
            assertFalse(g4.reused());
            assertNotEquals(g1.sessionId(), g4.sessionId());
            assertEquals(3, sso.countRows("sso_session"));
            List<String> audit = sso.auditRows(P);
            assertTrue(audit.get(0).startsWith("AUTH_SUCCESS|SUCCESS|NEW|"));
            assertTrue(audit.get(1).startsWith("AUTH_REUSED|SUCCESS|REUSE|"));
            assertTrue(audit.get(2).startsWith("SESSION_REJECTED|REJECTED|UNKNOWN|"));
            assertEquals(sso.countRows("auth_audit"), sso.countRows("auth_audit_outbox"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01CrossPoolAndInsufficientStrengthNotReused() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1).active(Q, "u1", 1).active(P, "u3", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant pGrant = sso.authenticate(P, "u1", 1, "dev-a", T0);
            SessionGrant qGrant = sso.authenticate(Q, "u1", 1, "dev-a", T0);
            assertFalse(qGrant.reused());
            assertNotEquals(pGrant.sessionId(), qGrant.sessionId());
            assertEquals(2, sso.countRows("sso_session"));
            assertTrue(sso.verifySession(P, pGrant.sessionSecret(), at(1)).allowed());
            assertTrue(sso.verifySession(Q, qGrant.sessionSecret(), at(1)).allowed());
            // 跨池会话不可用：用本池口令核验另一池的会话一律拒绝
            assertEquals(new Verification(false, "CROSS_POOL", pGrant.sessionId(), 1),
                    sso.verifySession(Q, pGrant.sessionSecret(), at(1)));
            assertEquals(new Verification(false, "CROSS_POOL", qGrant.sessionId(), 1),
                    sso.verifySession(P, qGrant.sessionSecret(), at(1)));
            // 强度不足不复用：低强度会话存在时，高强度认证建立新会话
            SessionGrant low = sso.authenticate(P, "u1", 1, "dev-step", T0);
            SessionGrant high = sso.authenticate(P, "u1", 2, "dev-step", T0);
            assertFalse(high.reused());
            assertNotEquals(low.sessionId(), high.sessionId());
            assertEquals(2, high.strength());
            // 已有更强会话时，低强度认证复用强会话并保留其强度
            SessionGrant reused = sso.authenticate(P, "u1", 1, "dev-step", at(1));
            assertTrue(reused.reused());
            assertEquals(high.sessionId(), reused.sessionId());
            assertEquals(2, reused.strength());
            assertEquals(new Verification(false, "UNKNOWN", null, 0), sso.verifySession(P, high.sessionSecret(), at(1)));
            assertTrue(sso.verifySession(P, reused.sessionSecret(), at(1)).allowed());
            // 策略要求最低强度 2 时，强度 1 认证被拒且不建会话
            Sso strict = sso(schema, stub, new SessionPolicy(Duration.ofMinutes(30), Duration.ofHours(8), 2));
            int before = sso.countRows("sso_session");
            expectError(ErrorCode.STRENGTH_INSUFFICIENT, () -> strict.authenticate(P, "u3", 1, "dev-weak", at(1)));
            assertEquals(before, strict.countRows("sso_session"));
            assertTrue(sso.auditRows(P).stream().anyMatch(r -> r.startsWith("AUTH_DENIED|DENIED|STRENGTH_INSUFFICIENT|")));
            SessionGrant strong = strict.authenticate(P, "u3", 2, "dev-strong", at(2));
            assertFalse(strong.reused());
            assertEquals(2, strong.strength());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01IdleAndAbsoluteExpiryInvalidAcrossReplicas() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso replicaA = sso(schema, stub, POLICY);
            Sso replicaB = sso(schema, stub, POLICY);
            // 空闲到期：一个副本判定过期后，另一副本同样拒绝
            SessionGrant idle = replicaA.authenticate(P, "u1", 1, "dev-idle", T0);
            assertEquals(new Verification(false, "IDLE_EXPIRED", idle.sessionId(), 1),
                    replicaB.verifySession(P, idle.sessionSecret(), at(30)));
            assertEquals("EXPIRED", replicaA.getSession(idle.sessionId()).state());
            assertEquals(new Verification(false, "EXPIRED", idle.sessionId(), 1),
                    replicaA.verifySession(P, idle.sessionSecret(), at(31)));
            // 滑动空闲：持续访问使空闲期限延后，但不会超过绝对期限
            SessionGrant sliding = replicaA.authenticate(P, "u1", 1, "dev-slide", at(60));
            assertEquals(at(90), sliding.idleExpiresAt());
            assertEquals(at(540), sliding.absoluteExpiresAt());
            assertTrue(replicaB.verifySession(P, sliding.sessionSecret(), at(80)).allowed());
            assertEquals(at(110), replicaA.getSession(sliding.sessionId()).idleExpiresAt());
            for (long minute = 100; minute <= 520; minute += 20) {
                assertTrue(replicaB.verifySession(P, sliding.sessionSecret(), at(minute)).allowed(), "at " + minute);
            }
            assertEquals(at(540), replicaB.getSession(sliding.sessionId()).idleExpiresAt());
            assertTrue(replicaA.verifySession(P, sliding.sessionSecret(), at(539)).allowed());
            // 绝对到期：即使不断活跃，到绝对期限即跨副本失效
            assertEquals(new Verification(false, "ABSOLUTE_EXPIRED", sliding.sessionId(), 1),
                    replicaB.verifySession(P, sliding.sessionSecret(), at(540)));
            assertEquals("EXPIRED", replicaA.getSession(sliding.sessionId()).state());
            assertEquals(new Verification(false, "EXPIRED", sliding.sessionId(), 1),
                    replicaA.verifySession(P, sliding.sessionSecret(), at(541)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01RevokedOrStaleSessionsNotReused() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant first = sso.authenticate(P, "u1", 1, "dev-r", T0);
            SessionView revoked = sso.revokeSession(P, first.sessionSecret(), "LOGOUT", at(1));
            assertEquals("REVOKED", revoked.state());
            assertEquals("LOGOUT", revoked.revokeReason());
            assertEquals(new Verification(false, "REVOKED", first.sessionId(), 1),
                    sso.verifySession(P, first.sessionSecret(), at(1)));
            // 已撤销会话不复用：同设备重新认证建立新会话
            SessionGrant second = sso.authenticate(P, "u1", 1, "dev-r", at(2));
            assertFalse(second.reused());
            assertNotEquals(first.sessionId(), second.sessionId());
            assertEquals(2, sso.countRows("sso_session"));
            assertEquals("REVOKED", sso.getSession(first.sessionId()).state());
            // 凭据代次变化：旧会话在复用扫描中被撤销，不复用
            stub.setVersion(P, "u1", 2L);
            SessionGrant third = sso.authenticate(P, "u1", 1, "dev-r", at(3));
            assertFalse(third.reused());
            assertNotEquals(second.sessionId(), third.sessionId());
            SessionView stale = sso.getSession(second.sessionId());
            assertEquals("REVOKED", stale.state());
            assertEquals("CREDENTIAL_CHANGED", stale.revokeReason());
            assertEquals(new Verification(false, "REVOKED", second.sessionId(), 1),
                    sso.verifySession(P, second.sessionSecret(), at(3)));
            assertTrue(sso.verifySession(P, third.sessionSecret(), at(3)).allowed());
            assertTrue(sso.auditRows(P).stream().anyMatch(r -> r.startsWith("SESSION_REVOKED|REVOKED|CREDENTIAL_CHANGED|")
                    && r.endsWith("|trigger=credential-change")));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02CredentialChangeProactiveAndLazyRevocation() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 5);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "dev-a", T0);
            SessionGrant s2 = sso.authenticate(P, "u1", 1, "dev-b", T0);
            assertTrue(sso.verifySession(P, s1.sessionSecret(), at(1)).allowed());
            assertTrue(sso.verifySession(P, s2.sessionSecret(), at(1)).allowed());
            // 改密后凭据代次提升：惰性核验立即拒绝并撤销旧会话
            stub.setVersion(P, "u1", 6L);
            assertEquals(new Verification(false, "CREDENTIAL_STALE", s1.sessionId(), 5),
                    sso.verifySession(P, s1.sessionSecret(), at(2)));
            SessionView revoked = sso.getSession(s1.sessionId());
            assertEquals("REVOKED", revoked.state());
            assertEquals("CREDENTIAL_CHANGED", revoked.revokeReason());
            assertEquals(new Verification(false, "REVOKED", s1.sessionId(), 5),
                    sso.verifySession(P, s1.sessionSecret(), at(2)));
            assertEquals(new Verification(false, "CREDENTIAL_STALE", s2.sessionId(), 5),
                    sso.verifySession(P, s2.sessionSecret(), at(2)));
            SessionGrant s3 = sso.authenticate(P, "u1", 1, "dev-a", at(3));
            assertFalse(s3.reused());
            assertEquals(6, sso.getSession(s3.sessionId()).credentialVersion());
            assertTrue(sso.verifySession(P, s3.sessionSecret(), at(3)).allowed());
            // 主动批量撤销：又改密后调用 revokeByCredentialChange，一次撤销全部活动会话
            SessionGrant s4 = sso.authenticate(P, "u1", 2, "dev-c", at(4));
            stub.setVersion(P, "u1", 7L);
            int count = sso.revokeByCredentialChange(P, "u1", "CREDENTIAL_CHANGE", at(5));
            assertEquals(2, count);
            assertEquals("REVOKED", sso.getSession(s3.sessionId()).state());
            assertEquals("REVOKED", sso.getSession(s4.sessionId()).state());
            assertEquals(new Verification(false, "REVOKED", s3.sessionId(), 6),
                    sso.verifySession(P, s3.sessionSecret(), at(5)));
            assertEquals(0, sso.revokeByCredentialChange(P, "u1", "CREDENTIAL_CHANGE", at(5)));
            SessionGrant s5 = sso.authenticate(P, "u1", 1, "dev-a", at(6));
            assertTrue(sso.verifySession(P, s5.sessionSecret(), at(6)).allowed());
            assertEquals(7, sso.getSession(s5.sessionId()).credentialVersion());
            assertTrue(sso.auditRows(P).stream().anyMatch(r -> r.startsWith("SESSION_REVOKED|REVOKED|CREDENTIAL_CHANGED|")));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02AccountRevocationRejectsOldSessionsAcrossPools() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1).active(P, "u2", 1).active(P, "u3", 1)
                    .active(Q, "u1", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant p1 = sso.authenticate(P, "u1", 1, "dev-a", T0);
            SessionGrant q1 = sso.authenticate(Q, "u1", 1, "dev-a", T0);
            // 账号停用：旧会话被拒并撤销；重新认证被拒；其他池同名主体会话不受影响
            stub.setAccount(P, "u1", "DISABLED");
            assertEquals(new Verification(false, "ACCOUNT_DISABLED", p1.sessionId(), 1),
                    sso.verifySession(P, p1.sessionSecret(), at(1)));
            assertEquals("REVOKED", sso.getSession(p1.sessionId()).state());
            assertEquals("ACCOUNT_DISABLED", sso.getSession(p1.sessionId()).revokeReason());
            assertEquals(new Verification(false, "REVOKED", p1.sessionId(), 1),
                    sso.verifySession(P, p1.sessionSecret(), at(2)));
            expectError(ErrorCode.ACCOUNT_DISABLED, () -> sso.authenticate(P, "u1", 1, "dev-new", at(2)));
            assertTrue(sso.verifySession(Q, q1.sessionSecret(), at(2)).allowed());
            // 主动撤权：批量撤销该主体全部活动会话，重新认证后可用新会话
            SessionGrant s2 = sso.authenticate(P, "u2", 1, "dev-a", at(1));
            SessionGrant s3 = sso.authenticate(P, "u2", 1, "dev-b", at(1));
            assertEquals(2, sso.revokeByAccount(P, "u2", "PERMISSION_REVOKED", at(2)));
            assertEquals(new Verification(false, "REVOKED", s2.sessionId(), 1),
                    sso.verifySession(P, s2.sessionSecret(), at(3)));
            assertEquals(new Verification(false, "REVOKED", s3.sessionId(), 1),
                    sso.verifySession(P, s3.sessionSecret(), at(3)));
            SessionGrant s4 = sso.authenticate(P, "u2", 1, "dev-a", at(3));
            assertTrue(sso.verifySession(P, s4.sessionSecret(), at(3)).allowed());
            // 账号关闭：旧会话被拒并撤销，重新认证被拒
            SessionGrant s5 = sso.authenticate(P, "u3", 1, "dev-a", at(1));
            stub.setAccount(P, "u3", "CLOSED");
            assertEquals(new Verification(false, "ACCOUNT_CLOSED", s5.sessionId(), 1),
                    sso.verifySession(P, s5.sessionSecret(), at(3)));
            assertEquals("REVOKED", sso.getSession(s5.sessionId()).state());
            expectError(ErrorCode.ACCOUNT_CLOSED, () -> sso.authenticate(P, "u3", 1, "dev-new", at(4)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02RestartDoesNotResurrectAndRevokedStaysDenied() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso beforeRestart = sso(schema, stub, POLICY);
            SessionGrant active = beforeRestart.authenticate(P, "u1", 1, "dev-1", T0);
            SessionGrant loggedOut = beforeRestart.authenticate(P, "u1", 1, "dev-2", T0);
            beforeRestart.revokeSession(P, loggedOut.sessionSecret(), "LOGOUT", at(1));
            SessionGrant idle = beforeRestart.authenticate(P, "u1", 1, "dev-3", T0);
            // 模拟重启：全新实例不携带任何内存状态，全部以 PostgreSQL 权威为准
            Sso afterRestart = sso(schema, stub, POLICY);
            assertTrue(afterRestart.verifySession(P, active.sessionSecret(), at(5)).allowed());
            assertEquals(new Verification(false, "REVOKED", loggedOut.sessionId(), 1),
                    afterRestart.verifySession(P, loggedOut.sessionSecret(), at(5)));
            assertEquals("REVOKED", afterRestart.getSession(loggedOut.sessionId()).state());
            assertEquals(new Verification(false, "IDLE_EXPIRED", idle.sessionId(), 1),
                    afterRestart.verifySession(P, idle.sessionSecret(), at(31)));
            // 重启后撤销的活动会话，旧实例同样立即看到失效，不复活
            afterRestart.revokeSession(P, active.sessionSecret(), "LOGOUT", at(6));
            assertEquals(new Verification(false, "REVOKED", active.sessionId(), 1),
                    beforeRestart.verifySession(P, active.sessionSecret(), at(6)));
            assertEquals("REVOKED", beforeRestart.getSession(active.sessionId()).state());
            assertEquals(at(6), beforeRestart.getSession(active.sessionId()).revokedAt());
            // 未知会话密钥不放行
            assertEquals(new Verification(false, "UNKNOWN", null, 0),
                    beforeRestart.verifySession(P, "never-issued-session-secret", at(7)));
            assertEquals(new Verification(false, "UNKNOWN", null, 0),
                    afterRestart.verifySession(P, "never-issued-session-secret", at(7)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02UnknownStateFailsClosedWithoutStateChange() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1).active(P, "u2", 1).active(P, "u3", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "dev-1", T0);
            SessionGrant s2 = sso.authenticate(P, "u2", 1, "dev-2", T0);
            SessionGrant s3 = sso.authenticate(P, "u3", 1, "dev-3", T0);
            long v1Before = sso.getSession(s1.sessionId()).version();
            // 凭据端口未知：拒绝但不改变会话状态；恢复后会话仍可用
            stub.removeVersion(P, "u1");
            assertEquals(new Verification(false, "STATE_UNKNOWN", s1.sessionId(), 1),
                    sso.verifySession(P, s1.sessionSecret(), at(1)));
            assertEquals("ACTIVE", sso.getSession(s1.sessionId()).state());
            assertEquals(v1Before, sso.getSession(s1.sessionId()).version());
            assertEquals(new Verification(false, "STATE_UNKNOWN", s1.sessionId(), 1),
                    sso.verifySession(P, s1.sessionSecret(), at(2)));
            stub.setVersion(P, "u1", 1L);
            assertTrue(sso.verifySession(P, s1.sessionSecret(), at(3)).allowed());
            // 凭据端口异常与账号端口异常：失败关闭，状态不变
            long v2Before = sso.getSession(s2.sessionId()).version();
            stub.versionErrors.add(StubDirectory.key(P, "u2"));
            assertEquals(new Verification(false, "STATE_UNKNOWN", s2.sessionId(), 1),
                    sso.verifySession(P, s2.sessionSecret(), at(1)));
            stub.versionErrors.clear();
            stub.accountErrors.add(StubDirectory.key(P, "u2"));
            assertEquals(new Verification(false, "STATE_UNKNOWN", s2.sessionId(), 1),
                    sso.verifySession(P, s2.sessionSecret(), at(2)));
            stub.accountErrors.clear();
            assertEquals("ACTIVE", sso.getSession(s2.sessionId()).state());
            assertEquals(v2Before, sso.getSession(s2.sessionId()).version());
            assertTrue(sso.verifySession(P, s2.sessionSecret(), at(3)).allowed());
            // 账号状态缺失：拒绝不放行、不改变状态；恢复后可用
            stub.removeAccount(P, "u3");
            assertEquals(new Verification(false, "STATE_UNKNOWN", s3.sessionId(), 1),
                    sso.verifySession(P, s3.sessionSecret(), at(1)));
            assertEquals("ACTIVE", sso.getSession(s3.sessionId()).state());
            stub.setAccount(P, "u3", "ACTIVE");
            assertTrue(sso.verifySession(P, s3.sessionSecret(), at(3)).allowed());
            // 认证时状态未知：拒绝且不新建会话
            int sessionsBefore = sso.countRows("sso_session");
            stub.versionErrors.add(StubDirectory.key(P, "u2"));
            expectError(ErrorCode.STATE_UNKNOWN, () -> sso.authenticate(P, "u2", 1, "dev-new", at(4)));
            stub.versionErrors.clear();
            stub.accountErrors.add(StubDirectory.key(P, "u2"));
            expectError(ErrorCode.STATE_UNKNOWN, () -> sso.authenticate(P, "u2", 1, "dev-new", at(4)));
            stub.accountErrors.clear();
            assertEquals(sessionsBefore, sso.countRows("sso_session"));
            List<String> audit = sso.auditRows(P);
            assertTrue(audit.stream().anyMatch(r -> r.startsWith("SESSION_REJECTED|REJECTED|STATE_UNKNOWN|")));
            assertTrue(audit.stream().anyMatch(r -> r.startsWith("AUTH_DENIED|DENIED|STATE_UNKNOWN|")));
            assertEquals(sso.countRows("auth_audit"), sso.countRows("auth_audit_outbox"));
        } finally {
            dropSchema(schema);
        }
    }

    /** 可注入失败的投递桩：记录成功投递的事件顺序与次数。 */
    static final class FlakyPort implements AuditDeliveryPort {
        final Map<String, Integer> remainingFailures = new ConcurrentHashMap<>();
        final List<String> deliveredOrder = Collections.synchronizedList(new ArrayList<>());
        final Map<String, Integer> counts = new ConcurrentHashMap<>();

        @Override
        public void deliver(String eventId, String payload) {
            Integer remaining = remainingFailures.get(eventId);
            if (remaining != null && remaining > 0) {
                remainingFailures.put(eventId, remaining - 1);
                throw new IllegalStateException("consumer unavailable");
            }
            deliveredOrder.add(eventId);
            counts.merge(eventId, 1, Integer::sum);
        }
    }

    @Test
    void ac03AuditFailureRetriesWithoutDuplicates() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "dev-a", T0);
            sso.revokeSession(P, s1.sessionSecret(), "LOGOUT", at(1));
            String failureEvent = sso.auditFailure(P, "alice@example.com", "INVALID_CREDENTIALS", at(2));
            assertTrue(failureEvent.startsWith("evt_"));
            List<String> outbox = sso.outboxRows(P);
            assertEquals(3, outbox.size());
            String evt1 = outbox.get(0).split("\\|")[0];
            String evt2 = outbox.get(1).split("\\|")[0];
            String evt3 = outbox.get(2).split("\\|")[0];
            assertEquals(failureEvent, evt3);
            assertTrue(outbox.get(0).contains("|0|no|"));
            FlakyPort port = new FlakyPort();
            port.remainingFailures.put(evt2, 2);
            // 第一次：evt2 失败保留待投，evt1/evt3 成功
            DeliveryReport r1 = sso.deliverPending(port, 10, at(3));
            assertEquals(new DeliveryReport(3, 2, 1), r1);
            assertEquals(1, port.counts.get(evt1));
            assertEquals(1, port.counts.get(evt3));
            assertNull(port.counts.get(evt2));
            List<String> afterFirst = sso.outboxRows(P);
            assertTrue(afterFirst.get(1).contains("|1|no|"));
            assertTrue(afterFirst.get(0).contains("|1|yes|"));
            // 第二次：只重试失败事件，已投递事件不重复发送
            DeliveryReport r2 = sso.deliverPending(port, 10, at(4));
            assertEquals(new DeliveryReport(1, 0, 1), r2);
            assertEquals(1, port.counts.get(evt1));
            assertEquals(1, port.counts.get(evt3));
            assertTrue(sso.outboxRows(P).get(1).contains("|2|no|"));
            // 第三次：补送成功，事件只投递一次
            DeliveryReport r3 = sso.deliverPending(port, 10, at(5));
            assertEquals(new DeliveryReport(1, 1, 0), r3);
            assertEquals(1, port.counts.get(evt2));
            assertTrue(sso.outboxRows(P).get(1).contains("|3|yes|"));
            // 全部已投递后没有可补送事件
            assertEquals(new DeliveryReport(0, 0, 0), sso.deliverPending(port, 10, at(6)));
            assertEquals(3, port.deliveredOrder.size());
            assertEquals(Set.of(evt1, evt2, evt3), Set.copyOf(port.deliveredOrder));
            // 新事件仍可正常投递
            String late = sso.auditFailure(P, "bob@example.com", "INVALID_CREDENTIALS", at(7));
            assertEquals(new DeliveryReport(1, 1, 0), sso.deliverPending(port, 10, at(8)));
            assertEquals(1, port.counts.get(late));
            // 非法参数
            expectError(ErrorCode.INVALID_INPUT, () -> sso.deliverPending(null, 10, at(9)));
            expectError(ErrorCode.INVALID_INPUT, () -> sso.deliverPending(port, 0, at(9)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03AuditFailureMaskedIdentifierAndNoSecretsStored() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1).active(P, "u2", 2);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "Chrome/Windows 11", T0);
            SessionGrant s2 = sso.authenticate(P, "u2", 2, "Mobile Safari", T0);
            sso.revokeSession(P, s1.sessionSecret(), "LOGOUT", at(1));
            assertTrue(sso.verifySession(P, s2.sessionSecret(), at(2)).allowed());
            sso.auditFailure(P, "alice@example.com", "INVALID_CREDENTIALS", at(3));
            sso.auditFailure(P, "13800138000", "ACCOUNT_LOCKED", at(4));
            sso.auditFailure(P, "bob.smith@corp.example", "INVALID_CREDENTIALS", at(5));
            assertEquals(new Verification(false, "UNKNOWN", null, 0),
                    sso.verifySession(P, "raw-secret-guess", at(6)));
            List<String> audit = sso.auditRows(P);
            assertTrue(audit.stream().anyMatch(r -> r.startsWith("AUTH_FAILURE|DENIED|INVALID_CREDENTIALS|")
                    && r.contains("|a***@e***|")));
            assertTrue(audit.stream().anyMatch(r -> r.startsWith("AUTH_FAILURE|DENIED|ACCOUNT_LOCKED|")
                    && r.contains("|1***|")));
            assertTrue(audit.stream().anyMatch(r -> r.startsWith("AUTH_FAILURE|DENIED|INVALID_CREDENTIALS|")
                    && r.contains("|b***@c***|")));
            List<String> secrets = List.of("alice@example.com", "bob.smith@corp.example", "13800138000",
                    "SuperSecret-Passw0rd!2026", "OtpCode-482913", "raw-secret-guess",
                    s1.sessionSecret(), s2.sessionSecret(), "Chrome/Windows 11", "Mobile Safari");
            // 审计、发件箱与会话表所有文本列均不包含原始登录标识、密码、令牌、验证码或原始设备标识
            List<String> stored = new ArrayList<>();
            stored.addAll(queryRows(schema, "SELECT event_type || '|' || result || '|' || reason || '|' || "
                    + "subject_digest || '|' || coalesce(identifier_masked, '-') || '|' || coalesce(session_id, '-') || '|' || "
                    + "coalesce(device_digest, '-') || '|' || detail AS row FROM {s}.auth_audit"));
            stored.addAll(queryRows(schema, "SELECT payload AS row FROM {s}.auth_audit_outbox"));
            stored.addAll(queryRows(schema, "SELECT pool_id || '|' || principal_id || '|' || sid_hash || '|' || "
                    + "device_digest || '|' || state || '|' || coalesce(revoke_reason, '-') AS row FROM {s}.sso_session"));
            List<String> maskedColumns = queryRows(schema, "SELECT coalesce(identifier_masked, '-') AS row FROM {s}.auth_audit");
            assertEquals(stored.stream().filter(r -> r.contains("|a***@e***|")).count(),
                    maskedColumns.stream().filter("a***@e***"::equals).count());
            for (String row : stored) {
                assertNotNull(row);
                for (String secret : secrets) {
                    assertFalse(row.contains(secret), "secret material leaked: " + secret);
                }
            }
            // 发件箱载荷只含固定字段与原因码
            List<String> payloads = queryRows(schema, "SELECT payload AS row FROM {s}.auth_audit_outbox WHERE payload LIKE '%AUTH_FAILURE%'");
            assertEquals(3, payloads.size());
            for (String payload : payloads) {
                assertTrue(payload.startsWith("pool=P;type=AUTH_FAILURE;result=DENIED;reason="));
                assertTrue(payload.contains(";subject="));
            }
            // 失败审计写入主体摘要（32 位十六进制），不写完整标识
            List<String> digests = queryRows(schema, "SELECT subject_digest AS row FROM {s}.auth_audit WHERE event_type = 'AUTH_FAILURE'");
            assertEquals(3, digests.size());
            for (String digest : digests) {
                assertTrue(digest.matches("^[0-9a-f]{32}$"));
            }
            assertEquals(sso.countRows("auth_audit"), sso.countRows("auth_audit_outbox"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03IdempotentRevocationAndOutboxEventMapping() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "dev-1", T0);
            SessionGrant s2 = sso.authenticate(P, "u1", 1, "dev-2", T0);
            assertEquals(2, sso.countRows("auth_audit"));
            SessionView first = sso.revokeSession(P, s1.sessionSecret(), "LOGOUT", at(1));
            SessionView again = sso.revokeSession(P, s1.sessionSecret(), "LOGOUT", at(2));
            assertEquals("REVOKED", first.state());
            assertEquals(at(1), first.revokedAt());
            assertEquals(at(1), again.revokedAt());
            assertEquals(3, sso.countRows("auth_audit"));
            assertEquals(3, sso.countRows("auth_audit_outbox"));
            // 未知密钥、跨池密钥、非法原因码：拒绝且不写审计、不改变状态
            expectError(ErrorCode.NOT_FOUND, () -> sso.revokeSession(P, "unknown-secret", "LOGOUT", at(2)));
            expectError(ErrorCode.NOT_FOUND, () -> sso.revokeSession(Q, s2.sessionSecret(), "LOGOUT", at(2)));
            expectError(ErrorCode.INVALID_INPUT, () -> sso.revokeSession(P, s2.sessionSecret(), "contains spaces!", at(2)));
            assertEquals(3, sso.countRows("auth_audit"));
            assertEquals("ACTIVE", sso.getSession(s2.sessionId()).state());
            // 主动撤销幂等：第二次返回 0 且不新增事件
            assertEquals(1, sso.revokeByCredentialChange(P, "u1", "CREDENTIAL_CHANGE", at(3)));
            assertEquals(4, sso.countRows("auth_audit"));
            assertEquals(0, sso.revokeByCredentialChange(P, "u1", "CREDENTIAL_CHANGE", at(4)));
            assertEquals(0, sso.revokeByAccount(P, "u1", "PERMISSION_REVOKED", at(4)));
            assertEquals(4, sso.countRows("auth_audit"));
            // 每个审计事件与发件箱一一对应
            List<String> missing = queryRows(schema, "SELECT a.event_id AS row FROM {s}.auth_audit a "
                    + "LEFT JOIN {s}.auth_audit_outbox o ON a.event_id = o.event_id WHERE o.event_id IS NULL");
            assertTrue(missing.isEmpty());
            List<String> orphan = queryRows(schema, "SELECT o.event_id AS row FROM {s}.auth_audit_outbox o "
                    + "LEFT JOIN {s}.auth_audit a ON a.event_id = o.event_id WHERE a.event_id IS NULL");
            assertTrue(orphan.isEmpty());
            List<String> payloads = queryRows(schema, "SELECT payload AS row FROM {s}.auth_audit_outbox");
            assertEquals(4, payloads.size());
            assertTrue(payloads.stream().anyMatch(p -> p.contains("type=SESSION_REVOKED;result=REVOKED;reason=LOGOUT;")
                    && p.contains("session=" + s1.sessionId())));
            assertTrue(payloads.stream().anyMatch(p -> p.contains("type=SESSION_REVOKED;result=REVOKED;reason=CREDENTIAL_CHANGE;")));
            assertTrue(payloads.stream().anyMatch(p -> p.contains("type=AUTH_SUCCESS;result=SUCCESS;reason=NEW;")));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ConcurrentDeliveryClaimsEachEventOnce() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            StubDirectory stub = new StubDirectory().active(P, "u1", 1);
            Sso sso = sso(schema, stub, POLICY);
            SessionGrant s1 = sso.authenticate(P, "u1", 1, "dev-1", T0);
            sso.revokeSession(P, s1.sessionSecret(), "LOGOUT", at(1));
            sso.auditFailure(P, "alice@example.com", "INVALID_CREDENTIALS", at(2));
            sso.auditFailure(P, "bob@example.com", "INVALID_CREDENTIALS", at(3));
            assertEquals(4, sso.countRows("auth_audit_outbox"));
            AuditDeliveryPort slowPort = (eventId, payload) -> {
                try {
                    Thread.sleep(20);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
                synchronized (sso) {
                    delivered.add(eventId);
                }
            };
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                List<Future<DeliveryReport>> futures = List.of(
                        pool.submit(() -> {
                            start.await();
                            return sso.deliverPending(slowPort, 2, at(4));
                        }),
                        pool.submit(() -> {
                            start.await();
                            return sso.deliverPending(slowPort, 2, at(4));
                        }));
                start.countDown();
                int attempted = 0;
                int deliveredCount = 0;
                int failed = 0;
                for (Future<DeliveryReport> future : futures) {
                    DeliveryReport report = future.get(20, TimeUnit.SECONDS);
                    attempted += report.attempted();
                    deliveredCount += report.delivered();
                    failed += report.failed();
                }
                assertEquals(4, attempted);
                assertEquals(4, deliveredCount);
                assertEquals(0, failed);
            } finally {
                pool.shutdownNow();
            }
            assertEquals(4, delivered.size());
            assertEquals(4, Set.copyOf(delivered).size());
            assertEquals(0, sso.deliverPending((eventId, payload) -> { }, 10, at(5)).attempted());
            List<String> pending = queryRows(schema, "SELECT event_id AS row FROM {s}.auth_audit_outbox WHERE delivered_at IS NULL");
            assertTrue(pending.isEmpty());
        } finally {
            dropSchema(schema);
        }
    }

    /** 并发投递桩共享的已投递记录。 */
    private final List<String> delivered = Collections.synchronizedList(new ArrayList<>());
}
