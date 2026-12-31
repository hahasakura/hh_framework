package hh.f12;

import hh.core.Budgets;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.CountDownLatch;

/**
 * F12 EC331 故障注入探针：直接驱动真实 hh.core.Budgets，验证导出与治理执行器饱和/故障/超时
 * 不挤占 IAM 预留，错误预算分配被构造器拒绝。仅依赖 JDK 与 hh.core，无第三方依赖。
 */
public final class Ec331Probe {
    private static final Map<String, Map<String, Object>> CASES = new LinkedHashMap<>();

    private Ec331Probe() {}

    @FunctionalInterface
    private interface Body {
        Map<String, Object> run() throws Exception;
    }

    public static void main(String[] args) {
        runCase("export_saturation_preserves_iam_reservation", Ec331Probe::exportSaturation);
        runCase("governance_saturation_preserves_iam_reservation", Ec331Probe::governanceSaturation);
        runCase("combined_saturation_preserves_iam_reservation", Ec331Probe::combinedSaturation);
        runCase("export_fault_and_timeout_preserve_iam", Ec331Probe::exportFaults);
        runCase("governance_fault_and_timeout_preserve_iam", Ec331Probe::governanceFaults);
        runCase("invalid_budget_allocation_rejected", Ec331Probe::invalidAllocations);
        boolean ok = CASES.values().stream().allMatch(c -> "passed".equals(c.get("status")));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("ok", ok);
        out.put("cases", CASES);
        System.out.println(json(out));
        if (!ok) {
            System.exit(1);
        }
    }

    private static void runCase(String name, Body body) {
        Map<String, Object> row = new LinkedHashMap<>();
        try {
            Object detail = body.run();
            row.put("status", "passed");
            row.put("detail", detail);
        } catch (Throwable error) {
            row.put("status", "failed");
            row.put("detail", String.valueOf(error.getMessage()));
        }
        CASES.put(name, row);
    }

    /** 导出池饱和（1 线程占用 + 1 队列 + 第 3 个被拒绝），IAM 仍可满额并行。 */
    private static Map<String, Object> exportSaturation() throws Exception {
        return saturation("export");
    }

    /** 治理执行器饱和，IAM 仍可满额并行。 */
    private static Map<String, Object> governanceSaturation() throws Exception {
        return saturation("governance");
    }

