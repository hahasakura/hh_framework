package hh.authorizationcode.application;

import java.net.URLEncoder;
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
import java.sql.Types;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * H06 授权码协议端口（OI03 等价）：可信域默认表单、登记客户端与精确回调校验、池绑定、S256 PKCE、一次性授权码与脱敏阶段事件。
 *
 * <p>授权码仅以 SHA-256 摘要保存，绑定池、主体、客户端、精确回调、nonce、范围、S256 与时限，响应返回登记的 iss；
 * 换码单事务原子消费，并发仅一次成功，过期/错误客户端/错误回调/错误 verifier 均不产生新授权且不消费有效码。
 * 回调无效时本地拒绝不跳转；回调合法但授权被拒时仅返回 error、state、iss。禁止隐式、密码授权与 plain 挑战。
 * 仅使用隔离夹具（客户端登记与登录校验端口由测试注入），正式绑定由 P15 负责。
 */
public final class AuthorizationCode {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Pattern CHALLENGE = Pattern.compile("^[A-Za-z0-9_-]{43,128}$");
    private static final Pattern VERIFIER = Pattern.compile("^[A-Za-z0-9\\-._~]{43,128}$");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Set<String> TABLES = Set.of("authorize_request", "auth_code", "authorize_event");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final ClientRegistryPort registry;
    private final LoginPort loginPort;
    private final Duration requestTtl;
    private final Duration codeTtl;

