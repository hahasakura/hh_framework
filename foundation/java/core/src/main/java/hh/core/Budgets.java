package hh.core;

import java.io.*;
import java.util.*;
import java.util.concurrent.*;

/** Dedicated executors. No borrowing IAM capacity or caller-runs fallback. */
public final class Budgets implements AutoCloseable {
    private record Limit(int threads, int queue, int connections, int deadlineMs) {}
    private static final Map<String, Limit> LIMITS = Map.of(
        "iam", new Limit(4, 8, 4, 1000),
        "export", new Limit(1, 1, 1, 500),
        "file", new Limit(2, 2, 2, 5000),
        "job", new Limit(2, 4, 2, 3000),
        "sse", new Limit(2, 2, 2, 5000),
        "governance", new Limit(1, 1, 1, 1000));
    private final Map<String, ThreadPoolExecutor> pools = new HashMap<>();
    private final int connections;

    public Budgets(int replicas, int total, int operations) {
        int perReplica = LIMITS.values().stream().mapToInt(Limit::connections).sum();
        if (replicas < 1 || operations < 1 || (long) replicas * perReplica + operations > total)
            throw new IllegalArgumentException("invalid allocation");
        connections = replicas * perReplica;
        LIMITS.forEach((name, limit) -> pools.put(name, new ThreadPoolExecutor(
            limit.threads, limit.threads, 0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(limit.queue),
            Thread.ofPlatform().name("hh-" + name + "-", 0).factory(), new ThreadPoolExecutor.AbortPolicy())));
    }

    public int connections() { return connections; }
    public int iamThreads() { return LIMITS.get("iam").threads; }

    public <T> Future<T> submit(String name, Callable<T> task) {
        return pools.get(name).submit(task);
    }

    public <T> T call(String name, Callable<T> task) throws InterruptedException, ExecutionException, TimeoutException {
        Future<T> pending = submit(name, task);
        try {
            return pending.get(LIMITS.get(name).deadlineMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException | InterruptedException e) {
            pending.cancel(true);
            pools.get(name).purge();
            throw e;
        }
    }

    public long stream(InputStream source, OutputStream target) throws IOException {
        return source.transferTo(target);
    }

    public void close() { pools.values().forEach(ThreadPoolExecutor::shutdownNow); }
}
