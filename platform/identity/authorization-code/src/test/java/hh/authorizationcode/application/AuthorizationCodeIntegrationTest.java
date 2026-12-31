package hh.authorizationcode.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.authorizationcode.application.AuthorizationCode.AuthorizeOutcome;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeRequest;
import hh.authorizationcode.application.AuthorizationCode.AuthorizationCodeException;
import hh.authorizationcode.application.AuthorizationCode.ClientInfo;
import hh.authorizationcode.application.AuthorizationCode.ClientRegistryPort;
import hh.authorizationcode.application.AuthorizationCode.CodeGrant;
import hh.authorizationcode.application.AuthorizationCode.ErrorCode;
import hh.authorizationcode.application.AuthorizationCode.LoginPort;
import java.net.URI;
import java.net.URLDecoder;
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
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

/** H06 真实 PostgreSQL 集成测试：授权表单、精确回调、池绑定、S256 PKCE、一次性授权码、并发换码与脱敏阶段事件。 */
class AuthorizationCodeIntegrationTest {
    private static final String ROOT = env("HH_H06_ROOT", ".");
    private static final String M_URL = env("HH_H06_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H06_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H06_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H06_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H06_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H06_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/authorization-code/src/main/resources/db/migration/authcode");
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String CALLBACK = "https://client.example.invalid/callback";
    private static final String ISSUER = "https://idp-a.example.invalid";
    private static final String CLIENT_ID = "c1";
    private static final String PW = "GoodPassw0rd!2026";
    private static final String LOGIN = "alice@example.com";
    private static final String VERIFIER = "verifier-" + "x".repeat(40);
    private static final String CHALLENGE = challenge(VERIFIER);
    private static final ClientInfo CLIENT = new ClientInfo("A", "test", "webA", CLIENT_ID, "BFF",
            List.of(CALLBACK), List.of("authorization_code"), List.of("openid", "profile"), List.of("P"), ISSUER);
    private static final ClientRegistryPort REGISTRY = (appId, env, entryId) ->
            "A".equals(appId) && "test".equals(env) && "webA".equals(entryId) ? CLIENT : null;
    private static final LoginPort LOGIN_PORT = (poolId, login, password) ->
            "P".equals(poolId) && LOGIN.equals(login) && PW.equals(password) ? "u1" : null;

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

