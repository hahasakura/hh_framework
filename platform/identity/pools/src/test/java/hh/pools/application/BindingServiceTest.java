package hh.pools.application;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.pools.application.BindingService.Account;
import hh.pools.application.BindingService.BindingView;
import hh.pools.application.BindingService.CacheEntry;
import hh.pools.application.BindingService.Mode;
import hh.pools.application.BindingService.PoolSession;
import hh.pools.application.BindingService.ProviderPort;
import hh.pools.application.BindingService.SyncCommand;
import hh.pools.application.BindingService.WriteOutcome;
import hh.pools.application.BindingService.WriteRequest;
import hh.pools.application.BindingService.WriteResult;
import hh.pools.domain.PoolBinding.ErrorCode;
import hh.pools.domain.PoolBinding.PoolBindingException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.junit.jupiter.api.Test;

/** P15 应用与用户池多对多绑定测试：P/Q 同手机号隔离、共享池复用与切池不继承、读回对账、撤销本地先行、漂移、回执丢失与签发方校验。 */
class BindingServiceTest {
    private static final Instant NOW = Instant.parse("2026-12-31T00:00:00Z");
    private static final String ACTOR = "admin";
    private static final String PHONE = "13800000001";

    /** 测试签发模块桩：维护现场配置、幂等键集合与一次性故障注入。 */
    static final class ProviderStub implements ProviderPort {
        final Map<String, Set<String>> configured = new LinkedHashMap<>();
        final Set<String> appliedKeys = new HashSet<>();
        int writeCalls;
        int registrationCount;
        WriteOutcome nextOutcome = WriteOutcome.CONFIRMED;
        Set<String> overrideNextRead;
        Set<String> overrideAfterWrite;
        boolean readUnavailable;

        @Override
        public List<String> read(String appId, String env, String clientId) {
            if (readUnavailable) {
                throw new IllegalStateException("provider unreachable");
            }
            if (overrideNextRead != null) {
                Set<String> value = overrideNextRead;
                overrideNextRead = null;
                return new ArrayList<>(new TreeSet<>(value));
            }
            return new ArrayList<>(new TreeSet<>(configured.getOrDefault(key(appId, env, clientId), Set.of())));
        }

        @Override
        public WriteResult write(WriteRequest request) {
            writeCalls++;
            String k = key(request.appId(), request.env(), request.clientId());
            WriteOutcome outcome = nextOutcome;
            nextOutcome = WriteOutcome.CONFIRMED;
            if (appliedKeys.contains(request.idempotencyKey())) {
                // 稳定幂等键重放：不重复注册客户端、不重复写入
                return new WriteResult(WriteOutcome.CONFIRMED);
            }
            if (outcome == WriteOutcome.UNAVAILABLE || outcome == WriteOutcome.REJECTED) {
                return new WriteResult(outcome);
            }
            appliedKeys.add(request.idempotencyKey());
            if (!configured.containsKey(k)) {
                registrationCount++;
            }
            configured.put(k, new TreeSet<>(request.desiredPools()));
            if (overrideAfterWrite != null) {
                overrideNextRead = overrideAfterWrite;
                overrideAfterWrite = null;
            }
            return new WriteResult(outcome);
        }

        void externalDrift(String appId, String env, String clientId, Set<String> pools) {
            configured.put(key(appId, env, clientId), new TreeSet<>(pools));
        }

        Set<String> observed(String appId, String env, String clientId) {
            return configured.getOrDefault(key(appId, env, clientId), Set.of());
        }

        private static String key(String appId, String env, String clientId) {
            return appId + "|" + env + "|" + clientId;
        }
    }

    private static ProviderStub provider;
    private static BindingService service;

    private static BindingService fresh() {
        provider = new ProviderStub();
        service = new BindingService(a -> ACTOR.equals(a), provider);
        return service;
    }

