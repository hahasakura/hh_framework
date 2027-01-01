package hh.platformsdk.api;

import static org.junit.jupiter.api.Assertions.*;
import hh.platformsdk.api.PlatformClient.ApiResult;
import hh.platformsdk.api.PlatformClient.PublicConfig;
import hh.platformsdk.api.PlatformClient.SdkException;
import hh.platformsdk.api.PlatformClient.ServerSecrets;
import hh.platformsdk.api.PlatformClient.Transport;
import hh.platformsdk.api.PlatformClient.UserContext;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class PlatformClientTest {
    static final class FakeTransport implements Transport {
        final AtomicInteger tokenCalls = new AtomicInteger();
        volatile int logoutCalls = 0;
        @Override public Map<String, String> queryRestricted(String accessToken, String queryId, Map<String, String> params) {
            return Map.of("queryId", queryId, "tenant", params.getOrDefault("tenant", "none"), "rows", "2");
        }
        @Override public Map<String, String> confirmDuplicateFile(String accessToken, String digest, boolean confirmed) {
            return Map.of("digest", digest, "confirmed", String.valueOf(confirmed), "status", confirmed ? "DUPLICATE_CONFIRMED" : "CANCELLED");
        }
        @Override public synchronized Map<String, String> tokenRequest(Map<String, String> form) {
            int n = tokenCalls.incrementAndGet();
            try { Thread.sleep(80); } catch (InterruptedException ignored) { }
            if ("refresh_token".equals(form.get("grant_type"))) {
                return Map.of("access_token", "at-" + n, "refresh_token", "rt-" + n, "expires_in", "300");
            }
            assertEquals("authorization_code", form.get("grant_type"));
            assertEquals("S256", form.get("code_challenge_method"));
            assertNotNull(form.get("code_verifier"));
            return Map.of("access_token", "at-" + n, "refresh_token", "rt-" + n, "expires_in", "300");
        }
        @Override public void logout(String refreshToken) { logoutCalls++; }
        Map<String, String> directQuery(String queryId, Map<String, String> params) {
            return Map.of("queryId", queryId, "tenant", params.getOrDefault("tenant", "none"), "rows", "2");
        }
        Map<String, String> directConfirm(String digest, boolean confirmed) {
            return Map.of("digest", digest, "confirmed", String.valueOf(confirmed), "status", confirmed ? "DUPLICATE_CONFIRMED" : "CANCELLED");
        }
    }
    private static void expectReason(String reason, Runnable call) {
        try { call.run(); } catch (SdkException e) { assertEquals(reason, e.reason()); return; }
        throw new AssertionError("expected " + reason);
    }
    @Test void ac01Test070Ac01PublishedPackageOnlyRestrictedQueryAndDuplicateConfirmMatchDirectApi(){
        FakeTransport fake = new FakeTransport();
        PlatformClient client = new PlatformClient(fake);
        Map<String, String> params = Map.of("tenant", "tenant-a", "limit", "20");
        ApiResult sdkQuery = client.restrictedQuery("at-1", "orders.list", params);
        assertEquals(new ApiResult(200, fake.directQuery("orders.list", params)), sdkQuery);
        ApiResult sdkConfirm = client.confirmDuplicateFile("at-1", "sha256:abc", true);
        assertEquals(new ApiResult(200, fake.directConfirm("sha256:abc", true)), sdkConfirm);
        assertTrue(PlatformClient.PUBLICATION_COORDINATES.contains("hh-platform-sdk:1.0.0"));
    }
    @Test void ac02Test070Ac02BffFlowPkceS256CsrfSingleFlightRefreshLogoutAndServerSecretsOnly() throws Exception {
        FakeTransport fake = new FakeTransport();
        PlatformClient client = new PlatformClient(fake);
        PublicConfig config = new PublicConfig("https://issuer.hh.test", "client-web", "https://app.hh.test/callback", "openid profile");
        ServerSecrets secrets = new ServerSecrets("server-only-secret");
        assertEquals(43, PlatformClient.pkceS256("abc").length());
        assertFalse(PlatformClient.pkceS256("abc").contains("="));
        Map<String, String> login = client.startLogin(config, secrets, "state-1");
        assertEquals("S256", login.get("codeChallengeMethod"));
        assertTrue(login.get("authorizeUrl").contains("code_challenge_method=S256"));
        expectReason("CSRF_STATE_INVALID", () -> client.handleCallback(config, secrets, "state-x", "code-1"));
        Map<String, String> token = client.handleCallback(config, secrets, "state-1", "code-1");
        assertEquals("at-1", token.get("access_token"));
        assertFalse(token.containsKey("client_secret"));
        expectReason("CSRF_STATE_INVALID", () -> client.handleCallback(config, secrets, "state-1", "code-1"));
        int before = fake.tokenCalls.get();
        ExecutorService pool = Executors.newFixedThreadPool(4);
        CountDownLatch start = new CountDownLatch(1);
        List<Future<Map<String, String>>> futures = new ArrayList<>();
        for (int i = 0; i < 4; i++) {
            futures.add(pool.submit(() -> { start.await(); return client.refresh(config, secrets); }));
        }
        start.countDown();
        for (Future<Map<String, String>> f : futures) {
            Map<String, String> res = f.get();
            assertNotNull(res.get("access_token"));
            assertFalse(res.containsKey("client_secret"));
        }
        pool.shutdownNow();
        assertEquals(1, fake.tokenCalls.get() - before);
        assertTrue(client.hasSession());
        client.logout(config, secrets);
        assertEquals(1, fake.logoutCalls);
        assertFalse(client.hasSession());
        expectReason("SECRET_IN_PUBLIC_CONFIG", () -> PlatformClient.validatePublicConfig(new PublicConfig("https://issuer.hh.test?client_secret=x", "c", "r", "s"), secrets));
        expectReason("SERVER_SECRET_REQUIRED", () -> PlatformClient.validatePublicConfig(config, new ServerSecrets("")));
    }
    @Test void ac03Test070Ac03MissingTrustedUserContextRejectedNoMachineFallbackAndUnverifiedClientHeadersRejected(){
        FakeTransport fake = new FakeTransport();
        PlatformClient client = new PlatformClient(fake);
        expectReason("USER_CONTEXT_REQUIRED", () -> client.userQuery(null, "orders.list", Map.of()));
        expectReason("USER_CONTEXT_REQUIRED", () -> client.userQuery(new UserContext("u1", false, "at-1"), "orders.list", Map.of()));
        ApiResult ok = client.userQuery(new UserContext("u1", true, "at-1"), "orders.list", Map.of("tenant", "t1"));
        assertEquals(200, ok.status());
        expectReason("UNVERIFIED_CLIENT_IDENTITY_HEADER", () -> client.userQueryWithClientHeaders(
            new UserContext("u1", true, "at-1"), Map.of("X-User-Id", "admin"), "orders.list", Map.of()));
        expectReason("UNVERIFIED_CLIENT_IDENTITY_HEADER", () -> client.userQueryWithClientHeaders(
            new UserContext("u1", true, "at-1"), Map.of("X-Forwarded-User", "admin"), "orders.list", Map.of()));
        assertEquals(200, client.userQueryWithClientHeaders(new UserContext("u1", true, "at-1"), Map.of("X-Trace-Id", "trace-1"), "orders.list", Map.of()).status());
    }
}
