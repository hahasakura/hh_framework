package hh.hhauthbffstarter.application;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.OutputStream;
import java.math.BigInteger;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.Signature;
import java.security.interfaces.RSAPublicKey;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * 测试内嵌真实 HTTP 的独立 OIDC 授权服务器（双池 P/Q）：实现发现文档、JWKS、授权端点（S256 PKCE + 登录）、
 * 机密客户端 Basic 换码（一次性授权码 + verifier 校验）、RS256 ID Token 签发与用户信息端点。
 * 仅用于本地对 BFF Starter 与独立 OIDC 客户端做真实 HTTP 联调，不引入第三方认证服务器。
 */
final class StubOidcProvider implements AutoCloseable {
    record User(String sub, String name, String username, String password) {
    }

    static final class Pool {
        final String poolId;
        final String clientId;
        final String clientSecret;
        final String redirectUri;
        final String kid;
        final KeyPair keys;
        final Map<String, User> users = new LinkedHashMap<>();

        Pool(String poolId, String clientId, String clientSecret, String redirectUri, String kid, KeyPair keys) {
            this.poolId = poolId;
            this.clientId = clientId;
            this.clientSecret = clientSecret;
            this.redirectUri = redirectUri;
            this.kid = kid;
            this.keys = keys;
        }
    }

    private record CodeEntry(String poolId, String clientId, String redirectUri, String challenge, String nonce,
                             String sub, Instant expiresAt, boolean[] used) {
    }

    private record AccessInfo(String poolId, String sub, String name, String username) {
    }

    private final HttpServer server;
    private final int port;
    private final Map<String, Pool> pools = new LinkedHashMap<>();
    private final Map<String, CodeEntry> codes = new ConcurrentHashMap<>();
    private final Map<String, AccessInfo> accessTokens = new ConcurrentHashMap<>();
    private final AtomicInteger tokenExchangeCalls = new AtomicInteger();
    private final AtomicInteger userinfoCalls = new AtomicInteger();
    private final AtomicInteger authorizeCalls = new AtomicInteger();
    volatile boolean forceNonceMismatch;