    static String hash(String text) {
        try {
            return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static PoolBindingException expect(ErrorCode code, Runnable action) {
        PoolBindingException error = assertThrows(PoolBindingException.class, action::run);
        assertEquals(code, error.errorCode(), error.getMessage());
        return error;
    }

    private static SyncCommand sync(String appId, String clientId, Set<String> productPools, Set<String> clientPools,
                                    Mode mode, int expectedVersion, String idemKey, String requestId) {
        return new SyncCommand(ACTOR, appId, "test", clientId, productPools, clientPools, mode, expectedVersion, idemKey,
                requestId, NOW);
    }

    private static BindingView apply(String appId, String clientId, Set<String> productPools, Set<String> clientPools,
                                     int expectedVersion, String idemKey) {
        return service.sync(sync(appId, clientId, productPools, clientPools, Mode.APPLY, expectedVersion, idemKey, "req-" + idemKey));
    }

    private static Instant sec(long value) {
        return NOW.plusSeconds(value);
    }

    // ---------- AC01 / V3-A01 ----------

    @Test
    void ac01TwoPoolsSamePhoneDistinctSubjectsAndSharedPoolReuseVsPoolSwitchIsolation() {
        BindingService s = fresh();
        // 同手机号在 P/Q 产生两个独立主体
        Account pAlice = s.registerAccount("P", PHONE, "Alice P");
        Account qAlice = s.registerAccount("Q", PHONE, "Alice Q");
        assertNotEquals(pAlice.subjectId(), qAlice.subjectId());
        assertEquals("P", pAlice.poolId());
        assertEquals("Q", qAlice.poolId());
        assertEquals(pAlice.subjectId(), s.registerAccount("P", PHONE, "Alice P").subjectId());
        assertEquals(pAlice.subjectId(), s.accountByPhone("P", PHONE).subjectId());
        assertEquals(qAlice.subjectId(), s.accountByPhone("Q", PHONE).subjectId());
        // T1/T2 同名部门分属两池，成员与角色隔离
        s.registerTenant("P", "T1", "研发部");
        s.registerTenant("Q", "T2", "研发部");
        assertEquals("研发部", s.tenantName("P", "T1"));
        assertEquals("研发部", s.tenantName("Q", "T2"));
        s.addMember("P", "T1", pAlice.subjectId(), "member");
        s.addMember("Q", "T2", qAlice.subjectId(), "admin");
        // A 仅 P；B 的产品池 {P,Q}，客户端 c1 仅 P、客户端 c2 选 P+Q
        BindingView a = apply("A", "c1", Set.of("P"), Set.of("P"), 0, "a-c1");
        assertEquals("ENABLED", a.status());
        assertEquals(1, a.version());
        assertEquals(Set.of("P"), a.desired());
        assertEquals(Set.of("P"), a.observed());
        assertEquals(Set.of("P"), a.added());
        assertTrue(a.removed().isEmpty());
        BindingView b = apply("B", "c1", Set.of("P", "Q"), Set.of("P"), 0, "b-c1");
        assertEquals(Set.of("P"), b.desired());
        BindingView b2 = apply("B", "c2", Set.of("P", "Q"), Set.of("P", "Q"), 0, "b-c2");
        assertEquals(Set.of("P", "Q"), b2.desired());
        assertEquals(Set.of("P", "Q"), b2.added());
        assertEquals(List.of("P"), s.pools(ACTOR, "A"));
        assertEquals(List.of("P", "Q"), s.pools(ACTOR, "B"));
        // A 与 B 共池 P：同一主体可复用 P 的认证与会话
        assertEquals(pAlice.subjectId(), s.resolveLogin("A", "test", "c1", "P", PHONE).subjectId());
        assertEquals(pAlice.subjectId(), s.resolveLogin("B", "test", "c1", "P", PHONE).subjectId());
        PoolSession pSession = s.login("P", PHONE, "B", "test", "c1");
        assertEquals(pAlice.subjectId(), pSession.subjectId());
        assertEquals(pAlice.subjectId(), s.reuseSession("A", "test", "c1", pSession.sessionId()));
        assertEquals(pAlice.subjectId(), s.reuseSession("B", "test", "c1", pSession.sessionId()));
        // B 选 Q：独立主体、独立会话，不继承 P 的成员、角色、租户与数据范围
        Account qViaB = s.resolveLogin("B", "test", "c2", "Q", PHONE);
        assertEquals(qAlice.subjectId(), qViaB.subjectId());
        assertNotEquals(pAlice.subjectId(), qViaB.subjectId());
        PoolSession qSession = s.login("Q", PHONE, "B", "test", "c2");
        assertEquals(qAlice.subjectId(), s.reuseSession("B", "test", "c2", qSession.sessionId()));
        // P 的会话不能用于 Q：A 未绑定 Q，B 的 c2 绑定了 Q 但会话属于 P → 需在 Q 重新认证（会话主体仍 qAlice）
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.reuseSession("A", "test", "c1", qSession.sessionId()));
        expect(ErrorCode.SESSION_POOL_MISMATCH, () -> s.requireSessionPool("B", "test", "c2", null));
        assertNotEquals(pSession.subjectId(), qSession.subjectId());
        // 不继承成员与角色：P 的成员集合不含 qAlice，Q 的成员集合不含 pAlice；角色与租户按池读取
        assertTrue(s.membersOf("P").contains(pAlice.subjectId()));
        assertFalse(s.membersOf("P").contains(qAlice.subjectId()));
        assertTrue(s.membersOf("Q").contains(qAlice.subjectId()));
        assertFalse(s.membersOf("Q").contains(pAlice.subjectId()));
        assertEquals("T1", s.tenantOf("P", pAlice.subjectId()));
        assertEquals("member", s.roleOf("P", pAlice.subjectId()));
        assertEquals("T2", s.tenantOf("Q", qAlice.subjectId()));
        assertEquals("admin", s.roleOf("Q", qAlice.subjectId()));
        assertNull(s.tenantOf("Q", pAlice.subjectId()));
        assertNull(s.tenantOf("P", qAlice.subjectId()));
        // 在两个池的名字相同但成员/角色不同：B 在 Q 上访问 P 主体被拒绝（猜测/越池主体）
        expect(ErrorCode.MEMBER_NOT_FOUND, () -> s.resolveMember("B", "test", "c2", "Q", pAlice.subjectId()));
        assertEquals(pAlice.subjectId(), s.resolveMember("A", "test", "c1", "P", pAlice.subjectId()).subjectId());
    }

    // ---------- AC02 ----------

    @Test
    void ac02AppARequestingPoolQDisabledBindingGuessedMemberAndStaleCacheRejected() {
        BindingService s = fresh();
        apply("A", "c1", Set.of("P"), Set.of("P"), 0, "a-c1");
        Account pAlice = s.registerAccount("P", PHONE, "Alice P");
        Account qAlice = s.registerAccount("Q", PHONE, "Alice Q");
        int writes = provider.writeCalls;
        // A 指定 Q：客户端池越出 A 的产品池 → 先算子集直接拒绝且零写入
        expect(ErrorCode.CLIENT_POOL_NOT_SUBSET, () -> s.sync(sync("A", "c1", Set.of("P"), Set.of("P", "Q"),
                Mode.APPLY, 1, "a-grow-q", "req-grow-q")));
        assertEquals(writes, provider.writeCalls);
        assertEquals(1, s.getBinding(ACTOR, "A", "test", "c1", "req-get", sec(1)).version());
        // A 绕过同步直接指定 Q 访问：未绑定池拒绝
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.resolveLogin("A", "test", "c1", "Q", PHONE));
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.resolveMember("A", "test", "c1", "Q", qAlice.subjectId()));
        // 猜测其他成员标识：不存在的 sub、其他池的主体均拒绝
        expect(ErrorCode.MEMBER_NOT_FOUND, () -> s.resolveMember("A", "test", "c1", "P", "sub-000000000000"));
        expect(ErrorCode.MEMBER_NOT_FOUND, () -> s.resolveMember("A", "test", "c1", "P", qAlice.subjectId()));
        // 陈旧缓存：绑定版本推进后旧缓存条目拒绝
        CacheEntry stale = new CacheEntry("A", "test", "c1", "P", pAlice.subjectId(), 1);
        assertTrue(s.cachedAccessAllowed(stale));
        BindingView refreshed = apply("A", "c1", Set.of("P"), Set.of("P"), 1, "a-refresh");
        assertEquals(2, refreshed.version());
        expect(ErrorCode.STALE_CACHE, () -> s.cachedAccessAllowed(stale));
        assertTrue(s.cachedAccessAllowed(new CacheEntry("A", "test", "c1", "P", pAlice.subjectId(), 2)));
        // 已禁用绑定：访问、缓存与再次同步全部拒绝
        BindingView disabled = s.disable(ACTOR, "A", "test", "c1", 2, sec(2));
        assertEquals("DISABLED", disabled.status());
        assertEquals(3, disabled.version());
        assertTrue(disabled.providerConfirmed());
        expect(ErrorCode.BINDING_DISABLED, () -> s.resolveLogin("A", "test", "c1", "P", PHONE));
        expect(ErrorCode.BINDING_DISABLED, () -> s.cachedAccessAllowed(new CacheEntry("A", "test", "c1", "P", pAlice.subjectId(), 3)));
        expect(ErrorCode.BINDING_DISABLED, () -> apply("A", "c1", Set.of("P"), Set.of("P"), 3, "a-after-disable"));
        expect(ErrorCode.BINDING_DISABLED, () -> s.reuseSession("A", "test", "c1", s.login("P", PHONE, "A", "test", "c1").sessionId()));
        // 无权管理：同步/查询/撤销均拒绝
        expect(ErrorCode.UNAUTHORIZED, () -> s.sync(new SyncCommand("intruder", "A", "test", "c1", Set.of("P"), Set.of("P"),
                Mode.APPLY, 3, "intrude", "req-u", NOW)));
        expect(ErrorCode.UNAUTHORIZED, () -> s.pools("intruder", "A"));
    }

    @Test
    void ac02RevokingOneBindingKeepsOtherBindingAccountsAndPools() {
        BindingService s = fresh();
        apply("A", "c1", Set.of("P"), Set.of("P"), 0, "a-c1");
        apply("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), 0, "b-c1");
        Account pAlice = s.registerAccount("P", PHONE, "Alice P");
        Account qAlice = s.registerAccount("Q", PHONE, "Alice Q");
        s.addMember("P", "T1", pAlice.subjectId(), "member");
        s.addMember("Q", "T2", qAlice.subjectId(), "admin");
        // 撤销 A 的绑定：不误删池内账号、不影响 B 的绑定与成员
        s.revokeBinding(ACTOR, "A", "test", "c1", 1, sec(1));
        expect(ErrorCode.BINDING_NOT_FOUND, () -> s.getBinding(ACTOR, "A", "test", "c1", "req-a", sec(2)));
        assertEquals(pAlice.subjectId(), s.accountByPhone("P", PHONE).subjectId());
        assertEquals(qAlice.subjectId(), s.accountByPhone("Q", PHONE).subjectId());
        assertEquals("T1", s.tenantOf("P", pAlice.subjectId()));
        assertEquals(qAlice.subjectId(), s.resolveLogin("B", "test", "c1", "Q", PHONE).subjectId());
        assertEquals(pAlice.subjectId(), s.resolveLogin("B", "test", "c1", "P", PHONE).subjectId());
        // 撤销 B 的绑定：池内两账号仍保留，未被联动删除
        s.revokeBinding(ACTOR, "B", "test", "c1", 1, sec(3));
        expect(ErrorCode.BINDING_NOT_FOUND, () -> s.resolveLogin("B", "test", "c1", "P", PHONE));
        assertEquals(pAlice.subjectId(), s.accountByPhone("P", PHONE).subjectId());
        assertEquals(qAlice.subjectId(), s.accountByPhone("Q", PHONE).subjectId());
        assertEquals(List.of(pAlice.subjectId()), s.membersOf("P"));
        assertEquals(List.of(qAlice.subjectId()), s.membersOf("Q"));
        // 版本不匹配的撤销被拒绝且不改变绑定
        apply("A", "c1", Set.of("P"), Set.of("P"), 0, "a-again");
        expect(ErrorCode.VERSION_CONFLICT, () -> s.revokeBinding(ACTOR, "A", "test", "c1", 9, sec(4)));
        assertEquals(1, s.getBinding(ACTOR, "A", "test", "c1", "req-a2", sec(5)).version());
    }

    // ---------- AC03 / V3-A08 ----------

    @Test
    void ac03ProviderLostReceiptRetryNoDuplicateClientAndUnavailableOrRejectedNoLooseConfig() {
        BindingService s = fresh();
        // 初始绑定 B/c1：产品池 {P,Q}，客户端仅 P
        BindingView first = apply("B", "c1", Set.of("P", "Q"), Set.of("P"), 0, "b-init");
        assertEquals(1, first.version());
        int baseWrites = provider.writeCalls;
        assertEquals(1, provider.registrationCount);
        // 写入成功但回执丢失：签发模块实际已应用 {P,Q}；读回确认后不重复写入、不重复注册客户端
        provider.nextOutcome = WriteOutcome.LOST_RECEIPT;
        BindingView lost = s.sync(sync("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), Mode.APPLY, 1, "b-grow-lost", "req-lost"));
        assertEquals("ENABLED", lost.status());
        assertEquals(2, lost.version());
        assertEquals(Set.of("P", "Q"), lost.desired());
        assertEquals(Set.of("P", "Q"), lost.observed());
        assertEquals(Set.of("Q"), lost.added());
        assertTrue(lost.providerConfirmed());
        assertEquals(baseWrites + 1, provider.writeCalls);
        assertEquals(1, provider.registrationCount, "回执丢失重试不重复注册客户端");
        assertEquals(Set.of("P", "Q"), provider.observed("B", "test", "c1"));
        // 同幂等键重放（即使携带旧 expectedVersion）返回原回执，不再写签发模块
        BindingView replay = s.sync(sync("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), Mode.APPLY, 1, "b-grow-lost", "req-replay"));
        assertEquals(lost.version(), replay.version());
        assertEquals(lost.desired(), replay.desired());
        assertEquals(lost.requestId(), replay.requestId());
        assertEquals(baseWrites + 1, provider.writeCalls);
        assertEquals(1, provider.registrationCount);
        // 签发模块不可用：零本地增量、零新配置
        provider.nextOutcome = WriteOutcome.UNAVAILABLE;
        expect(ErrorCode.PROVIDER_UNAVAILABLE, () -> apply("C", "c1", Set.of("P"), Set.of("P"), 0, "c-init"));
        expect(ErrorCode.BINDING_NOT_FOUND, () -> s.getBinding(ACTOR, "C", "test", "c1", "req-c", sec(1)));
        assertTrue(provider.observed("C", "test", "c1").isEmpty());
        assertEquals(baseWrites + 2, provider.writeCalls);
        assertEquals(1, provider.registrationCount);
        // 签发模块拒绝：零本地增量、零新配置
        provider.nextOutcome = WriteOutcome.REJECTED;
        expect(ErrorCode.PROVIDER_REJECTED, () -> apply("C", "c1", Set.of("P"), Set.of("P"), 0, "c-reject"));
        expect(ErrorCode.BINDING_NOT_FOUND, () -> s.getBinding(ACTOR, "C", "test", "c1", "req-c2", sec(2)));
        assertTrue(provider.observed("C", "test", "c1").isEmpty());
        assertEquals(baseWrites + 3, provider.writeCalls);
        // 失联读回：对外查询明确报不可用，不返回臆测数据
        provider.readUnavailable = true;
        expect(ErrorCode.PROVIDER_UNAVAILABLE, () -> s.getBinding(ACTOR, "B", "test", "c1", "req-down", sec(3)));
        provider.readUnavailable = false;
        // 版本冲突零写
        expect(ErrorCode.VERSION_CONFLICT, () -> apply("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), 1, "b-stale"));
        assertEquals(2, s.getBinding(ACTOR, "B", "test", "c1", "req-b", sec(4)).version());
    }

    @Test
    void ac03ExternalDriftBlocksGrowthButAllowsShrinkAndReadbackMismatchNeedsReconcile() {
        BindingService s = fresh();
        apply("B", "c1", Set.of("P", "Q"), Set.of("P"), 0, "b-init");
        int writes = provider.writeCalls;
        // 外部配置漂移：池 P 被外部改为 Q（与本地记录 observed={P} 不一致）
        provider.externalDrift("B", "test", "c1", Set.of("Q"));
        // 漂移下申请增权（新增本地未授权的 Q）：禁止增权且零写入
        expect(ErrorCode.DRIFT_GROWTH_BLOCKED, () -> apply("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), 1, "b-drift-grow"));
        assertEquals(writes, provider.writeCalls);
        assertEquals(1, s.getBinding(ACTOR, "B", "test", "c1", "req-get", sec(1)).version());
        // 漂移下仅收紧/撤销（不新增本地未授权池）：允许，撤销本地先行并回写签发模块
        BindingView shrink = apply("B", "c1", Set.of("P", "Q"), Set.of("P"), 1, "b-shrink");
        assertEquals("ENABLED", shrink.status());
        assertEquals(2, shrink.version());
        assertEquals(Set.of("P"), shrink.desired());
        assertEquals(Set.of("Q"), shrink.removed());
        assertEquals(Set.of("P"), provider.observed("B", "test", "c1"));
        assertTrue(shrink.providerConfirmed());
        // 增权读回不一致（写成功但读回仍为旧集合）：待对账，不提前授予新池；再次读回一致后确认且不重复写入
        s.registerAccount("P", PHONE, "Alice P");
        s.registerAccount("Q", PHONE, "Alice Q");
        BindingView before = s.getBinding(ACTOR, "B", "test", "c1", "req-before", sec(2));
        assertEquals(2, before.version());
        int writesBeforePending = provider.writeCalls;
        provider.overrideAfterWrite = Set.of("P"); // 写入后首次读回返回旧集合
        BindingView pending = s.sync(sync("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), Mode.APPLY, 2, "b-grow-pending", "req-pending"));
        assertEquals("PENDING_RECONCILE", pending.status());
        assertFalse(pending.providerConfirmed());
        assertEquals(2, pending.version());
        assertEquals(writesBeforePending + 1, provider.writeCalls);
        // 增权待对账期间：新池 Q 不可访问，旧池 P 仍可用
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.resolveLogin("B", "test", "c1", "Q", PHONE));
        assertTrue(s.resolveLogin("B", "test", "c1", "P", PHONE) != null);
        // 对账：读回已为 {P,Q}，直接确认并推进版本，不重复写、不重复注册
        BindingView reconciled = s.reconcile(ACTOR, "B", "test", "c1", sec(3));
        assertEquals("ENABLED", reconciled.status());
        assertEquals(3, reconciled.version());
        assertEquals(Set.of("P", "Q"), reconciled.desired());
        assertEquals(Set.of("P", "Q"), reconciled.observed());
        assertTrue(reconciled.providerConfirmed());
        assertEquals(writesBeforePending + 1, provider.writeCalls);
        assertEquals(1, provider.registrationCount);
        assertEquals("sub-" + hash("Q|" + PHONE).substring(0, 12),
                s.resolveLogin("B", "test", "c1", "Q", PHONE).subjectId());
        // 幂等对账：已一致时不写入
        BindingView again = s.reconcile(ACTOR, "B", "test", "c1", sec(4));
        assertEquals(3, again.version());
        assertEquals(writesBeforePending + 1, provider.writeCalls);
    }

    @Test
    void ac03RevocationLocalFirstAndTracksProviderConfirmation() {
        BindingService s = fresh();
        apply("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), 0, "b-init");
        Account pAlice = s.registerAccount("P", PHONE, "Alice P");
        Account qAlice = s.registerAccount("Q", PHONE, "Alice Q");
        int writes = provider.writeCalls;
        // 撤销某条池绑定（{P,Q} → {P}）时签发模块不可用：本地即时撤销 Q，签发模块仍保留旧配置，待追踪确认
        provider.nextOutcome = WriteOutcome.UNAVAILABLE;
        BindingView shrunk = s.sync(sync("B", "c1", Set.of("P", "Q"), Set.of("P"), Mode.APPLY, 1, "b-shrink-down", "req-shrink"));
        assertEquals("ENABLED", shrunk.status());
        assertEquals(Set.of("P"), shrunk.desired());
        assertFalse(shrunk.providerConfirmed());
        assertEquals(2, shrunk.version());
        // 本地授权立即生效：Q 立即不可访问，P 仍可访问；签发模块暂仍是 {P,Q}
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.resolveLogin("B", "test", "c1", "Q", PHONE));
        assertEquals(pAlice.subjectId(), s.resolveLogin("B", "test", "c1", "P", PHONE).subjectId());
        assertEquals(Set.of("P", "Q"), provider.observed("B", "test", "c1"));
        assertEquals(writes + 1, provider.writeCalls);
        // 对账：签发模块恢复后回写收紧配置并确认
        BindingView reconciled = s.reconcile(ACTOR, "B", "test", "c1", sec(2));
        assertTrue(reconciled.providerConfirmed());
        assertEquals(Set.of("P"), provider.observed("B", "test", "c1"));
        assertEquals(2, reconciled.version());
        assertEquals(writes + 2, provider.writeCalls);
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.resolveLogin("B", "test", "c1", "Q", PHONE));
        // 整体禁用：本地立即拒绝全部授权；签发模块不可用时仍禁用，确认由对账追踪
        provider.nextOutcome = WriteOutcome.UNAVAILABLE;
        BindingView disabled = s.disable(ACTOR, "B", "test", "c1", 2, sec(3));
        assertEquals("DISABLED", disabled.status());
        assertEquals(3, disabled.version());
        assertFalse(disabled.providerConfirmed());
        expect(ErrorCode.BINDING_DISABLED, () -> s.resolveLogin("B", "test", "c1", "P", PHONE));
        assertEquals(Set.of("P"), provider.observed("B", "test", "c1"));
        BindingView confirmed = s.reconcile(ACTOR, "B", "test", "c1", sec(4));
        assertTrue(confirmed.providerConfirmed());
        assertEquals("DISABLED", confirmed.status());
        assertTrue(provider.observed("B", "test", "c1").isEmpty());
        expect(ErrorCode.BINDING_DISABLED, () -> s.resolveLogin("B", "test", "c1", "P", PHONE));
        // 禁用后重复对账幂等零写
        int writesAfter = provider.writeCalls;
        assertEquals(3, s.reconcile(ACTOR, "B", "test", "c1", sec(5)).version());
        assertEquals(writesAfter, provider.writeCalls);
        // 撤销单个池绑定不误删其他池账号：P/Q 两账号仍存在
        assertEquals(pAlice.subjectId(), s.accountByPhone("P", PHONE).subjectId());
        assertEquals(qAlice.subjectId(), s.accountByPhone("Q", PHONE).subjectId());
    }

    @Test
    void ac03IssuerMismatchTerminatedBeforeExchangeAndNoPhoneMerge() {
        BindingService s = fresh();
        s.registerPoolIssuer("P", "https://idp-p.example.invalid");
        s.registerPoolIssuer("Q", "https://idp-q.example.invalid");
        apply("B", "c1", Set.of("P", "Q"), Set.of("P", "Q"), 0, "b-init");
        apply("A", "c1", Set.of("P"), Set.of("P"), 0, "a-init");
        Account pAlice = s.registerAccount("P", PHONE, "Alice P");
        Account qAlice = s.registerAccount("Q", PHONE, "Alice Q");
        assertNotEquals(pAlice.subjectId(), qAlice.subjectId(), "旧账号不得按手机号合并");
        int accountsBefore = s.membersOf("P").size() + s.membersOf("Q").size();
        // 回调签发方匹配：P 回调用 P issuer、Q 回调用 Q issuer 通过
        s.assertCallbackIssuer("B", "test", "c1", "P", "https://idp-p.example.invalid");
        s.assertCallbackIssuer("B", "test", "c1", "Q", "https://idp-q.example.invalid");
        // 签发方不符（P 回调携带 Q issuer、外域 issuer、缺失）：换码前终止
        expect(ErrorCode.ISSUER_MISMATCH, () -> s.assertCallbackIssuer("B", "test", "c1", "P", "https://idp-q.example.invalid"));
        expect(ErrorCode.ISSUER_MISMATCH, () -> s.assertCallbackIssuer("B", "test", "c1", "Q", "https://evil.example/issuer"));
        expect(ErrorCode.ISSUER_MISMATCH, () -> s.assertCallbackIssuer("B", "test", "c1", "P", null));
        // 未绑定池的回调（A 仅 P 却收到 Q 回调）：未授权池直接拒绝
        expect(ErrorCode.POOL_NOT_BOUND_FOR_APP, () -> s.assertCallbackIssuer("A", "test", "c1", "Q", "https://idp-q.example.invalid"));
        // 终止与重试都不按手机号合并旧账号：两池主体保持独立、账号数量与成员范围不变
        assertEquals("sub-" + hash("P|" + PHONE).substring(0, 12), s.accountByPhone("P", PHONE).subjectId());
        assertEquals("sub-" + hash("Q|" + PHONE).substring(0, 12), s.accountByPhone("Q", PHONE).subjectId());
        assertNotEquals(s.accountByPhone("P", PHONE).subjectId(), s.accountByPhone("Q", PHONE).subjectId());
        assertEquals(accountsBefore, s.membersOf("P").size() + s.membersOf("Q").size());
        assertEquals(List.of(pAlice.subjectId()), s.membersOf("P"));
        assertEquals(List.of(qAlice.subjectId()), s.membersOf("Q"));
        // 预检：PREVIEW 只读不写返回差异
        int writes = provider.writeCalls;
        BindingView preview = s.sync(sync("B", "c1", Set.of("P", "Q"), Set.of("P"), Mode.PREVIEW, 1, null, "req-preview"));
        assertEquals("PREVIEW", preview.status());
        assertEquals(Set.of("Q"), preview.removed());
        assertEquals(writes, provider.writeCalls);
        // 无管理权限与非法池输入拒绝且零写
        expect(ErrorCode.UNAUTHORIZED, () -> s.sync(new SyncCommand("intruder", "B", "test", "c1", Set.of("P"), Set.of("P"),
                Mode.PREVIEW, 1, null, "req-u", NOW)));
        expect(ErrorCode.INVALID_INPUT, () -> s.sync(new SyncCommand(ACTOR, "B", "test", "c1", Set.of("P"), Set.of("P"),
                Mode.PREVIEW, 1, null, "bad request id!", NOW)));
    }
}
