package hh.integration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import hh.authorizationcode.application.AuthorizationCode;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeOutcome;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeRequest;
import hh.authorizationcode.application.AuthorizationCode.ClientInfo;
import hh.directory.application.DirectoryService;
import hh.gateway.interfaces.RequestGuard;
import hh.gateway.interfaces.RequestGuard.IdentityClass;
import hh.gateway.state.GatewayAuthority.EntryView;
import hh.gateway.state.GatewayAuthority.MemberView;
import hh.hhauthbffstarter.application.BffSession;
import hh.hhauthbffstarter.application.BffSession.InMemorySessionStore;
import hh.hhauthbffstarter.application.BffStarter;
import hh.hhauthbffstarter.application.OidcClient;
import hh.pools.application.BindingService;
import hh.pools.application.BindingService.Mode;
import hh.pools.application.BindingService.SyncCommand;
import hh.pools.application.BindingService.WriteOutcome;
import hh.pools.application.BindingService.WriteRequest;
import hh.pools.application.BindingService.WriteResult;
import hh.refresh.application.Refresh;
import hh.refresh.application.Refresh.RefreshResponse;
import hh.refresh.application.Refresh.RotateCommand;
import hh.tokens.application.AccessTokenPort;
import hh.tokens.application.RsaJwtSigner;
import hh.tokens.application.Tokens;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

/**
 * R06 跨模块真实集成测试（IT-01 至 IT-18）：真实 H06 授权码、H07 令牌/用户信息、H09 刷新族、
 * P02 BFF 会话/续期、P06 认证/标签页上下文、P15 池绑定与 PostgreSQL 权威存储；全部访问令牌由
 * H07 正式签发或 H09 经 H07 公开端口签发，不使用理想化 JWT 或纯内存事务替代。
 */
class IdentityChainTest extends IdentityChainBase {

    private static DomainGatewayAuthority.MemberDirectory members(MemberView... views) {
        return (pool, subject) -> Arrays.stream(views)
                .filter(member -> member.poolId().equals(pool) && member.subject().equals(subject)).toList();
    }

    private static DomainGatewayAuthority.EntryDirectory entries(EntryView... views) {
        Map<String, EntryView> map = new LinkedHashMap<>();
        for (EntryView view : views) {
            map.put(view.entryId(), view);
        }
        return map::get;
    }

    private static String bearer(String token) {
        return "Bearer " + token;
    }

    private static String basic(String clientId, String secret) {
        String raw = URLEncoder.encode(clientId, StandardCharsets.UTF_8) + ":" + URLEncoder.encode(secret, StandardCharsets.UTF_8);
        return "Basic " + Base64.getEncoder().encodeToString(raw.getBytes(StandardCharsets.UTF_8));
    }

    // ---------- IT-01 ----------

