package hh.jobs.domain;

import java.time.DateTimeException;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * S07 作业调度计划聚合（BC-013）。
 *
 * <p>支持一次性（ONCE）与周期计划（ISO-8601 周期表达式，如 PT1H）、时区、错过执行策略
 * SKIP / ONCE、暂停、恢复、手动触发与只追加执行历史。同一计划与同一时间点通过
 * trigger_key（scheduleId + 计划时间）去重，只产生一个执行实例；时钟由调用方注入，
 * 越过多个触发点时 SKIP 不补、ONCE 只补一次，不存在无限补跑策略。</p>
 */
public final class Schedule {
    /** 计划类型：一次性或周期。 */
    public enum Kind { ONCE, PERIODIC }

    /** 错过执行策略：SKIP 不补，ONCE 最多补一次；其他策略（含无限补跑）拒绝。 */
    public enum MissedPolicy {
        SKIP, ONCE;

        public static MissedPolicy parse(String raw) {
            if (raw == null || raw.isBlank()) throw new ScheduleException("INVALID_POLICY", "错过策略不能为空");
            String value = raw.trim().toUpperCase(Locale.ROOT);
            if ("SKIP".equals(value)) return SKIP;
            if ("ONCE".equals(value)) return ONCE;
            if (value.contains("CATCH") || value.contains("UNLIMIT") || value.contains("ALL") || value.contains("INFINITE")) {
                throw new ScheduleException("UNBOUNDED_CATCHUP", "不允许多次或无限补跑");
            }
            throw new ScheduleException("INVALID_POLICY", "未知错过策略：" + raw);
        }
    }

    /** 调用者身份：admin/operator 具备任务运维权限，member 只读自有租户历史。 */
    public record Actor(String tenantId, String role) {
        public static Actor operator(String tenantId) {
            return new Actor(tenantId, "operator");
        }

        public static Actor admin(String tenantId) {
            return new Actor(tenantId, "admin");
        }

        public static Actor member(String tenantId) {
            return new Actor(tenantId, "member");
        }
    }

    /** 执行实例：trigger_key 唯一，jobId 与 generation 供取消/租约代次校验使用。 */
    public record Trigger(String jobId, String triggerKey, String scheduleId, Instant scheduledFor,
                          String kind, Instant createdAt, long generation) {}

    /** 调度计划与管理页读取视图。 */
    public record ScheduleView(String id, String tenantId, String expression, Kind kind, String zone,
                               Instant nextAt, boolean paused, MissedPolicy missedPolicy, long version,
                               List<Trigger> history) {
        public ScheduleView {
            history = List.copyOf(history);
        }
    }

    /** 调度领域拒绝异常；reason 为稳定机器可读原因码。 */
    public static final class ScheduleException extends RuntimeException {
        private final String reason;

