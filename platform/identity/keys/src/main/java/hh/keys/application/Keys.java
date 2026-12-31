package hh.keys.application;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.interfaces.ECPublicKey;
import java.security.spec.X509EncodedKeySpec;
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
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * H04 受控签发密钥端口：每池独立签发引用、轮换窗口、紧急停用、恢复校验、发现文档与 JWKS。
 *
 * <p>私钥始终留在 {@link KeyMaterialPort} 背后，本类与数据库只保存密钥引用、引用版本、公钥与轮换窗口。
 * 管理与签发、恢复动作分离；跨池一律按 pool_id 限定，不存在的池内 kid 返回 NOT_FOUND，绝不回退到其他池。
 */
public final class Keys {
    private static final Pattern KID = Pattern.compile("^[A-Za-z0-9._-]{1,64}$");
    private static final Pattern SCHEMA = Pattern.compile("^[a-z_][a-z0-9_]*$");
    private static final Set<String> SUPPORTED_ALGS = Set.of("ES256");

    private final String jdbcUrl;
    private final String user;
    private final String password;
    private final String schema;
    private final KeyMaterialPort port;
    private final PoolDirectory directory;
    private final DiscoveryCapabilities capabilities;
    private final KeyPolicy policy;

    private Keys(String jdbcUrl, String user, String password, String schema, KeyMaterialPort port,
                 PoolDirectory directory, DiscoveryCapabilities capabilities, KeyPolicy policy) {
        if (jdbcUrl == null || jdbcUrl.isBlank() || user == null || password == null) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "jdbc credentials required");
        }
        if (schema == null || !SCHEMA.matcher(schema).matches()) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "unsafe schema");
        }
        if (port == null || directory == null || capabilities == null || policy == null) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "port, directory, capabilities and policy required");
        }
        if (policy.verificationWindow() == null || policy.verificationWindow().isNegative()
                || policy.activeLifetime() == null || policy.activeLifetime().isNegative()
                || policy.maxJwksCache() == null || policy.maxJwksCache().isNegative()) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "invalid key policy");
        }
        if (!SUPPORTED_ALGS.containsAll(capabilities.algs()) || capabilities.algs().isEmpty()) {
            throw new KeysException(ErrorCode.ALG_UNSUPPORTED, "capabilities only support ES256");
        }
        this.jdbcUrl = jdbcUrl;
        this.user = user;
        this.password = password;
        this.schema = schema;
        this.port = port;
        this.directory = directory;
        this.capabilities = capabilities;
        this.policy = policy;
    }

    /** 装配入口：密钥材料端口、池目录、已交付能力与轮换策略由运行壳注入。 */
    public static Keys of(String jdbcUrl, String user, String password, String schema, KeyMaterialPort port,
                          PoolDirectory directory, DiscoveryCapabilities capabilities, KeyPolicy policy) {
        return new Keys(jdbcUrl, user, password, schema, port, directory, capabilities, policy);
    }

    // ---------- 对外类型 ----------

    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, KID_CONFLICT, NOT_FOUND, VERSION_CONFLICT, ALREADY_REVOKED,
        INVALID_TRANSITION, KEY_UNAVAILABLE, KEY_REFERENCE_MISSING, KEY_EXPIRED, RECOVERY_FAILED,
        POOL_NOT_OPEN, ALG_UNSUPPORTED
    }

    public static final class KeysException extends RuntimeException {
        private final ErrorCode errorCode;

        public KeysException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 受控密钥端口：私钥不导出，只暴露生成、读取公钥元信息与签名。 */
    public interface KeyMaterialPort {
        KeyMaterial generate(String keyRef, String alg);

        KeyMaterial read(String keyRef);

        byte[] sign(String keyRef, String alg, byte[] payload);
    }

    /** 密钥材料元信息：引用、引用版本、算法和公钥（不含私钥）。 */
    public record KeyMaterial(String keyRef, int refVersion, String alg, PublicKey publicKey) {
    }

    /** 池目录公开端口：仅暴露池标识、固定 issuer 与是否已开放。 */
    public interface PoolDirectory {
        PoolDescriptor find(String poolId);
    }

    public record PoolDescriptor(String poolId, String issuer, boolean open) {
    }

    /** 已交付能力清单：未列入的端点、授权类型与挑战方法不得出现在发现文档。 */
    public record DiscoveryCapabilities(Set<String> deliveredEndpoints, Set<String> scopes, Set<String> algs) {
        public DiscoveryCapabilities {
            deliveredEndpoints = Set.copyOf(deliveredEndpoints);
            scopes = Set.copyOf(scopes);
            algs = Set.copyOf(algs);
        }

        /** H04 阶段只交付发现文档与 JWKS，不宣告授权、令牌、用户信息等未交付能力。 */
        public static DiscoveryCapabilities baseline() {
            return new DiscoveryCapabilities(Set.of(), Set.of("openid"), Set.of("ES256"));
        }
    }

    public record KeyPolicy(Duration verificationWindow, Duration activeLifetime, Duration maxJwksCache) {
        public static KeyPolicy defaults() {
            return new KeyPolicy(Duration.ofHours(24), Duration.ofDays(90), Duration.ofMinutes(5));
        }
    }

    public record Caller(String id, String poolId, Set<String> actions) {
        public static Caller of(String id, String poolId, String... actions) {
            return new Caller(id, poolId, Set.of(actions));
        }
    }

    public enum KeyState { PUBLISHED, ACTIVE, RETIRING, RETIRED, REVOKED }

    public record KeyView(String poolId, String issuer, String kid, String alg, String keyRef, int keyRefVersion,
                          String publicKeyDigest, long version, KeyState state, Instant publishAt, Instant activateAt,
                          Instant retireAt, Instant expiresAt, Instant revokedAt) {
    }

    public record SignedToken(String poolId, String kid, String alg, byte[] payload, byte[] signature) {
    }

    /** 恢复快照条目：校验引用版本（行版本）与公钥摘要。 */
    public record RecoveryCheck(String kid, long version, String publicKeyDigest) {
    }

    public record RecoveryReceipt(String recoveryId, String poolId, int checked, int ok, String outcome) {
    }

    /** JWKS 响应视图：公钥集合、缓存窗口（秒）、密钥集修订与 kid 是否命中。 */
    public record JwksView(List<Map<String, Object>> keys, long cacheMaxAgeSeconds, String revision, boolean kidFound) {
    }

    // ---------- 受理动作：签发密钥管理 ----------

    /** 发布新公钥（先发布公钥，后切签）。 */
    public KeyView publish(String poolId, String kid, String alg, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        requireInput(kid, "kid");
        requireInput(alg, "alg");
        requireAction(caller, poolId, "key:manage");
        if (!KID.matcher(kid).matches()) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "invalid kid");
        }
        if (!SUPPORTED_ALGS.contains(alg)) {
            throw new KeysException(ErrorCode.ALG_UNSUPPORTED, alg);
        }
        PoolDescriptor pool = requireOpenPool(poolId);
        String keyRef = "km_" + poolId + "_" + kid + "_" + shortId();
        KeyMaterial material;
        try {
            material = port.generate(keyRef, alg);
        } catch (RuntimeException failure) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "key material generation failed");
        }
        if (material == null || material.publicKey() == null) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "key material unavailable");
        }
        String spki = Base64.getEncoder().encodeToString(material.publicKey().getEncoded());
        String digest = sha256Hex(material.publicKey().getEncoded());
        String id = "key_" + shortId();
        return tx(connection -> {
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("signing_key") + " (id, pool_id, issuer, kid, alg, key_ref, key_ref_version, "
                            + "public_key, public_key_digest, version, state, publish_at, created_by, created_at, updated_at) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'PUBLISHED', ?, ?, ?, ?)")) {
                insert.setString(1, id);
                insert.setString(2, poolId);
                insert.setString(3, pool.issuer());
                insert.setString(4, kid);
                insert.setString(5, alg);
                insert.setString(6, keyRef);
                insert.setInt(7, material.refVersion());
                insert.setString(8, spki);
                insert.setString(9, digest);
                insert.setTimestamp(10, Timestamp.from(now));
                insert.setString(11, caller.id());
                insert.setTimestamp(12, Timestamp.from(now));
                insert.setTimestamp(13, Timestamp.from(now));
                insert.executeUpdate();
            } catch (SQLException sql) {
                if ("23505".equals(sql.getSQLState())) {
                    throw new KeysException(ErrorCode.KID_CONFLICT, "kid already exists in pool");
                }
                throw sql;
            }
            audit(connection, poolId, kid, "KEY_PUBLISHED", caller.id(), null, 1L, "alg=" + alg);
            return loadView(connection, poolId, kid);
        });
    }

    /** 激活待用公钥并切签：原 ACTIVE 键进入 RETIRING，保留验证窗口。 */
    public KeyView activate(String poolId, String kid, long expectedVersion, Caller caller, Instant now) {
        requireAction(caller, poolId, "key:manage");
        return tx(connection -> {
            KeyRow row = lockKey(connection, poolId, kid);
            checkVersion(row, expectedVersion);
            if (row.state != KeyState.PUBLISHED) {
                throw new KeysException(ErrorCode.INVALID_TRANSITION, "activate requires PUBLISHED");
            }
            Instant retireAt = now.plus(policy.verificationWindow());
            List<String[]> demoted = new ArrayList<>();
            try (PreparedStatement demote = connection.prepareStatement(
                    "UPDATE " + table("signing_key") + " SET state = 'RETIRING', retire_at = ?, version = version + 1, "
                            + "updated_at = ? WHERE pool_id = ? AND state = 'ACTIVE' AND kid <> ? RETURNING kid, version")) {
                demote.setTimestamp(1, Timestamp.from(retireAt));
                demote.setTimestamp(2, Timestamp.from(now));
                demote.setString(3, poolId);
                demote.setString(4, kid);
                try (ResultSet rs = demote.executeQuery()) {
                    while (rs.next()) {
                        demoted.add(new String[] {rs.getString(1), Long.toString(rs.getLong(2))});
                    }
                }
            }
            for (String[] old : demoted) {
                long after = Long.parseLong(old[1]);
                audit(connection, poolId, old[0], "KEY_RETIRING", caller.id(), after - 1, after,
                        "rotation->" + kid + ";retireAt=" + retireAt);
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("signing_key") + " SET state = 'ACTIVE', activate_at = ?, expires_at = ?, "
                            + "version = version + 1, updated_at = ? WHERE id = ?")) {
                update.setTimestamp(1, Timestamp.from(now));
                update.setTimestamp(2, Timestamp.from(now.plus(policy.activeLifetime())));
                update.setTimestamp(3, Timestamp.from(now));
                update.setString(4, row.id);
                update.executeUpdate();
            }
            audit(connection, poolId, kid, "KEY_ACTIVATED", caller.id(), row.version, row.version + 1,
                    "expiresAt=" + now.plus(policy.activeLifetime()));
            return loadView(connection, poolId, kid);
        });
    }

    /** 结束验证窗口或放弃未激活公钥。 */
    public KeyView retire(String poolId, String kid, long expectedVersion, Caller caller, Instant now) {
        requireAction(caller, poolId, "key:manage");
        return tx(connection -> {
            KeyRow row = lockKey(connection, poolId, kid);
            checkVersion(row, expectedVersion);
            if (row.state != KeyState.PUBLISHED && row.state != KeyState.RETIRING) {
                throw new KeysException(ErrorCode.INVALID_TRANSITION, "retire requires PUBLISHED or RETIRING");
            }
            Instant effective = row.retireAt == null ? now : row.retireAt.isBefore(now) ? row.retireAt : now;
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("signing_key") + " SET state = 'RETIRED', retire_at = ?, version = version + 1, "
                            + "updated_at = ? WHERE id = ?")) {
                update.setTimestamp(1, Timestamp.from(effective));
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, row.id);
                update.executeUpdate();
            }
            audit(connection, poolId, kid, "KEY_RETIRED", caller.id(), row.version, row.version + 1,
                    "from=" + row.state);
            return loadView(connection, poolId, kid);
        });
    }

    /** 紧急停用：任一未退役状态立即失效，JWKS 与验签同步拒绝。 */
    public KeyView revoke(String poolId, String kid, long expectedVersion, String reason, Caller caller, Instant now) {
        requireInput(reason, "reason");
        if (reason.length() > 200) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "reason too long");
        }
        requireAction(caller, poolId, "key:manage");
        return tx(connection -> {
            KeyRow row = lockKey(connection, poolId, kid);
            if (row.state == KeyState.REVOKED) {
                throw new KeysException(ErrorCode.ALREADY_REVOKED, "already revoked");
            }
            checkVersion(row, expectedVersion);
            if (row.state == KeyState.RETIRED) {
                throw new KeysException(ErrorCode.INVALID_TRANSITION, "cannot revoke RETIRED key");
            }
            try (PreparedStatement update = connection.prepareStatement(
                    "UPDATE " + table("signing_key") + " SET state = 'REVOKED', revoked_at = ?, version = version + 1, "
                            + "updated_at = ? WHERE id = ?")) {
                update.setTimestamp(1, Timestamp.from(now));
                update.setTimestamp(2, Timestamp.from(now));
                update.setString(3, row.id);
                update.executeUpdate();
            }
            audit(connection, poolId, kid, "KEY_REVOKED", caller.id(), row.version, row.version + 1,
                    "from=" + row.state + ";reason=" + reason);
            return loadView(connection, poolId, kid);
        });
    }

    // ---------- 消费动作：签名与验签 ----------

    /** 使用当前 ACTIVE 键签名；密钥材料缺失、版本/公钥不一致或已过期时停止签发。 */
    public SignedToken sign(String poolId, byte[] payload, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        if (payload == null) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "payload required");
        }
        requireAction(caller, poolId, "token:sign");
        KeyRow active = tx(connection -> loadActive(connection, poolId));
        if (active == null) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "no ACTIVE signing key");
        }
        if (active.expiresAt == null || !now.isBefore(active.expiresAt)) {
            throw new KeysException(ErrorCode.KEY_EXPIRED, "ACTIVE key expired");
        }
        KeyMaterial material = readMaterial(active.keyRef);
        if (material.refVersion() != active.keyRefVersion
                || material.publicKey() == null
                || !sha256Hex(material.publicKey().getEncoded()).equals(active.publicKeyDigest)) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "key reference version or public key mismatch");
        }
        byte[] signature;
        try {
            signature = port.sign(active.keyRef, active.alg, payload);
        } catch (RuntimeException failure) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "signing failed");
        }
        if (signature == null || signature.length == 0) {
            throw new KeysException(ErrorCode.KEY_UNAVAILABLE, "empty signature");
        }
        return new SignedToken(poolId, active.kid, active.alg, payload.clone(), signature);
    }

    /** 验签：仅使用本池、处于信任窗口内的公钥（ACTIVE 未过期或 RETIRING 在窗口内）。 */
    public boolean verify(String poolId, byte[] payload, byte[] signature, String kid, Instant now) {
        if (poolId == null || payload == null || signature == null || kid == null) {
            return false;
        }
        KeyRow row = tx(connection -> {
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT * FROM " + table("signing_key") + " WHERE pool_id = ? AND kid = ?")) {
                query.setString(1, poolId);
                query.setString(2, kid);
                try (ResultSet rs = query.executeQuery()) {
                    return rs.next() ? mapRow(rs) : null;
                }
            }
        });
        if (row == null) {
            return false;
        }
        boolean trusted;
        if (row.state == KeyState.ACTIVE) {
            trusted = row.expiresAt != null && now.isBefore(row.expiresAt);
        } else if (row.state == KeyState.RETIRING) {
            trusted = row.retireAt != null && now.isBefore(row.retireAt);
        } else {
            trusted = false;
        }
        if (!trusted) {
            return false;
        }
        try {
            PublicKey key = KeyFactory.getInstance("EC")
                    .generatePublic(new X509EncodedKeySpec(Base64.getDecoder().decode(row.publicKey)));
            Signature verifier = Signature.getInstance("SHA256withECDSA");
            verifier.initVerify(key);
            verifier.update(payload);
            return verifier.verify(signature);
        } catch (Exception invalid) {
            return false;
        }
    }

    // ---------- 恢复校验 ----------

    /**
     * 恢复校验：逐项核对数据库中的引用版本与公钥摘要是否与受控密钥端口一致，并要求快照覆盖当前 ACTIVE/RETIRING 键。
     * 校验失败会留下 FAILED 恢复记录并抛出 RECOVERY_FAILED，不产生任何未授权的密钥状态变化。
     */
    public RecoveryReceipt recover(String poolId, List<RecoveryCheck> expected, Caller caller, Instant now) {
        requireInput(poolId, "poolId");
        if (expected == null) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "expected checks required");
        }
        requireAction(caller, poolId, "key:recover");
        String recoveryId = "rec_" + shortId();
        Connection connection = null;
        try {
            connection = open();
            connection.setAutoCommit(false);
            List<String> failures = new ArrayList<>();
            int okCount = 0;
            Set<String> covered = new LinkedHashSet<>();
            for (RecoveryCheck item : expected) {
                if (item == null || item.kid() == null) {
                    failures.add("invalid-check");
                    continue;
                }
                covered.add(item.kid());
                KeyRow row = selectKey(connection, poolId, item.kid());
                if (row == null) {
                    failures.add(item.kid() + ":NOT_FOUND");
                    continue;
                }
                if (row.version != item.version()) {
                    failures.add(item.kid() + ":VERSION_MISMATCH");
                    continue;
                }
                if (item.publicKeyDigest() == null || !row.publicKeyDigest.equals(item.publicKeyDigest())) {
                    failures.add(item.kid() + ":PUBLIC_KEY_MISMATCH");
                    continue;
                }
                try {
                    KeyMaterial material = port.read(row.keyRef);
                    if (material == null || material.publicKey() == null) {
                        failures.add(item.kid() + ":KEY_REFERENCE_MISSING");
                        continue;
                    }
                    if (material.refVersion() != row.keyRefVersion
                            || !sha256Hex(material.publicKey().getEncoded()).equals(row.publicKeyDigest)) {
                        failures.add(item.kid() + ":KEY_REFERENCE_MISMATCH");
                        continue;
                    }
                } catch (RuntimeException missing) {
                    failures.add(item.kid() + ":KEY_REFERENCE_MISSING");
                    continue;
                }
                if (row.state == KeyState.ACTIVE && (row.expiresAt == null || !now.isBefore(row.expiresAt))) {
                    failures.add(item.kid() + ":KEY_EXPIRED");
                    continue;
                }
                if (row.state == KeyState.RETIRING && (row.retireAt == null || !now.isBefore(row.retireAt))) {
                    failures.add(item.kid() + ":VERIFY_WINDOW_EXPIRED");
                    continue;
                }
                okCount++;
            }
            // 快照必须覆盖当前所有 ACTIVE 与仍在窗口内的 RETIRING 键，否则视为不完整恢复
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT kid, state, retire_at, expires_at FROM " + table("signing_key")
                            + " WHERE pool_id = ? AND state IN ('ACTIVE', 'RETIRING')")) {
                query.setString(1, poolId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        String kid = rs.getString(1);
                        String state = rs.getString(2);
                        if (!covered.contains(kid)) {
                            boolean relevant = "ACTIVE".equals(state)
                                    || (rs.getTimestamp(3) != null && now.isBefore(rs.getTimestamp(3).toInstant()));
                            if (relevant) {
                                failures.add(kid + ":MISSING_IN_SNAPSHOT");
                            }
                        }
                    }
                }
            }
            if (expected.isEmpty()) {
                failures.add("EMPTY_SNAPSHOT");
            }
            String outcome = failures.isEmpty() ? "VERIFIED" : "FAILED";
            String detail = failures.isEmpty() ? "all checks passed" : String.join(",", failures);
            try (PreparedStatement insert = connection.prepareStatement(
                    "INSERT INTO " + table("signing_key_recovery")
                            + " (id, pool_id, actor, checked_count, ok_count, outcome, detail, created_at) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")) {
                insert.setString(1, recoveryId);
                insert.setString(2, poolId);
                insert.setString(3, caller.id());
                insert.setInt(4, expected.size());
                insert.setInt(5, okCount);
                insert.setString(6, outcome);
                insert.setString(7, detail.length() > 500 ? detail.substring(0, 500) : detail);
                insert.setTimestamp(8, Timestamp.from(now));
                insert.executeUpdate();
            }
            connection.commit();
            if (!failures.isEmpty()) {
                throw new KeysException(ErrorCode.RECOVERY_FAILED, detail);
            }
            return new RecoveryReceipt(recoveryId, poolId, expected.size(), okCount, outcome);
        } catch (KeysException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("recovery failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    // ---------- 公开只读接口：OI01 发现文档与 OI02 JWKS ----------

    /** OI01：匿名发现文档，只包含已交付能力；未开放或未知池拒绝。 */
    public Map<String, Object> discovery(String poolId) {
        requireInput(poolId, "poolId");
        PoolDescriptor pool = requireOpenPool(poolId);
        String issuer = pool.issuer();
        String base = issuer.endsWith("/") ? issuer.substring(0, issuer.length() - 1) : issuer;
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("issuer", issuer);
        Set<String> delivered = capabilities.deliveredEndpoints();
        if (delivered.contains("authorization")) {
            doc.put("authorization_endpoint", base + "/oauth2/authorize");
        }
        if (delivered.contains("token")) {
            doc.put("token_endpoint", base + "/oauth2/token");
        }
        if (delivered.contains("userinfo")) {
            doc.put("userinfo_endpoint", base + "/oauth2/userinfo");
        }
        if (delivered.contains("revocation")) {
            doc.put("revocation_endpoint", base + "/oauth2/revoke");
        }
        if (delivered.contains("end_session")) {
            doc.put("end_session_endpoint", base + "/oauth2/end-session");
        }
        doc.put("jwks_uri", base + "/oauth2/jwks");
        doc.put("response_types_supported", List.of("code"));
        doc.put("subject_types_supported", List.of("public"));
        doc.put("id_token_signing_alg_values_supported", new ArrayList<>(sorted(capabilities.algs())));
        doc.put("scopes_supported", new ArrayList<>(sorted(capabilities.scopes())));
        if (delivered.contains("token")) {
            doc.put("grant_types_supported", List.of("authorization_code"));
            doc.put("claims_supported", List.of("iss", "sub", "aud", "exp", "iat"));
        }
        if (delivered.contains("authorization")) {
            doc.put("code_challenge_methods_supported", List.of("S256"));
        }
        return doc;
    }

    /** OI02：匿名 JWKS，仅返回本池可用公钥（PUBLISHED、ACTIVE 未过期、RETIRING 在窗口内）与缓存窗口。 */
    public JwksView jwks(String poolId, String kid, Instant now) {
        requireInput(poolId, "poolId");
        requireOpenPool(poolId);
        if (kid != null && !KID.matcher(kid).matches()) {
            return new JwksView(List.of(), 0, revisionFor(poolId), false);
        }
        List<Map<String, Object>> keys = new ArrayList<>();
        List<String> revisionParts = new ArrayList<>();
        long cache = policy.maxJwksCache().getSeconds();
        boolean kidFound = false;
        try (Connection connection = open();
             PreparedStatement query = connection.prepareStatement(
                     "SELECT * FROM " + table("signing_key") + " WHERE pool_id = ? ORDER BY publish_at, kid")) {
            query.setString(1, poolId);
            try (ResultSet rs = query.executeQuery()) {
                while (rs.next()) {
                    KeyRow row = mapRow(rs);
                    revisionParts.add(row.kid + ":" + row.version + ":" + row.state);
                    if (kid != null && !kid.equals(row.kid)) {
                        continue;
                    }
                    boolean included;
                    Instant boundary = null;
                    if (row.state == KeyState.ACTIVE) {
                        included = row.expiresAt != null && now.isBefore(row.expiresAt);
                        boundary = row.expiresAt;
                    } else if (row.state == KeyState.RETIRING) {
                        included = row.retireAt != null && now.isBefore(row.retireAt);
                        boundary = row.retireAt;
                    } else if (row.state == KeyState.PUBLISHED) {
                        included = true;
                    } else {
                        included = false;
                    }
                    if (!included) {
                        continue;
                    }
                    if (kid != null) {
                        kidFound = true;
                    }
                    keys.add(publicJwk(row));
                    if (boundary != null) {
                        long remaining = Math.max(0, Duration.between(now, boundary).getSeconds());
                        cache = Math.min(cache, remaining);
                    }
                }
            }
        } catch (SQLException error) {
            throw new IllegalStateException("jwks query failed", error);
        }
        if (keys.isEmpty()) {
            cache = 0;
        }
        return new JwksView(List.copyOf(keys), cache, digestOf(String.join("|", revisionParts)), kidFound);
    }

    // ---------- 只读查询 ----------

    public KeyView getKey(String poolId, String kid) {
        return tx(connection -> loadView(connection, poolId, kid));
    }

    public List<String> auditRows(String poolId, String kid) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT action || '|' || actor || '|' || coalesce(before_version::text, '-') || ' to ' "
                            + "|| coalesce(after_version::text, '-') || '|' || detail FROM " + table("signing_key_audit")
                            + " WHERE pool_id = ? AND kid = ? ORDER BY id")) {
                query.setString(1, poolId);
                query.setString(2, kid);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        rows.add(rs.getString(1));
                    }
                }
            }
            return rows;
        });
    }

    public List<String> recoveryRecords(String poolId) {
        return tx(connection -> {
            List<String> rows = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT outcome || '|' || actor || '|' || checked_count || '|' || ok_count || '|' || detail FROM "
                            + table("signing_key_recovery") + " WHERE pool_id = ? ORDER BY created_at, id")) {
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

    public int countRows(String table) {
        if (!Set.of("signing_key", "signing_key_audit", "signing_key_recovery").contains(table)) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "unknown table");
        }
        return tx(connection -> {
            try (PreparedStatement query = connection.prepareStatement("SELECT count(*) FROM " + table(table));
                 ResultSet rs = query.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        });
    }

    // ---------- 内部实现 ----------

    private static final class KeyRow {
        String id;
        String poolId;
        String issuer;
        String kid;
        String alg;
        String keyRef;
        int keyRefVersion;
        String publicKey;
        String publicKeyDigest;
        long version;
        KeyState state;
        Instant publishAt;
        Instant activateAt;
        Instant retireAt;
        Instant expiresAt;
        Instant revokedAt;
    }

    @FunctionalInterface
    private interface Work<T> {
        T apply(Connection connection) throws SQLException;
    }

    private PoolDescriptor requireOpenPool(String poolId) {
        PoolDescriptor pool = directory.find(poolId);
        if (pool == null || !pool.open() || pool.issuer() == null || pool.issuer().isBlank()) {
            throw new KeysException(ErrorCode.POOL_NOT_OPEN, "pool not open");
        }
        return pool;
    }

    private static void requireInput(String value, String name) {
        if (value == null || value.isBlank()) {
            throw new KeysException(ErrorCode.INVALID_INPUT, name + " required");
        }
    }

    private static void requireAction(Caller caller, String poolId, String action) {
        if (caller == null || caller.id() == null || caller.id().isBlank()
                || !poolId.equals(caller.poolId()) || caller.actions() == null
                || !caller.actions().contains(action)) {
            throw new KeysException(ErrorCode.UNAUTHORIZED, "action " + action + " not allowed");
        }
    }

    private static void checkVersion(KeyRow row, long expectedVersion) {
        if (row.version != expectedVersion) {
            throw new KeysException(ErrorCode.VERSION_CONFLICT, "expected version " + expectedVersion);
        }
    }

    private KeyMaterial readMaterial(String keyRef) {
        try {
            KeyMaterial material = port.read(keyRef);
            if (material == null || material.publicKey() == null) {
                throw new KeysException(ErrorCode.KEY_REFERENCE_MISSING, "key reference missing");
            }
            return material;
        } catch (KeysException error) {
            throw error;
        } catch (RuntimeException missing) {
            throw new KeysException(ErrorCode.KEY_REFERENCE_MISSING, "key reference missing");
        }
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
        } catch (KeysException error) {
            rollbackQuietly(connection);
            throw error;
        } catch (SQLException error) {
            rollbackQuietly(connection);
            throw new IllegalStateException("keys tx failed", error);
        } finally {
            closeQuietly(connection);
        }
    }

    private String table(String name) {
        return "\"" + schema + "\"." + name;
    }

    private KeyRow lockKey(Connection connection, String poolId, String kid) throws SQLException {
        if (poolId == null || kid == null) {
            throw new KeysException(ErrorCode.INVALID_INPUT, "poolId and kid required");
        }
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("signing_key") + " WHERE pool_id = ? AND kid = ? FOR UPDATE")) {
            query.setString(1, poolId);
            query.setString(2, kid);
            try (ResultSet rs = query.executeQuery()) {
                if (!rs.next()) {
                    throw new KeysException(ErrorCode.NOT_FOUND, "key not found in pool");
                }
                return mapRow(rs);
            }
        }
    }

    private KeyRow selectKey(Connection connection, String poolId, String kid) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("signing_key") + " WHERE pool_id = ? AND kid = ?")) {
            query.setString(1, poolId);
            query.setString(2, kid);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private KeyRow loadActive(Connection connection, String poolId) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT * FROM " + table("signing_key") + " WHERE pool_id = ? AND state = 'ACTIVE'")) {
            query.setString(1, poolId);
            try (ResultSet rs = query.executeQuery()) {
                return rs.next() ? mapRow(rs) : null;
            }
        }
    }

    private KeyView loadView(Connection connection, String poolId, String kid) throws SQLException {
        KeyRow row = selectKey(connection, poolId, kid);
        if (row == null) {
            throw new KeysException(ErrorCode.NOT_FOUND, "key not found in pool");
        }
        return new KeyView(row.poolId, row.issuer, row.kid, row.alg, row.keyRef, row.keyRefVersion,
                row.publicKeyDigest, row.version, row.state, row.publishAt, row.activateAt, row.retireAt,
                row.expiresAt, row.revokedAt);
    }

    private KeyRow mapRow(ResultSet rs) throws SQLException {
        KeyRow row = new KeyRow();
        row.id = rs.getString("id");
        row.poolId = rs.getString("pool_id");
        row.issuer = rs.getString("issuer");
        row.kid = rs.getString("kid");
        row.alg = rs.getString("alg");
        row.keyRef = rs.getString("key_ref");
        row.keyRefVersion = rs.getInt("key_ref_version");
        row.publicKey = rs.getString("public_key");
        row.publicKeyDigest = rs.getString("public_key_digest");
        row.version = rs.getLong("version");
        row.state = KeyState.valueOf(rs.getString("state"));
        row.publishAt = instant(rs, "publish_at");
        row.activateAt = instant(rs, "activate_at");
        row.retireAt = instant(rs, "retire_at");
        row.expiresAt = instant(rs, "expires_at");
        row.revokedAt = instant(rs, "revoked_at");
        return row;
    }

    private static Instant instant(ResultSet rs, String column) throws SQLException {
        Timestamp value = rs.getTimestamp(column);
        return value == null ? null : value.toInstant();
    }

    private void audit(Connection connection, String poolId, String kid, String action, String actor,
                       Long before, Long after, String detail) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO " + table("signing_key_audit") + " (pool_id, kid, action, actor, before_version, "
                        + "after_version, detail) VALUES (?, ?, ?, ?, ?, ?, ?)")) {
            insert.setString(1, poolId);
            insert.setString(2, kid);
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

    private static Map<String, Object> publicJwk(KeyRow row) {
        try {
            PublicKey key = KeyFactory.getInstance("EC")
                    .generatePublic(new X509EncodedKeySpec(Base64.getDecoder().decode(row.publicKey)));
            if (!(key instanceof ECPublicKey ec)) {
                throw new IllegalStateException("not an EC public key");
            }
            Map<String, Object> jwk = new LinkedHashMap<>();
            jwk.put("kty", "EC");
            jwk.put("crv", "P-256");
            jwk.put("alg", row.alg);
            jwk.put("use", "sig");
            jwk.put("kid", row.kid);
            jwk.put("x", fixed32(ec.getW().getAffineX()));
            jwk.put("y", fixed32(ec.getW().getAffineY()));
            return jwk;
        } catch (Exception error) {
            throw new IllegalStateException("cannot derive public jwk", error);
        }
    }

    private static String fixed32(BigInteger coordinate) {
        byte[] raw = coordinate.toByteArray();
        byte[] out = new byte[32];
        if (raw.length == 33 && raw[0] == 0) {
            System.arraycopy(raw, 1, out, 0, 32);
        } else if (raw.length <= 32) {
            System.arraycopy(raw, 0, out, 32 - raw.length, raw.length);
        } else {
            throw new IllegalArgumentException("coordinate too large");
        }
        return Base64.getUrlEncoder().withoutPadding().encodeToString(out);
    }

    private static String sha256Hex(byte[] data) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        } catch (Exception error) {
            throw new IllegalStateException("sha256 unavailable", error);
        }
    }

    private static String digestOf(String text) {
        return sha256Hex(text.getBytes(StandardCharsets.UTF_8)).substring(0, 16);
    }

    private String revisionFor(String poolId) {
        return tx(connection -> {
            List<String> parts = new ArrayList<>();
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT kid, version, state FROM " + table("signing_key") + " WHERE pool_id = ? ORDER BY kid")) {
                query.setString(1, poolId);
                try (ResultSet rs = query.executeQuery()) {
                    while (rs.next()) {
                        parts.add(rs.getString(1) + ":" + rs.getLong(2) + ":" + rs.getString(3));
                    }
                }
            }
            return digestOf(String.join("|", parts));
        });
    }

    private static List<String> sorted(Set<String> values) {
        List<String> list = new ArrayList<>(values);
        list.sort(String::compareTo);
        return list;
    }

    private static String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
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
