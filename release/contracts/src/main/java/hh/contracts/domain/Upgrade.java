package hh.contracts.domain;

import hh.contracts.api.VersionContract.Batch;
import hh.contracts.api.VersionContract.ErrorCode;
import hh.contracts.api.VersionContract.EvidenceWindow;
import hh.contracts.api.VersionContract.Observation;
import hh.contracts.api.VersionContract.UpgradeState;
import hh.contracts.api.VersionContract.VersionException;
import java.time.Instant;
import java.util.List;

/**
 * BC-015 升级聚合：观察批次推进升级状态。
 * 不变量：声明与观测分离（混合批次不关单）、未验证或空观测不放行、回退必重开。
 */
public final class Upgrade {
    private final String artifactId;
    private final String candidateSemver;
    private UpgradeState state = UpgradeState.OPEN;
    private String lastBatchId;

    public Upgrade(String artifactId, String candidateSemver) {
        if (isBlank(artifactId) || isBlank(candidateSemver)) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "artifact and candidate required");
        }
        this.artifactId = artifactId;
        this.candidateSemver = candidateSemver;
    }

    public String artifactId() {
        return artifactId;
    }

    public String candidateSemver() {
        return candidateSemver;
    }

    public UpgradeState state() {
        return state;
    }

    public String lastBatchId() {
        return lastBatchId;
    }

    /**
     * 观察一个批次：混合声明/观测的批次拒绝且状态不变；未验证批次不关单；
     * 回退观测一律重开；仅当全部观测已验证且无回退时才关单为 COMPLETED。
     */
    public UpgradeState observe(Batch batch, boolean verified, Instant now) {
        if (batch == null || !artifactId.equals(batch.artifactId()) || !candidateSemver.equals(batch.candidateSemver())) {
            throw new VersionException(ErrorCode.INVALID_INPUT, "batch does not match upgrade candidate");
        }
        if (batch.mixedDeclarations()) {
            // 混合声明与观测：拒绝且保持原状态（不关单）
            throw new VersionException(ErrorCode.EVIDENCE_MIXED, "declaration and observation must be separated");
        }
        EvidenceWindow window = batch.window();
        if (window != null && !window.contains(now)) {
            // 证据窗口外不放行、不改状态
            return state;
        }
        List<Observation> observations = batch.observations();
        if (!verified || observations == null || observations.isEmpty()) {
            return state;
        }
        lastBatchId = batch.batchId();
        boolean anyRollback = observations.stream().anyMatch(Observation::rollback);
        if (anyRollback) {
            state = UpgradeState.REOPENED;
            return state;
        }
        boolean allVerified = observations.stream().allMatch(o -> o.verified() && artifactId.equals(o.artifactId())
                && candidateSemver.equals(o.semver()));
        if (allVerified) {
            state = UpgradeState.COMPLETED;
        }
        return state;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
