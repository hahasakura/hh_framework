package hh.runtime.domain;

import static org.junit.jupiter.api.Assertions.*;

import hh.runtime.application.RuntimeApprovalService;
import hh.runtime.application.RuntimeApprovalService.StartResult;
import hh.runtime.domain.ApprovalInstance.Action;
import hh.runtime.domain.ApprovalInstance.ApprovalException;
import hh.runtime.domain.ApprovalInstance.HistoryEntry;
import hh.runtime.domain.ApprovalInstance.Status;
import hh.runtime.domain.DecideResult.ApprovalConcluded;
import hh.runtime.domain.DecideResult.NextStep;
import hh.runtime.domain.DefinitionReader.Revision;

import java.time.Clock;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/**
 * M05 纯规则测试：两级定义 v1/v2、两名审批人、同序号重复事件夹具。
 * 覆盖旧实例依原定义、幂等重放、并发唯一胜者、自审/代办/越权撤回/终态再写拒绝、
 * Q-28 停节点恢复推进一次、EC332 关闭-重授权-拒绝不推进。
 */
class RuntimeApprovalServiceTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");
    private static final String TENANT = "T1";

    private InMemoryApprovalInstanceRepository repository;
    private Map<String, Map<Integer, List<Step>>> definitions;
    private Set<String> eligible;
    private RuntimeApprovalService service;

    @BeforeEach
    void setUp() {
        repository = new InMemoryApprovalInstanceRepository();
        definitions = new HashMap<>();
        eligible = ConcurrentHashMap.newKeySet();
        eligible.add("u1");
        eligible.add("u2");
        eligible.add("u3");
        service = new RuntimeApprovalService(repository, this::readRevision, this::isEligible,
                Clock.fixed(T0, java.time.ZoneOffset.UTC));
        // 两级定义 v1：节点1 审批人 u1，节点2 审批人 u2（可加 u3 构造双人竞争）
        definitions.put("def1", new HashMap<>(Map.of(1, List.of(
                new Step(1, "n1", List.of("u1")),
                new Step(2, "n2", List.of("u2"))))));
    }

    private boolean isEligible(String actorId) {
        return eligible.contains(actorId);
    }

    private Revision readRevision(String definitionId, int version) {
        List<Step> steps = definitions.getOrDefault(definitionId, Map.of()).get(version);
        if (steps == null) throw new ApprovalException("VERSION_NOT_FOUND");
        return new Revision(definitionId, version, steps);
    }

    private StartResult start(String applicant, String requestId) {
        return service.start(requestId, "def1", 1, new ObjectRef("doc1"), "sample1", TENANT, applicant);
    }

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (ApprovalException e) {
            assertEquals(expected, e.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01OldInstanceUsesPinnedDefinitionIdempotentReplaySingleTerminalEvent() {
        // 两级定义 v2：节点2 审批人换成 u3，验证旧实例仍依原定义 v1 完成
        definitions.get("def1").put(2, List.of(new Step(1, "n1", List.of("u1")),
                new Step(2, "n2", List.of("u3"))));
        StartResult started = start("a", "req-1");
        assertEquals(1, started.definitionVersion());

        NextStep advance = (NextStep) service.act("req-2", started.instanceId(), 1, "u1",
                Action.APPROVE, "节点1通过", 1);
        assertEquals(2, advance.step());

        // u3 是 v2 节点2 审批人，但实例固定 v1 → 代替他人处理拒绝，节点不推进
        assertReason("NOT_AUTHORIZED", () -> service.act("req-3", started.instanceId(), 2, "u3",
                Action.APPROVE, "越权代办", 2));

        ApprovalConcluded concluded = (ApprovalConcluded) service.act("req-4", started.instanceId(), 2, "u2",
                Action.APPROVE, "节点2通过", 2);
        assertEquals("APPROVED", concluded.status());
        assertEquals(1, repository.find(started.instanceId()).domainEvents().size());

        // 相同请求幂等：同序号重复事件重放返回已记录结果，不产生新变更
        DecideResult replayed = service.act("req-2", started.instanceId(), 1, "u1",
                Action.APPROVE, "节点1通过", 1);
        assertEquals(advance, replayed);
        ApprovalInstance instance = repository.find(started.instanceId());
        assertEquals(3, instance.version());
        assertEquals(1, instance.domainEvents().size());
        // 终态再写拒绝
        assertReason("TERMINAL_IMMUTABLE", () -> service.act("req-5", started.instanceId(), 2, "u2",
                Action.REJECT, "终态再写", 3));
        assertEquals(1, instance.domainEvents().size());
    }

    @Test
    void ac01ConcurrentApproveAndRejectOnlyOneWinnerOneTerminalEvent() throws Exception {
        // 双人竞争节点：节点2 审批人 u2/u3，屏障同步发起通过与驳回
        definitions.get("def1").put(1, List.of(new Step(1, "n1", List.of("u1")),
                new Step(2, "n2", List.of("u2", "u3"))));
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);

        int threads = 2;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch barrier = new CountDownLatch(threads);
        AtomicReference<DecideResult> winner = new AtomicReference<>();
        AtomicReference<String> loserReason = new AtomicReference<>();
        for (int i = 0; i < threads; i++) {
            final String actor = i == 0 ? "u2" : "u3";
            final Action action = i == 0 ? Action.APPROVE : Action.REJECT;
            pool.submit(() -> {
                barrier.countDown();
                try {
                    barrier.await();
                    winner.set(service.act("req-race-" + actor, started.instanceId(), 2, actor,
                            action, "竞争办理", 2));
                } catch (ApprovalException e) {
                    loserReason.set(e.reason());
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
        }
        pool.shutdown();
        assertTrue(pool.awaitTermination(10, TimeUnit.SECONDS));
        assertNotNull(winner.get(), "并发办理必须恰有一方成功");
        assertNotNull(loserReason.get(), "另一方必须冲突或读到终态");
        ApprovalInstance instance = repository.find(started.instanceId());
        assertNotEquals(Status.ACTIVE, instance.status());
        // 终态事件仅一条
        assertEquals(1, instance.domainEvents().size());
        assertTrue(winner.get() instanceof ApprovalConcluded);
    }

    @Test
    void ac02SelfReviewSubstituteAndUnauthorizedWithdrawRejectedWithoutSideEffects() {
        // 申请人同时在审批人名单中，验证自审拒绝优先且零写入
        definitions.get("def1").put(1, List.of(new Step(1, "n1", List.of("u1", "a")),
                new Step(2, "n2", List.of("u2"))));
        StartResult started = start("a", "req-1");
        assertReason("SELF_REVIEW", () -> service.act("req-2", started.instanceId(), 1, "a",
                Action.APPROVE, "自审", 1));
        ApprovalInstance instance = repository.find(started.instanceId());
        assertEquals(1, instance.version());
        assertEquals(0, instance.history().size());
        // 代替他人处理：非节点审批人办理拒绝
        assertReason("NOT_AUTHORIZED", () -> service.act("req-3", started.instanceId(), 1, "u3",
                Action.APPROVE, "代办", 1));
        // 越权撤回：非申请人撤回拒绝
        assertReason("WITHDRAW_FORBIDDEN", () -> service.act("req-4", started.instanceId(), 1, "u1",
                Action.WITHDRAW, "越权撤回", 1));
        assertEquals(0, instance.history().size());
        // 拒绝路径零事件
        assertEquals(0, instance.domainEvents().size());
        // 申请人首节点未办理前撤回成功
        ApprovalConcluded withdrawn = (ApprovalConcluded) service.act("req-5", started.instanceId(), 1, "a",
                Action.WITHDRAW, "申请人撤回", 1);
        assertEquals("WITHDRAWN", withdrawn.status());
        // 终态再写拒绝且不产生新事件
        assertReason("TERMINAL_IMMUTABLE", () -> service.act("req-6", started.instanceId(), 1, "u1",
                Action.APPROVE, "终态再写", 2));
        assertEquals(1, repository.find(started.instanceId()).domainEvents().size());
    }

    @Test
    void ac02WithdrawForbiddenAfterFirstNodeActedAndHistoryOnlyAppend() {
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);
        // 首节点已办理，申请人撤回拒绝
        assertReason("WITHDRAW_FORBIDDEN", () -> service.act("req-3", started.instanceId(), 1, "a",
                Action.WITHDRAW, "过期撤回", 2));
        // 历史只追加：拒绝不覆写已有条目
        List<HistoryEntry> history = repository.find(started.instanceId()).history();
        assertEquals(1, history.size());
        assertEquals("APPROVE", history.get(0).action());
        assertEquals(1, history.get(0).seq());
    }

    @Test
    void ec332Closed() {
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);
        // 待办可见后关闭资源（资格收回）
        eligible.remove("u2");
        assertTrue(service.todo("u2").stream().anyMatch(i -> i.instanceId().equals(started.instanceId())));
        assertReason("ACTOR_INACTIVE", () -> service.act("req-3", started.instanceId(), 2, "u2",
                Action.APPROVE, "资格关闭后提交", 2));
    }

    @Test
    void ec332Recheck() {
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);
        eligible.remove("u2");
        assertReason("ACTOR_INACTIVE", () -> service.act("req-3", started.instanceId(), 2, "u2",
                Action.APPROVE, "资格关闭后提交", 2));
        // 重新授权后重新判定，办理成功
        eligible.add("u2");
        ApprovalConcluded concluded = (ApprovalConcluded) service.act("req-4", started.instanceId(), 2, "u2",
                Action.APPROVE, "重新授权后提交", 2);
        assertEquals("APPROVED", concluded.status());
    }

    @Test
    void ec332NoAdvance() {
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);
        eligible.remove("u2");
        assertReason("ACTOR_INACTIVE", () -> service.act("req-3", started.instanceId(), 2, "u2",
                Action.APPROVE, "资格关闭后提交", 2));
        // 拒绝时节点不推进：仍停步骤2、版本不变、零终态事件
        ApprovalInstance instance = repository.find(started.instanceId());
        assertEquals(Status.ACTIVE, instance.status());
        assertEquals(2, instance.currentStep());
        assertEquals(2, instance.version());
        assertEquals(0, instance.domainEvents().size());
    }

    @Test
    void q28LastApproverInactiveStaysAtNodeThenRecoveryAdvancesExactlyOnce() {
        // 两级审批，第二步最后处理人失效：无资格时停在原节点，不自动通过，恢复前零终态事件
        StartResult started = start("a", "req-1");
        service.act("req-2", started.instanceId(), 1, "u1", Action.APPROVE, "节点1通过", 1);
        eligible.remove("u2");
        assertReason("ACTOR_INACTIVE", () -> service.act("req-3", started.instanceId(), 2, "u2",
                Action.APPROVE, "失效后提交", 2));
        assertEquals(0, repository.find(started.instanceId()).domainEvents().size());
        assertEquals(Status.ACTIVE, repository.find(started.instanceId()).status());
        // 恢复资格后重判并只推进一次：办理成功即终态，再次办理拒绝
        eligible.add("u2");
        ApprovalConcluded concluded = (ApprovalConcluded) service.act("req-4", started.instanceId(), 2, "u2",
                Action.APPROVE, "恢复后办理", 2);
        assertEquals("APPROVED", concluded.status());
        assertEquals(1, repository.find(started.instanceId()).domainEvents().size());
        assertReason("TERMINAL_IMMUTABLE", () -> service.act("req-5", started.instanceId(), 2, "u2",
                Action.APPROVE, "重复办理", 3));
        assertEquals(1, repository.find(started.instanceId()).domainEvents().size());
    }

    @Test
    void raceStaleExpectedVersionLoserGetsConflictAndZeroTerminalEvents() throws Exception {
        // 非终节点双人并发通过：一胜一 VERSION_CONFLICT，无终态事件
        definitions.get("def1").put(1, List.of(new Step(1, "n1", List.of("u1", "u3")),
                new Step(2, "n2", List.of("u2"))));
        StartResult started = start("a", "req-1");
        int threads = 2;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch barrier = new CountDownLatch(threads);
        AtomicReference<DecideResult> winner = new AtomicReference<>();
        AtomicReference<String> loserReason = new AtomicReference<>();
        for (int i = 0; i < threads; i++) {
            final String actor = i == 0 ? "u1" : "u3";
            pool.submit(() -> {
                barrier.countDown();
                try {
                    barrier.await();
                    winner.set(service.act("req-race2-" + actor, started.instanceId(), 1, actor,
                            Action.APPROVE, "并发通过", 1));
                } catch (ApprovalException e) {
                    loserReason.set(e.reason());
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
        }
        pool.shutdown();
        assertTrue(pool.awaitTermination(10, TimeUnit.SECONDS));
        assertNotNull(winner.get());
        assertEquals("VERSION_CONFLICT", loserReason.get());
        ApprovalInstance instance = repository.find(started.instanceId());
        assertEquals(Status.ACTIVE, instance.status());
        assertEquals(2, instance.currentStep());
        assertEquals(0, instance.domainEvents().size());
    }
}
