package hh.jobs.domain;

import hh.jobs.application.JobOpsService;
import hh.jobs.application.JobOpsService.EffectPort;
import hh.jobs.application.JobOpsService.JobRecord;
import hh.jobs.application.JobOpsService.JobRepository;
import hh.jobs.application.JobOpsService.ScheduleRepository;
import hh.jobs.domain.Schedule.Action;
import hh.jobs.domain.Schedule.HistoryRow;
import hh.jobs.domain.Schedule.Kind;
import hh.jobs.domain.Schedule.MissedPolicy;
import hh.jobs.domain.Schedule.ScheduleException;
import hh.jobs.domain.Schedule.Trigger;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** S07 调度聚合与应用服务验收用例：可注入时钟、幂等触发键、错过策略、暂停恢复、拒绝场景。 */
class ScheduleS07Test {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");

    /** 测试用内存作业仓储：compareAndSet 校验代次与版本，旧代次写入零生效。 */
    static final class InMemoryJobRepository implements JobRepository {
        private final Map<String, JobRecord> records = new LinkedHashMap<>();

        @Override
        public Optional<JobRecord> find(String tenantId, String jobId) {
            JobRecord record = records.get(tenantId + ":" + jobId);
            return Optional.ofNullable(record);
        }

        @Override
        public List<JobRecord> list(String tenantId) {
            List<JobRecord> result = new ArrayList<>();
            for (JobRecord record : records.values()) {
                if (record.tenantId().equals(tenantId)) {
                    result.add(record);
                }
            }
            return result;
        }

        @Override
        public boolean compareAndSet(String jobId, long expectedGeneration, int expectedVersion, JobRecord next) {
            String key = next.tenantId() + ":" + jobId;
            JobRecord existing = records.get(key);
            if (existing == null) {
                if (expectedGeneration != 0 || expectedVersion != 0) {
                    return false;
                }
                records.put(key, next);
                return true;
            }
            if (existing.generation() != expectedGeneration || existing.version() != expectedVersion) {
                return false;
            }
            records.put(key, next);
            return true;
        }

        void seed(JobRecord record) {
            records.put(record.tenantId() + ":" + record.jobId(), record);
        }
    }

    /** 测试用内存计划仓储：按租户隔离，保存时校验期望版本。 */
    static final class InMemoryScheduleRepository implements ScheduleRepository {
        private final Map<String, Schedule> plans = new LinkedHashMap<>();

        @Override
        public Optional<Schedule> find(String tenantId, String planId) {
            return Optional.ofNullable(plans.get(tenantId + ":" + planId));
        }

        @Override
        public List<Schedule> list(String tenantId) {
            List<Schedule> result = new ArrayList<>();
            for (Schedule schedule : plans.values()) {
                if (schedule.tenantId().equals(tenantId)) {
                    result.add(schedule);
                }
            }
            return result;
        }

        @Override
        public List<Schedule> listAll() {
            return new ArrayList<>(plans.values());
        }

        @Override
        public void save(Schedule schedule, int expectedVersion) {
            if (schedule.version() <= expectedVersion) {
                throw new ScheduleException("VERSION_CONFLICT");
            }
            plans.put(schedule.tenantId() + ":" + schedule.planId(), schedule);
        }
    }

    /** 可切换结果的外部效果端口，用于验证结果未知先对账。 */
    static final class StubEffectPort implements EffectPort {
        final Map<String, Lookup> lookups = new LinkedHashMap<>();

        @Override
        public Lookup lookup(String action, String idemKey) {
            return lookups.getOrDefault(action + ":" + idemKey, new Lookup("UNKNOWN", null, "效果未知，需对账"));
        }
    }

    private static ScheduleException expectReason(String reason, org.junit.jupiter.api.function.Executable call) {
        ScheduleException error = assertThrows(ScheduleException.class, call);
        assertEquals(reason, error.reason());
        return error;
    }

