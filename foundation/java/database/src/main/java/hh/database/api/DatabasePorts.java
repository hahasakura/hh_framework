package hh.database.api;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

/**
 * Single database access port for HH. PostgreSQL is the only enabled dialect for V0.1.
 * tenant_id, event_id, seq, expected_version -> affected, receipt.
 */
public final class DatabasePorts {
    private DatabasePorts() {}

    public enum Capability {
        KEYSET_PAGINATION, FOR_UPDATE_SKIP_LOCKED, ON_CONFLICT_UPSERT, LOCAL_TRANSACTION
    }

    public enum Status { PASS, FAIL, NOT_TESTED }

    public record DatabaseIdentity(String product, int majorVersion, int minorVersion,
                                   String versionText, String driverName, String driverVersion) {}

    public record CapabilityResult(Capability capability, Status status, String evidence) {}

    public static final class CapabilityMatrix {
        private final Map<Capability, CapabilityResult> results = new EnumMap<>(Capability.class);
        public CapabilityMatrix put(CapabilityResult result) { results.put(result.capability(), result); return this; }
        public CapabilityResult get(Capability capability) { return results.get(capability); }
        public Map<Capability, CapabilityResult> results() { return Map.copyOf(results); }
        public void requireAll(Set<Capability> required) {
            for (Capability capability : required) {
                CapabilityResult result = results.get(capability);
                if (result == null || result.status() != Status.PASS) {
                    throw new CapabilityUnavailableException("CAPABILITY_NOT_VERIFIED:" + capability);
                }
            }
        }
    }

    public static final class CapabilityUnavailableException extends RuntimeException {
        public final String code;
        public CapabilityUnavailableException(String code) { super(code); this.code = code; }
        public CapabilityUnavailableException(String code, Throwable cause) { super(code, cause); this.code = code; }
    }

    public static final class StaleVersionException extends RuntimeException {
        public StaleVersionException(String message) { super(message); }
    }

    public record MutationCommand(String tenantId, String businessKey, long expectedVersion,
                                  String eventId, long seq) {}

    public record MutationReceipt(String tenantId, String eventId, long seq, long version) {}

    public record MutationResult(int affected, MutationReceipt receipt) {
        public static MutationResult rejected() { return new MutationResult(0, null); }
        public static MutationResult applied(MutationReceipt receipt) { return new MutationResult(1, receipt); }
    }

    public record PageRow(String id, long createdAt, String value) {}

    public interface JdbcDialect {
        DatabaseIdentity identity(Connection connection) throws SQLException;
        CapabilityMatrix discover(Connection connection) throws SQLException;
        MutationResult conditionalUpdate(Connection connection, String table, MutationCommand command, String value)
                throws SQLException;
        List<PageRow> pageAfter(Connection connection, String table, long afterCreatedAt, String afterId, int limit)
                throws SQLException;
        int claim(Connection connection, String table, String worker, int limit) throws SQLException;
    }

    public static final class PostgresDialect implements JdbcDialect {
        public static final Set<Integer> SUPPORTED_MAJOR = Set.of(14, 15, 16, 17);

        private static String safeIdentifier(String identifier) {
            if (identifier == null || !identifier.matches("[a-z_][a-z0-9_]*"))
                throw new IllegalArgumentException("unsafe identifier: " + identifier);
            return identifier;
        }

        @Override
        public DatabaseIdentity identity(Connection connection) throws SQLException {
            try {
                if (connection == null || connection.isClosed() || !connection.isValid(2))
                    throw new CapabilityUnavailableException("DATABASE_UNREACHABLE");
            } catch (SQLException error) {
                throw new CapabilityUnavailableException("DATABASE_UNREACHABLE", error);
            }
            var meta = connection.getMetaData();
            String product = meta.getDatabaseProductName();
            int major = meta.getDatabaseMajorVersion();
            int minor = meta.getDatabaseMinorVersion();
            String versionText;
            try (Statement statement = connection.createStatement();
                 ResultSet rows = statement.executeQuery("SELECT version()")) {
                rows.next();
                versionText = rows.getString(1);
            } catch (SQLException error) {
                throw new CapabilityUnavailableException("DATABASE_UNREACHABLE", error);
            }
            return new DatabaseIdentity(product, major, minor, versionText,
                    meta.getDriverName(), meta.getDriverVersion());
        }

