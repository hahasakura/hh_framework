package hh.refresh.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.refresh.application.Refresh.ClientCredential;
import hh.refresh.application.Refresh.ClientRegistryPort;
import hh.refresh.application.Refresh.Config;
import hh.refresh.application.Refresh.FamilyView;
import hh.refresh.application.Refresh.InitialGrant;
import hh.refresh.application.Refresh.RefreshResponse;
import hh.refresh.application.Refresh.RequestState;
import hh.refresh.application.Refresh.RotateCommand;
import hh.refresh.application.Refresh.SessionView;
import hh.tokens.application.AccessTokenPort;
import hh.tokens.application.AccessTokenPort.IssueCommand;
import hh.tokens.application.AccessTokenPort.IssueRejected;
import hh.tokens.application.AccessTokenPort.IssuedAccessToken;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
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

/** H09 真实 PostgreSQL 集成测试：刷新族原子轮换、并发副本只产生一个新代次、确认重用整族撤销、退出并发、对账与限时。 */
class RefreshIntegrationTest {
    private static final String ROOT = env("HH_H09_ROOT", ".");
    private static final String M_URL = env("HH_H09_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H09_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H09_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H09_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H09_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H09_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/refresh/src/main/resources/db/migration/refresh");
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String POOL_P = "poolP";
    private static final String POOL_Q = "poolQ";
    private static final String SECRET_1 = "secret-c1-value";
    private static final String SECRET_2 = "secret-c2-value";
    private static final String SECRET_3 = "secret-c3-value";
    private static final Map<String, ClientCredential> CLIENTS = Map.of(
            "c1", new ClientCredential("c1", POOL_P, "salt-1", Refresh.secretHash("salt-1", SECRET_1), true),
            "c2", new ClientCredential("c2", POOL_Q, "salt-2", Refresh.secretHash("salt-2", SECRET_2), true),
            "c3", new ClientCredential("c3", POOL_P, "salt-3", Refresh.secretHash("salt-3", SECRET_3), true));
    private static final ClientRegistryPort REGISTRY = CLIENTS::get;
    private static final Config CONFIG = Config.of(Duration.ofSeconds(600), Duration.ofSeconds(1800),
            Duration.ofSeconds(30), Duration.ofSeconds(3600));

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
        String schema = "h09_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        Refresh.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    /** H09 单测用访问令牌端口替身：真实签发由平台集成装配接入 H07 Tokens；此处只验证刷新域顺序与补偿。 */
    static final class FakeAccessTokens implements AccessTokenPort {
        final Map<String, IssuedAccessToken> active = new ConcurrentHashMap<>();
        final List<String> revoked = new ArrayList<>();
        final List<String> revokedSessions = new ArrayList<>();
        volatile boolean failOnce;

        @Override
        public IssuedAccessToken issue(IssueCommand command) {
            if (failOnce) {
                failOnce = false;
                throw new IssueRejected("SIGN_FAILED");
            }
            String raw;
            String hash;
            try {
                raw = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJzdHViIn0."
                        + Base64.getUrlEncoder().withoutPadding().encodeToString(
                        (command.issueRef() + ":" + System.nanoTime()).getBytes(StandardCharsets.UTF_8));
                hash = sha256Hex(raw);
            } catch (Exception failure) {
                throw new IllegalStateException(failure);
            }
            IssuedAccessToken issued = new IssuedAccessToken(raw, "jti-" + UUID.randomUUID(), "Bearer", 600L,
                    command.now().plusSeconds(600), command.scope(), "api-stub", hash);
            active.put(issued.jti(), issued);
            return issued;
        }

        @Override
        public void revokeIssued(String jti, String reason, Instant now) {
            if (active.remove(jti) != null) {
                revoked.add(jti);
            }
        }

        @Override
        public void revokeBySession(String poolId, String sessionRef, String reason, Instant now) {
            revokedSessions.add(poolId + "|" + sessionRef + "|" + reason);
            active.clear();
        }

        int activeCount() {
            return active.size();
        }
    }

    private static Refresh svc(String schema) {
        return svc(schema, new FakeAccessTokens());
    }

    private static Refresh svc(String schema, AccessTokenPort port) {
        return Refresh.of(R_URL, R_USER, R_PASS, schema, REGISTRY, port, CONFIG);
    }

