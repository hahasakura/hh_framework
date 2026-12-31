package hh.credentials.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.credentials.application.Credentials.AccessDecision;
import hh.credentials.application.Credentials.AuthOutcome;
import hh.credentials.application.Credentials.Caller;
import hh.credentials.application.Credentials.CredentialPolicy;
import hh.credentials.application.Credentials.CredentialView;
import hh.credentials.application.Credentials.CredentialsException;
import hh.credentials.application.Credentials.ErrorCode;
import hh.credentials.application.Credentials.IssuedGrant;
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
import java.util.HexFormat;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** H03 真实 PostgreSQL 集成测试：首次设密、单次重置资格、改密、过期/强制更新、共享失败锁定与脱敏审计。 */
class CredentialsIntegrationTest {
    private static final String ROOT = env("HH_H03_ROOT", ".");
    private static final String M_URL = env("HH_H03_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H03_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H03_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H03_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H03_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H03_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/credentials/src/main/resources/db/migration/iam");
    private static final String P = "P";
    private static final String Q = "Q";
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String PW1 = "Initial-Passw0rd!2026";
    private static final String PW2 = "Changed-Passw0rd!2026";
    private static final String PW3 = "Reset-Passw0rd!2026";
    private static final String PW4 = "Second-Reset-Passw0rd!26";
    private static final String WRONG = "Wrong-Passw0rd!2026";
    private static final Duration TTL = Duration.ofMinutes(10);
    private static final CredentialPolicy POLICY8 = new CredentialPolicy(12, 128, 8, Duration.ofDays(30),
            Duration.ofMinutes(15), Duration.ofMinutes(15), 5, Duration.ofMinutes(15));
    private static final Caller ADMIN_P = Caller.of("admin-p", P, "credential:admin");
    private static final Caller ADMIN_Q = Caller.of("admin-q", Q, "credential:admin");
    private static final Caller SELF_U1 = Caller.of("u1", P, "credential:self");
    private static final Caller SELF_U2 = Caller.of("u2", P, "credential:self");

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

