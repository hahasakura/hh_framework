package hh.boot.identity;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.Base64;
import java.util.Deque;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 管理台登录与同源 BFF 会话入口（P02 基础切片）：
 * /console/login 页面登录、/console/logout 退出、/v1/auth/session 会话查询、
 * /v1/auth/login 与 /v1/auth/logout 同源接口。会话落地 iam_session.portal_session，Cookie 为 HttpOnly + SameSite=Lax。
 */
@RestController
@CrossOrigin(originPatterns = "https://*.hahasakura.com", allowCredentials = "true")
public class IamAuthController {
    private static final MediaType HTML = MediaType.parseMediaType("text/html;charset=UTF-8");
    private static final int MAX_FAILURES = 5;
    private static final Duration FAILURE_WINDOW = Duration.ofMinutes(5);
    private final IamIdentity iam;
    private final IamPortalSession sessions;
    private final IamAuditLog audit;
    private final IamMfaService mfa;
    private final Map<String, Deque<Instant>> failures = new ConcurrentHashMap<>();

    public IamAuthController(IamIdentity iam, IamPortalSession sessions, IamAuditLog audit, IamMfaService mfa) {
        this.iam = iam;
        this.sessions = sessions;
        this.audit = audit;
        this.mfa = mfa;
    }

    @GetMapping("/console/login")
    public ResponseEntity<String> loginPage(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        if (sessions.validate(sessionToken, Instant.now()).isPresent()) {
            return redirect("/console");
        }
        return html(200, loginHtml(null));
    }

    @PostMapping("/console/login")
    public ResponseEntity<String> loginSubmit(@RequestParam(value = "username", required = false) String username,
                                              @RequestParam(value = "password", required = false) String password,
                                              @RequestHeader(value = "User-Agent", required = false) String userAgent) {
        if (!iam.ready()) {
            return html(503, loginHtml("IAM 未就绪：" + iam.startupError()));
        }
        Instant now = Instant.now();
        if (throttled(username, now)) {
            audit.record(username, "console.login", "pool:" + IamIdentity.POOL_ID, false, "too_many_attempts");
            return html(429, loginHtml("尝试次数过多，请 5 分钟后再试。"));
        }
        String principal = iam.authenticateLogin(username, password);
        if (principal == null) {
            recordFailure(username, now);
            audit.record(username, "console.login", "pool:" + IamIdentity.POOL_ID, false, "invalid_credentials");
            return html(401, loginHtml("用户名或密码错误。"));
        }
        clearFailures(username);
        if (mfa.requiresMfa(IamIdentity.POOL_ID, principal)) {
            String ticket = mfa.createTicket(IamIdentity.POOL_ID, principal, "LOGIN", null, now);
            audit.record(principal, "console.login.mfa_challenge", "pool:" + IamIdentity.POOL_ID, true, "challenge_issued");
            return html(200, otpHtml(ticket, null));
        }
        audit.record(principal, "console.login", "pool:" + IamIdentity.POOL_ID, true, "session_created");
        String token = sessions.create(IamIdentity.POOL_ID, principal, iam.displayName(IamIdentity.POOL_ID, principal),
                IamPortalSession.DEFAULT_TTL, userAgent, now);
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console")
                .header(HttpHeaders.SET_COOKIE, sessionCookie(token, IamPortalSession.DEFAULT_TTL).toString()).build();
    }

