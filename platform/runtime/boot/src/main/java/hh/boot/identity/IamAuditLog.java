package hh.boot.identity;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * IAM 操作审计（P10 最小切片）：管理台登录/退出与目录、应用、凭据写操作落库到 iam_audit.audit_event，
 * 管理台展示最近审计记录。审计写入采用尽力而为策略，失败只记录告警，不影响主业务流程。
 */
@Component
public class IamAuditLog {
    private static final Logger log = LoggerFactory.getLogger(IamAuditLog.class);
    private static final int MAX_ACTOR = 128;
    private static final int MAX_TARGET = 200;
    private static final int MAX_DETAIL = 500;

    /** 审计事件视图：outcome 取 OK / DENIED。 */
    public record Event(long id, Instant occurredAt, String actor, String action, String target, String outcome,
                        String detail) {
    }

    private String jdbcUrl;
    private String dbUser;
    private String dbPassword;

    public IamAuditLog(@Value("${hh.database.url:}") String databaseUrl) {
        String[] db = IamIdentity.parseDatabaseUrl(databaseUrl);
        if (db != null) {
            jdbcUrl = db[0];
            dbUser = db[1];
            dbPassword = db[2];
        }
    }

    /** 写入一条审计事件（脱敏字段由调用方保证，不落密码与令牌原文）。 */
    public void record(String actor, String action, String target, boolean ok, String detail) {
        if (jdbcUrl == null) {
            return;
        }
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement insert = connection.prepareStatement(
                     "INSERT INTO iam_audit.audit_event (occurred_at, actor, action, target, outcome, detail) "
                             + "VALUES (?, ?, ?, ?, ?, ?)")) {
            insert.setTimestamp(1, Timestamp.from(Instant.now()));
            insert.setString(2, truncate(actor, MAX_ACTOR));
            insert.setString(3, truncate(action, MAX_ACTOR));
            insert.setString(4, truncate(target, MAX_TARGET));
            insert.setString(5, ok ? "OK" : "DENIED");
            insert.setString(6, truncate(detail, MAX_DETAIL));
            insert.executeUpdate();
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 审计写入失败：{}", failure.getMessage());
        }
    }

    /** 查询最近审计事件（按时间倒序）。 */
    public List<Event> recent(int limit) {
        List<Event> events = new ArrayList<>();
        if (jdbcUrl == null) {
            return events;
        }
        int safeLimit = Math.max(1, Math.min(limit, 200));
        try (Connection connection = DriverManager.getConnection(jdbcUrl, dbUser, dbPassword);
             PreparedStatement query = connection.prepareStatement(
                     "SELECT id, occurred_at, actor, action, target, outcome, detail FROM iam_audit.audit_event "
                             + "ORDER BY id DESC LIMIT ?")) {
            query.setInt(1, safeLimit);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    Timestamp at = rs.getTimestamp(2);
                    events.add(new Event(rs.getLong(1), at == null ? null : at.toInstant(), rs.getString(3),
                            rs.getString(4), rs.getString(5), rs.getString(6), rs.getString(7)));
                }
            }
        } catch (RuntimeException | SQLException failure) {
            log.warn("IAM 审计查询失败：{}", failure.getMessage());
        }
        return events;
    }

    private static String truncate(String value, int max) {
        if (value == null) {
            return "";
        }
        return value.length() <= max ? value : value.substring(0, max);
    }
}
