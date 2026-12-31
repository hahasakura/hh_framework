package hh.tokens.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.tokens.application.Tokens.ClientCredential;
import hh.tokens.application.Tokens.CodeExchangePort;
import hh.tokens.application.Tokens.CodeRejected;
import hh.tokens.application.Tokens.RevocationRequest;
import hh.tokens.application.Tokens.RevocationResult;
import hh.tokens.application.Tokens.RedeemedCode;
import hh.tokens.application.Tokens.SessionPort;
import hh.tokens.application.Tokens.SessionState;
import hh.tokens.application.Tokens.SignerPort;
import hh.tokens.application.Tokens.TokenRequest;
import hh.tokens.application.Tokens.TokenResponse;
import hh.tokens.application.Tokens.UserClaimsPort;
import hh.tokens.application.Tokens.UserInfoResponse;
import hh.tokens.application.Tokens.VerifiedJwt;
import java.math.BigInteger;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.RSAPublicKeySpec;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** H07 真实 PostgreSQL 集成测试：机密客户端认证、换码签发、独立客户端验签、用户信息、范围裁剪、停用主体与撤销端口。 */
class TokensIntegrationTest {
    private static final String ROOT = env("HH_H07_ROOT", ".");
    private static final String M_URL = env("HH_H07_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H07_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H07_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H07_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H07_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H07_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/tokens/src/main/resources/db/migration/tokens");

    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final String CALLBACK = "https://client.example.invalid/cb";
    private static final String POOL_A = "poolA";
    private static final String POOL_B = "poolB";
    private static final String ISS_A = "https://idp-a.example.invalid";
    private static final String ISS_B = "https://idp-b.example.invalid";
    private static final String AUD_A = "api-a.example.invalid";
    private static final String AUD_B = "api-b.example.invalid";
    private static final String KID_A = "kid-a";
    private static final String KID_B = "kid-b";
    private static final String SECRET_1 = "secret-c1-value";
    private static final String SECRET_2 = "secret-c2-value";
    private static final String VERIFIER = "verifier-" + "x".repeat(40);
    private static final RsaJwtSigner SIGNER = new RsaJwtSigner(List.of(
            RsaJwtSigner.generate(POOL_A, ISS_A, AUD_A, KID_A),
            RsaJwtSigner.generate(POOL_B, ISS_B, AUD_B, KID_B)));
    private static final ClientCredential C1 = new ClientCredential("c1", POOL_A, ISS_A, "CONFIDENTIAL", "salt-1",
            Tokens.secretHash("salt-1", SECRET_1), Set.of("openid", "profile"), Set.of(CALLBACK));
    private static final ClientCredential C2 = new ClientCredential("c2", POOL_B, ISS_B, "CONFIDENTIAL", "salt-2",
            Tokens.secretHash("salt-2", SECRET_2), Set.of("openid", "profile", "email"), Set.of(CALLBACK));
    private static final ClientCredential PUB = new ClientCredential("pub1", POOL_A, ISS_A, "PUBLIC", "salt-3",
            Tokens.secretHash("salt-3", "public-secret"), Set.of("openid"), Set.of(CALLBACK));
    private static final ClientCredential WRONG_POOL = new ClientCredential("cx", POOL_A, ISS_B, "CONFIDENTIAL",
            "salt-4", Tokens.secretHash("salt-4", "secret-cx"), Set.of("openid"), Set.of(CALLBACK));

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
        String schema = "h07_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
        Tokens.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    /** 内存态授权码公开端口桩：模拟 H06 一次性消费、过期、客户端/回调/PKCE 校验拒绝矩阵。 */
    static final class CodeBox implements CodeExchangePort {
        private final Map<String, Entry> codes = new HashMap<>();

        record Entry(String clientId, String principal, String poolId, String issuer, String redirectUri, String scope,
                     String nonce, String sessionRef, String verifier, Instant expiresAt, boolean[] consumed) {
        }

        void add(String code, String clientId, String principal, String poolId, String issuer, String scope,
                 String nonce, Instant expiresAt) {
            codes.put(code, new Entry(clientId, principal, poolId, issuer, CALLBACK, scope, nonce, "sess-" + principal,
                    VERIFIER, expiresAt, new boolean[1]));
        }

        boolean consumed(String code) {
            return codes.get(code).consumed()[0];
        }

        @Override
        public RedeemedCode redeem(String clientId, String redirectUri, String code, String codeVerifier, Instant now)
                throws CodeRejected {
            Entry entry = codes.get(code);
            if (entry == null) {
                throw new CodeRejected("UNKNOWN_CODE");
            }
            if (!entry.clientId().equals(clientId)) {
                throw new CodeRejected("CLIENT_MISMATCH");
            }
            if (!entry.redirectUri().equals(redirectUri)) {
                throw new CodeRejected("REDIRECT_MISMATCH");
            }
            if (!entry.verifier().equals(codeVerifier)) {
                throw new CodeRejected("PKCE_FAILED");
            }
            if (entry.consumed()[0]) {
                throw new CodeRejected("CODE_REPLAY");
            }
            if (!now.isBefore(entry.expiresAt())) {
                throw new CodeRejected("CODE_EXPIRED");
            }
            entry.consumed()[0] = true;
            return new RedeemedCode(entry.principal(), entry.poolId(), entry.clientId(), entry.redirectUri(),
                    entry.scope(), entry.nonce(), entry.sessionRef(), entry.issuer());
        }
    }

    /** 会话与主体状态桩：可按主体切换存活状态。 */
    static final class Sessions implements SessionPort {
        private final Map<String, boolean[]> flags = new HashMap<>();

        void set(String subject, boolean alive, boolean active) {
            flags.put(subject, new boolean[]{alive, active});
        }

        @Override
        public SessionState check(String poolId, String principalId, String sessionRef, Instant now) {
            boolean[] state = flags.getOrDefault(principalId, new boolean[]{true, true});
            return new SessionState(state[0], state[1], "sess-" + principalId, T0.minusSeconds(90));
        }
    }

