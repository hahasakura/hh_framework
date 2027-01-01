package hh.pools.application;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * H01 身份池与可信签发登记应用入口。
 *
 * <p>独立 IAM schema 写入 DB-004；池默认待核验关闭，签发配置核验后进入待对账，
 * 仅在登记 P15 对账回执后开放正式入口。租户开通只读查询，绝不自动创建池。</p>
 */
public final class Pools {

    private static final Pattern ID = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$");
    private static final Pattern INSTALL_ID = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$");
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Pattern SECRET_REF = Pattern.compile("^(vault|secret|env)://[A-Za-z0-9._/-]{1,200}$");
    private static final Pattern RECONCILE_REF = Pattern.compile("^(reconcile|receipt)://[A-Za-z0-9._/-]{1,200}$");
    private static final Pattern ACTOR = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$");
    private static final String COLUMNS = "id,pool_id,installation_id,issuer,signing_key_ref,trust_ref,state,"
            + "signing_config_verified,verified_by,verified_at,reconcile_receipt,opened_at,version,created_at,updated_at";

    private final String schema;
    private final ConnectionFactory connections;

    @FunctionalInterface
    public interface ConnectionFactory {
        Connection open() throws SQLException;
    }

    public enum PoolState {
        PENDING_VERIFICATION,
        PENDING_RECONCILE,
        OPEN,
        DISABLED
    }

    /** 有类型拒绝码；拒绝不改变已有池状态。 */
    public enum ErrorCode {
        INVALID_INPUT,
        INVALID_ISSUER,
        INVALID_SECRET_REF,
        INVALID_RECONCILE_REF,
        DUPLICATE_REQUEST_ITEM,
        DUPLICATE_ISSUER,
        POOL_CONFLICT,
        POOL_NOT_FOUND,
        VERSION_CONFLICT,
        KEY_REF_MISMATCH,
        SIGNING_CONFIG_UNVERIFIED,
        RECONCILE_RECEIPT_REQUIRED,
        TENANT_ID_REQUIRED,
        DB_FAILURE
    }

    public static final class PoolsException extends RuntimeException {
        private final ErrorCode code;

        public PoolsException(ErrorCode code, String message) {
            super(code + ": " + message);
            this.code = code;
        }

        public ErrorCode code() {
            return code;
        }
    }

    /** 登记的单个池规格：池标识、精确 issuer、密钥引用与信任引用。 */
    public record PoolSpec(String poolId, String issuer, String signingKeyRef, String trustRef) {
        public PoolSpec {
            poolId = requireId(poolId, ErrorCode.INVALID_INPUT, "poolId");
            issuer = requireIssuer(issuer);
            signingKeyRef = requireSecretRef(signingKeyRef, "signingKeyRef");
            trustRef = requireSecretRef(trustRef, "trustRef");
        }
    }

    public record PoolView(
            String id,
            String poolId,
            String installationId,
            String issuer,
            String signingKeyRef,
            String trustRef,
            PoolState state,
            boolean signingConfigVerified,
            String verifiedBy,
            Instant verifiedAt,
            String reconcileReceipt,
            Instant openedAt,
            long version,
            Instant createdAt,
            Instant updatedAt) {
        public boolean entryOpen() {
            return state == PoolState.OPEN && signingConfigVerified;
        }
    }

    public record InitializationReceipt(
            String installationId,
            int created,
            int existing,
            boolean idempotentReplay,
            List<PoolView> pools) {
        public InitializationReceipt {
            pools = pools == null ? List.of() : List.copyOf(pools);
        }
    }

    public record VerificationReceipt(
            String poolId,
            PoolState state,
            long version,
            boolean signingConfigVerified,
            boolean entryOpen) {
    }

    public record OpenReceipt(
            String poolId,
            PoolState state,
            long version,
            boolean entryOpen,
            String reconcileReceipt) {
    }

