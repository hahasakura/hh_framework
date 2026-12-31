package hh.refresh.application;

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
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * H09 刷新令牌族签发端：刷新令牌绑定池、机密客户端、主体、会话版本与族；原子轮换（行锁 + 版本 CAS）；
 * 限时（族绝对上限，禁止无限延长）；确认旧成员重用时整族撤销；退出与刷新并发后旧会话不可恢复；
 * 存储中断或响应未知先按原事务 request_id 对账，禁止重复签发。令牌仅以 SHA-256 摘要落库，事件与错误脱敏。
 */
public final class Refresh {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]{0,62}$");
    private static final Pattern TOKEN = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Set<String> TABLES = Set.of("shared_session", "refresh_family", "refresh_token", "refresh_request", "refresh_event");

    /** 刷新配置：令牌时限、族绝对上限、并发重复宽限窗口与共享会话时限。 */
    public record Config(Duration tokenTtl, Duration familyMaxLifetime, Duration reuseGrace, Duration sessionTtl) {
        public static Config defaults() {
            return new Config(Duration.ofDays(30), Duration.ofDays(90), Duration.ofSeconds(30), Duration.ofHours(12));
        }

        public static Config of(Duration tokenTtl, Duration familyMaxLifetime, Duration reuseGrace, Duration sessionTtl) {
            if (tokenTtl == null || familyMaxLifetime == null || reuseGrace == null || sessionTtl == null
                    || tokenTtl.isZero() || tokenTtl.isNegative() || familyMaxLifetime.isZero() || familyMaxLifetime.isNegative()
                    || reuseGrace.isNegative() || sessionTtl.isZero() || sessionTtl.isNegative()) {
                throw new IllegalArgumentException("invalid refresh config");
            }
            return new Config(tokenTtl, familyMaxLifetime, reuseGrace, sessionTtl);
        }
    }

    /** 机密客户端登记视图：密钥仅保存加盐 SHA-256 摘要。 */
    public record ClientCredential(String clientId, String poolId, String secretSalt, String secretHash, boolean confidential) {
        public boolean matchesSecret(String candidate) {
            if (candidate == null || secretHash == null || secretSalt == null) {
                return false;
            }
            byte[] actual = Refresh.secretHash(secretSalt, candidate).getBytes(StandardCharsets.UTF_8);
            byte[] expected = secretHash.getBytes(StandardCharsets.UTF_8);
            return MessageDigest.isEqual(actual, expected);
        }
    }

    public interface ClientRegistryPort {
        ClientCredential find(String clientId);
    }

    public record RotateCommand(String clientId, String clientSecret, String refreshToken, String requestId) {
    }

    /** OI06 响应：成功返回轮换后的访问令牌与新刷新令牌；失败仅返回脱敏错误码。 */
    public record RefreshResponse(int status, Map<String, Object> body, String error) {
        public boolean ok() {
            return status == 200;
        }
    }

    public record InitialGrant(String familyId, String refreshToken, int generation, Instant expiresAt) {
    }

    public record FamilyView(String familyId, String poolId, String subject, String clientId, String status,
                             int version, int currentGeneration, int sessionVersion, Instant maxExpiresAt,
                             String revokedReason) {
    }

    public record RequestState(String requestId, String status, Integer generation, String reason) {
    }

    public record SessionView(String poolId, String subject, int version, boolean revoked, Instant expiresAt) {
    }

    public static final class GrantException extends RuntimeException {
        private final String reason;

        public GrantException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public record MigrationResult(String schema, String target, int applied, int historyRows) {
    }

    private record SessionRow(int version, boolean revoked, Instant expiresAt) {
    }

    private record FamilyRow(String familyId, String poolId, String subject, String clientId, int sessionVersion,
                             String status, int currentGeneration, int version, Instant maxExpiresAt, String revokedReason) {
    }

    private record TokenRow(String tokenHash, String familyId, String poolId, String clientId, String subject,
                            int generation, int sessionVersion, String status, Instant expiresAt, Instant rotatedAt) {
    }

    private record RequestRow(String requestId, String status, Integer responseGeneration, String reason) {
    }

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final ClientRegistryPort clients;
    private final Config config;
    /** 测试故障注入：提交前存储中断（事务整体回滚）。 */
    volatile boolean failBeforeCommitOnce;
    /** 测试故障注入：提交成功但响应未知（调用方收不到凭据）。 */
    volatile boolean loseResponseAfterCommitOnce;

    private Refresh(String jdbcUrl, String user, String password, String schema, ClientRegistryPort clients, Config config) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.clients = clients;
        this.config = config;
    }

    public static Refresh of(String jdbcUrl, String user, String password, String schema,
                             ClientRegistryPort clients, Config config) {
        return new Refresh(jdbcUrl, user, password, schema, clients, config);
    }

    public static String secretHash(String salt, String secret) {
        return sha256Hex(salt + ":" + secret);
    }

    public void injectFailBeforeCommitOnce() {
        this.failBeforeCommitOnce = true;
    }

    public void injectLoseResponseAfterCommitOnce() {
        this.loseResponseAfterCommitOnce = true;
    }

    // ---------- 初始签发与共享会话 ----------

    /** 初始签发刷新令牌：创建或激活共享会话（版本单调递增），建立刷新族（绑定池/客户端/主体/会话版本）与第一代令牌。 */
    public InitialGrant issueInitial(String poolId, String subject, String clientId, Instant now) {
        if (!token(poolId) || !token(subject) || !token(clientId) || now == null) {
            throw new GrantException("INVALID_INPUT", "invalid grant input");
        }
        ClientCredential client = clients.find(clientId);
        if (client == null || !client.confidential() || !poolId.equals(client.poolId())) {
            throw new GrantException("UNKNOWN_CLIENT", "client not registered for pool");
        }
        String raw = randomToken(32);
        String hash = sha256Hex(raw);
        String familyId = randomHex(16);
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                SessionRow session = lockSession(connection, poolId, subject);
                if (session == null) {
                    session = insertSession(connection, poolId, subject, 1, now.plus(config.sessionTtl()), now);
                } else if (session.revoked || !now.isBefore(session.expiresAt)) {
                    session = reactivateSession(connection, poolId, subject, session.version + 1, now.plus(config.sessionTtl()), now);
                }
                Instant maxExpiresAt = now.plus(config.familyMaxLifetime());
                Instant expiresAt = earlier(now.plus(config.tokenTtl()), maxExpiresAt);
                insertFamily(connection, familyId, poolId, subject, clientId, session.version, maxExpiresAt, now);
                insertToken(connection, hash, familyId, poolId, clientId, subject, 1, session.version, expiresAt, now);
                event(connection, poolId, subject, familyId, "ISSUE", "SUCCESS", "GEN_1");
                connection.commit();
                return new InitialGrant(familyId, raw, 1, expiresAt);
            } catch (SQLException | RuntimeException failure) {
                rollbackQuietly(connection);
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("issue failed");
        }
    }

    // ---------- OI06：POST /oauth2/token 刷新轮换 ----------

    public RefreshResponse rotate(RotateCommand cmd, Instant now) {
        if (cmd == null || now == null) {
            return error(400, "invalid_request");
        }
        ClientCredential client = authenticate(cmd.clientId(), cmd.clientSecret());
        if (client == null) {
            eventLater("-", "-", "-", "ROTATE", "DENIED", "INVALID_CLIENT");
            return error(401, "invalid_client");
        }
        if (isBlank(cmd.refreshToken()) || !token(cmd.requestId())) {
            eventLater(client.poolId(), "-", "-", "ROTATE", "DENIED", "INVALID_REQUEST");
            return error(400, "invalid_request");
        }
        String tokenHash = sha256Hex(cmd.refreshToken());
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                RequestRow existing = findRequest(connection, cmd.requestId());
                if (existing != null) {
                    event(connection, client.poolId(), "-", "-", "REQUEST", "DENIED", "REPLAY_" + existing.status());
                    connection.commit();
                    return replayResponse(existing);
                }
                try {
                    insertRequest(connection, cmd.requestId(), client, tokenHash, now);
                } catch (SQLException unique) {
                    rollbackQuietly(connection);
                    RequestRow row = findRequestNewConnection(cmd.requestId());
                    if (row == null) {
                        return error(409, "request_in_progress");
                    }
                    eventLater(client.poolId(), "-", "-", "REQUEST", "DENIED", "REPLAY_" + row.status());
                    return replayResponse(row);
                }
                TokenRow probe = findToken(connection, tokenHash, false);
                if (probe == null) {
                    failRequest(connection, cmd.requestId(), "TOKEN_NOT_FOUND", now);
                    event(connection, client.poolId(), "-", "-", "ROTATE", "DENIED", "TOKEN_NOT_FOUND");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                // 统一锁顺序：共享会话 → 刷新族 → 令牌，避免与退出并发死锁
                SessionRow session = lockSession(connection, probe.poolId(), probe.subject());
                FamilyRow family = lockFamily(connection, probe.familyId());
                TokenRow token = findToken(connection, tokenHash, true);
                if (family == null || token == null) {
                    failRequest(connection, cmd.requestId(), "TOKEN_NOT_FOUND", now);
                    event(connection, probe.poolId(), probe.subject(), probe.familyId(), "ROTATE", "DENIED", "TOKEN_NOT_FOUND");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                // 绑定：令牌/族必须属于已认证机密客户端的池与客户端
                if (!family.poolId().equals(client.poolId()) || !family.clientId().equals(client.clientId())
                        || !token.clientId().equals(client.clientId()) || !token.poolId().equals(client.poolId())) {
                    failRequest(connection, cmd.requestId(), "BINDING_MISMATCH", now);
                    event(connection, client.poolId(), token.subject(), family.familyId(), "ROTATE", "DENIED", "BINDING_MISMATCH");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                if (!"ACTIVE".equals(family.status())) {
                    failRequest(connection, cmd.requestId(), "FAMILY_" + family.status(), now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "FAMILY_NOT_ACTIVE");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                if ("ROTATED".equals(token.status())) {
                    boolean withinGrace = token.rotatedAt() != null && now.isBefore(token.rotatedAt().plus(config.reuseGrace()));
                    boolean currentActive = currentTokenActive(connection, family.familyId(), family.currentGeneration());
                    if (withinGrace && currentActive) {
                        // 并发重复/落后副本：宽限窗口内旧成员再次出现视为并发重试，拒绝但不撤销新代次，也不覆盖新状态
                        failRequest(connection, cmd.requestId(), "CONCURRENT_DUPLICATE", now);
                        event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "CONCURRENT_DUPLICATE");
                        connection.commit();
                        return error(400, "invalid_grant");
                    }
                    // 确认旧成员重用：整族撤销（其他主体不受影响）
                    revokeFamily(connection, family.familyId(), "TOKEN_REUSE", now);
                    failRequest(connection, cmd.requestId(), "TOKEN_REUSE", now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "TOKEN_REUSE_REVOKED");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                if (!"ACTIVE".equals(token.status())) {
                    failRequest(connection, cmd.requestId(), "TOKEN_" + token.status(), now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "TOKEN_NOT_ACTIVE");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                if (!now.isBefore(family.maxExpiresAt())) {
                    // 族绝对上限：禁止无限延长，到期即终态
                    updateFamilyTerminal(connection, family.familyId(), "EXPIRED", "FAMILY_MAX_LIFETIME", now);
                    revokeActiveTokens(connection, family.familyId(), "EXPIRED", now);
                    failRequest(connection, cmd.requestId(), "FAMILY_EXPIRED", now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "FAMILY_EXPIRED");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                if (!now.isBefore(token.expiresAt())) {
                    updateTokenStatus(connection, token.tokenHash(), "EXPIRED", null, null, now);
                    if (family.currentGeneration() == token.generation()) {
                        updateFamilyTerminal(connection, family.familyId(), "EXPIRED", "TOKEN_EXPIRED", now);
                        revokeActiveTokens(connection, family.familyId(), "EXPIRED", now);
                    }
                    failRequest(connection, cmd.requestId(), "TOKEN_EXPIRED", now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "TOKEN_EXPIRED");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                // 共享会话版本：退出或重新登录推进版本后旧族不可继续
                if (session == null || session.revoked() || !now.isBefore(session.expiresAt())
                        || session.version() != token.sessionVersion() || session.version() != family.sessionVersion()) {
                    revokeFamily(connection, family.familyId(), "SESSION_REVOKED", now);
                    failRequest(connection, cmd.requestId(), "SESSION_REVOKED", now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "SESSION_REVOKED");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                Instant newExpiresAt = earlier(now.plus(config.tokenTtl()), family.maxExpiresAt());
                if (!newExpiresAt.isAfter(now)) {
                    updateFamilyTerminal(connection, family.familyId(), "EXPIRED", "FAMILY_MAX_LIFETIME", now);
                    revokeActiveTokens(connection, family.familyId(), "EXPIRED", now);
                    failRequest(connection, cmd.requestId(), "FAMILY_EXPIRED", now);
                    event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "DENIED", "FAMILY_EXPIRED");
                    connection.commit();
                    return error(400, "invalid_grant");
                }
                String newRaw = randomToken(32);
                String newHash = sha256Hex(newRaw);
                String accessRaw = randomToken(32);
                int newGeneration = token.generation() + 1;
                // 原子轮换：旧令牌 ROTATED、新代次 ACTIVE、族版本 CAS 递增，落后响应无法覆盖
                try (PreparedStatement rotate = connection.prepareStatement("UPDATE " + table("refresh_token")
                        + " SET status = 'ROTATED', used_at = ?, rotated_at = ?, replaced_by_hash = ? WHERE token_hash = ? AND status = 'ACTIVE'")) {
                    rotate.setTimestamp(1, Timestamp.from(now));
                    rotate.setTimestamp(2, Timestamp.from(now));
                    rotate.setString(3, newHash);
                    rotate.setString(4, token.tokenHash());
                    if (rotate.executeUpdate() != 1) {
                        rollbackQuietly(connection);
                        return error(400, "invalid_grant");
                    }
                }
                insertToken(connection, newHash, family.familyId(), family.poolId(), family.clientId(), family.subject(),
                        newGeneration, token.sessionVersion(), newExpiresAt, now);
                try (PreparedStatement cas = connection.prepareStatement("UPDATE " + table("refresh_family")
                        + " SET current_generation = ?, version = version + 1, updated_at = ? WHERE family_id = ? AND version = ? AND status = 'ACTIVE'")) {
                    cas.setInt(1, newGeneration);
                    cas.setTimestamp(2, Timestamp.from(now));
                    cas.setString(3, family.familyId());
                    cas.setInt(4, family.version());
                    if (cas.executeUpdate() != 1) {
                        rollbackQuietly(connection);
                        return error(400, "invalid_grant");
                    }
                }
                try (PreparedStatement applied = connection.prepareStatement("UPDATE " + table("refresh_request")
                        + " SET status = 'APPLIED', reason = NULL, response_generation = ?, issued_token_hash = ?, "
                        + "access_token_hash = ?, updated_at = ? WHERE request_id = ?")) {
                    applied.setInt(1, newGeneration);
                    applied.setString(2, newHash);
                    applied.setString(3, sha256Hex(accessRaw));
                    applied.setTimestamp(4, Timestamp.from(now));
                    applied.setString(5, cmd.requestId());
                    applied.executeUpdate();
                }
                event(connection, family.poolId(), family.subject(), family.familyId(), "ROTATE", "SUCCESS", "ROTATED_GEN_" + newGeneration);
                if (failBeforeCommitOnce) {
                    // 存储中断：整体回滚，不留下部分签发或请求状态
                    failBeforeCommitOnce = false;
                    rollbackQuietly(connection);
                    return error(500, "server_error");
                }
                connection.commit();
                if (loseResponseAfterCommitOnce) {
                    // 响应未知：已提交但调用方收不到凭据；重试同一 request_id 只能对账，绝不重复签发
                    loseResponseAfterCommitOnce = false;
                    return error(504, "unknown_result");
                }
                Map<String, Object> body = new LinkedHashMap<>();
                body.put("access_token", accessRaw);
                body.put("token_type", "Bearer");
                body.put("expires_in", config.tokenTtl().getSeconds());
                body.put("refresh_token", newRaw);
                body.put("generation", newGeneration);
                return new RefreshResponse(200, body, null);
            } catch (SQLException failure) {
                rollbackQuietly(connection);
                return error(500, "server_error");
            } catch (RuntimeException failure) {
                rollbackQuietly(connection);
                throw failure;
            }
        } catch (SQLException failure) {
            return error(500, "server_error");
        }
    }

    // ---------- 退出（与刷新并发安全） ----------

    /** 退出登录：推进共享会话版本并标记撤销，同时撤销该主体所有活动刷新族与令牌（仅限本池本主体）。 */
    public void logout(String poolId, String subject, Instant now) {
        if (!token(poolId) || !token(subject) || now == null) {
            throw new GrantException("INVALID_INPUT", "invalid logout input");
        }
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                SessionRow session = lockSession(connection, poolId, subject);
                if (session == null) {
                    insertSession(connection, poolId, subject, 1, now.plus(config.sessionTtl()), now);
                    try (PreparedStatement revoke = connection.prepareStatement("UPDATE " + table("shared_session")
                            + " SET revoked = true, updated_at = ? WHERE pool_id = ? AND subject = ?")) {
                        revoke.setTimestamp(1, Timestamp.from(now));
                        revoke.setString(2, poolId);
                        revoke.setString(3, subject);
                        revoke.executeUpdate();
                    }
                } else {
                    try (PreparedStatement revoke = connection.prepareStatement("UPDATE " + table("shared_session")
                            + " SET revoked = true, version = version + 1, updated_at = ? WHERE pool_id = ? AND subject = ?")) {
                        revoke.setTimestamp(1, Timestamp.from(now));
                        revoke.setString(2, poolId);
                        revoke.setString(3, subject);
                        revoke.executeUpdate();
                    }
                }
                try (PreparedStatement families = connection.prepareStatement("UPDATE " + table("refresh_family")
                        + " SET status = 'REVOKED', revoked_reason = 'SESSION_LOGOUT', version = version + 1, updated_at = ? "
                        + "WHERE pool_id = ? AND subject = ? AND status = 'ACTIVE'")) {
                    families.setTimestamp(1, Timestamp.from(now));
                    families.setString(2, poolId);
                    families.setString(3, subject);
                    families.executeUpdate();
                }
                try (PreparedStatement tokens = connection.prepareStatement("UPDATE " + table("refresh_token")
                        + " SET status = 'REVOKED' WHERE pool_id = ? AND subject = ? AND status = 'ACTIVE'")) {
                    tokens.setString(1, poolId);
                    tokens.setString(2, subject);
                    tokens.executeUpdate();
                }
                event(connection, poolId, subject, "-", "LOGOUT", "SUCCESS", "SESSION_ENDED");
                connection.commit();
            } catch (SQLException | RuntimeException failure) {
                rollbackQuietly(connection);
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("logout failed");
        }
    }

    // ---------- 对账与查询（证据辅助） ----------

    public RequestState requestState(String requestId) {
        try (Connection connection = connect()) {
            RequestRow row = findRequest(connection, requestId);
            return row == null ? null : new RequestState(row.requestId(), row.status(), row.responseGeneration(), row.reason());
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    public FamilyView family(String familyId) {
        try (Connection connection = connect()) {
            FamilyRow row = lockFamily(connection, familyId);
            return row == null ? null : new FamilyView(row.familyId(), row.poolId(), row.subject(), row.clientId(),
                    row.status(), row.version(), row.currentGeneration(), row.sessionVersion(), row.maxExpiresAt(),
                    row.revokedReason());
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    /** 脱敏令牌行视图：代次|状态|到期时刻（不含令牌原文或摘要）。 */
    public List<String> tokenRows(String familyId) {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT generation, status, expires_at FROM " + table("refresh_token")
                        + " WHERE family_id = ? ORDER BY generation")) {
            query.setString(1, familyId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(rs.getInt(1) + "|" + rs.getString(2) + "|" + rs.getTimestamp(3).toInstant());
                }
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    public SessionView session(String poolId, String subject) {
        try (Connection connection = connect()) {
            SessionRow row = lockSession(connection, poolId, subject);
            return row == null ? null : new SessionView(poolId, subject, row.version(), row.revoked(), row.expiresAt());
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    public List<String> events() {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connect(); Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT stage || '|' || result || '|' || reason FROM "
                     + table("refresh_event") + " ORDER BY id")) {
            while (rs.next()) {
                rows.add(rs.getString(1));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
        return rows;
    }

    public int countRows(String tableName) {
        if (!TABLES.contains(tableName)) {
            throw new IllegalArgumentException("unsupported table");
        }
        try (Connection connection = connect(); Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT count(*) FROM " + table(tableName))) {
            rs.next();
            return rs.getInt(1);
        } catch (SQLException failure) {
            throw new IllegalStateException("query failed");
        }
    }

    // ---------- SQL 辅助 ----------

    private ClientCredential authenticate(String clientId, String clientSecret) {
        if (isBlank(clientId) || clientSecret == null) {
            return null;
        }
        ClientCredential client = clients.find(clientId);
        if (client == null || !client.confidential() || !clientId.equals(client.clientId()) || !client.matchesSecret(clientSecret)) {
            return null;
        }
        return client;
    }

    private RequestRow findRequest(Connection connection, String requestId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT request_id, status, response_generation, reason FROM "
                + table("refresh_request") + " WHERE request_id = ?")) {
            query.setString(1, requestId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                int gen = rs.getInt("response_generation");
                Integer generation = rs.wasNull() ? null : gen;
                return new RequestRow(rs.getString(1), rs.getString(2), generation, rs.getString(4));
            }
        }
    }

    private RequestRow findRequestNewConnection(String requestId) {
        try (Connection connection = connect()) {
            return findRequest(connection, requestId);
        } catch (SQLException failure) {
            return null;
        }
    }

    private void insertRequest(Connection connection, String requestId, ClientCredential client, String tokenHash, Instant now)
            throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("refresh_request")
                + " (request_id, pool_id, client_id, token_hash, status, created_at, updated_at) VALUES (?, ?, ?, ?, 'PROCESSING', ?, ?)")) {
            insert.setString(1, requestId);
            insert.setString(2, client.poolId());
            insert.setString(3, client.clientId());
            insert.setString(4, tokenHash);
            insert.setTimestamp(5, Timestamp.from(now));
            insert.setTimestamp(6, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void failRequest(Connection connection, String requestId, String reason, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("refresh_request")
                + " SET status = 'FAILED', reason = ?, updated_at = ? WHERE request_id = ?")) {
            update.setString(1, reason);
            update.setTimestamp(2, Timestamp.from(now));
            update.setString(3, requestId);
            update.executeUpdate();
        }
    }

    private static RefreshResponse replayResponse(RequestRow row) {
        if ("APPLIED".equals(row.status())) {
            // 已应用：未知结果重试只能对账，不重复签发新代次
            return error(409, "request_already_applied");
        }
        if ("PROCESSING".equals(row.status())) {
            return error(409, "request_in_progress");
        }
        return error(400, "invalid_grant");
    }

    private SessionRow lockSession(Connection connection, String poolId, String subject) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT version, revoked, expires_at FROM "
                + table("shared_session") + " WHERE pool_id = ? AND subject = ? FOR UPDATE")) {
            query.setString(1, poolId);
            query.setString(2, subject);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new SessionRow(rs.getInt(1), rs.getBoolean(2), rs.getTimestamp(3).toInstant()) : null;
            }
        }
    }

    private SessionRow insertSession(Connection connection, String poolId, String subject, int version, Instant expiresAt, Instant now)
            throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("shared_session")
                + " (pool_id, subject, version, revoked, expires_at, updated_at) VALUES (?, ?, ?, false, ?, ?)")) {
            insert.setString(1, poolId);
            insert.setString(2, subject);
            insert.setInt(3, version);
            insert.setTimestamp(4, Timestamp.from(expiresAt));
            insert.setTimestamp(5, Timestamp.from(now));
            insert.executeUpdate();
        }
        return new SessionRow(version, false, expiresAt);
    }

    private SessionRow reactivateSession(Connection connection, String poolId, String subject, int version, Instant expiresAt, Instant now)
            throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("shared_session")
                + " SET version = ?, revoked = false, expires_at = ?, updated_at = ? WHERE pool_id = ? AND subject = ?")) {
            update.setInt(1, version);
            update.setTimestamp(2, Timestamp.from(expiresAt));
            update.setTimestamp(3, Timestamp.from(now));
            update.setString(4, poolId);
            update.setString(5, subject);
            update.executeUpdate();
        }
        return new SessionRow(version, false, expiresAt);
    }

    private FamilyRow lockFamily(Connection connection, String familyId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT family_id, pool_id, subject, client_id, "
                + "session_version, status, current_generation, version, max_expires_at, revoked_reason FROM "
                + table("refresh_family") + " WHERE family_id = ? FOR UPDATE")) {
            query.setString(1, familyId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new FamilyRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getInt(5),
                        rs.getString(6), rs.getInt(7), rs.getInt(8), rs.getTimestamp(9).toInstant(), rs.getString(10));
            }
        }
    }

    private TokenRow findToken(Connection connection, String tokenHash, boolean forUpdate) throws SQLException {
        String sql = "SELECT token_hash, family_id, pool_id, client_id, subject, generation, session_version, status, "
                + "expires_at, rotated_at FROM " + table("refresh_token") + " WHERE token_hash = ?" + (forUpdate ? " FOR UPDATE" : "");
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, tokenHash);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                Timestamp rotated = rs.getTimestamp(10);
                return new TokenRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getString(5),
                        rs.getInt(6), rs.getInt(7), rs.getString(8), rs.getTimestamp(9).toInstant(),
                        rotated == null ? null : rotated.toInstant());
            }
        }
    }

    private boolean currentTokenActive(Connection connection, String familyId, int generation) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT 1 FROM " + table("refresh_token")
                + " WHERE family_id = ? AND generation = ? AND status = 'ACTIVE'")) {
            query.setString(1, familyId);
            query.setInt(2, generation);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next();
            }
        }
    }

    private void insertFamily(Connection connection, String familyId, String poolId, String subject, String clientId,
                              int sessionVersion, Instant maxExpiresAt, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("refresh_family")
                + " (family_id, pool_id, subject, client_id, session_version, status, current_generation, version, "
                + "max_expires_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'ACTIVE', 1, 1, ?, ?, ?)")) {
            insert.setString(1, familyId);
            insert.setString(2, poolId);
            insert.setString(3, subject);
            insert.setString(4, clientId);
            insert.setInt(5, sessionVersion);
            insert.setTimestamp(6, Timestamp.from(maxExpiresAt));
            insert.setTimestamp(7, Timestamp.from(now));
            insert.setTimestamp(8, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void insertToken(Connection connection, String hash, String familyId, String poolId, String clientId,
                             String subject, int generation, int sessionVersion, Instant expiresAt, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("refresh_token")
                + " (token_hash, family_id, pool_id, client_id, subject, generation, session_version, status, issued_at, expires_at) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)")) {
            insert.setString(1, hash);
            insert.setString(2, familyId);
            insert.setString(3, poolId);
            insert.setString(4, clientId);
            insert.setString(5, subject);
            insert.setInt(6, generation);
            insert.setInt(7, sessionVersion);
            insert.setTimestamp(8, Timestamp.from(now));
            insert.setTimestamp(9, Timestamp.from(expiresAt));
            insert.executeUpdate();
        }
    }

    private void updateTokenStatus(Connection connection, String tokenHash, String status, String replacedBy,
                                   Instant rotatedAt, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("refresh_token")
                + " SET status = ?, used_at = ?, rotated_at = ?, replaced_by_hash = ? WHERE token_hash = ?")) {
            update.setString(1, status);
            update.setTimestamp(2, Timestamp.from(now));
            update.setTimestamp(3, rotatedAt == null ? null : Timestamp.from(rotatedAt));
            update.setString(4, replacedBy);
            update.setString(5, tokenHash);
            update.executeUpdate();
        }
    }

    private void revokeFamily(Connection connection, String familyId, String reason, Instant now) throws SQLException {
        try (PreparedStatement revoke = connection.prepareStatement("UPDATE " + table("refresh_family")
                + " SET status = 'REVOKED', revoked_reason = ?, version = version + 1, updated_at = ? WHERE family_id = ? AND status = 'ACTIVE'")) {
            revoke.setString(1, reason);
            revoke.setTimestamp(2, Timestamp.from(now));
            revoke.setString(3, familyId);
            revoke.executeUpdate();
        }
        revokeActiveTokens(connection, familyId, "REVOKED", now);
    }

    private void updateFamilyTerminal(Connection connection, String familyId, String status, String reason, Instant now)
            throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("refresh_family")
                + " SET status = ?, revoked_reason = ?, version = version + 1, updated_at = ? WHERE family_id = ? AND status = 'ACTIVE'")) {
            update.setString(1, status);
            update.setString(2, reason);
            update.setTimestamp(3, Timestamp.from(now));
            update.setString(4, familyId);
            update.executeUpdate();
        }
    }

    private void revokeActiveTokens(Connection connection, String familyId, String status, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement("UPDATE " + table("refresh_token")
                + " SET status = ? WHERE family_id = ? AND status = 'ACTIVE'")) {
            update.setString(1, status);
            update.setString(2, familyId);
            update.executeUpdate();
        }
    }

    private void event(Connection connection, String poolId, String subject, String familyId, String stage,
                       String result, String reason) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement("INSERT INTO " + table("refresh_event")
                + " (pool_id, subject, family_id, stage, result, reason) VALUES (?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, truncate(poolId));
            insert.setString(2, truncate(subject));
            insert.setString(3, truncate(familyId));
            insert.setString(4, stage);
            insert.setString(5, result);
            insert.setString(6, reason);
            insert.executeUpdate();
        }
    }

    private void eventLater(String poolId, String subject, String familyId, String stage, String result, String reason) {
        try (Connection connection = connect()) {
            event(connection, poolId, subject, familyId, stage, result, reason);
        } catch (SQLException ignored) {
            // 审计失败不影响安全拒绝结果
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

    private static void rollbackQuietly(Connection connection) {
        try {
            connection.rollback();
        } catch (SQLException ignored) {
            // 回滚失败不掩盖原始结果
        }
    }

    private static RefreshResponse error(int status, String code) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("error", code);
        body.put("error_description", description(code));
        return new RefreshResponse(status, body, code);
    }

    /** 错误描述为固定通用文案，不回显刷新令牌、访问令牌、客户端密钥、摘要或异常细节。 */
    private static String description(String code) {
        return switch (code) {
            case "invalid_client" -> "Client authentication failed";
            case "invalid_request" -> "Missing or malformed refresh request parameter";
            case "invalid_grant" -> "The refresh grant is invalid, expired, revoked, or not bound to this client";
            case "request_already_applied" -> "Refresh request was already applied; reconcile instead of re-issuing";
            case "request_in_progress" -> "Refresh request is still processing";
            case "unknown_result" -> "Refresh outcome is unknown; reconcile by original request id";
            default -> "Refresh temporarily unavailable";
        };
    }

    private static Instant earlier(Instant first, Instant second) {
        return first.isBefore(second) ? first : second;
    }

    private static boolean token(String value) {
        return value != null && TOKEN.matcher(value).matches();
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private static String truncate(String value) {
        if (value == null || value.isBlank()) {
            return "-";
        }
        return value.length() > 80 ? value.substring(0, 80) : value;
    }

    private static String randomToken(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    private static String randomHex(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return HexFormat.of().formatHex(raw);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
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