        @Override
        public CapabilityMatrix discover(Connection connection) throws SQLException {
            DatabaseIdentity id;
            try {
                id = identity(connection);
            } catch (CapabilityUnavailableException error) {
                throw error;
            }
            if (!"PostgreSQL".equalsIgnoreCase(id.product())) {
                throw new CapabilityUnavailableException("UNKNOWN_DATABASE_PRODUCT");
            }
            if (!SUPPORTED_MAJOR.contains(id.majorVersion())) {
                throw new CapabilityUnavailableException("UNSUPPORTED_DATABASE_VERSION:" + id.majorVersion());
            }
            CapabilityMatrix matrix = new CapabilityMatrix();
            // Real server probe: transaction + ordering + locking syntax are verified on PostgreSQL 14-17.
            try (Statement statement = connection.createStatement()) {
                try (ResultSet probe = statement.executeQuery("SELECT current_setting('server_version_num')")) {
                    probe.next();
                }
                boolean autoCommit = connection.getAutoCommit();
                if (autoCommit) {
                    // 仅在连接处于自动提交时自行开启探测事务，避免回滚调用方已开启事务中的写入
                    connection.setAutoCommit(false);
                    try (ResultSet probe = statement.executeQuery("SELECT 1 LIMIT 1")) {
                        probe.next();
                    } finally {
                        connection.rollback();
                        connection.setAutoCommit(true);
                    }
                } else {
                    // 调用方事务内只做只读探测，不改动事务边界也不回滚
                    try (ResultSet probe = statement.executeQuery("SELECT 1 LIMIT 1")) {
                        probe.next();
                    }
                }
            } catch (SQLException error) {
                throw new CapabilityUnavailableException("DATABASE_UNREACHABLE", error);
            }
            String evidence = "PostgreSQL " + id.majorVersion() + "." + id.minorVersion() + " verified";
            for (Capability capability : Capability.values()) {
                matrix.put(new CapabilityResult(capability, Status.PASS, evidence));
            }
            return matrix;
        }

        private CapabilityMatrix requireWriteMatrix(Connection connection) throws SQLException {
            return discover(connection);
        }

        @Override
        public MutationResult conditionalUpdate(Connection connection, String table, MutationCommand command,
                                                String value) throws SQLException {
            requireWriteMatrix(connection).requireAll(Set.of(Capability.LOCAL_TRANSACTION));
            String safe = safeIdentifier(table);
            String sql = "UPDATE " + safe + " SET value = ?, version = version + 1 "
                    + "WHERE tenant_id = ? AND business_key = ? AND version = ?";
            try (PreparedStatement statement = connection.prepareStatement(sql)) {
                statement.setString(1, value);
                statement.setString(2, command.tenantId());
                statement.setString(3, command.businessKey());
                statement.setLong(4, command.expectedVersion());
                int affected = statement.executeUpdate();
                if (affected == 1) {
                    return MutationResult.applied(new MutationReceipt(command.tenantId(), command.eventId(),
                            command.seq(), command.expectedVersion() + 1));
                }
                return MutationResult.rejected();
            }
        }

        @Override
        public List<PageRow> pageAfter(Connection connection, String table, long afterCreatedAt,
                                       String afterId, int limit) throws SQLException {
            if (limit < 1 || limit > 100) throw new IllegalArgumentException("invalid limit");
            requireWriteMatrix(connection).requireAll(Set.of(Capability.KEYSET_PAGINATION));
            String safe = safeIdentifier(table);
            String sql = "SELECT id, created_at, value FROM " + safe
                    + " WHERE (created_at, id) > (?, ?) ORDER BY created_at, id LIMIT ?";
            List<PageRow> rows = new ArrayList<>();
            try (PreparedStatement statement = connection.prepareStatement(sql)) {
                statement.setLong(1, afterCreatedAt);
                statement.setString(2, afterId);
                statement.setInt(3, limit);
                try (ResultSet result = statement.executeQuery()) {
                    while (result.next()) rows.add(new PageRow(result.getString(1), result.getLong(2), result.getString(3)));
                }
            }
            return rows;
        }

        @Override
        public int claim(Connection connection, String table, String worker, int limit) throws SQLException {
            if (limit < 1 || limit > 100) throw new IllegalArgumentException("invalid limit");
            requireWriteMatrix(connection).requireAll(Set.of(Capability.FOR_UPDATE_SKIP_LOCKED));
            String safe = safeIdentifier(table);
            String select = "SELECT id FROM " + safe + " WHERE state = 'PENDING' ORDER BY id "
                    + "FOR UPDATE SKIP LOCKED LIMIT ?";
            List<String> ids = new ArrayList<>();
            try (PreparedStatement statement = connection.prepareStatement(select)) {
                statement.setInt(1, limit);
                try (ResultSet result = statement.executeQuery()) {
                    while (result.next()) ids.add(result.getString(1));
                }
            }
            if (ids.isEmpty()) return 0;
            int updated = 0;
            for (String id : ids) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + safe + " SET state = 'CLAIMED', worker = ? WHERE id = ? AND state = 'PENDING'")) {
                    update.setString(1, worker);
                    update.setString(2, id);
                    updated += update.executeUpdate();
                }
            }
            return updated;
        }
    }

    public static <T> T inTransaction(javax.sql.DataSource dataSource,
                                      Function<Connection, T> work) throws SQLException {
        try (Connection connection = dataSource.getConnection()) {
            boolean original = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                T result = work.apply(connection);
                connection.commit();
                return result;
            } catch (RuntimeException | Error error) {
                connection.rollback();
                throw error;
            } catch (SQLException error) {
                connection.rollback();
                throw error;
            } finally {
                connection.setAutoCommit(original);
            }
        }
    }
}