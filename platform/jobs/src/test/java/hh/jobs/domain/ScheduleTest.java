package hh.jobs.domain;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import hh.jobs.domain.Schedule.Actor;
import hh.jobs.domain.Schedule.ScheduleException;
import hh.jobs.domain.Schedule.Trigger;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;

class ScheduleTest {
    private static final Instant T0 = Instant.parse("2027-01-01T00:00:00Z");

    private static void assertReason(String expected, Runnable call) {
        try {
            call.run();
        } catch (ScheduleException error) {
            assertEquals(expected, error.reason());
            return;
        }
        throw new AssertionError("expected " + expected);
    }

    @Test
    void ac01SameScheduleAndTimestampProducesSingleExecutionInstance() {
        Schedule schedule = Schedule.create("s1", "T1", "PT1H", "Asia/Shanghai", T0, "SKIP");
        Actor operator = Actor.operator("T1");

        List<Trigger> first = schedule.advanceTo(T0);
        assertEquals(1, first.size());
        Trigger scheduled = first.get(0);
        assertEquals("s1@2027-01-01T00:00:00Z", scheduled.triggerKey());
        assertEquals(T0, scheduled.scheduledFor());
        assertEquals("SCHEDULED", scheduled.kind());
        assertEquals(1, scheduled.generation());

        // 同一计划同一时间点再次推进不会重复创建
        assertTrue(schedule.advanceTo(T0).isEmpty());
        assertEquals(1, schedule.history(operator).size());
        // 手动触发与已存在计划时间点相同：幂等返回同一实例
        Trigger same = schedule.triggerManual(operator, T0, 1L);
        assertEquals(scheduled.jobId(), same.jobId());
        assertEquals(1, schedule.history(operator).size());
        // 新时间点只创建一个手动实例，重试同一时间点仍幂等
        Trigger manual = schedule.triggerManual(operator, T0.plusSeconds(600), 1L);
        Trigger manualRetry = schedule.triggerManual(operator, T0.plusSeconds(600), 2L);
        assertEquals(manual.jobId(), manualRetry.jobId());
        assertEquals(2, schedule.history(operator).size());
        assertEquals(2, manual.generation());
    }

    @Test
    void ac01PausedProducesNoNewTasksAndResumeFollowsMissedPolicy() {
        Schedule skip = Schedule.create("skip", "T1", "PT1H", "Asia/Shanghai", T0, "SKIP");
        Actor operator = Actor.operator("T1");
        assertEquals(1, skip.pause(operator, 0L));
        assertTrue(skip.advanceTo(T0.plusSeconds(2 * 3600 + 300)).isEmpty());
        assertTrue(skip.history(operator).isEmpty());
        assertEquals(2, skip.resume(operator, 1L));
        // 恢复后 SKIP 不补错过的两次触发点，直接推进到下一个未来点
        assertTrue(skip.advanceTo(T0.plusSeconds(2 * 3600 + 300)).isEmpty());
        assertEquals(T0.plusSeconds(3 * 3600), skip.nextAt());
        List<Trigger> onTime = skip.advanceTo(T0.plusSeconds(3 * 3600));
        assertEquals(1, onTime.size());
        assertEquals("SCHEDULED", onTime.get(0).kind());

        Schedule once = Schedule.create("once", "T1", "PT1H", "Asia/Shanghai", T0, "ONCE");
        assertEquals(1, once.pause(operator, 0L));
        assertTrue(once.advanceTo(T0.plusSeconds(2 * 3600 + 300)).isEmpty());
        assertEquals(2, once.resume(operator, 1L));
        List<Trigger> catchUp = once.advanceTo(T0.plusSeconds(2 * 3600 + 300));
        assertEquals(1, catchUp.size());
        assertEquals("CATCH_UP", catchUp.get(0).kind());
        assertEquals(T0, catchUp.get(0).scheduledFor());
        assertEquals(T0.plusSeconds(3 * 3600), once.nextAt());
    }

    @Test
    void ac01ClockCrossingTwoTriggersSkipNoneAndOnceOnlyOne() {
        Schedule skip = Schedule.create("skip2", "T1", "PT1H", "Asia/Shanghai", T0, "SKIP");
        Schedule once = Schedule.create("once2", "T1", "PT1H", "Asia/Shanghai", T0, "ONCE");
        Instant afterTwo = T0.plusSeconds(2 * 3600 + 120);
        assertTrue(skip.advanceTo(afterTwo).isEmpty());
        assertEquals(T0.plusSeconds(3 * 3600), skip.nextAt());
        assertEquals(1, skip.version());
        List<Trigger> caught = once.advanceTo(afterTwo);
        assertEquals(1, caught.size());
        assertEquals("CATCH_UP", caught.get(0).kind());
        assertEquals(T0, caught.get(0).scheduledFor());
        assertEquals(T0.plusSeconds(3 * 3600), once.nextAt());
        assertEquals(1, caught.get(0).generation());
        // 同一时刻重复推进不重复补跑
        assertTrue(once.advanceTo(afterTwo).isEmpty());
        assertEquals(1, once.history(Actor.member("T1")).size());
        assertEquals("Asia/Shanghai", once.view().zone());
        assertEquals("2027-01-01T11:00", once.nextLocalTime());
    }

