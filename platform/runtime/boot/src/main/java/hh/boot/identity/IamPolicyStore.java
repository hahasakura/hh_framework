package hh.boot.identity;

import hh.policy.domain.DecisionService;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * P07 授权策略持久化（iam_policy.policy_row）：管理台授权策略从内存种子升级为 PostgreSQL 持久化，
 * 启动时加载全部策略到 DecisionService，策略增删启停后整体重载决策引擎。
 */
@Component
public class IamPolicyStore {
    private static final Logger log = LoggerFactory.getLogger(IamPolicyStore.class);

    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;

    public IamPolicyStore(@Value("${hh.database.url:}") String databaseUrl) {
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

    /** 读取全部策略（按 policy_id 排序）。 */
    public List<DecisionService.PolicyRow> loadAll() {
        List<DecisionService.PolicyRow> rows = new ArrayList<>();
        if (!available()) {
            return rows;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT policy_id, subject_kind, subject_id, resource_id, action_id, scope_kind, org_ids, "
                             + "allowed_fields, denied_fields, starts_at, ends_at, revision, enabled "
                             + "FROM iam_policy.policy_row ORDER BY policy_id");
             ResultSet rs = query.executeQuery()) {
            while (rs.next()) {
                rows.add(new DecisionService.PolicyRow(
                        rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getString(5),
                        DecisionService.ScopeKind.valueOf(rs.getString(6)), splitList(rs.getString(7)),
                        new LinkedHashSet<>(splitList(rs.getString(8))), new LinkedHashSet<>(splitList(rs.getString(9))),
                        rs.getTimestamp(10).toInstant(), rs.getTimestamp(11).toInstant(), rs.getLong(12), rs.getBoolean(13)));
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 策略加载失败：{}", failure.getMessage());
        }
        return rows;
    }

    public Optional<DecisionService.PolicyRow> find(String policyId) {
        if (!available() || policyId == null) {
            return Optional.empty();
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT policy_id, subject_kind, subject_id, resource_id, action_id, scope_kind, org_ids, "
                             + "allowed_fields, denied_fields, starts_at, ends_at, revision, enabled "
                             + "FROM iam_policy.policy_row WHERE policy_id = ?")) {
            query.setString(1, policyId);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    return Optional.empty();
                }
                return Optional.of(new DecisionService.PolicyRow(
                        rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getString(5),
                        DecisionService.ScopeKind.valueOf(rs.getString(6)), splitList(rs.getString(7)),
                        new LinkedHashSet<>(splitList(rs.getString(8))), new LinkedHashSet<>(splitList(rs.getString(9))),
                        rs.getTimestamp(10).toInstant(), rs.getTimestamp(11).toInstant(), rs.getLong(12), rs.getBoolean(13)));
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 策略查询失败：{}", failure.getMessage());
            return Optional.empty();
        }
    }

    /** 插入或覆盖策略行。 */
    public void save(DecisionService.PolicyRow row) {
        if (!available()) {
            return;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement upsert = connection.prepareStatement(
                     "INSERT INTO iam_policy.policy_row (policy_id, subject_kind, subject_id, resource_id, action_id, "
                             + "scope_kind, org_ids, allowed_fields, denied_fields, starts_at, ends_at, revision, enabled, "
                             + "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                             + "ON CONFLICT (policy_id) DO UPDATE SET subject_kind = EXCLUDED.subject_kind, "
                             + "subject_id = EXCLUDED.subject_id, resource_id = EXCLUDED.resource_id, "
                             + "action_id = EXCLUDED.action_id, scope_kind = EXCLUDED.scope_kind, "
                             + "org_ids = EXCLUDED.org_ids, allowed_fields = EXCLUDED.allowed_fields, "
                             + "denied_fields = EXCLUDED.denied_fields, starts_at = EXCLUDED.starts_at, "
                             + "ends_at = EXCLUDED.ends_at, revision = EXCLUDED.revision, enabled = EXCLUDED.enabled, "
                             + "updated_at = EXCLUDED.updated_at")) {
            upsert.setString(1, row.policyId());
            upsert.setString(2, row.subjectKind());
            upsert.setString(3, row.subjectId());
            upsert.setString(4, row.resourceId());
            upsert.setString(5, row.actionId());
            upsert.setString(6, row.kind().name());
            upsert.setString(7, join(row.orgIds()));
            upsert.setString(8, join(row.allowedFields()));
            upsert.setString(9, join(row.deniedFields()));
            upsert.setTimestamp(10, Timestamp.from(row.startsAt()));
            upsert.setTimestamp(11, Timestamp.from(row.endsAt()));
            upsert.setLong(12, row.revision());
            upsert.setBoolean(13, row.enabled());
            upsert.setTimestamp(14, Timestamp.from(Instant.now()));
            upsert.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("策略保存失败：" + failure.getMessage(), failure);
        }
    }

    /** 启用/停用策略并提升修订号；返回是否命中。 */
    public boolean toggle(String policyId, boolean enabled) {
        if (!available()) {
            return false;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement update = connection.prepareStatement(
                     "UPDATE iam_policy.policy_row SET enabled = ?, revision = revision + 1, updated_at = ? "
                             + "WHERE policy_id = ?")) {
            update.setBoolean(1, enabled);
            update.setTimestamp(2, Timestamp.from(Instant.now()));
            update.setString(3, policyId);
            return update.executeUpdate() > 0;
        } catch (RuntimeException | SQLException failure) {
            throw new IllegalStateException("策略更新失败：" + failure.getMessage(), failure);
        }
    }

    private static String join(Iterable<String> values) {
        StringBuilder joined = new StringBuilder();
        if (values != null) {
            for (String value : values) {
                if (value == null || value.isBlank()) {
                    continue;
                }
                if (joined.length() > 0) {
                    joined.append(',');
                }
                joined.append(value.trim());
            }
        }
        return joined.toString();
    }

    private static List<String> splitList(String raw) {
        List<String> values = new ArrayList<>();
        if (raw == null || raw.isBlank()) {
            return values;
        }
        for (String part : raw.split(",")) {
            if (!part.isBlank()) {
                values.add(part.trim());
            }
        }
        return values;
    }
}