    @Test
    void it01H06AuthorizationCodeWithH07TokenExchange() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it01", T0);
        Tokens.TokenResponse response = tokens.token(tokenRequest(flow, SECRET_C1), T0.plusSeconds(5));
        assertTrue(response.ok(), String.valueOf(response.body()));
        Map<String, Object> idClaims = jwtPayload((String) response.body().get("id_token"));
        Map<String, Object> accessClaims = jwtPayload((String) response.body().get("access_token"));
        assertEquals(ISS_A, idClaims.get("iss"));
        assertEquals("c1", idClaims.get("aud"));
        assertEquals("u1", idClaims.get("sub"));
        assertEquals("nonce-it01", idClaims.get("nonce"));
        assertEquals("access", accessClaims.get("token_use"));
        assertEquals(POOL_A, accessClaims.get("pool"));
        assertEquals(AUD_A, accessClaims.get("aud"));
        assertEquals("openid profile", accessClaims.get("scope"));
        // 授权码一次消费：重复换码不产生新授权
        Tokens.TokenResponse replay = tokens.token(tokenRequest(flow, SECRET_C1), T0.plusSeconds(6));
        assertEquals(400, replay.status());
        assertEquals("invalid_grant", replay.error());
        assertFalse(replay.body().containsKey("access_token"));
    }

    // ---------- IT-02 ----------

    @Test
    void it02H07IssuedTokenAcceptedByRealP06Gateway() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it02", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        RequestGuard guard = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        RequestGuard.Claims claims = guard.verifyAccessToken(access, T0.plusSeconds(5), "profile", "c1");
        assertEquals("u1", claims.subject());
        assertEquals(POOL_A, claims.poolId());
        // 未选择企业：合法登录状态，不默认企业
        RequestGuard.TrustedContext unselected = guard.enter(access, "/v1/entries", IdentityClass.MEMBER, Map.of(),
                true, T0.plusSeconds(5), "openid", "c1");
        assertEquals("-", unselected.tenantId());
        RequestGuard.ContextView context = guard.createContext(access, "e1", "T1", "m1", "o1", "tab-it02",
                T0.plusSeconds(5), Duration.ofMinutes(5));
        Map<String, String> headers = Map.of("X-HH-Context", context.contextRef(), "X-HH-Tab", "tab-it02");
        RequestGuard.TrustedContext trusted = guard.enter(access, "/v1/member/home", IdentityClass.MEMBER, headers,
                true, T0.plusSeconds(6), "openid", "c1");
        assertEquals("T1", trusted.tenantId());
        assertEquals("m1", trusted.memberId());
        assertEquals("appA", trusted.appId());
        // 伪造浏览器租户头不能切换企业
        assertGuardReason("FORGED_TENANT_HEADER", () -> guard.enter(access, "/v1/member/home", IdentityClass.MEMBER,
                Map.of("X-HH-Context", context.contextRef(), "X-HH-Tab", "tab-it02", "X-Tenant-Id", "T2"),
                true, T0.plusSeconds(6), "openid", "c1"));
    }

    // ---------- IT-03 ----------

    @Test
    void it03H07IssuedTokenWithUserInfo() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile email",
                "alice", "good-alice", "nonce-it03", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        String idToken = (String) login.body().get("id_token");
        Tokens.UserInfoResponse info = tokens.userInfo(bearer(access), T0.plusSeconds(10));
        assertEquals(200, info.status());
        assertEquals("u1", info.body().get("sub"));
        assertEquals("Alice Zhang", info.body().get("name"));
        assertEquals("alice@example.com", info.body().get("email"));
        // ID Token 不可冒充访问令牌
        assertEquals(401, tokens.userInfo(bearer(idToken), T0.plusSeconds(10)).status());
        // 过期访问令牌拒绝
        assertEquals(401, tokens.userInfo(bearer(access), T0.plusSeconds(602)).status());
    }

    // ---------- IT-04 ----------

    @Test
    void it04H09RefreshAccessTokenVerifiedByRealP06() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it04", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String initialAccess = (String) login.body().get("access_token");
        RefreshResponse rotated = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it04-req-1"), T0.plusSeconds(10));
        assertEquals(200, rotated.status(), String.valueOf(rotated.body()));
        String refreshed = (String) rotated.body().get("access_token");
        assertNotEquals(initialAccess, refreshed);
        assertTrue(refreshed.split("\\.").length == 3, "刷新后访问令牌必须是签名 JWT");
        Map<String, Object> claims = jwtPayload(refreshed);
        assertEquals("access", claims.get("token_use"));
        assertEquals(POOL_A, claims.get("pool"));
        assertEquals("u1", claims.get("sub"));
        assertEquals("c1", claims.get("client_id"));
        assertEquals("openid profile", claims.get("scope"));
        RequestGuard guard = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        RequestGuard.Claims verified = guard.verifyAccessToken(refreshed, T0.plusSeconds(11), "openid", "c1");
        assertEquals("u1", verified.subject());
        assertEquals(POOL_A, verified.poolId());
        RequestGuard.ContextView context = guard.createContext(refreshed, "e1", "T1", "m1", "o1", "tab-it04",
                T0.plusSeconds(12), Duration.ofMinutes(5));
        assertEquals("T1", guard.submitForm(refreshed, context.contextRef(), "tab-it04", 1, null,
                T0.plusSeconds(13)).tenantId());
    }

    // ---------- IT-05 ----------

    @Test
    void it05H09RefreshTokenAcceptedByH07UserInfo() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile email",
                "alice", "good-alice", "nonce-it05", T0);
        login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        RefreshResponse rotated = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it05-req-1"), T0.plusSeconds(10));
        assertEquals(200, rotated.status(), String.valueOf(rotated.body()));
        String refreshed = (String) rotated.body().get("access_token");
        Tokens.UserInfoResponse info = tokens.userInfo(bearer(refreshed), T0.plusSeconds(12));
        assertEquals(200, info.status());
        assertEquals("u1", info.body().get("sub"));
        assertEquals("Alice Zhang", info.body().get("name"));
        assertEquals("alice@example.com", info.body().get("email"));
        assertEquals("APPLIED", refresh.requestState("it05-req-1").status());
    }

    // ---------- IT-06：完整 BFF 调用链（真实 H06→H07→P02→P06→H09→P06→UserInfo→退出） ----------

    @Test
    void it06BffLoginRenewalLogoutFullChain() throws Exception {
        AtomicReference<Instant> currentNow = new AtomicReference<>(T0);
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        int port = server.getAddress().getPort();
        String issuer = "http://127.0.0.1:" + port + "/p";

        AuthorizationCode bffCodes = AuthorizationCode.of(R_URL, R_USER, R_PASS, codeSchema, (appId, env, entryId) ->
                "appBff".equals(appId) && "test".equals(env) && "webBff".equals(entryId)
                        ? new ClientInfo("appBff", "test", "webBff", "bff-p", "CONFIDENTIAL", List.of(REDIRECT_BFF),
                        List.of("authorization_code"), List.of("openid", "profile"), List.of(POOL_A), issuer) : null,
                (pool, login, password) -> ("alice".equals(login) && "good-alice".equals(password)) ? "u1" : null);
        RsaJwtSigner signer = new RsaJwtSigner(List.of(RsaJwtSigner.generate(POOL_A, issuer, AUD_A, KID_A)));
        Tokens.ClientCredential bffClient = new Tokens.ClientCredential("bff-p", POOL_A, issuer, "CONFIDENTIAL",
                "salt-bff", Tokens.secretHash("salt-bff", SECRET_BFF), Set.of("openid", "profile"), Set.of(REDIRECT_BFF));
        Tokens bffTokens = Tokens.of(R_URL, R_USER, R_PASS, tokSchema, clientId -> "bff-p".equals(clientId) ? bffClient : null,
                new CodeExchangeAdapter(bffCodes),
                (poolId, principalId, sessionRef, now) -> new Tokens.SessionState(true, true,
                        H09BffRenewalPort.sharedSessionRef(poolId, principalId), T0.minusSeconds(60)),
                (poolId, subject) -> {
                    Map<String, Object> claims = new LinkedHashMap<>();
                    claims.put("name", "Alice Zhang");
                    claims.put("preferred_username", "alice");
                    return claims;
                }, signer);
        Refresh bffRefresh = IdentityAssembly.wireRefresh(bffTokens, R_URL, R_USER, R_PASS, refSchema,
                clientId -> "bff-p".equals(clientId) ? new Refresh.ClientCredential("bff-p", POOL_A, "salt-bff",
                        Refresh.secretHash("salt-bff", SECRET_BFF), true) : null, REFRESH_CONFIG);

        server.createContext("/p/", exchange -> {
            try {
                String path = exchange.getRequestURI().getPath();
                if (path.equals("/p/.well-known/openid-configuration")) {
                    Map<String, Object> doc = new LinkedHashMap<>();
                    doc.put("issuer", issuer);
                    doc.put("authorization_endpoint", issuer + "/oauth2/authorize");
                    doc.put("token_endpoint", issuer + "/oauth2/token");
                    doc.put("userinfo_endpoint", issuer + "/oauth2/userinfo");
                    doc.put("jwks_uri", issuer + "/oauth2/jwks");
                    doc.put("response_types_supported", List.of("code"));
                    doc.put("subject_types_supported", List.of("public"));
                    doc.put("id_token_signing_alg_values_supported", List.of("RS256"));
                    respond(exchange, 200, MiniJson.encode(doc));
                } else if (path.equals("/p/oauth2/jwks")) {
                    respond(exchange, 200, MiniJson.encode(bffTokens.jwks(POOL_A)));
                } else if (path.equals("/p/oauth2/token") && "POST".equals(exchange.getRequestMethod())) {
                    String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                    Map<String, String> form = parseQuery("?" + body);
                    Tokens.TokenResponse response = bffTokens.token(new Tokens.TokenRequest(
                            exchange.getRequestHeaders().getFirst("Authorization"), form), currentNow.get());
                    respond(exchange, response.status(), MiniJson.encode(response.body()));
                } else if (path.equals("/p/oauth2/userinfo")) {
                    Tokens.UserInfoResponse response = bffTokens.userInfo(
                            exchange.getRequestHeaders().getFirst("Authorization"), currentNow.get());
                    respond(exchange, response.status(), MiniJson.encode(response.body()));
                } else {
                    respond(exchange, 404, "{\"error\":\"not_found\"}");
                }
            } catch (Exception failure) {
                respond(exchange, 500, "{\"error\":\"bridge_failed\"}");
            }
        });
        server.start();
        try {
            Duration sessionTtl = Duration.ofSeconds(60);
            H09BffRenewalPort renewal = new H09BffRenewalPort(bffRefresh, bffTokens,
                    Map.of(POOL_A, new H09BffRenewalPort.PoolClient("bff-p", SECRET_BFF)), sessionTtl,
                    Duration.ofSeconds(20));
            Map<String, BffStarter.PoolConfig> pools = new LinkedHashMap<>();
            pools.put("p", new BffStarter.PoolConfig(POOL_A, issuer, "bff-p", SECRET_BFF, "/bff/p/callback"));
            BffStarter.Config config = new BffStarter.Config(PUBLIC_ORIGIN, pools, Set.of(TRUSTED_REMOTE),
                    Set.of("bff.example.invalid"), Set.of(PUBLIC_ORIGIN), Set.of("/", "/workspace"),
                    sessionTtl, Duration.ofSeconds(300));
            InMemorySessionStore sessions = new InMemorySessionStore();
            BffStarter bff = new BffStarter(config, new OidcClient(), sessions, renewal);

            // 1) 浏览器登录：P02 beginLogin → H06 授权码 → H07 换码/UserInfo → P02 建立服务端会话
            BffStarter.Response begin = bff.beginLogin("p", "/workspace", T0);
            assertEquals(302, begin.status(), begin.body());
            Map<String, String> authParams = parseQuery(begin.headers().get("Location"));
            AuthorizeOutcome accepted = bffCodes.beginAuthorization(new AuthorizeRequest("appBff", "test", "webBff",
                    "bff-p", "code", authParams.get("redirect_uri"), authParams.get("scope"), authParams.get("state"),
                    authParams.get("nonce"), authParams.get("code_challenge"), "S256", POOL_A), T0);
            assertNotNull(accepted.requestRef(), String.valueOf(accepted.localError()));
            AuthorizeOutcome completed = bffCodes.completeLogin(accepted.requestRef(), "alice", "good-alice", T0.plusSeconds(1));
            Map<String, String> callbackQuery = parseQuery(completed.redirectUrl());
            assertEquals(issuer, callbackQuery.get("iss"));
            currentNow.set(T0.plusSeconds(2));
            BffStarter.Response done = bff.callback("p", callbackQuery, T0.plusSeconds(2));
            assertEquals(302, done.status(), done.body());
            String cookie = done.headers().get("Set-Cookie").split(";", 2)[0];
            BffSession session = sessions.find(cookie.substring("HH_SID=".length())).orElseThrow();
            H09BffRenewalPort.ServerCredentials credentials = renewal.credentials(session.sessionId());
            assertNotNull(credentials);
            assertFalse(session.publicView().toString().contains("token"));
            // 2) P06 对 H07 签发的登录访问令牌做真实认证并建立标签页上下文
            RequestGuard guard = new RequestGuard(issuer, AUD_A, new DomainGatewayAuthority(bffTokens, bffRefresh,
                    POOL_A, members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                    entries(new EntryView("e1", "appA", "T1", "m1", "o1"))), gatewayStore, Duration.ofSeconds(2));
            assertEquals("u1", guard.verifyAccessToken(credentials.accessToken(), T0.plusSeconds(5), "openid", "bff-p").subject());
            RequestGuard.ContextView context = guard.createContext(credentials.accessToken(), "e1", "T1", "m1", "o1",
                    "tab-bff", T0.plusSeconds(5), Duration.ofMinutes(5));
            Map<String, String> headers = Map.of("X-HH-Context", context.contextRef(), "X-HH-Tab", "tab-bff");
            assertEquals("T1", guard.enter(credentials.accessToken(), "/v1/member/home", IdentityClass.MEMBER, headers,
                    true, T0.plusSeconds(6), "openid", "bff-p").tenantId());
            // 3) H09 刷新续期：会话临近到期时 BFF 自动续期，新访问令牌经 P06 再次认证并可访问 UserInfo
            BffStarter.Response renewed = bff.api(cookie, "GET", "/bff/session", Map.of(), TRUSTED_REMOTE,
                    T0.plusSeconds(45));
            assertEquals(200, renewed.status(), renewed.body());
            H09BffRenewalPort.ServerCredentials rotated = renewal.credentials(session.sessionId());
            assertNotEquals(credentials.accessToken(), rotated.accessToken());
            assertNotEquals(credentials.refreshToken(), rotated.refreshToken());
            assertEquals("u1", guard.verifyAccessToken(rotated.accessToken(), T0.plusSeconds(46), "openid", "bff-p").subject());
            assertEquals(200, bffTokens.userInfo(bearer(rotated.accessToken()), T0.plusSeconds(46)).status());
            // 4) 用户退出：H09 共享会话/刷新族撤销 + H07 同会话访问令牌撤销，旧会话与旧令牌全部失效
            BffStarter.Response logout = bff.api(cookie, "POST", "/bff/logout",
                    Map.of("Origin", PUBLIC_ORIGIN, "X-HH-CSRF", session.csrfToken()), TRUSTED_REMOTE, T0.plusSeconds(50));
            assertEquals(204, logout.status(), logout.body());
            assertTrue(bffRefresh.session(POOL_A, "u1").revoked());
            // H07 同会话的登录访问令牌与刷新后访问令牌均被撤销
            for (String row : bffTokens.tokenRows()) {
                assertFalse(row.contains("|access|ACTIVE|"), "退出后仍存在活跃访问令牌: " + row);
            }
            assertGuardReason("TOKEN_REVOKED", () -> guard.verifyAccessToken(rotated.accessToken(), T0.plusSeconds(55),
                    "openid", "bff-p"));
            assertEquals(401, bff.api(cookie, "GET", "/bff/session", Map.of(), TRUSTED_REMOTE, T0.plusSeconds(56)).status());
            RefreshResponse afterLogout = bffRefresh.rotate(new RotateCommand("bff-p", SECRET_BFF,
                    rotated.refreshToken(), "bff-after-logout"), T0.plusSeconds(57));
            assertEquals(400, afterLogout.status());
            assertEquals("invalid_grant", afterLogout.error());
        } finally {
            server.stop(0);
        }
    }

    private static void respond(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    // ---------- IT-07 ----------

    @Test
    void it07SameSubjectMultipleEnterpriseMemberships() {
        TenantFixture t1 = createTenant("T1", "甲企业");
        TenantFixture t2 = createTenant("T2", "乙企业");
        DirectoryService.MemberView m1 = addMember(t1, POOL_A, "u1", "甲成员");
        DirectoryService.MemberView m2 = addMember(t2, POOL_A, "u1", "乙成员");
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it07", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        DomainGatewayAuthority authority = new DomainGatewayAuthority(tokens, refresh, POOL_A,
                new DirectoryMemberDirectory(directory), entries(
                new EntryView("e1", "appA", "T1", m1.memberId(), t1.orgId),
                new EntryView("e2", "appB", "T2", m2.memberId(), t2.orgId)));
        RequestGuard guard = new RequestGuard(ISS_A, AUD_A, authority, gatewayStore, Duration.ofSeconds(2));
        assertEquals("-", guard.enter(access, "/v1/entries", IdentityClass.MEMBER, Map.of(), true, T0.plusSeconds(5),
                "openid", "c1").tenantId());
        RequestGuard.ContextView c1 = guard.createContext(access, "e1", "T1", m1.memberId(), t1.orgId, "tab07a",
                T0.plusSeconds(5), Duration.ofMinutes(5));
        RequestGuard.ContextView c2 = guard.createContext(access, "e2", "T2", m2.memberId(), t2.orgId, "tab07b",
                T0.plusSeconds(5), Duration.ofMinutes(5));
        RequestGuard.TrustedContext ctx1 = guard.enter(access, "/v1/member/home", IdentityClass.MEMBER,
                Map.of("X-HH-Context", c1.contextRef(), "X-HH-Tab", "tab07a"), true, T0.plusSeconds(6), "openid", "c1");
        RequestGuard.TrustedContext ctx2 = guard.enter(access, "/v1/member/home", IdentityClass.MEMBER,
                Map.of("X-HH-Context", c2.contextRef(), "X-HH-Tab", "tab07b"), true, T0.plusSeconds(6), "openid", "c1");
        assertEquals("T1", ctx1.tenantId());
        assertEquals(m1.memberId(), ctx1.memberId());
        assertEquals("T2", ctx2.tenantId());
        assertEquals(m2.memberId(), ctx2.memberId());
        assertEquals("T1", guard.submitForm(access, c1.contextRef(), "tab07a", 1, null, T0.plusSeconds(7)).tenantId());
        assertEquals("T2", guard.submitForm(access, c2.contextRef(), "tab07b", 1, null, T0.plusSeconds(7)).tenantId());
    }

    // ---------- IT-08 ----------

    @Test
    void it08TwoTabsEnterpriseContextIsolationWithSharedStore() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it08", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        DomainGatewayAuthority authority = new DomainGatewayAuthority(tokens, refresh, POOL_A,
                members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false),
                        new MemberView("m2", "u1", POOL_A, "T2", "o2", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1"),
                        new EntryView("e2", "appB", "T2", "m2", "o2")));
        RequestGuard replicaA = new RequestGuard(ISS_A, AUD_A, authority, gatewayStore, Duration.ofSeconds(2));
        RequestGuard replicaB = new RequestGuard(ISS_A, AUD_A, authority, gatewayStore, Duration.ofSeconds(2));
        RequestGuard.ContextView tabA = replicaA.createContext(access, "e1", "T1", "m1", "o1", "tabA",
                T0.plusSeconds(5), Duration.ofMinutes(5));
        RequestGuard.ContextView tabB = replicaB.createContext(access, "e2", "T2", "m2", "o2", "tabB",
                T0.plusSeconds(5), Duration.ofMinutes(5));
        RequestGuard.ContextView tabB2 = replicaB.switchTenant(access, tabB.contextRef(), "e1", "T1", "m1", "o1",
                "tabB", T0.plusSeconds(6), Duration.ofMinutes(5));
        assertEquals("T1", replicaA.submitForm(access, tabA.contextRef(), "tabA", 1, null, T0.plusSeconds(7)).tenantId());
        assertGuardReason("CONTEXT_STALE", () -> replicaB.submitForm(access, tabB.contextRef(), "tabB", 1, null,
                T0.plusSeconds(7)));
        assertEquals("T1", replicaB.submitForm(access, tabB2.contextRef(), "tabB", 1, null, T0.plusSeconds(7)).tenantId());
        assertGuardReason("CONTEXT_STALE", () -> replicaA.applyLateResponse(tabB.contextRef(), "tabB", 1, T0.plusSeconds(8)));
        assertEquals("T1", replicaA.applyLateResponse(tabB2.contextRef(), "tabB", 1, T0.plusSeconds(8)));
    }

    // ---------- IT-09 ----------

    @Test
    void it09P15AppPoolBindingIsolationAndReconciliation() {
        Map<String, Set<String>> configured = new LinkedHashMap<>();
        Set<String> appliedKeys = new java.util.HashSet<>();
        BindingService.ProviderPort provider = new BindingService.ProviderPort() {
            @Override
            public List<String> read(String appId, String env, String clientId) {
                return new ArrayList<>(configured.getOrDefault(appId + "|" + env + "|" + clientId, Set.of()));
            }

            @Override
            public WriteResult write(WriteRequest request) {
                if (appliedKeys.add(request.idempotencyKey())) {
                    configured.put(request.appId() + "|" + request.env() + "|" + request.clientId(),
                            new java.util.TreeSet<>(request.desiredPools()));
                }
                return new WriteResult(WriteOutcome.CONFIRMED);
            }
        };
        BindingService bindings = new BindingService(actor -> "admin".equals(actor), provider);
        BindingService.BindingView a = bindings.sync(new SyncCommand("admin", "appA", "test", "clientA", Set.of("P"),
                Set.of("P"), Mode.APPLY, 0, "sync-a", "req-a", T0));
        assertTrue(a.providerConfirmed());
        assertEquals(Set.of("P"), a.observed());
        BindingService.BindingView b = bindings.sync(new SyncCommand("admin", "appB", "test", "clientB",
                Set.of("P", "Q"), Set.of("P", "Q"), Mode.APPLY, 0, "sync-b", "req-b", T0));
        assertEquals(Set.of("P", "Q"), b.observed());
        assertThrows(RuntimeException.class, () -> bindings.sync(new SyncCommand("admin", "appC", "test", "clientC",
                Set.of("P"), Set.of("P", "Q"), Mode.APPLY, 0, "sync-c", "req-c", T0)));
        BindingService.Account pAccount = bindings.registerAccount("P", "13800000001", "P-alice");
        BindingService.Account qAccount = bindings.registerAccount("Q", "13800000001", "Q-alice");
        assertNotEquals(pAccount.subjectId(), qAccount.subjectId(), "两池同手机号不得合并主体");
        bindings.registerTenant("P", "T1", "甲企业");
        bindings.registerTenant("Q", "T2", "乙企业");
        bindings.addMember("P", "T1", pAccount.subjectId(), "member");
        bindings.addMember("Q", "T2", qAccount.subjectId(), "member");
        BindingService.PoolSession pSession = bindings.login("P", "13800000001", "appB", "test", "clientB");
        assertEquals(pAccount.subjectId(), bindings.reuseSession("appB", "test", "clientB", pSession.sessionId()));
        BindingService.PoolSession qSession = bindings.login("Q", "13800000001", "appB", "test", "clientB");
        assertEquals(qAccount.subjectId(), bindings.reuseSession("appB", "test", "clientB", qSession.sessionId()));
        assertEquals("T1", bindings.tenantOf("P", pAccount.subjectId()));
        assertEquals("T2", bindings.tenantOf("Q", qAccount.subjectId()));
        assertEquals("Q-alice", bindings.resolveMember("appB", "test", "clientB", "Q", qAccount.subjectId()).displayName());
        // appA 只绑定 P：Q 池会话与成员均被拒绝，不继承 P 的会话
        assertThrows(RuntimeException.class, () -> bindings.requireSessionPool("appA", "test", "clientA", qSession));
        assertThrows(RuntimeException.class, () -> bindings.resolveMember("appA", "test", "clientA", "Q", qAccount.subjectId()));
    }

    // ---------- IT-10 ----------

    @Test
    void it10SessionLogoutAndRefreshConcurrencyWithRealPorts() throws Exception {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it10", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String initialAccess = (String) login.body().get("access_token");
        String familyId = lastInitialGrant.familyId();
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        RefreshResponse race;
        try {
            Future<RefreshResponse> rotateFuture = pool.submit(() -> {
                start.await();
                return refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(), "it10-race"),
                        T0.plusSeconds(5));
            });
            Future<?> logoutFuture = pool.submit(() -> {
                start.await();
                refresh.logout(POOL_A, "u1", T0.plusSeconds(5));
                return null;
            });
            start.countDown();
            race = rotateFuture.get(20, TimeUnit.SECONDS);
            logoutFuture.get(20, TimeUnit.SECONDS);
        } finally {
            pool.shutdownNow();
        }
        assertTrue(refresh.session(POOL_A, "u1").revoked());
        assertEquals("REVOKED", refresh.family(familyId).status());
        assertTrue(refresh.tokenRows(familyId).stream().noneMatch(row -> row.contains("|ACTIVE|")));
        String candidate = race.ok() ? (String) race.body().get("refresh_token") : lastInitialGrant.refreshToken();
        RefreshResponse late = refresh.rotate(new RotateCommand("c1", SECRET_C1, candidate, "it10-late"), T0.plusSeconds(10));
        assertEquals(400, late.status());
        assertEquals("invalid_grant", late.error());
        assertTrue(refresh.session(POOL_A, "u1").revoked());
        for (String row : tokens.tokenRows()) {
            assertFalse(row.contains("|access|ACTIVE|"), "退出后仍存在活跃访问令牌: " + row);
        }
        RequestGuard guard = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        assertGuardReason("TOKEN_REVOKED", () -> guard.verifyAccessToken(initialAccess, T0.plusSeconds(12), "openid", "c1"));
    }

    // ---------- IT-11 ----------

    @Test
    void it11TwoReplicasConcurrentRenewalWithRealIssuerAndGateway() throws Exception {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it11", T0);
        login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        Refresh replicaB = IdentityAssembly.wireRefresh(tokens, R_URL, R_USER, R_PASS, refSchema, REFRESH_REGISTRY,
                REFRESH_CONFIG);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        List<RefreshResponse> outcomes = new ArrayList<>();
        try {
            Future<RefreshResponse> first = pool.submit(() -> {
                start.await();
                return refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(), "it11-a"),
                        T0.plusSeconds(10));
            });
            Future<RefreshResponse> second = pool.submit(() -> {
                start.await();
                return replicaB.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(), "it11-b"),
                        T0.plusSeconds(10));
            });
            start.countDown();
            outcomes.add(first.get(20, TimeUnit.SECONDS));
            outcomes.add(second.get(20, TimeUnit.SECONDS));
        } finally {
            pool.shutdownNow();
        }
        List<RefreshResponse> success = outcomes.stream().filter(RefreshResponse::ok).toList();
        List<RefreshResponse> failed = outcomes.stream().filter(r -> !r.ok()).toList();
        assertEquals(1, success.size(), "两副本并发续期只产生一个有效新代次");
        assertEquals(1, failed.size());
        assertEquals("invalid_grant", failed.get(0).error());
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).currentGeneration());
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).version());
        assertEquals(List.of("ROTATED", "ACTIVE"), refresh.tokenRows(lastInitialGrant.familyId()).stream()
                .map(row -> row.split("\\|")[1]).toList());
        long activeAccess = tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count();
        assertEquals(2, activeAccess, "登录访问令牌 + 唯一胜出的刷新访问令牌");
        String winnerAccess = (String) success.get(0).body().get("access_token");
        RequestGuard guard = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        assertEquals("u1", guard.verifyAccessToken(winnerAccess, T0.plusSeconds(11), "openid", "c1").subject());
        assertEquals(200, tokens.userInfo(bearer(winnerAccess), T0.plusSeconds(11)).status());
    }

    // ---------- IT-12 ----------

    @Test
    void it12UnknownResultReconciliationNoDuplicateIssuance() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it12", T0);
        login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        long before = tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count();
        refresh.injectLoseResponseAfterCommitOnce();
        RefreshResponse unknown = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it12-unknown"), T0.plusSeconds(10));
        assertEquals(504, unknown.status());
        assertEquals("unknown_result", unknown.error());
        assertEquals("APPLIED", refresh.requestState("it12-unknown").status());
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).currentGeneration());
        long afterUnknown = tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count();
        assertEquals(before + 1, afterUnknown, "未知响应前事务已提交且访问令牌记录一致");
        RefreshResponse retry = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it12-unknown"), T0.plusSeconds(11));
        assertEquals(409, retry.status());
        assertEquals("request_already_applied", retry.error());
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).version());
        assertEquals(afterUnknown, tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count());
        RefreshResponse other = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it12-other"), T0.plusSeconds(12));
        assertEquals(400, other.status());
        assertEquals("invalid_grant", other.error());
    }

    // ---------- IT-13 ----------

    @Test
    void it13DatabaseTransactionFailureRollsBackAndCompensatesAccessToken() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it13", T0);
        login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        refresh.injectFailBeforeCommitOnce();
        RefreshResponse failed = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it13-fail"), T0.plusSeconds(10));
        assertEquals(500, failed.status());
        assertEquals("server_error", failed.error());
        assertTrue(refresh.requestState("it13-fail") == null);
        assertEquals(1, refresh.family(lastInitialGrant.familyId()).currentGeneration());
        assertEquals(1, refresh.family(lastInitialGrant.familyId()).version());
        assertEquals(List.of("ACTIVE"), refresh.tokenRows(lastInitialGrant.familyId()).stream()
                .map(row -> row.split("\\|")[1]).toList());
        assertEquals(0, refresh.countRows("refresh_request"));
        long activeAccess = tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count();
        long revokedAccess = tokens.tokenRows().stream().filter(row -> row.contains("|access|REVOKED|")).count();
        assertEquals(1, activeAccess, "失败回滚不得留下新增 ACTIVE 访问令牌");
        assertEquals(1, revokedAccess, "已签发访问令牌必须被补偿撤销");
        RefreshResponse retry = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it13-fail"), T0.plusSeconds(11));
        assertEquals(200, retry.status(), String.valueOf(retry.body()));
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).currentGeneration());
        assertEquals(2, refresh.family(lastInitialGrant.familyId()).version());
        assertEquals(2, tokens.tokenRows().stream().filter(row -> row.contains("|access|ACTIVE|")).count());
    }

    // ---------- IT-14 ----------

    @Test
    void it14MemberStateChangeInvalidatesContextWithinStalenessWindow() {
        TenantFixture tenant = createTenant("T1", "甲企业");
        DirectoryService.MemberView member = addMember(tenant, POOL_A, "u1", "甲成员");
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it14", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        RequestGuard guard = new RequestGuard(ISS_A, AUD_A, new DomainGatewayAuthority(tokens, refresh, POOL_A,
                new DirectoryMemberDirectory(directory),
                entries(new EntryView("e1", "appA", "T1", member.memberId(), tenant.orgId))), gatewayStore,
                Duration.ofSeconds(10));
        RequestGuard.ContextView context = guard.createContext(access, "e1", "T1", member.memberId(), tenant.orgId,
                "tab14", T0.plusSeconds(5), Duration.ofMinutes(10));
        assertEquals("T1", guard.submitForm(access, context.contextRef(), "tab14", 1, null, T0.plusSeconds(6)).tenantId());
        dismissMember(tenant, member.memberId(), T0.plusSeconds(10));
        // 缓存失效上限内仍使用可重建缓存；超时后按权威目录重载并拒绝停用成员
        assertEquals("T1", guard.submitForm(access, context.contextRef(), "tab14", 1, null, T0.plusSeconds(12)).tenantId());
        assertGuardReason("MEMBER_DISABLED", () -> guard.submitForm(access, context.contextRef(), "tab14", 1, null,
                T0.plusSeconds(20)));
    }

    // ---------- IT-15 ----------

    @Test
    void it15RestartRecoveryWithSharedPostgresState() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it15", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        RequestGuard guardA = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        RequestGuard.ContextView context = guardA.createContext(access, "e1", "T1", "m1", "o1", "tab15",
                T0.plusSeconds(5), Duration.ofMinutes(10));
        guardA.startOperation("m1", "T1", "grant", "k15", T0.plusSeconds(5), Duration.ofHours(1));
        guardA.advanceOperation("m1", "T1", "grant", "k15", "APPLIED", "res-15", T0.plusSeconds(6));
        // 模拟服务重启：新网关实例/新权威适配器读取共享 PostgreSQL 中的上下文与操作结果
        RequestGuard guardB = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        assertEquals("T1", guardB.submitForm(access, context.contextRef(), "tab15", 1, null, T0.plusSeconds(7)).tenantId());
        RequestGuard.ResultView result = guardB.queryResult("m1", "T1", "grant", "k15", "e1", T0.plusSeconds(8));
        assertEquals("APPLIED", result.state());
        assertEquals("res-15", result.resultRef());
        // 刷新服务重启：新实例基于持久化刷新族继续轮换
        Refresh restarted = IdentityAssembly.wireRefresh(tokens, R_URL, R_USER, R_PASS, refSchema, REFRESH_REGISTRY,
                REFRESH_CONFIG);
        RefreshResponse rotated = restarted.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it15-req"), T0.plusSeconds(10));
        assertEquals(200, rotated.status(), String.valueOf(rotated.body()));
        assertEquals(2, ((Number) rotated.body().get("generation")).intValue());
    }

    // ---------- IT-16 ----------

    @Test
    void it16IssuedTokenCompatibilityFailsClosedForLegacyAndAcceptsNew() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it16", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String access = (String) login.body().get("access_token");
        String idToken = (String) login.body().get("id_token");
        RequestGuard guard = gateway(members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        assertEquals("u1", guard.verifyAccessToken(access, T0.plusSeconds(5), "openid", "c1").subject());
        // 整改前签发的旧格式访问令牌缺少签名保护的 pool 声明：失败关闭，不猜测归属
        String legacyPayload = "{\"iss\":\"" + ISS_A + "\",\"aud\":\"" + AUD_A + "\",\"sub\":\"u1\","
                + "\"client_id\":\"c1\",\"jti\":\"legacy-jti\",\"scope\":\"openid\",\"exp\":"
                + T0.plusSeconds(600).getEpochSecond() + ",\"token_use\":\"access\"}";
        String legacy = RequestGuard.signJwt(KEY_A.keyPair().getPrivate(), KID_A, "RS256", "at+jwt", legacyPayload);
        assertGuardReason("POOL_CLAIM_MISSING", () -> guard.verifyAccessToken(legacy, T0.plusSeconds(5), "openid", "c1"));
        // 整改前 H09 随机 access_token 不是签名 JWT：拒绝
        assertGuardReason("TOKEN_MALFORMED", () -> guard.verifyAccessToken("legacy-opaque-access-token", T0.plusSeconds(5),
                "openid", "c1"));
        // ID Token 不能冒充访问令牌
        assertGuardReason("WRONG_TOKEN_TYPE", () -> guard.verifyAccessToken(idToken, T0.plusSeconds(5), "openid", "c1"));
        // 兼容策略：旧短期访问令牌（TTL 10 分钟）失败关闭，重新登录或刷新获取新契约令牌
        RefreshResponse rotated = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it16-req"), T0.plusSeconds(10));
        assertEquals(200, rotated.status());
        assertEquals("u1", guard.verifyAccessToken((String) rotated.body().get("access_token"), T0.plusSeconds(11),
                "openid", "c1").subject());
    }

    // ---------- IT-17 ----------

    @Test
    void it17RefreshScopeConsistencyNoEscalation() {
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it17", T0);
        Tokens.TokenResponse login = login(tokenRequest(flow, SECRET_C1), POOL_A, "u1", "c1", T0.plusSeconds(2));
        String loginAccess = (String) login.body().get("access_token");
        assertEquals("openid profile", jwtPayload(loginAccess).get("scope"));
        RefreshResponse rotated = refresh.rotate(new RotateCommand("c1", SECRET_C1, lastInitialGrant.refreshToken(),
                "it17-req"), T0.plusSeconds(10));
        assertEquals(200, rotated.status());
        String refreshed = (String) rotated.body().get("access_token");
        assertEquals("openid profile", jwtPayload(refreshed).get("scope"), "刷新不得扩大原授权范围");
        Tokens.UserInfoResponse info = tokens.userInfo(bearer(refreshed), T0.plusSeconds(12));
        assertEquals(200, info.status());
        assertFalse(info.body().containsKey("email"), "原授权未包含 email，刷新后 UserInfo 不得返回");
        AccessTokenPort.IssueRejected rejected = assertThrows(AccessTokenPort.IssueRejected.class,
                () -> tokens.issue(new AccessTokenPort.IssueCommand("it17-esc", POOL_A, "u1", "c1",
                        "openid profile admin", "sess:poolA:u1", T0.plusSeconds(13))));
        assertEquals("SCOPE_ESCALATION", rejected.reason());
    }

    // ---------- IT-18 ----------

    @Test
    void it18ProductionAssemblyStartupCheck() {
        Refresh wired = IdentityAssembly.wireRefresh(tokens, R_URL, R_USER, R_PASS, refSchema, REFRESH_REGISTRY,
                REFRESH_CONFIG);
        assertNotNull(wired);
        assertTrue(tokens instanceof AccessTokenPort);
        H09BffRenewalPort renewal = new H09BffRenewalPort(wired, tokens,
                Map.of(POOL_A, new H09BffRenewalPort.PoolClient("c1", SECRET_C1)), Duration.ofSeconds(60),
                Duration.ofSeconds(20));
        DomainGatewayAuthority authority = new DomainGatewayAuthority(tokens, wired, POOL_A,
                members(new MemberView("m1", "u1", POOL_A, "T1", "o1", false)),
                entries(new EntryView("e1", "appA", "T1", "m1", "o1")));
        assertFalse(authority.signingKeys().isEmpty(), "正式装配必须能从 H07 JWKS 加载签名公钥");
        RequestGuard guard = new RequestGuard(ISS_A, AUD_A, authority, gatewayStore, Duration.ofSeconds(2));
        CodeFlow flow = authorize("appA", "test", "webA", "c1", POOL_A, REDIRECT_C1, "openid profile",
                "alice", "good-alice", "nonce-it18", T0);
        Tokens.TokenResponse login = tokens.token(tokenRequest(flow, SECRET_C1), T0.plusSeconds(2));
        assertTrue(login.ok());
        RefreshResponse rotated = wired.rotate(new RotateCommand("c1", SECRET_C1, wireRefreshToken(wired, "c1"),
                "it18-req"), T0.plusSeconds(10));
        assertEquals(200, rotated.status(), String.valueOf(rotated.body()));
        String refreshed = (String) rotated.body().get("access_token");
        assertEquals("u1", guard.verifyAccessToken(refreshed, T0.plusSeconds(11), "openid", "c1").subject());
        assertEquals(200, tokens.userInfo(bearer(refreshed), T0.plusSeconds(11)).status());
        RequestGuard.ContextView context = guard.createContext(refreshed, "e1", "T1", "m1", "o1", "tab18",
                T0.plusSeconds(12), Duration.ofMinutes(5));
        assertEquals("T1", guard.submitForm(refreshed, context.contextRef(), "tab18", 1, null, T0.plusSeconds(13)).tenantId());
        assertNotNull(renewal);
    }

    /** IT-18 独立启动时通过 H09 初始签发获取当前有效刷新令牌（与登录路径等价）。 */
    private String wireRefreshToken(Refresh service, String clientId) {
        Refresh.InitialGrant grant = service.issueInitial(POOL_A, "u1", clientId, "openid profile",
                H09BffRenewalPort.sharedSessionRef(POOL_A, "u1"), T0.plusSeconds(3));
        return grant.refreshToken();
    }
}

