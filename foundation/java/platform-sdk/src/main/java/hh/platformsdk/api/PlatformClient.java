package hh.platformsdk.api;

import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;

/**
 * R03 发布 Java 接入包：仅使用发布包即可完成受限查询与重复文件确认，结果与直接 API 一致；
 * 仅用发布包接入 BFF，内置 PKCE S256、CSRF、防重复刷新与注销，不在应用中复制平台登录代码；
 * 机密配置仅由服务端环境提供；缺失可信用户上下文时拒绝，不以高权机器身份兜底，也不接受未验证的客户端身份头。
 */
public final class PlatformClient {
    public static final String PUBLICATION_COORDINATES = "hh:hh-platform-sdk:1.0.0";

    public static final class SdkException extends RuntimeException {
        private final String reason;
        public SdkException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    /** 传输端口由使用方注入（HTTP 传输或测试替身），SDK 不直接持有登录实现细节。 */
    public interface Transport {
        Map<String, String> queryRestricted(String accessToken, String queryId, Map<String, String> params);
        Map<String, String> confirmDuplicateFile(String accessToken, String digest, boolean confirmed);
        Map<String, String> tokenRequest(Map<String, String> form);
        void logout(String refreshToken);
    }

    public record UserContext(String userId, boolean trusted, String accessToken) {
    }

    public record ApiResult(int status, Map<String, String> body) {
    }

    public record PublicConfig(String issuer, String clientId, String redirectUri, String scopes) {
    }

    public record ServerSecrets(String clientSecret) {
    }

    private final Transport transport;
    private final Map<String, String> stateStore = new ConcurrentHashMap<>();
    private final Map<String, String> verifierStore = new ConcurrentHashMap<>();
    private final Map<String, String> session = new ConcurrentHashMap<>();
    private final Map<String, Object> refreshLocks = new ConcurrentHashMap<>();

    public PlatformClient(Transport transport) {
        this.transport = Objects.requireNonNull(transport, "transport");
    }

    // ---------- AC01：仅依赖发布包完成受限查询与重复文件确认 ----------
    public ApiResult restrictedQuery(String accessToken, String queryId, Map<String, String> params) {
        requireToken(accessToken);
        Map<String, String> body = transport.queryRestricted(accessToken, queryId, params == null ? Map.of() : params);
        return new ApiResult(200, Map.copyOf(body));
    }

    public ApiResult confirmDuplicateFile(String accessToken, String fileDigest, boolean confirmed) {
        requireToken(accessToken);
        if (fileDigest == null || fileDigest.isBlank()) throw new SdkException("INVALID_DIGEST");
        Map<String, String> body = transport.confirmDuplicateFile(accessToken, fileDigest, confirmed);
        return new ApiResult(200, Map.copyOf(body));
    }

    // ---------- AC02：仅用发布包接入 BFF 的登录流程 ----------
    public static void validatePublicConfig(PublicConfig config, ServerSecrets secrets) {
        if (config == null || blank(config.issuer()) || blank(config.clientId()) || blank(config.redirectUri())) {
            throw new SdkException("INVALID_PUBLIC_CONFIG");
        }
        String all = String.valueOf(config.issuer()) + "|" + config.clientId() + "|" + config.redirectUri() + "|" + config.scopes();
        if (all.toLowerCase().contains("client_secret") || all.toLowerCase().contains("secret=")) {
            throw new SdkException("SECRET_IN_PUBLIC_CONFIG");
        }
        if (secrets == null || blank(secrets.clientSecret())) {
            throw new SdkException("SERVER_SECRET_REQUIRED");
        }
    }

    public Map<String, String> startLogin(PublicConfig config, ServerSecrets secrets, String state) {
        validatePublicConfig(config, secrets);
        if (blank(state)) throw new SdkException("CSRF_STATE_REQUIRED");
        // 只有发布包生成 verifier 与 S256 challenge，应用无需复制平台登录代码
        String verifier = randomUrlSafe(32);
        String challenge = pkceS256(verifier);
        verifierStore.put(state, verifier);
        stateStore.put(state, "PENDING");
        Map<String, String> out = new LinkedHashMap<>();
        // 对授权端点查询参数逐项编码，避免空格或特殊字符破坏 URL 或注入额外参数
        String issuer = config.issuer().replaceAll("/+$", "");
        out.put("authorizeUrl", issuer + "/authorize?response_type=code&client_id=" + encode(config.clientId())
                + "&redirect_uri=" + encode(config.redirectUri()) + "&scope=" + encode(config.scopes())
                + "&state=" + encode(state) + "&code_challenge=" + encode(challenge)
                + "&code_challenge_method=S256");
        out.put("state", state);
        out.put("codeChallenge", challenge);
        out.put("codeChallengeMethod", "S256");
        return out;
    }