    @Test
    void ac01OnceScheduleFiresOnceAndRecordsZone() {
        Schedule once = Schedule.create("one", "T1", "ONCE", "America/New_York", T0, "ONCE");
        Actor operator = Actor.operator("T1");
        assertEquals(Schedule.Kind.ONCE, once.view().kind());
        assertEquals("America/New_York", once.view().zone());
        List<Trigger> fired = once.advanceTo(T0.plusSeconds(5));
        assertEquals(1, fired.size());
        assertEquals(T0, fired.get(0).scheduledFor());
        assertNull(once.nextAt());
        assertTrue(once.advanceTo(T0.plusSeconds(3600)).isEmpty());
        assertEquals(1, once.history(operator).size());
    }

    @Test
    void ac02InvalidExpressionZoneAndUnboundedCatchupRejected() {
        assertReason("INVALID_EXPRESSION", () -> Schedule.create("bad", "T1", "BAD EXPR", "Asia/Shanghai", T0, "SKIP"));
        assertReason("INVALID_EXPRESSION", () -> Schedule.create("bad", "T1", "PT0S", "Asia/Shanghai", T0, "SKIP"));
        assertReason("INVALID_EXPRESSION", () -> Schedule.create("bad", "T1", "PT-5M", "Asia/Shanghai", T0, "SKIP"));
        assertReason("INVALID_EXPRESSION", () -> Schedule.create("bad", "T1", "PT1H", "Asia/Shanghai", null, "SKIP"));
        assertReason("INVALID_ZONE", () -> Schedule.create("bad", "T1", "PT1H", "Mars/Olympus", T0, "SKIP"));
        assertReason("UNBOUNDED_CATCHUP", () -> Schedule.create("bad", "T1", "PT1H", "Asia/Shanghai", T0, "CATCH_UP"));
        assertReason("UNBOUNDED_CATCHUP", () -> Schedule.create("bad", "T1", "PT1H", "Asia/Shanghai", T0, "UNLIMITED"));
        assertReason("INVALID_POLICY", () -> Schedule.create("bad", "T1", "PT1H", "Asia/Shanghai", T0, "LATER"));
    }

    @Test
    void ac02CrossTenantHistoryUnauthorizedRetryPausedTriggerAndStaleVersionRejected() {
        Schedule schedule = Schedule.create("s2", "T1", "PT1H", "Asia/Shanghai", T0, "SKIP");
        Actor operator = Actor.operator("T1");
        Actor member = Actor.member("T1");
        Trigger first = schedule.advanceTo(T0).get(0);
        assertNotNull(first);
        assertEquals(1, schedule.history(member).size());
        assertReason("CROSS_TENANT", () -> schedule.history(Actor.operator("T2")));
        assertReason("CROSS_TENANT", () -> schedule.pause(Actor.operator("T2"), 1L));
        assertReason("FORBIDDEN", () -> schedule.triggerManual(member, T0.plusSeconds(60), 1L));
        assertReason("FORBIDDEN", () -> schedule.pause(member, 1L));
        // 普通成员无权重跑，且拒绝不改变历史与版本
        assertEquals(1, schedule.history(operator).size());
        assertEquals(1, schedule.version());
        // 旧版本触发拒绝
        assertReason("VERSION_CONFLICT", () -> schedule.triggerManual(operator, T0.plusSeconds(120), 0L));
        assertEquals(1, schedule.history(operator).size());
        // 暂停后手动触发和时钟推进均不再产生任务
        assertEquals(2, schedule.pause(operator, 1L));
        assertReason("ALREADY_PAUSED", () -> schedule.pause(operator, 2L));
        assertReason("SCHEDULE_PAUSED", () -> schedule.triggerManual(operator, T0.plusSeconds(180), 2L));
        assertTrue(schedule.advanceTo(T0.plusSeconds(5 * 3600)).isEmpty());
        assertEquals(1, schedule.history(operator).size());
        // 恢复要求正确版本和权限
        assertReason("VERSION_CONFLICT", () -> schedule.resume(operator, 1L));
        assertReason("CROSS_TENANT", () -> schedule.resume(Actor.operator("T2"), 2L));
        assertEquals(3, schedule.resume(operator, 2L));
        assertReason("ALREADY_ACTIVE", () -> schedule.resume(operator, 3L));
        assertEquals(3, schedule.version());
    }
}
