package hh.acceptance.auth;

import hh.authorizationcode.application.AuthorizationCode;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeOutcome;
import hh.authorizationcode.application.AuthorizationCode.AuthorizeRequest;
import hh.authorizationcode.application.AuthorizationCode.ClientInfo;
import hh.authorizationcode.application.AuthorizationCode.CodeGrant;
import hh.gateway.interfaces.RequestGuard;
import hh.gateway.interfaces.RequestGuard.IdentityClass;
import hh.gateway.interfaces.RequestGuard.KeyState;
import hh.gateway.interfaces.RequestGuard.TrustedContext;
import hh.refresh.application.Refresh;
import hh.refresh.application.Refresh.ClientCredential;
import hh.refresh.application.Refresh.Config;
import hh.refresh.application.Refresh.InitialGrant;
import hh.refresh.application.Refresh.RotateCommand;
import hh.tokens.application.RsaJwtSigner;
import hh.tokens.application.Tokens;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;

/**
 * H12 独立分段性能探针：直接调用真实 IAM 模块（授权码、令牌、刷新、网关守卫），
 * 在真实 PostgreSQL 上测量登录、换码、刷新、鉴权、会话查询五个阶段的分位延迟。
 * 仅用于验收性能分位数，不替代任何业务实现。
 */
public final class StageLatencyProbe {

    private static final String ISS = "https://issuer.h12.example.test";
    private static final String AUD = "api-h12.example.test";
    private static final String POOL = "P";
    private static final String CALLBACK = "https://client.h12.example.invalid/cb";
    private static final String CLIENT_ID = "c1";
    private static final String SECRET = "secret-c1-value";
    private static final String VERIFIER = "verifier-" + "x".repeat(40);
    private static final String CHALLENGE = challenge(VERIFIER);
    private static final String LOGIN = "alice@example.com";
    private static final String PW = "GoodPassw0rd!2026";

    private static final ClientInfo AC_CLIENT = new ClientInfo("A", "test", "webA", CLIENT_ID, "BFF",
            List.of(CALLBACK), List.of("authorization_code"), List.of("openid", "profile"), List.of(POOL), ISS);
    private static final AuthorizationCode.ClientRegistryPort AC_REGISTRY = (appId, env, entryId) ->
            "A".equals(appId) && "test".equals(env) && "webA".equals(entryId) ? AC_CLIENT : null;
    private static final AuthorizationCode.LoginPort LOGIN_PORT = (poolId, login, password) ->
            POOL.equals(poolId) && LOGIN.equals(login) && PW.equals(password) ? "u1" : null;

    private StageLatencyProbe() {
    }