    private static Instant at(long minutes, long seconds) {
        return T0.plus(Duration.ofMinutes(minutes)).plusSeconds(seconds);
    }

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "h03_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        CredentialMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static Credentials creds(String schema) {
        return Credentials.of(R_URL, R_USER, R_PASS, schema, POLICY8);
    }

    private static CredentialsException expectError(ErrorCode code, Runnable action) {
        CredentialsException error = assertThrows(CredentialsException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static CredentialsException expectCall(ErrorCode code, java.util.concurrent.Callable<?> action) {
        CredentialsException error = assertThrows(CredentialsException.class, action::call);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static Caller admin(String pool) {
        return P.equals(pool) ? ADMIN_P : ADMIN_Q;
    }

    /** 通过真实首次设密流程建立凭据。 */
    private static CredentialView establish(Credentials c, String pool, String principal, String password, Instant now) {
        IssuedGrant grant = c.issueInitialGrant(pool, principal, admin(pool), TTL, now);
        return c.completeInitial(pool, principal, grant.token(), password, now);
    }

    private static List<String> queryColumn(String schema, String sql, String column) throws Exception {
        Properties props = new Properties();
        props.setProperty("user", R_USER);
        props.setProperty("password", R_PASS);
        List<String> values = new ArrayList<>();
        try (Connection c = DriverManager.getConnection(R_URL, props);
             PreparedStatement q = c.prepareStatement(sql.replace("{s}", "\"" + schema + "\""));
             ResultSet rs = q.executeQuery()) {
            while (rs.next()) {
                values.add(rs.getString(column));
            }
        }
        return values;
    }

    private static String sha256Hex(String text) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void ac01InitialGrantBindsPoolPrincipalPurposeAndSingleUse() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            IssuedGrant grant = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, T0);
            assertEquals("INITIAL_SET", grant.purpose());
            assertEquals(at(10), grant.expiresAt());
            assertNotNull(grant.token());
            assertTrue(grant.token().length() >= 42);
            // 跨池或跨主体使用：无效且零写
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeInitial(Q, "u1", grant.token(), PW1, at(1)));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeInitial(P, "u2", grant.token(), PW1, at(1)));
            assertEquals(0, c.countRows("credential"));
            CredentialView created = c.completeInitial(P, "u1", grant.token(), PW1, at(1));
            assertEquals("ACTIVE", created.state());
            assertEquals(1, created.version());
            assertFalse(created.mustChange());
            assertEquals("2B:8", created.params());
            assertEquals(at(1).plus(Duration.ofDays(30)), created.expiresAt());
            // 重复提交同一资格：不得生效、凭据保持首次设密结果
            expectError(ErrorCode.GRANT_CONSUMED, () -> c.completeInitial(P, "u1", grant.token(), PW2, at(2)));
            assertEquals(1, c.getCredential(P, "u1").version());
            assertTrue(c.authenticate(P, "u1", PW1, at(2)).authenticated());
            assertFalse(c.authenticate(P, "u1", PW2, at(2)).authenticated());
            expectError(ErrorCode.ALREADY_ESTABLISHED, () -> c.issueInitialGrant(P, "u1", ADMIN_P, TTL, at(2)));
            List<String> audit = c.auditRows(P, "u1");
            assertEquals(2, audit.size());
            assertTrue(audit.get(0).startsWith("GRANT_INITIAL_ISSUED|admin-p|- to -|purpose=INITIAL_SET;expiresAt=2026-12-31T00:10:00Z"));
            assertTrue(audit.get(1).startsWith("CREDENTIAL_CREATED|grant:"));
            assertTrue(audit.get(1).endsWith(" to 1|purpose=INITIAL_SET"));
            assertEquals(List.of("CREDENTIAL_ESTABLISHED|1|purpose=INITIAL_SET"), c.outboxRows(P, "u1"));
            // 资格表只保存摘要且状态为已消费
            List<String> hashes = queryColumn(schema, "SELECT token_hash FROM {s}.reset_grant", "token_hash");
            assertEquals(1, hashes.size());
            assertNotEquals(grant.token(), hashes.get(0));
            assertEquals(sha256Hex(grant.token()), hashes.get(0));
            assertEquals(List.of("CONSUMED"), queryColumn(schema, "SELECT state FROM {s}.reset_grant", "state"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ExpiredAndCrossPurposeInitialGrantRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            IssuedGrant g1 = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, T0);
            expectError(ErrorCode.GRANT_EXPIRED, () -> c.completeInitial(P, "u1", g1.token(), PW1, at(10)));
            assertEquals(0, c.countRows("credential"));
            assertEquals(List.of("ISSUED"), queryColumn(schema, "SELECT state FROM {s}.reset_grant", "state"));
            // 重新签发会撤销旧资格，旧资格不可再使用
            IssuedGrant g2 = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, at(11));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeInitial(P, "u1", g1.token(), PW1, at(12)));
            assertEquals(0, c.countRows("credential"));
            c.completeInitial(P, "u1", g2.token(), PW1, at(12));
            // 串用：管理员重置资格不能用于首次设密，首次资格不能用于重置
            establish(c, P, "u2", PW1, at(12));
            IssuedGrant reset = c.issueResetGrant(P, "u2", ADMIN_P, TTL, at(13));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeInitial(P, "u3", reset.token(), PW1, at(14)));
            assertEquals(0, c.countRows("credential") - 2);
            IssuedGrant initial = c.issueInitialGrant(P, "u4", ADMIN_P, TTL, at(13));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeReset(P, "u4", initial.token(), PW1, at(14)));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeReset(P, "u2", initial.token(), PW2, at(14)));
            assertEquals(0, c.countRows("credential") - 2);
            // 跨池资格串用：Q 池重置资格不能用于 P 池
            establish(c, Q, "u5", PW1, at(12));
            IssuedGrant resetQ = c.issueResetGrant(Q, "u5", ADMIN_Q, TTL, at(13));
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeReset(P, "u5", resetQ.token(), PW2, at(14)));
            assertEquals("RESET_REQUIRED", c.getCredential(Q, "u5").state());
            // 非法 TTL 与越权签发
            expectError(ErrorCode.INVALID_INPUT, () -> c.issueInitialGrant(P, "u6", ADMIN_P, Duration.ofMinutes(16), at(14)));
            expectError(ErrorCode.INVALID_INPUT, () -> c.issueInitialGrant(P, "u6", ADMIN_P, Duration.ZERO, at(14)));
            expectError(ErrorCode.UNAUTHORIZED, () -> c.issueInitialGrant(P, "u6", ADMIN_Q, TTL, at(14)));
            expectError(ErrorCode.UNAUTHORIZED, () -> c.issueInitialGrant(P, "u6", SELF_U1, TTL, at(14)));
            assertEquals(3, c.countRows("credential"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01PasswordChangeUpdatesVersionAndInvalidatesOldPassword() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            establish(c, P, "u1", PW1, T0);
            // 当前密码错误：拒绝且失败计数已提交
            expectError(ErrorCode.AUTHENTICATION_FAILED, () -> c.changePassword(P, "u1", WRONG, PW2, SELF_U1, at(1)));
            assertEquals(1, c.getCredential(P, "u1").failedCount());
            assertEquals(1, c.getCredential(P, "u1").version());
            expectError(ErrorCode.PASSWORD_REUSE, () -> c.changePassword(P, "u1", PW1, PW1, SELF_U1, at(2)));
            CredentialView changed = c.changePassword(P, "u1", PW1, PW2, SELF_U1, at(2));
            assertEquals(2, changed.version());
            assertEquals("ACTIVE", changed.state());
            assertEquals(0, changed.failedCount());
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW1, at(3)));
            assertTrue(c.authenticate(P, "u1", PW2, at(3)).authenticated());
            // 管理员发起重置：旧密码立即失效，凭据进入 RESET_REQUIRED 且版本提升
            IssuedGrant reset = c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(3));
            assertEquals("RESET_REQUIRED", c.getCredential(P, "u1").state());
            assertEquals(3, c.getCredential(P, "u1").version());
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW2, at(4)));
            assertEquals(new AccessDecision(false, "RESET_REQUIRED"), c.checkAccess(P, "u1", at(4)));
            CredentialView resetDone = c.completeReset(P, "u1", reset.token(), PW3, at(4));
            assertEquals("ACTIVE", resetDone.state());
            assertEquals(4, resetDone.version());
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW2, at(5)));
            assertTrue(c.authenticate(P, "u1", PW3, at(5)).authenticated());
            // 已消费资格重复提交：不得生效
            expectError(ErrorCode.GRANT_CONSUMED, () -> c.completeReset(P, "u1", reset.token(), PW1, at(5)));
            assertEquals(4, c.getCredential(P, "u1").version());
            assertTrue(c.authenticate(P, "u1", PW3, at(5)).authenticated());
            // 重置时不得复用当前密码；被拒后资格仍可用
            IssuedGrant reset2 = c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(5));
            expectError(ErrorCode.PASSWORD_REUSE, () -> c.completeReset(P, "u1", reset2.token(), PW3, at(6)));
            assertEquals("RESET_REQUIRED", c.getCredential(P, "u1").state());
            assertEquals(5, c.getCredential(P, "u1").version());
            CredentialView resetDone2 = c.completeReset(P, "u1", reset2.token(), PW2, at(6));
            assertEquals(6, resetDone2.version());
            assertTrue(c.authenticate(P, "u1", PW2, at(7)).authenticated());
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW3, at(7)));
            // 审计与撤销事实
            List<String> audit = c.auditRows(P, "u1");
            assertEquals(7, audit.size());
            assertEquals("PASSWORD_CHANGED|u1|1 to 2|self", audit.get(2));
            assertEquals("PASSWORD_RESET_ISSUED|admin-p|2 to 3|purpose=ADMIN_RESET;expiresAt=2026-12-31T00:13:00Z", audit.get(3));
            assertTrue(audit.get(4).startsWith("PASSWORD_RESET_COMPLETED|grant:") && audit.get(4).endsWith("|3 to 4|purpose=ADMIN_RESET"));
            assertEquals(List.of(
                    "CREDENTIAL_ESTABLISHED|1|purpose=INITIAL_SET",
                    "SESSION_REVOKE|2|reason=self-change",
                    "SESSION_REVOKE|3|reason=reset-issued",
                    "SESSION_REVOKE|4|reason=reset-completed",
                    "SESSION_REVOKE|5|reason=reset-issued",
                    "SESSION_REVOKE|6|reason=reset-completed"), c.outboxRows(P, "u1"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01PasswordPolicyAndWeakRejections() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            IssuedGrant grant = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, T0);
            for (String weak : List.of("TooShort1!", "password1234", "qwertyuiop12", "123456789012", "x".repeat(129),
                    "ValidPassw0rd!\u0007")) {
                expectError(ErrorCode.WEAK_PASSWORD, () -> c.completeInitial(P, "u1", grant.token(), weak, at(1)));
            }
            assertEquals(0, c.countRows("credential"));
            assertEquals(List.of("ISSUED"), queryColumn(schema, "SELECT state FROM {s}.reset_grant", "state"));
            CredentialView created = c.completeInitial(P, "u1", grant.token(), PW1, at(1));
            assertEquals(1, created.version());
            // 与主体/池同名的密码被拒
            IssuedGrant grantA = c.issueInitialGrant(P, "aliceprincipal", ADMIN_P, TTL, at(1));
            expectError(ErrorCode.WEAK_PASSWORD, () -> c.completeInitial(P, "aliceprincipal", grantA.token(), "AlicePrincipal", at(2)));
            // 本人改密策略与复用：零写
            expectError(ErrorCode.WEAK_PASSWORD, () -> c.changePassword(P, "u1", PW1, "short1", SELF_U1, at(2)));
            expectError(ErrorCode.PASSWORD_REUSE, () -> c.changePassword(P, "u1", PW1, PW1, SELF_U1, at(2)));
            assertEquals(1, c.getCredential(P, "u1").version());
            assertTrue(c.authenticate(P, "u1", PW1, at(2)).authenticated());
            assertEquals(1, c.countRows("credential"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02CrossReplicaFailuresAccumulateAndLock() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials replicaA = creds(schema);
            Credentials replicaB = creds(schema);
            establish(replicaA, P, "u1", PW1, T0);
            for (int i = 1; i <= 5; i++) {
                Credentials replica = i % 2 == 1 ? replicaA : replicaB;
                AuthOutcome outcome = replica.authenticate(P, "u1", WRONG, at(i));
                assertEquals(AuthOutcome.invalid(), outcome);
            }
            CredentialView locked = replicaB.getCredential(P, "u1");
            assertEquals(5, locked.failedCount());
            assertEquals(at(5).plus(Duration.ofMinutes(15)), locked.lockedUntil());
            // 锁定期间正确密码也不能绕过，且不延长锁定/不继续累计
            assertEquals(new AuthOutcome(false, "DENIED", "LOCKED"), replicaA.authenticate(P, "u1", PW1, at(6)));
            assertEquals(new AuthOutcome(false, "DENIED", "LOCKED"), replicaB.authenticate(P, "u1", PW1, at(6)));
            assertEquals(new AuthOutcome(false, "DENIED", "LOCKED"), replicaA.authenticate(P, "u1", WRONG, at(7)));
            assertEquals(5, replicaB.getCredential(P, "u1").failedCount());
            assertEquals(at(20), replicaB.getCredential(P, "u1").lockedUntil());
            assertEquals(new AuthOutcome(false, "DENIED", "LOCKED"), replicaA.authenticate(P, "u1", PW1, at(19, 59)));
            // 锁定到期后由数据库时间自动恢复，计数清零
            AuthOutcome recovered = replicaB.authenticate(P, "u1", PW1, at(20));
            assertTrue(recovered.authenticated());
            CredentialView cleared = replicaA.getCredential(P, "u1");
            assertEquals(0, cleared.failedCount());
            assertNull(cleared.lockedUntil());
            assertNull(cleared.windowStart());
            assertEquals(new AccessDecision(true, "ALLOWED"), replicaA.checkAccess(P, "u1", at(20)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02FailureWindowResetsAcrossTime() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            establish(c, P, "u1", PW1, T0);
            for (int i = 1; i <= 3; i++) {
                assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, at(i)));
            }
            assertEquals(3, c.getCredential(P, "u1").failedCount());
            assertNull(c.getCredential(P, "u1").lockedUntil());
            // 跨越失败窗口后重新计数：累计失败不触发锁定
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, at(16)));
            assertEquals(1, c.getCredential(P, "u1").failedCount());
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, at(17)));
            assertEquals(2, c.getCredential(P, "u1").failedCount());
            assertNull(c.getCredential(P, "u1").lockedUntil());
            // 正确密码成功登录清理失败窗口
            assertTrue(c.authenticate(P, "u1", PW1, at(18)).authenticated());
            assertEquals(0, c.getCredential(P, "u1").failedCount());
            assertNull(c.getCredential(P, "u1").windowStart());
            // 连续 5 次错误才触发限速锁定
            for (int i = 20; i < 25; i++) {
                assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, at(i)));
            }
            assertNotNull(c.getCredential(P, "u1").lockedUntil());
            assertEquals(new AuthOutcome(false, "DENIED", "LOCKED"), c.authenticate(P, "u1", PW1, at(25)));
            // 同名主体在另一池互不影响
            establish(c, Q, "u1", PW1, T0);
            assertTrue(c.authenticate(Q, "u1", PW1, at(25)).authenticated());
            assertEquals(0, c.getCredential(Q, "u1").failedCount());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02UnlockRequiresAuthorizationAndDisabledCannotBypass() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            establish(c, P, "u1", PW1, T0);
            for (int i = 1; i <= 5; i++) {
                c.authenticate(P, "u1", WRONG, at(i));
            }
            assertNotNull(c.getCredential(P, "u1").lockedUntil());
            int auditsBefore = c.countRows("credential_audit");
            // 解锁需授权管理员：本人、其他池管理员均被拒且零写
            expectError(ErrorCode.UNAUTHORIZED, () -> c.unlock(P, "u1", SELF_U1, at(6)));
            expectError(ErrorCode.UNAUTHORIZED, () -> c.unlock(P, "u1", ADMIN_Q, at(6)));
            assertEquals(5, c.getCredential(P, "u1").failedCount());
            assertNotNull(c.getCredential(P, "u1").lockedUntil());
            assertEquals(auditsBefore, c.countRows("credential_audit"));
            CredentialView unlocked = c.unlock(P, "u1", ADMIN_P, at(6));
            assertEquals(1, unlocked.version());
            assertEquals(0, unlocked.failedCount());
            assertNull(unlocked.lockedUntil());
            assertTrue(c.authenticate(P, "u1", PW1, at(6)).authenticated());
            assertEquals("CREDENTIAL_UNLOCKED|admin-p|1 to 1|failedCount=5", c.auditRows(P, "u1").get(c.auditRows(P, "u1").size() - 1));
            // 停用需授权；正确密码也不能绕过停用
            expectError(ErrorCode.UNAUTHORIZED, () -> c.disable(P, "u1", "x", SELF_U1, at(7)));
            expectError(ErrorCode.UNAUTHORIZED, () -> c.disable(P, "u1", "x", ADMIN_Q, at(7)));
            CredentialView disabled = c.disable(P, "u1", "offboarding", ADMIN_P, at(7));
            assertEquals("DISABLED", disabled.state());
            assertEquals(2, disabled.version());
            assertEquals(new AuthOutcome(false, "DENIED", "DISABLED"), c.authenticate(P, "u1", PW1, at(8)));
            assertEquals(new AuthOutcome(false, "DENIED", "DISABLED"), c.authenticate(P, "u1", WRONG, at(8)));
            assertEquals(new AccessDecision(false, "DISABLED"), c.checkAccess(P, "u1", at(8)));
            assertEquals("CREDENTIAL_DISABLED|admin-p|1 to 2|reason=offboarding", c.auditRows(P, "u1").get(c.auditRows(P, "u1").size() - 1));
            assertEquals("SESSION_REVOKE|2|reason=disabled", c.outboxRows(P, "u1").get(c.outboxRows(P, "u1").size() - 1));
            // 幂等停用不重复写
            CredentialView again = c.disable(P, "u1", "again", ADMIN_P, at(9));
            assertEquals(2, again.version());
            int grantsBefore = c.countRows("reset_grant");
            int auditsAfterDisable = c.countRows("credential_audit");
            expectError(ErrorCode.ACCOUNT_DISABLED, () -> c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(9)));
            expectError(ErrorCode.ACCOUNT_DISABLED, () -> c.changePassword(P, "u1", PW1, PW2, SELF_U1, at(9)));
            expectError(ErrorCode.ACCOUNT_DISABLED, () -> c.forceChange(P, "u1", "x", ADMIN_P, at(9)));
            assertEquals(grantsBefore, c.countRows("reset_grant"));
            assertEquals(auditsAfterDisable, c.countRows("credential_audit"));
            assertEquals(2, c.getCredential(P, "u1").version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02UnknownPrincipalResponseIndistinguishable() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            establish(c, P, "u1", PW1, T0);
            establish(c, Q, "uq", PW1, T0);
            int auditsBefore = c.countRows("credential_audit");
            AuthOutcome unknown = c.authenticate(P, "ghost-never-created", PW1, at(1));
            AuthOutcome wrong = c.authenticate(P, "u1", WRONG, at(1));
            AuthOutcome resetOld = null;
            c.issueResetGrant(Q, "uq", ADMIN_Q, TTL, at(2));
            resetOld = c.authenticate(Q, "uq", PW1, at(2));
            assertEquals(new AuthOutcome(false, "DENIED", "INVALID_CREDENTIALS"), unknown);
            // 未知主体、密码错误、重置中旧密码的响应完全一致
            assertEquals(unknown, wrong);
            assertEquals(unknown, resetOld);
            // 即使重复尝试未知主体：不创建任何记录、不改变审计/凭据计数
            for (int i = 0; i < 8; i++) {
                assertEquals(unknown, c.authenticate(P, "ghost-never-created", WRONG, at(3)));
                assertEquals(unknown, c.authenticate(Q, "ghost-never-created", PW1, at(3)));
            }
            assertEquals(2, c.countRows("credential"));
            assertEquals(0, c.auditRows(P, "ghost-never-created").size());
            assertEquals(new AccessDecision(false, "NOT_ESTABLISHED"), c.checkAccess(P, "ghost-never-created", at(3)));
            assertEquals(auditsBefore + 1, c.countRows("credential_audit"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03BeforeInitialAndAfterResetOnlyRestrictedFlow() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            // 首次设密前：普通访问被拒，只能凭首次资格进入设密流程
            assertEquals(new AccessDecision(false, "NOT_ESTABLISHED"), c.checkAccess(P, "u1", T0));
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW1, T0));
            IssuedGrant initial = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, T0);
            CredentialView created = c.completeInitial(P, "u1", initial.token(), PW1, at(1));
            assertEquals(new AccessDecision(true, "ALLOWED"), c.checkAccess(P, "u1", at(1)));
            assertTrue(c.authenticate(P, "u1", PW1, at(1)).authenticated());
            assertEquals(1, created.version());
            // 管理员发起重置：普通访问被拒，旧密码不可用，只能凭新资格完成重置
            IssuedGrant g1 = c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(1));
            assertEquals(new AccessDecision(false, "RESET_REQUIRED"), c.checkAccess(P, "u1", at(2)));
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", PW1, at(2)));
            expectError(ErrorCode.RESET_REQUIRED, () -> c.changePassword(P, "u1", PW1, PW2, SELF_U1, at(2)));
            IssuedGrant g2 = c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(2));
            assertEquals(3, c.getCredential(P, "u1").version());
            // 旧资格 g1 被新资格撤销，串用无效
            expectError(ErrorCode.GRANT_INVALID, () -> c.completeReset(P, "u1", g1.token(), PW2, at(3)));
            assertEquals("RESET_REQUIRED", c.getCredential(P, "u1").state());
            CredentialView done = c.completeReset(P, "u1", g2.token(), PW2, at(3));
            assertEquals(4, done.version());
            assertEquals("ACTIVE", done.state());
            assertEquals(new AccessDecision(true, "ALLOWED"), c.checkAccess(P, "u1", at(3)));
            assertTrue(c.authenticate(P, "u1", PW2, at(3)).authenticated());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ForcedChangeRestrictsBusinessAccessUntilSelfChange() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            establish(c, P, "u1", PW1, T0);
            expectError(ErrorCode.UNAUTHORIZED, () -> c.forceChange(P, "u1", "x", SELF_U1, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> c.forceChange(P, "u1", "x", ADMIN_Q, at(1)));
            assertEquals(1, c.getCredential(P, "u1").version());
            CredentialView forced = c.forceChange(P, "u1", "annual review", ADMIN_P, at(1));
            assertEquals(2, forced.version());
            assertTrue(forced.mustChange());
            assertEquals("PASSWORD_CHANGE_FORCED|admin-p|1 to 2|reason=annual review",
                    c.auditRows(P, "u1").get(c.auditRows(P, "u1").size() - 1));
            assertEquals("SESSION_REVOKE|2|reason=forced-change",
                    c.outboxRows(P, "u1").get(c.outboxRows(P, "u1").size() - 1));
            // 强制更新期间：普通业务访问被拒，正确密码也只能进入受限改密流程
            assertEquals(new AccessDecision(false, "MUST_CHANGE_PASSWORD"), c.checkAccess(P, "u1", at(2)));
            assertEquals(new AuthOutcome(false, "RESTRICTED", "MUST_CHANGE_PASSWORD"), c.authenticate(P, "u1", PW1, at(2)));
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, at(2)));
            CredentialView changed = c.changePassword(P, "u1", PW1, PW2, SELF_U1, at(3));
            assertEquals(3, changed.version());
            assertFalse(changed.mustChange());
            assertEquals(new AccessDecision(true, "ALLOWED"), c.checkAccess(P, "u1", at(3)));
            assertTrue(c.authenticate(P, "u1", PW2, at(3)).authenticated());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03ExpiredPasswordRestrictsUntilChangedOrReset() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            CredentialView created = establish(c, P, "u1", PW1, T0);
            assertEquals(at(0).plus(Duration.ofDays(30)), created.expiresAt());
            Instant expired = at(0).plus(Duration.ofDays(30));
            // 密码过期：普通业务访问被拒，正确密码仅返回受限原因，错误密码仍为通用拒绝
            assertEquals(new AccessDecision(false, "PASSWORD_EXPIRED"), c.checkAccess(P, "u1", expired));
            assertEquals(new AuthOutcome(false, "RESTRICTED", "PASSWORD_EXPIRED"), c.authenticate(P, "u1", PW1, expired));
            assertEquals(AuthOutcome.invalid(), c.authenticate(P, "u1", WRONG, expired.plusSeconds(10)));
            // 受限流程：凭当前密码本人改密即可恢复，旧密码失效
            Instant changedAt = expired.plus(Duration.ofMinutes(1));
            CredentialView changed = c.changePassword(P, "u1", PW1, PW2, SELF_U1, changedAt);
            assertEquals(2, changed.version());
            assertEquals(changedAt.plus(Duration.ofDays(30)), changed.expiresAt());
            assertFalse(c.authenticate(P, "u1", PW1, changedAt).authenticated());
            assertTrue(c.authenticate(P, "u1", PW2, changedAt).authenticated());
            assertEquals(new AccessDecision(true, "ALLOWED"), c.checkAccess(P, "u1", changedAt));
            // 再次过期后通过管理员重置资格恢复
            Instant expiredAgain = changedAt.plus(Duration.ofDays(30));
            assertEquals(new AuthOutcome(false, "RESTRICTED", "PASSWORD_EXPIRED"), c.authenticate(P, "u1", PW2, expiredAgain));
            assertEquals(new AccessDecision(false, "PASSWORD_EXPIRED"), c.checkAccess(P, "u1", expiredAgain));
            IssuedGrant reset = c.issueResetGrant(P, "u1", ADMIN_P, TTL, expiredAgain);
            CredentialView done = c.completeReset(P, "u1", reset.token(), PW3, expiredAgain.plusSeconds(30));
            assertEquals(4, done.version());
            assertTrue(c.authenticate(P, "u1", PW3, expiredAgain.plusSeconds(30)).authenticated());
            assertEquals(new AccessDecision(true, "ALLOWED"), c.checkAccess(P, "u1", expiredAgain.plusSeconds(30)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03AuditOutboxAndStorageContainNoCredentials() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials c = creds(schema);
            List<String> secrets = new ArrayList<>(List.of(PW1, PW2, PW3, PW4, WRONG));
            IssuedGrant initial = c.issueInitialGrant(P, "u1", ADMIN_P, TTL, T0);
            secrets.add(initial.token());
            c.completeInitial(P, "u1", initial.token(), PW1, at(1));
            c.changePassword(P, "u1", PW1, PW2, SELF_U1, at(2));
            IssuedGrant reset = c.issueResetGrant(P, "u1", ADMIN_P, TTL, at(3));
            secrets.add(reset.token());
            c.completeReset(P, "u1", reset.token(), PW3, at(4));
            c.forceChange(P, "u1", "review", ADMIN_P, at(5));
            c.changePassword(P, "u1", PW3, PW4, SELF_U1, at(6));
            for (int i = 7; i <= 11; i++) {
                c.authenticate(P, "u1", WRONG, at(i));
            }
            c.unlock(P, "u1", ADMIN_P, at(12));
            c.disable(P, "u1", "offboarding", ADMIN_P, at(13));
            List<String> audit = c.auditRows(P, "u1");
            List<String> outbox = c.outboxRows(P, "u1");
            List<String> auditText = new ArrayList<>();
            auditText.addAll(audit);
            auditText.addAll(queryColumn(schema, "SELECT action || '|' || actor || '|' || detail AS row FROM {s}.credential_audit", "row"));
            auditText.addAll(outbox);
            auditText.addAll(queryColumn(schema, "SELECT event_type || '|' || detail AS row FROM {s}.credential_outbox", "row"));
            // 审计与发件箱中不含任何明文密码或原始资格令牌
            for (String row : auditText) {
                for (String secret : secrets) {
                    assertFalse(row.contains(secret), "credential material leaked in audit/outbox");
                }
                assertFalse(row.contains("$2b$"));
            }
            assertEquals(List.of(
                    "GRANT_INITIAL_ISSUED",
                    "CREDENTIAL_CREATED",
                    "PASSWORD_CHANGED",
                    "PASSWORD_RESET_ISSUED",
                    "PASSWORD_RESET_COMPLETED",
                    "PASSWORD_CHANGE_FORCED",
                    "PASSWORD_CHANGED",
                    "CREDENTIAL_UNLOCKED",
                    "CREDENTIAL_DISABLED"), audit.stream().map(s -> s.split("\\|")[0]).toList());
            assertEquals(List.of(
                    "CREDENTIAL_ESTABLISHED|1|purpose=INITIAL_SET",
                    "SESSION_REVOKE|2|reason=self-change",
                    "SESSION_REVOKE|3|reason=reset-issued",
                    "SESSION_REVOKE|4|reason=reset-completed",
                    "SESSION_REVOKE|5|reason=forced-change",
                    "SESSION_REVOKE|6|reason=self-change",
                    "SESSION_REVOKE|7|reason=disabled"), outbox);
            // 数据库存储：密码仅 bcrypt 哈希，资格仅 SHA-256 摘要
            List<String> hashes = queryColumn(schema, "SELECT password_hash FROM {s}.credential", "password_hash");
            assertEquals(1, hashes.size());
            assertTrue(hashes.get(0).startsWith("$2b$08$"));
            assertEquals(60, hashes.get(0).length());
            for (String secret : secrets) {
                assertFalse(hashes.get(0).contains(secret));
            }
            List<String> params = queryColumn(schema, "SELECT params FROM {s}.credential", "params");
            assertEquals(List.of("2B:8"), params);
            List<String> tokenHashes = queryColumn(schema, "SELECT token_hash FROM {s}.reset_grant ORDER BY created_at", "token_hash");
            assertEquals(2, tokenHashes.size());
            assertEquals(sha256Hex(initial.token()), tokenHashes.get(0));
            assertEquals(sha256Hex(reset.token()), tokenHashes.get(1));
            for (String secret : secrets) {
                for (String hash : tokenHashes) {
                    assertNotEquals(secret, hash);
                }
            }
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03TransparentHashUpgradeKeepsVersion() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Credentials oldPolicy = Credentials.of(R_URL, R_USER, R_PASS, schema, POLICY8);
            establish(oldPolicy, P, "u1", PW1, T0);
            assertEquals(List.of("2B:8"), queryColumn(schema, "SELECT params FROM {s}.credential", "params"));
            assertTrue(queryColumn(schema, "SELECT password_hash FROM {s}.credential", "password_hash").get(0).startsWith("$2b$08$"));
            CredentialPolicy upgraded = new CredentialPolicy(12, 128, 10, Duration.ofDays(30),
                    Duration.ofMinutes(15), Duration.ofMinutes(15), 5, Duration.ofMinutes(15));
            Credentials newPolicy = Credentials.of(R_URL, R_USER, R_PASS, schema, upgraded);
            assertEquals(AuthOutcome.invalid(), newPolicy.authenticate(P, "u1", WRONG, at(1)));
            assertTrue(newPolicy.authenticate(P, "u1", PW1, at(1)).authenticated());
            // 登录成功后透明升级到新参数，不提升凭据版本、不产生审计/撤销事件
            assertEquals(List.of("2B:10"), queryColumn(schema, "SELECT params FROM {s}.credential", "params"));
            assertTrue(queryColumn(schema, "SELECT password_hash FROM {s}.credential", "password_hash").get(0).startsWith("$2b$10$"));
            assertEquals(1, newPolicy.getCredential(P, "u1").version());
            assertEquals(2, newPolicy.auditRows(P, "u1").size());
            assertEquals(1, newPolicy.outboxRows(P, "u1").size());
            // 新哈希仍可用原密码验证，旧策略实例也能验证
            CredentialPolicy sameUpgrade = new CredentialPolicy(12, 128, 10, Duration.ofDays(30),
                    Duration.ofMinutes(15), Duration.ofMinutes(15), 5, Duration.ofMinutes(15));
            assertTrue(oldPolicy.authenticate(P, "u1", PW1, at(2)).authenticated());
            assertEquals("2B:10", oldPolicy.getCredential(P, "u1").params());
        } finally {
            dropSchema(schema);
        }
    }
}
