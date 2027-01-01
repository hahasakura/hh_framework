package hh.integration;

import hh.hhauthbffstarter.application.BffSession;
import hh.hhauthbffstarter.application.BffSession.SessionStore;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.util.Optional;
import java.util.Properties;
import java.util.regex.Pattern;

/**
 * P02 BFF 会话的 PostgreSQL 持久化存储（R11）：支持重启/多副本恢复会话，
 * 续期时按 credential_revision 条件更新，落后副本的旧会话快照不能覆盖更新的到期时间或凭据代次；
 * 失效会话一旦落库为 invalidated 不能被同代次的迟到保存复活。
 */
public final class JdbcBffSessionStore implements SessionStore {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;

    public JdbcBffSessionStore(String jdbcUrl, String user, String password, String schema) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null || schema == null
                || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("invalid jdbc session store configuration");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
    }

    private Connection connect() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private String table() {
        return "\"" + schema + "\".bff_session";
    }

    @Override
    public void save(BffSession session) {
        String sql = "INSERT INTO " + table() + " (session_id, pool_id, subject, display_name, auth_time, created_at, "
                + "last_seen_at, expires_at, csrf_token, invalidated, credential_revision) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (session_id) DO UPDATE SET "
                + "pool_id = EXCLUDED.pool_id, subject = EXCLUDED.subject, display_name = EXCLUDED.display_name, "
                + "auth_time = EXCLUDED.auth_time, created_at = EXCLUDED.created_at, last_seen_at = EXCLUDED.last_seen_at, "
                + "expires_at = EXCLUDED.expires_at, csrf_token = EXCLUDED.csrf_token, invalidated = EXCLUDED.invalidated, "
                + "credential_revision = EXCLUDED.credential_revision "
                + "WHERE " + table() + ".credential_revision < EXCLUDED.credential_revision "
                + "OR (" + table() + ".credential_revision = EXCLUDED.credential_revision "
                + "AND EXCLUDED.invalidated AND NOT " + table() + ".invalidated)";
        try (Connection connection = connect(); PreparedStatement upsert = connection.prepareStatement(sql)) {
            upsert.setString(1, session.sessionId());
            upsert.setString(2, session.poolId());
            upsert.setString(3, session.subject());
            upsert.setString(4, session.displayName());
            upsert.setTimestamp(5, Timestamp.from(session.authTime()));
            upsert.setTimestamp(6, Timestamp.from(session.createdAt()));
            upsert.setTimestamp(7, Timestamp.from(session.lastSeenAt()));
            upsert.setTimestamp(8, Timestamp.from(session.expiresAt()));
            upsert.setString(9, session.csrfToken());
            upsert.setBoolean(10, session.invalidated());
            upsert.setInt(11, session.credentialRevision());
            upsert.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff session persist failed", failure);
        }
    }

    @Override
    public Optional<BffSession> find(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return Optional.empty();
        }
        String sql = "SELECT session_id, pool_id, subject, display_name, auth_time, created_at, last_seen_at, "
                + "expires_at, csrf_token, invalidated, credential_revision FROM " + table() + " WHERE session_id = ?";
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, sessionId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return Optional.empty();
                }
                return Optional.of(BffSession.restore(rs.getString(1), rs.getString(2), rs.getString(3),
                        rs.getString(4), rs.getTimestamp(5).toInstant(), rs.getTimestamp(6).toInstant(),
                        rs.getTimestamp(7).toInstant(), rs.getTimestamp(8).toInstant(), rs.getString(9),
                        rs.getBoolean(10), rs.getInt(11)));
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("bff session load failed", failure);
        }
    }

    @Override
    public void remove(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return;
        }
        try (Connection connection = connect();
             PreparedStatement delete = connection.prepareStatement("DELETE FROM " + table() + " WHERE session_id = ?")) {
            delete.setString(1, sessionId);
            delete.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff session remove failed", failure);
        }
    }
}