    @Test
    void s07Ac01SamePlanAndTimePointProducesSingleJob() {
        Schedule plan = Schedule.create("T1", "plan1", Kind.PERIODIC, "EVERY:60", "Asia/Shanghai", T0, MissedPolicy.SKIP);
        Schedule.TickResult first = plan.tick(T0);
        assertEquals(1, first.created().size());
        assertEquals("plan1@" + T0.getEpochSecond(), first.created().get(0).triggerKey());
        assertEquals(T0.plusSeconds(60), first.nextAt());
        // 同一时间点重复推进不产生第二个实例
        Schedule.TickResult again = plan.tick(T0);
        assertTrue(again.created().isEmpty());
        assertEquals(1, plan.history("T1").size());
        assertEquals("Asia/Shanghai", plan.view().zone());
    }

    @Test
    void s07Ac01ClockCrossTwoTriggerPointsSkipDoesNotCatchUp() {
        Schedule plan = Schedule.create("T1", "plan2", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.SKIP);
        // 注入时钟越过 T0、T0+60、T0+120 三个触发点，SKIP 不补跑
        Schedule.TickResult skipped = plan.tick(T0.plusSeconds(130));
        assertTrue(skipped.created().isEmpty());
        assertEquals(T0.plusSeconds(180), skipped.nextAt());
        assertTrue(plan.history("T1").isEmpty());
        // 到达下一个触发点才创建一次
        Schedule.TickResult due = plan.tick(T0.plusSeconds(180));
        assertEquals(1, due.created().size());
        assertEquals("plan2@" + T0.plusSeconds(180).getEpochSecond(), due.created().get(0).triggerKey());
    }

    @Test
    void s07Ac01OncePolicyCatchesUpAtMostOnce() {
        Schedule plan = Schedule.create("T1", "plan3", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.ONCE);
        Schedule.TickResult caught = plan.tick(T0.plusSeconds(130));
        // ONCE 只补一次，且只取最近一个错过时间点
        assertEquals(1, caught.created().size());
        assertEquals(T0.plusSeconds(120), caught.created().get(0).slot());
        assertEquals(T0.plusSeconds(180), caught.nextAt());
        assertTrue(plan.tick(T0.plusSeconds(130)).created().isEmpty());
        assertEquals(1, plan.history("T1").size());
        // 一次性计划到期只产生一个实例，之后 next_at 置空
        Schedule once = Schedule.create("T1", "plan4", Kind.ONCE, "ONCE", "UTC", T0, MissedPolicy.SKIP);
        Schedule.TickResult fired = once.tick(T0.plusSeconds(1000));
        assertEquals(1, fired.created().size());
        assertNull(fired.nextAt());
        assertTrue(once.tick(T0.plusSeconds(2000)).created().isEmpty());
    }

    @Test
    void s07Ac01PauseStopsNewJobsAndResumeFollowsPolicy() {
        Schedule skipPlan = Schedule.create("T1", "plan5", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.SKIP);
        skipPlan.pause(skipPlan.version());
        Schedule.TickResult whilePaused = skipPlan.tick(T0.plusSeconds(300));
        assertTrue(whilePaused.created().isEmpty());
        assertTrue(skipPlan.history("T1").isEmpty());
        Schedule.TickResult resumedSkip = skipPlan.resume(T0.plusSeconds(300), skipPlan.version());
        assertTrue(resumedSkip.created().isEmpty());
        assertEquals(T0.plusSeconds(360), resumedSkip.nextAt());

        Schedule oncePlan = Schedule.create("T1", "plan6", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.ONCE);
        oncePlan.pause(oncePlan.version());
        assertTrue(oncePlan.tick(T0.plusSeconds(130)).created().isEmpty());
        Schedule.TickResult resumedOnce = oncePlan.resume(T0.plusSeconds(130), oncePlan.version());
        assertEquals(1, resumedOnce.created().size());
        assertEquals(T0.plusSeconds(120), resumedOnce.created().get(0).slot());
    }