    private static RefreshResponse rotate(Refresh svc, String clientId, String secret, String refreshToken, String requestId, Instant now) {
        return svc.rotate(new RotateCommand(clientId, secret, refreshToken, requestId), now);
    }

    private static RefreshResponse rotate(Refresh svc, InitialGrant grant, String requestId, Instant now) {
        return rotate(svc, "c1", SECRET_1, grant.refreshToken(), requestId, now);
    }

    private static void assertError(RefreshResponse response, int status, String error) {
        assertEquals(status, response.status(), String.valueOf(response.body()));
        assertEquals(error, response.error());
        assertEquals(Set.of("error", "error_description"), response.body().keySet());
        assertFalse(response.body().containsKey("refresh_token"));
        assertFalse(response.body().containsKey("access_token"));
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
             Statement st = c.createStatement();
             ResultSet rs = st.executeQuery(sql.replace("{s}", "\"" + schema + "\""))) {
            while (rs.next()) {
                values.add(rs.getString(1));
            }
        }
        return values;
    }

    private static List<String> statuses(List<String> tokenRows) {
        List<String> result = new ArrayList<>();
        for (String row : tokenRows) {
            result.add(row.split("\\|")[1]);
        }
        return result;
    }

    // ---------- AC01 ----------

    @Test
    void ac01TwoReplicasConcurrentRotationOnlyOneNewGeneration() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh replicaA = svc(schema);
            Refresh replicaB = svc(schema);
            InitialGrant grant = replicaA.issueInitial(POOL_P, "alice", "c1", T0);
            assertEquals(1, replicaA.family(grant.familyId()).version());
            assertEquals(1, replicaA.family(grant.familyId()).currentGeneration());
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<RefreshResponse> outcomes = new ArrayList<>();
            try {
                List<Future<RefreshResponse>> futures = new ArrayList<>();
                futures.add(pool.submit(() -> {
                    start.await();
                    return rotate(replicaA, "c1", SECRET_1, grant.refreshToken(), "req-a", sec(5));
                }));
                futures.add(pool.submit(() -> {
                    start.await();
                    return rotate(replicaB, "c1", SECRET_1, grant.refreshToken(), "req-b", sec(5));
                }));
                start.countDown();
                for (Future<RefreshResponse> future : futures) {
                    outcomes.add(future.get(20, TimeUnit.SECONDS));
                }
            } finally {
                pool.shutdownNow();
            }
            List<RefreshResponse> successes = outcomes.stream().filter(RefreshResponse::ok).toList();
            List<RefreshResponse> failures = outcomes.stream().filter(r -> !r.ok()).toList();
            assertEquals(1, successes.size(), "两副本并发续期只能有一个成功产生新代次");
            assertEquals(1, failures.size());
            assertError(failures.get(0), 400, "invalid_grant");
            RefreshResponse winner = successes.get(0);
            assertEquals(2, ((Number) winner.body().get("generation")).intValue());
            String newRefresh = (String) winner.body().get("refresh_token");
            assertNotNull(newRefresh);
            assertNotEquals(grant.refreshToken(), newRefresh);
            FamilyView family = replicaA.family(grant.familyId());
            assertEquals("ACTIVE", family.status());
            assertEquals(2, family.currentGeneration());
            assertEquals(2, family.version(), "族版本仅递增一次，落后响应不能覆盖");
            assertEquals(List.of("ROTATED", "ACTIVE"), statuses(replicaA.tokenRows(grant.familyId())));
            assertEquals(2, replicaA.tokenRows(grant.familyId()).size());
            assertTrue(replicaA.events().contains("ROTATE|SUCCESS|ROTATED_GEN_2"));
            assertTrue(replicaA.events().contains("ROTATE|DENIED|CONCURRENT_DUPLICATE"));
            // 落后副本迟到提交旧令牌：拒绝且不改变新状态（版本、代次、令牌集合均不变）
            RefreshResponse late = rotate(replicaB, "c1", SECRET_1, grant.refreshToken(), "req-late", sec(6));
            assertError(late, 400, "invalid_grant");
            assertEquals(2, replicaA.family(grant.familyId()).version());
            assertEquals(2, replicaA.family(grant.familyId()).currentGeneration());
            assertEquals(List.of("ROTATED", "ACTIVE"), statuses(replicaA.tokenRows(grant.familyId())));
            // 胜出新代次仍然有效，可继续轮换到代次 3
            RefreshResponse next = rotate(replicaA, "c1", SECRET_1, newRefresh, "req-next", sec(7));
            assertEquals(200, next.status(), String.valueOf(next.body()));
            assertEquals(3, ((Number) next.body().get("generation")).intValue());
            assertEquals(3, replicaA.family(grant.familyId()).currentGeneration());
            assertEquals(3, replicaA.family(grant.familyId()).version());
            assertEquals(List.of("ROTATED", "ROTATED", "ACTIVE"), statuses(replicaA.tokenRows(grant.familyId())));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02ConfirmedReuseRevokesWholeFamilyOthersUnaffected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh svc = svc(schema);
            InitialGrant alice = svc.issueInitial(POOL_P, "alice", "c1", T0);
            InitialGrant bob = svc.issueInitial(POOL_P, "bob", "c1", T0);
            RefreshResponse first = rotate(svc, alice, "req-alice-1", sec(10));
            assertEquals(200, first.status());
            String aliceGen2 = (String) first.body().get("refresh_token");
            assertEquals(2, svc.family(alice.familyId()).version());
            // 宽限窗口内旧成员再现：按并发重复拒绝，不撤销新代次
            RefreshResponse withinGrace = rotate(svc, alice, "req-within", sec(15));
            assertError(withinGrace, 400, "invalid_grant");
            assertEquals("ACTIVE", svc.family(alice.familyId()).status());
            assertEquals(2, svc.family(alice.familyId()).version());
            // 超过宽限窗口确认旧成员重用：整族撤销，新代次一并失效
            RefreshResponse reuse = rotate(svc, alice, "req-reuse", sec(41));
            assertError(reuse, 400, "invalid_grant");
            FamilyView revoked = svc.family(alice.familyId());
            assertEquals("REVOKED", revoked.status());
            assertEquals("TOKEN_REUSE", revoked.revokedReason());
            assertEquals(3, revoked.version());
            assertEquals(List.of("ROTATED", "REVOKED"), statuses(svc.tokenRows(alice.familyId())));
            assertTrue(svc.events().contains("ROTATE|DENIED|TOKEN_REUSE_REVOKED"));
            RequestState reuseState = svc.requestState("req-reuse");
            assertEquals("FAILED", reuseState.status());
            assertEquals("TOKEN_REUSE", reuseState.reason());
            // 重放后新代次刷新令牌不能用，族状态与版本不再变化
            RefreshResponse gen2 = rotate(svc, "c1", SECRET_1, aliceGen2, "req-gen2", sec(42));
            assertError(gen2, 400, "invalid_grant");
            assertEquals("REVOKED", svc.family(alice.familyId()).status());
            assertEquals(3, svc.family(alice.familyId()).version());
            // 其他主体不受影响：bob 的族仍可正常轮换
            RefreshResponse bobRotate = rotate(svc, "c1", SECRET_1, bob.refreshToken(), "req-bob", sec(43));
            assertEquals(200, bobRotate.status(), String.valueOf(bobRotate.body()));
            assertEquals("ACTIVE", svc.family(bob.familyId()).status());
            assertEquals(2, svc.family(bob.familyId()).currentGeneration());
            assertEquals(2, svc.family(bob.familyId()).version());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02LogoutConcurrentWithRefreshOldSessionCannotRecover() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh replicaA = svc(schema);
            Refresh replicaB = svc(schema);
            InitialGrant alice = replicaA.issueInitial(POOL_P, "alice", "c1", T0);
            InitialGrant bob = replicaA.issueInitial(POOL_P, "bob", "c1", T0);
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<Object> outcomes = new ArrayList<>();
            try {
                Future<Object> rotateFuture = pool.submit(() -> {
                    start.await();
                    return rotate(replicaA, "c1", SECRET_1, alice.refreshToken(), "req-race", sec(5));
                });
                Future<Object> logoutFuture = pool.submit(() -> {
                    start.await();
                    replicaB.logout(POOL_P, "alice", sec(5));
                    return "LOGOUT";
                });
                start.countDown();
                outcomes.add(rotateFuture.get(20, TimeUnit.SECONDS));
                outcomes.add(logoutFuture.get(20, TimeUnit.SECONDS));
            } finally {
                pool.shutdownNow();
            }
            RefreshResponse raceResponse = (RefreshResponse) outcomes.get(0);
            // 无论刷新先胜还是退出先胜，最终都必须：共享会话已撤销、该族已撤销、无活动令牌
            SessionView session = replicaA.session(POOL_P, "alice");
            assertTrue(session.revoked());
            FamilyView family = replicaA.family(alice.familyId());
            assertEquals("REVOKED", family.status());
            assertTrue(svc(schema).tokenRows(alice.familyId()).stream().noneMatch(row -> row.contains("|ACTIVE|")));
            // 迟到结果不能恢复会话：若刷新曾返回新令牌，退出后该令牌必须不可用；旧令牌同样不可用
            String candidate = raceResponse.ok() ? (String) raceResponse.body().get("refresh_token") : alice.refreshToken();
            RefreshResponse late = rotate(replicaA, "c1", SECRET_1, candidate, "req-after-logout", sec(10));
            assertError(late, 400, "invalid_grant");
            assertTrue(replicaA.session(POOL_P, "alice").revoked());
            assertEquals("REVOKED", replicaA.family(alice.familyId()).status());
            assertTrue(replicaA.events().stream().anyMatch(e -> e.equals("LOGOUT|SUCCESS|SESSION_ENDED")));
            // 退出仅影响本池本主体：其他主体 bob 的会话与刷新族不受影响
            assertFalse(replicaA.session(POOL_P, "bob").revoked());
            RefreshResponse bobRotate = rotate(replicaA, "c1", SECRET_1, bob.refreshToken(), "req-bob-after", sec(11));
            assertEquals(200, bobRotate.status(), String.valueOf(bobRotate.body()));
            assertEquals("ACTIVE", replicaA.family(bob.familyId()).status());
            assertEquals(2, replicaA.family(bob.familyId()).currentGeneration());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC03 ----------

    @Test
    void ac03UnknownResponseReconcilesWithoutDuplicateIssuance() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh svc = svc(schema);
            InitialGrant grant = svc.issueInitial(POOL_P, "alice", "c1", T0);
            svc.injectLoseResponseAfterCommitOnce();
            RefreshResponse unknown = rotate(svc, grant, "req-unknown", sec(10));
            assertError(unknown, 504, "unknown_result");
            // 已提交但响应未知：按原 request_id 对账为 APPLIED，只签发过一个新代次
            RequestState state = svc.requestState("req-unknown");
            assertEquals("APPLIED", state.status());
            assertEquals(2, state.generation());
            FamilyView family = svc.family(grant.familyId());
            assertEquals("ACTIVE", family.status());
            assertEquals(2, family.currentGeneration());
            assertEquals(2, family.version());
            assertEquals(List.of("ROTATED", "ACTIVE"), statuses(svc.tokenRows(grant.familyId())));
            assertEquals(2, svc.countRows("refresh_token"));
            assertEquals(1, svc.countRows("refresh_request"));
            // 同一 request_id 重试：只能对账，禁止重复签发或推进版本
            RefreshResponse retry = rotate(svc, grant, "req-unknown", sec(11));
            assertError(retry, 409, "request_already_applied");
            assertEquals(2, svc.family(grant.familyId()).version());
            assertEquals(2, svc.family(grant.familyId()).currentGeneration());
            assertEquals(2, svc.countRows("refresh_token"));
            assertEquals(1, svc.countRows("refresh_request"));
            assertTrue(svc.events().contains("REQUEST|DENIED|REPLAY_APPLIED"));
            // 换新请求号重试旧令牌：宽限内按并发重复拒绝，仍不产生新代次
            RefreshResponse other = rotate(svc, grant, "req-other", sec(12));
            assertError(other, 400, "invalid_grant");
            assertEquals(2, svc.family(grant.familyId()).version());
            assertEquals(2, svc.countRows("refresh_token"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03StorageInterruptionRollsBackAndRetryIssuesOnce() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh svc = svc(schema);
            InitialGrant grant = svc.issueInitial(POOL_P, "alice", "c1", T0);
            svc.injectFailBeforeCommitOnce();
            RefreshResponse failed = rotate(svc, grant, "req-fail", sec(10));
            assertError(failed, 500, "server_error");
            // 存储中断：事务整体回滚，请求、令牌、族版本均无部分写入，旧令牌仍可用
            assertNull(svc.requestState("req-fail"));
            assertEquals(1, svc.family(grant.familyId()).version());
            assertEquals(1, svc.family(grant.familyId()).currentGeneration());
            assertEquals(List.of("ACTIVE"), statuses(svc.tokenRows(grant.familyId())));
            assertEquals(0, svc.countRows("refresh_request"));
            assertEquals(1, svc.countRows("refresh_token"));
            // 同一 request_id 重试：只轮换一次
            RefreshResponse retry = rotate(svc, grant, "req-fail", sec(11));
            assertEquals(200, retry.status(), String.valueOf(retry.body()));
            assertEquals(2, ((Number) retry.body().get("generation")).intValue());
            RequestState applied = svc.requestState("req-fail");
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.generation());
            assertEquals(2, svc.family(grant.familyId()).version());
            assertEquals(List.of("ROTATED", "ACTIVE"), statuses(svc.tokenRows(grant.familyId())));
            assertEquals(2, svc.countRows("refresh_token"));
            assertEquals(1, svc.countRows("refresh_request"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03RotationIsTimeBoundedNeverExtendsFamily() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Config bounded = Config.of(Duration.ofSeconds(300), Duration.ofSeconds(600), Duration.ofSeconds(30),
                    Duration.ofSeconds(3600));
            Refresh svc = Refresh.of(R_URL, R_USER, R_PASS, schema, REGISTRY, new FakeAccessTokens(), bounded);
            InitialGrant grant = svc.issueInitial(POOL_P, "alice", "c1", T0);
            assertEquals(T0.plusSeconds(600), svc.family(grant.familyId()).maxExpiresAt());
            assertEquals(T0.plusSeconds(300), grant.expiresAt());
            // 第二次轮换：到期时间取 min(now+ttl, 族绝对上限)，不延长族上限
            RefreshResponse second = rotate(svc, grant, "req-b1", sec(250));
            assertEquals(200, second.status());
            assertEquals(sec(550).toString(), tokenExpiry(svc, grant.familyId(), 2));
            assertEquals(sec(600), svc.family(grant.familyId()).maxExpiresAt());
            // 再次轮换触及族绝对上限：新令牌到期时间被截断到族上限，族上限保持不变
            RefreshResponse third = rotate(svc, "c1", SECRET_1, (String) second.body().get("refresh_token"), "req-b2", sec(500));
            assertEquals(200, third.status());
            assertEquals(3, svc.family(grant.familyId()).currentGeneration());
            assertEquals(3, ((Number) third.body().get("generation")).intValue());
            assertEquals(sec(600).toString(), tokenExpiry(svc, grant.familyId(), 3));
            assertEquals(sec(600), svc.family(grant.familyId()).maxExpiresAt());
            assertEquals(3, svc.family(grant.familyId()).version());
            // 到达族上限：拒绝并进入 EXPIRED 终态，不再产生新代次
            RefreshResponse atLimit = rotate(svc, "c1", SECRET_1, (String) third.body().get("refresh_token"), "req-b3", sec(600));
            assertError(atLimit, 400, "invalid_grant");
            FamilyView expired = svc.family(grant.familyId());
            assertEquals("EXPIRED", expired.status());
            assertEquals("FAMILY_MAX_LIFETIME", expired.revokedReason());
            assertEquals(3, expired.currentGeneration());
            assertEquals(4, expired.version());
            assertEquals(3, svc.countRows("refresh_token"));
            assertTrue(svc.tokenRows(grant.familyId()).stream().noneMatch(row -> row.contains("|ACTIVE|")));
            assertEquals("FAMILY_EXPIRED", svc.requestState("req-b3").reason());
            // 单令牌到期边界（第二个主体）：令牌到期时刻及之后拒绝并置族 EXPIRED
            InitialGrant carol = svc.issueInitial(POOL_P, "carol", "c1", T0);
            RefreshResponse tokenExpired = rotate(svc, "c1", SECRET_1, carol.refreshToken(), "req-c1", sec(300));
            assertError(tokenExpired, 400, "invalid_grant");
            FamilyView carolFamily = svc.family(carol.familyId());
            assertEquals("EXPIRED", carolFamily.status());
            assertEquals("TOKEN_EXPIRED", carolFamily.revokedReason());
            assertEquals(1, svc.countRows("refresh_token") - 3);
            // 对照：到期前 1 秒仍可轮换且新令牌不越过族上限
            InitialGrant dave = svc.issueInitial(POOL_P, "dave", "c1", T0);
            RefreshResponse beforeExpiry = rotate(svc, "c1", SECRET_1, dave.refreshToken(), "req-d1", sec(299));
            assertEquals(200, beforeExpiry.status());
            assertEquals(sec(599).toString(), tokenExpiry(svc, dave.familyId(), 2));
        } finally {
            dropSchema(schema);
        }
    }

    private static String tokenExpiry(Refresh svc, String familyId, int generation) throws Exception {
        for (String row : svc.tokenRows(familyId)) {
            String[] parts = row.split("\\|");
            if (Integer.parseInt(parts[0]) == generation) {
                return parts[2];
            }
        }
        throw new AssertionError("generation not found: " + generation);
    }

    // ---------- OI06 ----------

    @Test
    void oi06TokenEndpointClientBindingErrorMatrixConcurrencyAndRedaction() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh replicaA = svc(schema);
            Refresh replicaB = svc(schema);
            InitialGrant grant = replicaA.issueInitial(POOL_P, "alice", "c1", T0);
            // 客户端认证失败：错误密钥、未知客户端 → 401 invalid_client
            assertError(rotate(replicaA, "c1", "wrong-secret", grant.refreshToken(), "req-w1", sec(1)), 401, "invalid_client");
            assertError(rotate(replicaA, "ghost", "x", grant.refreshToken(), "req-w2", sec(1)), 401, "invalid_client");
            // 参数缺失 → 400 invalid_request
            assertError(rotate(replicaA, "c1", SECRET_1, grant.refreshToken(), "", sec(1)), 400, "invalid_request");
            assertError(rotate(replicaA, "c1", SECRET_1, "", "req-w3", sec(1)), 400, "invalid_request");
            // 令牌绑定池与客户端：跨客户端（同池 c3）与跨池（c2）均拒绝且不轮换
            RefreshResponse otherClient = rotate(replicaA, "c3", SECRET_3, grant.refreshToken(), "req-c3", sec(2));
            assertError(otherClient, 400, "invalid_grant");
            assertEquals("BINDING_MISMATCH", replicaA.requestState("req-c3").reason());
            RefreshResponse otherPool = rotate(replicaA, "c2", SECRET_2, grant.refreshToken(), "req-c2", sec(2));
            assertError(otherPool, 400, "invalid_grant");
            assertEquals("BINDING_MISMATCH", replicaA.requestState("req-c2").reason());
            assertEquals(1, replicaA.family(grant.familyId()).version());
            assertEquals(List.of("ACTIVE"), statuses(replicaA.tokenRows(grant.familyId())));
            // 未知刷新令牌 → invalid_grant 且无副作用
            RefreshResponse unknown = rotate(replicaA, "c1", SECRET_1, "unknown-refresh-token-value", "req-unknown", sec(3));
            assertError(unknown, 400, "invalid_grant");
            assertEquals(1, replicaA.family(grant.familyId()).version());
            assertTrue(replicaA.events().contains("ROTATE|DENIED|BINDING_MISMATCH"));
            // 正例：轮换返回类型、时限与新一代刷新令牌
            RefreshResponse ok = rotate(replicaA, "c1", SECRET_1, grant.refreshToken(), "req-ok", sec(4));
            assertEquals(200, ok.status(), String.valueOf(ok.body()));
            assertEquals("Bearer", ok.body().get("token_type"));
            assertEquals(600L, ((Number) ok.body().get("expires_in")).longValue());
            assertEquals(2, ((Number) ok.body().get("generation")).intValue());
            String newRefresh = (String) ok.body().get("refresh_token");
            String access = (String) ok.body().get("access_token");
            assertNotNull(newRefresh);
            assertNotNull(access);
            assertNotEquals(newRefresh, access);
            RequestState applied = replicaA.requestState("req-ok");
            assertEquals("APPLIED", applied.status());
            assertEquals(2, applied.generation());
            // 落库仅保存摘要：token_hash 与请求签发/访问令牌摘要均为 SHA-256，不含原文
            assertEquals(List.of(sha256Hex(newRefresh), sha256Hex(grant.refreshToken())),
                    queryRows(schema, "SELECT token_hash FROM {s}.refresh_token WHERE family_id = '" + grant.familyId()
                            + "' ORDER BY generation DESC"));
            List<String> hashes = queryRows(schema, "SELECT issued_token_hash || '|' || access_token_hash FROM {s}.refresh_request WHERE request_id = 'req-ok'");
            assertEquals(List.of(sha256Hex(newRefresh) + "|" + sha256Hex(access)), hashes);
            // 脱敏：响应、错误体、事件与脱敏视图不含令牌原文、客户端密钥或摘要
            String surface = String.join("\n", replicaA.events()) + String.join("\n", replicaA.tokenRows(grant.familyId()))
                    + replicaA.family(grant.familyId()) + otherClient.body() + otherPool.body() + unknown.body();
            for (String secret : List.of(grant.refreshToken(), newRefresh, access, SECRET_1, SECRET_2, SECRET_3,
                    sha256Hex(newRefresh), sha256Hex(access))) {
                assertFalse(surface.contains(secret), "证据泄露敏感内容");
            }
            // 同 request_id 并发：两个副本同时提交同一请求只签发一次，另一个 409 对账拒绝
            InitialGrant dave = replicaA.issueInitial(POOL_P, "dave", "c1", T0);
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<RefreshResponse> results = new ArrayList<>();
            try {
                List<Future<RefreshResponse>> futures = List.of(
                        pool.submit(() -> {
                            start.await();
                            return rotate(replicaA, "c1", SECRET_1, dave.refreshToken(), "same-req", sec(10));
                        }),
                        pool.submit(() -> {
                            start.await();
                            return rotate(replicaB, "c1", SECRET_1, dave.refreshToken(), "same-req", sec(10));
                        }));
                start.countDown();
                for (Future<RefreshResponse> future : futures) {
                    results.add(future.get(20, TimeUnit.SECONDS));
                }
            } finally {
                pool.shutdownNow();
            }
            assertEquals(1, results.stream().filter(RefreshResponse::ok).count());
            RefreshResponse duplicate = results.stream().filter(r -> !r.ok()).findFirst().orElseThrow();
            assertTrue(duplicate.status() == 409, String.valueOf(duplicate.body()));
            assertTrue(Set.of("request_already_applied", "request_in_progress").contains(duplicate.error()));
            assertEquals(2, replicaA.countRows("refresh_token") - 2, "dave 族只新增一个代次");
            assertEquals(2, replicaA.family(dave.familyId()).currentGeneration());
            assertEquals(2, replicaA.family(dave.familyId()).version());
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- R03 请求对账归属与 R02 签发失败补偿 ----------

    @Test
    void ac03RequestReconciliationRejectsDifferentOwnerAndNeverLeaks() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            Refresh svc = svc(schema);
            InitialGrant alice = svc.issueInitial(POOL_P, "alice", "c1", "openid profile", "sess-alice", T0);
            InitialGrant bob = svc.issueInitial(POOL_P, "bob", "c1", "openid", "sess-bob", T0);
            InitialGrant carol = svc.issueInitial(POOL_Q, "carol", "c2", "openid", "sess-carol", T0);
            RefreshResponse ok = rotate(svc, alice, "req-owner", sec(10));
            assertEquals(200, ok.status(), String.valueOf(ok.body()));
            assertEquals("openid profile", svc.family(alice.familyId()).scope());
            assertEquals("sess-alice", svc.family(alice.familyId()).sessionRef());
            // 同客户端、同池但不同刷新令牌复用 request_id：不得获取 alice 请求的对账结果
            RefreshResponse diffToken = rotate(svc, "c1", SECRET_1, bob.refreshToken(), "req-owner", sec(11));
            assertError(diffToken, 400, "invalid_grant");
            assertEquals("ACTIVE", svc.family(bob.familyId()).status());
            assertEquals(1, svc.family(bob.familyId()).currentGeneration());
            assertEquals(1, svc.family(bob.familyId()).version());
            // 不同用户池/客户端复用 request_id：不得泄露原请求状态，也不轮换自己的族
            RefreshResponse diffPool = rotate(svc, "c2", SECRET_2, carol.refreshToken(), "req-owner", sec(12));
            assertError(diffPool, 400, "invalid_grant");
            assertEquals(1, svc.family(carol.familyId()).currentGeneration());
            assertEquals(1, svc.family(carol.familyId()).version());
            assertEquals(2, svc.family(alice.familyId()).currentGeneration());
            assertTrue(svc.events().stream().anyMatch(e -> e.equals("REQUEST|DENIED|REQUEST_BINDING_MISMATCH")));
            // 原归属合法重试：只对账 409，不重复签发
            RefreshResponse replay = rotate(svc, alice, "req-owner", sec(13));
            assertError(replay, 409, "request_already_applied");
            assertEquals(2, svc.family(alice.familyId()).version());
            assertEquals(4, svc.countRows("refresh_token"));
            // 他人失败请求的 request_id 也不得被其他归属复用获取状态
            RefreshResponse bad = rotate(svc, "c1", SECRET_1, "missing-refresh-token", "req-failed", sec(14));
            assertError(bad, 400, "invalid_grant");
            assertEquals("FAILED", svc.requestState("req-failed").status());
            RefreshResponse hijack = rotate(svc, "c2", SECRET_2, carol.refreshToken(), "req-failed", sec(15));
            assertError(hijack, 400, "invalid_grant");
            assertEquals(1, svc.family(carol.familyId()).currentGeneration());
            assertEquals("FAILED", svc.requestState("req-failed").status());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03AccessTokenFailureRollsBackRotationAndCompensatesOnCommitFailure() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            FakeAccessTokens port = new FakeAccessTokens();
            Refresh svc = svc(schema, port);
            InitialGrant grant = svc.issueInitial(POOL_P, "alice", "c1", "openid profile", "sess-alice", T0);
            port.failOnce = true;
            RefreshResponse failed = rotate(svc, grant, "req-issue-fail", sec(10));
            assertError(failed, 500, "server_error");
            // 签发失败：H09 事务整体回滚，无轮换/请求/有效访问令牌；同一 request_id 可重试且只签发一次
            assertNull(svc.requestState("req-issue-fail"));
            assertEquals(1, svc.family(grant.familyId()).version());
            assertEquals(1, svc.family(grant.familyId()).currentGeneration());
            assertEquals(List.of("ACTIVE"), statuses(svc.tokenRows(grant.familyId())));
            assertEquals(0, port.activeCount());
            assertEquals(0, svc.countRows("refresh_request"));
            RefreshResponse retry = rotate(svc, grant, "req-issue-fail", sec(11));
            assertEquals(200, retry.status(), String.valueOf(retry.body()));
            assertEquals(1, port.activeCount());
            assertTrue(((String) retry.body().get("access_token")).startsWith("eyJ"));
            assertEquals(600L, ((Number) retry.body().get("expires_in")).longValue());
            // 提交前存储中断：已签发的访问令牌被补偿撤销，不留下无对应刷新请求的有效令牌
            RefreshResponse next = rotate(svc, "c1", SECRET_1, (String) retry.body().get("refresh_token"), "req-next", sec(12));
            assertEquals(200, next.status(), String.valueOf(next.body()));
            assertEquals(2, port.activeCount());
            svc.injectFailBeforeCommitOnce();
            RefreshResponse rollback = rotate(svc, "c1", SECRET_1, (String) next.body().get("refresh_token"),
                    "req-rollback", sec(13));
            assertError(rollback, 500, "server_error");
            assertEquals(2, port.activeCount());
            assertEquals(1, port.revoked.size());
            assertEquals(3, svc.family(grant.familyId()).currentGeneration());
            assertEquals(3, svc.family(grant.familyId()).version());
            // 幂等记录保留期：保留期内不清理，超过保留期仅清理终态请求
            assertEquals(0, svc.purgeExpiredRequests(sec(3600)));
            assertEquals(2, svc.purgeExpiredRequests(sec(1000L * 24 * 3600)));
            // 退出时同步撤销该会话已签发的访问令牌
            svc.logout(POOL_P, "alice", sec(14));
            assertTrue(port.revokedSessions.contains(POOL_P + "|sess-alice|SESSION_LOGOUT"));
        } finally {
            dropSchema(schema);
        }
    }
}