    private AuthorizationCode(String jdbcUrl, String user, String password, String schema, ClientRegistryPort registry,
                              LoginPort loginPort, Duration requestTtl, Duration codeTtl) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        if (registry == null || loginPort == null || requestTtl == null || requestTtl.isZero() || requestTtl.isNegative()
                || codeTtl == null || codeTtl.isZero() || codeTtl.isNegative()) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "ports and ttl required");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.registry = registry;
        this.loginPort = loginPort;
        this.requestTtl = requestTtl;
        this.codeTtl = codeTtl;
    }

    /** 装配入口：登记客户端端口与登录校验端口由运行壳/隔离夹具注入，授权码有效期默认 2 分钟、请求默认 10 分钟。 */
    public static AuthorizationCode of(String jdbcUrl, String user, String password, String schema,
                                       ClientRegistryPort registry, LoginPort loginPort, Duration requestTtl,
                                       Duration codeTtl) {
        return new AuthorizationCode(jdbcUrl, user, password, schema, registry, loginPort, requestTtl, codeTtl);
    }

    public static AuthorizationCode of(String jdbcUrl, String user, String password, String schema,
                                       ClientRegistryPort registry, LoginPort loginPort) {
        return of(jdbcUrl, user, password, schema, registry, loginPort, Duration.ofMinutes(10), Duration.ofMinutes(2));
    }

    // ---------- 对外类型与端口 ----------

    public enum ErrorCode {
        INVALID_INPUT, NOT_FOUND, REQUEST_NOT_FOUND, REQUEST_NOT_PENDING, INVALID_GRANT
    }

    public static final class AuthorizationCodeException extends RuntimeException {
        private final ErrorCode errorCode;

        public AuthorizationCodeException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 已登记客户端信息端口（来自 P04 类应用登记的公开读取）。 */
    public interface ClientRegistryPort {
        ClientInfo find(String appId, String env, String entryId);
    }

    public record ClientInfo(String appId, String env, String entryId, String clientId, String kind,
                             List<String> callbacks, List<String> grants, List<String> scopes, List<String> poolIds,
                             String issuer) {
    }

    /** 登录校验端口（来自 H03/H05 等身份域公开能力）：成功返回主体标识，失败返回 null。 */
    public interface LoginPort {
        String authenticate(String poolId, String loginIdentifier, String password);
    }

    public record AuthorizeRequest(String appId, String env, String entryId, String clientId, String responseType,
                                   String redirectUri, String scope, String state, String nonce, String codeChallenge,
                                   String codeChallengeMethod, String poolId) {
    }

    /** 授权受理结果：本地拒绝（不跳转）、可信域默认表单或带参数的跳转。 */
    public record AuthorizeOutcome(String redirectUrl, String localError, String requestRef, String formHtml) {
        public boolean redirected() {
            return redirectUrl != null;
        }
    }

    /** 换码成功返回的授权绑定（不含令牌；令牌签发由 H07 使用后置授予）。 */
    public record CodeGrant(String principalId, String poolId, String clientId, String redirectUri, String scope,
                            String nonce, String issuer, Instant issuedAt, Instant consumedAt) {
    }

    // ---------- 授权端点 ----------

    /**
     * 受理授权请求：先校验已登记客户端与精确回调（无效则本地拒绝不跳转），再校验响应类型/授权类型/池绑定/范围/S256。
     * 合法回调被拒时仅返回 error、state、iss；全部通过则写入 PENDING 事务并返回可信域默认登录表单。
     */
    public AuthorizeOutcome beginAuthorization(AuthorizeRequest req, Instant now) {
        if (req == null || req.appId() == null || req.env() == null || req.entryId() == null
                || req.clientId() == null || req.redirectUri() == null || req.poolId() == null) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "required parameters missing");
        }
        ClientInfo client = registry.find(req.appId(), req.env(), req.entryId());
        if (client == null || !client.clientId().equals(req.clientId())) {
            event("-", "REQUEST_LOCAL", "ERROR", "INVALID_CLIENT", now);
            return new AuthorizeOutcome(null, "invalid_client", null, null);
        }
        if (req.redirectUri() == null || !client.callbacks().contains(req.redirectUri())) {
            event("-", "REQUEST_LOCAL", "ERROR", "INVALID_REDIRECT_URI", now);
            return new AuthorizeOutcome(null, "invalid_redirect_uri", null, null);
        }
        String issuer = client.issuer();
        String state = req.state() == null ? "" : req.state();
        String error = validateRedirectRequest(client, req);
        if (error != null) {
            String ref = "req_" + shortId();
            storeErrorRequest(ref, req, issuer, "ERROR", error, now);
            event(ref, "AUTHORIZE", "ERROR", error.toUpperCase(java.util.Locale.ROOT), now);
            return new AuthorizeOutcome(redirectError(req.redirectUri(), error, state, issuer), null, ref, null);
        }
        String ref = "req_" + shortId();
        String scopeNormalized = String.join(" ", new java.util.TreeSet<>(List.of(req.scope().trim().split("\\s+"))));
        return tx(c -> {
            try (PreparedStatement insert = c.prepareStatement(
                    "INSERT INTO " + t("authorize_request") + " (request_ref, app_id, env, entry_id, client_id, pool_id, "
                            + "redirect_uri, scope, state, nonce, code_challenge, code_challenge_method, issuer, status, "
                            + "created_at, expires_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'S256', ?, "
                            + "'PENDING', ?, ?, ?)")) {
                insert.setString(1, ref);
                insert.setString(2, req.appId());
                insert.setString(3, req.env());
                insert.setString(4, req.entryId());
                insert.setString(5, req.clientId());
                insert.setString(6, req.poolId());
                insert.setString(7, req.redirectUri());
                insert.setString(8, scopeNormalized);
                insert.setString(9, state);
                if (req.nonce() == null) {
                    insert.setNull(10, Types.VARCHAR);
                } else {
                    insert.setString(10, req.nonce());
                }
                insert.setString(11, req.codeChallenge());
                insert.setString(12, issuer);
                insert.setTimestamp(13, Timestamp.from(now));
                insert.setTimestamp(14, Timestamp.from(now.plus(requestTtl)));
                insert.setTimestamp(15, Timestamp.from(now));
                insert.executeUpdate();
            }
            insertEvent(c, ref, "AUTHORIZE", "SUCCESS", "FORM_REQUIRED", now);
            return new AuthorizeOutcome(null, null, ref, defaultForm(ref));
        });
    }

    private String validateRedirectRequest(ClientInfo client, AuthorizeRequest req) {
        if (!"code".equals(req.responseType())) {
            // 隐式（token/id_token）与密码等未支持/禁止响应类型一律拒绝
            return "unsupported_response_type";
        }
        if (client.grants() == null || !client.grants().contains("authorization_code")) {
            return "unauthorized_client";
        }
        if (client.poolIds() == null || !client.poolIds().contains(req.poolId())) {
            return "invalid_request";
        }
        if (req.scope() == null || req.scope().isBlank()) {
            return "invalid_scope";
        }
        List<String> scopes = List.of(req.scope().trim().split("\\s+"));
        if (!scopes.contains("openid") || client.scopes() == null || !client.scopes().containsAll(scopes)) {
            return "invalid_scope";
        }
        if (!"S256".equals(req.codeChallengeMethod()) || req.codeChallenge() == null
                || !CHALLENGE.matcher(req.codeChallenge()).matches()) {
            // 禁止 plain 与缺失挑战
            return "invalid_request";
        }
        return null;
    }

    /**
     * 提交默认表单登录：成功则签发一次性授权码并仅返回 code、state、iss；失败或过期写入拒绝事务关联并返回
     * error、state、iss（access_denied/login_required）。
     */
    public AuthorizeOutcome completeLogin(String requestRef, String loginIdentifier, String loginPassword, Instant now) {
        if (requestRef == null || loginIdentifier == null || loginPassword == null) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "login fields required");
        }
        return tx(c -> {
            RequestRow req = lockRequest(c, requestRef);
            if (req == null) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_FOUND, "request not found");
            }
            if (!"PENDING".equals(req.status)) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_PENDING, "request not pending");
            }
            String issuer = req.issuer;
            if (!now.isBefore(req.expiresAt)) {
                finishRequest(c, requestRef, "ERROR", "expired", null, now);
                insertEvent(c, requestRef, "AUTHORIZE", "ERROR", "REQUEST_EXPIRED", now);
                return new AuthorizeOutcome(redirectError(req.redirectUri, "login_required", req.state, issuer), null,
                        requestRef, null);
            }
            String principal;
            try {
                principal = loginPort.authenticate(req.poolId, loginIdentifier, loginPassword);
            } catch (RuntimeException failure) {
                principal = null;
            }
            if (principal == null || principal.isBlank()) {
                finishRequest(c, requestRef, "DENIED", "access_denied", null, now);
                insertEvent(c, requestRef, "LOGIN", "DENIED", "LOGIN_FAILED", now);
                return new AuthorizeOutcome(redirectError(req.redirectUri, "access_denied", req.state, issuer), null,
                        requestRef, null);
            }
            finishRequest(c, requestRef, "CODE_ISSUED", null, principal, now);
            String code = newToken();
            try (PreparedStatement insert = c.prepareStatement(
                    "INSERT INTO " + t("auth_code") + " (code_hash, request_ref, app_id, env, entry_id, client_id, "
                            + "pool_id, principal_id, redirect_uri, scope, nonce, code_challenge, code_challenge_method, "
                            + "issuer, status, issued_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'S256', ?, "
                            + "'ACTIVE', ?, ?)")) {
                insert.setString(1, sha256Hex(code));
                insert.setString(2, requestRef);
                insert.setString(3, req.appId);
                insert.setString(4, req.env);
                insert.setString(5, req.entryId);
                insert.setString(6, req.clientId);
                insert.setString(7, req.poolId);
                insert.setString(8, principal);
                insert.setString(9, req.redirectUri);
                insert.setString(10, req.scope);
                if (req.nonce == null) {
                    insert.setNull(11, Types.VARCHAR);
                } else {
                    insert.setString(11, req.nonce);
                }
                insert.setString(12, req.codeChallenge);
                insert.setString(13, issuer);
                insert.setTimestamp(14, Timestamp.from(now));
                insert.setTimestamp(15, Timestamp.from(now.plus(codeTtl)));
                insert.executeUpdate();
            }
            insertEvent(c, requestRef, "LOGIN", "SUCCESS", "CODE_ISSUED", now);
            return new AuthorizeOutcome(redirectSuccess(req.redirectUri, code, req.state, issuer), null, requestRef, null);
        });
    }

    /**
     * 已完成密码与二次认证（如 MFA）后的授权码签发：调用方必须已校验该 requestRef 对应的登录主体，
     * 本方法仅校验请求状态与时限、消费请求并签发一次性授权码（不再重复校验密码）。
     */
    public AuthorizeOutcome completeLoginAfterVerification(String requestRef, String principal, Instant now) {
        if (requestRef == null || principal == null || principal.isBlank() || now == null) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "requestRef and principal required");
        }
        return tx(c -> {
            RequestRow req = lockRequest(c, requestRef);
            if (req == null) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_FOUND, "request not found");
            }
            if (!"PENDING".equals(req.status)) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_PENDING, "request not pending");
            }
            String issuer = req.issuer;
            if (!now.isBefore(req.expiresAt)) {
                finishRequest(c, requestRef, "ERROR", "expired", null, now);
                insertEvent(c, requestRef, "AUTHORIZE", "ERROR", "REQUEST_EXPIRED", now);
                return new AuthorizeOutcome(redirectError(req.redirectUri, "login_required", req.state, issuer), null,
                        requestRef, null);
            }
            finishRequest(c, requestRef, "CODE_ISSUED", null, principal, now);
            String code = newToken();
            try (PreparedStatement insert = c.prepareStatement(
                    "INSERT INTO " + t("auth_code") + " (code_hash, request_ref, app_id, env, entry_id, client_id, "
                            + "pool_id, principal_id, redirect_uri, scope, nonce, code_challenge, code_challenge_method, "
                            + "issuer, status, issued_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'S256', ?, "
                            + "'ACTIVE', ?, ?)")) {
                insert.setString(1, sha256Hex(code));
                insert.setString(2, requestRef);
                insert.setString(3, req.appId);
                insert.setString(4, req.env);
                insert.setString(5, req.entryId);
                insert.setString(6, req.clientId);
                insert.setString(7, req.poolId);
                insert.setString(8, principal);
                insert.setString(9, req.redirectUri);
                insert.setString(10, req.scope);
                if (req.nonce == null) {
                    insert.setNull(11, Types.VARCHAR);
                } else {
                    insert.setString(11, req.nonce);
                }
                insert.setString(12, req.codeChallenge);
                insert.setString(13, issuer);
                insert.setTimestamp(14, Timestamp.from(now));
                insert.setTimestamp(15, Timestamp.from(now.plus(codeTtl)));
                insert.executeUpdate();
            }
            insertEvent(c, requestRef, "LOGIN", "SUCCESS", "CODE_ISSUED", now);
            return new AuthorizeOutcome(redirectSuccess(req.redirectUri, code, req.state, issuer), null, requestRef, null);
        });
    }

    /** 用户在表单/同意页拒绝：事务标记 DENIED，仅返回 error、state、iss。 */
    public AuthorizeOutcome denyAuthorization(String requestRef, Instant now) {
        return tx(c -> {
            RequestRow req = lockRequest(c, requestRef);
            if (req == null) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_FOUND, "request not found");
            }
            if (!"PENDING".equals(req.status)) {
                throw new AuthorizationCodeException(ErrorCode.REQUEST_NOT_PENDING, "request not pending");
            }
            finishRequest(c, requestRef, "DENIED", "access_denied", null, now);
            insertEvent(c, requestRef, "LOGIN", "DENIED", "ACCESS_DENIED", now);
            return new AuthorizeOutcome(redirectError(req.redirectUri, "access_denied", req.state, req.issuer), null,
                    requestRef, null);
        });
    }

    /**
     * 换取授权：校验客户端、精确回调、PKCE S256 与时限后在单事务内原子消费授权码。
     * 并发换码仅一个成功；过期、错误客户端/回调/verifier 均不产生新授权，错误时不消费仍有效的授权码。
     */
    public CodeGrant exchangeCode(String clientId, String code, String redirectUri, String codeVerifier, Instant now) {
        if (clientId == null || code == null || redirectUri == null || codeVerifier == null) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "exchange parameters required");
        }
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            CodeRow row = lockCode(connection, sha256Hex(code));
            if (row == null) {
                insertEvent(connection, "-", "EXCHANGE", "DENIED", "UNKNOWN_CODE", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            if (!"ACTIVE".equals(row.status) || row.consumedAt != null) {
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "CODE_REPLAY", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            if (!now.isBefore(row.expiresAt)) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + t("auth_code") + " SET status = 'EXPIRED' WHERE code_hash = ? AND status = 'ACTIVE'")) {
                    update.setString(1, row.codeHash);
                    update.executeUpdate();
                }
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "CODE_EXPIRED", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            if (!row.clientId.equals(clientId)) {
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "CLIENT_MISMATCH", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            if (!row.redirectUri.equals(redirectUri)) {
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "REDIRECT_MISMATCH", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            if (!VERIFIER.matcher(codeVerifier).matches()
                    || !Base64.getUrlEncoder().withoutPadding().encodeToString(
                    sha256Bytes(codeVerifier)).equals(row.codeChallenge)) {
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "PKCE_FAILED", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            int updated;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + t("auth_code") + " SET status = 'CONSUMED', consumed_at = ? "
                            + "WHERE code_hash = ? AND status = 'ACTIVE' AND consumed_at IS NULL")) {
                update.setTimestamp(1, Timestamp.from(now));
                update.setString(2, row.codeHash);
                updated = update.executeUpdate();
            }
            if (updated != 1) {
                insertEvent(connection, row.requestRef, "EXCHANGE", "DENIED", "CODE_REPLAY", now);
                connection.commit();
                throw new AuthorizationCodeException(ErrorCode.INVALID_GRANT, "invalid grant");
            }
            insertEvent(connection, row.requestRef, "EXCHANGE", "SUCCESS", "CODE_CONSUMED", now);
            connection.commit();
            return new CodeGrant(row.principalId, row.poolId, row.clientId, row.redirectUri, row.scope, row.nonce,
                    row.issuer, row.issuedAt, now);
        } catch (AuthorizationCodeException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("exchange failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    // ---------- 只读查询 ----------

    public List<String> events() {
        return tx(c -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = c.prepareStatement(
                    "SELECT stage || '|' || result || '|' || reason FROM " + t("authorize_event") + " ORDER BY id");
                 ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(rs.getString(1));
                }
            }
            return rows;
        });
    }

    public int countRows(String tableName) {
        if (!TABLES.contains(tableName)) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        return tx(c -> {
            try (PreparedStatement query = c.prepareStatement("SELECT count(*) FROM " + t(tableName));
                 ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        });
    }

    public String requestStatus(String requestRef) {
        return tx(c -> {
            RequestRow row = lockRequest(c, requestRef);
            return row == null ? null : row.status;
        });
    }

    // ---------- 迁移入口 ----------

    public record MigrationResult(String schema, String target, int applied, int historyRows) {
    }

    /** 本卡迁移入口：仅执行 authcode schema 下迁移并读回历史行数。 */
    public static MigrationResult migrate(String jdbcUrl, String user, String password, String schema,
                                          String filesystemLocation, String target) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new AuthorizationCodeException(ErrorCode.INVALID_INPUT, "unsafe schema");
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
            throw new IllegalStateException("migration history query failed", error);
        }
        return new MigrationResult(schema, target == null ? "latest" : target, result.migrationsExecuted, rows);
    }

    // ---------- 内部实现 ----------

    private static final class RequestRow {
        String requestRef;
        String appId;
        String env;
        String entryId;
        String clientId;
        String poolId;
        String redirectUri;
        String scope;
        String state;
        String nonce;
        String codeChallenge;
        String issuer;
        String status;
        Instant expiresAt;
    }

    private static final class CodeRow {
        String codeHash;
        String requestRef;
        String clientId;
        String poolId;
        String principalId;
        String redirectUri;
        String scope;
        String nonce;
        String codeChallenge;
        String issuer;
        String status;
        Instant issuedAt;
        Instant expiresAt;
        Instant consumedAt;
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private void storeErrorRequest(String ref, AuthorizeRequest req, String issuer, String status, String error,
                                   Instant now) {
        String state = req.state() == null ? "" : req.state();
        tx(c -> {
            try (PreparedStatement insert = c.prepareStatement(
                    "INSERT INTO " + t("authorize_request") + " (request_ref, app_id, env, entry_id, client_id, pool_id, "
                            + "redirect_uri, scope, state, nonce, code_challenge, code_challenge_method, issuer, status, "
                            + "error_code, created_at, expires_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'S256', "
                            + "?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, ref);
                insert.setString(2, req.appId());
                insert.setString(3, req.env());
                insert.setString(4, req.entryId());
                insert.setString(5, req.clientId());
                insert.setString(6, req.poolId());
                insert.setString(7, req.redirectUri());
                insert.setString(8, req.scope() == null ? "" : req.scope());
                insert.setString(9, state);
                if (req.nonce() == null) {
                    insert.setNull(10, Types.VARCHAR);
                } else {
                    insert.setString(10, req.nonce());
                }
                insert.setString(11, req.codeChallenge() == null ? "" : req.codeChallenge());
                insert.setString(12, issuer);
                insert.setString(13, status);
                insert.setString(14, error);
                insert.setTimestamp(15, Timestamp.from(now));
                insert.setTimestamp(16, Timestamp.from(now.plus(requestTtl)));
                insert.setTimestamp(17, Timestamp.from(now));
                insert.executeUpdate();
            }
            return null;
        });
    }

    private void finishRequest(Connection c, String ref, String status, String error, String subject, Instant now)
            throws SQLException {
        try (PreparedStatement update = c.prepareStatement(
                "UPDATE " + t("authorize_request") + " SET status = ?, error_code = ?, subject_principal = ?, updated_at = ? "
                        + "WHERE request_ref = ?")) {
            update.setString(1, status);
            if (error == null) {
                update.setNull(2, Types.VARCHAR);
            } else {
                update.setString(2, error);
            }
            if (subject == null) {
                update.setNull(3, Types.VARCHAR);
            } else {
                update.setString(3, subject);
            }
            update.setTimestamp(4, Timestamp.from(now));
            update.setString(5, ref);
            update.executeUpdate();
        }
    }

    private RequestRow lockRequest(Connection c, String ref) throws SQLException {
        try (PreparedStatement query = c.prepareStatement(
                "SELECT * FROM " + t("authorize_request") + " WHERE request_ref = ? FOR UPDATE")) {
            query.setString(1, ref);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                RequestRow row = new RequestRow();
                row.requestRef = rs.getString("request_ref");
                row.appId = rs.getString("app_id");
                row.env = rs.getString("env");
                row.entryId = rs.getString("entry_id");
                row.clientId = rs.getString("client_id");
                row.poolId = rs.getString("pool_id");
                row.redirectUri = rs.getString("redirect_uri");
                row.scope = rs.getString("scope");
                row.state = rs.getString("state");
                row.nonce = rs.getString("nonce");
                row.codeChallenge = rs.getString("code_challenge");
                row.issuer = rs.getString("issuer");
                row.status = rs.getString("status");
                row.expiresAt = rs.getTimestamp("expires_at").toInstant();
                return row;
            }
        }
    }

    private CodeRow lockCode(Connection c, String codeHash) throws SQLException {
        try (PreparedStatement query = c.prepareStatement(
                "SELECT * FROM " + t("auth_code") + " WHERE code_hash = ? FOR UPDATE")) {
            query.setString(1, codeHash);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                CodeRow row = new CodeRow();
                row.codeHash = rs.getString("code_hash");
                row.requestRef = rs.getString("request_ref");
                row.clientId = rs.getString("client_id");
                row.poolId = rs.getString("pool_id");
                row.principalId = rs.getString("principal_id");
                row.redirectUri = rs.getString("redirect_uri");
                row.scope = rs.getString("scope");
                row.nonce = rs.getString("nonce");
                row.codeChallenge = rs.getString("code_challenge");
                row.issuer = rs.getString("issuer");
                row.status = rs.getString("status");
                row.issuedAt = rs.getTimestamp("issued_at").toInstant();
                row.expiresAt = rs.getTimestamp("expires_at").toInstant();
                Timestamp consumed = rs.getTimestamp("consumed_at");
                row.consumedAt = consumed == null ? null : consumed.toInstant();
                return row;
            }
        }
    }

    private void event(String ref, String stage, String result, String reason, Instant now) {
        tx(c -> {
            insertEvent(c, ref, stage, result, reason, now);
            return null;
        });
    }

    private void insertEvent(Connection c, String ref, String stage, String result, String reason, Instant now)
            throws SQLException {
        try (PreparedStatement insert = c.prepareStatement(
                "INSERT INTO " + t("authorize_event") + " (request_ref, stage, result, reason, created_at) "
                        + "VALUES (?, ?, ?, ?, ?)")) {
            insert.setString(1, ref == null ? "-" : ref);
            insert.setString(2, stage);
            insert.setString(3, result);
            insert.setString(4, reason == null ? "" : reason);
            insert.setTimestamp(5, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private static String defaultForm(String requestRef) {
        return "<form method=\"post\" action=\"/oauth2/authorize\">"
                + "<input type=\"hidden\" name=\"request_ref\" value=\"" + escapeHtml(requestRef) + "\"/>"
                + "<label>账号<input name=\"login\" autocomplete=\"username\"/></label>"
                + "<label>密码<input type=\"password\" name=\"password\" autocomplete=\"current-password\"/></label>"
                + "<button type=\"submit\">登录</button></form>";
    }

    private static String escapeHtml(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }

    private static String redirectSuccess(String redirectUri, String code, String state, String issuer) {
        return redirectUri + (redirectUri.contains("?") ? "&" : "?") + "code=" + enc(code) + "&state=" + enc(state)
                + "&iss=" + enc(issuer);
    }

    /** 合法回调被拒时只返回 error、state、iss 三项。 */
    private static String redirectError(String redirectUri, String error, String state, String issuer) {
        return redirectUri + (redirectUri.contains("?") ? "&" : "?") + "error=" + enc(error) + "&state=" + enc(state)
                + "&iss=" + enc(issuer);
    }

    private static String enc(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8);
    }

    private static String newToken() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static byte[] sha256Bytes(String text) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }

    private static String sha256Hex(String text) {
        return HexFormat.of().formatHex(sha256Bytes(text));
    }

    private static String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }

    private String t(String name) {
        return "\"" + schema + "\"." + name;
    }

    private Connection open() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private <T> T tx(Work<T> work) {
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            T result = work.apply(connection);
            connection.commit();
            return result;
        } catch (AuthorizationCodeException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("authorization code tx failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    private static void rollbackQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.rollback();
            } catch (SQLException ignored) {
                // 回滚失败不掩盖主异常
            }
        }
    }

    private static void closeQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.close();
            } catch (SQLException ignored) {
                // 关闭失败不影响结果
            }
        }
    }
}
