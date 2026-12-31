package hh.serviceaccounts.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.serviceaccounts.application.ServiceAccounts.Audit;
import hh.serviceaccounts.application.ServiceAccounts.ClientSpec;
import hh.serviceaccounts.application.ServiceAccounts.Registry;
import hh.serviceaccounts.application.ServiceAccounts.ServiceAccountException;
import hh.serviceaccounts.application.ServiceAccounts.ServicePrincipal;
import hh.serviceaccounts.application.ServiceAccounts.TokenResponse;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;

/** H10 独立机器身份与最小范围集成测试：登记、OI07 客户端凭据、跨副本轮换/停用、受众/范围/动作与表面拒绝。 */
class ServiceAccountsTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final byte[] KEY = "test-signing-key-not-production".getBytes();

    private Registry registry;
    private ServiceAccounts replicaA;
    private ServiceAccounts replicaB;
    private String secret;

    @BeforeEach
    void setUp() {
        registry = new Registry(KEY);
        replicaA = new ServiceAccounts(registry, "https://auth.hh.test", "https://auth.hh.test/oauth2/token", Duration.ofMinutes(10), 4);
        replicaB = new ServiceAccounts(registry, "https://auth.hh.test", "https://auth.hh.test/oauth2/token", Duration.ofMinutes(10), 4);
        secret = "s3cr3t-" + System.nanoTime();
        replicaA.register(spec("svc-orders", secret, Set.of("orders-api"), Set.of("orders.read", "orders.write"),
                Set.of("orders.list", "orders.get"), "key-v1", false, false), Duration.ofDays(30));
    }

    private static ClientSpec spec(String id, String secret, Set<String> aud, Set<String> scopes, Set<String> actions,
                                   String keyRef, boolean interactive, boolean userAgent) {
        return new ClientSpec(id, ServiceAccounts.hashSecret(secret), aud, scopes, actions, keyRef,
                T0.plus(Duration.ofDays(365)), interactive, userAgent);
    }

    private static void assertReason(String expected, Executable call) {
        try {
            call.execute();
        } catch (ServiceAccountException error) {
            assertEquals(expected, error.reason());
            return;
        } catch (Throwable other) {
            throw new AssertionError("unexpected exception", other);
        }
        throw new AssertionError("expected ServiceAccountException " + expected);
    }

    private String issue(ServiceAccounts replica, String client, String secretValue, String audience, String scope) {
        return replica.token("client_credentials", client, secretValue, audience, scope, T0).accessToken();
    }

    @Test
    void ac01OnlyConfidentialMachineClientGetsRegisteredScopeServiceToken() {
        TokenResponse res = replicaA.token("client_credentials", "svc-orders", secret, "orders-api", "orders.read", T0);
        assertEquals("Bearer", res.tokenType());
        assertNotNull(res.accessToken());
        assertEquals("orders.read", res.scope());
        assertEquals(600, res.expiresIn());
        // 用户令牌/用户代理不能替代服务身份
        String fakeUserJwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6ImF0K2p3dCJ9."
                + java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(
                        "{\"iss\":\"https://auth.hh.test\",\"aud\":\"orders-api\",\"client_id\":\"svc-orders\",\"token_use\":\"user\",\"scope\":\"orders.read\",\"exp\":1900000000,\"ver\":1}"
                                .getBytes(java.nio.charset.StandardCharsets.UTF_8)) + ".bad";
        assertReason("WRONG_TOKEN_TYPE", () -> replicaA.authorize(fakeUserJwt, "orders-api", "orders.read", "orders.list", T0));
        // 交互或用户代理客户端不允许登记
        assertReason("INTERACTIVE_FORBIDDEN", () -> replicaA.register(spec("web-login", secret, Set.of("orders-api"),
                Set.of("orders.read"), Set.of("orders.list"), "key-x", true, false), Duration.ofDays(1)));
        assertReason("INTERACTIVE_FORBIDDEN", () -> replicaA.register(spec("agent-proxy", secret, Set.of("orders-api"),
                Set.of("orders.read"), Set.of("orders.list"), "key-x", false, true), Duration.ofDays(1)));
        assertReason("UNSUPPORTED_GRANT_TYPE", () -> replicaA.token("authorization_code", "svc-orders", secret, "orders-api", "orders.read", T0));
        assertReason("SCOPE_FORBIDDEN", () -> replicaA.register(spec("svc-admin", secret, Set.of("orders-api"),
                Set.of("orders.read"), Set.of("user.manage"), "key-y", false, false), Duration.ofDays(1)));
    }

    @Test
    void ac02RotationAndDisableTakeEffectAcrossReplicasAndRejectOldCredentialsAndWrongAudience() {
        String oldToken = issue(replicaA, "svc-orders", secret, "orders-api", "orders.read");
        ServicePrincipal principal = replicaB.authorize(oldToken, "orders-api", "orders.read", "orders.list", T0.plusSeconds(1));
        assertEquals("svc-orders", principal.clientId());
        assertEquals(1, principal.version());
        // 轮换：旧秘密拒绝，新秘密可用且旧令牌（旧版本）跨副本立即失效
        String newSecret = "rotated-" + System.nanoTime();
        replicaA.rotate("ops-admin", "svc-orders", ServiceAccounts.hashSecret(newSecret), "key-v2");
        assertReason("INVALID_CLIENT", () -> replicaB.token("client_credentials", "svc-orders", secret, "orders-api", "orders.read", T0.plusSeconds(2)));
        String newToken = issue(replicaB, "svc-orders", newSecret, "orders-api", "orders.read");
        assertReason("REVOKED_VERSION", () -> replicaA.authorize(oldToken, "orders-api", "orders.read", "orders.list", T0.plusSeconds(3)));
        assertEquals(2, replicaB.authorize(newToken, "orders-api", "orders.read", "orders.list", T0.plusSeconds(3)).version());
        // 错误受众拒绝
        assertReason("AUDIENCE_NOT_ALLOWED", () -> replicaA.token("client_credentials", "svc-orders", newSecret, "billing-api", "orders.read", T0));
        assertReason("AUDIENCE_MISMATCH", () -> replicaA.authorize(newToken, "billing-api", "orders.read", "orders.list", T0.plusSeconds(4)));
        // 停用跨副本生效，新令牌签发与旧令牌校验均拒绝；不能打开用户管理页面
        replicaB.disable("ops-admin", "svc-orders");
        assertReason("CLIENT_DISABLED", () -> replicaA.token("client_credentials", "svc-orders", newSecret, "orders-api", "orders.read", T0.plusSeconds(5)));
        assertReason("CLIENT_DISABLED", () -> replicaA.authorize(newToken, "orders-api", "orders.read", "orders.list", T0.plusSeconds(5)));
        assertReason("SURFACE_FORBIDDEN", () -> replicaA.openUserManagementPage(newToken, T0.plusSeconds(5)));
        // 审计脱敏：记录版本/状态变化，不包含秘密或令牌原文
        List<Audit> audits = replicaA.audits("svc-orders");
        assertTrue(audits.stream().anyMatch(a -> a.event().equals("ROTATE") && a.version() == 2 && a.keyRef().equals("key-v2")));
        assertTrue(audits.stream().anyMatch(a -> a.event().equals("DISABLE") && a.status().equals("DISABLED")));
        assertTrue(audits.stream().noneMatch(a -> a.toString().contains(secret) || a.toString().contains(newSecret)));
    }

    @Test
    void ac03RegisteredActionAllowedAndAudienceScopeDisableUserCredentialRejected() {
        String token = issue(replicaA, "svc-orders", secret, "orders-api", "orders.read orders.write");
        ServicePrincipal ok = replicaB.authorize(token, "orders-api", "orders.read", "orders.list", T0.plusSeconds(1));
        assertEquals(Set.of("orders.read", "orders.write"), ok.scopes());
        assertTrue(ok.actions().contains("orders.get"));
        // 未登记动作/超范围/改受众/停用均拒绝
        assertReason("ACTION_NOT_ALLOWED", () -> replicaB.authorize(token, "orders-api", "orders.read", "orders.delete", T0.plusSeconds(1)));
        assertReason("SCOPE_NOT_ALLOWED", () -> replicaA.token("client_credentials", "svc-orders", secret, "orders-api", "orders.read billing.read", T0));
        assertReason("SCOPE_NOT_ALLOWED", () -> replicaB.authorize(token, "orders-api", "billing.read", "orders.list", T0.plusSeconds(1)));
        assertReason("AUDIENCE_NOT_ALLOWED", () -> replicaA.token("client_credentials", "svc-orders", secret, "other-aud", "orders.read", T0));
        assertReason("ACTION_NOT_ALLOWED", () -> replicaB.authorize(token, "orders-api", "orders.read", "user.manage", T0.plusSeconds(1)));
        // 用户凭据不能替代机器凭据：错误秘密、错误授权类型与用户令牌均拒绝
        assertReason("INVALID_CLIENT", () -> replicaA.token("client_credentials", "svc-orders", "wrong-secret", "orders-api", "orders.read", T0));
        assertReason("UNSUPPORTED_GRANT_TYPE", () -> replicaA.token("password", "svc-orders", secret, "orders-api", "orders.read", T0));
        assertReason("WRONG_TOKEN_TYPE", () -> replicaB.authorize("eyJhbGciOiJIUzI1NiIsInR5cCI6ImF0K2p3dCJ9.eyJ0b2tlbl91c2UiOiJ1c2VyIn0.bad", "orders-api", "orders.read", "orders.list", T0));
        replicaA.disable("ops-admin", "svc-orders");
        assertReason("CLIENT_DISABLED", () -> replicaB.authorize(token, "orders-api", "orders.read", "orders.get", T0.plusSeconds(2)));
    }

    @Test
    void oi07TokenEndpointClientCredentialsMinimalScopeAndSanitizedAudit() {
        TokenResponse res = replicaA.token("client_credentials", "svc-orders", secret, "orders-api", "orders.read", T0);
        String[] parts = res.accessToken().split("\\.");
        assertEquals(3, parts.length);
        String payload = new String(java.util.Base64.getUrlDecoder().decode(parts[1]), java.nio.charset.StandardCharsets.UTF_8);
        assertTrue(payload.contains("\"token_use\":\"service\""));
        assertTrue(payload.contains("\"aud\":\"orders-api\""));
        assertTrue(payload.contains("\"scope\":\"orders.read\""));
        assertTrue(!payload.contains(secret));
        // 越权 scope、错误受众、未知客户端均拒绝且不签发令牌
        assertReason("SCOPE_NOT_ALLOWED", () -> replicaA.token("client_credentials", "svc-orders", secret, "orders-api", "orders.read profile", T0));
        assertReason("AUDIENCE_NOT_ALLOWED", () -> replicaA.token("client_credentials", "svc-orders", secret, "billing-api", "orders.read", T0));
        assertReason("INVALID_CLIENT", () -> replicaA.token("client_credentials", "svc-unknown", secret, "orders-api", "orders.read", T0));
        assertReason("UNSUPPORTED_GRANT_TYPE", () -> replicaA.token("refresh_token", "svc-orders", secret, "orders-api", "orders.read", T0));
        List<Audit> audits = replicaA.audits("svc-orders");
        assertTrue(audits.stream().anyMatch(a -> a.event().equals("TOKEN_ISSUED") && a.status().equals("ACTIVE")));
        assertTrue(audits.stream().anyMatch(a -> a.event().equals("TOKEN_DENIED") && a.status().equals("SCOPE_NOT_ALLOWED")));
        assertTrue(audits.stream().anyMatch(a -> a.event().equals("TOKEN_DENIED") && a.status().equals("AUDIENCE_NOT_ALLOWED")));
        assertTrue(audits.stream().noneMatch(a -> a.toString().contains(res.accessToken()) || a.toString().contains(secret)));
    }
}
