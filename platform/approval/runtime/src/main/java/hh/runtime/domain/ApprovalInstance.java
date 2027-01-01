package hh.runtime.domain;

import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/**
 * M05 聚合根：审批实例。发起时按版本固化定义节点（固定发布版），办理按期望版本乐观并发控制，
 * 拒绝路径零写入；终态事件仅发布一次，任何拒绝（自审、代办、越权撤回、终态再写、资格关闭）不产生成功事件。
 */
public final class ApprovalInstance {
    public static final class ApprovalException extends RuntimeException {
        private final String reason;
        public ApprovalException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public enum Status { ACTIVE, APPROVED, REJECTED, WITHDRAWN }

    public enum Action { APPROVE, REJECT, WITHDRAW }

    /** 历史条目：只追加，seq 全局递增，回溯不覆写。 */
    public record HistoryEntry(int step, String action, String actorId, String reason,
                               Instant occurredAt, int seq) {
    }

    private final String instanceId;
    private final String tenantId;
    private final String definitionId;
    private final int definitionVersion;
    private final ObjectRef objectRef;
    private final String businessKey;
    private final String applicantId;
    private final List<Step> steps;
    private final List<HistoryEntry> history = new ArrayList<>();
    private final List<String> domainEvents = new ArrayList<>();

    private Status status = Status.ACTIVE;
    private int currentStep = 1;
    private int version = 1;
    private boolean terminalEventEmitted = false;

    public ApprovalInstance(String instanceId, String tenantId, String definitionId, int definitionVersion,
                            ObjectRef objectRef, String businessKey, String applicantId, List<Step> steps) {
        if (instanceId == null || instanceId.isBlank() || tenantId == null || tenantId.isBlank()
                || definitionId == null || definitionId.isBlank() || definitionVersion < 1
                || objectRef == null || applicantId == null || applicantId.isBlank()
                || steps == null || steps.isEmpty()) {
            throw new ApprovalException("INVALID_INPUT");
        }
        // 节点序号必须连续，保证当前节点唯一
        for (int i = 0; i < steps.size(); i++) {
            if (steps.get(i).number() != i + 1) throw new ApprovalException("INVALID_STEPS");
        }
        this.instanceId = instanceId;
        this.tenantId = tenantId;
        this.definitionId = definitionId;
        this.definitionVersion = definitionVersion;
        this.objectRef = objectRef;
        this.businessKey = businessKey == null ? "" : businessKey;
        this.applicantId = applicantId;
        this.steps = List.copyOf(steps);
    }

    /**
     * 办理当前节点：instance_id, step, version → 结论及事件。
     * 全部校验通过后才写入；任何拒绝抛异常且聚合状态不变。
     */
    public DecideResult decide(int step, String actor, Action action, String reason,
                               int expectedVersion, ActorEligibility eligibility, Clock clock) {
        if (actor == null || actor.isBlank() || action == null || eligibility == null || clock == null) {
            throw new ApprovalException("INVALID_INPUT");
        }
        if (reason == null || reason.isBlank()) throw new ApprovalException("REASON_REQUIRED");
        if (status != Status.ACTIVE) throw new ApprovalException("TERMINAL_IMMUTABLE");
        if (expectedVersion != version) throw new ApprovalException("VERSION_CONFLICT");

        if (action == Action.WITHDRAW) {
            // 撤回不绑定当前节点：仅限申请人且首节点尚未办理
            return withdraw(actor);
        }
        if (step != currentStep) throw new ApprovalException("STEP_MISMATCH");
        ActorRule rule = steps.get(currentStep - 1).rule(applicantId);
        // 未登记审批人＝代替他人处理，拒绝
        if (!rule.isApprover(actor)) throw new ApprovalException("NOT_AUTHORIZED");
        // 自审拒绝：申请人不得办理本人实例（身份规则优先于资格判定）
        if (rule.isSelfReview(actor)) throw new ApprovalException("SELF_REVIEW");
        // 资格关闭拒绝：节点不推进，不产生事件
        if (!eligibility.current(actor)) throw new ApprovalException("ACTOR_INACTIVE");

        appendHistory(action.name(), actor, reason, clock);
        if (action == Action.REJECT) {
            return conclude(Status.REJECTED);
        }
        if (currentStep == steps.size()) {
            return conclude(Status.APPROVED);
        }
        // 通过且未到最后节点：推进到下一节点
        currentStep++;
        version++;
        return new DecideResult.NextStep(instanceId, currentStep, version);
    }

    /** 撤回仅限申请人且首节点尚未办理；越权撤回拒绝。 */
    private DecideResult withdraw(String actor) {
        if (!actor.equals(applicantId)) throw new ApprovalException("WITHDRAW_FORBIDDEN");
        if (currentStep != 1 || !history.isEmpty()) throw new ApprovalException("WITHDRAW_FORBIDDEN");
        return conclude(Status.WITHDRAWN);
    }

    private void appendHistory(String action, String actor, String reason, Clock clock) {
        history.add(new HistoryEntry(currentStep, action, actor, reason, Instant.now(clock), history.size() + 1));
    }

    /** 进入终态：版本递增，终态事件仅发布一次。 */
    private DecideResult conclude(Status finalStatus) {
        status = finalStatus;
        version++;
        if (!terminalEventEmitted) {
            domainEvents.add("APPROVAL_CONCLUDED:" + instanceId + ":" + finalStatus.name());
            terminalEventEmitted = true;
        }
        return new DecideResult.ApprovalConcluded(instanceId, finalStatus.name(), version, instanceId + "#concluded");
    }

    // ---- 只读查询 ----

    public String instanceId() { return instanceId; }
    public String tenantId() { return tenantId; }
    public String definitionId() { return definitionId; }
    public int definitionVersion() { return definitionVersion; }
    public ObjectRef objectRef() { return objectRef; }
    public String businessKey() { return businessKey; }
    public String applicantId() { return applicantId; }
    public Status status() { return status; }
    public int currentStep() { return currentStep; }
    public int version() { return version; }
    public List<Step> steps() { return steps; }
    public List<HistoryEntry> history() { return List.copyOf(history); }
    public List<String> domainEvents() { return List.copyOf(domainEvents); }

    /** 当前节点是否由该主体可办理（待办判定），仅 ACTIVE 且登记在名单中。 */
    public boolean isTodoFor(String actorId) {
        return status == Status.ACTIVE && Objects.equals(steps.get(currentStep - 1).rule(applicantId).isApprover(actorId), true);
    }

    /** 是否为申请人本人的申请（MINE 视图）。 */
    public boolean isMine(String actorId) {
        return actorId != null && actorId.equals(applicantId);
    }
}