    public Pools(String schema, ConnectionFactory connections) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        this.schema = schema;
        this.connections = connections;
    }

    /** 绑定指定 schema 的 JDBC 连接工厂；每次新连接都设置受限 search_path。 */
    public static Pools of(String jdbcUrl, String user, String password, String schema) {
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        return new Pools(schema, () -> {
            Properties props = new Properties();
            props.setProperty("user", user);
            props.setProperty("password", password);
            Connection connection = DriverManager.getConnection(jdbcUrl, props);
            try (Statement statement = connection.createStatement()) {
                statement.execute("SET search_path TO \"" + schema + "\"");
                return connection;
            } catch (SQLException error) {
                try {
                    connection.close();
                } catch (SQLException ignored) {
                    // 保留原始连接错误
                }
                throw error;
            }
        });
    }

    public String schema() {
        return schema;
    }

    /**
     * 按安装实例幂等登记 P/Q：同安装同池同参数的重复初始化只返回已有行；
     * 同池异参或跨安装重复池拒绝；重复 issuer 无论跨池或跨安装都拒绝；整批事务失败回滚。
     */
    public InitializationReceipt initializeInstallation(String installationId, List<PoolSpec> specs) {
        String install = requireInstallId(installationId);
        if (specs == null || specs.isEmpty() || specs.size() > 100) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "specs must contain 1..100 entries");
        }
        Set<String> poolIds = new HashSet<>();
        Set<String> issuers = new HashSet<>();
        for (PoolSpec spec : specs) {
            if (spec == null) {
                throw new PoolsException(ErrorCode.INVALID_INPUT, "spec is required");
            }
            if (!poolIds.add(spec.poolId())) {
                throw new PoolsException(ErrorCode.DUPLICATE_REQUEST_ITEM, "duplicate poolId in request");
            }
            if (!issuers.add(spec.issuer())) {
                throw new PoolsException(ErrorCode.DUPLICATE_ISSUER, "duplicate issuer in request");
            }
        }
        try (Connection connection = connections.open()) {
            boolean oldAutoCommit = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                int created = 0;
                int existing = 0;
                List<PoolView> views = new ArrayList<>();
                for (PoolSpec spec : specs) {
                    PoolView current = findByInstallationAndPool(connection, install, spec.poolId());
                    if (current != null) {
                        ensureSameSpec(current, spec);
                        existing++;
                        views.add(current);
                        continue;
                    }
                    // 池标识或精确 issuer 的任何占用均拒绝，避免覆盖其他安装或其他池的登记。
                    PoolView issuerOwner = findByIssuer(connection, spec.issuer());
                    if (issuerOwner != null) {
                        throw new PoolsException(ErrorCode.DUPLICATE_ISSUER,
                                "issuer already registered by pool " + issuerOwner.poolId());
                    }
                    PoolView poolOwner = findByPoolId(connection, spec.poolId());
                    if (poolOwner != null) {
                        throw new PoolsException(ErrorCode.POOL_CONFLICT,
                                "pool already registered by installation " + poolOwner.installationId());
                    }
                    String id = "pool-" + UUID.randomUUID().toString().replace("-", "").substring(0, 24);
                    String sql = "INSERT INTO pool(id,pool_id,installation_id,issuer,signing_key_ref,trust_ref,state,"
                            + "signing_config_verified,version,created_at,updated_at) "
                            + "VALUES (?,?,?,?,?,?,?,false,1,now(),now()) "
                            + "ON CONFLICT (installation_id,pool_id) DO NOTHING";
                    int affected;
                    try (PreparedStatement statement = connection.prepareStatement(sql)) {
                        statement.setString(1, id);
                        statement.setString(2, spec.poolId());
                        statement.setString(3, install);
                        statement.setString(4, spec.issuer());
                        statement.setString(5, spec.signingKeyRef());
                        statement.setString(6, spec.trustRef());
                        statement.setString(7, PoolState.PENDING_VERIFICATION.name());
                        affected = statement.executeUpdate();
                    }
                    if (affected == 1) {
                        created++;
                        views.add(requirePoolById(connection, spec.poolId()));
                    } else {
                        // 并发同参数初始化由唯一约束兜底，随后读回并校验参数一致。
                        PoolView raced = findByInstallationAndPool(connection, install, spec.poolId());
                        if (raced == null) {
                            throw new PoolsException(ErrorCode.POOL_CONFLICT, "concurrent pool registration conflict");
                        }
                        ensureSameSpec(raced, spec);
                        existing++;
                        views.add(raced);
                    }
                }
                connection.commit();
                return new InitializationReceipt(install, created, existing, created == 0, views);
            } catch (PoolsException error) {
                rollbackQuietly(connection);
                throw error;
            } catch (SQLException error) {
                rollbackQuietly(connection);
                throw mapSqlError(error);
            } finally {
                restoreAutoCommit(connection, oldAutoCommit);
            }
        } catch (SQLException error) {
            throw mapSqlError(error);
        }
    }

    /** 记录签发配置核验结果；仅匹配已登记密钥引用且版本一致时从待核验推进到待对账，仍保持关闭。 */
    public VerificationReceipt verifySigningConfig(String poolId, long expectedVersion,
                                                   String verifiedSigningKeyRef, String verifier) {
        String id = requireId(poolId, ErrorCode.INVALID_INPUT, "poolId");
        String keyRef = requireSecretRef(verifiedSigningKeyRef, "verifiedSigningKeyRef");
        String actor = requireActor(verifier);
        if (expectedVersion < 1) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "expectedVersion must be >= 1");
        }
        try (Connection connection = connections.open()) {
            boolean oldAutoCommit = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                PoolView current = lockPool(connection, id);
                if (current.version() != expectedVersion) {
                    throw new PoolsException(ErrorCode.VERSION_CONFLICT, "pool version mismatch");
                }
                if (!current.signingKeyRef().equals(keyRef)) {
                    throw new PoolsException(ErrorCode.KEY_REF_MISMATCH, "signingKeyRef does not match registered reference");
                }
                if (current.signingConfigVerified()) {
                    connection.rollback();
                    return new VerificationReceipt(id, current.state(), current.version(), true, current.entryOpen());
                }
                String sql = "UPDATE pool SET signing_config_verified=true, verified_by=?, verified_at=now(), "
                        + "state=?, version=version+1, updated_at=now() WHERE pool_id=? AND version=?";
                try (PreparedStatement statement = connection.prepareStatement(sql)) {
                    statement.setString(1, actor);
                    statement.setString(2, PoolState.PENDING_RECONCILE.name());
                    statement.setString(3, id);
                    statement.setLong(4, expectedVersion);
                    if (statement.executeUpdate() != 1) {
                        throw new PoolsException(ErrorCode.VERSION_CONFLICT, "pool version changed concurrently");
                    }
                }
                PoolView updated = requirePoolById(connection, id);
                connection.commit();
                return new VerificationReceipt(id, updated.state(), updated.version(),
                        updated.signingConfigVerified(), updated.entryOpen());
            } catch (PoolsException error) {
                rollbackQuietly(connection);
                throw error;
            } catch (SQLException error) {
                rollbackQuietly(connection);
                throw mapSqlError(error);
            } finally {
                restoreAutoCommit(connection, oldAutoCommit);
            }
        } catch (SQLException error) {
            throw mapSqlError(error);
        }
    }

    /**
     * 应用 P15 对账回执后开放正式入口；未验签发配置或无回执时拒绝且池保持关闭。
     */
    public OpenReceipt applyReconcile(String poolId, long expectedVersion, String reconcileReceipt) {
        String id = requireId(poolId, ErrorCode.INVALID_INPUT, "poolId");
        String receipt = requireReconcileRef(reconcileReceipt);
        if (expectedVersion < 1) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "expectedVersion must be >= 1");
        }
        try (Connection connection = connections.open()) {
            boolean oldAutoCommit = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                PoolView current = lockPool(connection, id);
                if (current.version() != expectedVersion) {
                    throw new PoolsException(ErrorCode.VERSION_CONFLICT, "pool version mismatch");
                }
                if (!current.signingConfigVerified()) {
                    throw new PoolsException(ErrorCode.SIGNING_CONFIG_UNVERIFIED,
                            "pool signing config is not verified; keeping pool closed");
                }
                if (current.state() == PoolState.OPEN && receipt.equals(current.reconcileReceipt())) {
                    connection.rollback();
                    return new OpenReceipt(id, current.state(), current.version(), true, current.reconcileReceipt());
                }
                String sql = "UPDATE pool SET state=?, reconcile_receipt=?, opened_at=now(), "
                        + "version=version+1, updated_at=now() WHERE pool_id=? AND version=?";
                try (PreparedStatement statement = connection.prepareStatement(sql)) {
                    statement.setString(1, PoolState.OPEN.name());
                    statement.setString(2, receipt);
                    statement.setString(3, id);
                    statement.setLong(4, expectedVersion);
                    if (statement.executeUpdate() != 1) {
                        throw new PoolsException(ErrorCode.VERSION_CONFLICT, "pool version changed concurrently");
                    }
                }
                PoolView updated = requirePoolById(connection, id);
                connection.commit();
                return new OpenReceipt(id, updated.state(), updated.version(),
                        updated.entryOpen(), updated.reconcileReceipt());
            } catch (PoolsException error) {
                rollbackQuietly(connection);
                throw error;
            } catch (SQLException error) {
                rollbackQuietly(connection);
                throw mapSqlError(error);
            } finally {
                restoreAutoCommit(connection, oldAutoCommit);
            }
        } catch (SQLException error) {
            throw mapSqlError(error);
        }
    }

    public PoolView getPool(String poolId) {
        String id = requireId(poolId, ErrorCode.INVALID_INPUT, "poolId");
        try (Connection connection = connections.open()) {
            return requirePoolById(connection, id);
        } catch (SQLException error) {
            throw mapSqlError(error);
        }
    }

    public List<PoolView> listByInstallation(String installationId) {
        String install = requireInstallId(installationId);
        try (Connection connection = connections.open();
             PreparedStatement statement = connection.prepareStatement(
                     "SELECT " + COLUMNS + " FROM pool WHERE installation_id=? ORDER BY pool_id")) {
            statement.setString(1, install);
            try (ResultSet rows = statement.executeQuery()) {
                List<PoolView> out = new ArrayList<>();
                while (rows.next()) {
                    out.add(readView(rows));
                }
                return out;
            }
        } catch (SQLException error) {
            throw mapSqlError(error);
        }
    }

    public boolean isEntryOpen(String poolId) {
        return getPool(poolId).entryOpen();
    }

    /**
     * 租户开通侧只读引用池；不存在的池直接拒绝且绝不自动建池。
     */
    public PoolView requirePoolForTenant(String tenantId, String poolId) {
        // 先校验原始 tenantId 无首尾空白，避免 requireId 内部 trim 让非法输入通过
        if (tenantId == null || !tenantId.equals(tenantId.trim())) {
            throw new PoolsException(ErrorCode.TENANT_ID_REQUIRED, "invalid tenantId");
        }
        requireId(tenantId, ErrorCode.TENANT_ID_REQUIRED, "tenantId");
        String id = requireId(poolId, ErrorCode.INVALID_INPUT, "poolId");
        return getPool(id);
    }

    private static PoolView findByInstallationAndPool(Connection connection, String installationId, String poolId)
            throws SQLException {
        String sql = "SELECT " + COLUMNS + " FROM pool WHERE installation_id=? AND pool_id=? FOR UPDATE";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, installationId);
            statement.setString(2, poolId);
            try (ResultSet rows = statement.executeQuery()) {
                return rows.next() ? readView(rows) : null;
            }
        }
    }

    private static PoolView findByIssuer(Connection connection, String issuer) throws SQLException {
        String sql = "SELECT " + COLUMNS + " FROM pool WHERE issuer=? FOR UPDATE";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, issuer);
            try (ResultSet rows = statement.executeQuery()) {
                return rows.next() ? readView(rows) : null;
            }
        }
    }

    private static PoolView findByPoolId(Connection connection, String poolId) throws SQLException {
        String sql = "SELECT " + COLUMNS + " FROM pool WHERE pool_id=? FOR UPDATE";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, poolId);
            try (ResultSet rows = statement.executeQuery()) {
                return rows.next() ? readView(rows) : null;
            }
        }
    }

    private static PoolView lockPool(Connection connection, String poolId) throws SQLException {
        String sql = "SELECT " + COLUMNS + " FROM pool WHERE pool_id=? FOR UPDATE";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, poolId);
            try (ResultSet rows = statement.executeQuery()) {
                if (!rows.next()) {
                    throw new PoolsException(ErrorCode.POOL_NOT_FOUND, "pool not found: " + poolId);
                }
                return readView(rows);
            }
        }
    }

    private static PoolView requirePoolById(Connection connection, String poolId) throws SQLException {
        PoolView view = findByPoolId(connection, poolId);
        if (view == null) {
            throw new PoolsException(ErrorCode.POOL_NOT_FOUND, "pool not found: " + poolId);
        }
        return view;
    }

    private static void ensureSameSpec(PoolView current, PoolSpec spec) {
        if (!current.issuer().equals(spec.issuer())
                || !current.signingKeyRef().equals(spec.signingKeyRef())
                || !current.trustRef().equals(spec.trustRef())) {
            throw new PoolsException(ErrorCode.POOL_CONFLICT,
                    "pool already registered with different issuer/key/trust references");
        }
    }

    private static PoolView readView(ResultSet rows) throws SQLException {
        Timestamp verifiedAt = rows.getTimestamp("verified_at");
        Timestamp openedAt = rows.getTimestamp("opened_at");
        PoolState state;
        try {
            state = PoolState.valueOf(rows.getString("state"));
        } catch (IllegalArgumentException error) {
            throw new PoolsException(ErrorCode.DB_FAILURE, "unknown pool state in database");
        }
        return new PoolView(
                rows.getString("id"),
                rows.getString("pool_id"),
                rows.getString("installation_id"),
                rows.getString("issuer"),
                rows.getString("signing_key_ref"),
                rows.getString("trust_ref"),
                state,
                rows.getBoolean("signing_config_verified"),
                rows.getString("verified_by"),
                verifiedAt == null ? null : verifiedAt.toInstant(),
                rows.getString("reconcile_receipt"),
                openedAt == null ? null : openedAt.toInstant(),
                rows.getLong("version"),
                rows.getTimestamp("created_at").toInstant(),
                rows.getTimestamp("updated_at").toInstant());
    }

    private static PoolsException mapSqlError(SQLException error) {
        String state = error.getSQLState();
        String message = error.getMessage() == null ? "" : error.getMessage();
        if ("23505".equals(state)) {
            if (message.contains("ux_pool_issuer")) {
                return new PoolsException(ErrorCode.DUPLICATE_ISSUER, "issuer unique constraint rejected");
            }
            if (message.contains("ux_pool_pool_id") || message.contains("ux_pool_installation_pool")) {
                return new PoolsException(ErrorCode.POOL_CONFLICT, "pool unique constraint rejected");
            }
            return new PoolsException(ErrorCode.POOL_CONFLICT, "unique constraint rejected");
        }
        if ("23514".equals(state) && message.contains("ck_pool_open_requires_verified")) {
            return new PoolsException(ErrorCode.SIGNING_CONFIG_UNVERIFIED, "database rejected opening unverified pool");
        }
        return new PoolsException(ErrorCode.DB_FAILURE, "database operation failed sqlstate=" + state);
    }

    private static void rollbackQuietly(Connection connection) {
        try {
            connection.rollback();
        } catch (SQLException ignored) {
            // 保留原始错误
        }
    }

    private static void restoreAutoCommit(Connection connection, boolean oldAutoCommit) {
        try {
            connection.setAutoCommit(oldAutoCommit);
        } catch (SQLException ignored) {
            // 连接随后关闭
        }
    }

    private static String requireId(String value, ErrorCode code, String field) {
        if (value == null || value.isBlank()) {
            throw new PoolsException(code, field + " is required");
        }
        String text = value.trim();
        if (!ID.matcher(text).matches()) {
            throw new PoolsException(code, field + " has invalid format");
        }
        return text;
    }

    private static String requireInstallId(String value) {
        if (value == null || value.isBlank() || !INSTALL_ID.matcher(value).matches()) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "installationId has invalid format");
        }
        return value;
    }

    private static String requireIssuer(String value) {
        if (value == null || value.isBlank() || !value.equals(value.trim())) {
            throw new PoolsException(ErrorCode.INVALID_ISSUER, "issuer must be exact");
        }
        if (value.endsWith("/") || value.contains("*")) {
            throw new PoolsException(ErrorCode.INVALID_ISSUER, "issuer must not contain wildcard or trailing slash");
        }
        URI uri;
        try {
            uri = URI.create(value);
        } catch (IllegalArgumentException error) {
            throw new PoolsException(ErrorCode.INVALID_ISSUER, "issuer must be an absolute https URI");
        }
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                || uri.getRawFragment() != null) {
            throw new PoolsException(ErrorCode.INVALID_ISSUER, "issuer must be https without userinfo/query/fragment");
        }
        return value;
    }

    private static String requireSecretRef(String value, String field) {
        if (value == null || !SECRET_REF.matcher(value).matches()) {
            throw new PoolsException(ErrorCode.INVALID_SECRET_REF,
                    field + " must be a vault/secret/env reference, not plaintext key material");
        }
        return value;
    }

    private static String requireReconcileRef(String value) {
        if (value == null || !RECONCILE_REF.matcher(value).matches()) {
            throw new PoolsException(ErrorCode.RECONCILE_RECEIPT_REQUIRED,
                    "reconcile receipt reference is required");
        }
        return value;
    }

    private static String requireActor(String value) {
        if (value == null || !ACTOR.matcher(value).matches()) {
            throw new PoolsException(ErrorCode.INVALID_INPUT, "verifier has invalid format");
        }
        return value;
    }
}
