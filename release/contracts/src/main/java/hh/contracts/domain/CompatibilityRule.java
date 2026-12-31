package hh.contracts.domain;

import hh.contracts.api.VersionContract.Decision;
import hh.contracts.api.VersionContract.Policy;
import hh.contracts.api.VersionContract.PolicyStore;
import java.time.Instant;
import java.util.List;

/**
 * BC-015 兼容性规则：按候选版本与时钟评估策略。
 * 不变量：未知不放行、过期策略不放行、显式拒绝优先。
 */
public final class CompatibilityRule {
    private CompatibilityRule() {
    }

    public static Decision evaluate(String artifactId, String candidateSemver, Instant clock, PolicyStore store) {
        if (isBlank(artifactId) || isBlank(candidateSemver) || clock == null || store == null) {
            return Decision.DENY;
        }
        List<Policy> policies;
        try {
            policies = store.validAt(clock);
        } catch (RuntimeException failure) {
            // 策略不可读视为未知：不放行
            return Decision.DENY;
        }
        if (policies == null || policies.isEmpty()) {
            return Decision.DENY;
        }
        boolean matched = false;
        for (Policy policy : policies) {
            if (policy == null || isBlank(policy.artifactId()) || isBlank(policy.candidateSemver())) {
                continue;
            }
            // 防御性校验有效期：过期或尚未生效的策略即使被存储层误返回也不放行
            if (policy.effectiveFrom() != null && clock.isBefore(policy.effectiveFrom())) {
                continue;
            }
            if (policy.expiresAt() != null && !clock.isBefore(policy.expiresAt())) {
                continue;
            }
            if (!policy.artifactId().equals(artifactId) || !policy.candidateSemver().equals(candidateSemver)) {
                continue;
            }
            matched = true;
            if (!policy.allow()) {
                return Decision.DENY;
            }
        }
        return matched ? Decision.ALLOW : Decision.DENY;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
