package hh.jobs.application;

import hh.jobs.domain.Schedule;
import hh.jobs.domain.Schedule.Action;
import hh.jobs.domain.Schedule.Kind;
import hh.jobs.domain.Schedule.MissedPolicy;
import hh.jobs.domain.Schedule.ScheduleException;
import hh.jobs.domain.Schedule.Trigger;

import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * S07 任务调度与运维应用服务：组合 Schedule 聚合与 Job 记录，
 * 写操作只经过聚合与仓储 compareAndSet，并校验权限、租户隔离与代次/版本；
 * 查询与 API-086 结果回执保持租户隔离，结果未知时先查原键、不重复执行。
 */
public final class JobOpsService {
    /** 作业运维视图记录（API-047）：包含持有者、当前执行代次、最后续租与结果未知原因。 */
    public record JobRecord(String tenantId, String jobId, String status, String handler, long generation,
                            String ownerId, int attempts, int version, Instant updatedAt, Instant createdAt,
                            String leaseOwner, Instant lastRenewed, String unknownReason, String triggerKey) {
        public Map<String, Object> toApiMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("job_id", jobId);
            map.put("status", status);
            map.put("handler", handler);
            map.put("generation", generation);
            map.put("owner_id", ownerId);
            map.put("attempts", attempts);
            map.put("version", version);
            map.put("updated_at", updatedAt == null ? null : updatedAt.toString());
            map.put("created_at", createdAt == null ? null : createdAt.toString());
            map.put("lease_owner", leaseOwner);
            map.put("last_renewed", lastRenewed == null ? null : lastRenewed.toString());
            map.put("unknown_reason", unknownReason);
            return map;
        }
    }

    /** 作业仓储协作端口：所有更新通过 compareAndSet 保证代次与版本一致，旧代次零写入。 */
    public interface JobRepository {
        Optional<JobRecord> find(String tenantId, String jobId);

        List<JobRecord> list(String tenantId);

        boolean compareAndSet(String jobId, long expectedGeneration, int expectedVersion, JobRecord next);
    }

    /** 计划仓储端口：保存时携带期望版本，旧版本不得覆盖。 */
    public interface ScheduleRepository {
        Optional<Schedule> find(String tenantId, String planId);

        List<Schedule> list(String tenantId);

        List<Schedule> listAll();

        void save(Schedule schedule, int expectedVersion);
    }

    /** 外部效果查询端口：未知结果必须按原键对账后再决定是否重试。 */
    public interface EffectPort {
        record Lookup(String status, String resultRef, String reason) {}

        Lookup lookup(String action, String idemKey);
    }

    private final JobRepository jobs;
    private final ScheduleRepository schedules;
    private final EffectPort effects;
    private final Clock clock;
    private final Map<String, EffectPort.Lookup> results = new LinkedHashMap<>();

    public JobOpsService(JobRepository jobs, ScheduleRepository schedules, EffectPort effects, Clock clock) {
        if (jobs == null || schedules == null || effects == null) {
            throw new ScheduleException("MALFORMED_WIRING");
        }
        this.jobs = jobs;
        this.schedules = schedules;
        this.effects = effects;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    /** API-047 查询作业列表：按租户隔离，支持 job_id 精确过滤与分页。 */
    public Map<String, Object> listJobs(String tenantId, String jobId, int page, int size, String requestId) {
        requireTenant(tenantId);
        List<JobRecord> matched = new ArrayList<>();
        for (JobRecord record : jobs.list(tenantId)) {
            if (!record.tenantId().equals(tenantId)) {
                continue;
            }
            if (jobId != null && !jobId.isBlank() && !record.jobId().equals(jobId)) {
                continue;
            }
            matched.add(record);
        }
        int p = Math.max(page, 1);
        int s = size < 1 ? 20 : Math.min(size, 100);
        int from = Math.min((p - 1) * s, matched.size());
        int to = Math.min(from + s, matched.size());
        List<Map<String, Object>> items = new ArrayList<>();
        for (JobRecord record : matched.subList(from, to)) {
            items.add(record.toApiMap());
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("items", items);
        payload.put("total", matched.size());
        payload.put("request_id", requestId == null || requestId.isBlank() ? "req" : requestId);
        return payload;
    }

    /** API-049 查询计划与关联作业：返回 plans、jobs 与版本。 */
    public Map<String, Object> listSchedules(String tenantId, String planId, int page, int size, String requestId) {
        requireTenant(tenantId);
        List<Map<String, Object>> plans = new ArrayList<>();
        for (Schedule schedule : schedules.list(tenantId)) {
            if (!schedule.tenantId().equals(tenantId)) {
                continue;
            }
            if (planId != null && !planId.isBlank() && !schedule.planId().equals(planId)) {
                continue;
            }
            Schedule.PlanView view = schedule.view();
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("plan_id", view.planId());
            row.put("kind", view.kind().name());
            row.put("expression", view.expression());
            row.put("zone", view.zone());
            row.put("next_at", view.nextAt() == null ? null : view.nextAt().toString());
            row.put("missed", view.missed().name());
            row.put("status", view.status().name());
            row.put("version", view.version());
            row.put("generation", view.generation());
            plans.add(row);
        }
        Map<String, Object> payload = listJobs(tenantId, null, page, size, requestId);
        payload.put("plans", plans);
        payload.put("version", plans.isEmpty() ? 1 : ((Number) plans.get(0).get("version")).intValue());
        return payload;
    }

    /** API-048 取消作业：校验权限、租户、代次与期望版本，旧代次拒绝且不改变状态。 */
    public Map<String, Object> cancelJob(String tenantId, String actorRole, String jobId, long generation,
                                         int expectedVersion, String reason) {
        requireTenant(tenantId);
        if (!canOperate(actorRole)) {
            throw new ScheduleException("FORBIDDEN_CANCEL");
        }
        JobRecord record = jobs.find(tenantId, jobId).orElseThrow(() -> new ScheduleException("JOB_NOT_FOUND"));
        if (!record.tenantId().equals(tenantId)) {
            throw new ScheduleException("CROSS_TENANT_JOB");
        }
        if (record.generation() != generation) {
            throw new ScheduleException("STALE_GENERATION");
        }
        if (record.version() != expectedVersion) {
            throw new ScheduleException("VERSION_CONFLICT");
        }
        if ("SUCCEEDED".equals(record.status()) || "FAILED".equals(record.status())) {
            throw new ScheduleException("INVALID_STATE");
        }
        Instant now = clock.instant();
        JobRecord next = new JobRecord(record.tenantId(), record.jobId(), "CANCELLED", record.handler(),
                record.generation() + 1, record.ownerId(), record.attempts(), record.version() + 1, now,
                record.createdAt(), null, null, reason, record.triggerKey());
        if (!jobs.compareAndSet(jobId, generation, expectedVersion, next)) {
            throw new ScheduleException("VERSION_CONFLICT");
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", next.status());
        out.put("version", next.version());
        out.put("generation", next.generation());
        return out;
    }

    /** API-050 更新计划：SAVE/PAUSE/RESUME/TRIGGER 均需运维权限与期望版本。 */
    public Map<String, Object> updateSchedule(String tenantId, String actorRole, String planId, Action action,
                                              int expectedVersion, Kind kind, String expression, String zone,
                                              Instant nextAt, MissedPolicy missed, Instant now) {
        requireTenant(tenantId);
        if (!canOperate(actorRole)) {
            throw new ScheduleException("FORBIDDEN_SCHEDULE");
        }
        Schedule schedule = schedules.find(tenantId, planId).orElseThrow(() -> new ScheduleException("PLAN_NOT_FOUND"));
        if (!schedule.tenantId().equals(tenantId)) {
            throw new ScheduleException("CROSS_TENANT_PLAN");
        }
        if (action == null) {
            throw new ScheduleException("INVALID_ACTION");
        }
        Instant asOf = now == null ? clock.instant() : now;
        List<Trigger> created = new ArrayList<>();
        switch (action) {
            case SAVE -> schedule.update(action, expectedVersion, kind, expression, zone, nextAt, missed);
            case PAUSE -> schedule.pause(expectedVersion);
            case RESUME -> created.addAll(schedule.resume(asOf, expectedVersion).created());
            case TRIGGER -> {
                String lastKey = schedule.lastManualTriggerKey();
                boolean receiptChecked = true;
                if (lastKey != null) {
                    EffectPort.Lookup lookup = effects.lookup("schedule-trigger", lastKey);
                    if ("UNKNOWN".equals(lookup.status())) {
                        throw new ScheduleException("RECEIPT_REQUIRED");
                    }
                    receiptChecked = "SUCCEEDED".equals(lookup.status());
                }
                created.add(schedule.triggerManual(asOf, true, receiptChecked));
            }
        }
        schedules.save(schedule, expectedVersion);
        for (Trigger trigger : created) {
            createJobOnce(tenantId, trigger, asOf);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", schedule.status().name());
        out.put("version", schedule.version());
        out.put("generation", schedule.generation());
        out.put("triggers", created.size());
        return out;
    }

    /** 推进全部到期计划：用注入时钟越过触发点，幂等创建作业（同一 trigger_key 只建一次）。 */
    public List<String> tickAll(Instant now) {
        Instant asOf = now == null ? clock.instant() : now;
        List<String> createdJobIds = new ArrayList<>();
        for (Schedule schedule : schedules.listAll()) {
            int before = schedule.version();
            Schedule.TickResult result = schedule.tick(asOf);
            if (!result.created().isEmpty() || schedule.version() != before) {
                schedules.save(schedule, before);
            }
            for (Trigger trigger : result.created()) {
                createJobOnce(schedule.tenantId(), trigger, asOf);
                createdJobIds.add("job-" + trigger.triggerKey());
            }
        }
        return createdJobIds;
    }

    /** API-086 查询结果：先查缓存原键，未知状态返回原因且不重复执行。 */
    public Map<String, Object> lookupResult(String tenantId, String action, String idemKey) {
        requireTenant(tenantId);
        if (action == null || action.isBlank() || idemKey == null || idemKey.isBlank()) {
            throw new ScheduleException("INVALID_INPUT");
        }
        String cacheKey = tenantId + ":" + action + ":" + idemKey;
        EffectPort.Lookup lookup = results.get(cacheKey);
        if (lookup == null) {
            lookup = effects.lookup(action, idemKey);
            results.put(cacheKey, lookup);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", lookup.status());
        out.put("result_ref", lookup.resultRef());
        out.put("unknown_reason", lookup.reason());
        return out;
    }

    /** 重跑作业：需运维权限；结果未知先按原键对账；旧代次与跨租户拒绝。 */
    public Map<String, Object> retryJob(String tenantId, String actorRole, String jobId, long expectedGeneration) {
        requireTenant(tenantId);
        if (!canOperate(actorRole)) {
            throw new ScheduleException("FORBIDDEN_RETRY");
        }
        JobRecord record = jobs.find(tenantId, jobId).orElseThrow(() -> new ScheduleException("JOB_NOT_FOUND"));
        if (!record.tenantId().equals(tenantId)) {
            throw new ScheduleException("CROSS_TENANT_JOB");
        }
        if (record.generation() != expectedGeneration) {
            throw new ScheduleException("STALE_GENERATION");
        }
        if ("UNKNOWN".equals(record.status()) || record.unknownReason() != null) {
            EffectPort.Lookup lookup = effects.lookup("job-result", jobId + ":" + expectedGeneration);
            if (!"SUCCEEDED".equals(lookup.status()) && !"FAILED".equals(lookup.status())) {
                throw new ScheduleException("UNKNOWN_RESULT_RECONCILE_FIRST");
            }
            if ("SUCCEEDED".equals(lookup.status())) {
                throw new ScheduleException("ALREADY_SUCCEEDED");
            }
        }
        Instant now = clock.instant();
        JobRecord next = new JobRecord(record.tenantId(), record.jobId(), "QUEUED", record.handler(),
                record.generation() + 1, record.ownerId(), record.attempts() + 1, record.version() + 1, now,
                record.createdAt(), null, null, null, record.triggerKey());
        if (!jobs.compareAndSet(jobId, expectedGeneration, record.version(), next)) {
            throw new ScheduleException("VERSION_CONFLICT");
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", next.status());
        out.put("version", next.version());
        out.put("generation", next.generation());
        out.put("attempts", next.attempts());
        return out;
    }

    /** 计划执行历史：跨租户查询直接拒绝。 */
    public List<Schedule.HistoryRow> history(String tenantId, String planId) {
        requireTenant(tenantId);
        Schedule schedule = schedules.find(tenantId, planId).orElseThrow(() -> new ScheduleException("PLAN_NOT_FOUND"));
        return schedule.history(tenantId);
    }

    /** 创建作业：同一 trigger_key 幂等，重复触发只保留首个实例。 */
    private void createJobOnce(String tenantId, Trigger trigger, Instant now) {
        String jobId = "job-" + trigger.triggerKey();
        for (JobRecord existing : jobs.list(tenantId)) {
            if (trigger.triggerKey().equals(existing.triggerKey())) {
                return;
            }
        }
        JobRecord record = new JobRecord(tenantId, jobId, "QUEUED", "scheduled", 1, "scheduler", 0, 1, now, now,
                null, null, null, trigger.triggerKey());
        jobs.compareAndSet(jobId, 0, 0, record);
    }

    private static boolean canOperate(String role) {
        return "operator".equals(role) || "admin".equals(role) || "owner".equals(role);
    }

    private static void requireTenant(String tenantId) {
        if (tenantId == null || tenantId.isBlank()) {
            throw new ScheduleException("INVALID_TENANT");
        }
    }
}
