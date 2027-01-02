package hh.boot.identity;

import hh.authorizationcode.application.AuthorizationCode;
import hh.credentials.application.Credentials;
import hh.directory.application.DirectoryService;
import hh.refresh.application.Refresh;
import hh.tokens.application.RsaJwtSigner;
import hh.tokens.application.Tokens;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * IAM 运行装配（装配切片）：把 H06 授权码、H07 令牌、H03 凭据接到 hh-server 的 HTTP 入口。
 *
 * <p>数据库连接来自环境变量 HH_DATABASE_URL（postgresql://user:pass@host:port/db），表结构由平台迁移脚本预先创建。
 * 池、客户端与演示主体为本地演示种子；RSA 签名密钥持久化在 iam_keys.signing_key（重启与多副本共用）；
 * 令牌有效期的会话存活校验仍为演示实现，后续由 H05/P02 等服务的正式装配替换。</p>
 */
@Component
public class IamIdentity {
    private static final Logger log = LoggerFactory.getLogger(IamIdentity.class);
    private static final SecureRandom RANDOM = new SecureRandom();

    public static final String POOL_ID = "default";
    /** 规范 IAM 域：issuer 与发现文档统一使用 iam.hahasakura.com。 */
    public static final String POOL_ISSUER = "https://iam.hahasakura.com";
    public static final String RESOURCE_AUDIENCE = "https://admin.hahasakura.com";
    public static final String CLIENT_ID = "sandbox-web";
    public static final String CLIENT_SECRET = "hh-demo-client-secret-2027";
    public static final String CLIENT_SECRET_SALT = "hh-demo-salt";
    public static final String CLIENT_APP_ID = "sandbox-web";
    public static final String CLIENT_ENV = "main";
    public static final String CLIENT_ENTRY_ID = "admin";
    public static final String KID = "hh-iam-k1";
    public static final String ADMIN_PRINCIPAL = "admin";
    public static final String SCHEMA_TOKENS = "iam_tokens";
    public static final String SCHEMA_AUTHCODE = "iam_authcode";
    public static final String SCHEMA_CREDENTIALS = "iam_cred";
    public static final String SCHEMA_REFRESH = "iam_refresh";

    /** 登录演示回调地址：固定指向 auth 域名下的同源回调。 */
    public final String demoRedirectUri = POOL_ISSUER + "/oauth2/demo/callback";
    /** BFF 服务端回调地址：/v1/auth/start 发起、/v1/auth/callback 换取令牌并建立会话。 */
    public final String bffRedirectUri = POOL_ISSUER + "/v1/auth/callback";

    private boolean ready;
    private String startupError;
    private Tokens tokens;
    private AuthorizationCode authorizationCode;
    private Credentials credentials;
    private Refresh refresh;
    private RsaJwtSigner signer;
    private final IamDirectoryConsole directory;
    private final Map<String, String> demoVerifiers = new ConcurrentHashMap<>();

