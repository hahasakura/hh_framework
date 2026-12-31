package hh.diagnostics.infrastructure;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * P09 撤权及授权诊断入口（V3-A11）：撤权事务提交即推进权威授权纪元；旧页面/旧令牌携带的纪元落后时，
 * 首个读、写、下载请求无论命中哪个运行实例或旧缓存均拒绝；权威状态不可用时失败关闭，绝不复用旧允许结论；
 * 提交前已受理的高风险写入在生效前再次校验。诊断仅本人或授权管理员可见，无法确认策略版本时读写均拒绝。
 */
public final class EpochReader {
    public static final class DiagnosticsException extends RuntimeException {
        private final String reason;

        public DiagnosticsException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public record EpochState(String tenantId, long epoch, Long policyVersion, boolean authoritativeAvailable) {
    }

    public record CachedAllow(String key, long epoch, long policyVersion) {
    }

    public record AuthResult(boolean allowed, String reason, long epoch, long latencyMillis) {
    }

    public record Diagnosis(boolean available, Long epoch, Long policyVersion, String reason) {
    }

    public record Resource(String id, String creator, String owner) {
    }

    /** 共享权威纪元存储：跨运行实例一致；撤权提交原子推进纪元。 */
    public static final class Store {
        private final Map<String, EpochState> states = new LinkedHashMap<>();
        private final Map<String, Long> revokeLatency = new LinkedHashMap<>();

        public synchronized EpochState ensure(String tenantId, long policyVersion) {
            return states.computeIfAbsent(tenantId, t -> new EpochState(t, 1, policyVersion, true));
        }

        public synchronized long revokeCommit(String tenantId, long policyVersion) {
            EpochState old = states.get(tenantId);
            if (old == null) {
                ensure(tenantId, policyVersion);
                old = states.get(tenantId);
            }
            long next = old.epoch() + 1;
            states.put(tenantId, new EpochState(tenantId, next, policyVersion, old.authoritativeAvailable()));
            revokeLatency.put(tenantId, 0L);
            return next;
        }

        public synchronized void setPolicyVersion(String tenantId, Long policyVersion) {
            EpochState old = states.get(tenantId);
            if (old != null) {
                states.put(tenantId, new EpochState(tenantId, old.epoch(), policyVersion, old.authoritativeAvailable()));
            }
        }

        public synchronized void setAvailable(String tenantId, boolean available) {
            EpochState old = states.get(tenantId);
            if (old != null) {
                states.put(tenantId, new EpochState(tenantId, old.epoch(), old.policyVersion(), available));
            }
        }

        public synchronized EpochState state(String tenantId) {
            return states.get(tenantId);
        }

        public synchronized List<Long> latencies(String tenantId) {
            return latenciesFor(tenantId).isEmpty() ? List.of(0L) : latenciesFor(tenantId);
        }

        private List<Long> latenciesFor(String tenantId) {
            Long v = revokeLatency.get(tenantId);
            return v == null ? List.of() : List.of(v);
        }
    }

    private final Store store;
    private final Map<String, CachedAllow> localCache = new LinkedHashMap<>();

    public EpochReader(Store store) {
        this.store = store;
    }

    public long revokeCommit(String tenantId, long policyVersion) {
        return store.revokeCommit(tenantId, policyVersion);
    }

    /** 读取权威纪元：不可用或策略版本未知（null）时失败关闭，不使用旧缓存结论。 */
    public EpochState readAuthoritative(String tenantId) {
        EpochState state = store.state(tenantId);
        if (state == null) {
            throw new DiagnosticsException("EPOCH_NOT_FOUND");
        }
        if (!state.authoritativeAvailable()) {
            throw new DiagnosticsException("AUTHORITATIVE_UNAVAILABLE");
        }
        if (state.policyVersion() == null) {
            throw new DiagnosticsException("POLICY_VERSION_UNKNOWN");
        }
        return state;
    }

    /** 在旧缓存中写入允许结论（模拟撤权前已缓存、尚未收到通知的旧结论）。 */
    public void cacheAllow(String tenantId, String subject, String action, String resourceId, long epoch, long policyVersion) {
        localCache.put(key(tenantId, subject, action, resourceId), new CachedAllow(key(tenantId, subject, action, resourceId), epoch, policyVersion));
    }

