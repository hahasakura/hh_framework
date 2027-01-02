package hh.approval.integration;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * M06 审批工作台与可选通知：消息模块未启用时审批可独立完成；启用后发送待办与结果通知；
 * 重放同一事件不重复提醒；通知不可用不回滚已提交审批（进入待重试队列）；通知链接打开时仍校验当前访问权。
 */
public final class ApprovalWorkbench {
    public enum Status { PENDING, APPROVED, REJECTED }
    public enum NotificationKind { TODO, RESULT }

    public record Task(String taskId, String resourceId, String approverId, Status status, int version) {
    }

    public record Notification(String eventKey, NotificationKind kind, String taskId, String recipient,
                               String resourceId, String status) {
    }

    public record LinkResult(boolean allowed, String reason) {
    }

    private final Map<String, Task> tasks = new LinkedHashMap<>();
    private final Map<String, List<String>> approversByResource = new LinkedHashMap<>();
    private final Map<String, Set<String>> accessByUser = new LinkedHashMap<>();
    private final Map<String, Notification> notifications = new LinkedHashMap<>();
    private final Set<String> deliveredEvents = new LinkedHashSet<>();
    private final List<String> queued = new ArrayList<>();
    private boolean messagingEnabled = false;
    private boolean notificationAvailable = true;

    public synchronized void grantAccess(String userId, String resourceId) {
        accessByUser.computeIfAbsent(userId, k -> new LinkedHashSet<>()).add(resourceId);
    }

    public synchronized void revokeAccess(String userId, String resourceId) {
        Set<String> set = accessByUser.get(userId);
        if (set != null) set.remove(resourceId);
    }

    public synchronized void setMessagingEnabled(boolean enabled) { this.messagingEnabled = enabled; }

    public synchronized void setNotificationAvailable(boolean available) { this.notificationAvailable = available; }

    /** 提交审批：消息模块关闭或发送失败均不影响任务提交与状态。 */
    public synchronized Task submit(String taskId, String resourceId, String approverId) {
        if (blank(taskId) || blank(resourceId) || blank(approverId)) throw new IllegalArgumentException("INVALID_INPUT");
        // 同一 taskId 不允许覆盖已提交任务，避免丢失既有审批状态与通知记录
        if (tasks.containsKey(taskId)) throw new IllegalArgumentException("TASK_EXISTS");
        Task task = new Task(taskId, resourceId, approverId, Status.PENDING, 1);
        tasks.put(taskId, task);
        emit(new Notification("TODO:" + taskId, NotificationKind.TODO, taskId, approverId, resourceId, "PENDING"));
        return task;
    }

    /** 审批决定：先提交状态再尝试通知，通知异常不回滚；返回已提交任务。 */
    public synchronized Task decide(String taskId, String approverId, boolean approved) {
        Task task = tasks.get(taskId);
        if (task == null) throw new IllegalArgumentException("TASK_NOT_FOUND");
        if (!Objects.equals(task.approverId(), approverId)) throw new IllegalArgumentException("WRONG_APPROVER");
        if (task.status() != Status.PENDING) throw new IllegalStateException("ALREADY_DECIDED");
        Task committed = new Task(task.taskId(), task.resourceId(), task.approverId(), approved ? Status.APPROVED : Status.REJECTED, task.version() + 1);
        tasks.put(taskId, committed);
        try {
            emit(new Notification("RESULT:" + taskId + ":" + committed.status(), NotificationKind.RESULT, taskId, task.approverId(), task.resourceId(), committed.status().name()));
        } catch (RuntimeException ignored) {
            // 通知异常不得回滚已提交的审批
        }
        return committed;
    }

    /** 重放待发通知：同事件幂等，不重复提醒。 */
    public synchronized int replayQueued() {
        if (!messagingEnabled || !notificationAvailable) return 0;
        int sent = 0;
        List<String> pending = new ArrayList<>(queued);
        queued.clear();
        for (String eventKey : pending) {
            if (deliveredEvents.contains(eventKey)) continue;
            Notification n = notifications.get(eventKey);
            if (n != null) {
                notifications.put(eventKey, new Notification(n.eventKey(), n.kind(), n.taskId(), n.recipient(), n.resourceId(), "DELIVERED"));
                deliveredEvents.add(eventKey);
                sent++;
            }
        }
        return sent;
    }

    /** 按事件重放：已送达过直接跳过。 */
    public synchronized boolean replayEvent(String eventKey) {
        if (!messagingEnabled || !notificationAvailable) return false;
        if (deliveredEvents.contains(eventKey)) return false;
        Notification n = notifications.get(eventKey);
        if (n == null) throw new IllegalArgumentException("EVENT_NOT_FOUND");
        notifications.put(eventKey, new Notification(n.eventKey(), n.kind(), n.taskId(), n.recipient(), n.resourceId(), "DELIVERED"));
        deliveredEvents.add(eventKey);
        // 单事件重放成功后同步移出待发队列，避免 queuedCount 保留过期计数
        queued.remove(eventKey);
        return true;
    }

    /** 通知链接打开：链接不携带授权，必须按当前访问权重新校验。 */
    public synchronized LinkResult openNotificationLink(String eventKey, String userId) {
        Notification n = notifications.get(eventKey);
        if (n == null) return new LinkResult(false, "EVENT_NOT_FOUND");
        if (blank(userId)) return new LinkResult(false, "ACCESS_DENIED");
        Task task = tasks.get(n.taskId());
        if (task == null) return new LinkResult(false, "ACCESS_DENIED");
        boolean allowed = accessByUser.getOrDefault(userId, Set.of()).contains(task.resourceId());
        return allowed ? new LinkResult(true, "ACCESS_GRANTED") : new LinkResult(false, "ACCESS_DENIED");
    }

    public synchronized Task task(String taskId) { return tasks.get(taskId); }

    public synchronized List<Notification> notifications() { return List.copyOf(notifications.values()); }

    public synchronized int queuedCount() { return queued.size(); }

    public synchronized int deliveredCount() { return deliveredEvents.size(); }

    private void emit(Notification n) {
        if (!messagingEnabled) return;
        notifications.putIfAbsent(n.eventKey(), n);
        if (deliveredEvents.contains(n.eventKey())) return;
        if (!notificationAvailable) {
            notifications.put(n.eventKey(), new Notification(n.eventKey(), n.kind(), n.taskId(), n.recipient(), n.resourceId(), "QUEUED"));
            if (!queued.contains(n.eventKey())) queued.add(n.eventKey());
            return;
        }
        notifications.put(n.eventKey(), new Notification(n.eventKey(), n.kind(), n.taskId(), n.recipient(), n.resourceId(), "DELIVERED"));
        deliveredEvents.add(n.eventKey());
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
