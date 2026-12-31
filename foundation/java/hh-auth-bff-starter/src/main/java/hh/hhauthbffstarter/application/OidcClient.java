package hh.hhauthbffstarter.application;

import java.math.BigInteger;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.RSAPublicKeySpec;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 独立 OIDC 客户端：通过真实 HTTP 读取发现文档与 JWKS，使用机密客户端 Basic 认证换取令牌，
 * 本地以 RS256 公钥验签 ID Token 并校验 iss、aud、nonce、exp、iat、sub，再调用用户信息端点。
 * 所有异常原因均为脱敏枚举码，不携带授权码、verifier、客户端机密或原始响应体。
 */
public final class OidcClient {
    public record Discovery(String issuer, String authorizationEndpoint, String tokenEndpoint,
                            String userinfoEndpoint, String jwksUri) {
    }

    public record TokenResponse(String accessToken, String idToken, String tokenType, long expiresIn) {
    }

    public record UserInfo(String sub, String name, String preferredUsername) {
    }

    /** 脱敏 OIDC 客户端异常：reason 为稳定错误码。 */
    public static final class OidcException extends RuntimeException {
        private final String reason;

        public OidcException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private static final Set<String> SAFE_OAUTH_ERRORS = Set.of("invalid_request", "invalid_client", "invalid_grant",
            "unauthorized_client", "unsupported_grant_type", "invalid_scope", "server_error", "access_denied");

    private final HttpClient http;

