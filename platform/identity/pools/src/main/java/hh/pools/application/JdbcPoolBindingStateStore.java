package hh.pools.application;

import hh.pools.domain.PoolBinding;
import hh.pools.domain.PoolBinding.ErrorCode;
import hh.pools.domain.PoolBinding.PoolBindingException;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Properties;
import java.util.regex.Pattern;

/**
 * P15 绑定状态 PostgreSQL 权威存储（R13）：单行状态文档 + revision 乐观 CAS。
 * 保存时 WHERE revision = ? 保证只有基于最新状态的实例能提交，冲突返回 VERSION_CONFLICT；空库首次保存插入 version=1。
 */
public final class JdbcPoolBindingStateStore implements BindingStateStore {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;

    public JdbcPoolBindingStateStore(String jdbcUrl, String user, String password, String schema) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null || schema == null
                || !SCHEMA.matcher(schema).matches()) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid binding state store configuration");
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
        return "\"" + schema + "\".pool_binding_state";
    }

    @Override
    public Snapshot load() {
        try (Connection connection = connect(); PreparedStatement query = connection.prepareStatement(
                "SELECT revision, payload FROM " + table() + " WHERE id = 1")) {
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? new Snapshot(rs.getLong(1), rs.getString(2)) : new Snapshot(0, "");
            }
        } catch (SQLException failure) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "binding state unavailable");
        }
    }

    @Override
    public long save(String payload, long expectedRevision) {
        if (payload == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "binding state payload required");
        }
        try (Connection connection = connect()) {
            connection.setAutoCommit(false);
            try {
                if (expectedRevision == 0) {
                    try (PreparedStatement insert = connection.prepareStatement(
                            "INSERT INTO " + table() + " (id, revision, payload, updated_at) VALUES (1, 1, ?, ?)")) {
                        insert.setString(1, payload);
                        insert.setTimestamp(2, Timestamp.from(Instant.now()));
                        insert.executeUpdate();
                    }
                    connection.commit();
                    return 1;
                }
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + table() + " SET revision = revision + 1, payload = ?, updated_at = ? "
                                + "WHERE id = 1 AND revision = ?")) {
                    update.setString(1, payload);
                    update.setTimestamp(2, Timestamp.from(Instant.now()));
                    update.setLong(3, expectedRevision);
                    if (update.executeUpdate() != 1) {
                        connection.rollback();
                        throw new PoolBindingException(ErrorCode.VERSION_CONFLICT, "binding state version conflict");
                    }
                }
                connection.commit();
                return expectedRevision + 1;
            } catch (SQLException failure) {
                try {
                    connection.rollback();
                } catch (SQLException ignored) {
                    // 回滚失败不掩盖原始持久化错误
                }
                throw failure;
            }
        } catch (SQLException failure) {
            throw new PoolBindingException(ErrorCode.PROVIDER_UNAVAILABLE, "binding state persist failed");
        }
    }
}
