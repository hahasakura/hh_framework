package hh.keys.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.keys.application.Keys.Caller;
import hh.keys.application.Keys.DiscoveryCapabilities;
import hh.keys.application.Keys.ErrorCode;
import hh.keys.application.Keys.JwksView;
import hh.keys.application.Keys.KeyMaterial;
import hh.keys.application.Keys.KeyMaterialPort;
import hh.keys.application.Keys.KeyPolicy;
import hh.keys.application.Keys.KeyView;
import hh.keys.application.Keys.KeysException;
import hh.keys.application.Keys.PoolDescriptor;
import hh.keys.application.Keys.PoolDirectory;
import hh.keys.application.Keys.RecoveryCheck;
import hh.keys.application.Keys.RecoveryReceipt;
import hh.keys.application.Keys.SignedToken;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PublicKey;
import java.security.Signature;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import org.junit.jupiter.api.Test;

/** H04 真实 PostgreSQL 集成测试：签发密钥轮换、紧急停用、恢复校验、发现文档与 JWKS 边界。 */
class KeysIntegrationTest {
    private static final String ROOT = env("HH_H04_ROOT", ".");
    private static final String M_URL = env("HH_H04_MIGRATOR_JDBC_URL", null);
    private static final String M_USER = env("HH_H04_MIGRATOR_USER", null);
    private static final String M_PASS = env("HH_H04_MIGRATOR_PASSWORD", null);
    private static final String R_URL = env("HH_H04_RUNTIME_JDBC_URL", null);
    private static final String R_USER = env("HH_H04_RUNTIME_USER", null);
    private static final String R_PASS = env("HH_H04_RUNTIME_PASSWORD", null);
    private static final Path MIGRATIONS = Path.of(ROOT, "platform/identity/keys/src/main/resources/db/migration/iam");
    private static final String P = "P";
    private static final String Q = "Q";
    private static final String UNOPEN = "U";
    private static final Instant T0 = Instant.parse("2026-12-31T00:00:00Z");
    private static final byte[] PAYLOAD = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ1MSJ9".getBytes(StandardCharsets.UTF_8);
    private static final Caller MGR_P = Caller.of("kmgr-p", P, "key:manage");
    private static final Caller MGR_Q = Caller.of("kmgr-q", Q, "key:manage");
    private static final Caller SIGN_P = Caller.of("signer-p", P, "token:sign");
    private static final Caller SIGN_Q = Caller.of("signer-q", Q, "token:sign");
    private static final Caller REC_P = Caller.of("recover-p", P, "key:recover");
    private static final KeyPolicy POLICY = new KeyPolicy(Duration.ofHours(1), Duration.ofHours(10), Duration.ofSeconds(300));

