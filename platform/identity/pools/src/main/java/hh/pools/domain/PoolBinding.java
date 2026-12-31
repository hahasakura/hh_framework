package hh.pools.domain;

import java.time.Instant;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

/**
 * P15 应用与用户池多对多绑定聚合（BC-001 Application 的 PoolSet 值对象扩展）。
 * 不变量：客户端允许池 ⊆ 产品池；期望值（desired）与现场读回（observed）分离；
 * 读回不一致禁止增权；撤销本地先行；回调签发方不符在换码前终止；同手机号跨池不合并主体。
 */
public record PoolBinding(String appId, String env, String clientId, Set<String> productPools, Set<String> desiredPools,
                          Set<String> observedPools, int version, Status status, Instant checkedAt) {
    public enum Status {
        ENABLED, DISABLED, PENDING_RECONCILE
    }

    /** 稳定错误码：拒绝矩阵、证据与调用方映射复用。 */
    public enum ErrorCode {
        INVALID_INPUT, UNAUTHORIZED, CLIENT_POOL_NOT_SUBSET, VERSION_CONFLICT, BINDING_NOT_FOUND, BINDING_DISABLED,
        DRIFT_GROWTH_BLOCKED, READBACK_MISMATCH, PROVIDER_UNAVAILABLE, PROVIDER_REJECTED, POOL_NOT_BOUND_FOR_APP,
        MEMBER_NOT_FOUND, STALE_CACHE, ISSUER_MISMATCH, SESSION_POOL_MISMATCH
    }

    public static final class PoolBindingException extends RuntimeException {
        private final ErrorCode errorCode;

        public PoolBindingException(ErrorCode errorCode, String message) {
            super(message);
            this.errorCode = errorCode;
        }

        public ErrorCode errorCode() {
            return errorCode;
        }
    }

    /** 先算子集：客户端允许池必须是产品池的子集，越界即拒绝。 */
    public static Set<String> desiredFor(Set<String> productPools, Set<String> clientPools) {
        if (productPools == null || productPools.isEmpty() || clientPools == null) {
            throw new PoolBindingException(ErrorCode.INVALID_INPUT, "pools required");
        }
        Set<String> result = new TreeSet<>();
        for (String pool : clientPools) {
            if (pool == null || pool.isBlank() || !productPools.contains(pool)) {
                throw new PoolBindingException(ErrorCode.CLIENT_POOL_NOT_SUBSET, "client pool outside product pools");
            }
            result.add(pool);
        }
        return Set.copyOf(result);
    }

    /** 需要新增的池（desired - observed）。 */
    public static Set<String> added(Set<String> desired, Set<String> observed) {
        Set<String> result = new LinkedHashSet<>(desired);
        result.removeAll(observed);
        return Set.copyOf(result);
    }

    /** 需要撤销的池（observed - desired）。 */
    public static Set<String> removed(Set<String> desired, Set<String> observed) {
        Set<String> result = new LinkedHashSet<>(observed);
        result.removeAll(desired);
        return Set.copyOf(result);
    }

    /** 当前聚合是否对指定池授予访问：启用状态且期望集合包含该池。 */
    public boolean grants(String poolId) {
        return status == Status.ENABLED && desiredPools.contains(poolId);
    }

    /** 依据子集规则构造绑定视图。 */
    public static PoolBinding of(String appId, String env, String clientId, Set<String> productPools,
                                 Set<String> clientPools, Set<String> observedPools, int version, Status status,
                                 Instant checkedAt) {
        return new PoolBinding(appId, env, clientId, Set.copyOf(new TreeSet<>(productPools)),
                desiredFor(productPools, clientPools), Set.copyOf(new TreeSet<>(observedPools)), version, status, checkedAt);
    }

    /** 合成样本：A 仅池 P（客户端 c1 仅 P）；B 绑定 P、Q（客户端 c1 仅 P）。 */
    public static List<PoolBinding> samples(Instant checkedAt) {
        return List.of(
                of("A", "test", "c1", Set.of("P"), Set.of("P"), Set.of("P"), 1, Status.ENABLED, checkedAt),
                of("B", "test", "c1", Set.of("P", "Q"), Set.of("P"), Set.of("P"), 1, Status.ENABLED, checkedAt));
    }
}
