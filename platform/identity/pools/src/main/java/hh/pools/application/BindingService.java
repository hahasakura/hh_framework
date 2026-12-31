package hh.pools.application;

import hh.pools.domain.PoolBinding;
import hh.pools.domain.PoolBinding.ErrorCode;
import hh.pools.domain.PoolBinding.PoolBindingException;
import hh.pools.domain.PoolBinding.Status;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;

/**
 * P15 应用与用户池多对多绑定应用服务（API-023/024/082）与跨池访问判定：
 * 客户端池 ⊆ 产品池；desired 与 observed 分离并读回对账；外部漂移时禁止增权但允许收紧；
 * 撤销本地先行即时生效并追踪签发模块确认；写结果未知按稳定幂等键先读回再重试，不重复注册客户端。
 * 账户按池隔离：同手机号在 P/Q 为不同主体，禁止按联系方式自动归并；回调签发方不符在换码前拒绝。
 */
public final class BindingService {
    private static final Pattern TOKEN = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$");
    private static final Pattern KEY = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$");
    private static final SecureRandom RANDOM = new SecureRandom();

    /** 接入管理权限端口。 */
    public interface AuthPort {
        boolean canManage(String actor);
    }

    /** 签发模块（外部 IAM 配置）写结果：成功 / 写入成功但回执丢失 / 拒绝 / 不可用。 */
    public enum WriteOutcome {
        CONFIRMED, LOST_RECEIPT, REJECTED, UNAVAILABLE
    }

    public record WriteRequest(String appId, String env, String clientId, Set<String> desiredPools,
                               String idempotencyKey) {
    }

    public record WriteResult(WriteOutcome outcome) {
    }

    /** HH IAM 内部配置端口（外部签发模块适配器）：按稳定标识读回与幂等写入。 */
    public interface ProviderPort {
        List<String> read(String appId, String env, String clientId);

        WriteResult write(WriteRequest request);
    }

    public enum Mode {
        PREVIEW, APPLY
    }

    /** API-024 同步命令：先校验权限与子集，再决定预览或应用。 */
    public record SyncCommand(String actor, String appId, String env, String clientId, Set<String> productPools,
                              Set<String> clientPools, Mode mode, int expectedVersion, String idempotencyKey,
                              String requestId, Instant now) {
    }

    /** API-023/024 视图：期望与现场读回并列，附带差异、版本、状态与确认标记。 */
    public record BindingView(String appId, String env, String clientId, Set<String> desired, Set<String> observed,
                              Set<String> added, Set<String> removed, int version, String status, String mode,
                              String requestId, Instant checkedAt, boolean providerConfirmed) {
    }

    public record Account(String subjectId, String poolId, String displayName) {
    }

    public record PoolSession(String sessionId, String poolId, String subjectId) {
    }

    public record CacheEntry(String appId, String env, String clientId, String poolId, String subjectId,
                             int bindingVersion) {
    }

    private static final class BindingRecord {
        final String appId;
        final String env;
        final String clientId;
        Set<String> productPools;
        Set<String> desired;
        Set<String> pendingDesired;
        Set<String> pendingProductPools;
        Set<String> observed;
        int version;
        Status status;
        Instant checkedAt;
        boolean providerConfirmed;

        BindingRecord(String appId, String env, String clientId) {
            this.appId = appId;
            this.env = env;
            this.clientId = clientId;
            this.productPools = Set.of();
            this.desired = Set.of();
            this.observed = Set.of();
            this.status = Status.ENABLED;
        }
    }

    private final AuthPort auth;
    private final ProviderPort provider;
    private final Map<String, BindingRecord> bindings = new LinkedHashMap<>();
    private final Map<String, BindingView> receiptsByIdempotencyKey = new LinkedHashMap<>();
    private final Map<String, Set<String>> appPools = new LinkedHashMap<>();
    private final Map<String, Account> accountsByPoolPhone = new LinkedHashMap<>();
    private final Map<String, Account> accountsByPoolSubject = new LinkedHashMap<>();
    private final Map<String, String> poolIssuers = new LinkedHashMap<>();
    private final Map<String, PoolSession> sessions = new ConcurrentHashMap<>();
    private final Map<String, String> tenantNames = new LinkedHashMap<>();
    private final Map<String, String> memberTenant = new LinkedHashMap<>();
    private final Map<String, String> memberRole = new LinkedHashMap<>();

