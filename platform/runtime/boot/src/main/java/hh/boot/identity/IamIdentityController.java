package hh.boot.identity;

import hh.authorizationcode.application.AuthorizationCode;
import hh.refresh.application.Refresh;
import hh.tokens.application.Tokens;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * IAM HTTP 入口（装配切片）：对外暴露 identity 契约中的 OIDC 端点、令牌撤销/单点退出与本机登录演示页。
 * 管理台登录与同源 BFF 会话入口见 IamAuthController。
 */
@RestController
public class IamIdentityController {
    private static final MediaType HTML = MediaType.parseMediaType("text/html;charset=UTF-8");
    private final IamIdentity iam;
    private final IamPortalSession portalSessions;
    private final IamMachineIdentity machine;
    private final IamMfaService mfa;

    public IamIdentityController(IamIdentity iam, IamPortalSession portalSessions, IamMachineIdentity machine,
                                 IamMfaService mfa) {
        this.iam = iam;
        this.portalSessions = portalSessions;
        this.machine = machine;
        this.mfa = mfa;
    }

    @GetMapping("/")
    public ResponseEntity<String> home() {
        if (!iam.ready()) {
            return html(503, page("HH IAM 身份认证", "<p>IAM 装配未就绪：" + esc(iam.startupError()) + "</p>"));
        }
        String body = """
                <h1>HH IAM 身份认证</h1>
                <p class="sub">已接入 H06 授权码（PKCE）、H07 令牌与 H09 刷新令牌、H03 凭据与成员设密、H08 MFA（TOTP）、H10 机器身份（client_credentials）、管理台会话与令牌撤销、OIDC BFF 登录、目录与应用管理台写操作、P05 角色与授权持久化、P07 持久化授权策略校验与操作审计，issuer 为 https://iam.hahasakura.com。</p>
                <div class="card">
                  <h2>IAM 管理台</h2>
                  <p><a class="btn" href="/console">进入 IAM 管理台（需管理员登录）</a></p>
                </div>
                <div class="card">
                  <h2>登录演示</h2>
                  <p>演示账号 <b>admin</b> ／ 初始密码 <b>HhAdmin#2027!</b>（授权码 + PKCE，同源回调）。</p>
                  <p><a class="btn" href="/oauth2/demo">使用授权码 + PKCE 登录</a></p>
                </div>
                <div class="card">
                  <h2>已开放端点</h2>
                  <ul>
                    <li><a href="/.well-known/openid-configuration">GET /.well-known/openid-configuration</a></li>
                    <li><a href="/oauth2/jwks">GET /oauth2/jwks</a></li>
                    <li>GET/POST /oauth2/authorize（授权与默认登录表单）</li>
                    <li>POST /oauth2/token（authorization_code + PKCE、refresh_token 轮换、client_credentials 机器令牌）</li>
                    <li>POST /oauth2/userinfo（Bearer 访问令牌）</li>
                    <li>POST /oauth2/revoke（客户端认证后按 jti 撤销令牌）</li>
                    <li>GET /oauth2/end-session（单点退出：吊销会话令牌、刷新族并清理管理台会话）</li>
                    <li>GET /v1/auth/start、GET /v1/auth/callback（OIDC BFF 服务端登录：PKCE + 会话 Cookie + 白名单回跳）</li>
                    <li>GET /console/login、POST /console/logout、POST /console/login/mfa（管理台登录、退出与 TOTP 二次验证）</li>
                    <li>POST /v1/auth/login、GET /v1/auth/session、POST /v1/auth/logout、POST /v1/auth/mfa（同源 BFF 会话与 MFA 接口）</li>
                    <li>GET /console 及 POST /console/orgs、/console/members、/console/assignments、/console/members/transfer、/console/members/dismiss、/console/members/password、/console/apps、/console/apps/toggle、/console/mfa/enroll|confirm|disable、/console/machines|toggle|rotate、/console/roles|toggle、/console/grants|revoke、/console/policies、/console/policies/toggle（管理台读写，需会话 + CSRF + P07 决策授权；策略持久化 iam_policy.policy_row，结果写入操作审计）</li>
                    <li>GET /v1/session（会话与 CSRF 令牌）与 GET /v1/permissions/me（成员生效权限，来源 iam_grants 角色授权）</li>
                  </ul>
                </div>
                <div class="card">
                  <h2>尚未装配</h2>
                  <p class="muted">/v1/contexts、/v1/apps/save、/v1/bindings/sync、完整审计查询（P10）、前端 U06–U08 页面工程（登录 SDK 可对接 /v1/session 与 /v1/permissions/me）等</p>
                </div>
                """;
        return html(200, page("HH IAM 身份认证", body));
    }

