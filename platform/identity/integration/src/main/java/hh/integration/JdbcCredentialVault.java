package hh.integration;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Properties;
import java.util.regex.Pattern;

/**
 * P02 BFF 服务端刷新凭据保险库的 PostgreSQL 持久化实现（R11）：
 * 登录/续期结果落库后可在重启或多副本恢复；未知轮换请求记录待对账 request_id，
 * 凭据与 request_id 只供服务端读取，绝不进入 Cookie、前端或日志。
 */
public final class JdbcCredentialVault implements H09BffRenewalPort.CredentialVault {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;

    public JdbcCredentialVault(String jdbcUrl, String user, String password, String schema) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null || schema == null
                || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("invalid jdbc credential vault configuration");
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
        return "\"" + schema + "\".bff_credential_vault";
    }

    @Override
    public void save(String sessionId, H09BffRenewalPort.ServerCredentials credentials) {
        if (sessionId == null || sessionId.isBlank() || credentials == null
                || credentials.accessToken() == null || credentials.refreshToken() == null) {
            throw new IllegalArgumentException("invalid credential vault entry");
        }
        String sql = "INSERT INTO " + table() + " (session_id, access_token, refresh_token, pending_request_id) "
                + "VALUES (?, ?, ?, NULL) ON CONFLICT (session_id) DO UPDATE SET access_token = EXCLUDED.access_token, "
                + "refresh_token = EXCLUDED.refresh_token, pending_request_id = NULL";
        try (Connection connection = connect(); PreparedStatement upsert = connection.prepareStatement(sql)) {
            upsert.setString(1, sessionId);
            upsert.setString(2, credentials.accessToken());
            upsert.setString(3, credentials.refreshToken());
            upsert.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff credential save failed", failure);
        }
    }

    @Override
    public H09BffRenewalPort.ServerCredentials load(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return null;
        }
        String sql = "SELECT access_token, refresh_token FROM " + table() + " WHERE session_id = ?";
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, sessionId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new H09BffRenewalPort.ServerCredentials(rs.getString(1), rs.getString(2)) : null;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("bff credential load failed", failure);
        }
    }

    @Override
    public void remove(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return;
        }
        try (Connection connection = connect(); PreparedStatement delete = connection.prepareStatement(
                "DELETE FROM " + table() + " WHERE session_id = ?")) {
            delete.setString(1, sessionId);
            delete.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff credential remove failed", failure);
        }
    }

    @Override
    public void savePending(String sessionId, String requestId) {
        try (Connection connection = connect(); PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table() + " SET pending_request_id = ? WHERE session_id = ?")) {
            update.setString(1, requestId);
            update.setString(2, sessionId);
            update.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff pending renewal persist failed", failure);
        }
    }

    @Override
    public String pending(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return null;
        }
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT pending_request_id FROM " + table() + " WHERE session_id = ?")) {
            query.setString(1, sessionId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? rs.getString(1) : null;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("bff pending renewal load failed", failure);
        }
    }

    @Override
    public void clearPending(String sessionId) {
        try (Connection connection = connect(); PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table() + " SET pending_request_id = NULL WHERE session_id = ?")) {
            update.setString(1, sessionId);
            update.executeUpdate();
        } catch (SQLException failure) {
            throw new IllegalStateException("bff pending renewal clear failed", failure);
        }
    }
}