    private static final UserClaimsPort CLAIMS = (poolId, subject) -> {
        if ("u1".equals(subject)) {
            Map<String, Object> claims = new LinkedHashMap<>();
            claims.put("name", "Alice Zhang");
            claims.put("preferred_username", "alice");
            claims.put("email", "alice@example.com");
            claims.put("email_verified", true);
            claims.put("roles", List.of("platform-admin"));
            return claims;
        }
        if ("u2".equals(subject)) {
            Map<String, Object> claims = new LinkedHashMap<>();
            claims.put("name", "Bob Li");
            claims.put("preferred_username", "bob");
            claims.put("email", "bob@example.com");
            claims.put("email_verified", false);
            claims.put("roles", List.of("ops"));
            return claims;
        }
        return Map.of();
    };

    private static final Tokens.ClientRegistryPort REGISTRY = clientId -> switch (clientId) {
        case "c1" -> C1;
        case "c2" -> C2;
        case "pub1" -> PUB;
        case "cx" -> WRONG_POOL;
        default -> null;
    };

    private static Tokens svc(String schema, CodeBox box, Sessions sessions) {
        return Tokens.of(R_URL, R_USER, R_PASS, schema, REGISTRY, box, sessions, CLAIMS, SIGNER);
    }

    private static Tokens svc(String schema, CodeBox box) {
        return svc(schema, box, new Sessions());
    }

    private static String basic(String clientId, String secret) {
        String raw = URLEncoder.encode(clientId, StandardCharsets.UTF_8) + ":"
                + URLEncoder.encode(secret, StandardCharsets.UTF_8);
        return "Basic " + Base64.getEncoder().encodeToString(raw.getBytes(StandardCharsets.UTF_8));
    }

    private static Map<String, String> form(String code, String redirectUri, String verifier) {
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("code", code);
        form.put("redirect_uri", redirectUri);
        form.put("code_verifier", verifier);
        return form;
    }

    private static TokenRequest request(String clientId, String secret, String code, Instant expiresAt) {
        return new TokenRequest(basic(clientId, secret), form(code, CALLBACK, VERIFIER));
    }