    @GetMapping("/.well-known/openid-configuration")
    public ResponseEntity<String> discovery(@RequestParam(value = "pool_id", required = false) String poolId) {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable", "detail", String.valueOf(iam.startupError())));
        }
        if (poolId != null && !poolId.isBlank() && !IamIdentity.POOL_ID.equals(poolId)) {
            return json(404, Map.of("error", "unknown_pool"));
        }
        // 在 H07 发现文档基础上补充反射/撤销/退出端点与刷新令牌、机器身份授权类型声明
        Map<String, Object> doc = new LinkedHashMap<>(iam.tokens().discovery(IamIdentity.POOL_ID));
        doc.put("grant_types_supported", List.of("authorization_code", "refresh_token", "client_credentials"));
        doc.put("revocation_endpoint", IamIdentity.POOL_ISSUER + "/oauth2/revoke");
        doc.put("end_session_endpoint", IamIdentity.POOL_ISSUER + "/oauth2/end-session");
        return json(200, doc);
    }

    @GetMapping("/oauth2/jwks")
    public ResponseEntity<String> jwks() {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable"));
        }
        return json(200, iam.tokens().jwks(IamIdentity.POOL_ID));
    }

    @GetMapping("/oauth2/authorize")
    public ResponseEntity<String> authorize(@RequestParam Map<String, String> params) {
        if (!iam.ready()) {
            return html(503, page("HH IAM", "<p>IAM 未就绪</p>"));
        }
        AuthorizationCode.AuthorizeRequest request = new AuthorizationCode.AuthorizeRequest(
                pick(params, "app_id", "appId"), pick(params, "env"), pick(params, "entry_id", "entryId"),
                pick(params, "client_id", "clientId"), pick(params, "response_type", "responseType"),
                pick(params, "redirect_uri", "redirectUri"), pick(params, "scope"), pick(params, "state"),
                pick(params, "nonce"), pick(params, "code_challenge", "codeChallenge"),
                pick(params, "code_challenge_method", "codeChallengeMethod"), pick(params, "pool_id", "poolId"));
        try {
            AuthorizationCode.AuthorizeOutcome outcome = iam.authorizationCode()
                    .beginAuthorization(request, Instant.now());
            return authorizeOutcome(outcome);
        } catch (AuthorizationCode.AuthorizationCodeException failure) {
            return json(400, Map.of("error", "invalid_request", "detail", failure.getMessage()));
        }
    }

    @PostMapping("/oauth2/authorize")
    public ResponseEntity<String> authorizeSubmit(@RequestParam Map<String, String> form) {
        if (!iam.ready()) {
            return html(503, page("HH IAM", "<p>IAM 未就绪</p>"));
        }
        Instant now = Instant.now();
        String requestRef = form.get("request_ref");
        try {
            String mfaTicket = form.get("mfa_ticket");
            if (mfaTicket != null && !mfaTicket.isBlank()) {
                IamMfaService.Ticket ticket = mfa.peekTicket(mfaTicket, "LOGIN", now);
                if (ticket == null || requestRef == null || !requestRef.equals(ticket.requestRef())) {
                    return html(400, page("二次验证", "<p>验证已过期，请返回重新登录。</p>"));
                }
                if (!mfa.verify(ticket.poolId(), ticket.subject(), form.get("otp"), now)) {
                    return html(401, page("HH IAM 二次验证", mfaForm(requestRef, mfaTicket, "动态验证码错误或已锁定，请重试。")));
                }
                mfa.consumeTicket(mfaTicket);
                return authorizeOutcome(iam.authorizationCode().completeLoginAfterVerification(
                        requestRef, ticket.subject(), now));
            }
            String login = form.get("login");
            String password = form.get("password");
            String principal = iam.authenticateLogin(login, password);
            if (principal != null && mfa.requiresMfa(IamIdentity.POOL_ID, principal)) {
                if (requestRef == null || requestRef.isBlank()) {
                    return html(400, page("HH IAM 登录", "<p>缺少授权请求。</p>"));
                }
                String ticket = mfa.createTicket(IamIdentity.POOL_ID, principal, "LOGIN", requestRef, now);
                return html(200, page("HH IAM 二次验证", mfaForm(requestRef, ticket, null)));
            }
            AuthorizationCode.AuthorizeOutcome outcome = iam.authorizationCode().completeLogin(
                    requestRef, login, password, now);
            return authorizeOutcome(outcome);
        } catch (AuthorizationCode.AuthorizationCodeException failure) {
            return html(400, page("登录失败", "<p>登录请求无效：" + esc(failure.errorCode().name()) + "</p>"));
        }
    }

    private static String mfaForm(String requestRef, String ticket, String error) {
        String banner = error == null ? "" : "<p style=\"color:#b91c1c;font-size:13px\">" + esc(error) + "</p>";
        return "<h1>二次验证</h1><p class=\"sub\">该账号已启用 TOTP 多因素认证，请输入验证器应用中的 6 位动态验证码。</p>"
                + "<div class=\"card\">" + banner + "<form method=\"post\" action=\"/oauth2/authorize\">"
                + "<input type=\"hidden\" name=\"request_ref\" value=\"" + esc(requestRef) + "\">"
                + "<input type=\"hidden\" name=\"mfa_ticket\" value=\"" + esc(ticket) + "\">"
                + "<label>动态验证码<input name=\"otp\" inputmode=\"numeric\" pattern=\"\\d{6}\" maxlength=\"6\" "
                + "autocomplete=\"one-time-code\" required autofocus></label>"
                + "<button type=\"submit\">验证并继续</button></form></div>";
    }

    private ResponseEntity<String> authorizeOutcome(AuthorizationCode.AuthorizeOutcome outcome) {
        if (outcome.redirected()) {
            return redirect(outcome.redirectUrl());
        }
        if (outcome.localError() != null) {
            return json(400, Map.of("error", outcome.localError()));
        }
        String body = "<div class=\"card\"><h2>登录</h2>" + outcome.formHtml() + "</div>";
        return html(200, page("HH IAM 登录", body));
    }

    @PostMapping(value = "/oauth2/token", consumes = MediaType.APPLICATION_FORM_URLENCODED_VALUE)
    public ResponseEntity<String> token(@RequestHeader(value = "Authorization", required = false) String auth,
                                        @RequestParam Map<String, String> form) {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable"));
        }
        Instant now = Instant.now();
        String grantType = form.get("grant_type");
        if ("refresh_token".equals(grantType)) {
            String[] client = clientCredentials(auth, form);
            String requestId = form.get("request_id");
            if (requestId == null || requestId.isBlank()) {
                requestId = UUID.randomUUID().toString();
            }
            Refresh.RefreshResponse rotated = iam.refresh().rotate(new Refresh.RotateCommand(
                    client[0], client[1], form.get("refresh_token"), requestId), now);
            if (rotated.body() != null && !rotated.body().isEmpty()) {
                return json(rotated.status(), rotated.body());
            }
            return json(rotated.status(), Map.of("error",
                    rotated.error() == null ? "invalid_grant" : rotated.error()));
        }
        if ("client_credentials".equals(grantType)) {
            String[] client = clientCredentials(auth, form);
            IamMachineIdentity.TokenResult result = machine.issueToken(client[0], client[1], form.get("scope"),
                    form.get("audience"), now);
            return json(result.status(), result.body() == null ? Map.of("error", "server_error") : result.body());
        }
        Tokens.TokenResponse response = iam.tokens().token(new Tokens.TokenRequest(auth, form), now);
        if (response.ok() && response.body() != null && response.body().containsKey("id_token")) {
            // 授权码换令牌成功后追加初始刷新令牌（H09 刷新族）
            iam.attachRefreshToken(response.body(), now);
        }
        if (response.body() != null && !response.body().isEmpty()) {
            return json(response.status(), response.body());
        }
        return json(response.status(), Map.of("error",
                response.error() == null ? "server_error" : response.error()));
    }

    @GetMapping("/oauth2/userinfo")
    public ResponseEntity<String> userinfo(
            @RequestHeader(value = "Authorization", required = false) String authorization) {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable"));
        }
        Tokens.UserInfoResponse response = iam.tokens().userInfo(authorization, Instant.now());
        if (response.body() != null && !response.body().isEmpty()) {
            return json(response.status(), response.body());
        }
        return json(response.status(), Map.of("error",
                response.error() == null ? "invalid_request" : response.error()));
    }

    /** 同源演示客户端：生成 PKCE，跳转授权端点。 */
    @GetMapping("/oauth2/demo")
    public ResponseEntity<String> demoStart() {
        if (!iam.ready()) {
            return html(503, page("HH IAM", "<p>IAM 未就绪</p>"));
        }
        IamIdentity.DemoStart start = iam.newDemoStart();
        String url = "/oauth2/authorize?app_id=" + enc(IamIdentity.CLIENT_APP_ID)
                + "&env=" + enc(IamIdentity.CLIENT_ENV)
                + "&entry_id=" + enc(IamIdentity.CLIENT_ENTRY_ID)
                + "&client_id=" + enc(IamIdentity.CLIENT_ID)
                + "&response_type=code"
                + "&redirect_uri=" + enc(iam.demoRedirectUri)
                + "&scope=" + enc("openid profile email")
                + "&state=" + enc(start.state())
                + "&nonce=" + enc(start.nonce())
                + "&code_challenge=" + enc(start.challenge())
                + "&code_challenge_method=S256"
                + "&pool_id=" + enc(IamIdentity.POOL_ID);
        return redirect(url);
    }

    /** 同源演示客户端回调：用授权码 + PKCE verifier 换取令牌并展示结果。 */
    @GetMapping("/oauth2/demo/callback")
    public ResponseEntity<String> demoCallback(@RequestParam(value = "code", required = false) String code,
                                               @RequestParam(value = "state", required = false) String state,
                                               @RequestParam(value = "error", required = false) String error) {
        if (!iam.ready()) {
            return html(503, page("HH IAM", "<p>IAM 未就绪</p>"));
        }
        if (error != null) {
            return html(400, page("登录未完成", "<p>授权端点返回错误：" + esc(error) + "</p>"));
        }
        String verifier = iam.consumeVerifier(state);
        if (verifier == null || code == null) {
            return html(400, page("登录未完成", "<p>state 无效或缺少授权码。</p>"));
        }
        Map<String, String> form = new LinkedHashMap<>();
        form.put("grant_type", "authorization_code");
        form.put("client_id", IamIdentity.CLIENT_ID);
        form.put("client_secret", IamIdentity.CLIENT_SECRET);
        form.put("code", code);
        form.put("redirect_uri", iam.demoRedirectUri);
        form.put("code_verifier", verifier);
        Tokens.TokenResponse token = iam.tokens().token(new Tokens.TokenRequest(null, form), Instant.now());
        if (!token.ok() || token.body() == null) {
            return html(400, page("登录未完成", "<p>换取令牌失败：" + esc(String.valueOf(token.error())) + "</p>"));
        }
        iam.attachRefreshToken(token.body(), Instant.now());
        String accessToken = String.valueOf(token.body().get("access_token"));
        String idToken = String.valueOf(token.body().get("id_token"));
        String refreshToken = String.valueOf(token.body().getOrDefault("refresh_token", ""));
        Tokens.UserInfoResponse info = iam.tokens().userInfo("Bearer " + accessToken, Instant.now());
        String body = "<h1>登录成功</h1>"
                + "<div class=\"card\"><h2>用户信息（/oauth2/userinfo）</h2><pre>" + esc(pretty(info.body())) + "</pre></div>"
                + "<div class=\"card\"><h2>ID Token 载荷</h2><pre>" + esc(jwtPayload(idToken)) + "</pre></div>"
                + "<div class=\"card\"><h2>令牌摘要</h2><pre>"
                + "access_token: " + esc(accessToken.length() > 48 ? accessToken.substring(0, 48) + "…" : accessToken) + "\n"
                + "id_token:     " + esc(idToken.length() > 48 ? idToken.substring(0, 48) + "…" : idToken) + "\n"
                + "refresh_token:" + esc(refreshToken.isBlank() ? "（未签发）" : (refreshToken.length() > 24 ? refreshToken.substring(0, 24) + "…" : refreshToken)) + "\n"
                + "scope:        " + esc(String.valueOf(token.body().get("scope"))) + "\n"
                + "expires_in:   " + esc(String.valueOf(token.body().get("expires_in"))) + " 秒"
                + "</pre></div><p><a href=\"/\">返回首页</a></p>";
        return html(200, page("HH IAM 登录成功", body));
    }

    /** RFC 7009 令牌撤销：客户端认证后按 JWT 的 jti 吊销访问令牌，幂等返回 200。 */
    @PostMapping(value = "/oauth2/revoke", consumes = MediaType.APPLICATION_FORM_URLENCODED_VALUE)
    public ResponseEntity<String> revoke(@RequestHeader(value = "Authorization", required = false) String authorization,
                                         @RequestParam Map<String, String> form) {
        if (!iam.ready()) {
            return json(503, Map.of("error", "iam_unavailable"));
        }
        String[] client = clientCredentials(authorization, form);
        if (!IamIdentity.validClientCredentials(client[0], client[1])) {
            return json(401, Map.of("error", "invalid_client"));
        }
        String jti = jwtClaim(form.get("token"), "jti");
        if (jti != null && !jti.isBlank()) {
            iam.tokens().revoke(new Tokens.RevocationRequest(IamIdentity.POOL_ID, "JTI", jti, null, "CLIENT_REVOKE"),
                    Instant.now());
        }
        return json(200, Map.of());
    }

    /** 单点退出：吊销主体名下令牌与管理台会话，清理 Cookie，可按白名单跳转回业务入口。 */
    @GetMapping("/oauth2/end-session")
    public ResponseEntity<String> endSession(
            @RequestParam(value = "id_token_hint", required = false) String idTokenHint,
            @RequestParam(value = "post_logout_redirect_uri", required = false) String postLogoutRedirectUri,
            @CookieValue(value = IamPortalSession.COOKIE_NAME, required = false) String sessionToken) {
        if (!iam.ready()) {
            return html(503, page("HH IAM", "<p>IAM 未就绪</p>"));
        }
        Instant now = Instant.now();
        String subject = jwtClaim(idTokenHint, "sub");
        if (subject != null && !subject.isBlank()) {
            iam.revokePrincipalTokens(IamIdentity.POOL_ID, subject, "END_SESSION", now);
            portalSessions.revokeAll(IamIdentity.POOL_ID, subject, "END_SESSION", now);
        }
        portalSessions.revoke(sessionToken, "END_SESSION", now);
        ResponseCookie cleared = ResponseCookie.from(IamPortalSession.COOKIE_NAME, "").httpOnly(true).secure(true)
                .sameSite("Lax").path("/").maxAge(0).build();
        String target = safePostLogout(postLogoutRedirectUri) ? postLogoutRedirectUri : "/";
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, target)
                .header(HttpHeaders.SET_COOKIE, cleared.toString()).build();
    }

    // ---------- 辅助 ----------

    private static String[] clientCredentials(String authorization, Map<String, String> form) {
        if (authorization != null && authorization.regionMatches(true, 0, "Basic ", 0, 6)) {
            try {
                String decoded = new String(Base64.getDecoder().decode(authorization.substring(6).trim()),
                        StandardCharsets.UTF_8);
                int colon = decoded.indexOf(':');
                if (colon >= 0) {
                    return new String[]{decoded.substring(0, colon), decoded.substring(colon + 1)};
                }
            } catch (RuntimeException ignored) {
                // Basic 头解析失败时退回表单凭据
            }
        }
        return new String[]{form.get("client_id"), form.get("client_secret")};
    }

    /** 从 JWT 载荷中提取字符串声明（不验签，仅用于取 jti / sub 定位撤销对象）。 */
    private static String jwtClaim(String jwt, String name) {
        if (jwt == null || jwt.isBlank()) {
            return null;
        }
        String[] parts = jwt.split("\\.");
        if (parts.length < 2) {
            return null;
        }
        try {
            String payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
            java.util.regex.Matcher matcher = java.util.regex.Pattern
                    .compile("\"" + java.util.regex.Pattern.quote(name) + "\"\\s*:\\s*\"([^\"]*)\"").matcher(payload);
            return matcher.find() ? matcher.group(1) : null;
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private static boolean safePostLogout(String target) {
        if (target == null || target.isBlank()) {
            return false;
        }
        if (target.startsWith("/") && !target.startsWith("//")) {
            return true;
        }
        try {
            URI uri = URI.create(target);
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getHost() != null
                    && Set.of("iam.hahasakura.com", "auth.hahasakura.com", "admin.hahasakura.com")
                    .contains(uri.getHost().toLowerCase(java.util.Locale.ROOT));
        } catch (RuntimeException failure) {
            return false;
        }
    }

    private static String pick(Map<String, String> params, String... names) {
        for (String name : names) {
            if (params.containsKey(name)) {
                return params.get(name);
            }
        }
        return null;
    }

    private static ResponseEntity<String> redirect(String location) {
        return ResponseEntity.status(302).header(HttpHeaders.LOCATION, URI.create(location).toString()).build();
    }

    private static ResponseEntity<String> html(int status, String body) {
        return ResponseEntity.status(status).contentType(HTML).body(body);
    }

    private static ResponseEntity<String> json(int status, Object body) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(json(body));
    }

    private static String page(String title, String body) {
        return "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                + "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>" + esc(title) + "</title>"
                + "<style>body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#f3f5f8;color:#16202c;"
                + "margin:0;padding:40px 16px}main{max-width:760px;margin:0 auto}h1{font-size:24px;margin:0 0 6px}"
                + ".sub{color:#5b6875;margin:0 0 20px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;"
                + "padding:18px 22px;margin:0 0 16px;box-shadow:0 1px 2px rgba(15,23,42,.04)}h2{font-size:16px;margin:0 0 10px}"
                + "ul{margin:0;padding-left:20px;line-height:1.9}pre{background:#0f172a;color:#e2e8f0;border-radius:8px;"
                + "padding:12px 14px;overflow:auto;font-size:12.5px;line-height:1.5}label{display:block;margin:10px 0;"
                + "font-size:14px}input{display:block;width:100%;max-width:320px;margin-top:4px;padding:8px 10px;"
                + "border:1px solid #cbd5e1;border-radius:6px;font-size:14px;box-sizing:border-box}button,.btn{display:inline-block;"
                + "background:#1664ff;color:#fff;border:0;border-radius:6px;padding:9px 16px;font-size:14px;"
                + "text-decoration:none;cursor:pointer}a{color:#1664ff}.muted{color:#5b6875;font-size:13px}</style></head>"
                + "<body><main>" + body + "</main></body></html>";
    }

    private static String esc(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }

    private static String enc(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }

    private static String jwtPayload(String jwt) {
        try {
            String[] parts = jwt.split("\\.");
            if (parts.length < 2) {
                return jwt;
            }
            byte[] decoded = Base64.getUrlDecoder().decode(parts[1]);
            return new String(decoded, StandardCharsets.UTF_8);
        } catch (RuntimeException failure) {
            return jwt;
        }
    }

    private static String pretty(Object value) {
        StringBuilder out = new StringBuilder();
        writeJson(value, out, 0);
        return out.toString();
    }

    private static String json(Object value) {
        StringBuilder out = new StringBuilder();
        writeJson(value, out, -1);
        return out.toString();
    }

    private static void writeJson(Object value, StringBuilder out, int indent) {
        if (value == null) {
            out.append("null");
        } else if (value instanceof Map<?, ?> map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                if (indent >= 0) {
                    out.append('\n').append("  ".repeat(indent + 1));
                }
                writeJsonString(String.valueOf(entry.getKey()), out);
                out.append(indent >= 0 ? ": " : ":");
                writeJson(entry.getValue(), out, indent >= 0 ? indent + 1 : -1);
            }
            if (indent >= 0 && !map.isEmpty()) {
                out.append('\n').append("  ".repeat(indent));
            }
            out.append('}');
        } else if (value instanceof List<?> list) {
            out.append('[');
            for (int i = 0; i < list.size(); i++) {
                if (i > 0) {
                    out.append(',');
                }
                writeJson(list.get(i), out, -1);
            }
            out.append(']');
        } else if (value instanceof Number || value instanceof Boolean) {
            out.append(value);
        } else {
            writeJsonString(String.valueOf(value), out);
        }
    }

    private static void writeJsonString(String text, StringBuilder out) {
        out.append('"');
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                case '\n' -> out.append("\\n");
                case '\r' -> out.append("\\r");
                case '\t' -> out.append("\\t");
                default -> {
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        out.append('"');
    }
}