    private static String challenge(String verifier) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.UTF_8));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "h06_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        AuthorizationCode.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static AuthorizationCode svc(String schema) {
        return AuthorizationCode.of(R_URL, R_USER, R_PASS, schema, REGISTRY, LOGIN_PORT);
    }

    private static AuthorizationCodeException expectError(ErrorCode code, Runnable action) {
        AuthorizationCodeException error = assertThrows(AuthorizationCodeException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static AuthorizeRequest request(String responseType, String scope, String state, String nonce,
                                            String challenge, String method, String pool, String redirectUri,
                                            String clientId) {
        return new AuthorizeRequest("A", "test", "webA", clientId, responseType, redirectUri, scope, state, nonce,
                challenge, method, pool);
    }

    private static AuthorizeRequest valid(String state) {
        return request("code", "openid profile", state, "nonce-001", CHALLENGE, "S256", "P", CALLBACK, CLIENT_ID);
    }

    private static Map<String, String> query(String url) {
        Map<String, String> params = new LinkedHashMap<>();
        String raw = URI.create(url).getRawQuery();
        if (raw == null) {
            return params;
        }
        for (String pair : raw.split("&")) {
            int eq = pair.indexOf('=');
            String key = URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8);
            String value = URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8);
            params.put(key, value);
        }
        return params;
    }

    /** 走完表单登录并返回本次签发的原始授权码。 */
    private static String issueCode(AuthorizationCode s, Instant now, String state) {
        AuthorizeOutcome form = s.beginAuthorization(valid(state), now);
        AuthorizeOutcome redirect = s.completeLogin(form.requestRef(), LOGIN, PW, now.plusSeconds(60));
        return query(redirect.redirectUrl()).get("code");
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

    // ---------- AC01 ----------

    @Test
    void ac01AuthorizationCodeBindsAndExchangesOnce() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            AuthorizeOutcome form = s.beginAuthorization(valid("st-001"), T0);
            assertFalse(form.redirected());
            assertNull(form.localError());
            assertNotNull(form.requestRef());
            assertNotNull(form.formHtml());
            assertEquals(1, s.countRows("authorize_request"));
            assertEquals("PENDING", s.requestStatus(form.requestRef()));
            AuthorizeOutcome redirect = s.completeLogin(form.requestRef(), LOGIN, PW, sec(60));
            assertTrue(redirect.redirected());
            Map<String, String> params = query(redirect.redirectUrl());
            assertEquals(Set.of("code", "state", "iss"), params.keySet());
            assertEquals("st-001", params.get("state"));
            assertEquals(ISSUER, params.get("iss"));
            String code = params.get("code");
            assertEquals(43, code.length());
            assertEquals("CODE_ISSUED", s.requestStatus(form.requestRef()));
            assertEquals(1, s.countRows("auth_code"));
            // 授权码仅保存 SHA-256 摘要，不保存原始授权码
            List<String> hashes = queryRows(schema, "SELECT code_hash FROM {s}.auth_code");
            assertEquals(List.of(sha256Hex(code)), hashes);
            assertNotEquals(code, hashes.get(0));
            // 换码：批量绑定主体、客户端、精确回调、nonce、范围、S256 与登记 issuer
            CodeGrant grant = s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(120));
            assertEquals("u1", grant.principalId());
            assertEquals("P", grant.poolId());
            assertEquals(CLIENT_ID, grant.clientId());
            assertEquals(CALLBACK, grant.redirectUri());
            assertEquals("openid profile", grant.scope());
            assertEquals("nonce-001", grant.nonce());
            assertEquals(ISSUER, grant.issuer());
            assertEquals(sec(60), grant.issuedAt());
            assertEquals(sec(120), grant.consumedAt());
            // 第二次换码：拒绝且不产生新授权、不改变已消费记录
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(130)));
            List<String> states = queryRows(schema, "SELECT status || '|' || (consumed_at = timestamptz '2026-12-31 00:02:00+00') "
                    + "FROM {s}.auth_code");
            assertEquals(1, states.size());
            assertEquals("CONSUMED|true", states.get(0));
            assertEquals(1, s.countRows("auth_code"));
            assertTrue(s.events().contains("EXCHANGE|DENIED|CODE_REPLAY"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ConcurrentExchangeOnlyOneSucceeds() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            String code = issueCode(s, T0, "st-conc");
            CountDownLatch start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(2);
            List<Object> outcomes = new ArrayList<>();
            try {
                List<Future<Object>> futures = new ArrayList<>();
                for (int i = 0; i < 2; i++) {
                    futures.add(pool.submit(() -> {
                        start.await();
                        try {
                            return s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(120));
                        } catch (AuthorizationCodeException error) {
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
            long successes = outcomes.stream().filter(o -> o instanceof CodeGrant).count();
            long invalid = outcomes.stream().filter(o -> o == ErrorCode.INVALID_GRANT).count();
            assertEquals(1, successes);
            assertEquals(1, invalid);
            assertEquals(1, s.countRows("auth_code"));
            assertEquals(List.of("CONSUMED|true"),
                    queryRows(schema, "SELECT status || '|' || (consumed_at = timestamptz '2026-12-31 00:02:00+00') "
                            + "FROM {s}.auth_code"));
            long successEvents = s.events().stream().filter(e -> e.equals("EXCHANGE|SUCCESS|CODE_CONSUMED")).count();
            long replayEvents = s.events().stream().filter(e -> e.equals("EXCHANGE|DENIED|CODE_REPLAY")).count();
            assertEquals(1, successEvents);
            assertEquals(1, replayEvents);
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ExpiredCodeAndWrongClientRedirectVerifierNoNewGrant() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // 过期授权码：代码 2 分钟 TTL 到期时刻拒绝并标记 EXPIRED
            String expiredCode = issueCode(s, T0, "st-exp");
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, expiredCode, CALLBACK, VERIFIER, sec(180)));
            assertTrue(s.events().contains("EXCHANGE|DENIED|CODE_EXPIRED"));
            // 错误客户端、错误回调、错误 verifier（含非法格式）：均不产生新授权且不消费仍有效授权码
            String code = issueCode(s, T0, "st-wrong");
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode("c2", code, CALLBACK, VERIFIER, sec(30)));
            expectError(ErrorCode.INVALID_GRANT, () ->
                    s.exchangeCode(CLIENT_ID, code, "https://client.example.invalid/other", VERIFIER, sec(31)));
            String wrongVerifier = "wrong-verifier-" + "y".repeat(40);
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, code, CALLBACK, wrongVerifier, sec(32)));
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, code, CALLBACK, "short", sec(33)));
            assertTrue(s.events().contains("EXCHANGE|DENIED|CLIENT_MISMATCH"));
            assertTrue(s.events().contains("EXCHANGE|DENIED|REDIRECT_MISMATCH"));
            assertTrue(s.events().contains("EXCHANGE|DENIED|PKCE_FAILED"));
            assertEquals(2, s.countRows("auth_code"));
            List<String> statuses = queryRows(schema, "SELECT status FROM {s}.auth_code ORDER BY issued_at");
            assertEquals(List.of("EXPIRED", "ACTIVE"), statuses);
            // 正确参数仍可成功换码一次，证明前述错误未消耗有效码
            CodeGrant grant = s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(40));
            assertEquals("u1", grant.principalId());
            assertEquals(List.of("EXPIRED", "CONSUMED"),
                    queryRows(schema, "SELECT status FROM {s}.auth_code ORDER BY issued_at"));
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(41)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01PkceS256RequiredPlainAndMissingRejected() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // plain 挑战与缺失/非法挑战、隐式响应类型：合法回调下以 redirect error 拒绝且不签发授权码
            AuthorizeOutcome plain = s.beginAuthorization(request("code", "openid", "st-plain", null, CHALLENGE, "plain",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertTrue(plain.redirected());
            assertEquals("invalid_request", query(plain.redirectUrl()).get("error"));
            AuthorizeOutcome missingMethod = s.beginAuthorization(request("code", "openid", "st-m", null, CHALLENGE, null,
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("invalid_request", query(missingMethod.redirectUrl()).get("error"));
            AuthorizeOutcome missingChallenge = s.beginAuthorization(request("code", "openid", "st-c", null, null, "S256",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("invalid_request", query(missingChallenge.redirectUrl()).get("error"));
            AuthorizeOutcome shortChallenge = s.beginAuthorization(request("code", "openid", "st-s", null, "short", "S256",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("invalid_request", query(shortChallenge.redirectUrl()).get("error"));
            AuthorizeOutcome implicit = s.beginAuthorization(request("token", "openid", "st-i", null, CHALLENGE, "S256",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("unsupported_response_type", query(implicit.redirectUrl()).get("error"));
            AuthorizeOutcome idToken = s.beginAuthorization(request("id_token", "openid", "st-id", null, CHALLENGE, "S256",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("unsupported_response_type", query(idToken.redirectUrl()).get("error"));
            assertEquals(0, s.countRows("auth_code"));
            assertEquals(6, s.countRows("authorize_request"));
            // 全部错误事务均记录了错误状态和阶段
            long errors = s.events().stream().filter(e -> e.equals("AUTHORIZE|ERROR|INVALID_REQUEST")).count();
            assertEquals(4, errors);
            long unsupported = s.events().stream().filter(e -> e.equals("AUTHORIZE|ERROR|UNSUPPORTED_RESPONSE_TYPE")).count();
            assertEquals(2, unsupported);
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ExpiredRequestAndDeniedLoginNoCode() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // 请求事务到期（精确到期时刻）→ 仅 error、state、iss，不签发授权码
            AuthorizeOutcome r1 = s.beginAuthorization(valid("st-req-exp"), T0);
            AuthorizeOutcome expired = s.completeLogin(r1.requestRef(), LOGIN, PW, sec(600));
            Map<String, String> expiredParams = query(expired.redirectUrl());
            assertEquals(Set.of("error", "state", "iss"), expiredParams.keySet());
            assertEquals("login_required", expiredParams.get("error"));
            assertEquals("st-req-exp", expiredParams.get("state"));
            assertEquals(ISSUER, expiredParams.get("iss"));
            assertEquals("ERROR", s.requestStatus(r1.requestRef()));
            assertEquals(0, s.countRows("auth_code"));
            // 登录失败：事务标记 DENIED 并返回 access_denied，不签发授权码
            AuthorizeOutcome r2 = s.beginAuthorization(valid("st-badpw"), T0);
            AuthorizeOutcome denied = s.completeLogin(r2.requestRef(), LOGIN, "WrongPassw0rd!2026", sec(10));
            Map<String, String> deniedParams = query(denied.redirectUrl());
            assertEquals(Set.of("error", "state", "iss"), deniedParams.keySet());
            assertEquals("access_denied", deniedParams.get("error"));
            assertEquals("DENIED", s.requestStatus(r2.requestRef()));
            assertTrue(s.events().contains("LOGIN|DENIED|LOGIN_FAILED"));
            assertTrue(s.events().contains("AUTHORIZE|ERROR|REQUEST_EXPIRED"));
            // 已拒绝事务重复提交登录：拒绝且零写
            int eventsBefore = s.countRows("authorize_event");
            expectError(ErrorCode.REQUEST_NOT_PENDING, () -> s.completeLogin(r2.requestRef(), LOGIN, PW, sec(11)));
            assertEquals(eventsBefore, s.countRows("authorize_event"));
            assertEquals(0, s.countRows("auth_code"));
            String row = queryRows(schema, "SELECT status || '|' || coalesce(error_code, '-') || '|' || "
                    + "coalesce(subject_principal, '-') FROM {s}.authorize_request WHERE request_ref = '" + r2.requestRef() + "'").get(0);
            assertEquals("DENIED|access_denied|-", row);
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02InvalidRedirectLocalRejectNoRedirect() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // 未登记客户端：本地拒绝，不重定向、不创建请求
            AuthorizeOutcome unknown = s.beginAuthorization(request("code", "openid", "st-u", null, CHALLENGE, "S256",
                    "P", CALLBACK, "ghost-client"), T0);
            assertFalse(unknown.redirected());
            assertNull(unknown.redirectUrl());
            assertEquals("invalid_client", unknown.localError());
            assertNull(unknown.formHtml());
            // 精确回调不匹配：外域、附加路径、附加查询均本地拒绝
            for (String bad : List.of("https://evil.example.invalid/callback", CALLBACK + "/extra", CALLBACK + "?x=1",
                    "http://client.example.invalid/callback")) {
                AuthorizeOutcome rejected = s.beginAuthorization(request("code", "openid", "st-r", null, CHALLENGE, "S256",
                        "P", bad, CLIENT_ID), T0);
                assertFalse(rejected.redirected(), bad);
                assertNull(rejected.redirectUrl(), bad);
                assertEquals("invalid_redirect_uri", rejected.localError(), bad);
            }
            assertEquals(0, s.countRows("authorize_request"));
            assertEquals(0, s.countRows("auth_code"));
            List<String> events = s.events();
            assertEquals(1, events.stream().filter(e -> e.equals("REQUEST_LOCAL|ERROR|INVALID_CLIENT")).count());
            assertEquals(4, events.stream().filter(e -> e.equals("REQUEST_LOCAL|ERROR|INVALID_REDIRECT_URI")).count());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02RedirectErrorsCarryOnlyErrorStateIss() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            record Bad(String name, AuthorizeRequest request, String expectedError) {
            }
            List<Bad> bads = List.of(
                    new Bad("implicit", request("token", "openid", "s1", null, CHALLENGE, "S256", "P", CALLBACK, CLIENT_ID),
                            "unsupported_response_type"),
                    new Bad("scope-extra", request("code", "openid email", "s2", null, CHALLENGE, "S256", "P", CALLBACK,
                            CLIENT_ID), "invalid_scope"),
                    new Bad("openid-missing", request("code", "profile", "s3", null, CHALLENGE, "S256", "P", CALLBACK,
                            CLIENT_ID), "invalid_scope"),
                    new Bad("pool-unbound", request("code", "openid", "s4", null, CHALLENGE, "S256", "Q", CALLBACK,
                            CLIENT_ID), "invalid_request"),
                    new Bad("plain", request("code", "openid", "s5", null, CHALLENGE, "plain", "P", CALLBACK, CLIENT_ID),
                            "invalid_request"));
            for (Bad bad : bads) {
                AuthorizeOutcome outcome = s.beginAuthorization(bad.request(), T0);
                assertTrue(outcome.redirected(), bad.name());
                assertTrue(outcome.redirectUrl().startsWith(CALLBACK + "?"), bad.name());
                Map<String, String> params = query(outcome.redirectUrl());
                // 合法回调被拒时只返回 error、state、iss 三项
                assertEquals(Set.of("error", "state", "iss"), params.keySet(), bad.name());
                assertEquals(bad.expectedError(), params.get("error"), bad.name());
                assertEquals(bad.request().state(), params.get("state"), bad.name());
                assertEquals(ISSUER, params.get("iss"), bad.name());
                assertFalse(outcome.redirectUrl().contains("code="), bad.name());
            }
            assertEquals(0, s.countRows("auth_code"));
            assertEquals(bads.size(), s.countRows("authorize_request"));
            assertEquals(List.of("ERROR", "ERROR", "ERROR", "ERROR", "ERROR"),
                    queryRows(schema, "SELECT status FROM {s}.authorize_request ORDER BY created_at, request_ref"));
            // 用户拒绝：仅 error、state、iss
            AuthorizeOutcome pending = s.beginAuthorization(valid("st-deny"), T0);
            AuthorizeOutcome denied = s.denyAuthorization(pending.requestRef(), sec(5));
            Map<String, String> deniedParams = query(denied.redirectUrl());
            assertEquals(Set.of("error", "state", "iss"), deniedParams.keySet());
            assertEquals("access_denied", deniedParams.get("error"));
            assertEquals("st-deny", deniedParams.get("state"));
            assertEquals("DENIED", s.requestStatus(pending.requestRef()));
            assertEquals(0, s.countRows("auth_code"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02EventsRedactedStageTrace() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // 1 本地拒绝（未批准回调）
            s.beginAuthorization(request("code", "openid", "st1", null, CHALLENGE, "S256", "P",
                    "https://evil.example.invalid/cb", CLIENT_ID), T0);
            // 2 合法回调下隐式授权拒绝
            s.beginAuthorization(request("token", "openid", "st2", null, CHALLENGE, "S256", "P", CALLBACK, CLIENT_ID), T0);
            // 3 登录失败
            AuthorizeOutcome r3 = s.beginAuthorization(valid("st3"), T0);
            s.completeLogin(r3.requestRef(), LOGIN, "WrongPassw0rd!2026", sec(1));
            // 4 登录成功签发授权码
            AuthorizeOutcome r4 = s.beginAuthorization(valid("st4"), T0);
            AuthorizeOutcome redirect = s.completeLogin(r4.requestRef(), LOGIN, PW, sec(2));
            String code = query(redirect.redirectUrl()).get("code");
            String wrongVerifier = "wrong-verifier-" + "z".repeat(40);
            // 5 PKCE 失败
            expectError(ErrorCode.INVALID_GRANT, () -> s.exchangeCode(CLIENT_ID, code, CALLBACK, wrongVerifier, sec(3)));
            // 6 换码成功
            s.exchangeCode(CLIENT_ID, code, CALLBACK, VERIFIER, sec(4));
            List<String> events = s.events();
            assertEquals(List.of(
                    "REQUEST_LOCAL|ERROR|INVALID_REDIRECT_URI",
                    "AUTHORIZE|ERROR|UNSUPPORTED_RESPONSE_TYPE",
                    "AUTHORIZE|SUCCESS|FORM_REQUIRED",
                    "LOGIN|DENIED|LOGIN_FAILED",
                    "AUTHORIZE|SUCCESS|FORM_REQUIRED",
                    "LOGIN|SUCCESS|CODE_ISSUED",
                    "EXCHANGE|DENIED|PKCE_FAILED",
                    "EXCHANGE|SUCCESS|CODE_CONSUMED"), events);
            // 全表文本列脱敏扫描：不含登录标识、密码、授权码、verifier
            List<String> secrets = List.of(LOGIN, PW, code, VERIFIER, wrongVerifier, "WrongPassw0rd!2026");
            List<String> rows = new ArrayList<>();
            rows.addAll(queryRows(schema, "SELECT request_ref || '|' || app_id || '|' || env || '|' || entry_id || '|' || "
                    + "client_id || '|' || pool_id || '|' || redirect_uri || '|' || scope || '|' || state || '|' || "
                    + "coalesce(nonce, '-') || '|' || code_challenge || '|' || issuer || '|' || status || '|' || "
                    + "coalesce(error_code, '-') || '|' || coalesce(subject_principal, '-') AS row FROM {s}.authorize_request"));
            rows.addAll(queryRows(schema, "SELECT code_hash || '|' || request_ref || '|' || client_id || '|' || pool_id || "
                    + "'|' || principal_id || '|' || redirect_uri || '|' || scope || '|' || coalesce(nonce, '-') || '|' || "
                    + "code_challenge || '|' || issuer || '|' || status AS row FROM {s}.auth_code"));
            rows.addAll(queryRows(schema, "SELECT request_ref || '|' || stage || '|' || result || '|' || reason AS row "
                    + "FROM {s}.authorize_event"));
            for (String row : rows) {
                for (String secret : secrets) {
                    assertFalse(row.contains(secret), "secret leaked: " + secret);
                }
            }
            assertFalse(s.events().toString().contains(LOGIN));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- OI03 ----------

    @Test
    void oi03AuthorizeSuccessResponseAndDefaultForm() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            AuthorizeOutcome form = s.beginAuthorization(valid("st-oi"), T0);
            assertFalse(form.redirected());
            String html = form.formHtml();
            assertTrue(html.startsWith("<form method=\"post\" action=\"/oauth2/authorize\">"));
            assertTrue(html.contains("name=\"request_ref\" value=\"" + form.requestRef() + "\""));
            assertTrue(html.contains("name=\"login\""));
            assertTrue(html.contains("name=\"password\""));
            assertFalse(html.contains("http://"));
            assertFalse(html.contains("https://"));
            AuthorizeOutcome redirect = s.completeLogin(form.requestRef(), LOGIN, PW, sec(30));
            assertTrue(redirect.redirectUrl().startsWith(CALLBACK + "?"));
            Map<String, String> params = query(redirect.redirectUrl());
            assertEquals(Set.of("code", "state", "iss"), params.keySet());
            assertEquals("st-oi", params.get("state"));
            assertEquals(ISSUER, params.get("iss"));
            assertNotNull(params.get("code"));
            // 授权响应差异：成功请求为 CODE_ISSUED；授权码绑定完整字段
            assertEquals("CODE_ISSUED", s.requestStatus(form.requestRef()));
            CodeGrant grant = s.exchangeCode(CLIENT_ID, params.get("code"), CALLBACK, VERIFIER, sec(60));
            assertEquals(CALLBACK, grant.redirectUri());
            assertEquals("openid profile", grant.scope());
            assertEquals("nonce-001", grant.nonce());
            assertEquals(ISSUER, grant.issuer());
            assertEquals("u1", grant.principalId());
            assertEquals("P", grant.poolId());
            List<String> codeRows = queryRows(schema, "SELECT redirect_uri || '|' || scope || '|' || coalesce(nonce, '-') || "
                    + "'|' || code_challenge_method || '|' || pool_id || '|' || issuer FROM {s}.auth_code");
            assertEquals(List.of(CALLBACK + "|openid profile|nonce-001|S256|P|" + ISSUER), codeRows);
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void oi03ErrorStagesAndPoolBindingRecorded() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            AuthorizationCode s = svc(schema);
            // 本地拒绝（未批准回调）
            AuthorizeOutcome local = s.beginAuthorization(request("code", "openid", "e1", null, CHALLENGE, "S256", "P",
                    "https://evil.example.invalid/cb", CLIENT_ID), T0);
            assertFalse(local.redirected());
            // 合法回调但池未绑定：redirect error 且请求事务记录错误阶段
            AuthorizeOutcome pool = s.beginAuthorization(request("code", "openid", "e2", null, CHALLENGE, "S256", "Q",
                    CALLBACK, CLIENT_ID), T0);
            assertTrue(pool.redirected());
            assertEquals("invalid_request", query(pool.redirectUrl()).get("error"));
            assertEquals("ERROR", s.requestStatus(pool.requestRef()));
            // 范围非法
            AuthorizeOutcome scope = s.beginAuthorization(request("code", "openid email", "e3", null, CHALLENGE, "S256",
                    "P", CALLBACK, CLIENT_ID), T0);
            assertEquals("invalid_scope", query(scope.redirectUrl()).get("error"));
            // 表单拒绝
            AuthorizeOutcome pending = s.beginAuthorization(valid("e4"), T0);
            AuthorizeOutcome denied = s.denyAuthorization(pending.requestRef(), sec(5));
            assertEquals("access_denied", query(denied.redirectUrl()).get("error"));
            assertEquals("DENIED", s.requestStatus(pending.requestRef()));
            // 到期
            AuthorizeOutcome expiredReq = s.beginAuthorization(valid("e5"), T0);
            AuthorizeOutcome expired = s.completeLogin(expiredReq.requestRef(), LOGIN, PW, sec(600));
            assertEquals("login_required", query(expired.redirectUrl()).get("error"));
            assertEquals("ERROR", s.requestStatus(expiredReq.requestRef()));
            // 差异化的错误码与阶段记录
            Map<String, String> errorsByState = new LinkedHashMap<>();
            for (String row : queryRows(schema, "SELECT state || '|' || status || '|' || coalesce(error_code, '-') "
                    + "FROM {s}.authorize_request ORDER BY created_at, request_ref")) {
                String[] parts = row.split("\\|");
                errorsByState.put(parts[0], parts[1] + "|" + parts[2]);
            }
            assertEquals("ERROR|invalid_request", errorsByState.get("e2"));
            assertEquals("ERROR|invalid_scope", errorsByState.get("e3"));
            assertEquals("DENIED|access_denied", errorsByState.get("e4"));
            assertEquals("ERROR|expired", errorsByState.get("e5"));
            List<String> events = s.events();
            assertTrue(events.contains("REQUEST_LOCAL|ERROR|INVALID_REDIRECT_URI"));
            assertTrue(events.contains("AUTHORIZE|ERROR|INVALID_REQUEST"));
            assertTrue(events.contains("AUTHORIZE|ERROR|INVALID_SCOPE"));
            assertTrue(events.contains("LOGIN|DENIED|ACCESS_DENIED"));
            assertTrue(events.contains("AUTHORIZE|ERROR|REQUEST_EXPIRED"));
            assertEquals(0, s.countRows("auth_code"));
        } finally {
            dropSchema(schema);
        }
    }
}