    private static String env(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static String challenge(String verifier) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.UTF_8));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static void recreateSchema(String url, String user, String pass, String schema) throws Exception {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", pass);
        try (Connection conn = DriverManager.getConnection(url, props); Statement st = conn.createStatement()) {
            st.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
            st.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + user);
        }
    }

    private static AuthorizeRequest request(String state) {
        return new AuthorizeRequest("A", "test", "webA", CLIENT_ID, "code", CALLBACK, "openid profile", state,
                "nonce-001", CHALLENGE, "S256", POOL);
    }

    private static String queryParam(String url, String name) {
        String raw = URI.create(url).getRawQuery();
        if (raw == null) {
            return null;
        }
        for (String pair : raw.split("&")) {
            int eq = pair.indexOf('=');
            String key = URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8);
            if (key.equals(name)) {
                return URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8);
            }
        }
        return null;
    }

    private static String issueCode(AuthorizationCode authCode, Instant now, String state) {
        AuthorizeOutcome form = authCode.beginAuthorization(request(state), now);
        AuthorizeOutcome redirect = authCode.completeLogin(form.requestRef(), LOGIN, PW, now.plusSeconds(60));
        return queryParam(redirect.redirectUrl(), "code");
    }

    private static void record(Map<String, Object> stages, String name, int warmup, int samples, int budgetMs,
                               TimedSample action) throws Exception {
        for (int i = 0; i < warmup; i++) {
            action.run(i);
        }
        List<Double> samplesMs = new ArrayList<>();
        for (int i = 0; i < samples; i++) {
            samplesMs.add(action.run(warmup + i));
        }
        Map<String, Object> stage = new LinkedHashMap<>();
        stage.put("warmup", warmup);
        stage.put("samples", samples);
        stage.put("budget_ms", budgetMs);
        stage.put("samples_ms", samplesMs);
        stages.put(name, stage);
    }

    /** 仅统计被测阶段的耗时（毫秒）；前置造数不计入被测阶段。 */
    private interface TimedSample {
        double run(int index) throws Exception;
    }

    private static String jsonNumber(double value) {
        return String.format(java.util.Locale.ROOT, "%.4f", value);
    }

    public static void main(String[] args) throws Exception {
        String root = env("HH_H12_ROOT");
        String url = env("HH_H12_MIGRATOR_JDBC_URL");
        String user = env("HH_H12_MIGRATOR_USER");
        String pass = env("HH_H12_MIGRATOR_PASSWORD");
        String report = env("HH_H12_LATENCY_REPORT");

        String schemaAc = "h12_lat_ac";
        String schemaTok = "h12_lat_tok";
        String schemaRef = "h12_lat_ref";
        recreateSchema(url, user, pass, schemaAc);
        recreateSchema(url, user, pass, schemaTok);
        recreateSchema(url, user, pass, schemaRef);
        AuthorizationCode.migrate(url, user, pass, schemaAc,
                root + "/platform/identity/authorization-code/src/main/resources/db/migration/authcode", null);
        Tokens.migrate(url, user, pass, schemaTok,
                root + "/platform/identity/tokens/src/main/resources/db/migration/tokens", null);
        Refresh.migrate(url, user, pass, schemaRef,
                root + "/platform/identity/refresh/src/main/resources/db/migration/refresh", null);

        AuthorizationCode authCode = AuthorizationCode.of(url, user, pass, schemaAc, AC_REGISTRY, LOGIN_PORT);
        RsaJwtSigner signer = new RsaJwtSigner(List.of(RsaJwtSigner.generate(POOL, ISS, AUD, "kid-perf")));
        Tokens.ClientCredential tokenClient = new Tokens.ClientCredential(CLIENT_ID, POOL, ISS, "CONFIDENTIAL",
                "salt-1", Tokens.secretHash("salt-1", SECRET), Set.of("openid", "profile"), Set.of(CALLBACK));
        Tokens.ClientRegistryPort tokenRegistry = clientId -> CLIENT_ID.equals(clientId) ? tokenClient : null;
        Tokens.CodeExchangePort codeExchange = (clientId, redirectUri, code, verifier, now) -> {
            try {
                CodeGrant grant = authCode.exchangeCode(clientId, code, redirectUri, verifier, now);
                return new Tokens.RedeemedCode(grant.principalId(), grant.poolId(), grant.clientId(),
                        grant.redirectUri(), grant.scope(), grant.nonce(), "sess-" + grant.principalId(),
                        grant.issuer());
            } catch (RuntimeException failure) {
                throw new Tokens.CodeRejected("CODE_REJECTED");
            }
        };
        Tokens.SessionPort sessions = (poolId, principalId, sessionRef, now) ->
                new Tokens.SessionState(true, true, sessionRef, now);
        Tokens.UserClaimsPort claims = (poolId, principalId) ->
                Map.of("sub", principalId, "preferred_username", "alice");
        Tokens tokens = Tokens.of(url, user, pass, schemaTok, tokenRegistry, codeExchange, sessions, claims, signer);

        Refresh.ClientCredential refreshClient = new Refresh.ClientCredential(CLIENT_ID, POOL, "salt-1",
                Refresh.secretHash("salt-1", SECRET), true);
        Refresh.ClientRegistryPort refreshRegistry = clientId -> CLIENT_ID.equals(clientId) ? refreshClient : null;
        Refresh refresh = Refresh.of(url, user, pass, schemaRef, refreshRegistry, tokens,
                Config.of(Duration.ofSeconds(600), Duration.ofSeconds(1800), Duration.ofSeconds(60),
                        Duration.ofSeconds(3600)));

        // 网关真实守卫：注册 RSA 公钥、成员与入口，预签一枚有效期充分的访问令牌
        KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        KeyPair keyPair = generator.generateKeyPair();
        RequestGuard guard = new RequestGuard(ISS, AUD);
        guard.registerKey("k1", keyPair.getPublic(), KeyState.ACTIVE, null);
        guard.registerMember("m1", "sub-P", POOL, "T1", "o1", false);
        guard.registerEntry("e1", "appA", "T1", "m1", "o1");
        Instant now = Instant.now();
        String payload = "{\"iss\":\"" + ISS + "\",\"aud\":\"" + AUD + "\",\"sub\":\"sub-P\",\"pool\":\"P\""
                + ",\"tenant\":\"T1\",\"client_id\":\"webA\",\"jti\":\"jti-perf-1\""
                + ",\"scope\":\"openid profile\",\"exp\":" + now.plusSeconds(3600).getEpochSecond()
                + ",\"token_use\":\"access\"}";
        String accessJwt = RequestGuard.signJwt(keyPair.getPrivate(), "k1", "RS256", "at+jwt", payload);

        Map<String, Object> stages = new LinkedHashMap<>();
        record(stages, "login", 5, 30, 2000, i -> {
            long start = System.nanoTime();
            AuthorizeOutcome form = authCode.beginAuthorization(request("st-login-" + i), Instant.now());
            authCode.completeLogin(form.requestRef(), LOGIN, PW, Instant.now().plusSeconds(60));
            return (System.nanoTime() - start) / 1_000_000.0;
        });
        record(stages, "code_exchange", 3, 25, 500, i -> {
            Instant moment = Instant.now();
            // 先在计时外生成一次性授权码，只度量令牌端点换码阶段
            String code = issueCode(authCode, moment, "st-exchange-" + i + "-" + System.nanoTime());
            String basic = "Basic " + Base64.getEncoder().encodeToString((CLIENT_ID + ":" + SECRET)
                    .getBytes(StandardCharsets.UTF_8));
            Map<String, String> form = new LinkedHashMap<>();
            form.put("grant_type", "authorization_code");
            form.put("code", code);
            form.put("redirect_uri", CALLBACK);
            form.put("code_verifier", VERIFIER);
            long start = System.nanoTime();
            Tokens.TokenResponse response = tokens.token(new Tokens.TokenRequest(basic, form), moment);
            double elapsed = (System.nanoTime() - start) / 1_000_000.0;
            if (!response.ok()) {
                throw new IllegalStateException("exchange failed: " + response.error());
            }
            return elapsed;
        });
        record(stages, "refresh", 3, 25, 500, i -> {
            Instant moment = Instant.now();
            // 先在计时外签发初始刷新令牌，只度量轮换阶段
            InitialGrant grant = refresh.issueInitial(POOL, "subj", CLIENT_ID, "openid", "sess-subj", moment);
            long start = System.nanoTime();
            Refresh.RefreshResponse response = refresh.rotate(new RotateCommand(CLIENT_ID, SECRET,
                    grant.refreshToken(), "req-perf-" + i + "-" + System.nanoTime()), moment.plusSeconds(1));
            double elapsed = (System.nanoTime() - start) / 1_000_000.0;
            if (!response.ok()) {
                throw new IllegalStateException("refresh failed: " + response.error());
            }
            return elapsed;
        });
        record(stages, "authorize", 10, 150, 100, i -> {
            long start = System.nanoTime();
            TrustedContext context = guard.enter(accessJwt, "/v1/entries", IdentityClass.MEMBER, Map.of(), true,
                    Instant.now(), "openid", "webA");
            double elapsed = (System.nanoTime() - start) / 1_000_000.0;
            if (context == null) {
                throw new IllegalStateException("guard returned null context");
            }
            return elapsed;
        });
        record(stages, "session_query", 5, 40, 200, i -> {
            long start = System.nanoTime();
            refresh.session(POOL, "subj");
            return (System.nanoTime() - start) / 1_000_000.0;
        });

        StringBuilder out = new StringBuilder();
        out.append("{\"stages\":{");
        boolean firstStage = true;
        for (Map.Entry<String, Object> entry : stages.entrySet()) {
            if (!firstStage) {
                out.append(",");
            }
            firstStage = false;
            @SuppressWarnings("unchecked")
            Map<String, Object> stage = (Map<String, Object>) entry.getValue();
            out.append("\"").append(entry.getKey()).append("\":{");
            out.append("\"warmup\":").append(stage.get("warmup")).append(",");
            out.append("\"samples\":").append(stage.get("samples")).append(",");
            out.append("\"budget_ms\":").append(stage.get("budget_ms")).append(",");
            out.append("\"samples_ms\":[");
            @SuppressWarnings("unchecked")
            List<Double> values = (List<Double>) stage.get("samples_ms");
            for (int i = 0; i < values.size(); i++) {
                if (i > 0) {
                    out.append(",");
                }
                out.append(jsonNumber(values.get(i)));
            }
            out.append("]}");
        }
        out.append("}}");
        java.nio.file.Files.writeString(java.nio.file.Path.of(report), out.toString());
    }
}