    /** 独立客户端最小实现：验证 JWT 头算法/kid，再用 JWKS 公钥验证 RS256 签名并解析载荷（不调用服务端验签）。 */
    private static Map<String, Object> independentVerify(String jwt, Map<String, Object> jwks, String expectedKid)
            throws Exception {
        String[] parts = jwt.split("\\.");
        assertEquals(3, parts.length);
        Map<String, Object> header = Json.parseObject(b64d(parts[0]));
        assertEquals("RS256", header.get("alg"));
        assertEquals(expectedKid, header.get("kid"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> keys = (List<Map<String, Object>>) jwks.get("keys");
        Map<String, Object> jwk = keys.get(0);
        assertEquals(expectedKid, jwk.get("kid"));
        BigInteger n = new BigInteger(1, Base64.getUrlDecoder().decode((String) jwk.get("n")));
        BigInteger e = new BigInteger(1, Base64.getUrlDecoder().decode((String) jwk.get("e")));
        PublicKey key = KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(n, e));
        Signature verifier = Signature.getInstance("SHA256withRSA");
        verifier.initVerify(key);
        verifier.update((parts[0] + "." + parts[1]).getBytes(StandardCharsets.US_ASCII));
        assertTrue(verifier.verify(Base64.getUrlDecoder().decode(parts[2])));
        return Json.parseObject(b64d(parts[1]));
    }

    private static boolean independentVerifyPasses(String jwt, Map<String, Object> jwks, String expectedKid) {
        try {
            independentVerify(jwt, jwks, expectedKid);
            return true;
        } catch (Throwable failure) {
            return false;
        }
    }

    private static String b64d(String part) {
        return new String(Base64.getUrlDecoder().decode(part), StandardCharsets.UTF_8);
    }

    private static String headerPart(String jwt) {
        return jwt.substring(0, jwt.indexOf('.'));
    }

    private static String tamperPayload(String jwt, String field, Object value) throws Exception {
        String[] parts = jwt.split("\\.");
        Map<String, Object> payload = Json.parseObject(b64d(parts[1]));
        payload.put(field, value);
        String forged = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(Json.encode(payload).getBytes(StandardCharsets.UTF_8));
        return parts[0] + "." + forged + "." + parts[2];
    }

    private static String sha256Hex(String text) throws Exception {
        return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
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

    private static String stateLabel(TokenResponse response) {
        return "HTTP " + response.status() + " " + response.body().get("error");
    }

    // ---------- AC01 ----------

    @Test
    void ac01IndependentVerifierRejectsTamperedSignatureWrongKeyAndSubstitutes() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-a", "c1", "u1", POOL_A, ISS_A, "openid profile", "nonce-a", sec(120));
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-a", sec(120)), T0);
            assertTrue(ok.ok(), stateLabel(ok));
            String idToken = (String) ok.body().get("id_token");
            String accessToken = (String) ok.body().get("access_token");
            Map<String, Object> jwksA = s.jwks(POOL_A);
            Map<String, Object> jwksB = s.jwks(POOL_B);
            // 独立客户端按发现文档拿到 JWKS 后可验证两个令牌的签名
            Map<String, Object> idClaims = independentVerify(idToken, jwksA, KID_A);
            Map<String, Object> accessClaims = independentVerify(accessToken, jwksA, KID_A);
            assertEquals("id", idClaims.get("token_use"));
            assertEquals("access", accessClaims.get("token_use"));
            // 篡改载荷或签名、错误密钥均验签失败
            assertFalse(independentVerifyPasses(tamperPayload(idToken, "sub", "u2"), jwksA, KID_A));
            assertFalse(independentVerifyPasses(tamperPayload(accessToken, "scope", "openid profile email"), jwksA, KID_A));
            String[] parts = accessToken.split("\\.");
            String badSig = parts[2].substring(0, parts[2].length() - 2) + (parts[2].endsWith("AA") ? "BB" : "AA");
            assertFalse(independentVerifyPasses(parts[0] + "." + parts[1] + "." + badSig, jwksA, KID_A));
            assertFalse(independentVerifyPasses(idToken, jwksB, KID_A));
            // 算法混淆：头 alg 改为 none 的未签名令牌被独立客户端与服务端同时拒绝
            String noneHeader = Base64.getUrlEncoder().withoutPadding()
                    .encodeToString(("{\"alg\":\"none\",\"typ\":\"at+jwt\",\"kid\":\"" + KID_A + "\"}").getBytes(StandardCharsets.UTF_8));
            String[] at = accessToken.split("\\.");
            String unsigned = noneHeader + "." + at[1] + ".";
            assertFalse(independentVerifyPasses(unsigned, jwksA, KID_A));
            assertEquals(401, s.userInfo("Bearer " + unsigned, sec(10)).status());
            // 替代令牌：ID Token 不能用于 userinfo
            UserInfoResponse idSubstitute = s.userInfo("Bearer " + idToken, sec(10));
            assertEquals(401, idSubstitute.status());
            assertEquals("invalid_token", idSubstitute.error());
            assertTrue(s.events().contains("USERINFO|DENIED|WRONG_TOKEN_TYPE"));
            // 访问令牌不能充当 ID Token：类型头、token_use 与受众均不匹配
            assertEquals("at+jwt", Json.parseObject(b64d(headerPart(accessToken))).get("typ"));
            assertEquals("access", accessClaims.get("token_use"));
            assertEquals(AUD_A, accessClaims.get("aud"));
            assertEquals("id_token+jwt", Json.parseObject(b64d(headerPart(idToken))).get("typ"));
            assertEquals("c1", idClaims.get("aud"));
            assertEquals(2, s.countRows("oauth_token"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01ExpiryAudienceNonceAndSubjectConsistency() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-exp", "c1", "u1", POOL_A, ISS_A, "openid profile", "nonce-bound", sec(120));
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-exp", sec(120)), T0);
            assertTrue(ok.ok(), stateLabel(ok));
            String idToken = (String) ok.body().get("id_token");
            String accessToken = (String) ok.body().get("access_token");
            Map<String, Object> jwksA = s.jwks(POOL_A);
            Map<String, Object> idClaims = independentVerify(idToken, jwksA, KID_A);
            Map<String, Object> accessClaims = independentVerify(accessToken, jwksA, KID_A);
            // issuer、受众、期限、nonce 与主体一致
            assertEquals(ISS_A, idClaims.get("iss"));
            assertEquals(ISS_A, accessClaims.get("iss"));
            assertEquals("c1", idClaims.get("aud"));
            assertEquals(AUD_A, accessClaims.get("aud"));
            assertEquals("u1", idClaims.get("sub"));
            assertEquals("u1", accessClaims.get("sub"));
            assertEquals("nonce-bound", idClaims.get("nonce"));
            assertFalse(accessClaims.containsKey("nonce"), "访问令牌不得携带 ID Token 的 nonce");
            assertEquals(T0.getEpochSecond(), ((Number) idClaims.get("iat")).longValue());
            assertEquals(sec(300).getEpochSecond(), ((Number) idClaims.get("exp")).longValue());
            assertEquals(sec(600).getEpochSecond(), ((Number) accessClaims.get("exp")).longValue());
            assertEquals(600L, ((Number) ok.body().get("expires_in")).longValue());
            assertEquals("openid profile", ok.body().get("scope"));
            // 用户信息主体与两令牌 sub 一致
            UserInfoResponse info = s.userInfo("Bearer " + accessToken, sec(599));
            assertEquals(200, info.status());
            assertEquals(idClaims.get("sub"), info.body().get("sub"));
            assertEquals(accessClaims.get("sub"), info.body().get("sub"));
            // 访问令牌到期边界：到期前 1 秒允许，到期时刻及之后 401，权威状态仍为 ACTIVE（未撤销）
            assertEquals(401, s.userInfo("Bearer " + accessToken, sec(600)).status());
            assertTrue(s.events().contains("USERINFO|DENIED|TOKEN_EXPIRED"));
            assertEquals("ACTIVE", s.tokenStatus((String) idClaims.get("jti")));
            // 无 nonce 签发的 ID Token 不包含 nonce 声明
            box.add("code-nononce", "c1", "u1", POOL_A, ISS_A, "openid", null, sec(120));
            TokenResponse noNonce = s.token(request("c1", SECRET_1, "code-nononce", sec(120)), sec(1));
            assertTrue(noNonce.ok());
            assertFalse(independentVerify((String) noNonce.body().get("id_token"), jwksA, KID_A).containsKey("nonce"));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC02 ----------

    @Test
    void ac02InvalidClientAndCodeRejectionsReturnNoPartialCredentials() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-good", "c1", "u1", POOL_A, ISS_A, "openid", "n1", sec(120));
            // 客户端认证失败矩阵：错误密钥、未知客户端、公共客户端、跨池 issuer 错配均 401 invalid_client
            for (TokenRequest bad : List.of(
                    request("c1", "wrong-secret-value", "code-good", sec(120)),
                    request("ghost", SECRET_1, "code-good", sec(120)),
                    request("pub1", "public-secret", "code-good", sec(120)),
                    request("cx", "secret-cx", "code-good", sec(120)),
                    new TokenRequest("Bearer abc.def.ghi", form("code-good", CALLBACK, VERIFIER)),
                    new TokenRequest(null, Map.of("grant_type", "authorization_code", "code", "code-good",
                            "redirect_uri", CALLBACK, "code_verifier", VERIFIER)))) {
                TokenResponse denied = s.token(bad, sec(120));
                assertEquals(401, denied.status());
                assertEquals("invalid_client", denied.error());
                assertEquals(Set.of("error", "error_description"), denied.body().keySet());
                assertFalse(denied.body().containsKey("access_token"));
                assertFalse(denied.body().containsKey("id_token"));
            }
            assertEquals(0, s.countRows("oauth_token"));
            assertFalse(box.consumed("code-good"), "客户端认证失败不得消费授权码");
            // 授权码拒绝矩阵：未知码、过期码、客户端不匹配、回调不匹配、PKCE 失败均 400 invalid_grant
            box.add("code-expired", "c1", "u1", POOL_A, ISS_A, "openid", "n2", sec(60));
            Map<String, String> wrongRedirect = form("code-good", CALLBACK, VERIFIER);
            wrongRedirect.put("redirect_uri", "https://client.example.invalid/other");
            Map<String, String> wrongVerifier = form("code-good", CALLBACK, "wrong-verifier-" + "y".repeat(30));
            List<Map.Entry<TokenRequest, Instant>> rejects = List.of(
                    Map.entry(new TokenRequest(basic("c1", SECRET_1), form("code-unknown", CALLBACK, VERIFIER)), sec(10)),
                    Map.entry(new TokenRequest(basic("c1", SECRET_1), form("code-expired", CALLBACK, VERIFIER)), sec(60)),
                    Map.entry(new TokenRequest(basic("c2", SECRET_2), form("code-good", CALLBACK, VERIFIER)), sec(10)),
                    Map.entry(new TokenRequest(basic("c1", SECRET_1), wrongRedirect), sec(10)),
                    Map.entry(new TokenRequest(basic("c1", SECRET_1), wrongVerifier), sec(10)));
            for (Map.Entry<TokenRequest, Instant> item : rejects) {
                TokenResponse denied = s.token(item.getKey(), item.getValue());
                assertEquals(400, denied.status());
                assertEquals("invalid_grant", denied.error());
                assertEquals(Set.of("error", "error_description"), denied.body().keySet());
                assertFalse(denied.body().containsKey("access_token"));
                assertFalse(denied.body().containsKey("id_token"));
            }
            assertEquals(0, s.countRows("oauth_token"));
            List<String> events = s.events();
            assertTrue(events.contains("TOKEN|DENIED|UNKNOWN_CODE"));
            assertTrue(events.contains("TOKEN|DENIED|CODE_EXPIRED"));
            assertTrue(events.contains("TOKEN|DENIED|PKCE_FAILED"));
            assertTrue(events.contains("TOKEN|DENIED|REDIRECT_MISMATCH"));
            // code-good 未被失败尝试消耗，正确请求（到期前 1 秒）仍可签发
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-good", sec(120)), sec(119));
            assertTrue(ok.ok(), stateLabel(ok));
            assertEquals(2, s.countRows("oauth_token"));
            assertEquals(1, s.countRows("oauth_event") - events.size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02SigningFailureReturnsNoPartialCredentials() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            for (String failOn : List.of("id", "access")) {
                CodeBox box = new CodeBox();
                SignerPort failing = new SignerPort() {
                    @Override
                    public String sign(String poolId, String tokenUse, Map<String, Object> claims) {
                        if (failOn.equals(tokenUse)) {
                            throw new IllegalStateException("hsm unavailable");
                        }
                        return SIGNER.sign(poolId, tokenUse, claims);
                    }

                    @Override
                    public VerifiedJwt verify(String jwt) {
                        return SIGNER.verify(jwt);
                    }

                    @Override
                    public boolean knowsPool(String poolId) {
                        return SIGNER.knowsPool(poolId);
                    }

                    @Override
                    public String issuer(String poolId) {
                        return SIGNER.issuer(poolId);
                    }

                    @Override
                    public String resourceAudience(String poolId) {
                        return SIGNER.resourceAudience(poolId);
                    }

                    @Override
                    public String kid(String poolId) {
                        return SIGNER.kid(poolId);
                    }

                    @Override
                    public String alg(String poolId) {
                        return SIGNER.alg(poolId);
                    }

                    @Override
                    public Map<String, Object> publicJwk(String poolId) {
                        return SIGNER.publicJwk(poolId);
                    }
                };
                Tokens s = Tokens.of(R_URL, R_USER, R_PASS, schema, REGISTRY, box, new Sessions(), CLAIMS, failing);
                String code = "code-sign-" + failOn;
                box.add(code, "c1", "u1", POOL_A, ISS_A, "openid", "n-sign", sec(120));
                TokenResponse response = s.token(request("c1", SECRET_1, code, sec(120)), T0);
                assertEquals(500, response.status());
                assertEquals("server_error", response.error());
                assertEquals(Set.of("error", "error_description"), response.body().keySet());
                assertNull(response.body().get("access_token"));
                assertNull(response.body().get("id_token"));
                assertFalse(response.body().containsKey("access_token"));
                assertFalse(response.body().containsKey("id_token"));
                assertEquals(0, s.countRows("oauth_token"));
                assertTrue(s.events().contains("TOKEN|ERROR|SIGN_FAILED"));
                assertFalse(s.events().toString().contains("hsm unavailable"));
            }
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02OldCodeCannotReplayAndErrorsAndLogsRedacted() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-once", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-once", sec(120));
            TokenResponse first = s.token(request("c1", SECRET_1, "code-once", sec(120)), T0);
            assertTrue(first.ok(), stateLabel(first));
            String accessToken = (String) first.body().get("access_token");
            String idToken = (String) first.body().get("id_token");
            assertEquals(2, s.countRows("oauth_token"));
            // 同一授权码再次换码：拒绝、不产生新令牌，已有令牌计数与状态不变
            TokenResponse replay = s.token(request("c1", SECRET_1, "code-once", sec(120)), sec(1));
            assertEquals(400, replay.status());
            assertEquals("invalid_grant", replay.error());
            assertFalse(replay.body().containsKey("access_token"));
            assertFalse(replay.body().containsKey("id_token"));
            assertEquals(2, s.countRows("oauth_token"));
            assertTrue(s.events().contains("TOKEN|DENIED|CODE_REPLAY"));
            assertEquals(List.of("ACTIVE", "ACTIVE"),
                    queryRows(schema, "SELECT status FROM {s}.oauth_token ORDER BY token_use"));
            // 错误响应脱敏：不回显密钥、授权码、verifier 或堆栈
            String body = Json.encode(replay.body()) + Json.encode(s.token(request("c1", SECRET_1, "code-missing", sec(120)), sec(2)).body())
                    + Json.encode(s.token(request("c1", "bad-" + SECRET_1, "code-once", sec(120)), sec(3)).body());
            for (String secret : List.of(SECRET_1, "code-once", VERIFIER, "bad-" + SECRET_1, "hsm", "Exception")) {
                assertFalse(body.contains(secret), "响应泄露敏感内容: " + secret);
            }
            // 日志与状态表脱敏：事件表与令牌表只保存标签、摘要与脱敏字段，不含密钥/授权码/verifier/原始令牌
            List<String> rows = new ArrayList<>();
            rows.addAll(queryRows(schema, "SELECT jti || '|' || token_hash || '|' || pool_id || '|' || subject || '|' || "
                    + "client_id || '|' || scope || '|' || audience || '|' || issuer || '|' || coalesce(session_ref, '-') || "
                    + "'|' || coalesce(nonce, '-') || '|' || coalesce(revoked_reason, '-') FROM {s}.oauth_token"));
            rows.addAll(queryRows(schema, "SELECT pool_id || '|' || client_id || '|' || stage || '|' || result || '|' || reason "
                    + "FROM {s}.oauth_event"));
            assertEquals(2, rows.size() - s.countRows("oauth_event"));
            for (String row : rows) {
                for (String secret : List.of(SECRET_1, "code-once", VERIFIER, accessToken, idToken, accessToken.split("\\.")[2])) {
                    assertFalse(row.contains(secret), "存储泄露敏感内容: " + secret);
                }
            }
            List<String> hashes = queryRows(schema, "SELECT token_hash FROM {s}.oauth_token ORDER BY token_use");
            assertEquals(List.of(sha256Hex(accessToken), sha256Hex(idToken)), hashes);
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- AC03 ----------

    @Test
    void ac03UnregisteredScopeClaimsNotReturned() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            // c1 仅注册 openid、profile；授权请求携带 email/phone 越界声明：令牌只保留注册范围内交集
            box.add("code-wide", "c1", "u1", POOL_A, ISS_A, "openid profile email phone admin", "n-wide", sec(120));
            TokenResponse restricted = s.token(request("c1", SECRET_1, "code-wide", sec(120)), T0);
            assertTrue(restricted.ok(), stateLabel(restricted));
            assertEquals("openid profile", restricted.body().get("scope"));
            Map<String, Object> accessClaims = independentVerify((String) restricted.body().get("access_token"), s.jwks(POOL_A), KID_A);
            assertEquals("openid profile", accessClaims.get("scope"));
            assertFalse(accessClaims.containsKey("roles"));
            assertFalse(accessClaims.containsKey("email"));
            UserInfoResponse info = s.userInfo("Bearer " + restricted.body().get("access_token"), sec(10));
            assertEquals(200, info.status());
            assertEquals(Set.of("sub", "name", "preferred_username"), info.body().keySet());
            assertFalse(info.body().containsKey("email"));
            assertFalse(info.body().containsKey("email_verified"));
            assertFalse(info.body().containsKey("roles"));
            // c2 注册含 email：按范围返回 email/email_verified，但业务角色 roles 始终不返回
            box.add("code-email", "c2", "u2", POOL_B, ISS_B, "openid email profile roles", "n-email", sec(120));
            TokenResponse emailScope = s.token(request("c2", SECRET_2, "code-email", sec(120)), T0);
            assertTrue(emailScope.ok(), stateLabel(emailScope));
            assertEquals("email openid profile", emailScope.body().get("scope"));
            UserInfoResponse emailInfo = s.userInfo("Bearer " + emailScope.body().get("access_token"), sec(10));
            assertEquals(200, emailInfo.status());
            assertEquals(Set.of("sub", "name", "preferred_username", "email", "email_verified"), emailInfo.body().keySet());
            assertEquals("bob@example.com", emailInfo.body().get("email"));
            assertFalse(emailInfo.body().containsKey("roles"));
            // 仅 openid 范围：只返回 sub
            box.add("code-min", "c1", "u1", POOL_A, ISS_A, "openid", "n-min", sec(120));
            TokenResponse minimal = s.token(request("c1", SECRET_1, "code-min", sec(120)), T0);
            assertTrue(minimal.ok());
            UserInfoResponse minInfo = s.userInfo("Bearer " + minimal.body().get("access_token"), sec(10));
            assertEquals(Set.of("sub"), minInfo.body().keySet());
            // 请求范围全部落在注册范围之外：拒绝签发且零写令牌
            int before = s.countRows("oauth_token");
            box.add("code-out", "c1", "u1", POOL_A, ISS_A, "email phone", "n-out", sec(120));
            TokenResponse out = s.token(request("c1", SECRET_1, "code-out", sec(120)), T0);
            assertEquals(400, out.status());
            assertEquals("invalid_scope", out.error());
            assertEquals(before, s.countRows("oauth_token"));
            assertTrue(s.events().contains("TOKEN|DENIED|INVALID_SCOPE"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03DisabledSubjectOrDeadSessionCannotObtainNewTokens() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Sessions sessions = new Sessions();
            Tokens s = svc(schema, box, sessions);
            box.add("code-disabled", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-d", sec(120));
            sessions.set("u1", true, false);
            TokenResponse disabled = s.token(request("c1", SECRET_1, "code-disabled", sec(120)), T0);
            assertEquals(400, disabled.status());
            assertEquals("invalid_grant", disabled.error());
            assertFalse(disabled.body().containsKey("access_token"));
            assertFalse(disabled.body().containsKey("id_token"));
            assertEquals(0, s.countRows("oauth_token"));
            assertTrue(s.events().contains("TOKEN|DENIED|SUBJECT_DISABLED"));
            // 会话失效（旧会话退出/过期）
            box.add("code-dead", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-s", sec(120));
            sessions.set("u1", false, true);
            TokenResponse dead = s.token(request("c1", SECRET_1, "code-dead", sec(120)), T0);
            assertEquals(400, dead.status());
            assertEquals("invalid_grant", dead.error());
            assertEquals(0, s.countRows("oauth_token"));
            assertTrue(s.events().contains("TOKEN|DENIED|SESSION_INVALID"));
            // 恢复活跃后新授权码可正常签发
            sessions.set("u1", true, true);
            box.add("code-ok", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-ok", sec(120));
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-ok", sec(120)), T0);
            assertTrue(ok.ok(), stateLabel(ok));
            assertEquals(2, s.countRows("oauth_token"));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- OI04 ----------

    @Test
    void oi04TokenEndpointIssuesTokensAndSupportsBothClientAuthMethods() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            // client_secret_basic
            box.add("code-basic", "c1", "u1", POOL_A, ISS_A, "openid profile", "nonce-basic", sec(120));
            TokenResponse basic = s.token(request("c1", SECRET_1, "code-basic", sec(120)), T0);
            assertEquals(200, basic.status());
            assertEquals("Bearer", basic.body().get("token_type"));
            assertEquals(600L, ((Number) basic.body().get("expires_in")).longValue());
            assertNotNull(basic.body().get("id_token"));
            assertNotNull(basic.body().get("access_token"));
            assertEquals(Set.of("access_token", "token_type", "expires_in", "id_token", "scope"), basic.body().keySet());
            // client_secret_post
            box.add("code-post", "c1", "u1", POOL_A, ISS_A, "openid", null, sec(120));
            Map<String, String> postForm = form("code-post", CALLBACK, VERIFIER);
            postForm.put("client_id", "c1");
            postForm.put("client_secret", SECRET_1);
            TokenResponse post = s.token(new TokenRequest(null, postForm), T0);
            assertEquals(200, post.status());
            assertNotNull(post.body().get("id_token"));
            // 独立记录版本、状态差异与脱敏证据
            List<String> rows = s.tokenRows();
            assertEquals(4, rows.size());
            assertEquals(2, rows.stream().filter(r -> r.contains("|id|ACTIVE|v1||c1|u1|c1|" + POOL_A + "|sess-u1|")).count());
            assertEquals(1, rows.stream().filter(r -> r.contains("|access|ACTIVE|v1|openid profile|" + AUD_A + "|u1|c1|" + POOL_A + "|sess-u1|-")).count());
            assertEquals(1, rows.stream().filter(r -> r.contains("|access|ACTIVE|v1|openid|" + AUD_A + "|u1|c1|" + POOL_A + "|sess-u1|-")).count());
            assertEquals(1, rows.stream().filter(r -> r.endsWith("|sess-u1|nonce-basic")).count());
            assertEquals(2, s.countRows("oauth_event"));
            assertTrue(s.events().stream().allMatch(e -> e.equals("TOKEN|SUCCESS|ISSUED")));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void oi04GrantAndParameterErrorMatrix() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-x", "c1", "u1", POOL_A, ISS_A, "openid", null, sec(120));
            Map<String, String> wrongGrant = form("code-x", CALLBACK, VERIFIER);
            wrongGrant.put("grant_type", "password");
            TokenResponse grant = s.token(new TokenRequest(basic("c1", SECRET_1), wrongGrant), T0);
            assertEquals(400, grant.status());
            assertEquals("unsupported_grant_type", grant.error());
            // 缺 code / redirect_uri / code_verifier：invalid_request，且不消费授权码
            for (String missing : List.of("code", "redirect_uri", "code_verifier")) {
                Map<String, String> partial = form("code-x", CALLBACK, VERIFIER);
                partial.remove(missing);
                TokenResponse response = s.token(new TokenRequest(basic("c1", SECRET_1), partial), T0);
                assertEquals(400, response.status(), missing);
                assertEquals("invalid_request", response.error(), missing);
                assertEquals(Set.of("error", "error_description"), response.body().keySet());
            }
            assertFalse(box.consumed("code-x"));
            // 畸形 Basic 头
            TokenResponse malformed = s.token(new TokenRequest("Basic !!!not-base64!!!", form("code-x", CALLBACK, VERIFIER)), T0);
            assertEquals(401, malformed.status());
            assertEquals("invalid_client", malformed.error());
            assertEquals(0, s.countRows("oauth_token"));
            assertTrue(s.events().contains("TOKEN|DENIED|UNSUPPORTED_GRANT_TYPE"));
            assertEquals(3, s.events().stream().filter(e -> e.equals("TOKEN|DENIED|INVALID_REQUEST")).count());
            assertEquals(1, s.events().stream().filter(e -> e.equals("TOKEN|DENIED|INVALID_CLIENT")).count());
            // 发现文档声明端点与能力
            Map<String, Object> doc = s.discovery(POOL_A);
            assertEquals(ISS_A, doc.get("issuer"));
            assertTrue(((String) doc.get("token_endpoint")).endsWith("/oauth2/token"));
            assertTrue(((String) doc.get("userinfo_endpoint")).endsWith("/oauth2/userinfo"));
            assertTrue(((String) doc.get("jwks_uri")).endsWith("/oauth2/jwks"));
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- OI05 ----------

    @Test
    void oi05UserInfoScopeClaimsAndErrorStatuses() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-info", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-info", sec(120));
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-info", sec(120)), T0);
            assertTrue(ok.ok());
            String accessToken = (String) ok.body().get("access_token");
            String idToken = (String) ok.body().get("id_token");
            // Bearer 有效访问令牌：按范围返回 sub、name、preferred_username
            UserInfoResponse info = s.userInfo("Bearer " + accessToken, sec(30));
            assertEquals(200, info.status());
            assertEquals("u1", info.body().get("sub"));
            assertEquals("Alice Zhang", info.body().get("name"));
            assertEquals("alice", info.body().get("preferred_username"));
            assertTrue(s.events().contains("USERINFO|SUCCESS|CLAIMS_RETURNED"));
            // 401：缺失/畸形头、无效令牌、ID Token 替代
            for (String header : new String[]{null, "", "Basic dXNlcjpwYXNz", "Bearer ", "Bearer two parts", "Bearer not-a-jwt"}) {
                UserInfoResponse unauthorized = s.userInfo(header, sec(30));
                assertEquals(401, unauthorized.status(), String.valueOf(header));
                assertEquals("invalid_token", unauthorized.error());
                assertEquals(Set.of("error"), unauthorized.body().keySet());
            }
            assertEquals(401, s.userInfo("Bearer " + idToken, sec(30)).status());
            assertTrue(s.events().contains("USERINFO|DENIED|MISSING_BEARER"));
            assertTrue(s.events().contains("USERINFO|DENIED|INVALID_TOKEN"));
            assertTrue(s.events().contains("USERINFO|DENIED|WRONG_TOKEN_TYPE"));
            // 403 范围不足：仅 profile 范围签发的访问令牌缺少 openid
            box.add("code-profile", "c1", "u1", POOL_A, ISS_A, "profile", "n-profile", sec(120));
            TokenResponse profileOnly = s.token(request("c1", SECRET_1, "code-profile", sec(120)), T0);
            assertTrue(profileOnly.ok(), stateLabel(profileOnly));
            assertEquals("profile", profileOnly.body().get("scope"));
            UserInfoResponse forbidden = s.userInfo("Bearer " + profileOnly.body().get("access_token"), sec(30));
            assertEquals(403, forbidden.status());
            assertEquals("insufficient_scope", forbidden.error());
            assertEquals(Set.of("error"), forbidden.body().keySet());
            assertTrue(s.events().contains("USERINFO|DENIED|INSUFFICIENT_SCOPE"));
            // 401 过期：到期时刻起拒绝
            assertEquals(401, s.userInfo("Bearer " + accessToken, sec(600)).status());
            assertTrue(s.events().contains("USERINFO|DENIED|TOKEN_EXPIRED"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void oi05RevocationPortInvalidatesTokensAndIsIdempotent() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-rev", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-rev", sec(120));
            TokenResponse ok = s.token(request("c1", SECRET_1, "code-rev", sec(120)), T0);
            assertTrue(ok.ok());
            String accessToken = (String) ok.body().get("access_token");
            String idJti = (String) independentVerify((String) ok.body().get("id_token"), s.jwks(POOL_A), KID_A).get("jti");
            // 按 JTI 撤销访问令牌（仅影响本域 oauth_token）
            String accessJti = (String) independentVerify(accessToken, s.jwks(POOL_A), KID_A).get("jti");
            assertEquals(200, s.userInfo("Bearer " + accessToken, sec(10)).status());
            RevocationResult revoked = s.revoke(new RevocationRequest(POOL_A, "JTI", accessJti, null, "USER_LOGOUT"), sec(20));
            assertEquals(1, revoked.matched());
            assertEquals(1, revoked.revoked());
            assertEquals(0, revoked.alreadyRevoked());
            assertEquals("REVOKED", s.tokenStatus(accessJti));
            assertEquals("ACTIVE", s.tokenStatus(idJti));
            RevocationResult repeat = s.revoke(new RevocationRequest(POOL_A, "JTI", accessJti, null, "USER_LOGOUT"), sec(21));
            assertEquals(1, repeat.matched());
            assertEquals(0, repeat.revoked());
            assertEquals(1, repeat.alreadyRevoked());
            UserInfoResponse afterRevoke = s.userInfo("Bearer " + accessToken, sec(22));
            assertEquals(401, afterRevoke.status());
            assertEquals("invalid_token", afterRevoke.error());
            assertTrue(s.events().contains("USERINFO|DENIED|TOKEN_REVOKED"));
            assertTrue(s.events().contains("REVOKE|SUCCESS|REVOKED"));
            assertTrue(s.events().contains("REVOKE|NOOP|NO_MATCH"));
            // 按会话撤销：剩余 ID Token 一并撤销（本域两行），不影响其他主体/池
            RevocationResult bySession = s.revoke(new RevocationRequest(POOL_A, "SESSION", "sess-u1", null, "SESSION_ENDED"), sec(30));
            assertEquals(1, bySession.revoked());
            assertEquals("REVOKED", s.tokenStatus(idJti));
            // 按主体+客户端撤销且租户隔离：poolB 的选择器不影响 poolA 已撤销记录
            RevocationResult otherPool = s.revoke(new RevocationRequest(POOL_B, "SUBJECT_CLIENT", "u1", "c1", "ADMIN"), sec(31));
            assertEquals(0, otherPool.matched());
            assertEquals(0, otherPool.revoked());
            assertTrue(s.tokenRows().stream().allMatch(r -> r.contains("|REVOKED|v1|")));
            // 非法选择器被拒绝
            try {
                s.revoke(new RevocationRequest(POOL_A, "EVERYTHING", "x", null, "BAD"), sec(32));
                throw new AssertionError("unsupported selector must throw");
            } catch (IllegalArgumentException expected) {
                assertEquals("unsupported revocation selector", expected.getMessage());
            }
        } finally {
            dropSchema(schema);
        }
    }

    // ---------- V3-E03 ----------

    /** R01：访问令牌携带可信 pool 声明（签名保护），不携带租户归属声明；租户只由操作上下文解析。 */
    @Test
    void ac01AccessTokenCarriesTrustedPoolAndNoTenantClaim() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            box.add("code-pool", "c1", "u1", POOL_A, ISS_A, "openid profile", "n-pool", sec(120));
            TokenResponse response = s.token(request("c1", SECRET_1, "code-pool", sec(120)), T0);
            assertTrue(response.ok(), stateLabel(response));
            String accessToken = (String) response.body().get("access_token");
            Map<String, Object> accessClaims = independentVerify(accessToken, s.jwks(POOL_A), KID_A);
            assertEquals(POOL_A, accessClaims.get("pool"));
            assertFalse(accessClaims.containsKey("tenant"), "访问令牌不得携带租户上下文");
            assertFalse(accessClaims.containsKey("tenant_id"), "访问令牌不得携带租户上下文");
            Map<String, Object> idClaims = independentVerify((String) response.body().get("id_token"), s.jwks(POOL_A), KID_A);
            assertEquals("u1", idClaims.get("sub"));
            assertFalse(idClaims.containsKey("pool"), "用户池归属只在访问令牌声明，ID Token 保持标准身份语义");
            // pool 声明必须受签名保护：篡改 pool 后独立验签失败
            assertFalse(independentVerifyPasses(tamperPayload(accessToken, "pool", POOL_B), s.jwks(POOL_A), KID_A));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void v3e03IndependentClientDiscoveryExchangeVerifyAndTenantIsolation() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            CodeBox box = new CodeBox();
            Tokens s = svc(schema, box);
            assertEquals(0, s.countRows("oauth_token"));
            assertTrue(s.events().isEmpty());
            // 1) 独立客户端读取发现文档与 JWKS
            Map<String, Object> doc = s.discovery(POOL_A);
            assertEquals(ISS_A, doc.get("issuer"));
            assertEquals(List.of("code"), doc.get("response_types_supported"));
            assertEquals(List.of("authorization_code"), doc.get("grant_types_supported"));
            assertEquals(List.of("RS256"), doc.get("id_token_signing_alg_values_supported"));
            assertEquals(List.of("S256"), doc.get("code_challenge_methods_supported"));
            assertEquals(List.of("client_secret_basic", "client_secret_post"), doc.get("token_endpoint_auth_methods_supported"));
            assertFalse(((List<?>) doc.get("claims_supported")).contains("roles"));
            Map<String, Object> jwksDoc = s.jwks(POOL_A);
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> keys = (List<Map<String, Object>>) jwksDoc.get("keys");
            assertEquals(1, keys.size());
            assertEquals("RSA", keys.get(0).get("kty"));
            assertEquals("RS256", keys.get(0).get("alg"));
            assertEquals(KID_A, keys.get(0).get("kid"));
            // 2) 用授权码换码（非注册声明 email 被裁剪）
            box.add("code-v3", "c1", "u1", POOL_A, ISS_A, "openid profile email", "nonce-v3", sec(120));
            TokenResponse response = s.token(request("c1", SECRET_1, "code-v3", sec(120)), T0);
            assertEquals(200, response.status());
            String idToken = (String) response.body().get("id_token");
            String accessToken = (String) response.body().get("access_token");
            // 3) 独立客户端核对签名、nonce、受众、期限与主体
            Map<String, Object> idClaims = independentVerify(idToken, jwksDoc, KID_A);
            Map<String, Object> accessClaims = independentVerify(accessToken, jwksDoc, KID_A);
            assertEquals(ISS_A, idClaims.get("iss"));
            assertEquals("c1", idClaims.get("aud"));
            assertEquals("nonce-v3", idClaims.get("nonce"));
            assertEquals("u1", idClaims.get("sub"));
            assertEquals("u1", accessClaims.get("sub"));
            assertEquals(AUD_A, accessClaims.get("aud"));
            assertEquals("id", idClaims.get("token_use"));
            assertEquals("access", accessClaims.get("token_use"));
            assertEquals(sec(300).getEpochSecond(), ((Number) idClaims.get("exp")).longValue());
            assertEquals(sec(600).getEpochSecond(), ((Number) accessClaims.get("exp")).longValue());
            // 4) 用户信息：Bearer 访问令牌返回与 ID Token 一致的 sub
            UserInfoResponse info = s.userInfo("Bearer " + accessToken, sec(30));
            assertEquals(200, info.status());
            assertEquals(idClaims.get("sub"), info.body().get("sub"));
            assertEquals("openid profile", response.body().get("scope"));
            assertFalse(info.body().containsKey("email"));
            // 5) 替代令牌拒绝矩阵：ID Token 打 userinfo 401；访问令牌不符合 ID Token 断言
            assertEquals(401, s.userInfo("Bearer " + idToken, sec(31)).status());
            assertFalse("id".equals(accessClaims.get("token_use")));
            assertFalse("c1".equals(accessClaims.get("aud")));
            assertFalse("nonce-v3".equals(accessClaims.get("nonce")));
            // 6) 双池/双租户隔离：poolB 令牌使用不同 kid/issuer/audience，不能通过 poolA 公钥验签
            box.add("code-v3-b", "c2", "u2", POOL_B, ISS_B, "openid profile email", "nonce-v3-b", sec(120));
            TokenResponse tenantB = s.token(request("c2", SECRET_2, "code-v3-b", sec(120)), T0);
            assertEquals(200, tenantB.status());
            Map<String, Object> jwksB = s.jwks(POOL_B);
            Map<String, Object> idB = independentVerify((String) tenantB.body().get("id_token"), jwksB, KID_B);
            assertEquals(ISS_B, idB.get("iss"));
            assertEquals("c2", idB.get("aud"));
            assertEquals("nonce-v3-b", idB.get("nonce"));
            assertFalse(independentVerifyPasses((String) tenantB.body().get("id_token"), jwksDoc, KID_B));
            assertFalse(independentVerifyPasses(idToken, jwksB, KID_A));
            UserInfoResponse infoB = s.userInfo("Bearer " + tenantB.body().get("access_token"), sec(32));
            assertEquals(200, infoB.status());
            assertEquals("u2", infoB.body().get("sub"));
            // 7) 真实时序与状态差异：4 枚令牌 ACTIVE v1；撤销 poolA 访问令牌后仅该行为 REVOKED
            assertEquals(4, s.countRows("oauth_token"));
            String accessJti = (String) accessClaims.get("jti");
            RevocationResult revoke = s.revoke(new RevocationRequest(POOL_A, "JTI", accessJti, null, "LOGOUT"), sec(40));
            assertEquals(1, revoke.revoked());
            assertEquals(1, s.tokenRows().stream().filter(r -> r.contains("|REVOKED|v1|")).count());
            assertEquals(3, s.tokenRows().stream().filter(r -> r.contains("|ACTIVE|v1|")).count());
            assertEquals(401, s.userInfo("Bearer " + accessToken, sec(41)).status());
            List<String> events = s.events();
            assertEquals(List.of(
                    "TOKEN|SUCCESS|ISSUED",
                    "USERINFO|SUCCESS|CLAIMS_RETURNED",
                    "USERINFO|DENIED|WRONG_TOKEN_TYPE",
                    "TOKEN|SUCCESS|ISSUED",
                    "USERINFO|SUCCESS|CLAIMS_RETURNED",
                    "REVOKE|SUCCESS|REVOKED",
                    "USERINFO|DENIED|TOKEN_REVOKED"), events);
            // 8) 脱敏：事件、令牌行与发现文档不含密钥、授权码、verifier、原始令牌
            String joined = String.join("\n", s.tokenRows()) + String.join("\n", events)
                    + Json.encode(doc) + Json.encode(jwksDoc);
            for (String secret : List.of(SECRET_1, SECRET_2, "code-v3", "code-v3-b", VERIFIER, idToken, accessToken,
                    (String) tenantB.body().get("access_token"))) {
                assertFalse(joined.contains(secret), "证据泄露敏感内容: " + secret);
            }
        } finally {
            dropSchema(schema);
        }
    }
}
