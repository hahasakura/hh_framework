package hh.acceptance.platform;

import hh.sso.application.Sso;
import hh.sso.application.SsoMigrations;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/**
 * P14 独立验收专用真实模块探针：使用真实 Sso + PostgreSQL 复核 EC332-P14-01
 * （双租户并发取消退出、重启后旧授权零复活、重放退出零副作用）。不记录任何会话密钥。
 */
public final class P14E2EProbe {
    private static final String P = "P";
    private static final String Q = "Q";
    private static final String PRINCIPAL = "same-phone-principal";
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final Instant T1 = T0.plusSeconds(5);
    private static final Instant T2 = T0.plusSeconds(10);

    private P14E2EProbe() {
    }

    private static String env(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static void expect(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    private static String safe(Throwable error) {
        String message = error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage());
        return message.replace('\t', ' ').replace('\r', ' ').replace('\n', ' ');
    }

    private static String line(String name, String status, String detail) {
        return name + "\t" + status + "\t" + detail.replace('\t', ' ').replace('\r', ' ').replace('\n', ' ');
    }

    public static void main(String[] args) throws Exception {
        String root = env("HH_P14_ROOT");
        String url = env("HH_P14_MIGRATOR_JDBC_URL");
        String user = env("HH_P14_MIGRATOR_USER");
        String password = env("HH_P14_MIGRATOR_PASSWORD");
        String reportPath = env("HH_P14_E2E_REPORT");
        String traceId = env("HH_P14_TRACE_ID");
        String schema = "p14_ec332_" + UUID.randomUUID().toString().replace("-", "").substring(0, 10);
        List<String> lines = new ArrayList<>();
        try {
            try (Connection connection = migrator(url, user, password); Statement statement = connection.createStatement()) {
                statement.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + user);
            }
            SsoMigrations.migrate(url, user, password, schema,
                    Path.of(root, "platform/identity/sso/src/main/resources/db/migration/iam").toString(), null);

            Map<String, String> accounts = Map.of(
                    P + "/" + PRINCIPAL, "ACTIVE",
                    Q + "/" + PRINCIPAL, "ACTIVE");
            Map<String, Long> versions = Map.of(
                    P + "/" + PRINCIPAL, 1L,
                    Q + "/" + PRINCIPAL, 1L);
            Sso.SessionPolicy policy = new Sso.SessionPolicy(Duration.ofMinutes(30), Duration.ofHours(8), 1);
            Sso sso = Sso.of(url, user, password, schema, policy,
                    (pool, principal) -> accounts.get(pool + "/" + principal),
                    (pool, principal) -> versions.get(pool + "/" + principal));

            // 双租户各自建立真实会话，同一手机号主体按池隔离。
            Sso.SessionGrant grantP = sso.authenticate(P, PRINCIPAL, 1, "bff-a-device", T0);
            Sso.SessionGrant grantQ = sso.authenticate(Q, PRINCIPAL, 1, "bff-b-device", T0);
            Sso.Verification beforeP = sso.verifySession(P, grantP.sessionSecret(), T1);
            Sso.Verification beforeQ = sso.verifySession(Q, grantQ.sessionSecret(), T1);
            expect(beforeP.allowed() && beforeQ.allowed(), "two tenant sessions must be active before logout");

            // 跨租户使用 P 的会话密钥访问 Q 必须拒绝且不产生撤销。
            boolean crossRejected;
            try {
                sso.revokeSession(Q, grantP.sessionSecret(), "LOGOUT", T1);
                crossRejected = false;
            } catch (Sso.SsoException error) {
                crossRejected = error.errorCode() == Sso.ErrorCode.NOT_FOUND;
            }
            expect(crossRejected, "cross-tenant session secret must be rejected");
            expect(sso.verifySession(P, grantP.sessionSecret(), T1).allowed(),
                    "cross-tenant rejection must not revoke P session");
            lines.add(line("tenants", "passed",
                    "trace_id=" + traceId + " pools=P,Q sessions=2 distinct tenant sessions active"));
            lines.add(line("cross_tenant_revoke_rejected", "passed",
                    "trace_id=" + traceId + " error=NOT_FOUND no_side_effect"));

            // 两租户并发取消退出（撤销各自会话）。
            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                CountDownLatch ready = new CountDownLatch(2);
                CountDownLatch start = new CountDownLatch(1);
                Future<Sso.SessionView> cancelP = pool.submit(() -> {
                    ready.countDown();
                    start.await(5, TimeUnit.SECONDS);
                    return sso.revokeSession(P, grantP.sessionSecret(), "LOGOUT", T1);
                });
                Future<Sso.SessionView> cancelQ = pool.submit(() -> {
                    ready.countDown();
                    start.await(5, TimeUnit.SECONDS);
                    return sso.revokeSession(Q, grantQ.sessionSecret(), "LOGOUT", T1);
                });
                expect(ready.await(5, TimeUnit.SECONDS), "concurrent workers not ready");
                start.countDown();
                Sso.SessionView viewP = cancelP.get(10, TimeUnit.SECONDS);
                Sso.SessionView viewQ = cancelQ.get(10, TimeUnit.SECONDS);
                expect("REVOKED".equals(viewP.state()) && "REVOKED".equals(viewQ.state()),
                        "both tenant sessions must be revoked");
                expect(T1.equals(viewP.revokedAt()) && T1.equals(viewQ.revokedAt()),
                        "both concurrent revocations must commit at the injected time");
                expect(!sso.verifySession(P, grantP.sessionSecret(), T1).allowed()
                                && !sso.verifySession(Q, grantQ.sessionSecret(), T1).allowed(),
                        "revoked sessions must be denied");
                lines.add(line("cancel", "passed",
                        "trace_id=" + traceId + " concurrent_revocations=2 revoked=P,Q"));
            } finally {
                pool.shutdownNow();
            }

            // 模拟重启：新实例仅依赖 PostgreSQL 权威状态，旧会话不得复活。
            Sso restarted = Sso.of(url, user, password, schema, policy,
                    (p, principal) -> accounts.get(p + "/" + principal),
                    (p, principal) -> versions.get(p + "/" + principal));
            Sso.Verification afterRestartP = restarted.verifySession(P, grantP.sessionSecret(), T2);
            Sso.Verification afterRestartQ = restarted.verifySession(Q, grantQ.sessionSecret(), T2);
            expect(!afterRestartP.allowed() && "REVOKED".equals(afterRestartP.reason()),
                    "P session must stay revoked after restart");
            expect(!afterRestartQ.allowed() && "REVOKED".equals(afterRestartQ.reason()),
                    "Q session must stay revoked after restart");
            lines.add(line("exit", "passed",
                    "trace_id=" + traceId + " restart_instance=fresh old_sessions=DENIED_REVOKED"));

            // 再次退出（重放）：保持已撤销状态与首次撤销时间，不新增审计/发件箱事件。
            int auditBefore = restarted.countRows("auth_audit");
            int outboxBefore = restarted.countRows("auth_audit_outbox");
            Sso.SessionView replayP = restarted.revokeSession(P, grantP.sessionSecret(), "LOGOUT", T2);
            Sso.SessionView replayQ = restarted.revokeSession(Q, grantQ.sessionSecret(), "LOGOUT", T2);
            int auditAfter = restarted.countRows("auth_audit");
            int outboxAfter = restarted.countRows("auth_audit_outbox");
            expect("REVOKED".equals(replayP.state()) && "REVOKED".equals(replayQ.state()),
                    "replayed logout must keep REVOKED state");
            expect(T1.equals(replayP.revokedAt()) && T1.equals(replayQ.revokedAt()),
                    "replayed logout must not change first revocation time");
            expect(auditAfter == auditBefore && outboxAfter == outboxBefore,
                    "replayed logout must not append audit or outbox rows");
            expect(!restarted.verifySession(P, grantP.sessionSecret(), T2).allowed()
                            && !restarted.verifySession(Q, grantQ.sessionSecret(), T2).allowed(),
                    "old authorizations must remain denied after replay");
            lines.add(line("replay", "passed",
                    "trace_id=" + traceId + " replay_revocations=2 state=REVOKED first_revoked_at_preserved=true"));
            lines.add(line("replay_zero_side_effects", "passed",
                    "trace_id=" + traceId + " audit_rows=" + auditAfter + " outbox_rows=" + outboxAfter
                            + " delta=0"));
        } catch (Throwable error) {
            lines.add(line("probe_error", "failed", safe(error)));
            Path target = Path.of(reportPath);
            if (target.getParent() != null) {
                Files.createDirectories(target.getParent());
            }
            Files.write(target, lines, StandardCharsets.UTF_8);
            error.printStackTrace();
            System.exit(1);
        } finally {
            try (Connection connection = migrator(url, user, password); Statement statement = connection.createStatement()) {
                statement.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
            } catch (Exception ignored) {
                // 清理失败不掩盖主断言
            }
        }
        Path target = Path.of(reportPath);
        if (target.getParent() != null) {
            Files.createDirectories(target.getParent());
        }
        Files.write(target, lines, StandardCharsets.UTF_8);
    }

    private static Connection migrator(String url, String user, String password) throws Exception {
        Properties properties = new Properties();
        properties.setProperty("user", user);
        properties.setProperty("password", password);
        return DriverManager.getConnection(url, properties);
    }
}
