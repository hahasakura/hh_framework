package hh.boot.identity;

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
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * P05 授权工作台持久化（iam_grants）：角色（权限上限）、按成员/组织授予的授权行与批次审计。
 * 授予在单事务内校验角色上限并写入授权行与审计行；撤销/停用角色同步写审计。
 */
@Component
public class IamGrantStore {
    private static final Logger log = LoggerFactory.getLogger(IamGrantStore.class);

    public record RoleView(String tenantId, String roleId, String appId, String name, Set<String> permissions,
                           boolean enabled, int version, Instant createdAt) {
    }

    public record GrantView(long id, String tenantId, String roleId, String memberId, String orgId,
                            Set<String> permissions, Instant startsAt, Instant endsAt, String status, Instant createdAt) {
    }

    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;

    public IamGrantStore(@Value("${hh.database.url:}") String databaseUrl) {
        String[] db = IamIdentity.parseDatabaseUrl(databaseUrl);
        if (db != null) {
            jdbcUrl = db[0];
            dbUser = db[1];
            dbPassword = db[2];
        }
    }

    public boolean available() {
        return jdbcUrl != null;
    }

    public List<RoleView> roles(String tenantId) {
        List<RoleView> rows = new ArrayList<>();
        if (!available()) {
            return rows;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT tenant_id, role_id, app_id, name, permissions, enabled, version, created_at "
                             + "FROM iam_grants.role WHERE tenant_id = ? ORDER BY role_id")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(new RoleView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            split(rs.getString(5)), rs.getBoolean(6), rs.getInt(7), rs.getTimestamp(8).toInstant()));
                }
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 角色列表加载失败：{}", failure.getMessage());
        }
        return rows;
    }

    public List<GrantView> grants(String tenantId) {
        List<GrantView> rows = new ArrayList<>();
        if (!available()) {
            return rows;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT id, tenant_id, role_id, member_id, org_id, permissions, starts_at, ends_at, status, created_at "
                             + "FROM iam_grants.grant_row WHERE tenant_id = ? ORDER BY id DESC LIMIT 200")) {
            query.setString(1, tenantId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(new GrantView(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), split(rs.getString(6)), rs.getTimestamp(7).toInstant(),
                            rs.getTimestamp(8).toInstant(), rs.getString(9), rs.getTimestamp(10).toInstant()));
                }
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 授权列表加载失败：{}", failure.getMessage());
        }
        return rows;
    }

    public synchronized RoleView createRole(String tenantId, String roleId, String name, String permissionsRaw,
                                            String actor) {
        if (!available()) {
            throw new IllegalStateException("授权存储不可用");
        }
        String rid = roleId == null ? "" : roleId.trim();
        if (!rid.matches("^[a-z][a-z0-9:_-]{1,47}$")) {
            throw new IllegalArgumentException("角色标识需为 2-48 位小写字母/数字/: _ -，且以字母开头");
        }
        Set<String> permissions = parsePermissions(permissionsRaw);
        if (permissions.isEmpty()) {
            throw new IllegalArgumentException("角色至少需要一个权限（例如 order:read user:manage）");
        }
        String roleName = name == null || name.isBlank() ? rid : name.trim();
        Instant now = Instant.now();
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword)) {
            connection.setAutoCommit(false);
            try {
                try (PreparedStatement insert = connection.prepareStatement(
                        "INSERT INTO iam_grants.role (tenant_id, role_id, app_id, name, permissions, enabled, version, "
                                + "created_at, updated_at) VALUES (?, ?, 'hh-iam', ?, ?, true, 1, ?, ?)")) {
                    insert.setString(1, tenantId);
                    insert.setString(2, rid);
                    insert.setString(3, roleName);
                    insert.setString(4, String.join(" ", permissions));
                    insert.setTimestamp(5, Timestamp.from(now));
                    insert.setTimestamp(6, Timestamp.from(now));
                    insert.executeUpdate();
                }
                audit(connection, "ROLE_CREATE", actor, tenantId, rid, "permissions=" + String.join(" ", permissions));
                connection.commit();
                return new RoleView(tenantId, rid, "hh-iam", roleName, permissions, true, 1, now);
            } catch (SQLException failure) {
                connection.rollback();
                if (failure.getSQLState() != null && failure.getSQLState().startsWith("23")) {
                    throw new IllegalArgumentException("角色已存在：" + rid);
                }
                throw failure;
            } catch (RuntimeException failure) {
                connection.rollback();
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("角色创建失败：" + failure.getMessage());
        }
    }

    public synchronized void toggleRole(String tenantId, String roleId, boolean enabled, String actor) {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword)) {
            connection.setAutoCommit(false);
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE iam_grants.role SET enabled = ?, version = version + 1, updated_at = ? "
                            + "WHERE tenant_id = ? AND role_id = ?")) {
                update.setBoolean(1, enabled);
                update.setTimestamp(2, Timestamp.from(Instant.now()));
                update.setString(3, tenantId);
                update.setString(4, roleId);
                if (update.executeUpdate() == 0) {
                    connection.rollback();
                    throw new IllegalArgumentException("角色不存在：" + roleId);
                }
                audit(connection, "ROLE_TOGGLE", actor, tenantId, roleId, enabled ? "enabled=true" : "enabled=false");
                connection.commit();
            } catch (RuntimeException failure) {
                if (!connection.isClosed() && connection.getAutoCommit() == false) {
                    connection.rollback();
                }
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("角色状态更新失败：" + failure.getMessage());
        }
    }

    /** 授权批次：校验角色启用与权限上限（子集），单事务写入授权行与审计行。 */
    public synchronized GrantView grantRole(String tenantId, String roleId, String memberId, String orgId,
                                            String permissionsRaw, int days, String actor) {
        if (!available()) {
            throw new IllegalStateException("授权存储不可用");
        }
        String mid = memberId == null ? "" : memberId.trim();
        String rid = roleId == null ? "" : roleId.trim();
        if (mid.isBlank() || rid.isBlank()) {
            throw new IllegalArgumentException("角色与成员必填");
        }
        int validDays = days <= 0 ? 365 : Math.min(days, 3650);
        Instant now = Instant.now();
        Instant endsAt = now.plus(Duration.ofDays(validDays));
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword)) {
            connection.setAutoCommit(false);
            try {
                Set<String> ceiling = new LinkedHashSet<>();
                boolean enabled;
                try (PreparedStatement roleQuery = connection.prepareStatement(
                        "SELECT permissions, enabled FROM iam_grants.role WHERE tenant_id = ? AND role_id = ?")) {
                    roleQuery.setString(1, tenantId);
                    roleQuery.setString(2, rid);
                    try (ResultSet rs = roleQuery.executeQuery()) {
                        if (!rs.next()) {
                            connection.rollback();
                            throw new IllegalArgumentException("角色不存在：" + rid);
                        }
                        ceiling.addAll(split(rs.getString(1)));
                        enabled = rs.getBoolean(2);
                    }
                }
                if (!enabled) {
                    connection.rollback();
                    throw new IllegalArgumentException("角色已停用，不能授予：" + rid);
                }
                Set<String> requested = permissionsRaw == null || permissionsRaw.isBlank()
                        ? ceiling : parsePermissions(permissionsRaw);
                if (requested.isEmpty() || !ceiling.containsAll(requested)) {
                    connection.rollback();
                    throw new IllegalArgumentException("授予权限不能超出角色上限：" + String.join(" ", ceiling));
                }
                long id;
                try (PreparedStatement insert = connection.prepareStatement(
                        "INSERT INTO iam_grants.grant_row (tenant_id, role_id, member_id, org_id, permissions, starts_at, "
                                + "ends_at, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)",
                        Statement.RETURN_GENERATED_KEYS)) {
                    insert.setString(1, tenantId);
                    insert.setString(2, rid);
                    insert.setString(3, mid);
                    insert.setString(4, orgId == null ? "" : orgId.trim());
                    insert.setString(5, String.join(" ", requested));
                    insert.setTimestamp(6, Timestamp.from(now));
                    insert.setTimestamp(7, Timestamp.from(endsAt));
                    insert.setTimestamp(8, Timestamp.from(now));
                    insert.executeUpdate();
                    try (ResultSet keys = insert.getGeneratedKeys()) {
                        keys.next();
                        id = keys.getLong(1);
                    }
                }
                audit(connection, "GRANT_APPLY", actor, tenantId, rid,
                        "grant=" + id + ";member=" + mid + ";permissions=" + String.join(" ", requested) + ";days=" + validDays);
                connection.commit();
                return new GrantView(id, tenantId, rid, mid, orgId == null ? "" : orgId.trim(), requested, now, endsAt,
                        "ACTIVE", now);
            } catch (RuntimeException failure) {
                if (!connection.isClosed() && connection.getAutoCommit() == false) {
                    connection.rollback();
                }
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("授权批次提交失败：" + failure.getMessage());
        }
    }

    public synchronized void revokeGrant(String tenantId, long grantId, String actor) {
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword)) {
            connection.setAutoCommit(false);
            try {
                String roleId = "-";
                try (PreparedStatement query = connection.prepareStatement(
                        "SELECT role_id FROM iam_grants.grant_row WHERE tenant_id = ? AND id = ?")) {
                    query.setString(1, tenantId);
                    query.setLong(2, grantId);
                    try (ResultSet rs = query.executeQuery()) {
                        if (rs.next()) {
                            roleId = rs.getString(1);
                        }
                    }
                }
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE iam_grants.grant_row SET status = 'REVOKED' WHERE tenant_id = ? AND id = ? AND status = 'ACTIVE'")) {
                    update.setString(1, tenantId);
                    update.setLong(2, grantId);
                    if (update.executeUpdate() == 0) {
                        connection.rollback();
                        throw new IllegalArgumentException("授权记录不存在或已撤销：" + grantId);
                    }
                }
                audit(connection, "GRANT_REVOKE", actor, tenantId, roleId, "grant=" + grantId);
                connection.commit();
            } catch (RuntimeException failure) {
                if (!connection.isClosed() && connection.getAutoCommit() == false) {
                    connection.rollback();
                }
                throw failure;
            }
        } catch (SQLException failure) {
            throw new IllegalStateException("授权撤销失败：" + failure.getMessage());
        }
    }

    /** 汇总成员当前生效权限（授权 ACTIVE、未过期、角色启用）。 */
    public Set<String> permissionsFor(String tenantId, String memberId) {
        Set<String> permissions = new LinkedHashSet<>();
        if (!available() || memberId == null || memberId.isBlank()) {
            return permissions;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT g.permissions FROM iam_grants.grant_row g JOIN iam_grants.role r "
                             + "ON r.tenant_id = g.tenant_id AND r.role_id = g.role_id "
                             + "WHERE g.tenant_id = ? AND g.member_id = ? AND g.status = 'ACTIVE' AND r.enabled = true "
                             + "AND g.starts_at <= now() AND g.ends_at > now()")) {
            query.setString(1, tenantId);
            query.setString(2, memberId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    permissions.addAll(split(rs.getString(1)));
                }
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 权限汇总失败：{}", failure.getMessage());
        }
        return permissions;
    }

    private static void audit(Connection connection, String action, String actor, String tenantId, String roleId,
                              String detail) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO iam_grants.grant_audit (batch_id, actor, tenant_id, role_id, action, detail) "
                        + "VALUES (?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, "bat_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12));
            insert.setString(2, actor == null ? "unknown" : actor);
            insert.setString(3, tenantId);
            insert.setString(4, roleId == null ? "-" : roleId);
            insert.setString(5, action);
            insert.setString(6, detail == null ? "" : detail);
            insert.executeUpdate();
        }
    }

    private static Set<String> parsePermissions(String raw) {
        Set<String> values = new LinkedHashSet<>();
        if (raw == null || raw.isBlank()) {
            return values;
        }
        for (String part : raw.trim().split("[\\s,]+")) {
            if (part.matches("^[A-Za-z0-9_.:-]{1,64}$")) {
                values.add(part);
            }
        }
        return values;
    }

    private static Set<String> split(String raw) {
        return parsePermissions(raw);
    }
}
