package hh.jobs.domain;

import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * S07 调度聚合（BC-013）：一次性/周期计划、时区、错过执行策略（SKIP/ONCE）、暂停/恢复、
 * 手动触发与执行历史。纯业务规则，不依赖仓储与外部系统，时间全部由调用方传入，便于注入时钟验收。
 * 不变量：同一计划同一时间点只产生一个执行实例（trigger_key = planId@slotEpochSecond），
 * 暂停后不再产生新任务，恢复按错过执行策略处理，ONCE 最多只补一次，禁止无限补跑。
 */
public final class Schedule {
    /** 调度领域异常：reason 为稳定的拒绝原因码，拒绝时不得改变任何已观察状态。 */
    public static final class ScheduleException extends RuntimeException {
        private final String reason;

        public ScheduleException(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    public enum Kind { ONCE, PERIODIC }

    /** 错过执行策略：SKIP 不补跑；ONCE 最多补一次（绝不无限补跑）。 */
    public enum MissedPolicy { SKIP, ONCE }

    public enum Status { ACTIVE, PAUSED }

    /** API-050 支持的动作：保存、暂停、恢复、手动触发。 */
    public enum Action { SAVE, PAUSE, RESUME, TRIGGER }

    public record PlanView(String planId, String tenantId, Kind kind, String expression, String zone,
                           Instant nextAt, MissedPolicy missed, Status status, int version, long generation) {}

    public record Trigger(String triggerKey, String planId, Instant slot, String triggerKind) {}

    public record HistoryRow(String triggerKey, String jobId, Instant slot, Instant recordedAt, String triggerKind) {}

    public record TickResult(List<Trigger> created, Instant nextAt, int version, long generation) {}

    /** 周期表达式最小间隔 60 秒，避免过密表达式造成无界补跑；最大 30 天。 */
    private static final long MIN_INTERVAL_SECONDS = 60;
    private static final long MAX_INTERVAL_SECONDS = 30L * 24 * 3600;
    private static final Pattern EVERY = Pattern.compile("^EVERY:(\\d+)$");

    private final String tenantId;
    private final String planId;
    private Kind kind;
    private String expression;
    private ZoneId zone;
    private Instant nextAt;
    private MissedPolicy missed;
    private Status status;
    private int version;
    private long generation;
    private long intervalSeconds;
    private final Set<String> firedKeys = new LinkedHashSet<>();
    private final List<HistoryRow> history = new ArrayList<>();
    private String lastManualTriggerKey;
    private long manualSeq;

    private Schedule(String tenantId, String planId, Kind kind, String expression, String zone,
                     Instant nextAt, MissedPolicy missed) {
        this.tenantId = tenantId;
        this.planId = planId;
        this.kind = kind;
        this.expression = normalizeExpression(kind, expression);
        this.zone = parseZone(zone);
        this.nextAt = nextAt;
        this.missed = missed == null ? MissedPolicy.SKIP : missed;
        this.status = Status.ACTIVE;
        this.version = 1;
        this.generation = 1;
        this.intervalSeconds = kind == Kind.PERIODIC ? parseInterval(this.expression) : 0;
    }

    /** 创建计划：校验租户、计划编号、表达式、时区与首次触发时间。 */
    public static Schedule create(String tenantId, String planId, Kind kind, String expression, String zone,
                                  Instant firstRunAt, MissedPolicy missed) {
        if (blank(tenantId) || blank(planId) || kind == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        if (firstRunAt == null) {
            throw new ScheduleException("INVALID_FIRST_RUN");
        }
        if (kind == Kind.PERIODIC && blank(expression)) {
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        return new Schedule(tenantId, planId, kind, expression, zone, firstRunAt, missed);
    }

    /** 恢复持久化计划（测试与仓储重建用），重新执行同样的不变量校验。 */
    public static Schedule restore(String tenantId, String planId, Kind kind, String expression, String zone,
                                   Instant nextAt, MissedPolicy missed, Status status, int version, long generation) {
        Schedule schedule = create(tenantId, planId, kind, expression, zone, nextAt, missed);
        schedule.status = status == null ? Status.ACTIVE : status;
        if (version < 1 || generation < 1) {
            throw new ScheduleException("INVALID_INPUT");
        }
        schedule.version = version;
        schedule.generation = generation;
        return schedule;
    }

    public String tenantId() { return tenantId; }
    public String planId() { return planId; }
    public int version() { return version; }
    public long generation() { return generation; }
    public Status status() { return status; }
    public Instant nextAt() { return nextAt; }
    public Kind kind() { return kind; }
    public MissedPolicy missed() { return missed; }
    public ZoneId zone() { return zone; }

    public PlanView view() {
        return new PlanView(planId, tenantId, kind, expression, zone.getId(), nextAt, missed, status, version, generation);
    }

    /** 计划状态与历史只读副本。 */
    public List<HistoryRow> history(String callerTenant) {
        if (blank(callerTenant) || !tenantId.equals(callerTenant)) {
            throw new ScheduleException("CROSS_TENANT_HISTORY");
        }
        return Collections.unmodifiableList(new ArrayList<>(history));
    }

    /** 保存计划变更：校验期望版本与表达式，旧版本不得覆盖。 */
    public PlanView update(Action action, Integer expectedVersion, Kind newKind, String newExpression,
                           String newZone, Instant newNextAt, MissedPolicy newMissed) {
        requireVersion(expectedVersion);
        if (action == null) {
            throw new ScheduleException("INVALID_ACTION");
        }
        if (action != Action.SAVE) {
            throw new ScheduleException("INVALID_ACTION");
        }
        if (newKind == null || newNextAt == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        String normalized = normalizeExpression(newKind, newExpression);
        long parsed = newKind == Kind.PERIODIC ? parseInterval(normalized) : 0;
        ZoneId parsedZone = parseZone(newZone);
        this.kind = newKind;
        this.expression = normalized;
        this.zone = parsedZone;
        this.nextAt = newNextAt;
        this.missed = newMissed == null ? MissedPolicy.SKIP : newMissed;
        this.intervalSeconds = parsed;
        this.version++;
        return view();
    }

    /** 暂停：版本校验通过后不再产生新任务，已有历史保留。 */
    public PlanView pause(Integer expectedVersion) {
        requireVersion(expectedVersion);
        if (status != Status.PAUSED) {
            status = Status.PAUSED;
            version++;
        }
        return view();
    }

    /** 恢复：版本校验通过后回到 ACTIVE，并按错过执行策略处理暂停期间的触发点。 */
    public TickResult resume(Instant now, Integer expectedVersion) {
        requireVersion(expectedVersion);
        if (now == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        if (status != Status.ACTIVE) {
            status = Status.ACTIVE;
            version++;
        }
        return catchUp(now, "resume");
    }

    /** 定时推进：按注入时钟计算到期触发点；暂停时零新增；同一时间点幂等。 */
    public TickResult tick(Instant now) {
        if (now == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        if (status == Status.PAUSED) {
            return new TickResult(List.of(), nextAt, version, generation);
        }
        return catchUp(now, "schedule");
    }

    /** 手动触发：需要操作权限；暂停中拒绝；上次手动触发结果未知时须先查回执。 */
    public Trigger triggerManual(Instant now, boolean canOperate, boolean previousReceiptChecked) {
        if (now == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        if (!canOperate) {
            throw new ScheduleException("FORBIDDEN_TRIGGER");
        }
        if (status == Status.PAUSED) {
            throw new ScheduleException("PLAN_PAUSED");
        }
        if (lastManualTriggerKey != null && !previousReceiptChecked) {
            throw new ScheduleException("RECEIPT_REQUIRED");
        }
        String key = "manual:" + planId + "@" + now.getEpochSecond() + "#" + (++manualSeq);
        if (!firedKeys.add(key)) {
            throw new ScheduleException("DUPLICATE_TRIGGER");
        }
        Trigger trigger = new Trigger(key, planId, now, "manual");
        record(trigger, now);
        lastManualTriggerKey = key;
        version++;
        return trigger;
    }

    /** 取消当前执行代次：校验代次与版本，旧代次拒绝；通过后代次递增使旧持有者失效。 */
    public long cancelGeneration(long expectedGeneration, Integer expectedVersion) {
        if (expectedGeneration != generation) {
            throw new ScheduleException("STALE_GENERATION");
        }
        requireVersion(expectedVersion);
        generation++;
        version++;
        return generation;
    }

    /** 手动触发结果回执：外部确认成功后解除再次触发限制。 */
    public String lastManualTriggerKey() {
        return lastManualTriggerKey;
    }

    private TickResult catchUp(Instant now, String triggerKind) {
        List<Trigger> created = new ArrayList<>();
        if (nextAt == null) {
            return new TickResult(List.of(), null, version, generation);
        }
        if (kind == Kind.ONCE) {
            if (!nextAt.isAfter(now)) {
                Trigger trigger = new Trigger(triggerKey(planId, nextAt), planId, nextAt, triggerKind);
                if (firedKeys.add(trigger.triggerKey())) {
                    record(trigger, now);
                    created.add(trigger);
                    version++;
                }
                nextAt = null;
            }
            return new TickResult(List.copyOf(created), nextAt, version, generation);
        }
        if (nextAt.isAfter(now)) {
            return new TickResult(List.of(), nextAt, version, generation);
        }
        // 恰好到达触发点：按时触发一次，再推进到下一周期
        if (nextAt.equals(now)) {
            Trigger onTime = new Trigger(triggerKey(planId, nextAt), planId, nextAt, triggerKind);
            if (firedKeys.add(onTime.triggerKey())) {
                record(onTime, now);
                created.add(onTime);
                version++;
            }
            nextAt = nextAt.plusSeconds(intervalSeconds);
            return new TickResult(List.copyOf(created), nextAt, version, generation);
        }
        long gap = now.getEpochSecond() - nextAt.getEpochSecond();
        long missedCount = gap / intervalSeconds + 1;
        if (missedCount > 0) {
            Instant latestSlot = nextAt.plusSeconds((missedCount - 1) * intervalSeconds);
            Instant nextFuture = latestSlot.plusSeconds(intervalSeconds);
            if (missed == MissedPolicy.ONCE) {
                // ONCE 只补一次：仅取最近一个错过时间点，不循环补跑
                Trigger trigger = new Trigger(triggerKey(planId, latestSlot), planId, latestSlot, triggerKind);
                if (firedKeys.add(trigger.triggerKey())) {
                    record(trigger, now);
                    created.add(trigger);
                    version++;
                }
            }
            // SKIP 不补跑：直接推进到下一个未来触发点
            nextAt = nextFuture;
            if (missed == MissedPolicy.SKIP) {
                version++;
            }
        }
        return new TickResult(List.copyOf(created), nextAt, version, generation);
    }

    private void record(Trigger trigger, Instant now) {
        history.add(new HistoryRow(trigger.triggerKey(), "job-" + trigger.triggerKey(), trigger.slot(), now, trigger.triggerKind()));
    }

    private void requireVersion(Integer expectedVersion) {
        if (expectedVersion == null) {
            throw new ScheduleException("INVALID_VERSION");
        }
        if (expectedVersion != version) {
            throw new ScheduleException("VERSION_CONFLICT");
        }
    }

    /** 同一计划同一时间点的稳定触发键，用于幂等去重。 */
    public static String triggerKey(String planId, Instant slot) {
        if (blank(planId) || slot == null) {
            throw new ScheduleException("INVALID_INPUT");
        }
        return planId + "@" + slot.getEpochSecond();
    }

    private static String normalizeExpression(Kind kind, String expression) {
        if (kind == Kind.ONCE) {
            if (expression == null || expression.isBlank() || "ONCE".equals(expression)) {
                return "ONCE";
            }
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        if (expression == null) {
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        return expression.trim();
    }

    /** 周期表达式仅支持 EVERY:<秒>，非法格式或越界间隔一律拒绝。 */
    private static long parseInterval(String expression) {
        Matcher matcher = EVERY.matcher(expression);
        if (!matcher.matches()) {
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        long seconds;
        try {
            seconds = Long.parseLong(matcher.group(1));
        } catch (NumberFormatException error) {
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        if (seconds < MIN_INTERVAL_SECONDS || seconds > MAX_INTERVAL_SECONDS) {
            throw new ScheduleException("INVALID_EXPRESSION");
        }
        return seconds;
    }

    private static ZoneId parseZone(String zone) {
        if (blank(zone)) {
            throw new ScheduleException("INVALID_ZONE");
        }
        try {
            return ZoneId.of(zone.trim());
        } catch (RuntimeException error) {
            throw new ScheduleException("INVALID_ZONE");
        }
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
