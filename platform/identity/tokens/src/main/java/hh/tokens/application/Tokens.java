package hh.tokens.application;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * H07 令牌域：机密客户端认证、授权码换令牌（ID Token + 访问令牌）、用户信息与撤销端口。
 * 通过公开端口消费 H06 授权码与校验会话存活，不直接改写其他聚合；令牌权威状态保存于本域 PostgreSQL 表。
 */
public final class Tokens implements AccessTokenPort {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]{0,62}$");
    private static final Pattern SCOPE_TOKEN = Pattern.compile("^[A-Za-z0-9_.:-]{1,64}$");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Duration ID_TOKEN_TTL = Duration.ofSeconds(300);
    private static final Duration ACCESS_TOKEN_TTL = Duration.ofSeconds(600);
    private static final String RESOURCE_SERVER_AUDIENCE_FALLBACK = "hh-api";
    /** 访问令牌必填身份声明：用户池标识，来自签发端可信客户端登记，不来自浏览器。 */
    public static final String CLAIM_POOL = "pool";

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final ClientRegistryPort registry;
    private final CodeExchangePort codeExchange;
    private final SessionPort sessions;
    private final UserClaimsPort userClaims;
    private final SignerPort signer;

    /** 机密客户端登记视图：仅为 CONFIDENTIAL 客户端签发令牌，密钥仅保存加盐 SHA-256 摘要。 */
    public record ClientCredential(String clientId, String poolId, String issuer, String kind, String secretSalt,
                                   String secretHash, Set<String> registeredScopes, Set<String> redirectUris) {
        public boolean confidential() {
            return "CONFIDENTIAL".equals(kind);
        }

        public boolean matchesSecret(String candidate) {
            if (candidate == null || secretHash == null || secretSalt == null) {
                return false;
            }
            byte[] actual = Tokens.secretHash(secretSalt, candidate).getBytes(StandardCharsets.UTF_8);
            byte[] expected = secretHash.getBytes(StandardCharsets.UTF_8);
            return MessageDigest.isEqual(actual, expected);
        }
    }

    /** 机密客户端登记端口：按 client_id 返回客户端凭据、池、issuer 与注册范围。 */
    public interface ClientRegistryPort {
        ClientCredential find(String clientId);
    }

    /** 授权码消费端口（由 H06 授权码服务实现）：成功返回绑定主体/池/客户端/范围/nonce。 */
    public interface CodeExchangePort {
        RedeemedCode redeem(String clientId, String redirectUri, String code, String codeVerifier, Instant now)
                throws CodeRejected;
    }

    public record RedeemedCode(String principalId, String poolId, String clientId, String redirectUri, String scope,
                               String nonce, String sessionRef, String issuer) {
    }

    /** 授权码被拒原因（枚举名即脱敏后的拒绝矩阵维度）。 */
    public static final class CodeRejected extends Exception {
        private final String reason;

        public CodeRejected(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    /** 会话存活端口：签发前校验全局会话与主体状态，停用主体不能凭旧会话换取新令牌。 */
    public interface SessionPort {
        SessionState check(String poolId, String principalId, String sessionRef, Instant now);
    }

    public record SessionState(boolean sessionAlive, boolean subjectActive, String sessionRef, Instant authTime) {
    }

    /** 用户信息声明端口：按池与主体返回 profile/email 字段，不包含业务角色。 */
    public interface UserClaimsPort {
        Map<String, Object> load(String poolId, String principalId);
    }

    /** 令牌签名端口：签发 RS256 JWT 并提供发现文档与 JWKS 所需元数据。 */
    public interface SignerPort {
        String sign(String poolId, String tokenUse, Map<String, Object> claims);

        VerifiedJwt verify(String jwt);

        boolean knowsPool(String poolId);

        String issuer(String poolId);

        String resourceAudience(String poolId);

        String kid(String poolId);

        String alg(String poolId);

        Map<String, Object> publicJwk(String poolId);
    }

    public record VerifiedJwt(boolean valid, String poolId, String failure, Map<String, Object> header,
                              Map<String, Object> claims) {
        static VerifiedJwt invalid(String failure) {
            return new VerifiedJwt(false, null, failure, Map.of(), Map.of());
        }
    }

    public record TokenRequest(String authorizationHeader, Map<String, String> form) {
    }

    public record TokenResponse(int status, Map<String, Object> body, String error) {
        public boolean ok() {
            return status == 200;
        }
    }

    public record UserInfoResponse(int status, Map<String, Object> body, String error) {
        public boolean ok() {
            return status == 200;
        }
    }

    /** 撤销请求：by 支持 JTI / SESSION / SUBJECT_CLIENT。 */
    public record RevocationRequest(String poolId, String by, String value, String clientId, String reason) {
    }

    public record RevocationResult(int matched, int revoked, int alreadyRevoked) {
    }

    public record MigrationResult(String schema, String target, int applied, int historyRows) {
    }

    private Tokens(String jdbcUrl, String user, String password, String schema, ClientRegistryPort registry,
                   CodeExchangePort codeExchange, SessionPort sessions, UserClaimsPort userClaims, SignerPort signer) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.registry = registry;
        this.codeExchange = codeExchange;
        this.sessions = sessions;
        this.userClaims = userClaims;
        this.signer = signer;
    }

    public static Tokens of(String jdbcUrl, String user, String password, String schema,
                            ClientRegistryPort registry, CodeExchangePort codeExchange, SessionPort sessions,
                            UserClaimsPort userClaims, SignerPort signer) {
        return new Tokens(jdbcUrl, user, password, schema, registry, codeExchange, sessions, userClaims, signer);
    }

    /** 计算客户端密钥摘要：sha256(salt + ':' + secret)。 */
    public static String secretHash(String salt, String secret) {
        return sha256Hex(salt + ":" + secret);
    }

    // ---------- OI04：POST /oauth2/token ----------

    /** 表单换码：机密客户端认证 → 消费授权码 → 校验会话存活 → 过滤范围 → 签发并同事务落库。 */
    public TokenResponse token(TokenRequest request, Instant now) {
        Map<String, String> form = request.form() == null ? Map.of() : request.form();
        if (!"authorization_code".equals(form.get("grant_type"))) {
            recordEvent("-", truncate(form.get("client_id")), "TOKEN", "DENIED", "UNSUPPORTED_GRANT_TYPE");
            return error(400, "unsupported_grant_type");
        }
        ClientCredential client = authenticate(request.authorizationHeader(), form);
        if (client == null) {
            recordEvent("-", truncate(firstNonBlank(form.get("client_id"), basicClientId(request.authorizationHeader()))),
                    "TOKEN", "DENIED", "INVALID_CLIENT");
            return error(401, "invalid_client");
        }
        if (!signer.knowsPool(client.poolId()) || !signer.issuer(client.poolId()).equals(client.issuer())) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "INVALID_CLIENT");
            return error(401, "invalid_client");
        }
        String code = form.get("code");
        String redirectUri = form.get("redirect_uri");
        String codeVerifier = form.get("code_verifier");
        if (isBlank(code) || isBlank(redirectUri) || isBlank(codeVerifier)) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "INVALID_REQUEST");
            return error(400, "invalid_request");
        }
        RedeemedCode grant;
        try {
            grant = codeExchange.redeem(client.clientId(), redirectUri, code, codeVerifier, now);
        } catch (CodeRejected rejected) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", sanitizeReason(rejected.reason()));
            return error(400, "invalid_grant");
        } catch (RuntimeException failure) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "ERROR", "CODE_PORT_FAILED");
            return error(500, "server_error");
        }
        if (grant == null || !client.clientId().equals(grant.clientId()) || !client.poolId().equals(grant.poolId())
                || !client.issuer().equals(grant.issuer())) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "GRANT_MISMATCH");
            return error(400, "invalid_grant");
        }
        SessionState session = sessions.check(client.poolId(), grant.principalId(), grant.sessionRef(), now);
        if (session == null || !session.sessionAlive()) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "SESSION_INVALID");
            return error(400, "invalid_grant");
        }
        if (!session.subjectActive()) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "SUBJECT_DISABLED");
            return error(400, "invalid_grant");
        }
        String grantedScope = normalizeScope(grant.scope(), client.registeredScopes());
        if (grantedScope.isBlank()) {
            // 请求范围全部落在注册范围之外：拒绝签发，不降级为无范围令牌
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "DENIED", "INVALID_SCOPE");
            return error(400, "invalid_scope");
        }
        String sessionRef = session.sessionRef() != null ? session.sessionRef() : grant.sessionRef();
        String idJti = newId();
        String accessJti = newId();
        long iat = now.getEpochSecond();
        Map<String, Object> idClaims = new LinkedHashMap<>();
        idClaims.put("iss", client.issuer());
        idClaims.put("sub", grant.principalId());
        idClaims.put("aud", client.clientId());
        idClaims.put("iat", iat);
        idClaims.put("exp", now.plus(ID_TOKEN_TTL).getEpochSecond());
        idClaims.put("token_use", "id");
        idClaims.put("jti", idJti);
        if (!isBlank(grant.nonce())) {
            idClaims.put("nonce", grant.nonce());
        }
        if (session.authTime() != null) {
            idClaims.put("auth_time", session.authTime().getEpochSecond());
        }
        String audience = resourceAudienceFor(client.poolId());
        Map<String, Object> accessClaims = new LinkedHashMap<>();
        accessClaims.put("iss", client.issuer());
        accessClaims.put("sub", grant.principalId());
        // R01：访问令牌携带签名保护的用户池身份，资源服务据此核对成员归属；租户/企业由独立操作上下文解析
        accessClaims.put("pool", client.poolId());
        accessClaims.put("aud", audience);
        accessClaims.put("iat", iat);
        accessClaims.put("exp", now.plus(ACCESS_TOKEN_TTL).getEpochSecond());
        accessClaims.put("token_use", "access");
        accessClaims.put("jti", accessJti);
        accessClaims.put("client_id", client.clientId());
        accessClaims.put("scope", grantedScope);
        String idToken;
        String accessToken;
        try {
            // 先完成两个令牌签名，任一失败都不落库、不返回部分凭据
            idToken = signer.sign(client.poolId(), "id", idClaims);
            accessToken = signer.sign(client.poolId(), "access", accessClaims);
        } catch (RuntimeException failure) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "ERROR", "SIGN_FAILED");
            return error(500, "server_error");
        }
        try {
            persistIssued(client, grant, grantedScope, audience, sessionRef, idJti, idToken, idClaims,
                    accessJti, accessToken, accessClaims);
        } catch (SQLException | RuntimeException failure) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "ERROR", "PERSIST_FAILED");
            return error(500, "server_error");
        }
        recordEvent(client.poolId(), client.clientId(), "TOKEN", "SUCCESS", "ISSUED");
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("access_token", accessToken);
        body.put("token_type", "Bearer");
        body.put("expires_in", ACCESS_TOKEN_TTL.getSeconds());
        body.put("id_token", idToken);
        body.put("scope", grantedScope);
        return new TokenResponse(200, body, null);
    }

    private void persistIssued(ClientCredential client, RedeemedCode grant, String scope, String audience,
                               String sessionRef, String idJti, String idToken, Map<String, Object> idClaims,
                               String accessJti, String accessToken, Map<String, Object> accessClaims)
            throws SQLException {
        try (Connection connection = connect()) {
            boolean previousAuto = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                // ID Token 受众为客户端，访问令牌受众为资源；两者分别保存签名摘要
                insertToken(connection, client, grant, "", client.clientId(), sessionRef, idJti, idToken, idClaims);
                insertToken(connection, client, grant, scope, audience, sessionRef, accessJti, accessToken, accessClaims);
                connection.commit();
            } catch (SQLException | RuntimeException failure) {
                connection.rollback();
                throw failure;
            } finally {
                connection.setAutoCommit(previousAuto);
            }
        }
    }

    private void insertToken(Connection connection, ClientCredential client, RedeemedCode grant, String scope,
                             String audience, String sessionRef, String jti, String token, Map<String, Object> claims)
            throws SQLException {
        String sql = "INSERT INTO " + table("oauth_token") + " (jti, token_use, token_hash, pool_id, subject, client_id, "
                + "scope, audience, issuer, session_ref, nonce, issued_at, expires_at, status, version) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', 1)";
        try (PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, jti);
            insert.setString(2, String.valueOf(claims.get("token_use")));
            insert.setString(3, sha256Hex(token));
            insert.setString(4, client.poolId());
            insert.setString(5, grant.principalId());
            insert.setString(6, client.clientId());
            insert.setString(7, "id".equals(claims.get("token_use")) ? "" : scope);
            insert.setString(8, audience);
            insert.setString(9, client.issuer());
            insert.setString(10, sessionRef);
            insert.setString(11, "id".equals(claims.get("token_use")) ? (String) claims.get("nonce") : null);
            insert.setTimestamp(12, Timestamp.from(Instant.ofEpochSecond(((Number) claims.get("iat")).longValue())));
            insert.setTimestamp(13, Timestamp.from(Instant.ofEpochSecond(((Number) claims.get("exp")).longValue())));
            insert.executeUpdate();
        }
    }

    private ClientCredential authenticate(String authorizationHeader, Map<String, String> form) {
        String clientId;
        String secret;
        if (authorizationHeader != null && !authorizationHeader.isBlank()) {
            if (!authorizationHeader.startsWith("Basic ")) {
                return null;
            }
            try {
                String decoded = new String(Base64.getDecoder().decode(authorizationHeader.substring(6).trim()),
                        StandardCharsets.UTF_8);
                int colon = decoded.indexOf(':');
                if (colon <= 0) {
                    return null;
                }
                clientId = URLDecoder.decode(decoded.substring(0, colon), StandardCharsets.UTF_8);
                secret = URLDecoder.decode(decoded.substring(colon + 1), StandardCharsets.UTF_8);
            } catch (IllegalArgumentException error) {
                return null;
            }
        } else {
            clientId = form.get("client_id");
            secret = form.get("client_secret");
        }
        if (isBlank(clientId) || secret == null) {
            return null;
        }
        ClientCredential client = registry.find(clientId);
        if (client == null || !client.confidential() || !clientId.equals(client.clientId())
                || !client.matchesSecret(secret)) {
            return null;
        }
        return client;
    }

    // ---------- OI05：GET /oauth2/userinfo ----------

    /** Bearer 访问令牌换取用户信息：拒绝 ID Token 替代、过期/撤销/受众不符，范围为 insufficient_scope 返回 403。 */
    public UserInfoResponse userInfo(String authorizationHeader, Instant now) {
        String raw = bearerToken(authorizationHeader);
        if (raw == null) {
            recordEvent("-", "-", "USERINFO", "DENIED", "MISSING_BEARER");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        VerifiedJwt verified = signer.verify(raw);
        if (!verified.valid() || verified.poolId() == null) {
            recordEvent("-", "-", "USERINFO", "DENIED", "INVALID_TOKEN");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        String poolId = verified.poolId();
        Map<String, Object> header = verified.header();
        Map<String, Object> claims = verified.claims();
        // 令牌类型与受众：仅接受 at+jwt / token_use=access，ID Token 不可替代访问令牌
        if (!"at+jwt".equals(header.get("typ")) || !"access".equals(claims.get("token_use"))) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "WRONG_TOKEN_TYPE");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        // R01：访问令牌必须携带签名保护且与签发池一致的 pool 声明，旧格式令牌失败关闭
        if (!poolId.equals(claims.get(CLAIM_POOL))) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "POOL_CLAIM_MISMATCH");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        Object audience = claims.get("aud");
        String expectedAudience = resourceAudienceFor(poolId);
        if (!signer.issuer(poolId).equals(claims.get("iss"))
                || !(audience instanceof String aud && aud.equals(expectedAudience))) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "AUDIENCE_MISMATCH");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        Object exp = claims.get("exp");
        if (!(exp instanceof Number expNumber) || expNumber.longValue() <= now.getEpochSecond()) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "TOKEN_EXPIRED");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        Object jti = claims.get("jti");
        Object subject = claims.get("sub");
        if (!(jti instanceof String jtiText) || !(subject instanceof String subjectText)) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "INVALID_TOKEN");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        StoredToken stored = findToken(jtiText);
        if (stored == null || !stored.tokenUse().equals("access") || !stored.poolId().equals(poolId)
                || !stored.subject().equals(subjectText)
                || !MessageDigest.isEqual(stored.tokenHash().getBytes(StandardCharsets.UTF_8),
                sha256Hex(raw).getBytes(StandardCharsets.UTF_8))) {
            recordEvent(poolId, "-", "USERINFO", "DENIED", "INVALID_TOKEN");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        if (!"ACTIVE".equals(stored.status())) {
            recordEvent(poolId, stored.clientId(), "USERINFO", "DENIED", "TOKEN_REVOKED");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        if (!stored.expiresAt().isAfter(now)) {
            recordEvent(poolId, stored.clientId(), "USERINFO", "DENIED", "TOKEN_EXPIRED");
            return new UserInfoResponse(401, Map.of("error", "invalid_token"), "invalid_token");
        }
        Set<String> scopes = Set.of(stored.scope().isBlank() ? new String[0] : stored.scope().split(" "));
        if (!scopes.contains("openid")) {
            recordEvent(poolId, stored.clientId(), "USERINFO", "DENIED", "INSUFFICIENT_SCOPE");
            return new UserInfoResponse(403, Map.of("error", "insufficient_scope"), "insufficient_scope");
        }
        Map<String, Object> profile = userClaims.load(poolId, subjectText);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("sub", subjectText);
        if (scopes.contains("profile") && profile != null) {
            copyClaim(body, profile, "name");
            copyClaim(body, profile, "preferred_username");
        }
        if (scopes.contains("email") && profile != null) {
            copyClaim(body, profile, "email");
            copyClaim(body, profile, "email_verified");
        }
        recordEvent(poolId, stored.clientId(), "USERINFO", "SUCCESS", "CLAIMS_RETURNED");
        return new UserInfoResponse(200, body, null);
    }

    private static void copyClaim(Map<String, Object> body, Map<String, Object> profile, String key) {
        Object value = profile.get(key);
        if (value != null) {
            body.put(key, value);
        }
    }

    // ---------- 本域撤销端口 ----------

    /** 撤销本域已签发令牌：按 JTI、会话或主体+客户端批量；幂等且只影响本域 oauth_token。 */
    public RevocationResult revoke(RevocationRequest request, Instant now) {
        String by = request.by() == null ? "" : request.by().toUpperCase(Locale.ROOT);
        String column = switch (by) {
            case "JTI" -> "jti";
            case "SESSION" -> "session_ref";
            case "SUBJECT_CLIENT" -> "subject";
            default -> throw new IllegalArgumentException("unsupported revocation selector");
        };
        if (isBlank(request.poolId()) || isBlank(request.value())) {
            throw new IllegalArgumentException("invalid revocation request");
        }
        String filter = column + " = ?";
        boolean needsClient = "SUBJECT_CLIENT".equals(by);
        if (needsClient) {
            if (isBlank(request.clientId())) {
                throw new IllegalArgumentException("clientId required");
            }
            filter += " AND client_id = ?";
        }
        String reason = isBlank(request.reason()) ? "REVOKED" : request.reason();
        int revoked;
        int already;
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                // 先原子撤销再统计已撤销总数，避免并发撤销时先查后改导致 matched/revoked 计数失真
                try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("oauth_token")
                        + " SET status = 'REVOKED', revoked_at = ?, revoked_reason = ? WHERE pool_id = ? AND "
                        + filter + " AND status = 'ACTIVE'")) {
                    update.setTimestamp(1, Timestamp.from(now));
                    update.setString(2, reason);
                    update.setString(3, request.poolId());
                    update.setString(4, request.value());
                    if (needsClient) {
                        update.setString(5, request.clientId());
                    }
                    revoked = update.executeUpdate();
                }
                already = countTokens(connection, "pool_id = ? AND " + filter + " AND status = 'REVOKED'",
                        request.poolId(), request.value(), needsClient ? request.clientId() : null) - revoked;
                connection.commit();
            } catch (SQLException | RuntimeException failure) {
                connection.rollback();
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("revocation failed");
        }
        recordEvent(request.poolId(), needsClient ? request.clientId() : "-", "REVOKE",
                revoked > 0 ? "SUCCESS" : "NOOP", revoked > 0 ? "REVOKED" : "NO_MATCH");
        return new RevocationResult(revoked + already, revoked, already);
    }

    private int countTokens(Connection connection, String where, String poolId, String value, String clientId)
            throws SQLException {
        String sql = "SELECT count(*) FROM " + table("oauth_token") + " WHERE " + where;
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, poolId);
            query.setString(2, value);
            if (clientId != null) {
                query.setString(3, clientId);
            }
            try (ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    // ---------- 发现文档与公钥集 ----------

    /** 按池返回发现文档：声明仅支持 code + S256、机密客户端认证与 RS256。 */
    public Map<String, Object> discovery(String poolId) {
        if (poolId == null || !signer.knowsPool(poolId)) {
            throw new IllegalArgumentException("unknown pool");
        }
        String issuer = signer.issuer(poolId);
        String base = issuer.endsWith("/") ? issuer.substring(0, issuer.length() - 1) : issuer;
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("issuer", issuer);
        doc.put("authorization_endpoint", base + "/oauth2/authorize");
        doc.put("token_endpoint", base + "/oauth2/token");
        doc.put("userinfo_endpoint", base + "/oauth2/userinfo");
        doc.put("jwks_uri", base + "/oauth2/jwks");
        doc.put("response_types_supported", List.of("code"));
        doc.put("grant_types_supported", List.of("authorization_code"));
        doc.put("subject_types_supported", List.of("public"));
        doc.put("id_token_signing_alg_values_supported", List.of("RS256"));
        doc.put("scopes_supported", List.of("openid", "profile", "email"));
        doc.put("token_endpoint_auth_methods_supported", List.of("client_secret_basic", "client_secret_post"));
        doc.put("code_challenge_methods_supported", List.of("S256"));
        doc.put("claims_supported", List.of("sub", "iss", "aud", "exp", "iat", "nonce", "auth_time", "name",
                "preferred_username", "email", "email_verified"));
        doc.put("resource_audience", resourceAudienceFor(poolId));
        return doc;
    }

    /** 按池返回 JWKS 公钥集。 */
    public Map<String, Object> jwks(String poolId) {
        if (poolId == null || !signer.knowsPool(poolId)) {
            throw new IllegalArgumentException("unknown pool");
        }
        Map<String, Object> set = new LinkedHashMap<>();
        set.put("keys", List.of(signer.publicJwk(poolId)));
        return set;
    }

    // ---------- 查询与证据辅助 ----------

    public List<String> events() {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect();
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT stage || '|' || result || '|' || reason FROM "
                     + table("oauth_event") + " ORDER BY id")) {
            while (rs.next()) {
                rows.add(rs.getString(1));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    public int countRows(String tableName) {
        if (!"oauth_token".equals(tableName) && !"oauth_event".equals(tableName)) {
            throw new IllegalArgumentException("unsupported table");
        }
        try (Connection connection = connect();
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT count(*) FROM " + table(tableName))) {
            rs.next();
            return rs.getInt(1);
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    public String tokenStatus(String jti) {
        StoredToken token = findToken(jti);
        return token == null ? null : token.status();
    }

    /** 返回脱敏令牌行视图（不含令牌原文与摘要）：版本、状态差异证据。 */
    public List<String> tokenRows() {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect();
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT jti || '|' || token_use || '|' || status || '|v' || version || '|' "
                     + "|| scope || '|' || audience || '|' || subject || '|' || client_id || '|' || pool_id || '|' || "
                     + "coalesce(session_ref, '-') || '|' || coalesce(nonce, '-') FROM " + table("oauth_token") + " ORDER BY issued_at, jti")) {
            while (rs.next()) {
                rows.add(rs.getString(1));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    private record StoredToken(String jti, String tokenUse, String tokenHash, String poolId, String subject,
                               String clientId, String scope, String status, Instant expiresAt) {
    }

    private StoredToken findToken(String jti) {
        String sql = "SELECT jti, token_use, token_hash, pool_id, subject, client_id, scope, status, expires_at FROM "
                + table("oauth_token") + " WHERE jti = ?";
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, jti);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new StoredToken(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getString(6), rs.getString(7), rs.getString(8),
                        rs.getTimestamp(9).toInstant());
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    private void recordEvent(String poolId, String clientId, String stage, String result, String reason) {
        String sql = "INSERT INTO " + table("oauth_event") + " (pool_id, client_id, stage, result, reason) VALUES (?, ?, ?, ?, ?)";
        try (Connection connection = connect(); PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, truncate(poolId));
            insert.setString(2, truncate(clientId));
            insert.setString(3, stage);
            insert.setString(4, result);
            insert.setString(5, reason);
            insert.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("event write failed");
        }
    }

    private Connection connect() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private String table(String name) {
        return "\"" + schema + "\"." + name;
    }

    /** 统一资源受众解析：未配置时回退到默认受众，保证发现文档与实际签发/校验一致。 */
    private String resourceAudienceFor(String poolId) {
        String configured = signer.resourceAudience(poolId);
        return configured == null ? RESOURCE_SERVER_AUDIENCE_FALLBACK : configured;
    }

    private static TokenResponse error(int status, String code) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("error", code);
        body.put("error_description", description(code));
        return new TokenResponse(status, body, code);
    }

    /** 错误描述为固定通用文案，不回显请求中的授权码、verifier、密钥或异常细节。 */
    private static String description(String code) {
        return switch (code) {
            case "invalid_client" -> "Client authentication failed";
            case "invalid_grant" -> "The authorization grant is invalid, expired, or revoked";
            case "invalid_request" -> "Missing or malformed token request parameter";
            case "unsupported_grant_type" -> "Unsupported grant type";
            case "invalid_scope" -> "Requested scope is invalid";
            default -> "Token issuance failed";
        };
    }

    private static String bearerToken(String header) {
        if (header == null || !header.startsWith("Bearer ")) {
            return null;
        }
        String token = header.substring(7).trim();
        return token.isEmpty() || token.contains(" ") ? null : token;
    }

    private static String basicClientId(String header) {
        if (header == null || !header.startsWith("Basic ")) {
            return null;
        }
        try {
            String decoded = new String(Base64.getDecoder().decode(header.substring(6).trim()), StandardCharsets.UTF_8);
            int colon = decoded.indexOf(':');
            return colon > 0 ? URLDecoder.decode(decoded.substring(0, colon), StandardCharsets.UTF_8) : null;
        } catch (IllegalArgumentException error) {
            return null;
        }
    }

    /** 请求范围与客户端注册范围取交集并按字典序规范化；注册范围外声明一律不进入令牌。 */
    private static String normalizeScope(String requestedScope, Set<String> registered) {
        Set<String> result = new TreeSet<>();
        if (requestedScope != null && registered != null) {
            for (String raw : requestedScope.trim().split("\\s+")) {
                if (!raw.isEmpty() && SCOPE_TOKEN.matcher(raw).matches() && registered.contains(raw)) {
                    result.add(raw);
                }
            }
        }
        return String.join(" ", result);
    }

    private static String newId() {
        byte[] bytes = new byte[16];
        RANDOM.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static String sanitizeReason(String reason) {
        if (reason == null || !reason.matches("^[A-Z_]{1,40}$")) {
            return "CODE_REJECTED";
        }
        return reason;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private static String firstNonBlank(String first, String second) {
        return isBlank(first) ? second : first;
    }

    private static String truncate(String value) {
        if (value == null || value.isBlank()) {
            return "-";
        }
        return value.length() > 80 ? value.substring(0, 80) : value;
    }

    // ---------- R02：公开访问令牌签发/撤销端口（H09 刷新域经此复用正式签发能力） ----------

    /**
     * 按正式契约签发访问令牌：校验机密客户端登记与授权范围（只能缩小/保持，不扩大）、RS256 签名，
     * 并在本域事务写入 oauth_token（含幂等 issue_ref）。失败不返回令牌，错误事件脱敏。
     */
    @Override
    public IssuedAccessToken issue(IssueCommand command) {
        if (command == null || isBlank(command.poolId()) || isBlank(command.subject()) || isBlank(command.clientId())
                || isBlank(command.scope()) || command.now() == null) {
            throw new IssueRejected("INVALID_INPUT");
        }
        ClientCredential client = registry.find(command.clientId());
        if (client == null || !client.confidential() || !client.clientId().equals(command.clientId())
                || !client.poolId().equals(command.poolId()) || !signer.knowsPool(client.poolId())
                || !signer.issuer(client.poolId()).equals(client.issuer())) {
            throw new IssueRejected("UNKNOWN_CLIENT");
        }
        Set<String> requested = new TreeSet<>();
        for (String raw : command.scope().trim().split("\\s+")) {
            if (!raw.isEmpty()) {
                // 刷新不得扩大原授权范围：任何未登记范围直接拒绝，不静默丢弃后继续签发
                if (!SCOPE_TOKEN.matcher(raw).matches() || client.registeredScopes() == null
                        || !client.registeredScopes().contains(raw)) {
                    throw new IssueRejected("SCOPE_ESCALATION");
                }
                requested.add(raw);
            }
        }
        if (requested.isEmpty()) {
            throw new IssueRejected("INVALID_SCOPE");
        }
        String grantedScope = String.join(" ", requested);
        String audience = resourceAudienceFor(client.poolId());
        String jti = newId();
        long iat = command.now().getEpochSecond();
        Instant expiresAt = command.now().plus(ACCESS_TOKEN_TTL);
        Map<String, Object> claims = new LinkedHashMap<>();
        claims.put("iss", client.issuer());
        claims.put("sub", command.subject());
        claims.put(CLAIM_POOL, client.poolId());
        claims.put("aud", audience);
        claims.put("iat", iat);
        claims.put("exp", expiresAt.getEpochSecond());
        claims.put("token_use", "access");
        claims.put("jti", jti);
        claims.put("client_id", client.clientId());
        claims.put("scope", grantedScope);
        String token;
        try {
            token = signer.sign(client.poolId(), "access", claims);
        } catch (RuntimeException failure) {
            recordEvent(client.poolId(), client.clientId(), "TOKEN", "ERROR", "SIGN_FAILED");
            throw new IssueRejected("SIGN_FAILED");
        }
        String tokenHash = sha256Hex(token);
        try (Connection connection = connect()) {
            boolean previousAuto = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("oauth_token")
                        + " (jti, token_use, token_hash, pool_id, subject, client_id, scope, audience, issuer, session_ref, "
                        + "nonce, issued_at, expires_at, status, version, issue_ref) "
                        + "VALUES (?, 'access', ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 'ACTIVE', 1, ?)")) {
                    insert.setString(1, jti);
                    insert.setString(2, tokenHash);
                    insert.setString(3, client.poolId());
                    insert.setString(4, command.subject());
                    insert.setString(5, client.clientId());
                    insert.setString(6, grantedScope);
                    insert.setString(7, audience);
                    insert.setString(8, client.issuer());
                    insert.setString(9, command.sessionRef());
                    insert.setTimestamp(10, Timestamp.from(command.now()));
                    insert.setTimestamp(11, Timestamp.from(expiresAt));
                    insert.setString(12, isBlank(command.issueRef()) ? null : command.issueRef());
                    insert.executeUpdate();
                }
                connection.commit();
            } catch (SQLException failure) {
                connection.rollback();
                boolean conflict = failure.getSQLState() != null && failure.getSQLState().startsWith("23");
                try {
                    recordEvent(client.poolId(), client.clientId(), "TOKEN", "ERROR",
                            conflict ? "DUPLICATE_ISSUE" : "PERSIST_FAILED");
                } catch (RuntimeException ignoredEvent) {
                    // 审计失败不掩盖原始签发失败
                }
                throw new IssueRejected(conflict ? "DUPLICATE_ISSUE" : "PERSIST_FAILED");
            } finally {
                connection.setAutoCommit(previousAuto);
            }
        } catch (SQLException failure) {
            throw new IssueRejected("PERSIST_FAILED");
        }
        recordEvent(client.poolId(), client.clientId(), "TOKEN", "SUCCESS", "ACCESS_ISSUED");
        return new IssuedAccessToken(token, jti, "Bearer", ACCESS_TOKEN_TTL.getSeconds(), expiresAt, grantedScope,
                audience, tokenHash);
    }

    /** 按 jti 撤销已签发访问令牌：幂等，仅作用于 access 类型 ACTIVE 记录。 */
    @Override
    public void revokeIssued(String jti, String reason, Instant now) {
        if (isBlank(jti) || now == null) {
            throw new IllegalArgumentException("invalid revocation request");
        }
        String why = isBlank(reason) ? "REVOKED" : reason;
        int changed;
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("oauth_token")
                        + " SET status = 'REVOKED', revoked_at = ?, revoked_reason = ? "
                        + "WHERE jti = ? AND token_use = 'access' AND status = 'ACTIVE'")) {
                    update.setTimestamp(1, Timestamp.from(now));
                    update.setString(2, why);
                    update.setString(3, jti);
                    changed = update.executeUpdate();
                }
                connection.commit();
            } catch (SQLException | RuntimeException failure) {
                connection.rollback();
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("revocation failed");
        }
        recordEvent("-", "-", "REVOKE", changed > 0 ? "SUCCESS" : "NOOP", changed > 0 ? "REVOKED" : "NO_MATCH");
    }

    /** 按会话撤销访问令牌：复用本域 SESSION 选择器，仅作用于本池本会话。 */
    @Override
    public void revokeBySession(String poolId, String sessionRef, String reason, Instant now) {
        if (isBlank(poolId) || isBlank(sessionRef) || now == null) {
            throw new IllegalArgumentException("invalid revocation request");
        }
        revoke(new RevocationRequest(poolId, "SESSION", sessionRef, null, reason), now);
    }

    // ---------- 迁移入口 ----------

    public static MigrationResult migrate(String jdbcUrl, String user, String password, String schema,
                                          String filesystemLocation, String target) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        var config = org.flywaydb.core.Flyway.configure()
                .dataSource(jdbcUrl, user, password)
                .schemas(schema).defaultSchema(schema)
                .locations("filesystem:" + filesystemLocation)
                .createSchemas(false).cleanDisabled(true).validateOnMigrate(true);
        if (target != null) {
            config.target(target);
        }
        var result = config.load().migrate();
        int rows;
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        try (Connection connection = DriverManager.getConnection(jdbcUrl, props);
             Statement statement = connection.createStatement();
             ResultSet count = statement.executeQuery("SELECT count(*) FROM \"" + schema + "\".flyway_schema_history")) {
            count.next();
            rows = count.getInt(1);
        } catch (SQLException error) {
            throw new IllegalStateException("migration history unavailable");
        }
        return new MigrationResult(schema, target == null ? "latest" : target, result.migrationsExecuted, rows);
    }
}
