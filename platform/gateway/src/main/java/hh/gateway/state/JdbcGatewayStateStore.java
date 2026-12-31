package hh.gateway.state;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Objects;
import java.util.Properties;
import java.util.regex.Pattern;

/**
 * P06 PostgreSQL 共享状态适配器：操作上下文与操作结果保存在网关自有 schema 的表中，
 * 供多个独立网关实例共享；不读取其他领域私有表。表结构见
 * {@code platform/gateway/src/main/resources/db/migration/gateway/V1__gateway_state.sql}。
 * 每个写操作使用单事务 + 行锁/条件更新保证并发原子性；数据库异常抛 {@link StateUnavailable} 失败关闭。
 */
public final class JdbcGatewayStateStore implements GatewayStateStore {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]{0,62}$");
    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;

    public JdbcGatewayStateStore(String jdbcUrl, String user, String password, String schema) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new IllegalArgumentException("unsafe schema");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
    }

    @Override
    public ContextData findContext(String contextRef) {
        if (contextRef == null) {
            return null;
        }
        String sql = "SELECT context_ref, subject, pool_id, app_id, entry_id, tenant_id, member_id, org_id, tab_id, "
                + "revision, expires_at, superseded, session_version FROM " + table("gateway_context")
                + " WHERE context_ref = ?";
        try (Connection connection = connect();
             PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, contextRef);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new ContextData(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getString(6), rs.getString(7), rs.getString(8), rs.getString(9),
                        rs.getInt(10), rs.getTimestamp(11).toInstant(), rs.getBoolean(12), rs.getInt(13));
            }
        } catch (SQLException failure) {
            throw new StateUnavailable("CONTEXT_READ_FAILED", failure);
        }
    }

    @Override
    public void saveContext(ContextData context) {
        String sql = "INSERT INTO " + table("gateway_context") + " (context_ref, subject, pool_id, app_id, entry_id, "
                + "tenant_id, member_id, org_id, tab_id, revision, expires_at, superseded, session_version, created_at) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())";
        try (Connection connection = connect();
             PreparedStatement insert = connection.prepareStatement(sql)) {
            insert.setString(1, context.contextRef());
            insert.setString(2, context.subject());
            insert.setString(3, context.poolId());
            insert.setString(4, context.appId());
            insert.setString(5, context.entryId());
            insert.setString(6, context.tenantId());
            insert.setString(7, context.memberId());
            insert.setString(8, context.orgId());
            insert.setString(9, context.tabId());
            insert.setInt(10, context.revision());
            insert.setTimestamp(11, Timestamp.from(context.expiresAt()));
            insert.setBoolean(12, context.superseded());
            insert.setInt(13, context.sessionVersion());
            insert.executeUpdate();
        } catch (SQLException failure) {
            throw new StateUnavailable("CONTEXT_WRITE_FAILED", failure);
        }
    }

    @Override
    public boolean supersedeContext(String contextRef) {
        String sql = "UPDATE " + table("gateway_context") + " SET superseded = true WHERE context_ref = ? AND superseded = false";
        try (Connection connection = connect();
             PreparedStatement update = connection.prepareStatement(sql)) {
            update.setString(1, contextRef);
            return update.executeUpdate() == 1;
        } catch (SQLException failure) {
            throw new StateUnavailable("CONTEXT_WRITE_FAILED", failure);
        }
    }

    @Override
    public OperationData findOperation(String idemKey) {
        if (idemKey == null) {
            return null;
        }
        String sql = "SELECT actor, tenant_id, action, idem_key, state, result_ref, expires_at FROM "
                + table("gateway_operation") + " WHERE idem_key = ?";
        try (Connection connection = connect();
             PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, idemKey);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return null;
                }
                return new OperationData(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getString(6), rs.getTimestamp(7).toInstant());
            }
        } catch (SQLException failure) {
            throw new StateUnavailable("OPERATION_READ_FAILED", failure);
        }
    }

    @Override
    public void saveOperation(OperationData operation) {
        String sql = "INSERT INTO " + table("gateway_operation") + " (idem_key, actor, tenant_id, action, state, "
                + "result_ref, expires_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, now()) "
                + "ON CONFLICT (idem_key) DO UPDATE SET actor = EXCLUDED.actor, tenant_id = EXCLUDED.tenant_id, "
                + "action = EXCLUDED.action, state = EXCLUDED.state, result_ref = EXCLUDED.result_ref, "
                + "expires_at = EXCLUDED.expires_at, updated_at = now()";
        try (Connection connection = connect();
             PreparedStatement upsert = connection.prepareStatement(sql)) {
            upsert.setString(1, operation.idemKey());
            upsert.setString(2, operation.actor());
            upsert.setString(3, operation.tenantId());
            upsert.setString(4, operation.action());
            upsert.setString(5, operation.state());
            upsert.setString(6, operation.resultRef());
            upsert.setTimestamp(7, Timestamp.from(operation.expiresAt()));
            upsert.executeUpdate();
        } catch (SQLException failure) {
            throw new StateUnavailable("OPERATION_WRITE_FAILED", failure);
        }
    }

    @Override
    public boolean compareAndSetOperation(String idemKey, String expectedState, String expectedResultRef,
                                          OperationData next) {
        String sql = "UPDATE " + table("gateway_operation") + " SET state = ?, result_ref = ?, expires_at = ?, "
                + "updated_at = now() WHERE idem_key = ? AND state = ? AND result_ref IS NOT DISTINCT FROM ?";
        try (Connection connection = connect();
             PreparedStatement update = connection.prepareStatement(sql)) {
            update.setString(1, next.state());
            update.setString(2, next.resultRef());
            update.setTimestamp(3, Timestamp.from(next.expiresAt()));
            update.setString(4, idemKey);
            update.setString(5, expectedState);
            update.setString(6, expectedResultRef);
            return update.executeUpdate() == 1;
        } catch (SQLException failure) {
            throw new StateUnavailable("OPERATION_WRITE_FAILED", failure);
        }
    }

    @Override
    public boolean hasOpenUnknown(String actor, String tenantId, String action, Instant now) {
        String sql = "SELECT 1 FROM " + table("gateway_operation") + " WHERE actor = ? AND tenant_id = ? "
                + "AND action = ? AND state = 'UNKNOWN' AND expires_at > ? LIMIT 1";
        try (Connection connection = connect();
             PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, actor);
            query.setString(2, tenantId);
            query.setString(3, action);
            query.setTimestamp(4, Timestamp.from(now));
            try (ResultSet rs = query.executeQuery()) {
                return rs.next();
            }
        } catch (SQLException failure) {
            throw new StateUnavailable("OPERATION_READ_FAILED", failure);
        }
    }

    public static boolean sameKey(String first, String second) {
        return Objects.equals(first, second);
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
}
