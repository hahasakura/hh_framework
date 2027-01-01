package hh.tracking.domain;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * V03 发现并跟踪升级任务：丢失/重复/乱序通知与补扫只形成一项有效升级任务，始终按最新策略重新评估，
 * 版本回退后重开任务；只有所有目标实例版本一致、旧版本实例全部退出、验证证据完整一致时才能关闭任务；
 * 风险缓解标记不得被当作升级完成。
 */
public final class Upgrade {
    public static final class UpgradeException extends RuntimeException {
        private final String reason;
        public UpgradeException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record InstanceInfo(String instanceId, String version, boolean oldVersion, boolean exited) {
    }

    public record Notification(String notificationId, String instanceId, String version, long seq, String tenantId,
                               String targetVersion) {
    }

    public record Evidence(String instanceId, String verifiedVersion, boolean complete, boolean passed, String kind) {
    }

    public record TaskView(String taskId, String tenantId, String targetVersion, int policyVersion, String status,
                           String openReason, boolean riskMitigated, Set<String> targetInstances,
                           List<String> evidenceSummary, String closeBlockedReason) {
    }

    private static final class Task {
        String id;
        String tenantId;
        String targetVersion;
        int policyVersion;
        String status = "OPEN";
        String openReason = "DISCOVERED";
        boolean riskMitigated = false;
        final Set<String> targets = new LinkedHashSet<>();
        final Set<String> instancesSeen = new LinkedHashSet<>();
        final Map<String, Long> seqByInstance = new LinkedHashMap<>();
        final Map<String, Evidence> evidence = new LinkedHashMap<>();
        final List<String> evidenceSummary = new ArrayList<>();
    }

    private final Map<String, Task> tasks = new LinkedHashMap<>();
    private final Set<String> seenNotifications = new LinkedHashSet<>();
    private final Map<String, String> notificationTask = new LinkedHashMap<>();
    private final List<String> audits = new ArrayList<>();

    private static String key(String tenantId, String targetVersion) {
        return tenantId + "|" + targetVersion;
    }

    private Task ensureTask(String tenantId, String targetVersion) {
        String k = key(tenantId, targetVersion);
        Task t = tasks.get(k);
        if (t == null) {
            t = new Task();
            t.id = "upg-" + (tasks.size() + 1);
            t.tenantId = tenantId;
            t.targetVersion = targetVersion;
            t.policyVersion = 1;
            tasks.put(k, t);
            audits.add("DISCOVER:" + k);
        }
        return t;
    }

    /** 处理实例通知：重复通知幂等；乱序旧通知不覆盖较新序号/版本；任何通知只归并到同一有效任务。 */
    public synchronized String onNotification(Notification n) {
        if (n == null || blank(n.notificationId()) || blank(n.tenantId()) || blank(n.targetVersion()) || blank(n.instanceId())) {
            throw new UpgradeException("INVALID_INPUT");
        }
        String k = key(n.tenantId(), n.targetVersion());
        Task t = ensureTask(n.tenantId(), n.targetVersion());
        if (!seenNotifications.add(n.notificationId())) {
            // 重复通知不产生新任务/新事实
            return t.id;
        }
        long lastSeq = t.seqByInstance.getOrDefault(n.instanceId(), Long.MIN_VALUE);
        if (n.seq() < lastSeq) {
            // 乱序迟到旧通知忽略（不回退判定）
            audits.add("OUT_OF_ORDER_IGNORED:" + n.notificationId());
            return t.id;
        }
        t.seqByInstance.put(n.instanceId(), n.seq());
        t.instancesSeen.add(n.instanceId());
        t.targets.add(n.instanceId());
        notificationTask.put(n.notificationId(), t.id);
        if (!"1.0".equals(n.version()) && !Objects.equals(n.version(), n.targetVersion())) {
            t.openReason = "INSTANCE_MISMATCH";
        }
        return t.id;
    }

    /**
     * 补扫/对账（覆盖通知丢失）：依据实际实例状态形成/更新唯一有效任务，并使用最新策略版本重新评估；
     * 检测到版本回退时重开任务。
     */
    public synchronized TaskView reconcile(String tenantId, String targetVersion, int policyVersion,
                                           List<InstanceInfo> instances) {
        if (blank(tenantId) || blank(targetVersion) || policyVersion <= 0 || instances == null) {
            throw new UpgradeException("INVALID_INPUT");
        }
        Task t = ensureTask(tenantId, targetVersion);
        t.targets.clear();
        for (InstanceInfo i : instances) {
            if (i == null || blank(i.instanceId()) || blank(i.version()) || i.oldVersion()) continue;
            t.targets.add(i.instanceId());
        }
        if (policyVersion > t.policyVersion) {
            t.policyVersion = policyVersion;
            t.openReason = "POLICY_REEVALUATED";
            if ("CLOSED".equals(t.status)) {
                t.status = "OPEN";
                audits.add("REOPEN_POLICY:" + t.id);
            }
        }
        for (InstanceInfo i : instances) {
            if (i == null || blank(i.instanceId())) continue;
            boolean rolledBack = compareVersion(i.version(), targetVersion) < 0 && !i.oldVersion();
            if (rolledBack) {
                if ("CLOSED".equals(t.status)) {
                    audits.add("REOPEN_ROLLBACK:" + t.id);
                }
                t.status = "OPEN";
                t.openReason = "ROLLBACK:" + i.instanceId();
            }
        }
        return view(t, closeBlockedReason(t, instances));
    }