    public BindingService(AuthPort auth, ProviderPort provider) {
        if (auth == null || provider == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "dependencies required");
        }
        this.auth = auth;
        this.provider = provider;
    }

    // ---------- API-023 / API-024 / API-082 ----------

    /** API-024 同步：PREVIEW 只读不写；APPLY 增权必须读回对账，撤销本地先行并追踪签发模块确认。 */
    public BindingView sync(SyncCommand cmd) {
        validateCommand(cmd);
        if (!auth.canManage(cmd.actor())) {
            throw new PoolBindingException(ErrorCode.UNAUTHORIZED, "management permission required");
        }
        // 先算子集，再同步：越界客户端池在任何读写前拒绝
        Set<String> desired = PoolBinding.desiredFor(cmd.productPools(), cmd.clientPools());
        // 幂等重放：同一幂等键直接返回原回执，不重复写签发模块、不推进版本
        if (cmd.mode() == Mode.APPLY && cmd.idempotencyKey() != null && !cmd.idempotencyKey().isBlank()) {
            BindingView replay = receiptsByIdempotencyKey.get(cmd.idempotencyKey());
            if (replay != null) {
                return replay;
            }
        }
        String key = key(cmd.appId(), cmd.env(), cmd.clientId());
        BindingRecord rec = bindings.get(key);
        int currentVersion = rec == null ? 0 : rec.version;
        if (cmd.mode() == Mode.PREVIEW) {
            Set<String> observed = readObserved(cmd.appId(), cmd.env(), cmd.clientId());
            if (rec == null) {
                return new BindingView(cmd.appId(), cmd.env(), cmd.clientId(), desired, sortedSet(observed),
                        PoolBinding.added(desired, observed), PoolBinding.removed(desired, observed), 0, "PREVIEW",
                        "PREVIEW", cmd.requestId(), cmd.now(), false);
            }
            return view(rec, desired, observed, "PREVIEW", cmd.requestId(), cmd.now(), rec.providerConfirmed, "PREVIEW");
        }
        if (cmd.expectedVersion() != currentVersion) {
            throw new PoolBindingException(ErrorCode.VERSION_CONFLICT, "stale expected version");
        }
        if (rec != null && rec.status == Status.DISABLED) {
            throw new PoolBindingException(ErrorCode.BINDING_DISABLED, "binding disabled");
        }
        Set<String> observed = readObserved(cmd.appId(), cmd.env(), cmd.clientId());
        Set<String> added = PoolBinding.added(desired, observed);
        Set<String> removed = PoolBinding.removed(desired, observed);
        Set<String> oldDesired = rec == null ? Set.of() : rec.desired;
        Set<String> newGrowth = new LinkedHashSet<>(desired);
        newGrowth.removeAll(oldDesired);
        // 外部配置漂移：读回与本地记录不一致且申请新增本地未授权的池时禁止增权，收紧（仅撤销/恢复既有期望）先行
        if (rec != null && !sortedSet(observed).equals(rec.observed) && !newGrowth.isEmpty()) {
            throw new PoolBindingException(ErrorCode.DRIFT_GROWTH_BLOCKED, "readback drift blocks growth");
        }
        BindingView result;
        if (!removed.isEmpty()) {
            result = applyWithLocalRevokeFirst(cmd, rec, desired, observed, added, removed);
        } else if (added.isEmpty()) {
            // 期望与读回一致：无需写入签发模块，仅确认版本与读回记录
            if (rec == null) {
                rec = new BindingRecord(cmd.appId(), cmd.env(), cmd.clientId());
                bindings.put(key, rec);
            }
            rec.productPools = sortedSet(cmd.productPools());
            rec.desired = desired;
            rec.observed = sortedSet(observed);
            rec.version = currentVersion + 1;
            rec.status = desired.isEmpty() ? Status.DISABLED : Status.ENABLED;
            rec.checkedAt = cmd.now();
            rec.providerConfirmed = true;
            appPools.put(cmd.appId(), sortedSet(cmd.productPools()));
            result = view(rec, desired, observed, "APPLY", cmd.requestId(), cmd.now(), true);
        } else {
            result = applyGrowth(cmd, rec, desired, observed, added, removed);
        }
        rememberReceipt(cmd, result);
        return result;
    }

    /** API-023 查询：实时读回签发模块 observed，与本地 committed desired 并列。 */
    public BindingView getBinding(String actor, String appId, String env, String clientId, String requestId, Instant now) {
        requireManage(actor);
        if (!token(appId) || !token(env) || !token(clientId) || now == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid binding key");
        }
        BindingRecord rec = bindings.get(key(appId, env, clientId));
        if (rec == null) {
            throw new PoolBindingException(ErrorCode.BINDING_NOT_FOUND, "binding not found");
        }
        Set<String> observed = readObserved(appId, env, clientId);
        String status = rec.pendingDesired != null ? Status.PENDING_RECONCILE.name() : rec.status.name();
        return view(rec, rec.desired, observed, "QUERY", requestId, now, rec.providerConfirmed, status);
    }

    /** API-082 查询应用可用池（应用产品池集合）。 */
    public List<String> pools(String actor, String appId) {
        requireManage(actor);
        if (!token(appId)) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid app");
        }
        return appPools.getOrDefault(appId, Set.of()).stream().sorted().toList();
    }

    // ---------- 增权 / 撤销本地先行 / 对账 ----------

    private BindingView applyGrowth(SyncCommand cmd, BindingRecord rec, Set<String> desired, Set<String> observed,
                                    Set<String> added, Set<String> removed) {
        String idemKey = stableKey(cmd.appId(), cmd.env(), cmd.clientId(), cmd.expectedVersion(), desired);
        WriteOutcome outcome = write(cmd.appId(), cmd.env(), cmd.clientId(), desired, idemKey);
        if (outcome == WriteOutcome.UNAVAILABLE) {
            throw new PoolBindingException(ErrorCode.PROVIDER_UNAVAILABLE, "provider unavailable");
        }
        if (outcome == WriteOutcome.REJECTED) {
            throw new PoolBindingException(ErrorCode.PROVIDER_REJECTED, "provider rejected configuration");
        }
        // CONFIRMED 或 LOST_RECEIPT：一律按稳定标识读回，绝不重复写入
        Set<String> readback;
        try {
            readback = readObserved(cmd.appId(), cmd.env(), cmd.clientId());
        } catch (PoolBindingException unavailable) {
            readback = null;
        }
        if (readback != null && readback.equals(desired)) {
            if (rec == null) {
                rec = new BindingRecord(cmd.appId(), cmd.env(), cmd.clientId());
                bindings.put(key(cmd.appId(), cmd.env(), cmd.clientId()), rec);
            }
            int prev = rec.version;
            rec.productPools = sortedSet(cmd.productPools());
            rec.desired = desired;
            rec.pendingDesired = null;
            rec.pendingProductPools = null;
            rec.observed = sortedSet(readback);
            rec.version = prev + 1;
            rec.status = desired.isEmpty() ? Status.DISABLED : Status.ENABLED;
            rec.checkedAt = cmd.now();
            rec.providerConfirmed = true;
            appPools.put(cmd.appId(), sortedSet(cmd.productPools()));
            return new BindingView(rec.appId, rec.env, rec.clientId, sortedSet(desired), sortedSet(readback),
                    PoolBinding.added(sortedSet(desired), sortedSet(observed)), PoolBinding.removed(sortedSet(desired), sortedSet(observed)),
                    rec.version, rec.status.name(), "APPLY", cmd.requestId(), cmd.now(), true);
        }
        // 增权待对账：读回不一致时不授予新池，保留待确认目标，不推进版本
        if (rec == null) {
            rec = new BindingRecord(cmd.appId(), cmd.env(), cmd.clientId());
            bindings.put(key(cmd.appId(), cmd.env(), cmd.clientId()), rec);
        }
        rec.productPools = sortedSet(cmd.productPools());
        rec.pendingDesired = desired;
        rec.pendingProductPools = sortedSet(cmd.productPools());
        rec.observed = sortedSet(observed);
        rec.providerConfirmed = false;
        return view(rec, desired, readback == null ? observed : readback, "APPLY", cmd.requestId(), cmd.now(), false,
                Status.PENDING_RECONCILE.name());
    }

    private BindingView applyWithLocalRevokeFirst(SyncCommand cmd, BindingRecord rec, Set<String> desired,
                                                  Set<String> observed, Set<String> added, Set<String> removed) {
        String key = key(cmd.appId(), cmd.env(), cmd.clientId());
        if (rec == null) {
            rec = new BindingRecord(cmd.appId(), cmd.env(), cmd.clientId());
            bindings.put(key, rec);
        }
        // 撤销本地先行：立即收紧本地授权（版本递增），再通知签发模块并追踪确认
        rec.productPools = sortedSet(cmd.productPools());
        rec.desired = desired;
        rec.pendingDesired = null;
        rec.pendingProductPools = null;
        rec.version = rec.version + 1;
        rec.status = desired.isEmpty() ? Status.DISABLED : Status.ENABLED;
        rec.checkedAt = cmd.now();
        rec.providerConfirmed = false;
        appPools.put(cmd.appId(), sortedSet(cmd.productPools()));
        List<String> observedlist = List.of();
        String idemKey = stableKey(cmd.appId(), cmd.env(), cmd.clientId(), cmd.expectedVersion(), desired);
        WriteOutcome outcome;
        try {
            outcome = write(cmd.appId(), cmd.env(), cmd.clientId(), desired, idemKey);
        } catch (PoolBindingException unavailable) {
            outcome = WriteOutcome.UNAVAILABLE;
        }
        if (outcome == WriteOutcome.CONFIRMED || outcome == WriteOutcome.LOST_RECEIPT) {
            try {
                observedlist = provider.read(cmd.appId(), cmd.env(), cmd.clientId());
                if (sortedSet(observedlist).equals(desired)) {
                    rec.providerConfirmed = true;
                    rec.observed = desired;
                }
            } catch (RuntimeException ignored) {
                // 签发模块暂不可读：保持本地已撤销、确认待追踪
            }
        }
        Set<String> postObserved = sortedSet(observedlist);
        String viewStatus = rec.pendingDesired != null ? Status.PENDING_RECONCILE.name() : rec.status.name();
        return new BindingView(cmd.appId(), cmd.env(), cmd.clientId(), sortedSet(desired), postObserved,
                PoolBinding.added(sortedSet(desired), sortedSet(observed)), PoolBinding.removed(sortedSet(desired), sortedSet(observed)),
                rec.version, viewStatus, "APPLY", cmd.requestId(), cmd.now(), rec.providerConfirmed);
    }

    /** 对账：先按稳定标识读回；已一致则确认（不重复写入），否则以同一稳定幂等键重试一次并再读回。 */
    public BindingView reconcile(String actor, String appId, String env, String clientId, Instant now) {
        requireManage(actor);
        if (!token(appId) || !token(env) || !token(clientId) || now == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid reconcile key");
        }
        BindingRecord rec = bindings.get(key(appId, env, clientId));
        if (rec == null) {
            throw new PoolBindingException(ErrorCode.BINDING_NOT_FOUND, "binding not found");
        }
        Set<String> target = rec.pendingDesired != null ? rec.pendingDesired : rec.desired;
        Set<String> observed = readObserved(appId, env, clientId);
        if (observed.equals(target)) {
            commitQuiet(rec, target, observed, now);
            return view(rec, rec.desired, observed, "RECONCILE", "reconcile", now, true);
        }
        String idemKey = stableKey(appId, env, clientId, rec.version, target);
        WriteOutcome outcome = write(appId, env, clientId, target, idemKey);
        if (outcome == WriteOutcome.UNAVAILABLE) {
            return view(rec, target, observed, "RECONCILE", "reconcile", now, false,
                    rec.pendingDesired != null ? Status.PENDING_RECONCILE.name() : rec.status.name());
        }
        if (outcome == WriteOutcome.REJECTED) {
            throw new PoolBindingException(ErrorCode.PROVIDER_REJECTED, "provider rejected configuration");
        }
        Set<String> readback = readObserved(appId, env, clientId);
        if (readback.equals(target)) {
            commitQuiet(rec, target, readback, now);
            return view(rec, rec.desired, readback, "RECONCILE", "reconcile", now, true);
        }
        rec.observed = sortedSet(observed);
        rec.providerConfirmed = false;
        return view(rec, target, readback, "RECONCILE", "reconcile", now, false,
                rec.pendingDesired != null ? Status.PENDING_RECONCILE.name() : rec.status.name());
    }

    private void commitQuiet(BindingRecord rec, Set<String> target, Set<String> observed, Instant now) {
        if (rec.pendingDesired != null) {
            rec.desired = target;
            rec.productPools = rec.pendingProductPools == null ? rec.productPools : rec.pendingProductPools;
            rec.pendingDesired = null;
            rec.pendingProductPools = null;
            rec.version = rec.version + 1;
        }
        rec.observed = sortedSet(observed);
        rec.status = rec.desired.isEmpty() ? Status.DISABLED : Status.ENABLED;
        rec.providerConfirmed = true;
        rec.checkedAt = now;
    }

    /** 禁用绑定：本地立即撤销全部授权并即时生效，再看签发模块是否确认。 */
    public BindingView disable(String actor, String appId, String env, String clientId, int expectedVersion, Instant now) {
        requireManage(actor);
        if (!token(appId) || !token(env) || !token(clientId) || now == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid disable key");
        }
        BindingRecord rec = bindings.get(key(appId, env, clientId));
        if (rec == null) {
            throw new PoolBindingException(ErrorCode.BINDING_NOT_FOUND, "binding not found");
        }
        if (rec.version != expectedVersion) {
            throw new PoolBindingException(ErrorCode.VERSION_CONFLICT, "stale expected version");
        }
        Set<String> before = rec.desired;
        rec.desired = Set.of();
        rec.pendingDesired = null;
        rec.pendingProductPools = null;
        rec.status = Status.DISABLED;
        rec.version = rec.version + 1;
        rec.checkedAt = now;
        rec.providerConfirmed = false;
        Set<String> observed = rec.observed;
        try {
            WriteOutcome outcome = write(appId, env, clientId, Set.of(), stableKey(appId, env, clientId, expectedVersion, Set.of()));
            if (outcome == WriteOutcome.CONFIRMED || outcome == WriteOutcome.LOST_RECEIPT) {
                observed = sortedSet(provider.read(appId, env, clientId));
                if (observed.isEmpty()) {
                    rec.providerConfirmed = true;
                    rec.observed = observed;
                }
            }
        } catch (RuntimeException ignored) {
            // 签发模块不可用：本地已撤销，待对账追踪确认
        }
        return new BindingView(appId, env, clientId, Set.of(), sortedSet(observed), Set.of(), sortedSet(before),
                rec.version, Status.DISABLED.name(), "DISABLE", "disable", rec.checkedAt, rec.providerConfirmed);
    }

    /** 仅撤销本应用的某条客户端绑定，不删除池内账号、不影响其他应用或客户端绑定。 */
    public void revokeBinding(String actor, String appId, String env, String clientId, int expectedVersion, Instant now) {
        requireManage(actor);
        String k = key(appId, env, clientId);
        BindingRecord rec = bindings.get(k);
        if (rec == null) {
            throw new PoolBindingException(ErrorCode.BINDING_NOT_FOUND, "binding not found");
        }
        if (rec.version != expectedVersion) {
            throw new PoolBindingException(ErrorCode.VERSION_CONFLICT, "stale expected version");
        }
        bindings.remove(k);
    }

    // ---------- 账户、成员与跨池访问隔离 ----------

    /** 登记池内账号：主体标识由池与手机号共同确定性派生，同手机号在 P/Q 产生两个独立主体，绝不合并。 */
    public Account registerAccount(String poolId, String phone, String displayName) {
        if (!token(poolId) || phone == null || phone.isBlank() || displayName == null || displayName.isBlank()) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid account");
        }
        String k = poolId + "|" + phone;
        Account existing = accountsByPoolPhone.get(k);
        if (existing != null) {
            return existing;
        }
        Account account = new Account("sub-" + sha256Hex(poolId + "|" + phone).substring(0, 12), poolId, displayName);
        accountsByPoolPhone.put(k, account);
        accountsByPoolSubject.put(poolId + "|" + account.subjectId(), account);
        return account;
    }

    public Account accountByPhone(String poolId, String phone) {
        return accountsByPoolPhone.get(poolId + "|" + phone);
    }

    /** 登记池内租户/部门（同名部门在不同池/租户独立）。 */
    public void registerTenant(String poolId, String tenantId, String name) {
        tenantNames.put(poolId + "|" + tenantId, name);
        tenantNames.put(tenantId + "|name", name);
    }

    public String tenantName(String poolId, String tenantId) {
        return tenantNames.get(poolId + "|" + tenantId);
    }

    /** 登记池内成员与角色（按池隔离）。 */
    public void addMember(String poolId, String tenantId, String subjectId, String role) {
        if (!accountsByPoolSubject.containsKey(poolId + "|" + subjectId)) {
            throw new PoolBindingException(ErrorCode.MEMBER_NOT_FOUND, "account not in pool");
        }
        memberTenant.put(poolId + "|" + subjectId, tenantId);
        memberRole.put(poolId + "|" + subjectId, role);
    }

    /** 按应用/环境/客户端与池解析成员：A 指定未绑定池 Q 拒绝；禁用的绑定拒绝；猜测他池成员标识拒绝。 */
    public Account resolveMember(String appId, String env, String clientId, String poolId, String subjectId) {
        BindingRecord rec = requireGrant(appId, env, clientId, poolId);
        Account account = accountsByPoolSubject.get(poolId + "|" + subjectId);
        if (account == null || !rec.desired.contains(poolId)) {
            throw new PoolBindingException(ErrorCode.MEMBER_NOT_FOUND, "member not found in pool");
        }
        return account;
    }

    /** 按应用/客户端/池解析登录手机号：仅在本池内匹配账号，未知或未绑定池拒绝。 */
    public Account resolveLogin(String appId, String env, String clientId, String poolId, String phone) {
        requireGrant(appId, env, clientId, poolId);
        Account account = accountsByPoolPhone.get(poolId + "|" + phone);
        if (account == null) {
            throw new PoolBindingException(ErrorCode.MEMBER_NOT_FOUND, "account not found in pool");
        }
        return account;
    }

    /** 池内会话：只在本池有效，B 切换到 Q 时不继承 P 的会话、成员与角色。 */
    public PoolSession login(String poolId, String phone, String appId, String env, String clientId) {
        Account account = resolveLogin(appId, env, clientId, poolId, phone);
        String sessionId = "sess-" + randomToken(18);
        PoolSession session = new PoolSession(sessionId, poolId, account.subjectId());
        sessions.put(sessionId, session);
        return session;
    }

    /** 复用会话：仅当应用/客户端绑定授予该会话所属池且绑定启用时允许；切换池需重新在本池认证。 */
    public String reuseSession(String appId, String env, String clientId, String sessionId) {
        PoolSession session = sessions.get(sessionId);
        if (session == null) {
            throw new PoolBindingException(ErrorCode.MEMBER_NOT_FOUND, "session not found");
        }
        requireGrant(appId, env, clientId, session.poolId());
        Account account = accountsByPoolSubject.get(session.poolId() + "|" + session.subjectId());
        if (account == null) {
            throw new PoolBindingException(ErrorCode.MEMBER_NOT_FOUND, "subject not in session pool");
        }
        return account.subjectId();
    }

    /** 显式将 P 会话用于仅绑定 Q 的客户端：会话池未绑定即拒绝，不存在跨池继承。 */
    public void requireSessionPool(String appId, String env, String clientId, PoolSession session) {
        if (session == null) {
            throw new PoolBindingException(ErrorCode.SESSION_POOL_MISMATCH, "session required");
        }
        requireGrant(appId, env, clientId, session.poolId());
    }

    /** 成员所属租户与角色（按池读取，不跨池）。 */
    public String tenantOf(String poolId, String subjectId) {
        return memberTenant.get(poolId + "|" + subjectId);
    }

    public String roleOf(String poolId, String subjectId) {
        return memberRole.get(poolId + "|" + subjectId);
    }

    /** 池内全部成员主体（仅本池）。 */
    public List<String> membersOf(String poolId) {
        List<String> result = new ArrayList<>();
        for (String k : accountsByPoolSubject.keySet()) {
            if (k.startsWith(poolId + "|")) {
                result.add(k.substring(poolId.length() + 1));
            }
        }
        result.sort(Comparator.naturalOrder());
        return result;
    }

    /** 陈旧缓存校验：缓存条目绑定版本落后于当前绑定版本即拒绝；禁用或未授权池亦拒绝。 */
    public boolean cachedAccessAllowed(CacheEntry entry) {
        if (entry == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "cache entry required");
        }
        BindingRecord rec = bindings.get(key(entry.appId(), entry.env(), entry.clientId()));
        if (rec == null || rec.status == Status.DISABLED) {
            throw new PoolBindingException(ErrorCode.BINDING_DISABLED, "binding disabled or missing");
        }
        if (rec.version != entry.bindingVersion()) {
            throw new PoolBindingException(ErrorCode.STALE_CACHE, "stale binding cache");
        }
        if (!rec.desired.contains(entry.poolId())) {
            throw new PoolBindingException(ErrorCode.POOL_NOT_BOUND_FOR_APP, "pool not granted");
        }
        return true;
    }

    // ---------- 回调签发方校验 ----------

    /** 登记池签发方（issuer）：P/Q 各自 issuer，回调携带的 iss 必须等于绑定池的登记 issuer。 */
    public void registerPoolIssuer(String poolId, String issuer) {
        if (!token(poolId) || issuer == null || !(issuer.startsWith("https://") || issuer.startsWith("http://"))) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid pool issuer");
        }
        poolIssuers.put(poolId, issuer);
    }

    public String issuerOf(String poolId) {
        return poolIssuers.get(poolId);
    }

    /** 回调前校验签发方：绑定未授权池或 iss 与登记 issuer 不符均在换码前终止，且不触碰任何账号。 */
    public void assertCallbackIssuer(String appId, String env, String clientId, String poolId, String callbackIssuer) {
        requireGrant(appId, env, clientId, poolId);
        String expected = poolIssuers.get(poolId);
        if (expected == null || callbackIssuer == null || !expected.equals(callbackIssuer)) {
            throw new PoolBindingException(ErrorCode.ISSUER_MISMATCH, "callback issuer mismatch");
        }
    }

    // ---------- 内部工具 ----------

    private BindingRecord requireGrant(String appId, String env, String clientId, String poolId) {
        if (!token(appId) || !token(env) || !token(clientId) || !token(poolId)) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid access key");
        }
        BindingRecord rec = bindings.get(key(appId, env, clientId));
        if (rec == null) {
            throw new PoolBindingException(ErrorCode.BINDING_NOT_FOUND, "binding not found");
        }
        if (rec.status == Status.DISABLED) {
            throw new PoolBindingException(ErrorCode.BINDING_DISABLED, "binding disabled");
        }
        if (!rec.desired.contains(poolId)) {
            throw new PoolBindingException(ErrorCode.POOL_NOT_BOUND_FOR_APP, "pool not bound to application");
        }
        return rec;
    }

    private Set<String> readObserved(String appId, String env, String clientId) {
        try {
            List<String> observed = provider.read(appId, env, clientId);
            return observed == null ? Set.of() : sortedSet(observed);
        } catch (RuntimeException failure) {
            throw new PoolBindingException(ErrorCode.PROVIDER_UNAVAILABLE, "provider read unavailable");
        }
    }

    private WriteOutcome write(String appId, String env, String clientId, Set<String> desired, String idempotencyKey) {
        try {
            WriteResult result = provider.write(new WriteRequest(appId, env, clientId, sortedSet(desired), idempotencyKey));
            return result == null || result.outcome() == null ? WriteOutcome.UNAVAILABLE : result.outcome();
        } catch (RuntimeException failure) {
            return WriteOutcome.UNAVAILABLE;
        }
    }

    private void rememberReceipt(SyncCommand cmd, BindingView view) {
        if (cmd.idempotencyKey() != null && !cmd.idempotencyKey().isBlank()) {
            receiptsByIdempotencyKey.put(cmd.idempotencyKey(), view);
        }
    }

    private BindingView view(BindingRecord rec, Set<String> desired, Set<String> observed, String mode, String requestId,
                             Instant now, boolean confirmed) {
        String status = rec == null ? "PREVIEW" : rec.pendingDesired != null ? Status.PENDING_RECONCILE.name()
                : rec.status.name();
        return view(rec, desired, observed, mode, requestId, now, confirmed, status);
    }

    private BindingView view(BindingRecord rec, Set<String> desired, Set<String> observed, String mode, String requestId,
                             Instant now, boolean confirmed, String status) {
        Set<String> d = sortedSet(desired);
        Set<String> o = sortedSet(observed);
        String appId = rec == null ? "" : rec.appId;
        String env = rec == null ? "" : rec.env;
        String clientId = rec == null ? "" : rec.clientId;
        return new BindingView(appId, env, clientId, d, o, PoolBinding.added(d, o), PoolBinding.removed(d, o),
                rec == null ? 0 : rec.version, status, mode, requestId, now, confirmed);
    }

    private void validateCommand(SyncCommand cmd) {
        if (cmd == null || !token(cmd.actor()) || !token(cmd.appId()) || !token(cmd.env()) || !token(cmd.clientId())
                || cmd.productPools() == null || cmd.productPools().isEmpty() || cmd.clientPools() == null
                || cmd.mode() == null || cmd.now() == null || !token(cmd.requestId())
                || (cmd.idempotencyKey() != null && !cmd.idempotencyKey().isBlank() && !KEY.matcher(cmd.idempotencyKey()).matches())) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid sync command");
        }
        for (String pool : cmd.productPools()) {
            if (!token(pool)) {
                throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid pool");
            }
        }
        for (String pool : cmd.clientPools()) {
            if (pool == null || !token(pool)) {
                throw new PoolBindingException(ErrorCode.INVALID_INPUT, "invalid client pool");
            }
        }
    }

    private void requireManage(String actor) {
        if (actor == null || !auth.canManage(actor)) {
            throw new PoolBindingException(ErrorCode.UNAUTHORIZED, "management permission required");
        }
    }

    private static String key(String appId, String env, String clientId) {
        return appId + "|" + env + "|" + clientId;
    }

    private static Set<String> sortedSet(java.util.Collection<String> values) {
        return Set.copyOf(new TreeSet<>(values == null ? Set.of() : new LinkedHashSet<>(values)));
    }

    /** 稳定幂等键：按应用/环境/客户端与目标池集合确定性派生，重试不产生重复客户端或新注册。 */
    static String stableKey(String appId, String env, String clientId, int baseVersion, Set<String> desired) {
        return "bind:" + appId + ":" + env + ":" + clientId + ":v" + baseVersion + ":"
                + sha256Hex(String.join(",", new TreeSet<>(desired))).substring(0, 12);
    }

    private static boolean token(String value) {
        return value != null && TOKEN.matcher(value).matches();
    }

    private static String randomToken(int bytes) {
        byte[] raw = new byte[bytes];
        RANDOM.nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    private static String sha256Hex(String text) {
        try {
            return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }
}
