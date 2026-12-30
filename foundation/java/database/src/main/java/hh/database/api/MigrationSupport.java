package hh.database.api;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.flywaydb.core.Flyway;

/** Flyway migration adapter and single-owner table registry. */
public final class MigrationSupport {
    private MigrationSupport() {}

    public record MigrationResult(String schema, String target, int applied, int historyRows) {}

    public static final class MigrationOwnershipException extends RuntimeException {
        public MigrationOwnershipException(String message) { super(message); }
    }

    public static MigrationResult migrate(String url, String user, String password, String schema,
                                          String filesystemLocation, String target) {
        var config = Flyway.configure()
                .dataSource(url, user, password)
                .schemas(schema)
                .defaultSchema(schema)
                .locations("filesystem:" + filesystemLocation)
                .createSchemas(false)
                .cleanDisabled(true)
                .validateOnMigrate(true);
        if (target != null) config.target(target);
        var flyway = config.load();
        var result = flyway.migrate();
        int rows = 0;
        try (Connection connection = java.sql.DriverManager.getConnection(url, user, password);
             Statement statement = connection.createStatement();
             ResultSet rs = statement.executeQuery("SELECT count(*) FROM " + quote(schema) + ".flyway_schema_history")) {
            rs.next();
            rows = rs.getInt(1);
        } catch (SQLException error) {
            throw new IllegalStateException("history query failed", error);
        }
        return new MigrationResult(schema, target == null ? "latest" : target, result.migrationsExecuted, rows);
    }

    private static String quote(String identifier) {
        if (identifier == null || !identifier.matches("[a-z_][a-z0-9_]*"))
            throw new IllegalArgumentException("unsafe identifier");
        return "\"" + identifier + "\"";
    }

    /** Registers CREATE TABLE declarations; the same table declared by two owners is rejected. */
    public static final class MigrationOwnership {
        private static final Pattern CREATE_TABLE = Pattern.compile(
                "(?i)create\\s+table\\s+(?:if\\s+not\\s+exists\\s+)?([a-z_][a-z0-9_]*)");
        private final Map<String, String> owners = new HashMap<>();

        public MigrationOwnership register(String owner, String sql) {
            Matcher matcher = CREATE_TABLE.matcher(sql == null ? "" : sql);
            while (matcher.find()) {
                String table = matcher.group(1).toLowerCase();
                String existing = owners.putIfAbsent(table, owner);
                if (existing != null && !existing.equals(owner)) {
                    throw new MigrationOwnershipException("MIGRATION_TABLE_CONFLICT:" + table
                            + ":" + existing + ":" + owner);
                }
            }
            return this;
        }

        public Map<String, String> owners() { return Map.copyOf(owners); }
    }
}