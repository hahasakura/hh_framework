package hh.receipts.domain;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/**
 * V02 部署观测（BC-015 Observation）：一条集群核验回执对应某应用环境下一个实例批次的观测事实。
 * 保留观测时间与逐批明细；缺失、过期、来源不可信、仅最新 Pod 或仅副本数量均不能证明全量切换；
 * 流量占比无法测得时标 {@link TrafficMeasure#UNKNOWN}，绝不臆造。
 */
public record Observation(String appId, String env, String batchId, String digest, String image, String configDigest,
                          String migration, int readyReplicas, int desiredReplicas, Boolean trafficMeasured,
                          Double trafficRatio, String trafficSource, boolean latestPodOnly, String receiptRef,
                          String source, boolean sourceTrusted, Instant observedAt, Instant expiresAt) {
    /** 单批次核验状态：已验证 / 部分证据（不能证明全量切换）/ 需核实。 */
    public enum Status {
        VERIFIED, PARTIAL, NEEDS_VERIFICATION
    }

    /** 流量占比测量状态：真实测得或未知。 */
    public enum TrafficMeasure {
        MEASURED, UNKNOWN
    }

    public record TrafficView(TrafficMeasure measure, Double ratio, String source) {
    }

    /** 按真实测得值返回流量视图；未测得、比例缺失或越界一律标记未知，不补 0 也不按 1 处理。 */
    public TrafficView traffic() {
        if (Boolean.TRUE.equals(trafficMeasured) && trafficRatio != null && trafficRatio >= 0.0 && trafficRatio <= 1.0) {
            return new TrafficView(TrafficMeasure.MEASURED, trafficRatio,
                    trafficSource == null || trafficSource.isBlank() ? "unspecified" : trafficSource);
        }
        return new TrafficView(TrafficMeasure.UNKNOWN, null, null);
    }

    /** 逐项核验问题：缺失回执/镜像/配置/迁移、过期、来源不可信、仅最新 Pod、副本不完整、流量未知。 */
    public List<String> issues(Instant now) {
        List<String> issues = new ArrayList<>();
        if (isBlank(receiptRef) || isBlank(image) || isBlank(configDigest) || isBlank(migration)) {
            issues.add("MISSING_RECEIPT");
        }
        if (expiresAt == null || now == null || !now.isBefore(expiresAt)) {
            issues.add("STALE_RECEIPT");
        }
        if (!sourceTrusted) {
            issues.add("UNTRUSTED_SOURCE");
        }
        if (latestPodOnly) {
            issues.add("LATEST_POD_ONLY");
        }
        if (readyReplicas < desiredReplicas) {
            issues.add("PARTIAL_REPLICAS");
        }
        if (traffic().measure() == TrafficMeasure.UNKNOWN) {
            issues.add("TRAFFIC_UNKNOWN");
        }
        return List.copyOf(issues);
    }

    /** 单批次状态：缺回执/过期/不可信需核实；仅最新 Pod、副本不齐或流量未知为部分证据；完整且占比 1.0 才已验证。 */
    public Status status(Instant now) {
        List<String> issues = issues(now);
        if (issues.contains("MISSING_RECEIPT") || issues.contains("STALE_RECEIPT") || issues.contains("UNTRUSTED_SOURCE")) {
            return Status.NEEDS_VERIFICATION;
        }
        if (issues.contains("LATEST_POD_ONLY") || issues.contains("PARTIAL_REPLICAS") || issues.contains("TRAFFIC_UNKNOWN")) {
            return Status.PARTIAL;
        }
        return trafficRatio != null && trafficRatio == 1.0 ? Status.VERIFIED : Status.PARTIAL;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