    private static Map<String, Object> saturation(String workload) throws Exception {
        try (Budgets budgets = new Budgets(1, 32, 4)) {
            CountDownLatch started = new CountDownLatch(1);
            CountDownLatch release = new CountDownLatch(1);
            Future<Integer> running = budgets.submit(workload, () -> {
                started.countDown();
                release.await();
                return 1;
            });
            if (!started.await(2, TimeUnit.SECONDS)) {
                throw new AssertionError(workload + " 未启动");
            }
            Future<Integer> queued = budgets.submit(workload, () -> 2);
            boolean rejected = false;
            try {
                budgets.submit(workload, () -> 3);
            } catch (RejectedExecutionException expected) {
                rejected = true;
            }
            if (!rejected) {
                throw new AssertionError(workload + " 饱和后未快速拒绝");
            }
            List<Future<Integer>> iam = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                iam.add(budgets.submit("iam", () -> 4));
            }
            for (Future<Integer> task : iam) {
                if (task.get(1, TimeUnit.SECONDS) != 4) {
                    throw new AssertionError("IAM 任务未完成");
                }
            }
            release.countDown();
            if (running.get(1, TimeUnit.SECONDS) != 1 || queued.get(1, TimeUnit.SECONDS) != 2) {
                throw new AssertionError(workload + " 任务未正常结束");
            }
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("saturated", workload);
            detail.put("rejected", rejected);
            detail.put("iamThreads", budgets.iamThreads());
            detail.put("iamConcurrentServed", 4);
            detail.put("connections", budgets.connections());
            return detail;
        }
    }

    /** 导出与治理同时饱和时，IAM 预留线程与连接仍不被挤占。 */
    private static Map<String, Object> combinedSaturation() throws Exception {
        try (Budgets budgets = new Budgets(1, 32, 4)) {
            CountDownLatch started = new CountDownLatch(2);
            CountDownLatch release = new CountDownLatch(1);
            Future<Integer> export = budgets.submit("export", () -> {
                started.countDown();
                release.await();
                return 1;
            });
            Future<Integer> governance = budgets.submit("governance", () -> {
                started.countDown();
                release.await();
                return 2;
            });
            if (!started.await(2, TimeUnit.SECONDS)) {
                throw new AssertionError("导出/治理未同时启动");
            }
            budgets.submit("export", () -> 3);
            budgets.submit("governance", () -> 4);
            boolean exportRejected = false;
            try {
                budgets.submit("export", () -> 5);
            } catch (RejectedExecutionException expected) {
                exportRejected = true;
            }
            if (!exportRejected) {
                throw new AssertionError("导出饱和后未拒绝");
            }
            long begin = System.nanoTime();
            if (budgets.call("iam", () -> 41) != 41) {
                throw new AssertionError("IAM 调用失败");
            }
            List<Future<Integer>> iam = new ArrayList<>();
            for (int i = 0; i < 3; i++) {
                iam.add(budgets.submit("iam", () -> 42));
            }
            for (Future<Integer> task : iam) {
                if (task.get(1, TimeUnit.SECONDS) != 42) {
                    throw new AssertionError("IAM 并发任务受影响");
                }
            }
            long elapsedMs = (System.nanoTime() - begin) / 1_000_000;
            release.countDown();
            export.get(1, TimeUnit.SECONDS);
            governance.get(1, TimeUnit.SECONDS);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("iamServedWhileBothSaturated", 4);
            detail.put("iamElapsedMs", elapsedMs);
            detail.put("exportRejected", exportRejected);
            return detail;
        }
    }

    private static Map<String, Object> exportFaults() throws Exception {
        return faults("export");
    }

    private static Map<String, Object> governanceFaults() throws Exception {
        return faults("governance");
    }

    /** 任务抛错与调用超时被隔离，释放线程后池恢复，IAM 仍满额。 */
    private static Map<String, Object> faults(String workload) throws Exception {
        try (Budgets budgets = new Budgets(1, 32, 4)) {
            Future<Integer> failing = budgets.submit(workload, () -> {
                throw new IllegalStateException("injected-fault");
            });
            boolean faultSeen = false;
            try {
                failing.get(1, TimeUnit.SECONDS);
            } catch (ExecutionException expected) {
                faultSeen = true;
            }
            if (!faultSeen) {
                throw new AssertionError("故障未暴露为 ExecutionException");
            }
            boolean timeoutSeen = false;
            try {
                budgets.call(workload, () -> {
                    Thread.sleep(3000);
                    return 1;
                });
            } catch (TimeoutException expected) {
                timeoutSeen = true;
            }
            if (!timeoutSeen) {
                throw new AssertionError("超时未触发");
            }
            if (budgets.call(workload, () -> 7) != 7) {
                throw new AssertionError("超时后线程未释放");
            }
            CountDownLatch started = new CountDownLatch(1);
            CountDownLatch release = new CountDownLatch(1);
            Future<Integer> blocked = budgets.submit(workload, () -> {
                started.countDown();
                release.await();
                return 8;
            });
            if (!started.await(2, TimeUnit.SECONDS)) {
                throw new AssertionError("故障后池无法接收任务");
            }
            List<Future<Integer>> iam = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                iam.add(budgets.submit("iam", () -> 9));
            }
            for (Future<Integer> task : iam) {
                if (task.get(1, TimeUnit.SECONDS) != 9) {
                    throw new AssertionError("IAM 受导出故障影响");
                }
            }
            release.countDown();
            if (blocked.get(1, TimeUnit.SECONDS) != 8) {
                throw new AssertionError("故障后池任务异常");
            }
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("workload", workload);
            detail.put("faultSeen", faultSeen);
            detail.put("timeoutSeen", timeoutSeen);
            detail.put("poolRecovered", true);
            detail.put("iamConcurrentServed", 4);
            return detail;
        }
    }

    /** 错误预算分配（连接不足、预留为零、副本为零）必须被构造器拒绝。 */
    private static Map<String, Object> invalidAllocations() {
        int[][] bad = {{3, 5, 1}, {2, 27, 4}, {0, 32, 4}, {1, 32, 0}};
        int rejected = 0;
        for (int[] item : bad) {
            try {
                new Budgets(item[0], item[1], item[2]).close();
                throw new AssertionError("非法预算被接受: " + Arrays.toString(item));
            } catch (IllegalArgumentException expected) {
                rejected++;
            }
        }
        try (Budgets one = new Budgets(1, 16, 4); Budgets two = new Budgets(2, 32, 4)) {
            if (one.connections() != 12 || one.iamThreads() != 4) {
                throw new AssertionError("单副本连接或 IAM 线程不符");
            }
            if (two.connections() != 24) {
                throw new AssertionError("双副本连接预算不符");
            }
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("rejectedAllocations", rejected);
            detail.put("singleReplicaConnections", one.connections());
            detail.put("twoReplicaConnections", two.connections());
            detail.put("iamThreads", one.iamThreads());
            return detail;
        }
    }

    private static String json(Object value) {
        if (value == null) {
            return "null";
        }
        if (value instanceof String text) {
            return "\"" + text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n") + "\"";
        }
        if (value instanceof Number || value instanceof Boolean) {
            return value.toString();
        }
        if (value instanceof Map<?, ?> map) {
            StringBuilder out = new StringBuilder("{");
            boolean first = true;
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                out.append(json(String.valueOf(entry.getKey()))).append(':').append(json(entry.getValue()));
            }
            return out.append('}').toString();
        }
        if (value instanceof Iterable<?> items) {
            StringBuilder out = new StringBuilder("[");
            boolean first = true;
            for (Object item : items) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                out.append(json(item));
            }
            return out.append(']').toString();
        }
        return json(String.valueOf(value));
    }
}
