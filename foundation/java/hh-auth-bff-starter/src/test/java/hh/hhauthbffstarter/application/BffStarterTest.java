package hh.hhauthbffstarter.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.hhauthbffstarter.application.BffSession.InMemorySessionStore;
import hh.hhauthbffstarter.application.BffSession.RenewalDecision;
import hh.hhauthbffstarter.application.BffSession.SessionRenewalPort;
import hh.hhauthbffstarter.application.BffStarter.Config;
import hh.hhauthbffstarter.application.BffStarter.PoolConfig;
import hh.hhauthbffstarter.application.BffStarter.Response;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/** P02 同源 BFF Starter 真实 HTTP 联调测试：独立 OIDC 客户端、登录事务、PKCE/iss/nonce 拒绝矩阵、Cookie/CSRF/代理白名单与无泄漏。 */
class BffStarterTest {
    private static StubOidcProvider provider;
    private static final HttpClient HTTP = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(5)).followRedirects(HttpClient.Redirect.NEVER).build();
    private static final Instant NOW = Instant.now().truncatedTo(ChronoUnit.SECONDS);
    private static final String PUBLIC_ORIGIN = "https://bff.example.invalid";
    private static final String TRUSTED_REMOTE = "198.51.100.7";
    private static final String PROXY_REMOTE = "127.0.0.1";

    @BeforeAll
    static void startProvider() throws Exception {
        provider = new StubOidcProvider();
    }

    @AfterAll
    static void stopProvider() {
        provider.close();
    }

    private static Config config() {
        Map<String, PoolConfig> pools = new LinkedHashMap<>();
        pools.put("p", new PoolConfig("p", provider.issuer("p"), "bff-p", "secret-p-for-bff", "/bff/p/callback"));
        pools.put("q", new PoolConfig("q", provider.issuer("q"), "bff-q", "secret-q-for-bff", "/bff/q/callback"));
        return new Config(PUBLIC_ORIGIN, pools, Set.of(PROXY_REMOTE),
                Set.of("bff.example.invalid", "bff-internal.example.invalid"),
                Set.of(PUBLIC_ORIGIN), Set.of("/", "/workspace", "/orders", "/profile"),
                Duration.ofSeconds(1800), Duration.ofSeconds(300));
    }

    private static final class RecordingRenewal implements SessionRenewalPort {
        volatile RenewalDecision next = RenewalDecision.keep();
        volatile int calls;

        @Override
        public RenewalDecision renew(BffSession session, Instant now) {
            calls++;
            return next;
        }
    }

    private static HttpResponse<String> get(String url) throws Exception {
        return HTTP.send(HttpRequest.newBuilder(URI.create(url)).GET().build(),
                HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
    }

    private static HttpResponse<String> postForm(String url, String authorization, Map<String, String> form) throws Exception {
        StringBuilder body = new StringBuilder();
        for (Map.Entry<String, String> entry : form.entrySet()) {
            if (body.length() > 0) {
                body.append('&');
            }
            body.append(StubOidcProvider.enc(entry.getKey())).append('=').append(StubOidcProvider.enc(entry.getValue()));
        }
        HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(url))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .POST(HttpRequest.BodyPublishers.ofString(body.toString(), StandardCharsets.UTF_8));
        if (authorization != null) {
            builder.header("Authorization", authorization);
        }
        return HTTP.send(builder.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
    }

    private static String basic(String clientId, String secret) {
        return "Basic " + Base64.getEncoder().encodeToString((clientId + ":" + secret).getBytes(StandardCharsets.UTF_8));
    }

    private static Map<String, String> queryOf(String url) {
        int q = url.indexOf('?');
        return StubOidcProvider.parseQuery(q < 0 ? "" : url.substring(q + 1));
    }

    private static String withLogin(String authUrl, String login, String password) {
        return authUrl + "&login=" + StubOidcProvider.enc(login) + "&password=" + StubOidcProvider.enc(password);
    }

    private static String authorizeUrl(String poolId, String login, String password, String challenge, String method,
                                       String nonce, String state, String redirectUri) {
        StubOidcProvider.Pool pool = provider.pool(poolId);
        Map<String, String> params = new LinkedHashMap<>();
        params.put("response_type", "code");
        params.put("client_id", pool.clientId);
        params.put("redirect_uri", redirectUri == null ? pool.redirectUri : redirectUri);
        params.put("scope", "openid profile");
        params.put("state", state);
        params.put("nonce", nonce);
        if (challenge != null) {
            params.put("code_challenge", challenge);
        }
        if (method != null) {
            params.put("code_challenge_method", method);
        }
        params.put("login", login);
        params.put("password", password);
        StringBuilder out = new StringBuilder(provider.issuer(poolId) + "/oauth2/authorize?");
        boolean first = true;
        for (Map.Entry<String, String> entry : params.entrySet()) {
            if (!first) {
                out.append('&');
            }
            first = false;
            out.append(StubOidcProvider.enc(entry.getKey())).append('=').append(StubOidcProvider.enc(entry.getValue()));
        }
        return out.toString();
    }

    private static Map<String, String> freshCallbackQuery(BffStarter starter, String poolId, String login, String password) throws Exception {
        Response begin = starter.beginLogin(poolId, "/workspace", NOW);
        assertEquals(302, begin.status());
        HttpResponse<String> auth = get(withLogin(begin.headers().get("Location"), login, password));
        assertEquals(302, auth.statusCode());
        return queryOf(auth.headers().firstValue("Location").orElseThrow());
    }

    private static Response loginFlow(BffStarter starter, String poolId, String login, String password, String returnTo,
                                      Instant now) throws Exception {
        Response begin = starter.beginLogin(poolId, returnTo, now);
        assertEquals(302, begin.status(), begin.body());
        HttpResponse<String> auth = get(withLogin(begin.headers().get("Location"), login, password));
        assertEquals(302, auth.statusCode());
        Map<String, String> query = queryOf(auth.headers().firstValue("Location").orElseThrow());
        return starter.callback(poolId, query, now.plusSeconds(2));
    }

    private static String cookiePair(Response response) {
        String setCookie = response.headers().get("Set-Cookie");
        assertNotNull(setCookie);
        return setCookie.split(";", 2)[0];
    }

    private static String sid(Response response) {
        return cookiePair(response).substring("HH_SID=".length());
    }

    // ---------- AC01 ----------

    @Test
    void ac01IndependentOidcClientVerifiesBothPoolsDiscoverySignatureUserInfoAndRejectsBadCredentials() throws Exception {
        OidcClient client = new OidcClient();
        String pIdToken = null;
        for (String[] fixture : new String[][]{{"p", "alice", "good-alice", "p-alice", "Alice P"},
                {"q", "carol", "good-carol", "q-carol", "Carol Q"}}) {
            String poolId = fixture[0];
            StubOidcProvider.Pool pool = provider.pool(poolId);
            OidcClient.Discovery discovery = client.discover(provider.issuer(poolId));
            assertEquals(provider.issuer(poolId), discovery.issuer());
            assertTrue(discovery.authorizationEndpoint().endsWith("/oauth2/authorize"));
            assertTrue(discovery.tokenEndpoint().endsWith("/oauth2/token"));
            assertTrue(discovery.userinfoEndpoint().endsWith("/oauth2/userinfo"));
            assertTrue(discovery.jwksUri().endsWith("/oauth2/jwks"));
            String verifier = "independent-verifier-" + "x".repeat(30);
            String challenge = StubOidcProvider.b64(StubOidcProvider.sha256(verifier));
            String nonce = "nonce-ind-" + poolId;
            String state = "state-ind-" + poolId;
            HttpResponse<String> auth = get(authorizeUrl(poolId, fixture[1], fixture[2], challenge, "S256", nonce, state,
                    pool.redirectUri));
            assertEquals(302, auth.statusCode());
            Map<String, String> callback = queryOf(auth.headers().firstValue("Location").orElseThrow());
            assertEquals(provider.issuer(poolId), callback.get("iss"));
            assertEquals(state, callback.get("state"));
            assertFalse(callback.containsKey("error"));
            assertNotNull(callback.get("code"));
            OidcClient.TokenResponse tokens = client.exchangeCode(discovery, pool.clientId, pool.clientSecret,
                    callback.get("code"), pool.redirectUri, verifier);
            assertEquals("Bearer", tokens.tokenType());
            assertTrue(tokens.expiresIn() > 0);
            Map<String, Object> claims = client.verifyIdToken(tokens.idToken(), discovery, pool.clientId, nonce, NOW);
            assertEquals(fixture[3], claims.get("sub"));
            assertEquals(provider.issuer(poolId), claims.get("iss"));
            assertEquals(pool.clientId, claims.get("aud"));
            assertEquals(nonce, claims.get("nonce"));
            OidcClient.UserInfo info = client.userinfo(discovery, tokens.accessToken());
            assertEquals(fixture[3], info.sub());
            assertEquals(fixture[4], info.name());
            if ("p".equals(poolId)) {
                pIdToken = tokens.idToken();
            }
        }
        // 跨池验签：池 P 的 ID Token 不能通过池 Q 的发现文档与公钥校验
        OidcClient.Discovery discoveryQ = client.discover(provider.issuer("q"));
        String pToken = pIdToken;
        OidcClient.OidcException cross = assertThrows(OidcClient.OidcException.class,
                () -> client.verifyIdToken(pToken, discoveryQ, "bff-p", "nonce-ind-p", NOW));
        assertTrue(cross.reason().startsWith("TOKEN_"));
        // 错误密码被拒：授权端点重定向 error=access_denied 且不签发授权码
        StubOidcProvider.Pool p = provider.pool("p");
        String challenge = StubOidcProvider.b64(StubOidcProvider.sha256("verifier-" + "z".repeat(40)));
        HttpResponse<String> wrongPassword = get(authorizeUrl("p", "alice", "wrong-password", challenge, "S256", "n",
                "s", p.redirectUri));
        assertEquals(302, wrongPassword.statusCode());
        Map<String, String> denied = queryOf(wrongPassword.headers().firstValue("Location").orElseThrow());
        assertEquals("access_denied", denied.get("error"));
        assertFalse(denied.containsKey("code"));
        // 跨池凭据被拒：池 P 用户 alice 无法在池 Q 登录
        HttpResponse<String> crossPool = get(authorizeUrl("q", "alice", "good-alice", challenge, "S256", "n", "s",
                provider.pool("q").redirectUri));
        assertEquals(302, crossPool.statusCode());
        Map<String, String> crossDenied = queryOf(crossPool.headers().firstValue("Location").orElseThrow());
        assertEquals("access_denied", crossDenied.get("error"));
        assertFalse(crossDenied.containsKey("code"));
    }

    @Test
    void ac01BrowserLoginReturnsAllowedEntryCallbackNoCodeAndExpiredSessionDenied() throws Exception {
        InMemorySessionStore sessions = new InMemorySessionStore();
        RecordingRenewal renewal = new RecordingRenewal();
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, renewal);
        Response done = loginFlow(starter, "p", "alice", "good-alice", "/workspace/orders?tab=1", NOW);
        assertEquals(302, done.status(), done.body());
        // 真实浏览器登录回到允许的原始入口：回调后地址无授权码、state、nonce 或 iss
        assertEquals("/workspace/orders?tab=1", done.headers().get("Location"));
        assertFalse(done.headers().get("Location").contains("code="));
        assertFalse(done.headers().get("Location").contains("state="));
        assertFalse(done.headers().get("Location").contains("iss="));
        String setCookie = done.headers().get("Set-Cookie");
        assertTrue(setCookie.startsWith("HH_SID="));
        assertTrue(setCookie.contains("HttpOnly"));
        assertTrue(setCookie.contains("Secure"));
        assertTrue(setCookie.contains("SameSite=Lax"));
        assertTrue(setCookie.contains("Path=/"));
        assertTrue(setCookie.contains("Max-Age=1800"));
        assertEquals(1, sessions.size());
        String cookie = cookiePair(done);
        Response session = starter.api(cookie, "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(5));
        assertEquals(200, session.status());
        assertTrue(session.body().contains("\"subject\":\"p-alice\""));
        assertTrue(session.body().contains("\"poolId\":\"p\""));
        assertFalse(session.body().toLowerCase().contains("token"));
        assertTrue(renewal.calls >= 1, "预置 H09 续期协同端口必须先被接入");
        // 到期前 1 秒可访问；到期时刻及之后会话不可访问受限接口
        Instant expiry = sessions.find(sid(done)).orElseThrow().expiresAt();
        Response beforeExpiry = starter.api(cookie, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE, expiry.minusSeconds(1));
        assertEquals(200, beforeExpiry.status());
        Response expired = starter.api(cookie, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE, expiry);
        assertEquals(401, expired.status());
        assertTrue(expired.body().contains("SESSION_EXPIRED"));
        assertEquals(0, sessions.size());
        Response after = starter.api(cookie, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE, expiry.plusSeconds(1));
        assertEquals(401, after.status());
        // H09 续期端口返回 RENEW：延长到新到期时间后可继续访问，超出后仍拒绝
        InMemorySessionStore renewSessions = new InMemorySessionStore();
        RecordingRenewal renewDecision = new RecordingRenewal();
        BffStarter renewStarter = new BffStarter(config(), new OidcClient(), renewSessions, renewDecision);
        Response login2 = loginFlow(renewStarter, "p", "bob", "good-bob", "/orders", NOW);
        assertEquals(302, login2.status());
        renewDecision.next = RenewalDecision.renew(NOW.plusSeconds(2400));
        Response renewed = renewStarter.api(cookiePair(login2), "GET", "/api/orders", Map.of(), TRUSTED_REMOTE,
                NOW.plusSeconds(1800));
        assertEquals(200, renewed.status());
        assertTrue(renewed.body().contains("p-bob"));
        Response beyond = renewStarter.api(cookiePair(login2), "GET", "/api/orders", Map.of(), TRUSTED_REMOTE,
                NOW.plusSeconds(2401));
        assertEquals(401, beyond.status());
    }

    @Test
    void ac01ParallelLoginTransactionsIsolated() throws Exception {
        InMemorySessionStore sessions = new InMemorySessionStore();
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, new RecordingRenewal());
        Response beginAlice = starter.beginLogin("p", "/workspace", NOW);
        Response beginBob = starter.beginLogin("p", "/orders", NOW);
        Response beginCarol = starter.beginLogin("q", "/profile", NOW);
        List<String> locations = List.of(beginAlice.headers().get("Location"), beginBob.headers().get("Location"),
                beginCarol.headers().get("Location"));
        Set<String> states = new java.util.HashSet<>();
        Set<String> nonces = new java.util.HashSet<>();
        Set<String> challenges = new java.util.HashSet<>();
        for (String location : locations) {
            Map<String, String> params = queryOf(location);
            assertEquals("code", params.get("response_type"));
            assertEquals("S256", params.get("code_challenge_method"));
            states.add(params.get("state"));
            nonces.add(params.get("nonce"));
            challenges.add(params.get("code_challenge"));
        }
        // 三个并行登录事务的 state、nonce、PKCE 挑战互不相同
        assertEquals(3, states.size());
        assertEquals(3, nonces.size());
        assertEquals(3, challenges.size());
        // 乱序完成回调：carol(q) → bob(p) → alice(p)，各自回到自己的入口且会话身份隔离
        Response q = starter.callback("q", queryOf(get(withLogin(beginCarol.headers().get("Location"), "carol", "good-carol")).headers().firstValue("Location").orElseThrow()), NOW.plusSeconds(2));
        Response b = starter.callback("p", queryOf(get(withLogin(beginBob.headers().get("Location"), "bob", "good-bob")).headers().firstValue("Location").orElseThrow()), NOW.plusSeconds(3));
        Response a = starter.callback("p", queryOf(get(withLogin(beginAlice.headers().get("Location"), "alice", "good-alice")).headers().firstValue("Location").orElseThrow()), NOW.plusSeconds(4));
        assertEquals("/profile", q.headers().get("Location"));
        assertEquals("/orders", b.headers().get("Location"));
        assertEquals("/workspace", a.headers().get("Location"));
        assertEquals(3, sessions.size());
        assertEquals(3, Set.of(sid(q), sid(b), sid(a)).size());
        assertTrue(starter.api(cookiePair(q), "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(5)).body().contains("q-carol"));
        assertTrue(starter.api(cookiePair(b), "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(5)).body().contains("p-bob"));
        assertTrue(starter.api(cookiePair(a), "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(5)).body().contains("p-alice"));
        assertNotEquals(sid(a), sid(b));
    }

    // ---------- AC02 ----------

    @Test
    void ac02AuthorizationProtocolRejectionsAtProviderAndBffNeverCreateSession() throws Exception {
        StubOidcProvider.Pool p = provider.pool("p");
        String verifier = "raw-verifier-" + "y".repeat(40);
        String challenge = StubOidcProvider.b64(StubOidcProvider.sha256(verifier));
        // 1) 缺少挑战
        HttpResponse<String> noChallenge = get(authorizeUrl("p", "alice", "good-alice", null, null, "n1", "s1", p.redirectUri));
        assertEquals(302, noChallenge.statusCode());
        Map<String, String> noChallengeQuery = queryOf(noChallenge.headers().firstValue("Location").orElseThrow());
        assertEquals("invalid_request", noChallengeQuery.get("error"));
        assertFalse(noChallengeQuery.containsKey("code"));
        // 2) plain 挑战
        HttpResponse<String> plain = get(authorizeUrl("p", "alice", "good-alice", challenge, "plain", "n2", "s2", p.redirectUri));
        assertEquals(302, plain.statusCode());
        Map<String, String> plainQuery = queryOf(plain.headers().firstValue("Location").orElseThrow());
        assertEquals("invalid_request", plainQuery.get("error"));
        assertFalse(plainQuery.containsKey("code"));
        // 3) 未登记回调：授权服务器本地拒绝，不重定向、不签发授权码
        HttpResponse<String> unregistered = get(authorizeUrl("p", "alice", "good-alice", challenge, "S256", "n3", "s3",
                "https://evil.example/callback"));
        assertEquals(400, unregistered.statusCode());
        assertTrue(unregistered.headers().firstValue("Location").isEmpty());
        assertTrue(unregistered.body().contains("invalid_request"));
        // 4) 授权码用例：缺 verifier → invalid_request；错误 verifier → invalid_grant；正确 verifier 成功一次；重复使用拒绝
        HttpResponse<String> auth = get(authorizeUrl("p", "alice", "good-alice", challenge, "S256", "n4", "s4", p.redirectUri));
        String code = queryOf(auth.headers().firstValue("Location").orElseThrow()).get("code");
        assertNotNull(code);
        Map<String, String> noVerifier = new LinkedHashMap<>();
        noVerifier.put("grant_type", "authorization_code");
        noVerifier.put("code", code);
        noVerifier.put("redirect_uri", p.redirectUri);
        HttpResponse<String> missingVerifier = postForm(provider.issuer("p") + "/oauth2/token",
                basic(p.clientId, p.clientSecret), noVerifier);
        assertEquals(400, missingVerifier.statusCode());
        assertTrue(missingVerifier.body().contains("invalid_request"));
        Map<String, String> wrongVerifier = new LinkedHashMap<>(noVerifier);
        wrongVerifier.put("code_verifier", "wrong-verifier-" + "w".repeat(40));
        HttpResponse<String> wrong = postForm(provider.issuer("p") + "/oauth2/token", basic(p.clientId, p.clientSecret),
                wrongVerifier);
        assertEquals(400, wrong.statusCode());
        assertTrue(wrong.body().contains("invalid_grant"));
        Map<String, String> good = new LinkedHashMap<>(noVerifier);
        good.put("code_verifier", verifier);
        HttpResponse<String> ok = postForm(provider.issuer("p") + "/oauth2/token", basic(p.clientId, p.clientSecret), good);
        assertEquals(200, ok.statusCode());
        assertTrue(ok.body().contains("id_token"));
        HttpResponse<String> replay = postForm(provider.issuer("p") + "/oauth2/token", basic(p.clientId, p.clientSecret), good);
        assertEquals(400, replay.statusCode());
        assertTrue(replay.body().contains("invalid_grant"));
        // 5) BFF：错误 state 拒绝且不建会话
        InMemorySessionStore sessions = new InMemorySessionStore();
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, new RecordingRenewal());
        Response bogusState = starter.callback("p", Map.of("state", "bogus-state", "code", "bogus-code", "iss", provider.issuer("p")), NOW);
        assertEquals(400, bogusState.status());
        assertTrue(bogusState.body().contains("STATE_MISMATCH"));
        assertEquals(0, sessions.size());
        // 6) nonce 不匹配（授权服务器签发的 ID Token nonce 被篡改）：BFF 验签后拒绝且不建会话
        provider.forceNonceMismatch = true;
        try {
            Response tampered = loginFlow(starter, "p", "alice", "good-alice", "/workspace", NOW);
            assertEquals(400, tampered.status());
            assertTrue(tampered.body().contains("TOKEN_VERIFICATION_FAILED"));
            assertNull(tampered.headers().get("Set-Cookie"));
            assertTrue(starter.logs().stream().anyMatch(line -> line.contains("TOKEN_NONCE_MISMATCH")));
            assertEquals(0, sessions.size());
        } finally {
            provider.forceNonceMismatch = false;
        }
        // 7) 授权码/state 重放：首次成功建一个会话，重复回调拒绝且不产生新会话
        Response begin = starter.beginLogin("p", "/workspace", NOW);
        HttpResponse<String> auth2 = get(withLogin(begin.headers().get("Location"), "alice", "good-alice"));
        Map<String, String> query = queryOf(auth2.headers().firstValue("Location").orElseThrow());
        Response first = starter.callback("p", query, NOW.plusSeconds(2));
        assertEquals(302, first.status());
        assertEquals(1, sessions.size());
        Response second = starter.callback("p", query, NOW.plusSeconds(3));
        assertEquals(400, second.status());
        assertTrue(second.body().contains("STATE_MISMATCH") || second.body().contains("STATE_REPLAY"));
        assertNull(second.headers().get("Set-Cookie"));
        assertEquals(1, sessions.size());
    }

    // ---------- AC03 ----------

    @Test
    void ac03CookieAttributesCsrfProxyWhitelistAndNoTokenOrSecretLeakage() throws Exception {
        InMemorySessionStore sessions = new InMemorySessionStore();
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, new RecordingRenewal());
        // 原始入口白名单：拒绝开放重定向、BFF 内部路径与未登记前缀
        for (String bad : List.of("https://evil.example/", "//evil.example/x", "/bff/callback", "/admin", "/workspace\\evil")) {
            Response rejected = starter.beginLogin("p", bad, NOW);
            assertEquals(400, rejected.status(), bad);
            assertTrue(rejected.body().contains("INVALID_RETURN_TO"), bad);
        }
        assertEquals(0, sessions.size());
        // 成功登录并捕获真实授权码用于泄漏扫描
        Response begin = starter.beginLogin("p", "/workspace", NOW);
        HttpResponse<String> auth = get(withLogin(begin.headers().get("Location"), "alice", "good-alice"));
        Map<String, String> query = queryOf(auth.headers().firstValue("Location").orElseThrow());
        String rawCode = query.get("code");
        Response done = starter.callback("p", query, NOW.plusSeconds(2));
        assertEquals(302, done.status());
        String setCookie = done.headers().get("Set-Cookie");
        for (String attribute : List.of("HttpOnly", "Secure", "SameSite=Lax", "Path=/", "Max-Age=1800")) {
            assertTrue(setCookie.contains(attribute), attribute);
        }
        String cookie = cookiePair(done);
        BffSession session = sessions.find(sid(done)).orElseThrow();
        String csrf = session.csrfToken();
        // 前端产物（Cookie/回调 Location/会话接口响应）、服务端会话视图与日志均无令牌、verifier 或客户端机密
        Response sessionView = starter.api(cookie, "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(3));
        assertEquals(200, sessionView.status());
        assertEquals(Set.of("authenticated", "subject", "displayName", "poolId", "expiresAt"),
                Json.parseObject(sessionView.body()).keySet());
        String surface = (setCookie + done.headers() + done.body() + sessionView.body() + session.publicView()
                + String.join("\n", starter.logs())).toLowerCase();
        for (String secret : List.of(rawCode.toLowerCase(), "secret-p-for-bff", "good-alice", "verifier", "access_token",
                "id_token", "client_secret")) {
            assertFalse(surface.contains(secret), "敏感内容泄露: " + secret);
        }
        // 同源写请求保护：Origin 与 CSRF 令牌双重校验
        Response noHeaders = starter.api(cookie, "POST", "/api/orders", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(4));
        assertEquals(403, noHeaders.status());
        assertTrue(noHeaders.body().contains("ORIGIN_NOT_ALLOWED"));
        Response crossOrigin = starter.api(cookie, "POST", "/api/orders",
                Map.of("Origin", "https://evil.example", "X-HH-CSRF", csrf), TRUSTED_REMOTE, NOW.plusSeconds(4));
        assertEquals(403, crossOrigin.status());
        assertTrue(crossOrigin.body().contains("ORIGIN_NOT_ALLOWED"));
        Response noCsrf = starter.api(cookie, "POST", "/api/orders", Map.of("Origin", PUBLIC_ORIGIN), TRUSTED_REMOTE,
                NOW.plusSeconds(4));
        assertEquals(403, noCsrf.status());
        assertTrue(noCsrf.body().contains("CSRF_FAILED"));
        Response wrongCsrf = starter.api(cookie, "POST", "/api/orders",
                Map.of("Origin", PUBLIC_ORIGIN, "X-HH-CSRF", "wrong-token"), TRUSTED_REMOTE, NOW.plusSeconds(4));
        assertEquals(403, wrongCsrf.status());
        assertTrue(wrongCsrf.body().contains("CSRF_FAILED"));
        Response writeOk = starter.api(cookie, "POST", "/api/orders",
                Map.of("Origin", PUBLIC_ORIGIN, "X-HH-CSRF", csrf), TRUSTED_REMOTE, NOW.plusSeconds(4));
        assertEquals(200, writeOk.status());
        assertTrue(writeOk.body().contains("\"ok\":true"));
        // 可信代理白名单：仅白名单代理可携带转发头且目标主机必须在白名单
        assertEquals(200, starter.resolvePublicOrigin(Map.of(), TRUSTED_REMOTE).status());
        Response viaProxy = starter.resolvePublicOrigin(Map.of("X-Forwarded-Host", "bff-internal.example.invalid",
                "X-Forwarded-Proto", "https"), PROXY_REMOTE);
        assertEquals(200, viaProxy.status());
        assertTrue(viaProxy.body().contains("https://bff-internal.example.invalid"));
        Response badHost = starter.resolvePublicOrigin(Map.of("X-Forwarded-Host", "evil.example"), PROXY_REMOTE);
        assertEquals(400, badHost.status());
        assertTrue(badHost.body().contains("PROXY_TARGET_NOT_ALLOWED"));
        Response badProto = starter.resolvePublicOrigin(Map.of("X-Forwarded-Host", "bff.example.invalid",
                "X-Forwarded-Proto", "http"), PROXY_REMOTE);
        assertEquals(400, badProto.status());
        assertTrue(badProto.body().contains("PROXY_TARGET_NOT_ALLOWED"));
        Response untrusted = starter.resolvePublicOrigin(Map.of("X-Forwarded-Host", "bff.example.invalid"), "10.9.8.7");
        assertEquals(400, untrusted.status());
        assertTrue(untrusted.body().contains("UNTRUSTED_FORWARDED_HEADER"));
        Response apiUntrusted = starter.api(cookie, "GET", "/api/orders", Map.of("X-Forwarded-Host", "bff.example.invalid"),
                "10.9.8.7", NOW.plusSeconds(5));
        assertEquals(400, apiUntrusted.status());
        assertTrue(apiUntrusted.body().contains("UNTRUSTED_FORWARDED_HEADER"));
        // 退出需通过同源写保护，清除 Cookie 并销毁服务端会话
        Response logout = starter.api(cookie, "POST", "/bff/logout",
                Map.of("Origin", PUBLIC_ORIGIN, "X-HH-CSRF", csrf), TRUSTED_REMOTE, NOW.plusSeconds(6));
        assertEquals(204, logout.status());
        assertTrue(logout.headers().get("Set-Cookie").contains("Max-Age=0"));
        assertEquals(0, sessions.size());
        Response afterLogout = starter.api(cookie, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(7));
        assertEquals(401, afterLogout.status());
    }

    // ---------- AC04 ----------

    @Test
    void ac04CrossPoolCallbackMissingOrMismatchedIssuerTerminatedBeforeCodeExchange() throws Exception {
        InMemorySessionStore sessions = new InMemorySessionStore();
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, new RecordingRenewal());
        int baseline = provider.tokenExchangeCalls();
        // 1) 双池回调混用：池 P 的 state/code 投递到池 Q 回调，换码前终止
        Map<String, String> pQuery = freshCallbackQuery(starter, "p", "alice", "good-alice");
        Response crossed = starter.callback("q", pQuery, NOW.plusSeconds(2));
        assertEquals(400, crossed.status());
        assertTrue(crossed.body().contains("CROSS_POOL_CALLBACK"));
        assertEquals(baseline, provider.tokenExchangeCalls());
        assertEquals(0, sessions.size());
        // 2) 响应 iss 缺失
        Map<String, String> noIss = freshCallbackQuery(starter, "p", "alice", "good-alice");
        noIss.remove("iss");
        Response missing = starter.callback("p", noIss, NOW.plusSeconds(2));
        assertEquals(400, missing.status());
        assertTrue(missing.body().contains("ISSUER_MISSING"));
        assertEquals(baseline, provider.tokenExchangeCalls());
        assertEquals(0, sessions.size());
        // 3) 响应 iss 与登记 issuer 不匹配（换成池 Q issuer）
        Map<String, String> wrongIss = freshCallbackQuery(starter, "p", "alice", "good-alice");
        wrongIss.put("iss", provider.issuer("q"));
        Response mismatch = starter.callback("p", wrongIss, NOW.plusSeconds(2));
        assertEquals(400, mismatch.status());
        assertTrue(mismatch.body().contains("ISSUER_MISMATCH"));
        assertEquals(baseline, provider.tokenExchangeCalls());
        assertEquals(0, sessions.size());
        // 4) 未登记 issuer（外域）
        Map<String, String> evilIss = freshCallbackQuery(starter, "p", "alice", "good-alice");
        evilIss.put("iss", "https://evil.example/issuer");
        Response evil = starter.callback("p", evilIss, NOW.plusSeconds(2));
        assertEquals(400, evil.status());
        assertTrue(evil.body().contains("ISSUER_MISMATCH"));
        assertEquals(baseline, provider.tokenExchangeCalls());
        assertEquals(0, sessions.size());
        // 5) 前端自报池归属（回调参数带 pool=q）直接拒绝，不换码不建会话
        Map<String, String> claim = freshCallbackQuery(starter, "p", "alice", "good-alice");
        claim.put("pool", "q");
        Response claimed = starter.callback("p", claim, NOW.plusSeconds(2));
        assertEquals(400, claimed.status());
        assertTrue(claimed.body().contains("POOL_CLAIM_REJECTED"));
        assertEquals(baseline, provider.tokenExchangeCalls());
        assertEquals(0, sessions.size());
        // 6) 正例：完整匹配的池 P 回调成功换码一次并建立单一会话
        Map<String, String> good = freshCallbackQuery(starter, "p", "alice", "good-alice");
        Response ok = starter.callback("p", good, NOW.plusSeconds(2));
        assertEquals(302, ok.status());
        assertEquals("/workspace", ok.headers().get("Location"));
        assertEquals(baseline + 1, provider.tokenExchangeCalls());
        assertEquals(1, sessions.size());
        // 7) 池 Q 的授权码投递到池 P 回调同样终止，既有会话不受影响
        Map<String, String> qQuery = freshCallbackQuery(starter, "q", "carol", "good-carol");
        Response qCross = starter.callback("p", qQuery, NOW.plusSeconds(3));
        assertEquals(400, qCross.status());
        assertTrue(qCross.body().contains("CROSS_POOL_CALLBACK"));
        assertEquals(baseline + 1, provider.tokenExchangeCalls());
        assertEquals(1, sessions.size());
    }

    // ---------- R05：BFF 续期合并、迟到结果、故障区分与退出撤销钩子 ----------

    @Test
    void ac03RenewalConcurrentMergeStaleResultIgnoredFailureDistinctionAndLogoutHook() throws Exception {
        InMemorySessionStore sessions = new InMemorySessionStore();
        CountDownLatch entered = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger calls = new AtomicInteger();
        Instant renewedExpiry = NOW.plusSeconds(2400);
        SessionRenewalPort singleFlight = new SessionRenewalPort() {
            @Override
            public RenewalDecision renew(BffSession session, Instant now) {
                calls.incrementAndGet();
                entered.countDown();
                try {
                    release.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                }
                return RenewalDecision.renew(renewedExpiry);
            }
        };
        BffStarter starter = new BffStarter(config(), new OidcClient(), sessions, singleFlight);
        Response login = loginFlow(starter, "p", "alice", "good-alice", "/workspace", NOW);
        String cookie = cookiePair(login);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            Future<Response> first = pool.submit(() -> starter.api(cookie, "GET", "/bff/session", Map.of(),
                    TRUSTED_REMOTE, NOW.plusSeconds(10)));
            assertTrue(entered.await(5, TimeUnit.SECONDS));
            Future<Response> second = pool.submit(() -> starter.api(cookie, "GET", "/bff/session", Map.of(),
                    TRUSTED_REMOTE, NOW.plusSeconds(10)));
            Thread.sleep(250);
            release.countDown();
            assertEquals(200, first.get(5, TimeUnit.SECONDS).status());
            assertEquals(200, second.get(5, TimeUnit.SECONDS).status());
            assertEquals(1, calls.get(), "同一会话并发续期必须合并为一次上游调用");
            BffSession stored = sessions.find(sid(login)).orElseThrow();
            assertEquals(renewedExpiry, stored.expiresAt());
            // 迟到结果基于旧凭据代次：不得覆盖新到期时间
            int baseRevision = stored.credentialRevision();
            assertTrue(stored.applyRenewal(baseRevision, NOW.plusSeconds(5000), NOW.plusSeconds(11)));
            assertFalse(stored.applyRenewal(baseRevision, NOW.plusSeconds(9000), NOW.plusSeconds(12)),
                    "迟到续期结果必须被忽略");
            assertEquals(NOW.plusSeconds(5000), stored.expiresAt());
        } finally {
            pool.shutdownNow();
        }
        // 暂时故障/响应未知不结束会话；授权失效才返回 END 并销毁会话
        InMemorySessionStore sessions2 = new InMemorySessionStore();
        final int[] mode = {0};
        SessionRenewalPort flaky = new SessionRenewalPort() {
            @Override
            public RenewalDecision renew(BffSession session, Instant now) {
                if (mode[0] == 0) {
                    throw new IllegalStateException("temporary outage");
                }
                if (mode[0] == 1) {
                    return RenewalDecision.end("INVALID_GRANT");
                }
                return RenewalDecision.keep("UNKNOWN_RESULT");
            }
        };
        BffStarter starter2 = new BffStarter(config(), new OidcClient(), sessions2, flaky);
        Response login2 = loginFlow(starter2, "p", "bob", "good-bob", "/orders", NOW);
        String cookie2 = cookiePair(login2);
        mode[0] = 0;
        assertEquals(200, starter2.api(cookie2, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE,
                NOW.plusSeconds(5)).status(), "暂时故障不应销毁会话");
        mode[0] = 2;
        assertEquals(200, starter2.api(cookie2, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE,
                NOW.plusSeconds(6)).status(), "响应未知应保留会话待对账");
        mode[0] = 1;
        Response ended = starter2.api(cookie2, "GET", "/api/orders", Map.of(), TRUSTED_REMOTE, NOW.plusSeconds(7));
        assertEquals(401, ended.status(), "授权失效应结束会话");
        assertEquals(0, sessions2.size());
        // 退出调用续期撤销钩子；撤销失败不伪装成功
        InMemorySessionStore sessions3 = new InMemorySessionStore();
        AtomicInteger endedCalls = new AtomicInteger();
        SessionRenewalPort revokePort = new SessionRenewalPort() {
            @Override
            public RenewalDecision renew(BffSession session, Instant now) {
                return RenewalDecision.keep();
            }

            @Override
            public void ended(BffSession session, Instant now) {
                endedCalls.incrementAndGet();
            }
        };
        BffStarter starter3 = new BffStarter(config(), new OidcClient(), sessions3, revokePort);
        Response login3 = loginFlow(starter3, "p", "bob", "good-bob", "/orders", NOW);
        String cookie3 = cookiePair(login3);
        String csrf3 = sessions3.find(sid(login3)).orElseThrow().csrfToken();
        Response logout = starter3.api(cookie3, "POST", "/bff/logout",
                Map.of("Origin", PUBLIC_ORIGIN, "X-HH-CSRF", csrf3), TRUSTED_REMOTE, NOW.plusSeconds(8));
        assertEquals(204, logout.status());
        assertEquals(1, endedCalls.get());
        assertEquals(0, sessions3.size());
    }
}
