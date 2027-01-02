package hh.runtime.application;

import hh.runtime.domain.ActorEligibility;
import hh.runtime.domain.ApprovalInstance;
import hh.runtime.domain.ApprovalInstanceRepository;
import hh.runtime.domain.DecideResult;
import hh.runtime.domain.DefinitionReader;
import hh.runtime.domain.ObjectRef;
import hh.runtime.domain.Step;

import java.time.Clock;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * M05 应用层：编排发起、办理与查询。仓储与时钟在此注入，领域对象保持纯业务。
 * 幂等：相同请求标识重放返回已记录结果，不产生新变更（同序号重复事件不重复生效）；
 * 并发：同一实例的办理按实例级锁串行化，配合期望版本保证并发只有一个胜者。
 */
public final class RuntimeApprovalService {
    private final ApprovalInstanceRepository repository;
    private final DefinitionReader definitions;
    private final ActorEligibility eligibility;
    private final Clock clock;
    /** 幂等结果缓存：instanceId|requestId → 首次成功结果（发起或办理）。 */
    private final Map<String, Object> idempotency = new ConcurrentHashMap<>();
    /** 实例级锁，保证同实例办理串行。 */
    private final ConcurrentHashMap<String, Object> locks = new ConcurrentHashMap<>();

    public RuntimeApprovalService(ApprovalInstanceRepository repository, DefinitionReader definitions,
                                  ActorEligibility eligibility, Clock clock) {
        if (repository == null || definitions == null || eligibility == null || clock == null) {
            throw new IllegalArgumentException("INVALID_DEPENDENCY");
        }
        this.repository = repository;
        this.definitions = definitions;
        this.eligibility = eligibility;
        this.clock = clock;
    }

    /** API-064 按版本发起：以调用方对象引用发起，实例固定到指定定义版本。相同请求幂等。 */
    public synchronized StartResult start(String requestId, String definitionId, int definitionVersion,
                                          ObjectRef objectRef, String businessKey,
                                          String tenantId, String applicantId) {
        requireRequestId(requestId);
        if (objectRef == null || applicantId == null || applicantId.isBlank()
                || tenantId == null || tenantId.isBlank()) {
            throw new ApprovalInstance.ApprovalException("INVALID_INPUT");
        }
        // 幂等键按租户隔离，避免不同租户使用相同 requestId 时命中彼此结果
        String key = "start|" + tenantId + "|" + requestId;
        Object replayed = idempotency.get(key);
        if (replayed instanceof StartResult cached) {
            return cached;
        }
        DefinitionReader.Revision revision = definitions.byRevision(definitionId, definitionVersion);
        if (revision.steps().isEmpty()) throw new ApprovalInstance.ApprovalException("NO_EFFECTIVE_VERSION");
        String instanceId = "approval-" + UUID.randomUUID();
        ApprovalInstance instance = new ApprovalInstance(instanceId, tenantId, definitionId, definitionVersion,
                objectRef, businessKey, applicantId, revision.steps());
        repository.save(instance, 0);
        StartResult result = new StartResult(instanceId, definitionVersion);
        idempotency.put(key, result);
        return result;
    }

    /** API-067 办理当前节点。拒绝抛领域异常（聚合不变），成功结果按请求标识幂等重放。 */
    public DecideResult act(String requestId, String instanceId, int step, String actor,
                            ApprovalInstance.Action action, String reason, int expectedVersion) {
        requireRequestId(requestId);
        String key = instanceId + "|" + requestId;
        Object replayed = idempotency.get(key);
        if (replayed instanceof DecideResult cached) {
            return cached;
        }
        synchronized (lockFor(instanceId)) {
            // 取得实例锁后再次检查幂等缓存，避免同一请求并发进入时第二个请求重复办理
            Object replayInsideLock = idempotency.get(key);
            if (replayInsideLock instanceof DecideResult cachedInside) {
                return cachedInside;
            }
            ApprovalInstance instance = repository.find(instanceId);
            DecideResult result = instance.decide(step, actor, action, reason, expectedVersion, eligibility, clock);
            repository.save(instance, expectedVersion);
            idempotency.put(key, result);
            return result;
        }
    }

    /** API-065 view=TODO：本人待办（当前节点登记审批人且实例未终态）。 */
    public List<ApprovalInstance> todo(String actorId) {
        List<ApprovalInstance> items = new ArrayList<>();
        for (ApprovalInstance instance : repository.findAll()) {
            if (instance.isTodoFor(actorId)) items.add(instance);
        }
        return items;
    }

    /** API-065 view=MINE：本人发起的申请。 */
    public List<ApprovalInstance> mine(String actorId) {
        List<ApprovalInstance> items = new ArrayList<>();
        for (ApprovalInstance instance : repository.findAll()) {
            if (instance.isMine(actorId)) items.add(instance);
        }
        return items;
    }

    /** API-066 审批历史：只读，返回历史与已发布动作清单。 */
    public HistoryView history(String instanceId) {
        ApprovalInstance instance = repository.find(instanceId);
        List<String> actions = instance.history().stream().map(ApprovalInstance.HistoryEntry::action).toList();
        return new HistoryView(instance.history(), actions, instance.version());
    }

    private Object lockFor(String instanceId) {
        return locks.computeIfAbsent(instanceId, k -> new Object());
    }

    private static void requireRequestId(String requestId) {
        if (requestId == null || requestId.isBlank()) {
            throw new ApprovalInstance.ApprovalException("IDEMPOTENCY_KEY_REQUIRED");
        }
    }

    /** API-064 返回：实例标识与固定定义版本。 */
    public record StartResult(String instanceId, int definitionVersion) {
    }

    /** API-066 返回：历史条目、动作清单与当前版本。 */
    public record HistoryView(List<ApprovalInstance.HistoryEntry> steps, List<String> actions, int version) {
        public HistoryView {
            steps = steps == null ? List.of() : List.copyOf(steps);
            actions = actions == null ? List.of() : List.copyOf(actions);
        }
    }
}
