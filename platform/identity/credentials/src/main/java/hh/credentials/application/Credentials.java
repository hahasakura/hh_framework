package hh.credentials.application;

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
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

/**
 * H03 本地密码凭据端口：首次设密、验证、本人改密、管理员发起重置、强制更新、过期处理与共享失败策略。
 *
 * <p>密码仅以 bcrypt 哈希保存；重置/首次资格只保存令牌 SHA-256 摘要，短时、单次、绑定池/主体/用途；
 * 凭据版本在状态变更时递增并写入发件箱（SESSION_REVOKE），用于撤销旧会话；审计与发件箱不含任何明文凭据。
 * 认证失败计数保存在 PostgreSQL 权威行中，多个副本共享累计与锁定；未知主体与密码错误响应完全一致，不泄露账号存在性。
 */
public final class Credentials {
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final String KIND = "PASSWORD";
    private static final Set<String> WEAK_PASSWORDS = Set.of(
            "password1234", "123456789012", "qwertyuiop12", "aaaaaaaaaaaa", "password12345");
    private static final SecureRandom RANDOM = new SecureRandom();

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final CredentialPolicy policy;
    private final BCryptPasswordEncoder encoder;
    private final String dummyHash;

    private Credentials(String jdbcUrl, String user, String password, String schema, CredentialPolicy policy) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        if (policy == null) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "policy required");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.policy = policy;
        this.encoder = new BCryptPasswordEncoder(BCryptPasswordEncoder.BCryptVersion.$2B, policy.bcryptStrength());
        // 未知主体执行等时耗校验，避免通过响应差异探测账号存在性
        this.dummyHash = encoder.encode("hh-dummy-credential-value");
    }

    /** 装配入口：策略参数由运行壳注入。 */
    public static Credentials of(String jdbcUrl, String user, String password, String schema, CredentialPolicy policy) {
        return new Credentials(jdbcUrl, user, password, schema, policy);
    }

    // ---------- 对外类型 ----------

    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, ALREADY_ESTABLISHED, NOT_FOUND, ACCOUNT_DISABLED, ACCOUNT_LOCKED,
        RESET_REQUIRED, WEAK_PASSWORD, PASSWORD_REUSE, GRANT_INVALID, GRANT_EXPIRED, GRANT_CONSUMED,
        AUTHENTICATION_FAILED
    }

    public static final class CredentialsException extends RuntimeException {
        private final ErrorCode errorCode;

        public CredentialsException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 凭据策略：密码长度、bcrypt 参数（可升级）、生命周期、重置资格有效期、共享失败窗口与锁定。 */
    public record CredentialPolicy(int minLength, int maxLength, int bcryptStrength, Duration passwordLifetime,
                                   Duration maxGrantTtl, Duration failureWindow, int maxFailures, Duration lockDuration) {
        public CredentialPolicy {
            if (minLength < 8 || maxLength < minLength || maxLength > 256) {
                throw new CredentialsException(ErrorCode.INVALID_INPUT, "invalid password length policy");
            }
            if (bcryptStrength < 4 || bcryptStrength > 15) {
                throw new CredentialsException(ErrorCode.INVALID_INPUT, "invalid bcrypt strength");
            }
            if (passwordLifetime == null || passwordLifetime.isNegative() || passwordLifetime.isZero()
                    || maxGrantTtl == null || maxGrantTtl.isNegative() || maxGrantTtl.isZero()
                    || failureWindow == null || failureWindow.isNegative() || failureWindow.isZero()
                    || lockDuration == null || lockDuration.isNegative() || lockDuration.isZero()
                    || maxFailures < 1) {
                throw new CredentialsException(ErrorCode.INVALID_INPUT, "invalid credential duration policy");
            }
        }

        public static CredentialPolicy defaults() {
            return new CredentialPolicy(12, 128, 10, Duration.ofDays(90), Duration.ofMinutes(15),
                    Duration.ofMinutes(15), 5, Duration.ofMinutes(15));
        }
    }

    public record Caller(String id, String poolId, Set<String> actions) {
        public static Caller of(String id, String poolId, String... actions) {
            return new Caller(id, poolId, Set.of(actions));
        }
    }

    /** 认证结果：authenticated 仅表示可进入普通业务流程；受限期以 RESTRICTED 区分。 */
    public record AuthOutcome(boolean authenticated, String status, String reason) {
        public static AuthOutcome invalid() {
            return new AuthOutcome(false, "DENIED", "INVALID_CREDENTIALS");
        }
    }

    public record AccessDecision(boolean allowed, String reason) {
    }

    public record CredentialView(String id, String poolId, String principalId, String kind, String algo, String params,
                                 String state, long version, boolean mustChange, Instant expiresAt, int failedCount,
                                 Instant windowStart, Instant lockedUntil, Instant createdAt, Instant updatedAt) {
    }

    public record IssuedGrant(String id, String poolId, String principalId, String purpose, String token,
                              Instant expiresAt) {
    }

    // ---------- 首次设密与重置资格 ----------

    /** 签发首次设密资格：绑定池、主体与 INITIAL_SET 用途，短时单次。 */
    public IssuedGrant issueInitialGrant(String poolId, String principalId, Caller caller, Duration ttl, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireAction(caller, poolId, "credential:admin");
        Instant expiresAt = requireTtl(ttl, now);
        String token = newToken();
        String id = "grt_" + shortId();
        return tx(connection -> {
            if (selectCredential(connection, poolId, principalId, false) != null) {
                throw new CredentialsException(ErrorCode.ALREADY_ESTABLISHED, "credential already established");
            }
            revokeIssuedGrants(connection, poolId, principalId);
            insertGrant(connection, id, poolId, principalId, "INITIAL_SET", token, caller.id(), expiresAt, now);
            audit(connection, poolId, principalId, "GRANT_INITIAL_ISSUED", caller.id(), null, null,
                    "purpose=INITIAL_SET;expiresAt=" + expiresAt);
            return new IssuedGrant(id, poolId, principalId, "INITIAL_SET", token, expiresAt);
        });
    }

    /** 完成首次设密：校验资格绑定/状态/有效期，单次消费，成功后旧资格与旧密码均无效。 */
    public CredentialView completeInitial(String poolId, String principalId, String rawToken, String newPassword,
                                          Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireInput(rawToken, "token");
        return tx(connection -> {
            GrantRow grant = requireUsableGrant(connection, poolId, principalId, rawToken, "INITIAL_SET", now);
            if (selectCredential(connection, poolId, principalId, false) != null) {
                throw new CredentialsException(ErrorCode.ALREADY_ESTABLISHED, "credential already established");
            }
            validateNewPassword(poolId, principalId, newPassword);
            consumeGrant(connection, grant.id, now);
            String id = "crd_" + shortId();
            String hash = encoder.encode(newPassword);
            Instant expiresAt = now.plus(policy.passwordLifetime());
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("credential") + " (id, pool_id, principal_id, kind, password_hash, algo, params, "
                            + "state, password_version, must_change, expires_at, failed_count, created_at, updated_at) "
                            + "VALUES (?, ?, ?, ?, ?, 'BCRYPT', ?, 'ACTIVE', 1, false, ?, 0, ?, ?)")) {
                insert.setString(1, id);
                insert.setString(2, poolId);
                insert.setString(3, principalId);
                insert.setString(4, KIND);
                insert.setString(5, hash);
                insert.setString(6, params());
                insert.setTimestamp(7, Timestamp.from(expiresAt));
                insert.setTimestamp(8, Timestamp.from(now));
                insert.setTimestamp(9, Timestamp.from(now));
                insert.executeUpdate();
            }
            String actor = "grant:" + grant.id;
            audit(connection, poolId, principalId, "CREDENTIAL_CREATED", actor, null, 1L, "purpose=INITIAL_SET");
            outbox(connection, poolId, principalId, "CREDENTIAL_ESTABLISHED", 1L, "purpose=INITIAL_SET");
            return viewOf(selectCredential(connection, poolId, principalId, false));
        });
    }

    /** 管理员发起重置：旧密码立即失效、凭据版本提升并发出撤销事实，只返回一次短时单次资格。 */
    public IssuedGrant issueResetGrant(String poolId, String principalId, Caller caller, Duration ttl, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireAction(caller, poolId, "credential:admin");
        Instant expiresAt = requireTtl(ttl, now);
        String token = newToken();
        String id = "grt_" + shortId();
        return tx(connection -> {
            Row row = requireCredential(connection, poolId, principalId, true);
            if ("DISABLED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.ACCOUNT_DISABLED, "credential disabled");
            }
            revokeIssuedGrants(connection, poolId, principalId);
            long newVersion = row.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("credential") + " SET state = 'RESET_REQUIRED', password_version = ?, "
                            + "failed_count = 0, window_start = NULL, locked_until = NULL, updated_at = ? WHERE id = ?")) {
                update.setLong(1, newVersion);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, row.id);
                update.executeUpdate();
            }
            insertGrant(connection, id, poolId, principalId, "ADMIN_RESET", token, caller.id(), expiresAt, now);
            audit(connection, poolId, principalId, "PASSWORD_RESET_ISSUED", caller.id(), row.version, newVersion,
                    "purpose=ADMIN_RESET;expiresAt=" + expiresAt);
            outbox(connection, poolId, principalId, "SESSION_REVOKE", newVersion, "reason=reset-issued");
            return new IssuedGrant(id, poolId, principalId, "ADMIN_RESET", token, expiresAt);
        });
    }

    /** 完成管理员重置：校验资格绑定/用途/状态/有效期，单次消费，成功后旧密码与旧资格失效。 */
    public CredentialView completeReset(String poolId, String principalId, String rawToken, String newPassword,
                                        Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireInput(rawToken, "token");
        return tx(connection -> {
            GrantRow grant = requireUsableGrant(connection, poolId, principalId, rawToken, "ADMIN_RESET", now);
            Row row = requireCredential(connection, poolId, principalId, true);
            if ("DISABLED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.ACCOUNT_DISABLED, "credential disabled");
            }
            validateNewPassword(poolId, principalId, newPassword);
            if (encoder.matches(newPassword, row.passwordHash)) {
                throw new CredentialsException(ErrorCode.PASSWORD_REUSE, "new password equals current password");
            }
            consumeGrant(connection, grant.id, now);
            long newVersion = row.version + 1;
            String hash = encoder.encode(newPassword);
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("credential") + " SET password_hash = ?, algo = 'BCRYPT', params = ?, "
                            + "state = 'ACTIVE', must_change = false, password_version = ?, expires_at = ?, "
                            + "failed_count = 0, window_start = NULL, locked_until = NULL, updated_at = ? WHERE id = ?")) {
                update.setString(1, hash);
                update.setString(2, params());
                update.setLong(3, newVersion);
                update.setTimestamp(4, Timestamp.from(now.plus(policy.passwordLifetime())));
                update.setTimestamp(5, Timestamp.from(now));
                update.setString(6, row.id);
                update.executeUpdate();
            }
            String actor = "grant:" + grant.id;
            audit(connection, poolId, principalId, "PASSWORD_RESET_COMPLETED", actor, row.version, newVersion,
                    "purpose=ADMIN_RESET");
            outbox(connection, poolId, principalId, "SESSION_REVOKE", newVersion, "reason=reset-completed");
            return viewOf(selectCredential(connection, poolId, principalId, false));
        });
    }

    // ---------- 本人改密、强制更新、解锁与停用 ----------

    /** 本人改密：校验当前密码与策略，成功后旧密码失效、凭据版本提升并发出撤销事实。 */
    public CredentialView changePassword(String poolId, String principalId, String currentPassword, String newPassword,
                                         Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireAction(caller, poolId, "credential:self");
        if (!principalId.equals(caller.id())) {
            throw new CredentialsException(ErrorCode.UNAUTHORIZED, "self change only");
        }
        if (currentPassword == null || newPassword == null) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "passwords required");
        }
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            Row row = requireCredential(connection, poolId, principalId, true);
            if ("DISABLED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.ACCOUNT_DISABLED, "credential disabled");
            }
            if (row.lockedUntil != null && now.isBefore(row.lockedUntil)) {
                throw new CredentialsException(ErrorCode.ACCOUNT_LOCKED, "temporarily locked");
            }
            if ("RESET_REQUIRED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.RESET_REQUIRED, "admin reset in progress");
            }
            if (!encoder.matches(currentPassword, row.passwordHash)) {
                // 失败计数须提交后再拒绝，避免事务回滚丢失跨副本累计
                registerFailure(connection, row, now);
                connection.commit();
                throw new CredentialsException(ErrorCode.AUTHENTICATION_FAILED, "invalid credentials");
            }
            validateNewPassword(poolId, principalId, newPassword);
            if (encoder.matches(newPassword, row.passwordHash)) {
                throw new CredentialsException(ErrorCode.PASSWORD_REUSE, "new password equals current password");
            }
            long newVersion = row.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("credential") + " SET password_hash = ?, algo = 'BCRYPT', params = ?, "
                            + "state = 'ACTIVE', must_change = false, password_version = ?, expires_at = ?, "
                            + "failed_count = 0, window_start = NULL, locked_until = NULL, updated_at = ? WHERE id = ?")) {
                update.setString(1, encoder.encode(newPassword));
                update.setString(2, params());
                update.setLong(3, newVersion);
                update.setTimestamp(4, Timestamp.from(now.plus(policy.passwordLifetime())));
                update.setTimestamp(5, Timestamp.from(now));
                update.setString(6, row.id);
                update.executeUpdate();
            }
            audit(connection, poolId, principalId, "PASSWORD_CHANGED", caller.id(), row.version, newVersion, "self");
            outbox(connection, poolId, principalId, "SESSION_REVOKE", newVersion, "reason=self-change");
            CredentialView view = viewOf(selectCredential(connection, poolId, principalId, false));
            connection.commit();
            return view;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("change password failed", error);
        } catch (CredentialsException error) {
            rollbackQuietly(connection);
            throw error;
        } finally {
            closeQuietly(connection);
        }
    }

    /** 强制更新：进入受限流程（只允许改密），提升凭据版本并发出撤销事实。 */
    public CredentialView forceChange(String poolId, String principalId, String reason, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireInput(reason, "reason");
        if (reason.length() > 200) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "reason too long");
        }
        requireAction(caller, poolId, "credential:admin");
        return tx(connection -> {
            Row row = requireCredential(connection, poolId, principalId, true);
            if ("DISABLED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.ACCOUNT_DISABLED, "credential disabled");
            }
            if ("RESET_REQUIRED".equals(row.state)) {
                throw new CredentialsException(ErrorCode.RESET_REQUIRED, "admin reset in progress");
            }
            long newVersion = row.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("credential") + " SET must_change = true, password_version = ?, updated_at = ? "
                            + "WHERE id = ?")) {
                update.setLong(1, newVersion);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, row.id);
                update.executeUpdate();
            }
            audit(connection, poolId, principalId, "PASSWORD_CHANGE_FORCED", caller.id(), row.version, newVersion,
                    "reason=" + reason);
            outbox(connection, poolId, principalId, "SESSION_REVOKE", newVersion, "reason=forced-change");
            return viewOf(selectCredential(connection, poolId, principalId, false));
        });
    }

    /** 解锁：仅授权管理员可清除共享失败计数与锁定（不提升凭据版本）。 */
    public CredentialView unlock(String poolId, String principalId, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireAction(caller, poolId, "credential:admin");
        return tx(connection -> {
            Row row = requireCredential(connection, poolId, principalId, true);
            if (row.failedCount != 0 || row.windowStart != null || row.lockedUntil != null) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + table("credential") + " SET failed_count = 0, window_start = NULL, "
                                + "locked_until = NULL, updated_at = ? WHERE id = ?")) {
                    update.setTimestamp(1, Timestamp.from(now));
                    update.setString(2, row.id);
                    update.executeUpdate();
                }
                audit(connection, poolId, principalId, "CREDENTIAL_UNLOCKED", caller.id(), row.version, row.version,
                        "failedCount=" + row.failedCount);
            }
            return viewOf(selectCredential(connection, poolId, principalId, false));
        });
    }

    /** 停用：授权管理员停用后，正确密码也不能通过认证与普通访问。 */
    public CredentialView disable(String poolId, String principalId, String reason, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        requireInput(reason, "reason");
        if (reason.length() > 200) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "reason too long");
        }
        requireAction(caller, poolId, "credential:admin");
        return tx(connection -> {
            Row row = requireCredential(connection, poolId, principalId, true);
            if ("DISABLED".equals(row.state)) {
                return viewOf(row);
            }
            long newVersion = row.version + 1;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("credential") + " SET state = 'DISABLED', password_version = ?, updated_at = ? "
                            + "WHERE id = ?")) {
                update.setLong(1, newVersion);
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, row.id);
                update.executeUpdate();
            }
            revokeIssuedGrants(connection, poolId, principalId);
            audit(connection, poolId, principalId, "CREDENTIAL_DISABLED", caller.id(), row.version, newVersion,
                    "reason=" + reason);
            outbox(connection, poolId, principalId, "SESSION_REVOKE", newVersion, "reason=disabled");
            return viewOf(selectCredential(connection, poolId, principalId, false));
        });
    }

    // ---------- 验证与访问决策 ----------

    /**
     * 密码验证：未知主体、密码错误、重置中旧密码均返回同一通用拒绝；停用/锁定在验证前即拒绝（正确密码也不能绕过）。
     * 失败计数与锁定在数据库行内累计，多副本共享；成功登录清理失败窗口并在策略升级时透明重哈希（不提升凭据版本）。
     */
    public AuthOutcome authenticate(String poolId, String principalId, String rawPassword, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        if (rawPassword == null) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "password required");
        }
        return tx(connection -> {
            Row row = selectCredential(connection, poolId, principalId, true);
            if (row == null) {
                encoder.matches(rawPassword, dummyHash);
                return AuthOutcome.invalid();
            }
            if ("DISABLED".equals(row.state)) {
                return new AuthOutcome(false, "DENIED", "DISABLED");
            }
            if (row.lockedUntil != null && now.isBefore(row.lockedUntil)) {
                return new AuthOutcome(false, "DENIED", "LOCKED");
            }
            if ("RESET_REQUIRED".equals(row.state)) {
                // 管理员已发起重置：旧密码立即失效，不因尝试而累计锁定
                encoder.matches(rawPassword, row.passwordHash);
                return AuthOutcome.invalid();
            }
            if (!encoder.matches(rawPassword, row.passwordHash)) {
                registerFailure(connection, row, now);
                return AuthOutcome.invalid();
            }
            // 验证成功：清除失败窗口，并在存储参数低于当前策略时透明升级哈希
            String hash = row.passwordHash;
            String params = row.params;
            boolean dirty = row.failedCount != 0 || row.windowStart != null || row.lockedUntil != null;
            if (strengthOf(params) < policy.bcryptStrength()) {
                hash = encoder.encode(rawPassword);
                params = params();
                dirty = true;
            }
            if (dirty) {
                try (PreparedStatement update = connection.prepareStatement(
                        "UPDATE " + table("credential") + " SET password_hash = ?, algo = 'BCRYPT', params = ?, "
                                + "failed_count = 0, window_start = NULL, locked_until = NULL, updated_at = ? "
                                + "WHERE id = ?")) {
                    update.setString(1, hash);
                    update.setString(2, params);
                    update.setTimestamp(3, Timestamp.from(now));
                    update.setString(4, row.id);
                    update.executeUpdate();
                }
            }
            if (row.mustChange) {
                return new AuthOutcome(false, "RESTRICTED", "MUST_CHANGE_PASSWORD");
            }
            if (!now.isBefore(row.expiresAt)) {
                return new AuthOutcome(false, "RESTRICTED", "PASSWORD_EXPIRED");
            }
            return new AuthOutcome(true, "OK", "");
        });
    }

    /** 普通业务访问决策：仅当凭据已建立、ACTIVE、无需强制改密、未过期、未锁定且未停用时放行。 */
    public AccessDecision checkAccess(String poolId, String principalId, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        Row row = tx(connection -> selectCredential(connection, poolId, principalId, false));
        if (row == null) {
            return new AccessDecision(false, "NOT_ESTABLISHED");
        }
        if ("DISABLED".equals(row.state)) {
            return new AccessDecision(false, "DISABLED");
        }
        if (row.lockedUntil != null && now.isBefore(row.lockedUntil)) {
            return new AccessDecision(false, "LOCKED");
        }
        if ("RESET_REQUIRED".equals(row.state)) {
            return new AccessDecision(false, "RESET_REQUIRED");
        }
        if (row.mustChange) {
            return new AccessDecision(false, "MUST_CHANGE_PASSWORD");
        }
        if (!now.isBefore(row.expiresAt)) {
            return new AccessDecision(false, "PASSWORD_EXPIRED");
        }
        return new AccessDecision(true, "ALLOWED");
    }

    // ---------- 只读查询（不含哈希） ----------

    public CredentialView getCredential(String poolId, String principalId) {
        Row row = tx(connection -> selectCredential(connection, poolId, principalId, false));
        if (row == null) {
            throw new CredentialsException(ErrorCode.NOT_FOUND, "credential not found");
        }
        return viewOf(row);
    }

    public List<String> auditRows(String poolId, String principalId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT action || '|' || actor || '|' || coalesce(before_version::text, '-') || ' to ' "
                            + "|| coalesce(after_version::text, '-') || '|' || detail FROM " + table("credential_audit")
                            + " WHERE pool_id = ? AND principal_id = ? ORDER BY id")) {
                query.setString(1, poolId);
                query.setString(2, principalId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public List<String> outboxRows(String poolId, String principalId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT event_type || '|' || credential_version || '|' || detail FROM " + table("credential_outbox")
                            + " WHERE pool_id = ? AND principal_id = ? ORDER BY id")) {
                query.setString(1, poolId);
                query.setString(2, principalId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public int countRows(String tableName) {
        if (!Set.of("credential", "reset_grant", "credential_audit", "credential_outbox").contains(tableName)) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "unknown table");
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
        String kind;
        String passwordHash;
        String algo;
        String params;
        String state;
        long version;
        boolean mustChange;
        Instant expiresAt;
        int failedCount;
        Instant windowStart;
        Instant lockedUntil;
        Instant createdAt;
        Instant updatedAt;
    }

    private static final class GrantRow {
        String id;
        String poolId;
        String principalId;
        String purpose;
        String state;
        Instant expiresAt;
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private void requireAction(Caller caller, String poolId, String action) {
        if (caller == null || caller.id() == null || caller.id().isBlank()
                || !poolId.equals(caller.poolId()) || caller.actions() == null
                || !caller.actions().contains(action)) {
            throw new CredentialsException(ErrorCode.UNAUTHORIZED, "action " + action + " not allowed");
        }
    }

    private Instant requireTtl(Duration ttl, Instant now) {
        if (ttl == null || ttl.isZero() || ttl.isNegative() || ttl.compareTo(policy.maxGrantTtl()) > 0) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, "invalid grant ttl");
        }
        return now.plus(ttl);
    }

    private static void requireInput(String value, String name) {
        if (value == null || value.isBlank()) {
            throw new CredentialsException(ErrorCode.INVALID_INPUT, name + " required");
        }
    }

    /** 公开的新密码策略校验：供装配层在签发重置资格前预检，避免策略不达标时先破坏现有凭据状态。 */
    public void validatePasswordPolicy(String poolId, String principalId, String rawPassword) {
        requireInput(poolId, "poolId");
        requireInput(principalId, "principalId");
        validateNewPassword(poolId, principalId, rawPassword);
    }

    private void validateNewPassword(String poolId, String principalId, String raw) {
        if (raw == null) {
            throw new CredentialsException(ErrorCode.WEAK_PASSWORD, "password does not meet policy");
        }
        if (raw.length() < policy.minLength() || raw.length() > policy.maxLength()) {
            throw new CredentialsException(ErrorCode.WEAK_PASSWORD, "password does not meet policy");
        }
        for (int i = 0; i < raw.length(); i++) {
            if (Character.isISOControl(raw.charAt(i))) {
                throw new CredentialsException(ErrorCode.WEAK_PASSWORD, "password does not meet policy");
            }
        }
        if (raw.equalsIgnoreCase(principalId) || raw.equalsIgnoreCase(poolId)) {
            throw new CredentialsException(ErrorCode.WEAK_PASSWORD, "password does not meet policy");
        }
        if (WEAK_PASSWORDS.contains(raw.toLowerCase(Locale.ROOT))) {
            throw new CredentialsException(ErrorCode.WEAK_PASSWORD, "password does not meet policy");
        }
    }

    private String params() {
        return "2B:" + policy.bcryptStrength();
    }

    private static int strengthOf(String params) {
        try {
            int index = params == null ? -1 : params.indexOf(':');
            return index < 0 ? 0 : Integer.parseInt(params.substring(index + 1));
        } catch (NumberFormatException invalid) {
            return 0;
        }
    }

    private Row requireCredential(Connection connection, String poolId, String principalId, boolean lock)
            throws SQLException {
        Row row = selectCredential(connection, poolId, principalId, lock);
        if (row == null) {
            throw new CredentialsException(ErrorCode.NOT_FOUND, "credential not found");
        }
        return row;
    }

    private Row selectCredential(Connection connection, String poolId, String principalId, boolean lock)
            throws SQLException {
        String sql = "SELECT * FROM " + table("credential") + " WHERE pool_id = ? AND principal_id = ? AND kind = ?"
                + (lock ? " FOR UPDATE" : "");
        try (PreparedStatement query = connection.prepareStatement(sql)) {
            query.setString(1, poolId);
            query.setString(2, principalId);
            query.setString(3, KIND);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private void registerFailure(Connection connection, Row row, Instant now) throws SQLException {
        int count;
        Instant windowStart;
        boolean expiredLock = row.lockedUntil != null && !now.isBefore(row.lockedUntil);
        boolean windowOpen = row.windowStart != null && now.isBefore(row.windowStart.plus(policy.failureWindow()))
                && !now.isBefore(row.windowStart);
        if (expiredLock || row.failedCount == 0 || !windowOpen) {
            count = 1;
            windowStart = now;
        } else {
            count = row.failedCount + 1;
            windowStart = row.windowStart;
        }
        Instant lockedUntil = null;
        if (count >= policy.maxFailures()) {
            lockedUntil = now.plus(policy.lockDuration());
        }
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("credential") + " SET failed_count = ?, window_start = ?, locked_until = ?, "
                        + "updated_at = ? WHERE id = ?")) {
            update.setInt(1, count);
            update.setTimestamp(2, Timestamp.from(windowStart));
            if (lockedUntil == null) {
                update.setNull(3, Types.TIMESTAMP_WITH_TIMEZONE);
            } else {
                update.setTimestamp(3, Timestamp.from(lockedUntil));
            }
            update.setTimestamp(4, Timestamp.from(now));
            update.setString(5, row.id);
            update.executeUpdate();
        }
    }

    private GrantRow requireUsableGrant(Connection connection, String poolId, String principalId, String rawToken,
                                        String purpose, Instant now) throws SQLException {
        GrantRow grant;
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT id, pool_id, principal_id, purpose, state, expires_at FROM " + table("reset_grant")
                        + " WHERE token_hash = ? FOR UPDATE")) {
            query.setString(1, sha256Hex(rawToken));
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    throw new CredentialsException(ErrorCode.GRANT_INVALID, "grant invalid");
                }
                grant = new GrantRow();
                grant.id = rs.getString(1);
                grant.poolId = rs.getString(2);
                grant.principalId = rs.getString(3);
                grant.purpose = rs.getString(4);
                grant.state = rs.getString(5);
                grant.expiresAt = rs.getTimestamp(6).toInstant();
            }
        }
        // 资格绑定池、主体与用途：任一项不符（串用）均视为无效，且不泄漏资格是否存在
        if (!poolId.equals(grant.poolId) || !principalId.equals(grant.principalId) || !purpose.equals(grant.purpose)) {
            throw new CredentialsException(ErrorCode.GRANT_INVALID, "grant invalid");
        }
        if ("CONSUMED".equals(grant.state)) {
            throw new CredentialsException(ErrorCode.GRANT_CONSUMED, "grant already consumed");
        }
        if (!"ISSUED".equals(grant.state)) {
            throw new CredentialsException(ErrorCode.GRANT_INVALID, "grant invalid");
        }
        if (!now.isBefore(grant.expiresAt)) {
            throw new CredentialsException(ErrorCode.GRANT_EXPIRED, "grant expired");
        }
        return grant;
    }

    private void consumeGrant(Connection connection, String grantId, Instant now) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("reset_grant") + " SET state = 'CONSUMED', consumed_at = ? "
                        + "WHERE id = ? AND state = 'ISSUED'")) {
            update.setTimestamp(1, Timestamp.from(now));
            update.setString(2, grantId);
            if (update.executeUpdate() != 1) {
                throw new CredentialsException(ErrorCode.GRANT_CONSUMED, "grant already consumed");
            }
        }
    }

    private void revokeIssuedGrants(Connection connection, String poolId, String principalId) throws SQLException {
        try (PreparedStatement update = connection.prepareStatement(
                "UPDATE " + table("reset_grant") + " SET state = 'REVOKED' WHERE pool_id = ? AND principal_id = ? "
                        + "AND state = 'ISSUED'")) {
            update.setString(1, poolId);
            update.setString(2, principalId);
            update.executeUpdate();
        }
    }

    private void insertGrant(Connection connection, String id, String poolId, String principalId, String purpose,
                             String rawToken, String issuedBy, Instant expiresAt, Instant now) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("reset_grant") + " (id, pool_id, principal_id, purpose, token_hash, state, "
                        + "issued_by, expires_at, created_at) VALUES (?, ?, ?, ?, ?, 'ISSUED', ?, ?, ?)")) {
            insert.setString(1, id);
            insert.setString(2, poolId);
            insert.setString(3, principalId);
            insert.setString(4, purpose);
            insert.setString(5, sha256Hex(rawToken));
            insert.setString(6, issuedBy);
            insert.setTimestamp(7, Timestamp.from(expiresAt));
            insert.setTimestamp(8, Timestamp.from(now));
            insert.executeUpdate();
        }
    }

    private void audit(Connection connection, String poolId, String principalId, String action, String actor,
                       Long before, Long after, String detail) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("credential_audit") + " (pool_id, principal_id, action, actor, before_version, "
                        + "after_version, detail) VALUES (?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, poolId);
            insert.setString(2, principalId);
            insert.setString(3, action);
            insert.setString(4, actor);
            if (before == null) {
                insert.setNull(5, Types.BIGINT);
            } else {
                insert.setLong(5, before);
            }
            if (after == null) {
                insert.setNull(6, Types.BIGINT);
            } else {
                insert.setLong(6, after);
            }
            insert.setString(7, detail == null ? "" : detail);
            insert.executeUpdate();
        }
    }

    private void outbox(Connection connection, String poolId, String principalId, String eventType, long version,
                        String detail) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("credential_outbox") + " (pool_id, principal_id, event_type, "
                        + "credential_version, detail) VALUES (?, ?, ?, ?, ?)")) {
            insert.setString(1, poolId);
            insert.setString(2, principalId);
            insert.setString(3, eventType);
            insert.setLong(4, version);
            insert.setString(5, detail == null ? "" : detail);
            insert.executeUpdate();
        }
    }

    private CredentialView viewOf(Row row) {
        if (row == null) {
            throw new CredentialsException(ErrorCode.NOT_FOUND, "credential not found");
        }
        return new CredentialView(row.id, row.poolId, row.principalId, row.kind, row.algo, row.params, row.state,
                row.version, row.mustChange, row.expiresAt, row.failedCount, row.windowStart, row.lockedUntil,
                row.createdAt, row.updatedAt);
    }

    private Row mapRow(ResultSet rs) throws SQLException {
        Row row = new Row();
        row.id = rs.getString("id");
        row.poolId = rs.getString("pool_id");
        row.principalId = rs.getString("principal_id");
        row.kind = rs.getString("kind");
        row.passwordHash = rs.getString("password_hash");
        row.algo = rs.getString("algo");
        row.params = rs.getString("params");
        row.state = rs.getString("state");
        row.version = rs.getLong("password_version");
        row.mustChange = rs.getBoolean("must_change");
        row.expiresAt = rs.getTimestamp("expires_at").toInstant();
        row.failedCount = rs.getInt("failed_count");
        row.windowStart = instant(rs, "window_start");
        row.lockedUntil = instant(rs, "locked_until");
        row.createdAt = rs.getTimestamp("created_at").toInstant();
        row.updatedAt = rs.getTimestamp("updated_at").toInstant();
        return row;
    }

    private static Instant instant(ResultSet rs, String column) throws SQLException {
        Timestamp value = rs.getTimestamp(column);
        return value == null ? null : value.toInstant();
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
        } catch (CredentialsException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("credentials tx failed", error);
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