    private static String env(String name, String fallback) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            if (fallback != null) {
                return fallback;
            }
            throw new IllegalStateException("missing env " + name);
        }
        return value;
    }

    private static Instant at(long minutes) {
        return T0.plus(Duration.ofMinutes(minutes));
    }

    private static Instant at(long minutes, long seconds) {
        return T0.plus(Duration.ofMinutes(minutes)).plusSeconds(seconds);
    }

    /** 受控密钥端口内存桩：模拟密钥保管设施，私钥仅存在桩内，不暴露给 Keys。 */
    static final class InMemoryKeyPort implements KeyMaterialPort {
        private record Entry(KeyPair pair, int refVersion) {
        }

        private final Map<String, Entry> store = new ConcurrentHashMap<>();

        @Override
        public KeyMaterial generate(String keyRef, String alg) {
            try {
                KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
                generator.initialize(new ECGenParameterSpec("secp256r1"));
                store.put(keyRef, new Entry(generator.generateKeyPair(), 1));
                return new KeyMaterial(keyRef, 1, alg, store.get(keyRef).pair().getPublic());
            } catch (Exception error) {
                throw new IllegalStateException("generate failed", error);
            }
        }

        @Override
        public KeyMaterial read(String keyRef) {
            Entry entry = store.get(keyRef);
            if (entry == null) {
                throw new IllegalStateException("key material missing");
            }
            return new KeyMaterial(keyRef, entry.refVersion(), "ES256", entry.pair().getPublic());
        }

        @Override
        public byte[] sign(String keyRef, String alg, byte[] payload) {
            Entry entry = store.get(keyRef);
            if (entry == null) {
                throw new IllegalStateException("key material missing");
            }
            try {
                Signature signer = Signature.getInstance("SHA256withECDSA");
                signer.initSign(entry.pair().getPrivate());
                signer.update(payload);
                return signer.sign();
            } catch (Exception error) {
                throw new IllegalStateException("sign failed", error);
            }
        }

        void lose(String keyRef) {
            store.remove(keyRef);
        }

        void restore(String keyRef, Entry entry) {
            store.put(keyRef, entry);
        }

        Entry snapshot(String keyRef) {
            return store.get(keyRef);
        }
    }

    private static final PoolDirectory DIRECTORY = poolId -> switch (poolId) {
        case P -> new PoolDescriptor(P, "https://idp-p.example.test", true);
        case Q -> new PoolDescriptor(Q, "https://idp-q.example.test/", true);
        case UNOPEN -> new PoolDescriptor(UNOPEN, "https://idp-u.example.test", false);
        default -> null;
    };

    private static Connection migrator() throws Exception {
        Properties props = new Properties();
        props.setProperty("user", M_USER);
        props.setProperty("password", M_PASS);
        return DriverManager.getConnection(M_URL, props);
    }

    private static String newSchema() throws Exception {
        String schema = "h04_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("CREATE SCHEMA " + schema + " AUTHORIZATION " + M_USER);
        }
        return schema;
    }

    private static void dropSchema(String schema) {
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
        } catch (Exception ignored) {
            // 清理失败不掩盖主断言
        }
    }

    private static void migrateGrant(String schema) throws Exception {
        KeyMigrations.migrate(M_URL, M_USER, M_PASS, schema, MIGRATIONS.toString(), null);
        if (!R_USER.matches("^[a-z_][a-z0-9_]*$")) {
            throw new IllegalStateException("unsafe runtime user");
        }
        try (Connection c = migrator(); Statement s = c.createStatement()) {
            s.execute("GRANT USAGE ON SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA " + schema + " TO " + R_USER);
            s.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA " + schema + " TO " + R_USER);
        }
    }

    private static Keys keys(String schema, KeyMaterialPort port, DiscoveryCapabilities caps) {
        return Keys.of(R_URL, R_USER, R_PASS, schema, port, DIRECTORY, caps, POLICY);
    }

    private static KeysException expectError(ErrorCode code, Runnable action) {
        KeysException error = assertThrows(KeysException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static Map<String, Object> jwkByKid(JwksView view, String kid) {
        return view.keys().stream().filter(k -> kid.equals(k.get("kid"))).findFirst().orElse(null);
    }

    @Test
    void ac01TwoReplicasRotationVerifyConsistent() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys replicaA = keys(schema, port, DiscoveryCapabilities.baseline());
            Keys replicaB = keys(schema, port, DiscoveryCapabilities.baseline());
            assertEquals(KeyStateOf.PUBLISHED, replicaA.publish(P, "k1", "ES256", MGR_P, at(0)).state());
            KeyView active1 = replicaA.activate(P, "k1", 1, MGR_P, at(0));
            assertEquals(2, active1.version());
            SignedToken token1 = replicaA.sign(P, PAYLOAD, SIGN_P, at(1));
            assertEquals("k1", token1.kid());
            assertTrue(replicaB.verify(P, PAYLOAD, token1.signature(), "k1", at(2)));
            // 先发布公钥：k2 仅为 PUBLISHED，此时 JWKS 可见，但仍用 k1 签发
            replicaA.publish(P, "k2", "ES256", MGR_P, at(5));
            JwksView beforeCutover = replicaB.jwks(P, null, at(5));
            assertNotNull(jwkByKid(beforeCutover, "k1"));
            assertNotNull(jwkByKid(beforeCutover, "k2"));
            assertEquals("k1", replicaA.sign(P, PAYLOAD, SIGN_P, at(6)).kid());
            // 切签：k2 激活，k1 进入 RETIRING 保留 1 小时验证窗口
            KeyView active2 = replicaB.activate(P, "k2", 1, MGR_P, at(10));
            assertEquals(2, active2.version());
            KeyView retiring = replicaA.getKey(P, "k1");
            assertEquals(KeyStateOf.RETIRING, retiring.state());
            assertEquals(3, retiring.version());
            assertEquals(at(70), retiring.retireAt());
            SignedToken token2 = replicaA.sign(P, PAYLOAD, SIGN_P, at(11));
            assertEquals("k2", token2.kid());
            assertTrue(replicaB.verify(P, PAYLOAD, token2.signature(), "k2", at(12)));
            // 窗口内旧公钥在两副本都可用
            assertTrue(replicaB.verify(P, PAYLOAD, token1.signature(), "k1", at(12)));
            JwksView inWindow = replicaA.jwks(P, null, at(12));
            assertNotNull(jwkByKid(inWindow, "k1"));
            assertNotNull(jwkByKid(inWindow, "k2"));
            // 窗口到期（精确边界）后拒绝，JWKS 同步移除
            assertFalse(replicaA.verify(P, PAYLOAD, token1.signature(), "k1", at(70)));
            assertFalse(replicaB.verify(P, PAYLOAD, token1.signature(), "k1", at(70)));
            assertNull(jwkByKid(replicaA.jwks(P, null, at(70)), "k1"));
            assertTrue(replicaB.verify(P, PAYLOAD, token2.signature(), "k2", at(70)));
            assertEquals("k2", replicaB.sign(P, PAYLOAD, SIGN_P, at(70)).kid());
        } finally {
            dropSchema(schema);
        }
    }

    /** 便于断言状态枚举的别名。 */
    private static final class KeyStateOf {
        static final Keys.KeyState PUBLISHED = Keys.KeyState.PUBLISHED;
        static final Keys.KeyState RETIRING = Keys.KeyState.RETIRING;
    }

    @Test
    void ac01WindowBoundaryAndCrossPoolUnavailable() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "p-k1", "ES256", MGR_P, at(0));
            keys.activate(P, "p-k1", 1, MGR_P, at(0));
            keys.publish(Q, "q-k1", "ES256", MGR_Q, at(0));
            keys.activate(Q, "q-k1", 1, MGR_Q, at(0));
            SignedToken pToken = keys.sign(P, PAYLOAD, SIGN_P, at(1));
            SignedToken qToken = keys.sign(Q, PAYLOAD, SIGN_Q, at(1));
            // 跨池不可用：Q 的池内不包含 P 的 kid，同一 kid 名也因密钥材料不同而验签失败
            assertFalse(keys.verify(Q, PAYLOAD, pToken.signature(), "p-k1", at(1)));
            assertFalse(keys.verify(P, PAYLOAD, qToken.signature(), "q-k1", at(1)));
            // P 池轮换后保留窗口：边界前 1 秒仍可用，边界时刻拒绝
            keys.publish(P, "p-k2", "ES256", MGR_P, at(10));
            keys.activate(P, "p-k2", 1, MGR_P, at(10));
            assertTrue(keys.verify(P, PAYLOAD, pToken.signature(), "p-k1", at(69, 59)));
            assertNotNull(jwkByKid(keys.jwks(P, null, at(69, 59)), "p-k1"));
            assertFalse(keys.verify(P, PAYLOAD, pToken.signature(), "p-k1", at(70)));
            assertNull(jwkByKid(keys.jwks(P, null, at(70)), "p-k1"));
            // Q 池不受 P 池轮换影响
            assertTrue(keys.verify(Q, PAYLOAD, qToken.signature(), "q-k1", at(70)));
            assertEquals(1, keys.jwks(Q, null, at(70)).keys().size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01EmergencyRevokeStopsSigningAndRecoveryWithNewKey() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            keys.activate(P, "k1", 1, MGR_P, at(0));
            SignedToken token = keys.sign(P, PAYLOAD, SIGN_P, at(1));
            KeyView revoked = keys.revoke(P, "k1", 2, "suspected leak", MGR_P, at(5));
            assertEquals(Keys.KeyState.REVOKED, revoked.state());
            assertEquals(3, revoked.version());
            assertEquals(at(5), revoked.revokedAt());
            // 紧急停用同步失效：同一时刻验签拒绝、JWKS 不再返回该 kid
            assertFalse(keys.verify(P, PAYLOAD, token.signature(), "k1", at(5)));
            JwksView afterRevoke = keys.jwks(P, "k1", at(5));
            assertTrue(afterRevoke.keys().isEmpty());
            assertFalse(afterRevoke.kidFound());
            assertEquals(0, afterRevoke.cacheMaxAgeSeconds());
            assertTrue(keys.jwks(P, null, at(5)).keys().isEmpty());
            // 密钥不可用停止签发
            expectError(ErrorCode.KEY_UNAVAILABLE, () -> keys.sign(P, PAYLOAD, SIGN_P, at(6)));
            List<String> audit = keys.auditRows(P, "k1");
            assertEquals(3, audit.size());
            assertEquals("KEY_REVOKED|kmgr-p|2 to 3|from=ACTIVE;reason=suspected leak", audit.get(2));
            // 恢复记录：再次停用已停用键幂等拒绝且不增审计
            expectError(ErrorCode.ALREADY_REVOKED, () -> keys.revoke(P, "k1", 3, "again", MGR_P, at(6)));
            assertEquals(3, keys.auditRows(P, "k1").size());
            // 发布并激活新键后恢复签发
            keys.publish(P, "k2", "ES256", MGR_P, at(6));
            keys.activate(P, "k2", 1, MGR_P, at(6));
            SignedToken fresh = keys.sign(P, PAYLOAD, SIGN_P, at(7));
            assertEquals("k2", fresh.kid());
            assertTrue(keys.verify(P, PAYLOAD, fresh.signature(), "k2", at(7)));
            // 未激活公钥也可紧急撤回，之后不可再激活
            keys.publish(P, "k3", "ES256", MGR_P, at(8));
            assertEquals(Keys.KeyState.REVOKED, keys.revoke(P, "k3", 1, "bad publish", MGR_P, at(8)).state());
            expectError(ErrorCode.INVALID_TRANSITION, () -> keys.retire(P, "k3", 2, MGR_P, at(8)));
            expectError(ErrorCode.INVALID_TRANSITION, () -> keys.activate(P, "k3", 2, MGR_P, at(8)));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac01PublishBeforeCutoverVisibleInJwksWithoutTrust() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            KeyView view = keys.publish(P, "k1", "ES256", MGR_P, at(0));
            assertEquals(Keys.KeyState.PUBLISHED, view.state());
            assertEquals(1, view.version());
            assertNotNull(view.keyRef());
            // 先发布公钥：JWKS 立即可见，但尚未激活不受信任，也不用于签发
            JwksView jwks = keys.jwks(P, "k1", at(1));
            assertTrue(jwks.kidFound());
            assertEquals(1, jwks.keys().size());
            byte[] handMade = port.sign(view.keyRef(), "ES256", PAYLOAD);
            assertFalse(keys.verify(P, PAYLOAD, handMade, "k1", at(1)));
            expectError(ErrorCode.KEY_UNAVAILABLE, () -> keys.sign(P, PAYLOAD, SIGN_P, at(1)));
            keys.activate(P, "k1", 1, MGR_P, at(2));
            assertTrue(keys.verify(P, PAYLOAD, handMade, "k1", at(2)));
            assertEquals("k1", keys.sign(P, PAYLOAD, SIGN_P, at(2)).kid());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02RecoveryValidatesReferenceVersionAndPublicKey() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            KeyView active = keys.activate(P, "k1", 1, MGR_P, at(0));
            RecoveryCheck good = new RecoveryCheck("k1", active.version(), active.publicKeyDigest());
            RecoveryReceipt receipt = keys.recover(P, List.of(good), REC_P, at(1));
            assertEquals("VERIFIED", receipt.outcome());
            assertEquals(1, receipt.checked());
            assertEquals(1, receipt.ok());
            assertEquals(List.of("VERIFIED|recover-p|1|1|all checks passed"), keys.recoveryRecords(P));
            // 快照版本过期：拒绝且不改变密钥状态
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(new RecoveryCheck("k1", 1, active.publicKeyDigest())), REC_P, at(2)));
            assertEquals(active.version(), keys.getKey(P, "k1").version());
            assertEquals(Keys.KeyState.ACTIVE, keys.getKey(P, "k1").state());
            // 公钥摘要不一致：拒绝
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(new RecoveryCheck("k1", active.version(), "00".repeat(32))), REC_P, at(3)));
            // 快照缺失当前 ACTIVE 键或为空：拒绝
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(), REC_P, at(4)));
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(new RecoveryCheck("nope", 1, active.publicKeyDigest())), REC_P, at(5)));
            List<String> records = keys.recoveryRecords(P);
            assertEquals(5, records.size());
            assertTrue(records.get(1).startsWith("FAILED|recover-p|1|0|k1:VERSION_MISMATCH"));
            assertTrue(records.get(2).startsWith("FAILED|recover-p|1|0|k1:PUBLIC_KEY_MISMATCH"));
            assertTrue(records.get(3).contains("MISSING_IN_SNAPSHOT") && records.get(3).contains("EMPTY_SNAPSHOT"));
            assertEquals(1, keys.countRows("signing_key"));
            assertEquals(2, keys.auditRows(P, "k1").size());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02MissingOrExpiredKeyStopsSigningUntilRecovered() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            KeyView active = keys.activate(P, "k1", 1, MGR_P, at(0));
            RecoveryCheck check = new RecoveryCheck("k1", active.version(), active.publicKeyDigest());
            assertTrue(keys.verify(P, PAYLOAD, keys.sign(P, PAYLOAD, SIGN_P, at(1)).signature(), "k1", at(1)));
            // 密钥引用丢失：停止签发，恢复校验失败
            InMemoryKeyPort.Entry entry = port.snapshot(active.keyRef());
            port.lose(active.keyRef());
            expectError(ErrorCode.KEY_REFERENCE_MISSING, () -> keys.sign(P, PAYLOAD, SIGN_P, at(2)));
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(check), REC_P, at(2)));
            assertEquals(Keys.KeyState.ACTIVE, keys.getKey(P, "k1").state());
            assertTrue(keys.recoveryRecords(P).get(0).contains("KEY_REFERENCE_MISSING"));
            // 引用版本被轮换（端口恢复但版本不同）：同样停止签发
            port.restore(active.keyRef(), entry);
            port.store.put(active.keyRef(), new InMemoryKeyPort.Entry(entry.pair(), 2));
            expectError(ErrorCode.KEY_UNAVAILABLE, () -> keys.sign(P, PAYLOAD, SIGN_P, at(3)));
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(check), REC_P, at(3)));
            // 原版本引用恢复后可再次校验并签发
            port.restore(active.keyRef(), entry);
            assertEquals("VERIFIED", keys.recover(P, List.of(check), REC_P, at(4)).outcome());
            assertEquals("k1", keys.sign(P, PAYLOAD, SIGN_P, at(4)).kid());
            // 证书过期（ACTIVE 超过生命周期）：停止签发且恢复校验失败
            Instant afterExpiry = at(0).plus(POLICY.activeLifetime()).plusSeconds(1);
            expectError(ErrorCode.KEY_EXPIRED, () -> keys.sign(P, PAYLOAD, SIGN_P, afterExpiry));
            expectError(ErrorCode.RECOVERY_FAILED, () -> keys.recover(P, List.of(check), REC_P, afterExpiry));
            // 发布并激活新键后恢复签发
            keys.publish(P, "k2", "ES256", MGR_P, afterExpiry);
            keys.activate(P, "k2", 1, MGR_P, afterExpiry);
            SignedToken fresh = keys.sign(P, PAYLOAD, SIGN_P, afterExpiry);
            assertEquals("k2", fresh.kid());
            assertTrue(keys.verify(P, PAYLOAD, fresh.signature(), "k2", afterExpiry));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02RuntimeIdentityCannotManageKeysOrSign() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            keys.activate(P, "k1", 1, MGR_P, at(0));
            int auditsBefore = keys.countRows("signing_key_audit");
            // 运行身份（仅 token:sign）不能管理密钥
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.publish(P, "kx", "ES256", SIGN_P, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.activate(P, "k1", 2, SIGN_P, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.retire(P, "k1", 2, SIGN_P, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.revoke(P, "k1", 2, "x", SIGN_P, at(1)));
            // 管理身份（仅 key:manage）不能签发、不能恢复、不能验签越权
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.sign(P, PAYLOAD, MGR_P, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.recover(P, List.of(), MGR_P, at(1)));
            // 跨池调用同样被拒绝
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.publish(P, "ky", "ES256", MGR_Q, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.activate(P, "k1", 2, MGR_Q, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.sign(P, PAYLOAD, SIGN_Q, at(1)));
            expectError(ErrorCode.UNAUTHORIZED, () -> keys.recover(P, List.of(), Caller.of("rq", Q, "key:recover"), at(1)));
            // 拒绝不产生未授权状态变化
            KeyView current = keys.getKey(P, "k1");
            assertEquals(Keys.KeyState.ACTIVE, current.state());
            assertEquals(2, current.version());
            assertEquals(1, keys.countRows("signing_key"));
            assertEquals(auditsBefore, keys.countRows("signing_key_audit"));
            assertEquals(0, keys.countRows("signing_key_recovery"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac02VersionConflictAndUnauthorizedZeroWrite() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            expectError(ErrorCode.VERSION_CONFLICT, () -> keys.activate(P, "k1", 2, MGR_P, at(1)));
            assertEquals(Keys.KeyState.PUBLISHED, keys.getKey(P, "k1").state());
            assertEquals(1, keys.auditRows(P, "k1").size());
            keys.activate(P, "k1", 1, MGR_P, at(1));
            expectError(ErrorCode.VERSION_CONFLICT, () -> keys.retire(P, "k1", 1, MGR_P, at(2)));
            expectError(ErrorCode.VERSION_CONFLICT, () -> keys.revoke(P, "k1", 1, "stale", MGR_P, at(2)));
            expectError(ErrorCode.INVALID_TRANSITION, () -> keys.activate(P, "k1", 2, MGR_P, at(2)));
            expectError(ErrorCode.INVALID_TRANSITION, () -> keys.retire(P, "k1", 2, MGR_P, at(2)));
            expectError(ErrorCode.KID_CONFLICT, () -> keys.publish(P, "k1", "ES256", MGR_P, at(3)));
            expectError(ErrorCode.ALG_UNSUPPORTED, () -> keys.publish(P, "k2", "HS256", MGR_P, at(3)));
            expectError(ErrorCode.INVALID_INPUT, () -> keys.publish(P, "bad kid!", "ES256", MGR_P, at(3)));
            assertEquals(1, keys.countRows("signing_key"));
            List<String> audit = keys.auditRows(P, "k1");
            assertEquals(2, audit.size());
            assertEquals("KEY_PUBLISHED|kmgr-p|- to 1|alg=ES256", audit.get(0));
            assertTrue(audit.get(1).startsWith("KEY_ACTIVATED|kmgr-p|1 to 2|expiresAt=2026-12-31T10:01:00Z"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03DiscoveryOnlyAdvertisesDeliveredCapabilities() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys baseline = keys(schema, port, DiscoveryCapabilities.baseline());
            Map<String, Object> doc = baseline.discovery(P);
            assertEquals(Set.of("issuer", "jwks_uri", "response_types_supported", "subject_types_supported",
                    "id_token_signing_alg_values_supported", "scopes_supported"), doc.keySet());
            assertEquals("https://idp-p.example.test", doc.get("issuer"));
            assertEquals("https://idp-p.example.test/oauth2/jwks", doc.get("jwks_uri"));
            assertEquals(List.of("ES256"), doc.get("id_token_signing_alg_values_supported"));
            assertEquals(List.of("openid"), doc.get("scopes_supported"));
            for (String undeclared : List.of("authorization_endpoint", "token_endpoint", "userinfo_endpoint",
                    "revocation_endpoint", "end_session_endpoint", "grant_types_supported",
                    "code_challenge_methods_supported", "claims_supported")) {
                assertFalse(doc.containsKey(undeclared), undeclared);
            }
            // 扩展已交付能力后仅新增对应声明，未交付端点仍不出现
            Keys extended = keys(schema, port, new DiscoveryCapabilities(
                    Set.of("authorization", "token", "userinfo"), Set.of("openid", "profile"), Set.of("ES256")));
            Map<String, Object> full = extended.discovery(Q);
            assertEquals("https://idp-q.example.test/", full.get("issuer"));
            assertEquals("https://idp-q.example.test/oauth2/authorize", full.get("authorization_endpoint"));
            assertEquals("https://idp-q.example.test/oauth2/token", full.get("token_endpoint"));
            assertEquals("https://idp-q.example.test/oauth2/userinfo", full.get("userinfo_endpoint"));
            assertEquals("https://idp-q.example.test/oauth2/jwks", full.get("jwks_uri"));
            assertEquals(List.of("authorization_code"), full.get("grant_types_supported"));
            assertEquals(List.of("S256"), full.get("code_challenge_methods_supported"));
            assertEquals(List.of("openid", "profile"), full.get("scopes_supported"));
            assertFalse(full.containsKey("revocation_endpoint"));
            assertFalse(full.containsKey("end_session_endpoint"));
            // 未开放池与未知池拒绝
            expectError(ErrorCode.POOL_NOT_OPEN, () -> baseline.discovery(UNOPEN));
            expectError(ErrorCode.POOL_NOT_OPEN, () -> baseline.discovery("ZZ"));
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03JwksContainsOnlyPublicFieldsNoPrivateMaterial() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            KeyView active = keys.activate(P, "k1", 1, MGR_P, at(0));
            keys.publish(P, "k2", "ES256", MGR_P, at(1));
            keys.publish(Q, "q1", "ES256", MGR_Q, at(0));
            keys.activate(Q, "q1", 1, MGR_Q, at(0));
            JwksView view = keys.jwks(P, null, at(2));
            assertEquals(2, view.keys().size());
            assertEquals(Set.of("k1", "k2"), Set.of(view.keys().get(0).get("kid"), view.keys().get(1).get("kid")));
            for (Map<String, Object> jwk : view.keys()) {
                assertEquals(Set.of("kty", "crv", "alg", "use", "kid", "x", "y"), jwk.keySet());
                assertEquals("EC", jwk.get("kty"));
                assertEquals("P-256", jwk.get("crv"));
                assertEquals("ES256", jwk.get("alg"));
                assertEquals("sig", jwk.get("use"));
                assertEquals(43, ((String) jwk.get("x")).length());
                assertEquals(43, ((String) jwk.get("y")).length());
            }
            // x/y 与受控端口导出的公钥坐标一致
            ECPublicKey ec = (ECPublicKey) port.read(active.keyRef()).publicKey();
            Map<String, Object> k1 = jwkByKid(view, "k1");
            assertEquals(b64url32(ec.getW().getAffineX()), k1.get("x"));
            assertEquals(b64url32(ec.getW().getAffineY()), k1.get("y"));
            // 序列化结果不含私钥字段或 PEM 私钥标记
            StringBuilder json = new StringBuilder();
            for (Map<String, Object> jwk : view.keys()) {
                json.append(jwk);
                assertFalse(jwk.containsKey("d"));
                assertFalse(jwk.containsKey("p"));
                assertFalse(jwk.containsKey("k"));
                assertFalse(jwk.containsKey("privateKey"));
            }
            String text = json.toString();
            assertFalse(text.contains("\"d\""));
            assertFalse(text.toUpperCase().contains("PRIVATE"));
            assertFalse(text.contains("BEGIN"));
            // 跨池公钥不出现
            assertNull(jwkByKid(view, "q1"));
            assertNull(jwkByKid(keys.jwks(Q, null, at(2)), "k1"));
            // 数据库只保存公钥：可解码为 EC 公钥且无私有材料
            List<String> stored = new ArrayList<>();
            Properties props = new Properties();
            props.setProperty("user", R_USER);
            props.setProperty("password", R_PASS);
            try (Connection c = DriverManager.getConnection(R_URL, props);
                 PreparedStatement q = c.prepareStatement("SELECT public_key FROM \"" + schema + "\".signing_key");
                 ResultSet rs = q.executeQuery()) {
                while (rs.next()) {
                    stored.add(rs.getString(1));
                }
            }
            assertEquals(3, stored.size());
            for (String spki : stored) {
                assertFalse(spki.toUpperCase().contains("PRIVATE"));
                PublicKey pub = KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(Base64.getDecoder().decode(spki)));
                assertTrue(pub instanceof ECPublicKey);
            }
            // 退役与停用后从 JWKS 移除
            keys.retire(P, "k2", 1, MGR_P, at(3));
            keys.revoke(P, "k1", 2, "leak", MGR_P, at(3));
            assertTrue(keys.jwks(P, null, at(3)).keys().isEmpty());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03UnknownKidNoFallbackToOtherPool() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "kp", "ES256", MGR_P, at(0));
            keys.activate(P, "kp", 1, MGR_P, at(0));
            keys.publish(Q, "kq", "ES256", MGR_Q, at(0));
            keys.activate(Q, "kq", 1, MGR_Q, at(0));
            String revisionQ = keys.jwks(Q, null, at(1)).revision();
            // 用其他池的 kid 或未知/非法 kid 查询：空集、kidFound=false、缓存窗口 0，绝不回退到其他池
            for (String unknown : List.of("kq", "missing", "bad kid!")) {
                JwksView view = keys.jwks(P, unknown, at(1));
                assertTrue(view.keys().isEmpty(), unknown);
                assertFalse(view.kidFound(), unknown);
                assertEquals(0, view.cacheMaxAgeSeconds(), unknown);
            }
            JwksView cross = keys.jwks(Q, "kp", at(1));
            assertTrue(cross.keys().isEmpty());
            assertFalse(cross.kidFound());
            // 查询不会改变池密钥集修订
            assertEquals(revisionQ, keys.jwks(Q, "kp", at(1)).revision());
            assertEquals(revisionQ, keys.jwks(Q, null, at(2)).revision());
            // 跨池验签拒绝，即使携带其他池的合法 kid 与签名
            SignedToken pToken = keys.sign(P, PAYLOAD, SIGN_P, at(1));
            assertTrue(keys.verify(P, PAYLOAD, pToken.signature(), "kp", at(1)));
            assertFalse(keys.verify(Q, PAYLOAD, pToken.signature(), "kp", at(1)));
            assertFalse(keys.verify(P, PAYLOAD, pToken.signature(), "kq", at(1)));
            // 跨池管理同样拒绝（键不在该池即 NOT_FOUND）
            expectError(ErrorCode.NOT_FOUND, () -> keys.revoke(Q, "kp", 2, "x", MGR_Q, at(1)));
            assertFalse(keys.jwks(P, "kp", at(2)).keys().isEmpty());
        } finally {
            dropSchema(schema);
        }
    }

    @Test
    void ac03JwksCacheWindowAndImmediateRevocationInvalidation() throws Exception {
        String schema = newSchema();
        try {
            migrateGrant(schema);
            InMemoryKeyPort port = new InMemoryKeyPort();
            Keys keys = keys(schema, port, DiscoveryCapabilities.baseline());
            keys.publish(P, "k1", "ES256", MGR_P, at(0));
            keys.activate(P, "k1", 1, MGR_P, at(0));
            keys.publish(P, "k2", "ES256", MGR_P, at(5));
            // 无临近边界：缓存窗口取策略上限 300 秒
            assertEquals(300, keys.jwks(P, null, at(1)).cacheMaxAgeSeconds());
            keys.activate(P, "k2", 1, MGR_P, at(10));
            // k1 RETIRING 至 at(70)：缓存窗口随验证窗口收紧
            assertEquals(60, keys.jwks(P, null, at(69)).cacheMaxAgeSeconds());
            assertEquals(30, keys.jwks(P, null, at(69, 30)).cacheMaxAgeSeconds());
            JwksView afterBoundary = keys.jwks(P, null, at(70));
            assertEquals(1, afterBoundary.keys().size());
            assertEquals("k2", afterBoundary.keys().get(0).get("kid"));
            assertEquals(300, afterBoundary.cacheMaxAgeSeconds());
            // 紧急停用：同一时刻立即失效，kid 查询空集缓存 0，密钥集修订变化
            String beforeRevoke = keys.jwks(P, null, at(10, 30)).revision();
            assertNotNull(jwkByKid(keys.jwks(P, "k2", at(10, 30)), "k2"));
            keys.revoke(P, "k2", 2, "emergency", MGR_P, at(11));
            JwksView revokedKid = keys.jwks(P, "k2", at(11));
            assertTrue(revokedKid.keys().isEmpty());
            assertFalse(revokedKid.kidFound());
            assertEquals(0, revokedKid.cacheMaxAgeSeconds());
            assertNotEquals(beforeRevoke, revokedKid.revision());
            // 仅剩 k1（RETIRING 仍在窗口内，剩余 59 分钟超过上限），缓存窗口取策略上限 300 秒
            assertEquals(300, keys.jwks(P, null, at(11)).cacheMaxAgeSeconds());
            keys.revoke(P, "k1", 3, "emergency", MGR_P, at(12));
            JwksView empty = keys.jwks(P, null, at(12));
            assertTrue(empty.keys().isEmpty());
            assertEquals(0, empty.cacheMaxAgeSeconds());
            // 新键发布并激活后恢复非空与正常缓存窗口
            keys.publish(P, "k3", "ES256", MGR_P, at(13));
            keys.activate(P, "k3", 1, MGR_P, at(13));
            JwksView fresh = keys.jwks(P, null, at(13));
            assertEquals(1, fresh.keys().size());
            assertEquals("k3", fresh.keys().get(0).get("kid"));
            assertEquals(300, fresh.cacheMaxAgeSeconds());
            assertNotEquals(empty.revision(), fresh.revision());
        } finally {
            dropSchema(schema);
        }
    }

    private static String b64url32(BigInteger value) {
        byte[] raw = value.toByteArray();
        byte[] out = new byte[32];
        if (raw.length == 33 && raw[0] == 0) {
            System.arraycopy(raw, 1, out, 0, 32);
        } else {
            System.arraycopy(raw, 0, out, 32 - raw.length, raw.length);
        }
        return Base64.getUrlEncoder().withoutPadding().encodeToString(out);
    }
}