        public ScheduleException(String reason, String message) {
            super(message);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private final String id;
    private final String tenantId;
    private final String expression;
    private final Kind kind;
    private final Duration interval;
    private final ZoneId zone;
    private final String zoneId;
    private final MissedPolicy missedPolicy;
    private Instant nextAt;
    private boolean paused;
    private boolean firedOnce;
    private long version;
    private long triggerSeq;
    private final List<Trigger> triggers = new ArrayList<>();
    private final Map<String, Trigger> byTriggerKey = new LinkedHashMap<>();

    private Schedule(String id, String tenantId, String expression, Kind kind, Duration interval,
                     ZoneId zone, Instant nextAt, MissedPolicy missedPolicy) {
        this.id = id;
        this.tenantId = tenantId;
        this.expression = expression;
        this.kind = kind;
        this.interval = interval;
        this.zone = zone;
        this.zoneId = zone.getId();
        this.nextAt = nextAt;
        this.missedPolicy = missedPolicy;
    }

    /** 创建调度计划：校验表达式、时区、起始时间与错过策略。 */
    public static Schedule create(String id, String tenantId, String expression, String zone,
                                  Instant nextAt, String missedPolicy) {
        if (id == null || id.isBlank()) throw new ScheduleException("INVALID_INPUT", "计划编号不能为空");
        if (tenantId == null || tenantId.isBlank()) throw new ScheduleException("INVALID_INPUT", "租户不能为空");
        if (nextAt == null) throw new ScheduleException("INVALID_EXPRESSION", "首次触发时间不能为空");
        if (expression == null || expression.isBlank()) throw new ScheduleException("INVALID_EXPRESSION", "调度表达式不能为空");
        String normalized = expression.trim().toUpperCase(Locale.ROOT);
        Kind kind;
        Duration interval;
        if ("ONCE".equals(normalized)) {
            kind = Kind.ONCE;
            interval = null;
        } else {
            try {
                interval = Duration.parse(normalized);
            } catch (RuntimeException error) {
                throw new ScheduleException("INVALID_EXPRESSION", "非法周期表达式：" + expression);
            }
            if (interval.isZero() || interval.isNegative()) {
                throw new ScheduleException("INVALID_EXPRESSION", "周期表达式必须大于零");
            }
            kind = Kind.PERIODIC;
        }
        ZoneId parsedZone;
        try {
            if (zone == null || zone.isBlank()) throw new DateTimeException("zone blank");
            parsedZone = ZoneId.of(zone.trim());
        } catch (DateTimeException error) {
            throw new ScheduleException("INVALID_ZONE", "非法时区：" + zone);
        }
        MissedPolicy policy = MissedPolicy.parse(missedPolicy);
        return new Schedule(id.trim(), tenantId.trim(), normalized, kind, interval, parsedZone, nextAt, policy);
    }

    public String id() {
        return id;
    }

    public String tenantId() {
        return tenantId;
    }

    public long version() {
        return version;
    }

    public Instant nextAt() {
        return nextAt;
    }

    public ZoneId zone() {
        return zone;
    }

    /** 返回下次触发在计划时区下的本地时间文本，便于跨时区核对。 */
    public String nextLocalTime() {
        return nextAt == null ? null : nextAt.atZone(zone).toLocalDateTime().toString();
    }

    /** 读取当前计划状态与执行历史。 */
    public ScheduleView view() {
        return new ScheduleView(id, tenantId, expression, kind, zoneId, nextAt, paused,
                missedPolicy, version, triggers);
    }

    /** 读取当前租户计划执行历史；跨租户读取一律拒绝。 */
    public List<Trigger> history(Actor actor) {
        requireTenant(actor);
        return List.copyOf(triggers);
    }

    /** 暂停计划：暂停期间不产生任何新任务；需运维权限与正确版本。 */
    public long pause(Actor actor, long expectedVersion) {
        requireOperate(actor);
        requireVersion(expectedVersion);
        if (paused) throw new ScheduleException("ALREADY_PAUSED", "计划已暂停");
        paused = true;
        version += 1;
        return version;
    }

    /** 恢复计划：恢复后由 advanceTo 按原错过策略决定是否补跑，本次操作本身不造任务。 */
    public long resume(Actor actor, long expectedVersion) {
        requireOperate(actor);
        requireVersion(expectedVersion);
        if (!paused) throw new ScheduleException("ALREADY_ACTIVE", "计划未暂停");
        paused = false;
        version += 1;
        return version;
    }

    /**
     * 推进到注入时钟 now：产生到期执行实例并推进 nextAt。
     * 暂停状态不产生任何新任务；一次性计划只触发一次；周期计划越过多个触发点时
     * SKIP 不补、ONCE 只补一个 CATCH_UP，不存在无限补跑。
     */
    public synchronized List<Trigger> advanceTo(Instant now) {
        if (now == null) throw new ScheduleException("INVALID_INPUT", "时钟不能为空");
        if (paused || nextAt == null) return List.of();
        if (now.isBefore(nextAt)) return List.of();
        List<Trigger> created = new ArrayList<>();
        if (kind == Kind.ONCE) {
            if (firedOnce) return List.of();
            created.add(addTrigger("SCHEDULED", nextAt, now));
            firedOnce = true;
            nextAt = null;
            version += 1;
            return List.copyOf(created);
        }
        if (now.equals(nextAt)) {
            created.add(addTrigger("SCHEDULED", nextAt, now));
            nextAt = nextAt.plus(interval);
            version += 1;
            return List.copyOf(created);
        }
        // 时钟已越过至少一个触发点：统一视为错过区间
        Instant firstMissed = nextAt;
        Instant cursor = nextAt;
        while (!cursor.isAfter(now)) cursor = cursor.plus(interval);
        if (missedPolicy == MissedPolicy.ONCE) {
            created.add(addTrigger("CATCH_UP", firstMissed, now));
        }
        nextAt = cursor;
        version += 1;
        return List.copyOf(created);
    }

    /**
     * 手动触发：仅运维角色可执行，暂停状态拒绝；同一计划时间点幂等返回已有实例。
     */
    public synchronized Trigger triggerManual(Actor actor, Instant now, long expectedVersion) {
        requireOperate(actor);
        if (now == null) throw new ScheduleException("INVALID_INPUT", "时钟不能为空");
        if (paused) throw new ScheduleException("SCHEDULE_PAUSED", "计划已暂停，不能手动触发");
        String key = triggerKey(id, now);
        Trigger existing = byTriggerKey.get(key);
        if (existing != null) return existing;
        requireVersion(expectedVersion);
        Trigger trigger = addTrigger("MANUAL", now, now);
        version += 1;
        return trigger;
    }

    private Trigger addTrigger(String triggerKind, Instant scheduledFor, Instant createdAt) {
        String key = triggerKey(id, scheduledFor);
        Trigger existing = byTriggerKey.get(key);
        if (existing != null) return existing;
        triggerSeq += 1;
        String jobId = "job-" + id + "-" + triggerSeq;
        Trigger trigger = new Trigger(jobId, key, id, scheduledFor, triggerKind, createdAt, triggerSeq);
        triggers.add(trigger);
        byTriggerKey.put(key, trigger);
        return trigger;
    }

    /** 同一计划与同一时间点唯一触发键。 */
    public static String triggerKey(String scheduleId, Instant scheduledFor) {
        return scheduleId + "@" + scheduledFor;
    }

    private void requireTenant(Actor actor) {
        if (actor == null || actor.tenantId() == null || actor.tenantId().isBlank()) {
            throw new ScheduleException("FORBIDDEN", "缺少租户身份");
        }
        if (!tenantId.equals(actor.tenantId())) throw new ScheduleException("CROSS_TENANT", "不能跨租户读取或编辑调度");
    }

    private void requireOperate(Actor actor) {
        requireTenant(actor);
        if (!"admin".equals(actor.role()) && !"operator".equals(actor.role())) {
            throw new ScheduleException("FORBIDDEN", "无任务运维权限");
        }
    }

    private void requireVersion(long expectedVersion) {
        if (expectedVersion != version) throw new ScheduleException("VERSION_CONFLICT", "计划版本冲突");
    }
}