    /** 显式登记回退：关闭后的任务重新打开，必须重新评估与收集证据。 */
    public synchronized TaskView recordRollback(String tenantId, String targetVersion, String instanceId, String version) {
        Task t = ensureTask(tenantId, targetVersion);
        if (compareVersion(version, targetVersion) < 0) {
            if ("CLOSED".equals(t.status)) audits.add("REOPEN_ROLLBACK:" + t.id);
            t.status = "OPEN";
            t.openReason = "ROLLBACK:" + instanceId;
        }
        return view(t, null);
    }

    public synchronized void recordEvidence(String tenantId, String targetVersion, Evidence evidence) {
        if (evidence == null || blank(evidence.instanceId())) throw new UpgradeException("INVALID_INPUT");
        Task t = ensureTask(tenantId, targetVersion);
        t.evidence.put(evidence.instanceId(), evidence);
        t.evidenceSummary.add(evidence.instanceId() + ":" + evidence.kind() + ":" + evidence.verifiedVersion() + ":" + evidence.complete() + ":" + evidence.passed());
    }

    /** 风险缓解标记：仅表示缓解措施已做，任务保持 OPEN，不得当作升级完成。 */
    public synchronized TaskView markRiskMitigated(String tenantId, String targetVersion, String note) {
        Task t = ensureTask(tenantId, targetVersion);
        t.riskMitigated = true;
        audits.add("RISK_MITIGATED:" + t.id + ":" + (note == null ? "" : note));
        return view(t, "RISK_MITIGATION_ONLY");
    }

    /**
     * 关闭评估：目标实例全部存在且版本一致、旧版本实例全部退出、每个目标实例有完整且通过的验证证据；
     * 任一条件不满足保持 OPEN 并给出阻断原因。
     */
    public synchronized TaskView evaluateClose(String tenantId, String targetVersion, List<InstanceInfo> instances) {
        Task t = ensureTask(tenantId, targetVersion);
        String blocked = closeBlockedReason(t, instances);
        if (blocked == null) {
            t.status = "CLOSED";
            t.openReason = "VERIFIED_COMPLETE";
            audits.add("CLOSED:" + t.id);
        } else {
            t.status = "OPEN";
            t.openReason = blocked;
        }
        return view(t, blocked);
    }

    public synchronized int taskCount(String tenantId, String targetVersion) {
        return tasks.containsKey(key(tenantId, targetVersion)) ? 1 : 0;
    }

    public synchronized TaskView task(String tenantId, String targetVersion) {
        Task t = tasks.get(key(tenantId, targetVersion));
        if (t == null) throw new UpgradeException("TASK_NOT_FOUND");
        return view(t, null);
    }

    public synchronized List<String> audits() { return List.copyOf(audits); }

    private String closeBlockedReason(Task t, List<InstanceInfo> instances) {
        if (instances == null) return "INSTANCES_MISSING";
        Map<String, InstanceInfo> byId = new LinkedHashMap<>();
        for (InstanceInfo i : instances) {
            if (i != null && i.instanceId() != null) byId.put(i.instanceId(), i);
        }
        if (t.targets.isEmpty()) return "NO_TARGETS";
        for (String target : t.targets) {
            InstanceInfo info = byId.get(target);
            if (info == null) return "TARGET_MISSING:" + target;
            if (!Objects.equals(info.version(), t.targetVersion)) return "TARGET_VERSION_INCONSISTENT:" + target;
        }
        for (InstanceInfo info : byId.values()) {
            if (info.oldVersion() && !info.exited()) return "OLD_VERSION_RUNNING:" + info.instanceId();
        }
        for (String target : t.targets) {
            Evidence ev = t.evidence.get(target);
            if (ev == null || !ev.complete() || !ev.passed()) return "EVIDENCE_INCOMPLETE:" + target;
            if (!Objects.equals(ev.verifiedVersion(), t.targetVersion)) return "EVIDENCE_VERSION_MISMATCH:" + target;
        }
        if (t.riskMitigated) audits.add("RISK_FLAG_PRESENT_NOT_COMPLETION");
        return null;
    }

    private TaskView view(Task t, String blocked) {
        return new TaskView(t.id, t.tenantId, t.targetVersion, t.policyVersion, t.status, t.openReason,
                t.riskMitigated, Set.copyOf(t.targets), List.copyOf(t.evidenceSummary), blocked);
    }

    private static int compareVersion(String a, String b) {
        String[] pa = a.split("\\.");
        String[] pb = b.split("\\.");
        int n = Math.max(pa.length, pb.length);
        for (int i = 0; i < n; i++) {
            int x = i < pa.length ? parseInt(pa[i]) : 0;
            int y = i < pb.length ? parseInt(pb[i]) : 0;
            if (x != y) return Integer.compare(x, y);
        }
        return 0;
    }

    private static int parseInt(String s) {
        try { return Integer.parseInt(s.trim()); } catch (Exception e) { return 0; }
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