    @PostMapping("/console/login/mfa")
    public ResponseEntity<String> loginMfaSubmit(@RequestParam(value = "ticket", required = false) String ticket,
                                                 @RequestParam(value = "otp", required = false) String otp,
                                                 @RequestHeader(value = "User-Agent", required = false) String userAgent) {
        if (!iam.ready()) {
            return html(503, loginHtml("IAM 未就绪：" + iam.startupError()));
        }
        Instant now = Instant.now();
        IamMfaService.Ticket pending = mfa.peekTicket(ticket, "LOGIN", now);
        if (pending == null) {
            return html(400, loginHtml("二次验证已过期，请重新登录。"));
        }
        if (!mfa.verify(pending.poolId(), pending.subject(), otp, now)) {
            audit.record(pending.subject(), "console.login", "pool:" + pending.poolId(), false, "mfa_failed");
            return html(401, otpHtml(ticket, "动态验证码错误或已锁定，请重试。"));
        }
        mfa.consumeTicket(ticket);
        clearFailures(pending.subject());
        audit.record(pending.subject(), "console.login", "pool:" + pending.poolId(), true, "session_created_mfa");
        String token = sessions.create(pending.poolId(), pending.subject(),
                iam.displayName(pending.poolId(), pending.subject()), IamPortalSession.DEFAULT_TTL, userAgent, now);
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console")
                .header(HttpHeaders.SET_COOKIE, sessionCookie(token, IamPortalSession.DEFAULT_TTL).toString()).build();
    }

