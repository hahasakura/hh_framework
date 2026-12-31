package hh.jobs.domain;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * S06 后台任务执行内核：租约 + 代次（fencing token）保证多实例竞争只产生一次可观察结果；
 * 租约过期后可被接管并累加尝试次数，旧代次续租/提交均拒绝且不能覆盖新结果；重试耗尽进入终态；
 * 未知处理器、跨租户任务、无权取消均失败；租户暂停时停止领取并拦截新的外部副作用；
 * 领取必须校验必要能力，不退化成无锁领取。
 */
public final class Job {
    public static final class JobException extends RuntimeException {
        private final String reason;
        public JobException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Lease(String jobId, long generation, int attempt, String worker) {
    }

    public record JobView(String id, String tenantId, String type, String status, int attempts, int maxAttempts,
                          String result, long generation) {
    }

    private static final class Entry {
        String id;
        String tenantId;
        String type;
        String status = "QUEUED";
        int attempts = 0;
        int maxAttempts = 3;
        String leaseOwner;
        Instant leaseUntil;
        long generation = 0;
        String result;
        String resultGenerationOwner;
    }

    private final Map<String, Entry> jobs = new LinkedHashMap<>();
    private final Map<String, String> handlerCapability = new LinkedHashMap<>();
    private final Set<String> pausedTenants = new LinkedHashSet<>();
    private final Map<String, String> tenantScopes = new LinkedHashMap<>();
    private long jobSeq = 0;

    public synchronized void registerHandler(String type, String requiredCapability) {
        if (blank(type) || blank(requiredCapability)) throw new JobException("INVALID_INPUT");
        handlerCapability.put(type, requiredCapability);
    }

    public synchronized String submit(String tenantId, String type, int maxAttempts) {
        if (blank(tenantId) || blank(type) || maxAttempts <= 0) throw new JobException("INVALID_INPUT");
        if (!handlerCapability.containsKey(type)) throw new JobException("UNKNOWN_HANDLER");
        String id = "job-" + (++jobSeq);
        Entry e = new Entry();
        e.id = id; e.tenantId = tenantId; e.type = type; e.maxAttempts = maxAttempts;
        jobs.put(id, e);
        tenantScopes.put(id, tenantId);
        return id;
    }

    public synchronized void pauseTenant(String tenantId) { pausedTenants.add(tenantId); }
    public synchronized void resumeTenant(String tenantId) { pausedTenants.remove(tenantId); }

    /** 领取任务：必须持有该处理器要求的能力；租户暂停停止领取；过期租约可被新工作者接管并累加尝试次数。 */
    public synchronized Lease claim(String tenantId, String worker, Set<String> capabilities, Instant now, Duration leaseTtl) {
        if (blank(tenantId) || blank(worker) || now == null || leaseTtl == null || leaseTtl.isNegative()) {
            throw new JobException("INVALID_INPUT");
        }
        if (pausedTenants.contains(tenantId)) throw new JobException("TENANT_PAUSED");
        for (Entry e : jobs.values()) {
            if (!e.tenantId.equals(tenantId) || e.status.equals("SUCCEEDED") || e.status.equals("FAILED") || e.status.equals("CANCELLED")) {
                continue;
            }
            boolean expired = e.status.equals("RUNNING") && (e.leaseUntil == null || !now.isBefore(e.leaseUntil));
            if (!e.status.equals("QUEUED") && !expired) continue;
            String required = handlerCapability.get(e.type);
            if (required == null) throw new JobException("UNKNOWN_HANDLER");
            if (capabilities == null || !capabilities.contains(required)) {
                // 缺少必要能力不得退化成无锁领取
                throw new JobException("MISSING_CAPABILITY");
            }
            e.status = "RUNNING";
            e.attempts++;
            e.generation++;
            e.leaseOwner = worker;
            e.leaseUntil = now.plus(leaseTtl);
            return new Lease(e.id, e.generation, e.attempts, worker);
        }
        return null;
    }

    /** 续租：仅当前代次持有者且租约未过期可续；旧代次无法续租。 */
    public synchronized boolean renew(Lease lease, Instant now, Duration ttl) {
        Entry e = validLease(lease, now);
        e.leaseUntil = now.plus(ttl);
        return true;
    }

    /** 提交结果：仅当前代次且租约未过期的持有者可提交，且只能写入一次；旧代次/过期提交零行且不覆盖。 */
    public synchronized boolean complete(Lease lease, String result, Instant now) {
        Entry e = validLease(lease, now);
        if ("SUCCEEDED".equals(e.status)) return false;
        e.status = "SUCCEEDED";
        e.result = result;
        e.resultGenerationOwner = lease.worker() + "#" + lease.generation();
        e.leaseOwner = null;
        e.leaseUntil = null;
        return true;
    }

    /** 失败处理：未耗尽回队列重试；达到上限进入 FAILED 终态，不再被领取，不无限循环。超时/旧代次拒绝。 */
    public synchronized boolean fail(Lease lease, String reason, Instant now) {
        Entry e = validLease(lease, now);
        e.leaseOwner = null;
        e.leaseUntil = null;
        if (e.attempts >= e.maxAttempts) {
            e.status = "FAILED";
        } else {
            e.status = "QUEUED";
        }
        return true;
    }

    /** 取消：仅授权管理角色且同租户；跨租户/无权取消失败；已终态任务保持终态。 */
    public synchronized void cancel(String tenantId, String actorRole, String jobId) {
        Entry e = jobs.get(jobId);
        if (e == null) throw new JobException("JOB_NOT_FOUND");
        if (!e.tenantId.equals(tenantId)) throw new JobException("CROSS_TENANT_JOB");
        if (!"admin".equals(actorRole) && !"owner".equals(actorRole)) throw new JobException("FORBIDDEN_CANCEL");
        if (!e.status.equals("SUCCEEDED") && !e.status.equals("FAILED")) {
            e.status = "CANCELLED";
            e.leaseOwner = null;
            e.leaseUntil = null;
        }
    }

    /** 外部副作用：租户暂停时拦截，且必须是当前有效租约持有者，旧代次不可产生副作用。 */
    public synchronized void externalSideEffect(String tenantId, Lease lease, Instant now) {
        if (pausedTenants.contains(tenantId)) throw new JobException("TENANT_PAUSED");
        Entry e = jobs.get(lease.jobId());
        if (e == null || !e.tenantId.equals(tenantId)) throw new JobException("CROSS_TENANT_JOB");
        validLease(lease, now);
    }

    public synchronized JobView view(String jobId) {
        Entry e = jobs.get(jobId);
        if (e == null) throw new JobException("JOB_NOT_FOUND");
        return new JobView(e.id, e.tenantId, e.type, e.status, e.attempts, e.maxAttempts, e.result, e.generation);
    }

    public synchronized List<JobView> list(String tenantId) {
        List<JobView> out = new ArrayList<>();
        for (Entry e : jobs.values()) if (e.tenantId.equals(tenantId)) out.add(view(e.id));
        return out;
    }

    private Entry validLease(Lease lease, Instant now) {
        if (lease == null || now == null) throw new JobException("INVALID_INPUT");
        Entry e = jobs.get(lease.jobId());
        if (e == null) throw new JobException("JOB_NOT_FOUND");
        if (e.generation != lease.generation() || !lease.worker().equals(e.leaseOwner) || !"RUNNING".equals(e.status)) {
            throw new JobException("STALE_LEASE");
        }
        if (e.leaseUntil == null || !now.isBefore(e.leaseUntil)) {
            throw new JobException("STALE_LEASE");
        }
        return e;
    }

    private static boolean blank(String v) { return v == null || v.isBlank(); }
}