    public Map<String, String> handleCallback(PublicConfig config, ServerSecrets secrets, String state, String code) {
        validatePublicConfig(config, secrets);
        if (blank(state)) throw new SdkException("CSRF_STATE_INVALID");
        if (blank(code)) throw new SdkException("CODE_REQUIRED");
        // 原子消费 state，确保并发回调只能成功一次，随后再取对应 verifier
        if (stateStore.remove(state) == null) throw new SdkException("CSRF_STATE_INVALID");
        String verifier = verifierStore.remove(state);
        if (blank(verifier)) throw new SdkException("CSRF_STATE_INVALID");
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("code", code);
        form.put("code_verifier", verifier);
        form.put("client_id", config.clientId());
        form.put("client_secret", secrets.clientSecret());
        form.put("code_challenge_method", "S256");
        Map<String, String> token = transport.tokenRequest(form);
        session.putAll(token);
        return Map.copyOf(token);
    }

    /** 防重复刷新：同一 refresh token 并发刷新只触发一次网络请求，其余复用结果。 */
    public Map<String, String> refresh(PublicConfig config, ServerSecrets secrets) {
        validatePublicConfig(config, secrets);
        String refreshToken = session.get("refresh_token");
        if (blank(refreshToken)) throw new SdkException("REFRESH_TOKEN_REQUIRED");
        Object lock = refreshLocks.computeIfAbsent(refreshToken, k -> new Object());
        synchronized (lock) {
            try {
                String current = session.get("refresh_token");
                if (!Objects.equals(refreshToken, current)) {
                    // 其他线程已完成轮换，直接复用最新会话，避免重复刷新
                    Map<String, String> existing = new LinkedHashMap<>(session);
                    existing.remove("client_secret");
                    return Map.copyOf(existing);
                }
                Map<String, String> form = new LinkedHashMap<>();
                form.put("grant_type", "refresh_token");
                form.put("refresh_token", refreshToken);
                form.put("client_id", config.clientId());
                form.put("client_secret", secrets.clientSecret());
                Map<String, String> next = transport.tokenRequest(form);
                session.putAll(next);
                Map<String, String> out = new LinkedHashMap<>(session);
                out.remove("client_secret");
                return Map.copyOf(out);
            } finally {
                // 无论成功或异常都清理刷新锁，避免失败请求留下永久条目
                refreshLocks.remove(refreshToken, lock);
            }
        }
    }

    public void logout(PublicConfig config, ServerSecrets secrets) {
        validatePublicConfig(config, secrets);
        String refreshToken = session.get("refresh_token");
        if (refreshToken != null) transport.logout(refreshToken);
        session.clear();
    }

    public boolean hasSession() { return session.containsKey("access_token"); }

    // ---------- AC03：可信用户上下文与身份头约束 ----------
    public ApiResult userQuery(UserContext context, String queryId, Map<String, String> params) {
        if (context == null || !context.trusted() || blank(context.accessToken())) {
            // 没有可信用户上下文时拒绝，绝不回退到高权机器身份
            throw new SdkException("USER_CONTEXT_REQUIRED");
        }
        return restrictedQuery(context.accessToken(), queryId, params);
    }

    /** 客户端传入的身份头一律视为不可信并拒绝；仅服务端验证后的上下文可用于用户操作。 */
    public ApiResult userQueryWithClientHeaders(UserContext context, Map<String, String> clientHeaders, String queryId,
                                                Map<String, String> params) {
        if (clientHeaders != null) {
            for (String key : clientHeaders.keySet()) {
                if (key != null) {
                    String k = key.toLowerCase();
                    if (k.contains("x-user") || k.contains("x-forwarded-user") || k.contains("x-client-identity")
                            || k.contains("authorization")) {
                        throw new SdkException("UNVERIFIED_CLIENT_IDENTITY_HEADER");
                    }
                }
            }
        }
        return userQuery(context, queryId, params);
    }

    public static String pkceS256(String verifier) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.US_ASCII));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String randomUrlSafe(int bytes) {
        byte[] buf = new byte[bytes];
        new java.security.SecureRandom().nextBytes(buf);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(buf);
    }

    private static void requireToken(String token) {
        if (blank(token)) throw new SdkException("ACCESS_TOKEN_REQUIRED");
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }

    private static String encode(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }
}