    public IamIdentity(@Value("${hh.database.url:}") String databaseUrl,
                       @Value("${hh.iam.admin-password:HhAdmin#2027!}") String adminPassword,
                       IamDirectoryConsole directoryConsole) {
        this.directory = directoryConsole;
        try {
            String[] db = parseDatabaseUrl(databaseUrl);
            if (db == null) {
                startupError = "HH_DATABASE_URL 未配置";
                return;
            }
            String jdbcUrl = db[0];
            String dbUser = db[1];
            String dbPassword = db[2];

            IamKeyStore.LoadedKey key = IamKeyStore.loadOrCreate(jdbcUrl, dbUser, dbPassword, POOL_ID, KID,
                    POOL_ISSUER, RESOURCE_AUDIENCE);
            RsaJwtSigner signer = new RsaJwtSigner(List.of(
                    new RsaJwtSigner.PoolKey(POOL_ID, POOL_ISSUER, RESOURCE_AUDIENCE, key.kid(), key.keyPair())));
            this.signer = signer;
            credentials = Credentials.of(jdbcUrl, dbUser, dbPassword, SCHEMA_CREDENTIALS,
                    Credentials.CredentialPolicy.defaults());
            Set<String> registeredScopes = Set.of("openid", "profile", "email");
            Set<String> registeredRedirects = Set.of(demoRedirectUri, bffRedirectUri);

            Tokens.ClientRegistryPort tokenRegistry = clientId -> CLIENT_ID.equals(clientId)
                    ? new Tokens.ClientCredential(CLIENT_ID, POOL_ID, POOL_ISSUER, "CONFIDENTIAL", CLIENT_SECRET_SALT,
                    Tokens.secretHash(CLIENT_SECRET_SALT, CLIENT_SECRET), registeredScopes, registeredRedirects)
                    : null;

            authorizationCode = AuthorizationCode.of(jdbcUrl, dbUser, dbPassword, SCHEMA_AUTHCODE,
                    (appId, env, entryId) -> (CLIENT_APP_ID.equals(appId) && CLIENT_ENV.equals(env)
                            && CLIENT_ENTRY_ID.equals(entryId))
                            ? new AuthorizationCode.ClientInfo(appId, env, entryId, CLIENT_ID, "CONFIDENTIAL",
                            List.of(demoRedirectUri, bffRedirectUri), List.of("authorization_code"),
                            List.of("openid", "profile", "email"), List.of(POOL_ID), POOL_ISSUER)
                            : null,
                    this::authenticate);

            Tokens.CodeExchangePort codeExchange = (clientId, redirectUri, code, codeVerifier, now) -> {
                try {
                    AuthorizationCode.CodeGrant grant = authorizationCode.exchangeCode(
                            clientId, code, redirectUri, codeVerifier, now);
                    return new Tokens.RedeemedCode(grant.principalId(), grant.poolId(), grant.clientId(),
                            grant.redirectUri(), grant.scope(), grant.nonce(),
                            sessionRef(grant.poolId(), grant.principalId()), grant.issuer());
                } catch (AuthorizationCode.AuthorizationCodeException failure) {
                    throw new Tokens.CodeRejected(failure.errorCode().name());
                }
            };
            Tokens.SessionPort sessions = (poolId, principalId, sessionRef, now) -> new Tokens.SessionState(
                    true, true,
                    sessionRef == null || sessionRef.isBlank() ? sessionRef(poolId, principalId) : sessionRef,
                    now.minusSeconds(60));
            tokens = Tokens.of(jdbcUrl, dbUser, dbPassword, SCHEMA_TOKENS, tokenRegistry, codeExchange,
                    sessions, this::claimsFor, signer);
            Refresh.ClientCredential refreshClient = new Refresh.ClientCredential(CLIENT_ID, POOL_ID,
                    CLIENT_SECRET_SALT, Refresh.secretHash(CLIENT_SECRET_SALT, CLIENT_SECRET), true);
            refresh = Refresh.of(jdbcUrl, dbUser, dbPassword, SCHEMA_REFRESH,
                    clientId -> CLIENT_ID.equals(clientId) ? refreshClient : null, tokens,
                    Refresh.Config.of(Duration.ofDays(30), Duration.ofDays(90), Duration.ofSeconds(30),
                            Duration.ofDays(30)));

            seedAdmin(adminPassword);
            ready = true;
            log.info("IAM 装配就绪：pool={} issuer={} 客户端={}", POOL_ID, POOL_ISSUER, CLIENT_ID);
        } catch (RuntimeException | Error failure) {
            startupError = failure.getClass().getSimpleName() + ": " + failure.getMessage();
            log.warn("IAM 装配未启用：{}", startupError);
        }
    }

    public boolean ready() {
        return ready;
    }

    public String startupError() {
        return startupError;
    }

    public Tokens tokens() {
        return tokens;
    }

    public AuthorizationCode authorizationCode() {
        return authorizationCode;
    }

    public Refresh refresh() {
        return refresh;
    }

    /** RS256 签名器（同源 JWKS 发布同一把密钥）；供机器身份签发访问令牌复用。 */
    public RsaJwtSigner signer() {
        return signer;
    }

    /** 授权码换令牌成功后为响应追加初始刷新令牌（H09）：refresh_token 绑定池/客户端/主体/授权范围/会话引用。 */
    public void attachRefreshToken(Map<String, Object> body, Instant now) {
        if (!ready || refresh == null || body == null) {
            return;
        }
        String idToken = String.valueOf(body.getOrDefault("id_token", ""));
        String subject = jwtClaim(idToken, "sub");
        if (subject == null || subject.isBlank()) {
            return;
        }
        String scope = body.get("scope") == null ? "openid profile email" : String.valueOf(body.get("scope"));
        try {
            Refresh.InitialGrant grant = refresh.issueInitial(POOL_ID, subject, CLIENT_ID, scope,
                    sessionRef(POOL_ID, subject), now);
            body.put("refresh_token", grant.refreshToken());
            body.put("refresh_expires_in", Math.max(0L, Duration.between(now, grant.expiresAt()).getSeconds()));
        } catch (RuntimeException failure) {
            log.warn("IAM 初始刷新令牌签发失败：{}", failure.getMessage());
        }
    }

