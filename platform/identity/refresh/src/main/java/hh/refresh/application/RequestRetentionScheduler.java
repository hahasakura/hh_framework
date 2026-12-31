package hh.refresh.application;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Objects;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * H09 刷新请求幂等记录保留期清理调度器（R12）：按固定间隔调用
 * {@link Refresh#purgeExpiredRequests(Instant)}，仅删除已终态且超过保留期的请求行；
 * 进程内单线程守护调度，不引入外部消息队列或额外基础设施，随服务生命周期启动/关闭。
 */
public final class RequestRetentionScheduler implements AutoCloseable {
    private final Refresh refresh;
    private final Duration interval;
    private final Clock clock;
    private final ScheduledExecutorService executor;

    public RequestRetentionScheduler(Refresh refresh, Duration interval, Clock clock) {
        if (refresh == null || interval == null || interval.isNegative() || interval.isZero()) {
            throw new IllegalArgumentException("refresh and positive interval required");
        }
        this.refresh = refresh;
        this.interval = interval;
        this.clock = clock == null ? Clock.systemUTC() : clock;
        this.executor = Executors.newSingleThreadScheduledExecutor(runnable -> {
            Thread thread = new Thread(runnable, "hh-refresh-retention");
            thread.setDaemon(true);
            return thread;
        });
    }

    /** 启动周期清理：首次延迟一个间隔执行，避免服务启动瞬间与迁移/启动检查争用。 */
    public void start() {
        executor.scheduleWithFixedDelay(this::safeRun, interval.toMillis(), interval.toMillis(), TimeUnit.MILLISECONDS);
    }

    /** 单次清理（供启动补偿、运维触发与测试确定性调用），返回删除行数。 */
    public int runOnce() {
        return refresh.purgeExpiredRequests(Instant.now(clock));
    }

    private void safeRun() {
        try {
            runOnce();
        } catch (RuntimeException ignored) {
            // 清理失败不得终止后续周期调度；下一周期重试并保持数据库中的审计记录
        }
    }

    public Duration interval() {
        return interval;
    }

    @Override
    public void close() {
        Objects.requireNonNull(executor).shutdownNow();
    }
}