    public OidcClient() {
        this(HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5))
                .followRedirects(HttpClient.Redirect.NEVER).build());
    }

    public OidcClient(HttpClient http) {
        this.http = http;
    }

    /** 读取并校验发现文档：issuer 必须与配置一致，端点必须为绝对 http(s) 地址。 */
    public Discovery discover(String configuredIssuer) {
        if (configuredIssuer == null || configuredIssuer.isBlank()) {
            throw new OidcException("DISCOVERY_INVALID");
        }
        String base = configuredIssuer.endsWith("/") ? configuredIssuer.substring(0, configuredIssuer.length() - 1) : configuredIssuer;
        Map<String, Object> doc;
        try {
            HttpResponse<String> response = http.send(HttpRequest.newBuilder(URI.create(base + "/.well-known/openid-configuration"))
                    .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            if (response.statusCode() != 200) {
                throw new OidcException("DISCOVERY_HTTP_" + response.statusCode());
            }
            doc = Json.parseObject(response.body());
        } catch (OidcException error) {
            throw error;
        } catch (Exception error) {
            throw new OidcException("DISCOVERY_UNAVAILABLE");
        }
        if (!configuredIssuer.equals(doc.get("issuer"))) {
            throw new OidcException("DISCOVERY_ISSUER_MISMATCH");
        }
        Discovery discovery = new Discovery(configuredIssuer, endpoint(doc, "authorization_endpoint"),
                endpoint(doc, "token_endpoint"), endpoint(doc, "userinfo_endpoint"), endpoint(doc, "jwks_uri"));
        Object algs = doc.get("id_token_signing_alg_values_supported");
        if (!(algs instanceof List<?> list) || !list.contains("RS256")) {
            throw new OidcException("DISCOVERY_ALG_UNSUPPORTED");
        }
        return discovery;
    }

    private static String endpoint(Map<String, Object> doc, String name) {
        Object value = doc.get(name);
        if (!(value instanceof String text) || !(text.startsWith("https://") || text.startsWith("http://"))) {
            throw new OidcException("DISCOVERY_INVALID");
        }
        return text;
    }

    /** 机密客户端换码：Basic 认证 + 表单提交授权码、回调地址与 PKCE verifier。 */
    public TokenResponse exchangeCode(Discovery discovery, String clientId, String clientSecret, String code,
                                      String redirectUri, String codeVerifier) {
        String credentials = Base64.getEncoder().encodeToString((formEncode(clientId) + ":" + formEncode(clientSecret))
                .getBytes(StandardCharsets.UTF_8));
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("code", code);
        form.put("redirect_uri", redirectUri);
        form.put("code_verifier", codeVerifier);
        StringBuilder body = new StringBuilder();
        for (Map.Entry<String, String> entry : form.entrySet()) {
            if (body.length() > 0) {
                body.append('&');
            }
            body.append(formEncode(entry.getKey())).append('=').append(formEncode(entry.getValue()));
        }
        Map<String, Object> parsed;
        try {
            HttpResponse<String> response = http.send(HttpRequest.newBuilder(URI.create(discovery.tokenEndpoint()))
                    .timeout(Duration.ofSeconds(5))
                    .header("Authorization", "Basic " + credentials)
                    .header("Content-Type", "application/x-www-form-urlencoded")
                    .POST(HttpRequest.BodyPublishers.ofString(body.toString(), StandardCharsets.UTF_8)).build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            if (response.statusCode() != 200) {
                throw new OidcException("TOKEN_" + safeOAuthError(response.body()));
            }
            parsed = Json.parseObject(response.body());
        } catch (OidcException error) {
            throw error;
        } catch (Exception error) {
            throw new OidcException("TOKEN_UNAVAILABLE");
        }
        Object accessToken = parsed.get("access_token");
        Object idToken = parsed.get("id_token");
        Object tokenType = parsed.get("token_type");
        if (!(accessToken instanceof String access) || access.isBlank() || !(idToken instanceof String id) || id.isBlank()
                || !(tokenType instanceof String type) || !"Bearer".equalsIgnoreCase(type)) {
            throw new OidcException("TOKEN_RESPONSE_INVALID");
        }
        long expiresIn = parsed.get("expires_in") instanceof Number n ? n.longValue() : 0L;
        return new TokenResponse(access, id, type, expiresIn);
    }

    /** 调用用户信息端点：Bearer 访问令牌仅在本客户端内存中使用一次，不落盘不入会话。 */
    public UserInfo userinfo(Discovery discovery, String accessToken) {
        Map<String, Object> parsed;
        try {
            HttpResponse<String> response = http.send(HttpRequest.newBuilder(URI.create(discovery.userinfoEndpoint()))
                    .timeout(Duration.ofSeconds(5)).header("Authorization", "Bearer " + accessToken).GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            if (response.statusCode() != 200) {
                throw new OidcException("USERINFO_HTTP_" + response.statusCode());
            }
            parsed = Json.parseObject(response.body());
        } catch (OidcException error) {
            throw error;
        } catch (Exception error) {
            throw new OidcException("USERINFO_UNAVAILABLE");
        }
        Object sub = parsed.get("sub");
        if (!(sub instanceof String subject) || subject.isBlank()) {
            throw new OidcException("USERINFO_INVALID");
        }
        return new UserInfo(subject, stringOrEmpty(parsed.get("name")), stringOrEmpty(parsed.get("preferred_username")));
    }

    /** 读取 JWKS 公钥集。 */
    public Map<String, Object> fetchJwks(Discovery discovery) {
        try {
            HttpResponse<String> response = http.send(HttpRequest.newBuilder(URI.create(discovery.jwksUri()))
                    .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            if (response.statusCode() != 200) {
                throw new OidcException("JWKS_HTTP_" + response.statusCode());
            }
            return Json.parseObject(response.body());
        } catch (OidcException error) {
            throw error;
        } catch (Exception error) {
            throw new OidcException("JWKS_UNAVAILABLE");
        }
    }

    /**
     * 本地验签并校验 ID Token：仅接受 RS256、kid 命中的 JWKS 公钥；校验 iss、aud、nonce、exp、iat、sub。
     * 任何失败抛出脱敏 OidcException，调用方不得建立会话。
     */
    public Map<String, Object> verifyIdToken(String jwt, Discovery discovery, String expectedClientId,
                                             String expectedNonce, Instant now) {
        if (jwt == null || now == null || expectedClientId == null || expectedNonce == null) {
            throw new OidcException("TOKEN_MALFORMED");
        }
        String[] parts = jwt.split("\\.");
        if (parts.length != 3 || parts[0].isEmpty() || parts[1].isEmpty() || parts[2].isEmpty()) {
            throw new OidcException("TOKEN_MALFORMED");
        }
        Map<String, Object> header;
        Map<String, Object> claims;
        byte[] signatureBytes;
        try {
            header = Json.parseObject(new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8));
            claims = Json.parseObject(new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8));
            signatureBytes = Base64.getUrlDecoder().decode(parts[2]);
        } catch (RuntimeException error) {
            throw new OidcException("TOKEN_MALFORMED");
        }
        if (!"RS256".equals(header.get("alg"))) {
            throw new OidcException("TOKEN_ALG_NOT_ALLOWED");
        }
        Object kid = header.get("kid");
        if (!(kid instanceof String kidText) || kidText.isBlank()) {
            throw new OidcException("TOKEN_KEY_NOT_FOUND");
        }
        PublicKey publicKey = findKey(fetchJwks(discovery), kidText);
        try {
            Signature verifier = Signature.getInstance("SHA256withRSA");
            verifier.initVerify(publicKey);
            verifier.update((parts[0] + "." + parts[1]).getBytes(StandardCharsets.US_ASCII));
            if (!verifier.verify(signatureBytes)) {
                throw new OidcException("TOKEN_SIGNATURE_INVALID");
            }
        } catch (OidcException error) {
            throw error;
        } catch (Exception error) {
            throw new OidcException("TOKEN_SIGNATURE_INVALID");
        }
        if (!discovery.issuer().equals(claims.get("iss"))) {
            throw new OidcException("TOKEN_ISSUER_MISMATCH");
        }
        if (!audienceMatches(claims.get("aud"), expectedClientId)) {
            throw new OidcException("TOKEN_AUDIENCE_MISMATCH");
        }
        if (!expectedNonce.equals(claims.get("nonce"))) {
            throw new OidcException("TOKEN_NONCE_MISMATCH");
        }
        Object exp = claims.get("exp");
        if (!(exp instanceof Number expNumber) || expNumber.longValue() <= now.getEpochSecond()) {
            throw new OidcException("TOKEN_EXPIRED");
        }
        Object iat = claims.get("iat");
        if (!(iat instanceof Number iatNumber) || iatNumber.longValue() > now.getEpochSecond() + 60) {
            throw new OidcException("TOKEN_CLAIMS_INVALID");
        }
        Object sub = claims.get("sub");
        if (!(sub instanceof String subject) || subject.isBlank()) {
            throw new OidcException("TOKEN_CLAIMS_INVALID");
        }
        return claims;
    }

    private static boolean audienceMatches(Object audience, String expected) {
        if (audience instanceof String text) {
            return expected.equals(text);
        }
        if (audience instanceof List<?> list) {
            return list.contains(expected);
        }
        return false;
    }

    private static PublicKey findKey(Map<String, Object> jwks, String kid) {
        Object keys = jwks.get("keys");
        if (!(keys instanceof List<?> list)) {
            throw new OidcException("TOKEN_KEY_NOT_FOUND");
        }
        for (Object item : list) {
            if (item instanceof Map<?, ?> key && kid.equals(key.get("kid")) && "RSA".equals(key.get("kty"))
                    && key.get("n") instanceof String n && key.get("e") instanceof String e) {
                try {
                    BigInteger modulus = new BigInteger(1, Base64.getUrlDecoder().decode(n));
                    BigInteger exponent = new BigInteger(1, Base64.getUrlDecoder().decode(e));
                    return KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(modulus, exponent));
                } catch (Exception error) {
                    throw new OidcException("TOKEN_KEY_NOT_FOUND");
                }
            }
        }
        throw new OidcException("TOKEN_KEY_NOT_FOUND");
    }

    private static String safeOAuthError(String body) {
        try {
            Object error = Json.parseObject(body).get("error");
            if (error instanceof String text && SAFE_OAUTH_ERRORS.contains(text)) {
                return text;
            }
        } catch (RuntimeException ignored) {
            // 非法响应体不进入异常消息
        }
        return "error";
    }

    private static String stringOrEmpty(Object value) {
        return value instanceof String text ? text : "";
    }

    private static String formEncode(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }
}