    StubOidcProvider() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        port = server.getAddress().getPort();
        Pool p = new Pool("p", "bff-p", "secret-p-for-bff", "https://bff.example.invalid/bff/p/callback", "kid-p", rsa());
        p.users.put("alice", new User("p-alice", "Alice P", "alice", "good-alice"));
        p.users.put("bob", new User("p-bob", "Bob P", "bob", "good-bob"));
        Pool q = new Pool("q", "bff-q", "secret-q-for-bff", "https://bff.example.invalid/bff/q/callback", "kid-q", rsa());
        q.users.put("carol", new User("q-carol", "Carol Q", "carol", "good-carol"));
        pools.put("p", p);
        pools.put("q", q);
        server.createContext("/", this::handle);
        server.start();
    }

    private static KeyPair rsa() throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        return generator.generateKeyPair();
    }

    String base() {
        return "http://127.0.0.1:" + port;
    }

    String issuer(String poolId) {
        return base() + "/" + poolId;
    }

    Pool pool(String poolId) {
        return pools.get(poolId);
    }

    int tokenExchangeCalls() {
        return tokenExchangeCalls.get();
    }

    int userinfoCalls() {
        return userinfoCalls.get();
    }

    @Override
    public void close() {
        server.stop(0);
    }

    // ---------- HTTP 路由 ----------

    private void handle(HttpExchange exchange) {
        try {
            String path = exchange.getRequestURI().getRawPath();
            String[] segments = path.split("/");
            if (segments.length < 3) {
                sendJson(exchange, 404, Map.of("error", "not_found"));
                return;
            }
            Pool pool = pools.get(segments[1]);
            if (pool == null) {
                sendJson(exchange, 404, Map.of("error", "unknown_pool"));
                return;
            }
            String rest = "/" + String.join("/", Arrays.copyOfRange(segments, 2, segments.length));
            String method = exchange.getRequestMethod();
            switch (rest) {
                case "/.well-known/openid-configuration" -> discovery(exchange, pool);
                case "/oauth2/jwks" -> jwks(exchange, pool);
                case "/oauth2/authorize" -> authorize(exchange, pool);
                case "/oauth2/token" -> token(exchange, pool);
                case "/oauth2/userinfo" -> userinfo(exchange, pool);
                default -> sendJson(exchange, 404, Map.of("error", "not_found"));
            }
        } catch (Exception error) {
            try {
                sendJson(exchange, 500, Map.of("error", "server_error"));
            } catch (Exception ignored) {
                // 响应已断开
            }
        }
    }

    private void discovery(HttpExchange exchange, Pool pool) throws Exception {
        String base = issuer(pool.poolId);
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("issuer", base);
        doc.put("authorization_endpoint", base + "/oauth2/authorize");
        doc.put("token_endpoint", base + "/oauth2/token");
        doc.put("userinfo_endpoint", base + "/oauth2/userinfo");
        doc.put("jwks_uri", base + "/oauth2/jwks");
        doc.put("response_types_supported", List.of("code"));
        doc.put("grant_types_supported", List.of("authorization_code"));
        doc.put("subject_types_supported", List.of("public"));
        doc.put("id_token_signing_alg_values_supported", List.of("RS256"));
        doc.put("scopes_supported", List.of("openid", "profile"));
        doc.put("token_endpoint_auth_methods_supported", List.of("client_secret_basic"));
        doc.put("code_challenge_methods_supported", List.of("S256"));
        sendJson(exchange, 200, doc);
    }

    private void jwks(HttpExchange exchange, Pool pool) throws Exception {
        RSAPublicKey key = (RSAPublicKey) pool.keys.getPublic();
        Map<String, Object> jwk = new LinkedHashMap<>();
        jwk.put("kty", "RSA");
        jwk.put("use", "sig");
        jwk.put("alg", "RS256");
        jwk.put("kid", pool.kid);
        jwk.put("n", b64(unsigned(key.getModulus())));
        jwk.put("e", b64(unsigned(key.getPublicExponent())));
        sendJson(exchange, 200, Map.of("keys", List.of(jwk)));
    }

    private void authorize(HttpExchange exchange, Pool pool) throws Exception {
        authorizeCalls.incrementAndGet();
        Map<String, String> q = parseQuery(exchange.getRequestURI().getRawQuery());
        String clientId = q.get("client_id");
        String redirectUri = q.get("redirect_uri");
        String state = q.getOrDefault("state", "");
        // 客户端与回调地址先本地核验：未登记回调不重定向
        if (!pool.clientId.equals(clientId)) {
            sendJson(exchange, 400, Map.of("error", "invalid_client"));
            return;
        }
        if (!pool.redirectUri.equals(redirectUri)) {
            sendJson(exchange, 400, Map.of("error", "invalid_request", "reason", "unregistered_redirect_uri"));
            return;
        }
        if (!"code".equals(q.get("response_type"))) {
            redirectError(exchange, pool, redirectUri, "unsupported_response_type", state);
            return;
        }
        String challenge = q.get("code_challenge");
        if (challenge == null || challenge.isBlank() || !"S256".equals(q.get("code_challenge_method"))) {
            // 缺少挑战或 plain/其他方法：一律拒绝授权请求
            redirectError(exchange, pool, redirectUri, "invalid_request", state);
            return;
        }
        User user = pool.users.get(q.get("login"));
        if (user == null || !user.password().equals(q.get("password"))) {
            // 错误密码或跨池凭据：拒绝且不签发授权码
            redirectError(exchange, pool, redirectUri, "access_denied", state);
            return;
        }
        String code = random(24);
        String nonce = forceNonceMismatch ? "tampered-nonce" : q.getOrDefault("nonce", "");
        codes.put(code, new CodeEntry(pool.poolId, clientId, redirectUri, challenge, nonce, user.sub(),
                Instant.now().plusSeconds(120), new boolean[1]));
        String location = redirectUri + "?code=" + enc(code) + "&state=" + enc(state) + "&iss=" + enc(issuer(pool.poolId));
        exchange.getResponseHeaders().set("Location", location);
        exchange.sendResponseHeaders(302, -1);
        exchange.close();
    }

    private void redirectError(HttpExchange exchange, Pool pool, String redirectUri, String error, String state) throws Exception {
        String location = redirectUri + "?error=" + enc(error) + "&state=" + enc(state) + "&iss=" + enc(issuer(pool.poolId));
        exchange.getResponseHeaders().set("Location", location);
        exchange.sendResponseHeaders(302, -1);
        exchange.close();
    }

    private void token(HttpExchange exchange, Pool pool) throws Exception {
        tokenExchangeCalls.incrementAndGet();
        String auth = exchange.getRequestHeaders().getFirst("Authorization");
        if (auth == null || !auth.startsWith("Basic ")) {
            sendJson(exchange, 401, Map.of("error", "invalid_client"));
            return;
        }
        String decoded;
        try {
            decoded = new String(Base64.getDecoder().decode(auth.substring(6).trim()), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException error) {
            sendJson(exchange, 401, Map.of("error", "invalid_client"));
            return;
        }
        int colon = decoded.indexOf(':');
        String clientId = colon > 0 ? URLDecoder.decode(decoded.substring(0, colon), StandardCharsets.UTF_8) : "";
        String secret = colon > 0 ? URLDecoder.decode(decoded.substring(colon + 1), StandardCharsets.UTF_8) : "";
        if (!pool.clientId.equals(clientId) || !pool.clientSecret.equals(secret)) {
            sendJson(exchange, 401, Map.of("error", "invalid_client"));
            return;
        }
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        Map<String, String> form = parseQuery(body);
        if (!"authorization_code".equals(form.get("grant_type"))) {
            sendJson(exchange, 400, Map.of("error", "unsupported_grant_type"));
            return;
        }
        String verifier = form.get("code_verifier");
        if (verifier == null || verifier.isBlank()) {
            sendJson(exchange, 400, Map.of("error", "invalid_request"));
            return;
        }
        String code = form.get("code");
        CodeEntry entry = code == null ? null : codes.get(code);
        if (entry == null || !entry.poolId.equals(pool.poolId)) {
            sendJson(exchange, 400, Map.of("error", "invalid_grant"));
            return;
        }
        synchronized (entry) {
            if (entry.used[0] || !Instant.now().isBefore(entry.expiresAt)) {
                sendJson(exchange, 400, Map.of("error", "invalid_grant"));
                return;
            }
            if (!entry.redirectUri.equals(form.get("redirect_uri")) || !entry.clientId.equals(clientId)) {
                sendJson(exchange, 400, Map.of("error", "invalid_grant"));
                return;
            }
            String computed = b64(sha256(verifier));
            if (!computed.equals(entry.challenge)) {
                sendJson(exchange, 400, Map.of("error", "invalid_grant"));
                return;
            }
            entry.used[0] = true;
        }
        User user = pool.users.values().stream().filter(u -> u.sub().equals(entry.sub)).findFirst().orElseThrow();
        Instant now = Instant.now().truncatedTo(java.time.temporal.ChronoUnit.SECONDS);
        Map<String, Object> claims = new LinkedHashMap<>();
        claims.put("iss", issuer(pool.poolId));
        claims.put("sub", user.sub());
        claims.put("aud", pool.clientId);
        claims.put("nonce", entry.nonce);
        claims.put("iat", now.getEpochSecond());
        claims.put("exp", now.plusSeconds(300).getEpochSecond());
        claims.put("auth_time", now.getEpochSecond());
        claims.put("name", user.name());
        claims.put("preferred_username", user.username());
        String idToken = signJwt(pool, claims);
        String accessToken = random(32);
        accessTokens.put(accessToken, new AccessInfo(pool.poolId, user.sub(), user.name(), user.username()));
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("access_token", accessToken);
        response.put("token_type", "Bearer");
        response.put("expires_in", 600);
        response.put("id_token", idToken);
        sendJson(exchange, 200, response);
    }

    private void userinfo(HttpExchange exchange, Pool pool) throws Exception {
        String auth = exchange.getRequestHeaders().getFirst("Authorization");
        if (auth == null || !auth.startsWith("Bearer ")) {
            sendJson(exchange, 401, Map.of("error", "invalid_token"));
            return;
        }
        AccessInfo info = accessTokens.get(auth.substring(7).trim());
        if (info == null || !info.poolId.equals(pool.poolId)) {
            sendJson(exchange, 401, Map.of("error", "invalid_token"));
            return;
        }
        userinfoCalls.incrementAndGet();
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("sub", info.sub);
        body.put("name", info.name);
        body.put("preferred_username", info.username);
        sendJson(exchange, 200, body);
    }

    // ---------- JWT 签发与工具 ----------

    private String signJwt(Pool pool, Map<String, Object> claims) throws Exception {
        Map<String, Object> header = new LinkedHashMap<>();
        header.put("alg", "RS256");
        header.put("typ", "JWT");
        header.put("kid", pool.kid);
        String input = b64(Json.encode(header).getBytes(StandardCharsets.UTF_8)) + "."
                + b64(Json.encode(claims).getBytes(StandardCharsets.UTF_8));
        Signature signer = Signature.getInstance("SHA256withRSA");
        signer.initSign(pool.keys.getPrivate());
        signer.update(input.getBytes(StandardCharsets.US_ASCII));
        return input + "." + b64(signer.sign());
    }

    private static void sendJson(HttpExchange exchange, int status, Map<String, ?> body) throws Exception {
        byte[] bytes = Json.encode(body).getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    static Map<String, String> parseQuery(String raw) {
        Map<String, String> params = new LinkedHashMap<>();
        if (raw == null || raw.isEmpty()) {
            return params;
        }
        for (String pair : raw.split("&")) {
            int eq = pair.indexOf('=');
            if (eq <= 0) {
                continue;
            }
            String key = URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8);
            String value = URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8);
            params.put(key, value);
        }
        return params;
    }

    static String enc(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }

    static String random(int bytes) {
        byte[] raw = new byte[bytes];
        java.security.SecureRandom random = new java.security.SecureRandom();
        random.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    static byte[] sha256(String text) {
        try {
            return java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.US_ASCII));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static byte[] unsigned(BigInteger value) {
        byte[] bytes = value.toByteArray();
        return bytes.length > 1 && bytes[0] == 0 ? Arrays.copyOfRange(bytes, 1, bytes.length) : bytes;
    }
}