    @Test
    void s07Ac01ManualTriggerRequiresReceiptAndOpsListShowsLeaseInfo() {
        InMemoryJobRepository jobRepo = new InMemoryJobRepository();
        InMemoryScheduleRepository planRepo = new InMemoryScheduleRepository();
        StubEffectPort effects = new StubEffectPort();
        JobOpsService service = new JobOpsService(jobRepo, planRepo, effects, Clock.fixed(T0, ZoneOffset.UTC));
        Schedule plan = Schedule.create("T1", "plan7", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.SKIP);
        planRepo.save(plan, 0);
        planRepo.save(plan, 0);
        planRepo.plans.put("T1:plan7", plan);

        Map<String, Object> first = service.updateSchedule("T1", "operator", "plan7", Action.TRIGGER, plan.version(),
                null, null, null, null, null, T0);
        assertEquals(1, first.get("triggers"));
        // 上次手动触发回执未知，拒绝再次触发
        expectReason("RECEIPT_REQUIRED", () -> service.updateSchedule("T1", "operator", "plan7", Action.TRIGGER,
                plan.version(), null, null, null, null, null, T0.plusSeconds(1)));
        effects.lookups.put("schedule-trigger:" + plan.lastManualTriggerKey(), new EffectPort.Lookup("SUCCEEDED", "ref-1", null));
        Map<String, Object> second = service.updateSchedule("T1", "operator", "plan7", Action.TRIGGER, plan.version(),
                null, null, null, null, null, T0.plusSeconds(2));
        assertEquals(1, second.get("triggers"));

        // 运维列表展示持有者、当前执行代次、最后续租、重试与结果未知原因
        jobRepo.seed(new JobRecord("T1", "job-ops-1", "UNKNOWN", "summary", 3, "team1", 2, 5, T0, T0,
                "workerA", T0.plusSeconds(10), "外部结果未知", "plan7@1"));
        Map<String, Object> listed = service.listJobs("T1", "job-ops-1", 1, 20, "req-1");
        @SuppressWarnings("unchecked")
        Map<String, Object> item = ((List<Map<String, Object>>) listed.get("items")).get(0);
        assertEquals("workerA", item.get("lease_owner"));
        assertEquals(3L, item.get("generation"));
        assertEquals("2027-01-01T00:00:10Z", item.get("last_renewed"));
        assertEquals(2, item.get("attempts"));
        assertEquals("外部结果未知", item.get("unknown_reason"));
        Map<String, Object> schedules = service.listSchedules("T1", "plan7", 1, 20, "req-2");
        assertEquals(1, ((List<?>) schedules.get("plans")).size());
        assertEquals(3, schedules.get("total"));
    }

