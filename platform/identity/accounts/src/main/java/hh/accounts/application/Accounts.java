package hh.accounts.application;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.text.Normalizer;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ThreadLocalRandom;

/**
 * H02 池内本地账号、主体、规范化登录标识与外部映射（BC-002，DB-005/065/066）。
 * 仅暴露受权端口：每个写操作先核对调用方池范围与动作授权，再以版本 CAS 在本域事务内更新并写审计；
 * 外部映射独立存储，显式核验后才可关联，禁止自动合并与删除最后可登录方式，注销后的标识全生命周期占用。
 */
public final class Accounts {
    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, DUPLICATE_IDENTIFIER, IDENTIFIER_REUSED_AFTER_CLOSED,
        ACCOUNT_NOT_FOUND, VERSION_CONFLICT, INVALID_TRANSITION, ALREADY_CLOSED,
        LAST_LOGIN_METHOD_REQUIRED, UNVERIFIED_MERGE_REJECTED, IMPERSONATION_BLOCKED,
        MAPPING_NOT_FOUND, MAPPING_UNBOUND, MAPPING_CONFLICT, FIRST_ADMIN_ALREADY_GRANTED
    }

    public static final class AccountsException extends RuntimeException {
        private final ErrorCode code;

        public AccountsException(ErrorCode code, String message) {
            super(code + ": " + message);
            this.code = code;
        }

        public ErrorCode errorCode() {
            return code;
        }
    }

    public enum AccountState { PENDING_PASSWORD, ACTIVE, LOCKED, DISABLED, CLOSED }

    /** 受权调用方：池范围 + 已授予动作集合。 */
    public record Caller(String actorId, String poolScope, Set<String> actions) {
        public static Caller of(String actor, String pool, String... granted) {
            return new Caller(actor, pool, Set.of(granted));
        }
    }

    /** 外部身份核验凭据：仅显式核验后才允许关联外部映射。 */
    public record Verification(String method, String verifiedBy, String evidenceRef) {
        public boolean complete() {
            return method != null && !method.isBlank() && verifiedBy != null && !verifiedBy.isBlank()
                    && evidenceRef != null && !evidenceRef.isBlank();
        }
    }

    public record ExternalIdentity(String provider, String subject, boolean verified) {
    }

    /** 外部目录端口：不可用时不得阻止本地主体建立。 */
    public interface DirectoryPort {
        List<ExternalIdentity> lookup(String normalizedIdentifier);
    }

    public static final class DirectoryUnavailableException extends RuntimeException {
        public DirectoryUnavailableException(String message) {
            super(message);
        }
    }

    public record AccountView(String id, String poolId, AccountState state, long version,
                              boolean admin, boolean localCredentialReady, Instant createdAt) {
    }

    public record IdentifierView(String id, String poolId, String accountId, String normalized,
                                 String state, Instant createdAt) {
    }

    public record MappingView(String id, String accountId, String provider, String externalSubject,
                              String state, long version) {
    }

    public record CreateReceipt(AccountView account, IdentifierView identifier, String directory,
                                String firstAdminInstallation) {
    }

    private final String url;
    private final String user;
    private final String password;
    private final String schema;

    private Accounts(String url, String user, String password, String schema) {
        if (schema == null || !schema.matches("^[a-z_][a-z0-9_]*$")) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        this.url = url;
        this.user = user;
        this.password = password;
        this.schema = schema;
    }

    public static Accounts of(String jdbcUrl, String user, String password, String schema) {
        return new Accounts(jdbcUrl, user, password, schema);
    }

    public String schema() {
        return schema;
    }

    // ---------- 规范化与校验 ----------

    /** 登录标识规范化：NFC、去首尾空白、小写；拒绝空值、超长、内部空白与控制字符。 */
    public static String normalizeIdentifier(String raw) {
        if (raw == null) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "identifier required");
        }
        String value = Normalizer.normalize(raw, Normalizer.Form.NFC).strip().toLowerCase(Locale.ROOT);
        if (value.isEmpty() || value.length() > 320) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "identifier length");
        }
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (Character.isWhitespace(ch) || Character.isISOControl(ch)) {
                throw new AccountsException(ErrorCode.INVALID_INPUT, "identifier has whitespace/control");
            }
        }
        return value;
    }

    private static void requireAction(Caller caller, String poolId, String action) {
        if (caller == null || caller.actorId() == null || caller.actorId().isBlank()
                || poolId == null || !poolId.equals(caller.poolScope())
                || caller.actions() == null || !caller.actions().contains(action)) {
            throw new AccountsException(ErrorCode.UNAUTHORIZED, action);
        }
    }

    private static String newId(String prefix) {
        return prefix + "_" + UUID.randomUUID().toString().replace("-", "").substring(0, 20);
    }

    private Connection connection() throws SQLException {
        Properties props = new Properties();
        props.setProperty("user", user);
        props.setProperty("password", password);
        return DriverManager.getConnection(url, props);
    }

    private String q(String table) {
        return schema + "." + table;
    }

    @FunctionalInterface
    private interface Work<T> {
        T run(Connection connection) throws SQLException;
    }

    private <T> T tx(Work<T> work) {
        try (Connection connection = connection()) {
            boolean auto = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                T result = work.run(connection);
                connection.commit();
                return result;
            } catch (SQLException error) {
                connection.rollback();
                throw error;
            } catch (RuntimeException error) {
                connection.rollback();
                throw error;
            } finally {
                connection.setAutoCommit(auto);
            }
        } catch (SQLException error) {
            throw new IllegalStateException("database error", error);
        }
    }

    private static boolean uniqueViolation(SQLException error) {
        return "23505".equals(error.getSQLState());
    }

    // ---------- 账号与标识创建 ----------

    public CreateReceipt createAccount(String poolId, String rawIdentifier, Caller caller, DirectoryPort directory) {
        requireAction(caller, poolId, "account:create");
        return doCreate(poolId, rawIdentifier, caller.actorId(), false, null, directory);
    }

    /** 首位管理员受限创建：每个池一生仅一次，安装标识登记后不可重复授予。 */
    public CreateReceipt createFirstAdmin(String poolId, String rawIdentifier, String installationId,
                                          Caller caller, DirectoryPort directory) {
        requireAction(caller, poolId, "account:first-admin");
        if (installationId == null || installationId.isBlank() || installationId.length() > 64) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "installationId required");
        }
        return doCreate(poolId, rawIdentifier, caller.actorId(), true, installationId, directory);
    }

    private CreateReceipt doCreate(String poolId, String rawIdentifier, String actor, boolean admin,
                                   String installationId, DirectoryPort directory) {
        if (poolId == null || poolId.isBlank()) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "poolId required");
        }
        String normalized = normalizeIdentifier(rawIdentifier);
        final String directoryOutcome = resolveDirectory(directory, normalized);
        String accountId = newId("acc");
        String identifierId = newId("lid");
        try {
            return tx(connection -> {
                if (admin) {
                    try (PreparedStatement ps = connection.prepareStatement(
                            "INSERT INTO " + q("admin_bootstrap") + "(pool_id, installation_id, account_id) VALUES (?, ?, ?)")) {
                        ps.setString(1, poolId);
                        ps.setString(2, installationId);
                        ps.setString(3, accountId);
                        ps.executeUpdate();
                    }
                }
                try (PreparedStatement ps = connection.prepareStatement(
                        "INSERT INTO " + q("account") + "(id, pool_id, state, version, admin, local_credential_ready) VALUES (?, ?, 'PENDING_PASSWORD', 1, ?, false)")) {
                    ps.setString(1, accountId);
                    ps.setString(2, poolId);
                    ps.setBoolean(3, admin);
                    ps.executeUpdate();
                }
                try (PreparedStatement ps = connection.prepareStatement(
                        "INSERT INTO " + q("login_identifier") + "(id, pool_id, account_id, normalized, raw_display, state) VALUES (?, ?, ?, ?, ?, 'ACTIVE')")) {
                    ps.setString(1, identifierId);
                    ps.setString(2, poolId);
                    ps.setString(3, accountId);
                    ps.setString(4, normalized);
                    ps.setString(5, rawIdentifier.strip());
                    ps.executeUpdate();
                }
                audit(connection, poolId, accountId, admin ? "FIRST_ADMIN_CREATED" : "ACCOUNT_CREATED", actor,
                        null, "PENDING_PASSWORD", null, 1L, "directory=" + directoryOutcome);
                AccountView view = readAccount(connection, poolId, accountId);
                IdentifierView identifier = readIdentifier(connection, poolId, normalized);
                return new CreateReceipt(view, identifier, directoryOutcome, installationId);
            });
        } catch (IllegalStateException failure) {
            if (failure.getCause() instanceof SQLException sql && (uniqueViolation(sql) || "23505".equals(sql.getSQLState()))) {
                return diagnoseCreateConflict(poolId, normalized, admin);
            }
            throw failure;
        }
    }

    private static String resolveDirectory(DirectoryPort directory, String normalized) {
        if (directory == null) {
            return "local-only";
        }
        try {
            List<ExternalIdentity> found = directory.lookup(normalized);
            // 外部目录只做提示，不自动合并或建立映射
            return "lookup:" + (found == null ? 0 : found.size());
        } catch (DirectoryUnavailableException unavailable) {
            return "unavailable-local-only";
        }
    }

    private CreateReceipt diagnoseCreateConflict(String poolId, String normalized, boolean admin) {
        try (Connection connection = connection()) {
            if (admin) {
                try (PreparedStatement ps = connection.prepareStatement(
                        "SELECT count(*) FROM " + q("admin_bootstrap") + " WHERE pool_id = ?")) {
                    ps.setString(1, poolId);
                    try (ResultSet rs = ps.executeQuery()) {
                        rs.next();
                        if (rs.getInt(1) > 0) {
                            throw new AccountsException(ErrorCode.FIRST_ADMIN_ALREADY_GRANTED, poolId);
                        }
                    }
                }
            }
            try (PreparedStatement ps = connection.prepareStatement(
                    "SELECT state FROM " + q("login_identifier") + " WHERE pool_id = ? AND normalized = ?")) {
                ps.setString(1, poolId);
                ps.setString(2, normalized);
                try (ResultSet rs = ps.executeQuery()) {
                    if (rs.next()) {
                        String state = rs.getString(1);
                        if ("CLOSED".equals(state)) {
                            throw new AccountsException(ErrorCode.IDENTIFIER_REUSED_AFTER_CLOSED, normalized);
                        }
                        throw new AccountsException(ErrorCode.DUPLICATE_IDENTIFIER, normalized);
                    }
                }
            }
            throw new AccountsException(ErrorCode.DUPLICATE_IDENTIFIER, normalized);
        } catch (SQLException error) {
            throw new IllegalStateException("conflict diagnosis failed", error);
        }
    }

    // ---------- 状态迁移（版本 CAS + 授权 + 审计） ----------

    public AccountView activate(String poolId, String accountId, long expectedVersion, Caller caller) {
        return transition(poolId, accountId, expectedVersion, caller, "account:activate",
                new String[]{"PENDING_PASSWORD"}, "ACTIVE", true);
    }

    public AccountView lock(String poolId, String accountId, long expectedVersion, Caller caller) {
        return transition(poolId, accountId, expectedVersion, caller, "account:lock",
                new String[]{"ACTIVE"}, "LOCKED", false);
    }

    public AccountView unlock(String poolId, String accountId, long expectedVersion, Caller caller) {
        return transition(poolId, accountId, expectedVersion, caller, "account:unlock",
                new String[]{"LOCKED"}, "ACTIVE", false);
    }

    public AccountView disable(String poolId, String accountId, long expectedVersion, Caller caller) {
        return transition(poolId, accountId, expectedVersion, caller, "account:disable",
                new String[]{"PENDING_PASSWORD", "ACTIVE", "LOCKED"}, "DISABLED", false);
    }

    public AccountView close(String poolId, String accountId, long expectedVersion, Caller caller) {
        requireAction(caller, poolId, "account:close");
        return tx(connection -> {
            String sql = "UPDATE " + q("account") + " SET state = 'CLOSED', version = version + 1, closed_at = now(), "
                    + "updated_at = now() WHERE id = ? AND pool_id = ? AND version = ? AND state <> 'CLOSED'";
            int updated;
            try (PreparedStatement ps = connection.prepareStatement(sql)) {
                ps.setString(1, accountId);
                ps.setString(2, poolId);
                ps.setLong(3, expectedVersion);
                updated = ps.executeUpdate();
            }
            if (updated != 1) {
                throw diagnoseTransition(connection, poolId, accountId, expectedVersion, new String[]{"OPEN"});
            }
            try (PreparedStatement ps = connection.prepareStatement(
                    "UPDATE " + q("login_identifier") + " SET state = 'CLOSED', closed_at = now() WHERE pool_id = ? AND account_id = ? AND state = 'ACTIVE'")) {
                ps.setString(1, poolId);
                ps.setString(2, accountId);
                ps.executeUpdate();
            }
            audit(connection, poolId, accountId, "ACCOUNT_CLOSED", caller.actorId(), null, "CLOSED",
                    expectedVersion, expectedVersion + 1, "identifier-closed");
            return readAccount(connection, poolId, accountId);
        });
    }

    private AccountView transition(String poolId, String accountId, long expectedVersion, Caller caller,
                                   String action, String[] fromStates, String target, boolean markCredentialReady) {
        requireAction(caller, poolId, action);
        return tx(connection -> {
            String in = String.join(",", java.util.Collections.nCopies(fromStates.length, "?"));
            String sql = "UPDATE " + q("account") + " SET state = ?, version = version + 1, updated_at = now()"
                    + (markCredentialReady ? ", local_credential_ready = true" : "")
                    + " WHERE id = ? AND pool_id = ? AND version = ? AND state IN (" + in + ")";
            int updated;
            try (PreparedStatement ps = connection.prepareStatement(sql)) {
                int index = 1;
                ps.setString(index++, target);
                ps.setString(index++, accountId);
                ps.setString(index++, poolId);
                ps.setLong(index++, expectedVersion);
                for (String state : fromStates) {
                    ps.setString(index++, state);
                }
                updated = ps.executeUpdate();
            }
            if (updated != 1) {
                throw diagnoseTransition(connection, poolId, accountId, expectedVersion, fromStates);
            }
            audit(connection, poolId, accountId, action.toUpperCase(Locale.ROOT).replace(":", "_"), caller.actorId(),
                    fromStates.length == 1 ? fromStates[0] : String.join("|", fromStates), target,
                    expectedVersion, expectedVersion + 1, "cas");
            return readAccount(connection, poolId, accountId);
        });
    }

    private AccountsException diagnoseTransition(Connection connection, String poolId, String accountId,
                                                 long expectedVersion, String[] fromStates) throws SQLException {
        AccountView current = readAccount(connection, poolId, accountId);
        AccountState state = current.state();
        if (state == AccountState.CLOSED) {
            return new AccountsException(ErrorCode.ALREADY_CLOSED, accountId);
        }
        if (current.version() != expectedVersion) {
            return new AccountsException(ErrorCode.VERSION_CONFLICT,
                    "expected=" + expectedVersion + " actual=" + current.version());
        }
        for (String allowed : fromStates) {
            if ("OPEN".equals(allowed) || state.name().equals(allowed)) {
                return new AccountsException(ErrorCode.INVALID_TRANSITION, state + "->?");
            }
        }
        return new AccountsException(ErrorCode.INVALID_TRANSITION, state + " not in " + String.join("|", fromStates));
    }

    // ---------- 外部映射：显式核验关联 / 解绑，禁止自动合并与删除最后可登录方式 ----------

    public MappingView linkExternal(String poolId, String accountId, String provider, String externalSubject,
                                    Verification verification, Caller caller) {
        requireAction(caller, poolId, "mapping:link");
        if (provider == null || provider.isBlank() || externalSubject == null || externalSubject.isBlank()) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "provider/subject required");
        }
        if (verification == null || !verification.complete()) {
            throw new AccountsException(ErrorCode.UNVERIFIED_MERGE_REJECTED, "explicit verification required");
        }
        String subject = Normalizer.normalize(externalSubject, Normalizer.Form.NFC).strip();
        return tx(connection -> {
            AccountView account = readAccount(connection, poolId, accountId);
            try (PreparedStatement ps = connection.prepareStatement(
                    "SELECT id, account_id FROM " + q("external_mapping")
                            + " WHERE pool_id = ? AND provider = ? AND external_subject = ? AND state = 'VERIFIED'")) {
                ps.setString(1, poolId);
                ps.setString(2, provider);
                ps.setString(3, subject);
                try (ResultSet rs = ps.executeQuery()) {
                    if (rs.next()) {
                        String existingId = rs.getString(1);
                        String existingAccount = rs.getString(2);
                        if (!existingAccount.equals(accountId)) {
                            // 冒用他人已核验的外部关联：零写拒绝，保留原主体与映射
                            throw new AccountsException(ErrorCode.IMPERSONATION_BLOCKED,
                                    "subject bound to another account");
                        }
                        throw new AccountsException(ErrorCode.MAPPING_CONFLICT, existingId);
                    }
                }
            }
            String mappingId = newId("map");
            try (PreparedStatement ps = connection.prepareStatement(
                    "INSERT INTO " + q("external_mapping") + "(id, pool_id, account_id, provider, external_subject, state, verified_by, verification_ref, version) "
                            + "VALUES (?, ?, ?, ?, ?, 'VERIFIED', ?, ?, 1)")) {
                ps.setString(1, mappingId);
                ps.setString(2, poolId);
                ps.setString(3, accountId);
                ps.setString(4, provider);
                ps.setString(5, subject);
                ps.setString(6, verification.verifiedBy());
                ps.setString(7, verification.method() + ":" + verification.evidenceRef());
                ps.executeUpdate();
            }
            history(connection, poolId, mappingId, accountId, provider, subject, "LINKED", caller.actorId(),
                    verification.method());
            audit(connection, poolId, accountId, "MAPPING_LINKED", caller.actorId(), account.state().name(),
                    account.state().name(), account.version(), account.version(), provider);
            return new MappingView(mappingId, accountId, provider, subject, "VERIFIED", 1);
        });
    }

    public MappingView unbindExternal(String poolId, String mappingId, long expectedVersion, Caller caller) {
        requireAction(caller, poolId, "mapping:unbind");
        return tx(connection -> {
            MappingView mapping;
            try (PreparedStatement ps = connection.prepareStatement(
                    "SELECT id, account_id, provider, external_subject, state, version FROM " + q("external_mapping")
                            + " WHERE pool_id = ? AND id = ? FOR UPDATE")) {
                ps.setString(1, poolId);
                ps.setString(2, mappingId);
                try (ResultSet rs = ps.executeQuery()) {
                    if (!rs.next()) {
                        throw new AccountsException(ErrorCode.MAPPING_NOT_FOUND, mappingId);
                    }
                    mapping = new MappingView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getLong(6));
                }
            }
            if ("UNBOUND".equals(mapping.state())) {
                throw new AccountsException(ErrorCode.MAPPING_UNBOUND, mappingId);
            }
            if (mapping.version() != expectedVersion) {
                throw new AccountsException(ErrorCode.VERSION_CONFLICT,
                        "expected=" + expectedVersion + " actual=" + mapping.version());
            }
            AccountView account = readAccount(connection, poolId, mapping.accountId());
            int remaining;
            try (PreparedStatement ps = connection.prepareStatement(
                    "SELECT count(*) FROM " + q("external_mapping")
                            + " WHERE pool_id = ? AND account_id = ? AND state = 'VERIFIED' AND id <> ?")) {
                ps.setString(1, poolId);
                ps.setString(2, mapping.accountId());
                ps.setString(3, mappingId);
                try (ResultSet rs = ps.executeQuery()) {
                    rs.next();
                    remaining = rs.getInt(1);
                }
            }
            // 禁止删除最后可登录方式：无本地凭据且无其它已核验映射时拒绝
            if (!account.localCredentialReady() && remaining == 0) {
                throw new AccountsException(ErrorCode.LAST_LOGIN_METHOD_REQUIRED, mapping.accountId());
            }
            try (PreparedStatement ps = connection.prepareStatement(
                    "UPDATE " + q("external_mapping") + " SET state = 'UNBOUND', version = version + 1, unbound_at = now() "
                            + "WHERE pool_id = ? AND id = ? AND version = ? AND state = 'VERIFIED'")) {
                ps.setString(1, poolId);
                ps.setString(2, mappingId);
                ps.setLong(3, expectedVersion);
                if (ps.executeUpdate() != 1) {
                    throw new AccountsException(ErrorCode.VERSION_CONFLICT, mappingId);
                }
            }
            history(connection, poolId, mappingId, mapping.accountId(), mapping.provider(), mapping.externalSubject(),
                    "UNBOUND", caller.actorId(), "explicit");
            audit(connection, poolId, mapping.accountId(), "MAPPING_UNBOUND", caller.actorId(), account.state().name(),
                    account.state().name(), account.version(), account.version(), mapping.provider());
            return new MappingView(mappingId, mapping.accountId(), mapping.provider(), mapping.externalSubject(),
                    "UNBOUND", expectedVersion + 1);
        });
    }

    // ---------- 审计与历史 ----------

    private void audit(Connection connection, String poolId, String accountId, String action, String actor,
                       String beforeState, String afterState, Long beforeVersion, Long afterVersion, String detail)
            throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "INSERT INTO " + q("account_audit")
                        + "(pool_id, account_id, action, actor, before_state, after_state, before_version, after_version, detail) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")) {
            ps.setString(1, poolId);
            ps.setString(2, accountId);
            ps.setString(3, action);
            ps.setString(4, actor);
            ps.setString(5, beforeState);
            ps.setString(6, afterState);
            if (beforeVersion == null) {
                ps.setNull(7, Types.BIGINT);
            } else {
                ps.setLong(7, beforeVersion);
            }
            if (afterVersion == null) {
                ps.setNull(8, Types.BIGINT);
            } else {
                ps.setLong(8, afterVersion);
            }
            ps.setString(9, detail);
            ps.executeUpdate();
        }
    }

    private void history(Connection connection, String poolId, String mappingId, String accountId, String provider,
                         String subject, String action, String actor, String detail) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "INSERT INTO " + q("external_mapping_history")
                        + "(pool_id, mapping_id, account_id, provider, external_subject, action, actor, detail) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")) {
            ps.setString(1, poolId);
            ps.setString(2, mappingId);
            ps.setString(3, accountId);
            ps.setString(4, provider);
            ps.setString(5, subject);
            ps.setString(6, action);
            ps.setString(7, actor);
            ps.setString(8, detail);
            ps.executeUpdate();
        }
    }

    // ---------- 只读视图 ----------

    private AccountView readAccount(Connection connection, String poolId, String accountId) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "SELECT id, pool_id, state, version, admin, local_credential_ready, created_at FROM " + q("account")
                        + " WHERE pool_id = ? AND id = ?")) {
            ps.setString(1, poolId);
            ps.setString(2, accountId);
            try (ResultSet rs = ps.executeQuery()) {
                if (!rs.next()) {
                    throw new AccountsException(ErrorCode.ACCOUNT_NOT_FOUND, accountId);
                }
                Timestamp created = rs.getTimestamp(7);
                return new AccountView(rs.getString(1), rs.getString(2), AccountState.valueOf(rs.getString(3)),
                        rs.getLong(4), rs.getBoolean(5), rs.getBoolean(6),
                        created == null ? null : created.toInstant());
            }
        }
    }

    private IdentifierView readIdentifier(Connection connection, String poolId, String normalized) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "SELECT id, pool_id, account_id, normalized, state, created_at FROM " + q("login_identifier")
                        + " WHERE pool_id = ? AND normalized = ?")) {
            ps.setString(1, poolId);
            ps.setString(2, normalized);
            try (ResultSet rs = ps.executeQuery()) {
                rs.next();
                Timestamp created = rs.getTimestamp(6);
                return new IdentifierView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), created == null ? null : created.toInstant());
            }
        }
    }

    public AccountView getAccount(String poolId, String accountId) {
        try (Connection connection = connection()) {
            return readAccount(connection, poolId, accountId);
        } catch (SQLException error) {
            throw new IllegalStateException("read failed", error);
        }
    }

    public IdentifierView findIdentifier(String poolId, String rawIdentifier) {
        String normalized = normalizeIdentifier(rawIdentifier);
        try (Connection connection = connection()) {
            return readIdentifier(connection, poolId, normalized);
        } catch (SQLException error) {
            throw new IllegalStateException("read failed", error);
        }
    }

    public List<MappingView> mappings(String poolId, String accountId) {
        List<MappingView> out = new ArrayList<>();
        try (Connection connection = connection();
             PreparedStatement ps = connection.prepareStatement(
                     "SELECT id, account_id, provider, external_subject, state, version FROM " + q("external_mapping")
                             + " WHERE pool_id = ? AND account_id = ? ORDER BY created_at, id")) {
            ps.setString(1, poolId);
            ps.setString(2, accountId);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    out.add(new MappingView(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getLong(6)));
                }
            }
        } catch (SQLException error) {
            throw new IllegalStateException("read failed", error);
        }
        return out;
    }

    public List<String> auditRows(String poolId, String accountId) {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connection();
             PreparedStatement ps = connection.prepareStatement(
                     "SELECT action || '|' || actor || '|' || coalesce(before_version::text,'-') || ' to ' || coalesce(after_version::text,'-') "
                             + "FROM " + q("account_audit") + " WHERE pool_id = ? AND account_id = ? ORDER BY id")) {
            ps.setString(1, poolId);
            ps.setString(2, accountId);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    rows.add(rs.getString(1));
                }
            }
        } catch (SQLException error) {
            throw new IllegalStateException("read failed", error);
        }
        return rows;
    }

    public List<String> mappingHistory(String poolId, String mappingId) {
        List<String> rows = new ArrayList<>();
        try (Connection connection = connection();
             PreparedStatement ps = connection.prepareStatement(
                     "SELECT action || '|' || actor || '|' || provider || '|' || detail FROM " + q("external_mapping_history")
                             + " WHERE pool_id = ? AND mapping_id = ? ORDER BY id")) {
            ps.setString(1, poolId);
            ps.setString(2, mappingId);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    rows.add(rs.getString(1));
                }
            }
        } catch (SQLException error) {
            throw new IllegalStateException("read failed", error);
        }
        return rows;
    }

    public int tableCount(String poolId, String table) {
        if (!Set.of("account", "login_identifier", "external_mapping", "account_audit",
                "external_mapping_history", "admin_bootstrap").contains(table)) {
            throw new AccountsException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        String filter = "admin_bootstrap".equals(table) ? "pool_id = ?" : "pool_id = ?";
        try (Connection connection = connection();
             PreparedStatement ps = connection.prepareStatement("SELECT count(*) FROM " + q(table) + " WHERE " + filter)) {
            ps.setString(1, poolId);
            try (ResultSet rs = ps.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        } catch (SQLException error) {
            throw new IllegalStateException("count failed", error);
        }
    }

    /** 供测试构造不可用外部目录等合成样本使用。 */
    public static long randomNonce() {
        return ThreadLocalRandom.current().nextLong();
    }
}