    @PostMapping("/console/logout")
    public ResponseEntity<String> logoutPage(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        endSession(sessionToken, "console.logout");
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, "/console/login")
                .header(HttpHeaders.SET_COOKIE, clearedCookie().toString()).build();
    }

    @GetMapping("/v1/auth/session")
    public ResponseEntity<String> sessionInfo(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        Optional<IamPortalSession.PortalSession> session = sessions.validate(sessionToken, Instant.now());
        if (session.isEmpty()) {
            return jsonRaw(401, "{\"authenticated\":false}");
        }
        IamPortalSession.PortalSession current = session.get();
        return jsonRaw(200, "{\"authenticated\":true,\"poolId\":\"" + esc(current.poolId())
                + "\",\"principal\":\"" + esc(current.principalId()) + "\",\"displayName\":\""
                + esc(current.displayName()) + "\",\"expiresAt\":\"" + current.expiresAt() + "\"}");
    }

    @PostMapping("/v1/auth/login")
    public ResponseEntity<String> loginApi(@RequestParam(value = "username", required = false) String username,
                                           @RequestParam(value = "password", required = false) String password,
                                           @RequestHeader(value = "User-Agent", required = false) String userAgent) {
        if (!iam.ready()) {
            return jsonRaw(503, "{\"authenticated\":false,\"error\":\"iam_unavailable\"}");
        }
        Instant now = Instant.now();
        if (throttled(username, now)) {
            audit.record(username, "bff.login", "pool:" + IamIdentity.POOL_ID, false, "too_many_attempts");
            return jsonRaw(429, "{\"authenticated\":false,\"error\":\"too_many_attempts\"}");
        }
        String principal = iam.authenticateLogin(username, password);
        if (principal == null) {
            recordFailure(username, now);
            audit.record(username, "bff.login", "pool:" + IamIdentity.POOL_ID, false, "invalid_credentials");
            return jsonRaw(401, "{\"authenticated\":false,\"error\":\"invalid_credentials\"}");
        }
        clearFailures(username);
        if (mfa.requiresMfa(IamIdentity.POOL_ID, principal)) {
            String ticket = mfa.createTicket(IamIdentity.POOL_ID, principal, "LOGIN", null, now);
            audit.record(principal, "bff.login.mfa_challenge", "pool:" + IamIdentity.POOL_ID, true, "challenge_issued");
            return jsonRaw(401, "{\"authenticated\":false,\"mfa_required\":true,\"ticket\":\"" + esc(ticket) + "\"}");
        }
        audit.record(principal, "bff.login", "pool:" + IamIdentity.POOL_ID, true, "session_created");
        String token = sessions.create(IamIdentity.POOL_ID, principal, iam.displayName(IamIdentity.POOL_ID, principal),
                IamPortalSession.DEFAULT_TTL, userAgent, now);
        return ResponseEntity.status(200).contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.SET_COOKIE, sessionCookie(token, IamPortalSession.DEFAULT_TTL).toString())
                .body("{\"authenticated\":true,\"poolId\":\"" + IamIdentity.POOL_ID + "\",\"principal\":\""
                        + esc(principal) + "\",\"displayName\":\""
                        + esc(iam.displayName(IamIdentity.POOL_ID, principal)) + "\"}");
    }

    @PostMapping("/v1/auth/mfa")
    public ResponseEntity<String> loginMfaApi(@RequestParam(value = "ticket", required = false) String ticket,
                                              @RequestParam(value = "otp", required = false) String otp,
                                              @RequestHeader(value = "User-Agent", required = false) String userAgent) {
        if (!iam.ready()) {
            return jsonRaw(503, "{\"authenticated\":false,\"error\":\"iam_unavailable\"}");
        }
        Instant now = Instant.now();
        IamMfaService.Ticket pending = mfa.peekTicket(ticket, "LOGIN", now);
        if (pending == null) {
            return jsonRaw(401, "{\"authenticated\":false,\"error\":\"mfa_ticket_invalid\"}");
        }
        if (!mfa.verify(pending.poolId(), pending.subject(), otp, now)) {
            audit.record(pending.subject(), "bff.login", "pool:" + pending.poolId(), false, "mfa_failed");
            return jsonRaw(401, "{\"authenticated\":false,\"error\":\"mfa_failed\"}");
        }
        mfa.consumeTicket(ticket);
        clearFailures(pending.subject());
        audit.record(pending.subject(), "bff.login", "pool:" + pending.poolId(), true, "session_created_mfa");
        String token = sessions.create(pending.poolId(), pending.subject(),
                iam.displayName(pending.poolId(), pending.subject()), IamPortalSession.DEFAULT_TTL, userAgent, now);
        return ResponseEntity.status(200).contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.SET_COOKIE, sessionCookie(token, IamPortalSession.DEFAULT_TTL).toString())
                .body("{\"authenticated\":true,\"poolId\":\"" + esc(pending.poolId()) + "\",\"principal\":\""
                        + esc(pending.subject()) + "\",\"displayName\":\""
                        + esc(iam.displayName(pending.poolId(), pending.subject())) + "\"}");
    }

    @PostMapping("/v1/auth/logout")
    public ResponseEntity<String> logoutApi(
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        endSession(sessionToken, "bff.logout");
        return ResponseEntity.status(200).contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.SET_COOKIE, clearedCookie().toString()).body("{\"ok\":true}");
    }

    /** 管理台表单 CSRF 令牌：由会话令牌派生，写操作表单需回传并在服务端比对。 */
    public static String csrfToken(String sessionToken) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest((sessionToken + "|hh-console-csrf").getBytes(StandardCharsets.UTF_8));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch (NoSuchAlgorithmException failure) {
            throw new IllegalStateException("sha-256 unavailable", failure);
        }
    }

    // ---------- 内部辅助 ----------

    /** 撤销管理台会话，并吊销该主体已签发的 OIDC 令牌（单点退出切片）。 */
    private void endSession(String sessionToken, String action) {
        Instant now = Instant.now();
        sessions.validate(sessionToken, now).ifPresent(session -> {
            audit.record(session.principalId(), action, "pool:" + session.poolId(), true, "session_revoked");
            iam.revokePrincipalTokens(session.poolId(), session.principalId(), "LOGOUT", now);
            sessions.revokeAll(session.poolId(), session.principalId(), "LOGOUT", now);
        });
        sessions.revoke(sessionToken, "LOGOUT", now);
    }

    private static ResponseCookie sessionCookie(String value, Duration maxAge) {
        return ResponseCookie.from(IamPortalSession.COOKIE_NAME, value).httpOnly(true).secure(true)
                .sameSite("Lax").path("/").maxAge(maxAge).build();
    }

    private static ResponseCookie clearedCookie() {
        return ResponseCookie.from(IamPortalSession.COOKIE_NAME, "").httpOnly(true).secure(true)
                .sameSite("Lax").path("/").maxAge(0).build();
    }

    private boolean throttled(String username, Instant now) {
        Deque<Instant> hits = failures.get(key(username));
        if (hits == null) {
            return false;
        }
        synchronized (hits) {
            prune(hits, now);
            return hits.size() >= MAX_FAILURES;
        }
    }

    private void recordFailure(String username, Instant now) {
        Deque<Instant> hits = failures.computeIfAbsent(key(username), ignored -> new ArrayDeque<>());
        synchronized (hits) {
            prune(hits, now);
            hits.addLast(now);
        }
    }

    private void clearFailures(String username) {
        failures.remove(key(username));
    }

    private static void prune(Deque<Instant> hits, Instant now) {
        Instant floor = now.minus(FAILURE_WINDOW);
        while (!hits.isEmpty() && hits.peekFirst().isBefore(floor)) {
            hits.pollFirst();
        }
    }

    private static String key(String username) {
        return username == null ? "" : username.trim().toLowerCase(Locale.ROOT);
    }

    private static ResponseEntity<String> redirect(String location) {
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, location).build();
    }

    private static ResponseEntity<String> html(int status, String body) {
        return ResponseEntity.status(status).contentType(HTML).body(body);
    }

    private static ResponseEntity<String> jsonRaw(int status, String body) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(body);
    }

    private static String loginHtml(String error) {
        String banner = error == null ? "" : "<p class=\"err\">" + esc(error) + "</p>";
        return loginPage("HH IAM 管理台", "请使用 IAM 账号登录（管理员 admin，或已设置密码的成员主体标识；pool: default）。",
                "<form method=\"post\" action=\"/console/login\">"
                        + "<label>用户名<input name=\"username\" autocomplete=\"username\" required></label>"
                        + "<label>密码<input name=\"password\" type=\"password\" autocomplete=\"current-password\" required></label>"
                        + "<button type=\"submit\">登录</button></form>", banner);
    }

    private static String otpHtml(String ticket, String error) {
        String banner = error == null ? "" : "<p class=\"err\">" + esc(error) + "</p>";
        return loginPage("二次验证 · HH IAM 管理台", "该账号已启用 TOTP 多因素认证，请输入验证器应用中的 6 位动态验证码。",
                "<form method=\"post\" action=\"/console/login/mfa\">"
                        + "<input type=\"hidden\" name=\"ticket\" value=\"" + esc(ticket) + "\">"
                        + "<label>动态验证码<input name=\"otp\" inputmode=\"numeric\" pattern=\"\\d{6}\" maxlength=\"6\" "
                        + "autocomplete=\"one-time-code\" required autofocus></label>"
                        + "<button type=\"submit\">验证并登录</button></form>", banner);
    }

    private static String loginPage(String title, String subtitle, String form, String banner) {
        return "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                + "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>" + esc(title) + "</title>"
                + "<style>body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#f3f5f8;color:#16202c;"
                + "margin:0;padding:64px 16px}main{max-width:400px;margin:0 auto}h1{font-size:22px;margin:0 0 6px}"
                + ".sub{color:#5b6875;margin:0 0 20px;font-size:13.5px}.card{background:#fff;border:1px solid #e2e8f0;"
                + "border-radius:10px;padding:22px 24px;box-shadow:0 1px 2px rgba(15,23,42,.04)}label{display:block;margin:0 0 12px;"
                + "font-size:14px}input{display:block;width:100%;margin-top:5px;padding:9px 10px;border:1px solid #cbd5e1;"
                + "border-radius:6px;font-size:14px;box-sizing:border-box}button{background:#1664ff;color:#fff;border:0;"
                + "border-radius:6px;padding:9px 16px;font-size:14px;cursor:pointer;width:100%;margin-top:4px}"
                + ".err{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:6px;padding:8px 10px;"
                + "font-size:13px;margin:0 0 14px}a{color:#1664ff;font-size:13px}</style></head><body><main>"
                + "<h1>" + esc(title) + "</h1><p class=\"sub\">" + esc(subtitle) + "</p>"
                + "<div class=\"card\">" + banner + form + "</div>"
                + "<p><a href=\"/\">返回 IAM 首页</a></p></main></body></html>";
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }
}
