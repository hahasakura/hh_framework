package hh.sso.application;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * H05 全局 SSO 会话与认证审计端口。
 *
 * <p>会话以池、主体、设备摘要为边界：同池同设备按策略复用（复用会轮换会话密钥，只存哈希），跨池与强度不足不复用；
 * 空闲/绝对到期、账号停用关闭、撤权或凭据代次变化后旧会话一律拒绝，状态以 PostgreSQL 为权威、重启不复活；
 * 账号/凭据端口状态未知时失败关闭（fail-closed）不放行。
 * 认证成功、复用、拒绝、失败、撤销与过期在同一事务写入脱敏审计事实与发件箱，不记录密码、令牌、验证码或完整登录标识；
 * 发件箱投递失败可重试补送，借助 event_id 与行锁保证同一事件不重复投递。
 */
public final class Sso {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Pattern CODE = Pattern.compile("^[A-Z0-9_-]{1,64}$");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Set<String> TABLES = Set.of("sso_session", "auth_audit", "auth_audit_outbox");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final SessionPolicy policy;
    private final AccountStatePort accountPort;
    private final CredentialVersionPort credentialPort;

    private Sso(String jdbcUrl, String user, String password, String schema, SessionPolicy policy,
                AccountStatePort accountPort, CredentialVersionPort credentialPort) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        if (policy == null || accountPort == null || credentialPort == null) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "policy and ports required");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.policy = policy;
        this.accountPort = accountPort;
        this.credentialPort = credentialPort;
    }

    /** 装配入口：账号状态与凭据代次端口由运行壳接入 H02/H03 公开接口。 */
    public static Sso of(String jdbcUrl, String user, String password, String schema, SessionPolicy policy,
                         AccountStatePort accountPort, CredentialVersionPort credentialPort) {
        return new Sso(jdbcUrl, user, password, schema, policy, accountPort, credentialPort);
    }

    // ---------- 对外类型与端口 ----------

    public enum ErrorCode {
        INVALID_INPUT, NOT_FOUND, STRENGTH_INSUFFICIENT, ACCOUNT_DISABLED, ACCOUNT_CLOSED, STATE_UNKNOWN
    }

    public static final class SsoException extends RuntimeException {
        private final ErrorCode errorCode;

        public SsoException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 会话策略：空闲时限、绝对时限与最低认证强度。 */
    public record SessionPolicy(Duration idleTimeout, Duration absoluteTimeout, int minStrength) {
        public SessionPolicy {
            if (idleTimeout == null || idleTimeout.isZero() || idleTimeout.isNegative()
                    || absoluteTimeout == null || absoluteTimeout.isZero() || absoluteTimeout.isNegative()
                    || minStrength < 1) {
                throw new SsoException(ErrorCode.INVALID_INPUT, "invalid session policy");
            }
        }

        public static SessionPolicy defaults() {
            return new SessionPolicy(Duration.ofMinutes(30), Duration.ofHours(8), 1);
        }
    }

    /** 账号状态公开端口：返回 ACTIVE/DISABLED/CLOSED，未知或异常由 Sso 按失败关闭处理。 */
    public interface AccountStatePort {
        String state(String poolId, String principalId);
    }

    /** 凭据代次公开端口：返回主体当前凭据版本，未知或异常按失败关闭处理。 */
    public interface CredentialVersionPort {
        Long version(String poolId, String principalId);
    }

    /** 审计投递端口（由 P10 消费适配器实现）；抛异常视为投递失败可重试补送。 */
    public interface AuditDeliveryPort {
        void deliver(String eventId, String payload);
    }

    /** 认证受理回执：只返回一次原始会话密钥；复用时会话密钥已轮换。 */
    public record SessionGrant(String sessionId, String sessionSecret, boolean reused, int strength, Instant authTime,
                               Instant idleExpiresAt, Instant absoluteExpiresAt) {
    }

    public record Verification(boolean allowed, String reason, String sessionId, long credentialVersion) {
        static Verification denied(String reason, String sessionId, long credentialVersion) {
            return new Verification(false, reason, sessionId, credentialVersion);
        }
    }

    public record DeliveryReport(int attempted, int delivered, int failed) {
    }

    public record SessionView(String id, String poolId, String principalId, int strength, String deviceDigest,
                              long credentialVersion, String state, Instant authTime, Instant lastSeenAt,
                              Instant idleExpiresAt, Instant absoluteExpiresAt, Instant revokedAt, String revokeReason,
                              long version) {
    }

    // ---------- 认证与复用 ----------

    /**
     * 认证受理：校验账号状态与凭据代次，按策略复用同池同设备且强度足够的活动会话（轮换密钥），
     * 否则建立新会话。账号非活动、状态未知、强度不足会写脱敏拒绝审计并抛出 SsoException，不产生新会话。
     */
    public SessionGrant authenticate(String poolId, String principalId, int strength, String deviceLabel, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireInput(deviceLabel, "deviceLabel");
        if (strength < 1) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "strength must be >= 1");
        }
        String subject = subjectDigest(poolId, principalId);
        String device = sha256Hex(deviceLabel);
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            String account = readAccount(poolId, principalId);
            if (account == null || account.isBlank()) {
                writeAudit(connection, poolId, "AUTH_DENIED", "DENIED", "STATE_UNKNOWN", subject, null, null, device,
                        null, "");
                connection.commit();
                throw new SsoException(ErrorCode.STATE_UNKNOWN, "account state unknown");
            }
            if (!"ACTIVE".equals(account)) {
                boolean closed = "CLOSED".equals(account);
                writeAudit(connection, poolId, "AUTH_DENIED", "DENIED", closed ? "ACCOUNT_CLOSED" : "ACCOUNT_DISABLED",
                        subject, null, null, device, null, "");
                connection.commit();
                throw new SsoException(closed ? ErrorCode.ACCOUNT_CLOSED : ErrorCode.ACCOUNT_DISABLED,
                        "account not active");
            }
            Long currentVersion = readCredentialVersion(poolId, principalId);
            if (currentVersion == null) {
                writeAudit(connection, poolId, "AUTH_DENIED", "DENIED", "STATE_UNKNOWN", subject, null, null, device,
                        null, "");
                connection.commit();
                throw new SsoException(ErrorCode.STATE_UNKNOWN, "credential state unknown");
            }
            if (strength < policy.minStrength()) {
                writeAudit(connection, poolId, "AUTH_DENIED", "DENIED", "STRENGTH_INSUFFICIENT", subject, null, null,
                        device, currentVersion, "required=" + policy.minStrength() + ";offered=" + strength);
                connection.commit();
                throw new SsoException(ErrorCode.STRENGTH_INSUFFICIENT, "authentication strength insufficient");
            }
            Row chosen = null;
            for (Row candidate : listActiveCandidates(connection, poolId, principalId, device)) {
                if (!now.isBefore(candidate.absoluteExpiresAt)) {
                    expireRow(connection, candidate, "ABSOLUTE_EXPIRED", now, subject);
                    continue;
                }
                if (!now.isBefore(candidate.idleExpiresAt)) {
                    expireRow(connection, candidate, "IDLE_EXPIRED", now, subject);
                    continue;
                }
                if (candidate.credentialVersion != currentVersion) {
                    revokeRow(connection, candidate, "CREDENTIAL_CHANGED", "credential-change", now, subject);
                    continue;
                }
                if (candidate.strength < strength) {
                    // 强度不足不复用：跳过低强度会话，继续查找或新建
                    continue;
                }
                chosen = candidate;
                break;
            }
            if (chosen != null) {
                String rotatedSecret = newToken();
                Instant idle = earlier(now.plus(policy.idleTimeout()), chosen.absoluteExpiresAt);
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + table("sso_session") + " SET sid_hash = ?, last_seen_at = ?, idle_expires_at = ?, "
                                + "updated_at = ?, version = version + 1 WHERE id = ?")) {
                    update.setString(1, sha256Hex(rotatedSecret));
                    update.setTimestamp(2, Timestamp.from(now));
                    update.setTimestamp(3, Timestamp.from(idle));
                    update.setTimestamp(4, Timestamp.from(now));
                    update.setString(5, chosen.id);
                    update.executeUpdate();
                }
                writeAudit(connection, poolId, "AUTH_REUSED", "SUCCESS", "REUSE", subject, null, chosen.id, device,
                        currentVersion, "strength=" + chosen.strength);
                connection.commit();
                return new SessionGrant(chosen.id, rotatedSecret, true, chosen.strength, chosen.authTime, idle,
                        chosen.absoluteExpiresAt);
            }
            String id = "ssn_" + shortId();
            String secret = newToken();
            Instant absolute = now.plus(policy.absoluteTimeout());
            Instant idle = earlier(now.plus(policy.idleTimeout()), absolute);
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("sso_session") + " (id, pool_id, principal_id, sid_hash, strength, "
                            + "device_digest, credential_version, state, auth_time, last_seen_at, idle_expires_at, "
                            + "absolute_expires_at, version, created_at, updated_at) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, 1, ?, ?)")) {
                insert.setString(1, id);
                insert.setString(2, poolId);
                insert.setString(3, principalId);
                insert.setString(4, sha256Hex(secret));
                insert.setInt(5, strength);
                insert.setString(6, device);
                insert.setLong(7, currentVersion);
                insert.setTimestamp(8, Timestamp.from(now));
                insert.setTimestamp(9, Timestamp.from(now));
                insert.setTimestamp(10, Timestamp.from(idle));
                insert.setTimestamp(11, Timestamp.from(absolute));
                insert.setTimestamp(12, Timestamp.from(now));
                insert.setTimestamp(13, Timestamp.from(now));
                insert.executeUpdate();
            }
            writeAudit(connection, poolId, "AUTH_SUCCESS", "SUCCESS", "NEW", subject, null, id, device, currentVersion,
                    "strength=" + strength);
            connection.commit();
            return new SessionGrant(id, secret, false, strength, now, idle, absolute);
        } catch (SsoException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("sso authenticate failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    // ---------- 会话核验 ----------

    /**
     * 核验会话：逐项检查池绑定、撤销、绝对/空闲到期、凭据代次、账号状态；任一不满足即拒绝并写脱敏审计。
     * 未知密钥或端口状态未知一律不放行且不改变会话状态；过期/撤销/代次变化/账号非活动会落库失效，跨副本与重启后一致。
     */
    public Verification verifySession(String poolId, String rawSecret, Instant now) {
        if (poolId == null || poolId.isBlank() || rawSecret == null || rawSecret.isBlank()) {
            return Verification.denied("UNKNOWN", null, 0);
        }
        return tx(connection -> {
            Row row = selectByHashForUpdate(connection, rawSecret);
            if (row == null) {
                String unknownSubject = sha256Hex(poolId + "|unknown").substring(0, 32);
                writeAudit(connection, poolId, "SESSION_REJECTED", "REJECTED", "UNKNOWN", unknownSubject, null, null,
                        null, null, "secret-unmatched");
                return Verification.denied("UNKNOWN", null, 0);
            }
            String subject = subjectDigest(row.poolId, row.principalId);
            if (!poolId.equals(row.poolId)) {
                writeAudit(connection, poolId, "SESSION_REJECTED", "REJECTED", "CROSS_POOL", subject, null, row.id,
                        row.deviceDigest, row.credentialVersion, "");
                return Verification.denied("CROSS_POOL", row.id, row.credentialVersion);
            }
            if ("REVOKED".equals(row.state)) {
                writeAudit(connection, row.poolId, "SESSION_REJECTED", "REJECTED", "REVOKED", subject, null, row.id,
                        row.deviceDigest, row.credentialVersion, "");
                return Verification.denied("REVOKED", row.id, row.credentialVersion);
            }
            if ("EXPIRED".equals(row.state)) {
                writeAudit(connection, row.poolId, "SESSION_REJECTED", "REJECTED", "EXPIRED", subject, null, row.id,
                        row.deviceDigest, row.credentialVersion, "");
                return Verification.denied("EXPIRED", row.id, row.credentialVersion);
            }
            if (!now.isBefore(row.absoluteExpiresAt)) {
                expireRow(connection, row, "ABSOLUTE_EXPIRED", now, subject);
                return Verification.denied("ABSOLUTE_EXPIRED", row.id, row.credentialVersion);
            }
            if (!now.isBefore(row.idleExpiresAt)) {
                expireRow(connection, row, "IDLE_EXPIRED", now, subject);
                return Verification.denied("IDLE_EXPIRED", row.id, row.credentialVersion);
            }
            Long currentVersion = readCredentialVersion(row.poolId, row.principalId);
            if (currentVersion == null) {
                writeAudit(connection, row.poolId, "SESSION_REJECTED", "REJECTED", "STATE_UNKNOWN", subject, null,
                        row.id, row.deviceDigest, row.credentialVersion, "credential-unknown");
                return Verification.denied("STATE_UNKNOWN", row.id, row.credentialVersion);
            }
            if (currentVersion != row.credentialVersion) {
                revokeRow(connection, row, "CREDENTIAL_CHANGED", "credential-change", now, subject);
                return Verification.denied("CREDENTIAL_STALE", row.id, row.credentialVersion);
            }
            String account = readAccount(row.poolId, row.principalId);
            if (account == null || account.isBlank()) {
                writeAudit(connection, row.poolId, "SESSION_REJECTED", "REJECTED", "STATE_UNKNOWN", subject, null,
                        row.id, row.deviceDigest, row.credentialVersion, "account-unknown");
                return Verification.denied("STATE_UNKNOWN", row.id, row.credentialVersion);
            }
            if (!"ACTIVE".equals(account)) {
                String reason = "CLOSED".equals(account) ? "ACCOUNT_CLOSED" : "ACCOUNT_DISABLED";
                revokeRow(connection, row, reason, "account-revocation", now, subject);
                return Verification.denied(reason, row.id, row.credentialVersion);
            }
            Instant newIdle = earlier(now.plus(policy.idleTimeout()), row.absoluteExpiresAt);
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("sso_session") + " SET last_seen_at = ?, idle_expires_at = ?, updated_at = ?, "
                            + "version = version + 1 WHERE id = ?")) {
                update.setTimestamp(1, Timestamp.from(now));
                update.setTimestamp(2, Timestamp.from(newIdle));
                update.setTimestamp(3, Timestamp.from(now));
                update.setString(4, row.id);
                update.executeUpdate();
            }
            return new Verification(true, "ALLOWED", row.id, row.credentialVersion);
        });
    }

    // ---------- 撤销 ----------

    /** 退出/单会话撤销：幂等，已撤销或已过期不再重复写审计。 */
    public SessionView revokeSession(String poolId, String rawSecret, String reason, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(rawSecret, "sessionSecret");
        requireCode(reason, "reason");
        return tx(connection -> {
            Row row = selectByHashForUpdate(connection, rawSecret);
            if (row == null || !poolId.equals(row.poolId)) {
                throw new SsoException(ErrorCode.NOT_FOUND, "session not found");
            }
            if ("ACTIVE".equals(row.state)) {
                revokeRow(connection, row, reason, "self-logout", now, subjectDigest(row.poolId, row.principalId));
                row = selectById(connection, row.id);
            }
            return viewOf(row);
        });
    }

    /** 凭据变化主动撤销该主体在本池的全部活动会话（惰性核验之外的批量入口）。 */
    public int revokeByCredentialChange(String poolId, String principalId, String reason, Instant now) {
        return revokeAllActive(poolId, principalId, reason, "credential-change", now);
    }

    /** 撤权/账号停用主动撤销该主体在本池的全部活动会话。 */
    public int revokeByAccount(String poolId, String principalId, String reason, Instant now) {
        return revokeAllActive(poolId, principalId, reason, "account-revocation", now);
    }

    private int revokeAllActive(String poolId, String principalId, String reason, String trigger, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireCode(reason, "reason");
        return tx(connection -> {
            int revoked = 0;
            String subject = subjectDigest(poolId, principalId);
            for (Row row : listActiveByPrincipal(connection, poolId, principalId)) {
                revokeRow(connection, row, reason, trigger, now, subject);
                revoked++;
            }
            return revoked;
        });
    }

    // ---------- 失败审计与发件箱投递 ----------

    /** 记录认证失败事实：仅保存脱敏登录标识与主体摘要，不保存完整登录标识。 */
    public String auditFailure(String poolId, String loginIdentifier, String reason, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(loginIdentifier, "loginIdentifier");
        requireCode(reason, "reason");
        String masked = maskIdentifier(loginIdentifier);
        String subject = sha256Hex(poolId + "|" + loginIdentifier.trim().toLowerCase(Locale.ROOT)).substring(0, 32);
        return tx(connection -> writeAudit(connection, poolId, "AUTH_FAILURE", "DENIED", reason, subject, masked, null,
                null, null, ""));
    }

    /**
     * 投递待发送审计事件：失败事件保留待投并累计尝试次数，后续调用可补送；
     * 行锁 + SKIP LOCKED 保证并发投递时同一事件只被一个投递者领取，已投递事件不再重复发送。
     */
    public DeliveryReport deliverPending(AuditDeliveryPort deliveryPort, int limit, Instant now) {
        if (deliveryPort == null) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "delivery port required");
        }
        if (limit < 1 || limit > 1000) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "limit out of range");
        }
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            List<String[]> pending = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT event_id, payload FROM " + table("auth_audit_outbox")
                            + " WHERE delivered_at IS NULL ORDER BY created_at, event_id LIMIT ? FOR UPDATE SKIP LOCKED")) {
                query.setInt(1, limit);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        pending.add(new String[] {rs.getString(1), rs.getString(2)});
                    }
                }
            }
            int delivered = 0;
            int failed = 0;
            for (String[] event : pending) {
                boolean ok;
                try {
                    deliveryPort.deliver(event[0], event[1]);
                    ok = true;
                } catch (Exception failure) {
                    ok = false;
                }
                if (ok) {
                    try (PreparedStatement update = connection.prepareStatement(
                            "UPDATE " + table("auth_audit_outbox") + " SET attempts = attempts + 1, delivered_at = ? "
                                    + "WHERE event_id = ?")) {
                        update.setTimestamp(1, Timestamp.from(now));
                        update.setString(2, event[0]);
                        update.executeUpdate();
                    }
                    delivered++;
                } else {
                    try (PreparedStatement update = connection.prepareStatement(
                            "UPDATE " + table("auth_audit_outbox") + " SET attempts = attempts + 1 WHERE event_id = ?")) {
                        update.setString(1, event[0]);
                        update.executeUpdate();
                    }
                    failed++;
                }
            }
            connection.commit();
            return new DeliveryReport(pending.size(), delivered, failed);
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("deliver audit outbox failed", error);
        } catch (SsoException error) {
            rollbackQuietly(connection);
            throw error;
        } finally {
            closeQuietly(connection);
        }
    }

    // ---------- 只读查询 ----------

    public SessionView getSession(String sessionId) {
        Row row = tx(connection -> selectById(connection, sessionId));
        if (row == null) {
            throw new SsoException(ErrorCode.NOT_FOUND, "session not found");
        }
        return viewOf(row);
    }

    /** 审计事实脱敏视图：事件类型|结果|原因|主体摘要|脱敏登录标识|明细。 */
    public List<String> auditRows(String poolId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT event_type || '|' || result || '|' || reason || '|' || subject_digest || '|' || "
                            + "coalesce(identifier_masked, '-') || '|' || detail FROM " + table("auth_audit")
                            + " WHERE pool_id = ? ORDER BY created_at, event_id")) {
                query.setString(1, poolId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    /** 发件箱视图：事件标识|尝试次数|是否已投递|载荷。 */
    public List<String> outboxRows(String poolId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT event_id, attempts, delivered_at, payload FROM " + table("auth_audit_outbox")
                            + " WHERE pool_id = ? ORDER BY created_at, event_id")) {
                query.setString(1, poolId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1) + "|" + rs.getInt(2) + "|"
                                + (rs.getTimestamp(3) == null ? "no" : "yes") + "|" + rs.getString(4));
                    }
                }
            }
            return rows;
        });
    }

    public int countRows(String tableName) {
        if (!TABLES.contains(tableName)) {
            throw new SsoException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        return tx(connection -> {
            try (PreparedStatement query = connection.prepareStatement("SELECT count(*) FROM " + table(tableName));
                 ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        });
    }

    // ---------- 内部实现 ----------

    private static final class Row {
        String id;
        String poolId;
        String principalId;
        String sidHash;
        int strength;
        String deviceDigest;
        long credentialVersion;
        String state;
        Instant authTime;
        Instant lastSeenAt;
        Instant idleExpiresAt;
        Instant absoluteExpiresAt;
        Instant revokedAt;
        String revokeReason;
        long version;
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private String readAccount(String poolId, String principalId) {
        try {
            return accountPort.state(poolId, principalId);
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private Long readCredentialVersion(String poolId, String principalId) {
        try {
            return credentialPort.version(poolId, principalId);
        } catch (RuntimeException failure) {
            return null;
        }
    }

    private void expireRow(Connection connection, Row row, String reason, Instant now, String subject)
            throws SQLException {
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("sso_session") + " SET state = 'EXPIRED', version = version + 1, updated_at = ? "
                        + "WHERE id = ? AND state = 'ACTIVE'")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, row.id);
            update.executeUpdate();
        }
        writeAudit(connection, row.poolId, "SESSION_EXPIRED", "EXPIRED", reason, subject, null, row.id,
                row.deviceDigest, row.credentialVersion, "");
    }

    private void revokeRow(Connection connection, Row row, String reason, String trigger, Instant now, String subject)
            throws SQLException {
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("sso_session") + " SET state = 'REVOKED', revoked_at = ?, revoke_reason = ?, "
                        + "version = version + 1, updated_at = ? WHERE id = ? AND state = 'ACTIVE'")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, reason);
            update.setTimestamp(3, Timestamp.from(now));
            update.setString(4, row.id);
            update.executeUpdate();
        }
        writeAudit(connection, row.poolId, "SESSION_REVOKED", "REVOKED", reason, subject, null, row.id,
                row.deviceDigest, row.credentialVersion, "trigger=" + trigger);
    }

    /** 写入审计事实与发件箱（同一事务），载荷仅含固定字段与原因码。 */
    private String writeAudit(Connection connection, String poolId, String eventType, String result, String reason,
                              String subjectDigest, String identifierMasked, String sessionId, String deviceDigest,
                              Long credentialVersion, String detail) throws SQLException {
        String eventId = "evt_" + shortId();
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("auth_audit") + " (event_id, pool_id, event_type, result, reason, subject_digest, "
                        + "identifier_masked, session_id, device_digest, credential_version, detail, created_at) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, eventId);
            insert.setString(2, poolId);
            insert.setString(3, eventType);
            insert.setString(4, result);
            insert.setString(5, reason);
            insert.setString(6, subjectDigest);
            if (identifierMasked == null) {
                insert.setNull(7, Types.VARCHAR);
            } else {
                insert.setString(7, identifierMasked);
            }
            if (sessionId == null) {
                insert.setNull(8, Types.VARCHAR);
            } else {
                insert.setString(8, sessionId);
            }
            if (deviceDigest == null) {
                insert.setNull(9, Types.VARCHAR);
            } else {
                insert.setString(9, deviceDigest);
            }
            if (credentialVersion == null) {
                insert.setNull(10, Types.BIGINT);
            } else {
                insert.setLong(10, credentialVersion);
            }
            insert.setString(11, detail == null ? "" : detail);
            insert.setTimestamp(12, Timestamp.from(Instant.now()));
            insert.executeUpdate();
        }
        String payload = "pool=" + poolId + ";type=" + eventType + ";result=" + result + ";reason=" + reason
                + ";subject=" + subjectDigest + ";session=" + (sessionId == null ? "-" : sessionId)
                + ";device=" + (deviceDigest == null ? "-" : deviceDigest.substring(0, 16))
                + ";credVersion=" + (credentialVersion == null ? "-" : credentialVersion.toString())
                + ";detail=" + (detail == null || detail.isBlank() ? "-" : detail);
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("auth_audit_outbox") + " (event_id, pool_id, payload, attempts, created_at) "
                        + "VALUES (?, ?, ?, 0, ?)")) {
            insert.setString(1, eventId);
            insert.setString(2, poolId);
            insert.setString(3, payload);
            insert.setTimestamp(4, Timestamp.from(Instant.now()));
            insert.executeUpdate();
        }
        return eventId;
    }

    private Row selectByHashForUpdate(Connection connection, String rawSecret) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("sso_session") + " WHERE sid_hash = ? FOR UPDATE")) {
            query.setString(1, sha256Hex(rawSecret));
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private Row selectById(Connection connection, String id) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("sso_session") + " WHERE id = ?")) {
            query.setString(1, id);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private List<Row> listActiveCandidates(Connection connection, String poolId, String principalId, String deviceDigest)
            throws SQLException {
        List<Row> rows = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("sso_session") + " WHERE pool_id = ? AND principal_id = ? AND "
                        + "device_digest = ? AND state = 'ACTIVE' ORDER BY strength DESC, auth_time DESC, id FOR UPDATE")) {
            query.setString(1, poolId);
            query.setString(2, principalId);
            query.setString(3, deviceDigest);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(mapRow(rs));
                }
            }
        }
        return rows;
    }

    private List<Row> listActiveByPrincipal(Connection connection, String poolId, String principalId)
            throws SQLException {
        List<Row> rows = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("sso_session") + " WHERE pool_id = ? AND principal_id = ? AND state = 'ACTIVE' "
                        + "ORDER BY auth_time, id FOR UPDATE")) {
            query.setString(1, poolId);
            query.setString(2, principalId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    rows.add(mapRow(rs));
                }
            }
        }
        return rows;
    }

    private Row mapRow(ResultSet rs) throws SQLException {
        Row row = new Row();
        row.id = rs.getString("id");
        row.poolId = rs.getString("pool_id");
        row.principalId = rs.getString("principal_id");
        row.sidHash = rs.getString("sid_hash");
        row.strength = rs.getInt("strength");
        row.deviceDigest = rs.getString("device_digest");
        row.credentialVersion = rs.getLong("credential_version");
        row.state = rs.getString("state");
        row.authTime = rs.getTimestamp("auth_time").toInstant();
        row.lastSeenAt = rs.getTimestamp("last_seen_at").toInstant();
        row.idleExpiresAt = rs.getTimestamp("idle_expires_at").toInstant();
        row.absoluteExpiresAt = rs.getTimestamp("absolute_expires_at").toInstant();
        Timestamp revoked = rs.getTimestamp("revoked_at");
        row.revokedAt = revoked == null ? null : revoked.toInstant();
        row.revokeReason = rs.getString("revoke_reason");
        row.version = rs.getLong("version");
        return row;
    }

    private SessionView viewOf(Row row) {
        return new SessionView(row.id, row.poolId, row.principalId, row.strength, row.deviceDigest,
                row.credentialVersion, row.state, row.authTime, row.lastSeenAt, row.idleExpiresAt, row.absoluteExpiresAt,
                row.revokedAt, row.revokeReason, row.version);
    }

    private void requireCode(String code, String name) {
        if (code == null || !CODE.matcher(code).matches()) {
            throw new SsoException(ErrorCode.INVALID_INPUT, name + " must be an uppercase code");
        }
    }

    private static void requireInput(String value, String name) {
        if (value == null || value.isBlank()) {
            throw new SsoException(ErrorCode.INVALID_INPUT, name + " required");
        }
    }

    private static String subjectDigest(String poolId, String principalId) {
        return sha256Hex(poolId + "|" + principalId).substring(0, 32);
    }

    /** 登录标识脱敏：仅保留首字符与域名首字符，不记录完整标识。 */
    static String maskIdentifier(String identifier) {
        String value = identifier == null ? "" : identifier.trim();
        if (value.isEmpty()) {
            return "***";
        }
        int at = value.indexOf('@');
        if (at > 0 && at < value.length() - 1) {
            return value.charAt(0) + "***@" + value.charAt(at + 1) + "***";
        }
        return value.charAt(0) + "***";
    }

    private static Instant earlier(Instant a, Instant b) {
        return a.isBefore(b) ? a : b;
    }

    private static String newToken() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static String sha256Hex(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }

    private static String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }

    private Connection open() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(jdbcUrl, props);
    }

    private <T> T tx(Work<T> work) {
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            T result = work.apply(connection);
            connection.commit();
            return result;
        } catch (SsoException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("sso tx failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    private String table(String name) {
        return "\"" + schema + "\"." + name;
    }

    private static void rollbackQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.rollback();
            } catch (SQLException ignored) {
                // 回滚失败不掩盖主异常
            }
        }
    }

    private static void closeQuietly(Connection connection) {
        if (connection != null) {
            try {
                connection.close();
            } catch (SQLException ignored) {
                // 关闭失败不影响结果
            }
        }
    }
}
