package hh.boot.identity;

import hh.tokens.application.Tokens;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OIDC BFF 会话入口：/v1/auth/start 生成 state + PKCE 并跳转授权端点，
 * /v1/auth/callback 在服务端用授权码换取令牌、建立管理台同源会话（Cookie）并按白名单回跳业务入口。
 * 说明：state 暂存进程内存（单副本 hh-test），多副本部署需替换为共享存储。
 */
@RestController
public class IamBffController {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Duration STATE_TTL = Duration.ofMinutes(10);
    private static final Set<String> ALLOWED_RETURN_HOSTS = Set.of("admin.hahasakura.com", "app-a.hahasakura.com",
            "app-b.hahasakura.com", "auth.hahasakura.com", "iam.hahasakura.com");

    private record Pending(String returnTo, String verifier, String nonce, Instant expiresAt) {
    }

    private final IamIdentity iam;
    private final IamPortalSession sessions;
    private final IamAuditLog audit;
    private final Map<String, Pending> pending = new ConcurrentHashMap<>();

    public IamBffController(IamIdentity iam, IamPortalSession sessions, IamAuditLog audit) {
        this.iam = iam;
        this.sessions = sessions;
        this.audit = audit;
    }

    @GetMapping("/v1/auth/start")
    public ResponseEntity<String> start(@RequestParam(value = "return_to", required = false) String returnTo) {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable"));
        }
        String target = returnTo == null || returnTo.isBlank() ? "/console" : returnTo.trim();
        if (!safeReturnTo(target)) {
            return json(400, Map.of("error", "invalid_return_to"));
        }
        Instant now = Instant.now();
        byte[] verifierBytes = new byte[32];
        RANDOM.nextBytes(verifierBytes);
        String verifier = b64(verifierBytes);
        byte[] stateBytes = new byte[16];
        RANDOM.nextBytes(stateBytes);
        String state = b64(stateBytes);
        byte[] nonceBytes = new byte[16];
        RANDOM.nextBytes(nonceBytes);
        String nonce = b64(nonceBytes);
        if (pending.size() > 1000) {
            pending.entrySet().removeIf(e -> e.getValue().expiresAt().isBefore(now));
        }
        pending.put(state, new Pending(target, verifier, nonce, now.plus(STATE_TTL)));
        String url = "/oauth2/authorize?app_id=" + enc(IamIdentity.CLIENT_APP_ID)
                + "&env=" + enc(IamIdentity.CLIENT_ENV)
                + "&entry_id=" + enc(IamIdentity.CLIENT_ENTRY_ID)
                + "&client_id=" + enc(IamIdentity.CLIENT_ID)
                + "&response_type=code"
                + "&redirect_uri=" + enc(iam.bffRedirectUri)
                + "&scope=" + enc("openid profile email")
                + "&state=" + enc(state)
                + "&nonce=" + enc(nonce)
                + "&code_challenge=" + enc(IamIdentity.challengeOf(verifier))
                + "&code_challenge_method=S256"
                + "&pool_id=" + enc(IamIdentity.POOL_ID);
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, url).build();
    }

    @GetMapping("/v1/auth/callback")
    public ResponseEntity<String> callback(@RequestParam(value = "code", required = false) String code,
                                           @RequestParam(value = "state", required = false) String state,
                                           @RequestParam(value = "error", required = false) String error,
                                           @RequestHeader(value = "User-Agent", required = false) String userAgent) {
        if (!iam.ready()) {
            return html(503, "IAM 未就绪");
        }
        if (error != null && !error.isBlank()) {
            return html(400, "登录未完成：授权端点返回 " + esc(error));
        }
        Instant now = Instant.now();
        Pending request = state == null ? null : pending.remove(state);
        if (request == null || code == null || !now.isBefore(request.expiresAt())) {
            return html(400, "登录未完成：state 无效、已过期或缺少授权码。");
        }
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("client_id", IamIdentity.CLIENT_ID);
        form.put("client_secret", IamIdentity.CLIENT_SECRET);
        form.put("code", code);
        form.put("redirect_uri", iam.bffRedirectUri);
        form.put("code_verifier", request.verifier());
        Tokens.TokenResponse token = iam.tokens().token(new Tokens.TokenRequest(null, form), now);
        if (!token.ok() || token.body() == null) {
            audit.record("bff", "bff.oidc_login", "pool:" + IamIdentity.POOL_ID, false,
                    "token_exchange_failed:" + token.error());
            return html(400, "登录未完成：换取令牌失败（" + esc(String.valueOf(token.error())) + "）。");
        }
        String subject = IamIdentity.jwtClaim(String.valueOf(token.body().getOrDefault("id_token", "")), "sub");
        if (subject == null || subject.isBlank()) {
            return html(400, "登录未完成：ID Token 缺少主体。");
        }
        String sessionToken = sessions.create(IamIdentity.POOL_ID, subject,
                iam.displayName(IamIdentity.POOL_ID, subject), IamPortalSession.DEFAULT_TTL, userAgent, now);
        audit.record(subject, "bff.oidc_login", "pool:" + IamIdentity.POOL_ID, true,
                "session_created->" + request.returnTo());
        ResponseCookie cookie = ResponseCookie.from(IamPortalSession.COOKIE_NAME, sessionToken)
                .httpOnly(true).secure(true).sameSite("Lax").path("/").maxAge(IamPortalSession.DEFAULT_TTL).build();
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, request.returnTo())
                .header(HttpHeaders.SET_COOKIE, cookie.toString()).build();
    }

    /** BFF 会话查询（同源 BFF 接口位于 IamAuthController，此处仅校验回跳地址白名单）。 */
    private static boolean safeReturnTo(String target) {
        if (target.startsWith("/") && !target.startsWith("//")) {
            return true;
        }
        try {
            java.net.URI uri = java.net.URI.create(target);
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getHost() != null
                    && ALLOWED_RETURN_HOSTS.contains(uri.getHost().toLowerCase(Locale.ROOT));
        } catch (RuntimeException failure) {
            return false;
        }
    }

    private static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static String enc(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }

    private static ResponseEntity<String> json(int status, Object body) {
        StringBuilder out = new StringBuilder("{");
        boolean first = true;
        if (body instanceof Map<?, ?> map) {
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                out.append('"').append(esc(String.valueOf(entry.getKey()))).append("\":\"")
                        .append(esc(String.valueOf(entry.getValue()))).append('"');
            }
        }
        out.append('}');
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(out.toString());
    }

    private static ResponseEntity<String> html(int status, String message) {
        String page = "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                + "<title>HH IAM BFF</title></head><body style=\"font-family:system-ui,sans-serif;padding:40px\">"
                + "<h1>HH IAM BFF</h1><p>" + esc(message) + "</p><p><a href=\"/v1/auth/start\">重新登录</a></p>"
                + "</body></html>";
        return ResponseEntity.status(status).contentType(MediaType.parseMediaType("text/html;charset=UTF-8"))
                .body(page);
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }
}
