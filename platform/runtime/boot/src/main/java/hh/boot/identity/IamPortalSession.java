package hh.boot.identity;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Optional;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * IAM 管理台会话存储（同源 BFF 会话基础）：会话落在 iam_session.portal_session，
 * Cookie 只携带随机令牌，库内只存其 SHA-256 摘要，支持跨副本与重启后继续有效。
 */
@Component
public class IamPortalSession {
    public static final String COOKIE_NAME = "hh_iam_session";
    public static final Duration DEFAULT_TTL = Duration.ofHours(8);
    private static final SecureRandom RANDOM = new SecureRandom();

    /** 端口会话视图：不含令牌原文。 */
    public record PortalSession(String poolId, String principalId, String displayName, Instant createdAt,
                                Instant lastSeenAt, Instant expiresAt) {
    }

    private final String jdbcUrl;
    private final String dbUser;
    private final String dbPassword;

    public IamPortalSession(@Value("${hh.database.url:}") String databaseUrl) {
        String[] db = IamIdentity.parseDatabaseUrl(databaseUrl);
        this.jdbcUrl = db == null ? null : db[0];
        this.dbUser = db == null ? null : db[1];
        this.dbPassword = db == null ? null : db[2];
    }

    /** 创建管理台会话并返回写入 Cookie 的随机令牌。 */
    public String create(String poolId, String principalId, String displayName, Duration ttl, String userAgent,
                         Instant now) {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        try (Connection connection = connect();
             PreparedStatement insert = connection.prepareStatement(
                     "INSERT INTO iam_session.portal_session (session_hash, pool_id, principal_id, display_name, "
                             + "created_at, last_seen_at, expires_at, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, hash(token));
            insert.setString(2, poolId);
            insert.setString(3, principalId);
            insert.setString(4, displayName);
            insert.setTimestamp(5, Timestamp.from(now));
            insert.setTimestamp(6, Timestamp.from(now));
            insert.setTimestamp(7, Timestamp.from(now.plus(ttl)));
            insert.setString(8, userAgent == null ? "" : userAgent.length() > 300 ? userAgent.substring(0, 300) : userAgent);
            insert.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("portal session create failed: " + failure.getMessage(), failure);
        }
        return token;
    }

    /** 校验会话令牌：未撤销且未过期才有效，并刷新最近活跃时间。 */
    public Optional<PortalSession> validate(String token, Instant now) {
        if (token == null || token.isBlank()) {
            return Optional.empty();
        }
        String digest = hash(token);
        try (Connection connection = connect();
             PreparedStatement query = connection.prepareStatement(
                     "SELECT pool_id, principal_id, display_name, created_at, last_seen_at, expires_at "
                             + "FROM iam_session.portal_session WHERE session_hash = ? AND revoked_at IS NULL "
                             + "AND expires_at > ?")) {
            query.setString(1, digest);
            query.setTimestamp(2, Timestamp.from(now));
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return Optional.empty();
                }
                try (PreparedStatement touch = connection.prepareStatement(
                        "UPDATE iam_session.portal_session SET last_seen_at = ? WHERE session_hash = ?")) {
                    touch.setTimestamp(1, Timestamp.from(now));
                    touch.setString(2, digest);
                    touch.executeUpdate();
                }
                return Optional.of(new PortalSession(rs.getString(1), rs.getString(2), rs.getString(3),
                        rs.getTimestamp(4).toInstant(), rs.getTimestamp(5).toInstant(), rs.getTimestamp(6).toInstant()));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("portal session validate failed: " + failure.getMessage(), failure);
        }
    }

    /** 撤销单个会话（退出登录）。 */
    public void revoke(String token, String reason, Instant now) {
        if (token == null || token.isBlank()) {
            return;
        }
        try (Connection connection = connect();
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_session.portal_session SET revoked_at = ?, revoked_reason = ? "
                             + "WHERE session_hash = ? AND revoked_at IS NULL")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, reason);
            update.setString(3, hash(token));
            update.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("portal session revoke failed: " + failure.getMessage(), failure);
        }
    }

    /** 撤销某主体名下全部有效会话（单点退出 / 全设备撤销）。 */
    public int revokeAll(String poolId, String principalId, String reason, Instant now) {
        try (Connection connection = connect();
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_session.portal_session SET revoked_at = ?, revoked_reason = ? "
                             + "WHERE pool_id = ? AND principal_id = ? AND revoked_at IS NULL")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, reason);
            update.setString(3, poolId);
            update.setString(4, principalId);
            return update.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("portal session revokeAll failed: " + failure.getMessage(), failure);
        }
    }

    private Connection connect() throws SQLException {
        if (jdbcUrl == null) {
            throw new SQLException("HH_DATABASE_URL 未配置");
        }
        return DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
    }

    private static String hash(String token) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException failure) {
            throw new IllegalStateException("sha-256 unavailable", failure);
        }
    }
}