    @Test
    void s07Ac02InvalidExpressionAndZoneRejected() {
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:0", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:59", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:abc", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "CRON * * *", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:9999999999", "UTC", T0, MissedPolicy.SKIP));
        expectReason("INVALID_ZONE", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:60", "Mars/Base", T0, MissedPolicy.SKIP));
        expectReason("INVALID_FIRST_RUN", () -> Schedule.create("T1", "p", Kind.ONCE, "ONCE", "UTC", null, MissedPolicy.SKIP));
    }

    @Test
    void s07Ac02CrossTenantHistoryRejected() {
        Schedule plan = Schedule.create("T1", "plan8", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.ONCE);
        plan.tick(T0.plusSeconds(65));
        List<HistoryRow> history = plan.history("T1");
        assertEquals(1, history.size());
        expectReason("CROSS_TENANT_HISTORY", () -> plan.history("T2"));
        InMemoryScheduleRepository planRepo = new InMemoryScheduleRepository();
        planRepo.plans.put("T1:plan8", plan);
        JobOpsService service = new JobOpsService(new InMemoryJobRepository(), planRepo, new StubEffectPort(),
                Clock.fixed(T0, ZoneOffset.UTC));
        expectReason("PLAN_NOT_FOUND", () -> service.history("T2", "plan8"));
    }

    @Test
    void s07Ac02UnauthorizedRetryAndCancelRejectedWithoutMutation() {
        InMemoryJobRepository jobRepo = new InMemoryJobRepository();
        JobRecord record = new JobRecord("T1", "job-1", "FAILED", "summary", 2, "team1", 1, 2, T0, T0,
                null, null, null, "plan@1");
        jobRepo.seed(record);
        JobOpsService service = new JobOpsService(jobRepo, new InMemoryScheduleRepository(), new StubEffectPort(),
                Clock.fixed(T0, ZoneOffset.UTC));
        expectReason("FORBIDDEN_RETRY", () -> service.retryJob("T1", "member", "job-1", 2));
        expectReason("FORBIDDEN_CANCEL", () -> service.cancelJob("T1", "member", "job-1", 2, 2, "x"));
        expectReason("JOB_NOT_FOUND", () -> service.cancelJob("T2", "admin", "job-1", 2, 2, "x"));
        assertEquals(record, jobRepo.find("T1", "job-1").orElseThrow());
    }

    @Test
    void s07Ac02InfiniteCatchUpAndTooDenseExpressionRejected() {
        // 过密表达式（每秒/低于最小间隔）直接拒绝，避免无界补跑
        expectReason("INVALID_EXPRESSION", () -> Schedule.create("T1", "p", Kind.PERIODIC, "EVERY:1", "UTC", T0, MissedPolicy.ONCE));
        Schedule plan = Schedule.create("T1", "plan9", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.ONCE);
        // 时钟跳跃一年，ONCE 仍只产生 1 个实例，不循环补跑
        Instant farFuture = T0.plusSeconds(365L * 24 * 3600);
        Schedule.TickResult result = plan.tick(farFuture);
        assertEquals(1, result.created().size());
        assertEquals(1, plan.history("T1").size());
        assertTrue(result.nextAt().isAfter(farFuture));
    }

    @Test
    void s07Ac02StaleGenerationAndOldVersionRejected() {
        Schedule plan = Schedule.create("T1", "plan10", Kind.PERIODIC, "EVERY:60", "UTC", T0, MissedPolicy.SKIP);
        expectReason("STALE_GENERATION", () -> plan.cancelGeneration(99, plan.version()));
        expectReason("VERSION_CONFLICT", () -> plan.pause(99));
        expectReason("VERSION_CONFLICT", () -> plan.update(Action.SAVE, 99, Kind.PERIODIC, "EVERY:120", "UTC",
                T0.plusSeconds(120), MissedPolicy.SKIP));
        long generation = plan.cancelGeneration(1, plan.version());
        assertEquals(2, generation);
        expectReason("STALE_GENERATION", () -> plan.cancelGeneration(1, plan.version()));
    }

    @Test
    void s07Ac02UnknownResultMustReconcileBeforeRetry() {
        InMemoryJobRepository jobRepo = new InMemoryJobRepository();
        StubEffectPort effects = new StubEffectPort();
        JobRecord record = new JobRecord("T1", "job-u1", "UNKNOWN", "summary", 1, "team1", 1, 1, T0, T0,
                "workerA", T0, "外部结果未知", "plan@1");
        jobRepo.seed(record);
        JobOpsService service = new JobOpsService(jobRepo, new InMemoryScheduleRepository(), effects,
                Clock.fixed(T0, ZoneOffset.UTC));
        Map<String, Object> lookup = service.lookupResult("T1", "summary", "idem-1");
        assertEquals("UNKNOWN", lookup.get("status"));
        assertNotNull(lookup.get("unknown_reason"));
        // 结果未知时拒绝重跑，记录不被改写
        expectReason("UNKNOWN_RESULT_RECONCILE_FIRST", () -> service.retryJob("T1", "operator", "job-u1", 1));
        assertEquals("UNKNOWN", jobRepo.find("T1", "job-u1").orElseThrow().status());
        // 对账为失败后允许重跑，代次与尝试次数递增
        effects.lookups.put("job-result:job-u1:1", new EffectPort.Lookup("FAILED", null, null));
        Map<String, Object> retried = service.retryJob("T1", "operator", "job-u1", 1);
        assertEquals("QUEUED", retried.get("status"));
        assertEquals(2L, retried.get("generation"));
        assertEquals(2, retried.get("attempts"));
        // 旧代次再次重跑被拒
        expectReason("STALE_GENERATION", () -> service.retryJob("T1", "operator", "job-u1", 1));
    }
}
