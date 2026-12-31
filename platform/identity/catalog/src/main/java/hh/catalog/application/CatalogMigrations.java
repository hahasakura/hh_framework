package hh.catalog.application;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Properties;
import org.flywaydb.core.Flyway;

/** P04 应用登记独立迁移入口：仅执行 catalog schema 下登记/目录迁移并读回历史行数。 */
public final class CatalogMigrations {
    private CatalogMigrations() {
    }

    public record MigrationResult(String schema, String target, int applied, int historyRows) {
    }

    public static MigrationResult migrate(String jdbcUrl, String user, String password, String schema,
                                          String filesystemLocation, String target) {
        if (schema == null || !schema.matches("^[a-z_][a-z0-9_]*$")) {
            throw new CatalogService.CatalogException(CatalogService.ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        var config = Flyway.configure()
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
}