    /** 从 JWT 载荷中提取字符串声明（不验签，仅用于取刚签发令牌的 sub 等定位标识）。 */
    static String jwtClaim(String jwt, String name) {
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

    /** 管理台登录：校验本地账号密码，成功返回主体标识，失败返回 null。 */
    public String authenticateLogin(String loginName, String rawPassword) {
        if (!ready) {
            return null;
        }
        return authenticate(POOL_ID, loginName, rawPassword);
    }

    /** 主体展示名：优先取目录成员显示名，默认管理台管理员为「平台管理员」。 */
    public String displayName(String poolId, String principalId) {
        if (directory != null && directory.ready()) {
            for (DirectoryService.MemberView member : directory.members(IamDirectoryConsole.DEMO_TENANT)) {
                if (member.poolId().equals(poolId) && member.principalId().equals(principalId)) {
                    return member.displayName();
                }
            }
        }
        if (POOL_ID.equals(poolId) && ADMIN_PRINCIPAL.equals(principalId)) {
            return "平台管理员";
        }
        return principalId;
    }

    /** 密码设置结果：用于管理台提示与吊销该主体旧会话/令牌。 */
    public record PasswordChanged(String poolId, String principalId, String displayName) {
    }

    /**
     * 管理台为成员设置/重置密码（H03 凭据）：凭据不存在时走首次设密，已存在时走管理员重置；
     * 密码策略（长度≥12 等）由 Credentials 校验，违反时抛出 CredentialsException。
     */
    public PasswordChanged setPassword(String tenantId, String memberId, String rawPassword) {
        if (!ready) {
            throw new IllegalStateException("IAM 未就绪：" + startupError);
        }
        DirectoryService.MemberView member = null;
        for (DirectoryService.MemberView candidate : directory.members(tenantId)) {
            if (candidate.memberId().equals(memberId)) {
                member = candidate;
                break;
            }
        }
        if (member == null) {
            throw new IllegalArgumentException("成员不存在：" + memberId);
        }
        if (!"ACTIVE".equals(member.status())) {
            throw new IllegalArgumentException("成员已停用，不能设置密码");
        }
        if (rawPassword == null || rawPassword.isBlank()) {
            throw new IllegalArgumentException("密码不能为空");
        }
        String poolId = member.poolId();
        String principalId = member.principalId();
        Instant now = Instant.now();
        Credentials.Caller caller = Credentials.Caller.of("console-admin", poolId, "credential:admin");
        // 先在签发重置资格前校验密码策略，避免弱密码导致既有凭据被置为 RESET_REQUIRED
        credentials.validatePasswordPolicy(poolId, principalId, rawPassword);
        boolean exists;
        try {
            credentials.getCredential(poolId, principalId);
            exists = true;
        } catch (Credentials.CredentialsException missing) {
            if (missing.errorCode() != Credentials.ErrorCode.NOT_FOUND) {
                throw missing;
            }
            exists = false;
        }
        if (exists) {
            Credentials.IssuedGrant grant = credentials.issueResetGrant(poolId, principalId, caller,
                    Duration.ofMinutes(10), now);
            credentials.completeReset(poolId, principalId, grant.token(), rawPassword, now);
        } else {
            Credentials.IssuedGrant grant = credentials.issueInitialGrant(poolId, principalId, caller,
                    Duration.ofMinutes(10), now);
            credentials.completeInitial(poolId, principalId, grant.token(), rawPassword, now);
        }
        return new PasswordChanged(poolId, principalId, member.displayName());
    }

    /** 按主体吊销本池已签发的 OIDC 令牌（会话引用 sess:pool:principal）与刷新令牌族。 */
    public void revokePrincipalTokens(String poolId, String principalId, String reason, Instant now) {
        if (!ready || tokens == null) {
            return;
        }
        tokens.revoke(new Tokens.RevocationRequest(poolId, "SESSION", sessionRef(poolId, principalId), null, reason), now);
        if (refresh != null) {
            try {
                refresh.logout(poolId, principalId, now);
            } catch (RuntimeException failure) {
                log.warn("IAM 刷新令牌族吊销失败：{}", failure.getMessage());
            }
        }
    }

    /** 常量时间比对演示客户端凭据，用于 /oauth2/revoke 的客户端认证。 */
    public static boolean validClientCredentials(String clientId, String clientSecret) {
        if (clientId == null || clientSecret == null) {
            return false;
        }
        return MessageDigest.isEqual(CLIENT_ID.getBytes(StandardCharsets.UTF_8), clientId.getBytes(StandardCharsets.UTF_8))
                && MessageDigest.isEqual(CLIENT_SECRET.getBytes(StandardCharsets.UTF_8),
                clientSecret.getBytes(StandardCharsets.UTF_8));
    }

    /** 解析 postgresql://user:pass@host:port/db?params 形式的环境连接串为 JDBC 参数。 */
    static String[] parseDatabaseUrl(String url) {
        if (url == null || url.isBlank()) {
            return null;
        }
        String text = url.trim();
        if (text.startsWith("jdbc:")) {
            return null;
        }
        int scheme = text.indexOf("://");
        if (scheme < 0) {
            return null;
        }
        String rest = text.substring(scheme + 3);
        int at = rest.lastIndexOf('@');
        int slash = rest.indexOf('/', at + 1);
        if (at < 0 || slash < 0) {
            return null;
        }
        String userinfo = rest.substring(0, at);
        int colon = userinfo.indexOf(':');
        String user = colon < 0 ? userinfo : userinfo.substring(0, colon);
        String pass = colon < 0 ? "" : userinfo.substring(colon + 1);
        String hostPort = rest.substring(at + 1, slash);
        String dbAndQuery = rest.substring(slash + 1);
        String jdbc = "jdbc:postgresql://" + hostPort + "/" + dbAndQuery;
        return new String[]{jdbc, URLDecoder.decode(user, StandardCharsets.UTF_8),
                URLDecoder.decode(pass, StandardCharsets.UTF_8)};
    }

    private void seedAdmin(String adminPassword) {
        try {
            credentials.getCredential(POOL_ID, ADMIN_PRINCIPAL);
            return;
        } catch (Credentials.CredentialsException missing) {
            if (missing.errorCode() != Credentials.ErrorCode.NOT_FOUND) {
                throw missing;
            }
        }
        Instant now = Instant.now();
        Credentials.Caller caller = Credentials.Caller.of("iam-seed", POOL_ID, "credential:admin");
        Credentials.IssuedGrant grant = credentials.issueInitialGrant(POOL_ID, ADMIN_PRINCIPAL, caller,
                Duration.ofMinutes(10), now);
        credentials.completeInitial(POOL_ID, ADMIN_PRINCIPAL, grant.token(), adminPassword, now);
        log.info("IAM 演示主体凭据已初始化：principal={}", ADMIN_PRINCIPAL);
    }

    private String authenticate(String poolId, String loginName, String rawPassword) {
        if (!POOL_ID.equals(poolId) || loginName == null || rawPassword == null) {
            return null;
        }
        String normalized = loginName.trim().toLowerCase(java.util.Locale.ROOT);
        String principal = null;
        if ("admin".equals(normalized)) {
            principal = ADMIN_PRINCIPAL;
        } else if (directory != null && directory.ready()) {
            // 普通成员使用目录中的主体标识（principal_id）作为登录名，仅 ACTIVE 成员允许登录
            for (DirectoryService.MemberView member : directory.members(IamDirectoryConsole.DEMO_TENANT)) {
                if (member.poolId().equals(poolId) && "ACTIVE".equals(member.status())
                        && member.principalId().equalsIgnoreCase(normalized)) {
                    principal = member.principalId();
                    break;
                }
            }
        }
        if (principal == null) {
            return null;
        }
        try {
            Credentials.AuthOutcome outcome = credentials.authenticate(poolId, principal, rawPassword, Instant.now());
            return outcome.authenticated() ? principal : null;
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private Map<String, Object> claimsFor(String poolId, String principalId) {
        Map<String, Object> claims = new LinkedHashMap<>();
        String name = displayName(poolId, principalId);
        if (POOL_ID.equals(poolId) && name != null && !name.isBlank()) {
            claims.put("name", name);
            claims.put("preferred_username", principalId);
            claims.put("email", principalId + "@hahasakura.com");
            claims.put("email_verified", true);
        }
        return claims;
    }

    public static String sessionRef(String poolId, String principalId) {
        return "sess:" + poolId + ":" + principalId;
    }

    // ---------- 登录演示（同源 PKCE 演示客户端） ----------

    public record DemoStart(String state, String nonce, String challenge) {
    }

    public DemoStart newDemoStart() {
        byte[] verifierBytes = new byte[32];
        RANDOM.nextBytes(verifierBytes);
        String verifier = b64(verifierBytes);
        String challenge = challengeOf(verifier);
        byte[] stateBytes = new byte[16];
        RANDOM.nextBytes(stateBytes);
        String state = b64(stateBytes);
        byte[] nonceBytes = new byte[16];
        RANDOM.nextBytes(nonceBytes);
        if (demoVerifiers.size() > 1000) {
            demoVerifiers.clear();
        }
        demoVerifiers.put(state, verifier);
        return new DemoStart(state, b64(nonceBytes), challenge);
    }

    public String consumeVerifier(String state) {
        return state == null ? null : demoVerifiers.remove(state);
    }

    public static String challengeOf(String verifier) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.US_ASCII));
            return b64(digest);
        } catch (Exception failure) {
            throw new IllegalStateException("sha-256 unavailable", failure);
        }
    }

    private static String b64(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