    /**
     * 请求授权判定：动作可为 read/write/download；携带用户页面/令牌签发纪元；始终核对权威纪元，
     * 纪元落后于当前权威纪元的首个请求即拒绝（含旧页面与第二实例、通知丢失/延迟场景）。
     */
    public AuthResult authorizeRequest(String tenantId, String subject, String action, String resourceId,
                                       long issuedEpoch, Instant now) {
        long start = System.nanoTime();
        if (!Set.of("read", "write", "download", "update").contains(action)) {
            return new AuthResult(false, "UNKNOWN_ACTION", -1, elapsed(start));
        }
        EpochState state;
        try {
            state = readAuthoritative(tenantId);
        } catch (DiagnosticsException error) {
            // 权威不可用或策略版本未知：失败关闭，旧缓存允许结论也不得复用
            return new AuthResult(false, error.reason(), -1, elapsed(start));
        }
        CachedAllow cached = localCache.get(key(tenantId, subject, action, resourceId));
        if (cached != null && cached.epoch() > state.epoch()) {
            return new AuthResult(false, "EPOCH_UNKNOWN", state.epoch(), elapsed(start));
        }
        if (cached != null && cached.epoch() < state.epoch()) {
            localCache.remove(key(tenantId, subject, action, resourceId));
        }
        if (issuedEpoch != state.epoch()) {
            // 旧纪元页面/令牌（含撤权提交后首个新请求）直接拒绝
            String reason = issuedEpoch < state.epoch() ? "REVOKED" : "EPOCH_UNKNOWN";
            return new AuthResult(false, reason, state.epoch(), elapsed(start));
        }
        return new AuthResult(true, "ALLOW", state.epoch(), elapsed(start));
    }

    /** 提交前已受理的高风险写入在生效前再校验：期间发生撤权则拒绝生效。 */
    public AuthResult recheckHighRiskBeforeEffect(String tenantId, String subject, String resourceId,
                                                  long acceptedEpoch, Instant now) {
        return authorizeRequest(tenantId, subject, "write", resourceId, acceptedEpoch, now);
    }

    /** 调岗不改历史创建人：仅变更负责人，保留原创建人。 */
    public Resource transfer(String tenantId, Resource resource, String newOwner, long issuedEpoch, Instant now) {
        AuthResult auth = authorizeRequest(tenantId, resource.owner(), "update", resource.id(), issuedEpoch, now);
        if (!auth.allowed()) {
            throw new DiagnosticsException(auth.reason());
        }
        return new Resource(resource.id(), resource.creator(), newOwner);
    }

    /** 授权诊断：普通成员仅可诊断本人；他人诊断需授权管理员；策略版本无法确认时不可结论。 */
    public Diagnosis diagnose(String tenantId, String actor, String actorRole, String targetSubject, Instant now) {
        if (actor == null || targetSubject == null) {
            throw new DiagnosticsException("INVALID_INPUT");
        }
        if (!actor.equals(targetSubject) && !"auth-admin".equals(actorRole)) {
            throw new DiagnosticsException("FORBIDDEN_DIAGNOSIS");
        }
        EpochState state = store.state(tenantId);
        if (state == null) {
            return new Diagnosis(false, null, null, "EPOCH_NOT_FOUND");
        }
        if (!state.authoritativeAvailable()) {
            return new Diagnosis(false, state.epoch(), state.policyVersion(), "AUTHORITATIVE_UNAVAILABLE");
        }
        if (state.policyVersion() == null) {
            return new Diagnosis(false, state.epoch(), null, "POLICY_VERSION_UNKNOWN");
        }
        return new Diagnosis(true, state.epoch(), state.policyVersion(), "OK");
    }

    private static String key(String tenantId, String subject, String action, String resourceId) {
        return String.join("|", tenantId, subject, action, resourceId);
    }

    private static long elapsed(long startNanos) {
        return Math.max(0L, (System.nanoTime() - startNanos) / 1_000_000L);
    }
}
