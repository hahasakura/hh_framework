package hh.factors.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.factors.application.Factors.BeginRequest;
import hh.factors.application.Factors.Challenge;
import hh.factors.application.Factors.ConfirmRequest;
import hh.factors.application.Factors.ErrorCode;
import hh.factors.application.Factors.FactorException;
import hh.factors.application.Factors.FactorProofPort;
import hh.factors.application.Factors.FactorView;
import hh.factors.application.Factors.InstallEligibilityPort;
import hh.factors.application.Factors.RecoveryHandoff;
import hh.factors.application.Factors.SessionRevokerPort;
import hh.factors.application.Factors.StrongAuth;
import hh.factors.application.Factors.StrongAuthPort;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

/** H08 真实 PostgreSQL 集成测试：挑战绑定/过期/重放/并发、失败窗口、首次引导资格、近期强认证、安全替换与独立核验转交。 */
class FactorsIntegrationTest {
    private static final String ROOT = env("HH_H08_ROOT", ".");
    private static final String M_URL = env("HH_H08_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H08_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H08_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H08_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H08_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H08_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/factors/src/main/resources/db/migration/factors");
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String POOL_A = "poolA";
    private static final String POOL_B = "poolB";
    private static final String U1 = "u1";
    private static final String U2 = "u2";
    private static final String NEW_PROOF = "new-factor-proof-value";
    private static final String EXISTING_PROOF = "existing-factor-proof-value";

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
        String schema = "h08_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        Factors.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static List<String> queryRows(String schema, String sql) throws Exception {
        Properties props = new Properties();
        props.setProperty("user", R_USER);
        props.setProperty("password", R_PASS);
        List<String> values = new ArrayList<>();
        try (Connection c = DriverManager.getConnection(R_URL, props);
             Statement st = c.createStatement();
             ResultSet rs = st.executeQuery(sql.replace("{s}", "\"" + schema + "\""))) {
            while (rs.next()) {
                values.add(rs.getString(1));
            }
        }
        return values;
    }

    private static String sha256Hex(String text) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
    }

    /** 测试环境桩集合：安装资格、近期强认证、因子证明/绑定、会话撤销与独立核验。 */
    static final class Env {
        final String schema;
        final java.util.Set<String> eligible = new java.util.HashSet<>(java.util.Set.of(POOL_A));
        final Map<String, StrongAuth> strong = new HashMap<>();
        final List<String> revocations = new ArrayList<>();
        final List<String> independentRequests = new ArrayList<>();
        final AtomicInteger bindSequence = new AtomicInteger();
        final AtomicInteger bindCalls = new AtomicInteger();
        boolean failRevoke;

        Env(String schema) {
            this.schema = schema;
        }

        Factors svc() {
            InstallEligibilityPort eligibility = eligible::contains;
            StrongAuthPort strongAuth = (poolId, subject, now) -> strong.get(poolId + "|" + subject);
            FactorProofPort proofs = new FactorProofPort() {
                @Override
                public boolean verify(String poolId, String subject, String factorType, String factorId, String proof, Instant now) {
                    if (!"TOTP".equals(factorType) && !"WEBAUTHN".equals(factorType)) {
                        return false;
                    }
                    return factorId == null ? NEW_PROOF.equals(proof) : EXISTING_PROOF.equals(proof);
                }

                @Override
                public String bind(String poolId, String subject, String factorType, String label) {
                    bindCalls.incrementAndGet();
                    return "fac-" + bindSequence.incrementAndGet();
                }
            };
            SessionRevokerPort revoker = (poolId, subject, reason) -> {
                if (failRevoke) {
                    throw new IllegalStateException("session store unavailable");
                }
                revocations.add(poolId + "|" + subject + "|" + reason);
            };
            return Factors.of(R_URL, R_USER, R_PASS, schema, eligibility, strongAuth, proofs, revoker, (poolId, subject, now) -> {
                independentRequests.add(poolId + "|" + subject);
                return "verify-ref-" + subject;
            });
        }

        void strongAuth(String poolId, String subject, String ref, Instant at) {
            strong.put(poolId + "|" + subject, new StrongAuth(ref, at));
        }

        FactorView enroll(Factors s, String poolId, String subject, Instant now) {
            Challenge ch = s.beginChallenge(new BeginRequest(poolId, subject, "BOOTSTRAP", "TOTP", "primary"), now);
            return s.confirm(new ConfirmRequest(poolId, subject, ch.challengeId(), ch.token(), "BOOTSTRAP", "TOTP", NEW_PROOF), now.plusSeconds(1));
        }
    }

    private static FactorException expect(Factors s, ErrorCode code, Runnable action) {
        FactorException error = assertThrows(FactorException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static ConfirmRequest confirm(Challenge ch, String poolId, String subject, String purpose, String type,
                                          String proof) {
        return new ConfirmRequest(poolId, subject, ch.challengeId(), ch.token(), purpose, type, proof);
    }

    // ---------- AC01 ----------

    @Test
    void ac01ChallengeBindsSubjectPoolPurposeFactorTypeTokenAndExpiry() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            FactorView factor = env.enroll(s, POOL_A, U1, T0);
            assertEquals("ACTIVE", factor.status());
            Challenge ch = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(10));
            assertEquals(sec(10).plusSeconds(300), ch.expiresAt());
            // 绑定不匹配矩阵：池、主体、用途、因子类型、令牌任一不符均拒绝且保持 PENDING、零消费
            expect(s, ErrorCode.POOL_MISMATCH, () -> s.confirm(confirm(ch, POOL_B, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(11)));
            expect(s, ErrorCode.SUBJECT_MISMATCH, () -> s.confirm(confirm(ch, POOL_A, U2, "VERIFY", "TOTP", EXISTING_PROOF), sec(11)));
            expect(s, ErrorCode.PURPOSE_MISMATCH, () -> s.confirm(confirm(ch, POOL_A, U1, "REPLACE", "TOTP", EXISTING_PROOF), sec(11)));
            expect(s, ErrorCode.FACTOR_MISMATCH, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "WEBAUTHN", EXISTING_PROOF), sec(11)));
            ConfirmRequest badToken = new ConfirmRequest(POOL_A, U1, ch.challengeId(), "wrong-token", "VERIFY", "TOTP", EXISTING_PROOF);
            expect(s, ErrorCode.TOKEN_MISMATCH, () -> s.confirm(badToken, sec(11)));
            assertEquals("PENDING", s.challengeStatus(ch.challengeId()));
            assertEquals(0, s.challengeAttempts(ch.challengeId()));
            assertEquals(1, s.countRows("mfa_factor"));
            for (String reason : List.of("POOL_MISMATCH", "SUBJECT_MISMATCH", "PURPOSE_MISMATCH", "FACTOR_MISMATCH", "TOKEN_MISMATCH")) {
                assertTrue(s.events().contains("CHALLENGE|DENIED|" + reason), reason);
            }
            // 到期时刻及之后拒绝并标记 EXPIRED
            expect(s, ErrorCode.CHALLENGE_EXPIRED, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(310)));
            assertEquals("EXPIRED", s.challengeStatus(ch.challengeId()));
            expect(s, ErrorCode.CHALLENGE_NOT_PENDING, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(311)));
            assertTrue(s.events().contains("CHALLENGE|DENIED|EXPIRED"));
            // 到期前 1 秒仍可成功消费，且不改变因子绑定
            Challenge fresh = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(20));
            FactorView verified = s.confirm(confirm(fresh, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(319));
            assertEquals(factor.factorId(), verified.factorId());
            assertEquals("CONFIRMED", s.challengeStatus(fresh.challengeId()));
            assertEquals(1, s.countRows("mfa_factor"));
            // 原始令牌不落库，仅保存 SHA-256 摘要
            assertEquals(List.of(sha256Hex(fresh.token())),
                    queryRows(schema, "SELECT token_hash FROM {s}.mfa_challenge WHERE challenge_id = '" + fresh.challengeId() + "'"));
            assertTrue(s.events().contains("VERIFY|SUCCESS|CONFIRMED"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ReplayAndConcurrentConfirmationOnlyOneSucceeds() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            // 串行重放：首次成功，第二次拒绝且不重复绑定
            env.enroll(s, POOL_A, U1, T0);
            Challenge ch = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(10));
            assertEquals("ACTIVE", s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(11)).status());
            expect(s, ErrorCode.CHALLENGE_REPLAY, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(12)));
            assertEquals("CONFIRMED", s.challengeStatus(ch.challengeId()));
            assertTrue(s.events().contains("CHALLENGE|DENIED|REPLAY"));
            // 并发重复确认：两个线程同时确认同一 BOOTSTRAP 挑战，仅一个成功、仅绑定一个因子
            Challenge boot = s.beginChallenge(new BeginRequest(POOL_A, U2, "BOOTSTRAP", "TOTP", "first"), sec(20));
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<Object> outcomes = new ArrayList<>();
            try {
                List<Future<Object>> futures = new ArrayList<>();
                for (int i = 0; i < 2; i++) {
                    futures.add(pool.submit(() -> {
                        start.await();
                        try {
                            return s.confirm(confirm(boot, POOL_A, U2, "BOOTSTRAP", "TOTP", NEW_PROOF), sec(21));
                        } catch (FactorException error) {
                            return error.errorCode();
                        }
                    }));
                }
                start.countDown();
                for (Future<Object> future : futures) {
                    outcomes.add(future.get(20, TimeUnit.SECONDS));
                }
            } finally {
                pool.shutdownNow();
            }
            assertEquals(1, outcomes.stream().filter(o -> o instanceof FactorView).count());
            assertEquals(1, outcomes.stream().filter(o -> o == ErrorCode.CHALLENGE_REPLAY).count());
            assertEquals(1, s.factors(POOL_A, U2).size());
            assertEquals(2, env.bindCalls.get(), "首次引导与并发确认各绑定一次，重放/并发失败不重复绑定");
            assertEquals("CONFIRMED", s.challengeStatus(boot.challengeId()));
            assertEquals(2, s.events().stream().filter(e -> e.equals("FACTOR|SUCCESS|BOOTSTRAP_BOUND")).count());
            assertEquals(2, s.events().stream().filter(e -> e.equals("CHALLENGE|DENIED|REPLAY")).count());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01FailureWindowLocksAndResets() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            env.enroll(s, POOL_A, U1, T0);
            Challenge ch = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), T0);
            for (int i = 1; i <= 4; i++) {
                expect(s, ErrorCode.INVALID_PROOF, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", "bad-proof"), sec(1)));
                assertEquals(i, s.challengeAttempts(ch.challengeId()));
                assertEquals("PENDING", s.challengeStatus(ch.challengeId()));
            }
            // 第 5 次失败触发失败窗口：挑战 FAILED、主体+用途在窗口内锁定
            expect(s, ErrorCode.TOO_MANY_ATTEMPTS, () -> s.confirm(confirm(ch, POOL_A, U1, "VERIFY", "TOTP", "bad-proof"), sec(2)));
            assertEquals(5, s.challengeAttempts(ch.challengeId()));
            assertEquals("FAILED", s.challengeStatus(ch.challengeId()));
            assertTrue(s.events().contains("CHALLENGE|DENIED|FAILED_WINDOW"));
            expect(s, ErrorCode.TOO_MANY_ATTEMPTS, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(100)));
            // 窗口到期边界（首次失败 sec(1) 起 10 分钟）：到期前仍锁定，到期后可重新挑战并成功，成功后清零失败计数
            expect(s, ErrorCode.TOO_MANY_ATTEMPTS, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(600)));
            Challenge after = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "login"), sec(601));
            FactorView ok = s.confirm(confirm(after, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(602));
            assertEquals("ACTIVE", ok.status());
            assertEquals(0, s.countRows("mfa_throttle"));
            // 其他主体不受该失败窗口影响
            env.enroll(s, POOL_A, U2, sec(1));
            assertNotNull(s.beginChallenge(new BeginRequest(POOL_A, U2, "VERIFY", "TOTP", "login"), sec(603)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01BootstrapEnrollVerifyBindFactorsWithoutSelfBypass() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            // 首次引导：安装资格具备时可绑定首个因子
            FactorView first = env.enroll(s, POOL_A, U1, T0);
            assertEquals("ACTIVE", first.status());
            assertEquals(1, first.version());
            assertEquals(null, first.replacedBy());
            assertEquals(List.of(first.factorId() + "|ACTIVE|v1"), queryRows(schema,
                    "SELECT factor_id || '|' || status || '|v' || version FROM {s}.mfa_factor WHERE subject = '" + U1 + "'"));
            assertTrue(s.events().contains("FACTOR|SUCCESS|BOOTSTRAP_BOUND"));
            // 已绑定时再次引导：拒绝，不创建挑战
            int challengesBefore = s.countRows("mfa_challenge");
            expect(s, ErrorCode.ALREADY_ENROLLED, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "BOOTSTRAP", "TOTP", "again"), sec(5)));
            assertEquals(challengesBefore, s.countRows("mfa_challenge"));
            assertTrue(s.events().contains("CHALLENGE|DENIED|ALREADY_ENROLLED"));
            // 日常绑定（ENROLL）：无近期强认证拒绝且零写
            expect(s, ErrorCode.STRONG_AUTH_REQUIRED, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "ENROLL", "WEBAUTHN", "backup"), sec(10)));
            assertEquals(challengesBefore, s.countRows("mfa_challenge"));
            assertTrue(s.events().contains("CHALLENGE|DENIED|STRONG_AUTH_REQUIRED"));
            // 窗口内强认证后允许绑定附加因子
            env.strongAuth(POOL_A, U1, "strong-enroll", sec(5));
            Challenge enroll = s.beginChallenge(new BeginRequest(POOL_A, U1, "ENROLL", "WEBAUTHN", "backup"), sec(10));
            FactorView second = s.confirm(confirm(enroll, POOL_A, U1, "ENROLL", "WEBAUTHN", NEW_PROOF), sec(11));
            assertEquals("WEBAUTHN", second.factorType());
            assertEquals("ACTIVE", second.status());
            assertEquals(2, s.factors(POOL_A, U1).size());
            assertEquals(2, env.bindCalls.get());
            assertTrue(s.events().contains("FACTOR|SUCCESS|BOUND"));
            // 验证用途（VERIFY）不产生新绑定
            Challenge verify = s.beginChallenge(new BeginRequest(POOL_A, U1, "VERIFY", "TOTP", "stepup"), sec(20));
            s.confirm(confirm(verify, POOL_A, U1, "VERIFY", "TOTP", EXISTING_PROOF), sec(21));
            assertEquals(2, s.factors(POOL_A, U1).size());
            assertEquals(2, env.bindCalls.get());
            assertEquals("CONFIRMED", s.challengeStatus(verify.challengeId()));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02ReplacementRequiresNewFactorProofAndStrongAuthFailuresKeepBinding() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            FactorView original = env.enroll(s, POOL_A, U1, T0);
            // 无近期强认证：拒绝替换，零挑战、零绑定、零撤销
            expect(s, ErrorCode.STRONG_AUTH_REQUIRED, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(10)));
            assertTrue(s.events().contains("CHALLENGE|DENIED|STRONG_AUTH_REQUIRED"));
            // 强认证超出时间窗口（300 秒）：同样拒绝
            env.strongAuth(POOL_A, U1, "stale-strong", sec(10 - 301));
            expect(s, ErrorCode.STRONG_AUTH_REQUIRED, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(10)));
            int challenges = s.countRows("mfa_challenge");
            assertEquals(1, challenges, "仅首次引导产生过 1 个挑战");
            assertEquals(0, env.revocations.size());
            // 近期强认证存在，但新因子证明错误：拒绝并保留原绑定、不撤销会话
            env.strongAuth(POOL_A, U1, "strong-replace", sec(20));
            Challenge ch = s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(20));
            expect(s, ErrorCode.INVALID_PROOF, () -> s.confirm(confirm(ch, POOL_A, U1, "REPLACE", "TOTP", "wrong-new-proof"), sec(21)));
            List<FactorView> afterFail = s.factors(POOL_A, U1);
            assertEquals(1, afterFail.size());
            assertEquals("ACTIVE", afterFail.get(0).status());
            assertEquals(original.factorId(), afterFail.get(0).factorId());
            assertEquals(0, s.countRows("mfa_replacement"));
            assertEquals(0, env.revocations.size());
            assertTrue(s.events().contains("CHALLENGE|DENIED|INVALID_PROOF"));
            // 使用新挑战验证新因子成功：替换原绑定、撤销旧会话并审计
            Challenge good = s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(30));
            FactorView replaced = s.confirm(confirm(good, POOL_A, U1, "REPLACE", "TOTP", NEW_PROOF), sec(31));
            assertEquals("ACTIVE", replaced.status());
            assertEquals(2, replaced.version());
            assertTrue(!replaced.factorId().equals(original.factorId()));
            List<FactorView> finalFactors = s.factors(POOL_A, U1);
            assertEquals(2, finalFactors.size());
            FactorView oldRow = finalFactors.stream().filter(f -> f.factorId().equals(original.factorId())).findFirst().orElseThrow();
            assertEquals("REPLACED", oldRow.status());
            assertEquals(replaced.factorId(), oldRow.replacedBy());
            assertEquals("ACTIVE", finalFactors.stream().filter(f -> f.factorId().equals(replaced.factorId())).findFirst().orElseThrow().status());
            assertEquals(List.of(original.factorId() + ">" + replaced.factorId() + "|COMPLETED|strong-replace"),
                    s.replacementRows(POOL_A, U1));
            assertEquals(List.of(POOL_A + "|" + U1 + "|FACTOR_REPLACED"), env.revocations);
            List<String> events = s.events();
            assertTrue(events.contains("REPLACE|SUCCESS|COMPLETED"));
            assertTrue(events.contains("FACTOR|SUCCESS|BOUND"));
            assertTrue(events.contains("SESSION|SUCCESS|REVOKED"));
            // 审计事件与绑定行不含因子证明明文与挑战令牌
            List<String> rows = new ArrayList<>();
            rows.addAll(queryRows(schema, "SELECT pool_id || '|' || subject || '|' || factor_id || '|' || stage || '|' || "
                    + "result || '|' || reason FROM {s}.mfa_event"));
            rows.addAll(queryRows(schema, "SELECT factor_id || '|' || label || '|' || status || '|' || coalesce(replaced_by, '-') "
                    + "FROM {s}.mfa_factor"));
            rows.addAll(queryRows(schema, "SELECT old_factor_id || '|' || new_factor_id || '|' || strong_auth_ref FROM {s}.mfa_replacement"));
            for (String row : rows) {
                for (String secret : List.of(NEW_PROOF, EXISTING_PROOF, "wrong-new-proof", ch.token(), good.token())) {
                    assertTrue(!row.contains(secret), "审计泄露敏感内容: " + secret);
                }
            }
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02ConfirmRechecksStrongAuthAndRevocationFailureRollsBack() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            FactorView original = env.enroll(s, POOL_A, U1, T0);
            // 开始替换时强认证有效，确认时已超出 300 秒窗口：拒绝且保留原绑定
            env.strongAuth(POOL_A, U1, "strong-boundary", sec(10 - 300));
            Challenge ch = s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(10));
            expect(s, ErrorCode.STRONG_AUTH_REQUIRED, () -> s.confirm(confirm(ch, POOL_A, U1, "REPLACE", "TOTP", NEW_PROOF), sec(11)));
            assertEquals("PENDING", s.challengeStatus(ch.challengeId()));
            assertEquals("ACTIVE", s.factors(POOL_A, U1).get(0).status());
            assertEquals(original.factorId(), s.factors(POOL_A, U1).get(0).factorId());
            assertEquals(0, s.countRows("mfa_replacement"));
            assertEquals(0, env.revocations.size());
            // 强认证恢复有效，但旧会话撤销失败：整体回滚，原绑定保留、无新因子、无替换记录
            env.strongAuth(POOL_A, U1, "strong-fresh", sec(20));
            Challenge ch2 = s.beginChallenge(new BeginRequest(POOL_A, U1, "REPLACE", "TOTP", "rotate"), sec(20));
            env.failRevoke = true;
            expect(s, ErrorCode.SESSION_REVOKE_FAILED, () -> s.confirm(confirm(ch2, POOL_A, U1, "REPLACE", "TOTP", NEW_PROOF), sec(21)));
            List<FactorView> intact = s.factors(POOL_A, U1);
            assertEquals(1, intact.size());
            assertEquals(original.factorId(), intact.get(0).factorId());
            assertEquals("ACTIVE", intact.get(0).status());
            assertEquals(1, intact.get(0).version());
            assertEquals(0, s.countRows("mfa_replacement"));
            assertEquals("PENDING", s.challengeStatus(ch2.challengeId()));
            assertEquals(0, env.revocations.size());
            assertTrue(s.events().contains("REPLACE|ERROR|SESSION_REVOKE_FAILED"));
            // 会话撤销恢复后，同一挑战重试成功完成替换
            env.failRevoke = false;
            FactorView done = s.confirm(confirm(ch2, POOL_A, U1, "REPLACE", "TOTP", NEW_PROOF), sec(22));
            assertEquals("ACTIVE", done.status());
            assertEquals(2, done.version());
            assertEquals(1, env.revocations.size());
            assertEquals(List.of("ACTIVE", "REPLACED"), s.factors(POOL_A, U1).stream().map(FactorView::status).sorted().toList());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02LostAllFactorsGoesToIndependentVerificationWithoutSelfServiceBypass() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Env env = new Env(schema);
            Factors s = env.svc();
            // 无任何因子时尝试自助验证：拒绝并指引独立核验，不创建挑战
            expect(s, ErrorCode.NO_ACTIVE_FACTOR, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U2, "VERIFY", "TOTP", "login"), T0));
            assertEquals(0, s.countRows("mfa_challenge"));
            assertTrue(s.events().contains("GUIDANCE|DELEGATED|INDEPENDENT_VERIFICATION"));
            // 非安装资格池的首次引导：拒绝，零绑定
            expect(s, ErrorCode.NOT_ELIGIBLE, () ->
                    s.beginChallenge(new BeginRequest(POOL_B, U2, "BOOTSTRAP", "TOTP", "first"), T0));
            assertEquals(0, s.countRows("mfa_factor"));
            assertTrue(s.events().contains("CHALLENGE|DENIED|NOT_ELIGIBLE"));
            // 转交独立核验：返回核验引用并记录事件，不修改任何因子绑定
            RecoveryHandoff handoff = s.requestIndependentVerification(POOL_A, U2, sec(5));
            assertEquals("verify-ref-" + U2, handoff.handoffRef());
            assertEquals(List.of(POOL_A + "|" + U2), env.independentRequests);
            assertEquals(0, s.factors(POOL_A, U2).size());
            assertTrue(s.events().contains("RECOVERY|DELEGATED|INDEPENDENT_VERIFICATION"));
            // 伪造挑战编号无法凭空确认
            ConfirmRequest forged = new ConfirmRequest(POOL_A, U2, "forged-challenge", "forged-token", "VERIFY", "TOTP", NEW_PROOF);
            expect(s, ErrorCode.CHALLENGE_NOT_FOUND, () -> s.confirm(forged, sec(6)));
            assertEquals(0, s.countRows("mfa_factor"));
            assertEquals(0, s.countRows("mfa_challenge"));
            // 已存在因子时也不能自助重新引导（必须以近期强认证走替换流程）
            env.enroll(s, POOL_A, U2, sec(10));
            expect(s, ErrorCode.ALREADY_ENROLLED, () ->
                    s.beginChallenge(new BeginRequest(POOL_A, U2, "BOOTSTRAP", "TOTP", "again"), sec(11)));
            assertEquals(1, s.countRows("mfa_factor"));
            // 独立核验不自动授予因子，仍需可信域处理
            assertEquals(0, env.revocations.size());
        } finally {
            dropSchema(schema);
        }
    }
}
