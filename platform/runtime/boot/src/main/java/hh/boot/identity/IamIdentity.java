package hh.boot.identity;

import hh.authorizationcode.application.AuthorizationCode;
import hh.credentials.application.Credentials;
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
 * 池、客户端与演示主体为本地演示种子；签名密钥为进程内 RSA（重启轮换）；会话存活校验为演示实现，
 * 后续由 H01/H04/H05/P02 等服务的正式装配替换。</p>
 */
@Component
public class IamIdentity {
    private static final Logger log = LoggerFactory.getLogger(IamIdentity.class);
    private static final SecureRandom RANDOM = new SecureRandom();

    public static final String POOL_ID = "default";
    public static final String POOL_ISSUER = "https://auth.hahasakura.com";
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

    /** 登录演示回调地址：固定指向 auth 域名下的同源回调。 */
    public final String demoRedirectUri = POOL_ISSUER + "/oauth2/demo/callback";

    private boolean ready;
    private String startupError;
    private Tokens tokens;
    private AuthorizationCode authorizationCode;
    private Credentials credentials;
    private final Map<String, String> demoVerifiers = new ConcurrentHashMap<>();

    public IamIdentity(@Value("${hh.database.url:}") String databaseUrl,
                       @Value("${hh.iam.admin-password:HhAdmin#2027!}") String adminPassword) {
        try {
            String[] db = parseDatabaseUrl(databaseUrl);
            if (db == null) {
                startupError = "HH_DATABASE_URL 未配置";
                return;
            }
            String jdbcUrl = db[0];
            String dbUser = db[1];
            String dbPassword = db[2];

            RsaJwtSigner signer = new RsaJwtSigner(List.of(
                    RsaJwtSigner.generate(POOL_ID, POOL_ISSUER, RESOURCE_AUDIENCE, KID)));
            credentials = Credentials.of(jdbcUrl, dbUser, dbPassword, SCHEMA_CREDENTIALS,
                    Credentials.CredentialPolicy.defaults());
            Set<String> registeredScopes = Set.of("openid", "profile", "email");
            Set<String> registeredRedirects = Set.of(demoRedirectUri);

            Tokens.ClientRegistryPort tokenRegistry = clientId -> CLIENT_ID.equals(clientId)
                    ? new Tokens.ClientCredential(CLIENT_ID, POOL_ID, POOL_ISSUER, "CONFIDENTIAL", CLIENT_SECRET_SALT,
                    Tokens.secretHash(CLIENT_SECRET_SALT, CLIENT_SECRET), registeredScopes, registeredRedirects)
                    : null;

            authorizationCode = AuthorizationCode.of(jdbcUrl, dbUser, dbPassword, SCHEMA_AUTHCODE,
                    (appId, env, entryId) -> (CLIENT_APP_ID.equals(appId) && CLIENT_ENV.equals(env)
                            && CLIENT_ENTRY_ID.equals(entryId))
                            ? new AuthorizationCode.ClientInfo(appId, env, entryId, CLIENT_ID, "CONFIDENTIAL",
                            List.of(demoRedirectUri), List.of("authorization_code"),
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
        String principal = switch (loginName.trim().toLowerCase(java.util.Locale.ROOT)) {
            case "admin" -> ADMIN_PRINCIPAL;
            default -> null;
        };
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
        if (POOL_ID.equals(poolId) && ADMIN_PRINCIPAL.equals(principalId)) {
            claims.put("name", "平台管理员");
            claims.put("preferred_username", "admin");
            claims.put("email", "admin@hahasakura.com");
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
