package hh.audit.application;

import hh.audit.domain.AuditDomainException;
import hh.audit.domain.AuditFact;
import hh.audit.domain.FreezeReader;
import hh.audit.domain.RetentionPolicy;

import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/**
 * 审计中心应用服务：组合审计事实聚合与留存策略聚合，
 * 查询按租户隔离并只返回服务端脱敏结果；写入只追加；预览零删除。
 */
public final class AuditCenterService {
    /** API-034 查询条件；page/size 归一化，时间范围为左闭右开。 */
    public record AuditQuery(String tenantId, String appId, String action, String objectId, String requestId,
                             String actorId, Instant from, Instant to, int page, int size) {
        public AuditQuery {
            if (tenantId == null || tenantId.isBlank()) {
                throw new AuditDomainException("INVALID_TENANT");
            }
            if (from != null && to != null && !from.isBefore(to)) {
                throw new AuditDomainException("INVALID_TIME_RANGE");
            }
            if (page < 1) {
                page = 1;
            }
            if (size < 1) {
                size = 20;
            }
            if (size > 100) {
                size = 100;
            }
        }

        public static AuditQuery ofTenant(String tenantId) {
            return new AuditQuery(tenantId, null, null, null, null, null, null, null, 1, 20);
        }
    }

    /** 审计分页结果：items 只包含脱敏后的不可变映射。 */
    public record AuditPage(List<Map<String, Object>> items, long total, int page, int size, String requestId) {}

    private final AuditRepository repository;
    private final RetentionPolicyRepository policies;
    private final FreezeReader freezeReader;
    private final Clock clock;

    public AuditCenterService(AuditRepository repository, RetentionPolicyRepository policies,
                              FreezeReader freezeReader, Clock clock) {
        if (repository == null || policies == null || freezeReader == null) {
            throw new AuditDomainException("MALFORMED_WIRING");
        }
        this.repository = repository;
        this.policies = policies;
        this.freezeReader = freezeReader;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    /** 追加已捕获事实；重投幂等由仓储保证。 */
    public AuditFact append(AuditFact fact) {
        if (fact == null) {
            throw new AuditDomainException("MALFORMED_EVENT");
        }
        return repository.appendOnce(fact);
    }

    /** 从输入捕获并追加审计事实，服务端统一再次脱敏。 */
    public AuditFact captureAndAppend(AuditFact.RedactedEvent event) {
        return repository.appendOnce(AuditFact.capture(event));
    }

    /** 按租户、产品、动作、对象、请求号、操作者与时间范围检索审计，旧结果不跨租户。 */
    public AuditPage query(AuditQuery query, String requestId) {
        if (query == null) {
            throw new AuditDomainException("MALFORMED_QUERY");
        }
        List<AuditFact> matched = new ArrayList<>();
        for (AuditFact fact : repository.findByTenant(query.tenantId())) {
            if (!matches(query, fact)) {
                continue;
            }
            matched.add(fact);
        }
        matched.sort(Comparator.comparing(AuditFact::occurredAt).reversed().thenComparing(AuditFact::eventId));
        long total = matched.size();
        int fromIndex = Math.min((query.page() - 1) * query.size(), matched.size());
        int toIndex = Math.min(fromIndex + query.size(), matched.size());
        List<Map<String, Object>> items = new ArrayList<>();
        for (AuditFact fact : matched.subList(fromIndex, toIndex)) {
            items.add(fact.toApiMap());
        }
        return new AuditPage(List.copyOf(items), total, query.page(), query.size(),
                requestId == null || requestId.isBlank() ? "req" : requestId);
    }

    /** 导出脱敏审计项：复用查询与脱敏映射，不含任何原始敏感值。 */
    public List<Map<String, Object>> exportRedacted(AuditQuery query, String requestId) {
        AuditQuery bounded = new AuditQuery(query.tenantId(), query.appId(), query.action(), query.objectId(),
                query.requestId(), query.actorId(), query.from(), query.to(), 1, 100);
        return query(bounded, requestId).items();
    }

    /** API-044 留存预览：只读统计，不删除任何事实；未定保留期直接拒绝。 */
    public RetentionPolicy.Preview previewRetention(String tenantId, Instant before) {
        if (tenantId == null || tenantId.isBlank()) {
            throw new AuditDomainException("INVALID_TENANT");
        }
        Instant asOf = before == null ? clock.instant() : before;
        RetentionPolicy policy = policies.findByTenant(tenantId).orElseGet(() -> RetentionPolicy.undecided(tenantId));
        return policy.preview(asOf, repository.findByTenant(tenantId), freezeReader);
    }

    /** API-045 更新留存策略：要求审计管理权限与期望版本，拒绝时不产生任何增量。 */
    public int updateRetention(String tenantId, boolean hasAuditManagePermission, Integer days, boolean freeze,
                               int expectedVersion) {
        if (!hasAuditManagePermission) {
            throw new AuditDomainException("FORBIDDEN");
        }
        RetentionPolicy current = policies.findByTenant(tenantId).orElseGet(() -> RetentionPolicy.undecided(tenantId));
        RetentionPolicy updated = current.update(days, freeze, expectedVersion);
        return policies.save(updated, expectedVersion).version();
    }

    private static boolean matches(AuditQuery query, AuditFact fact) {
        if (!fact.tenantId().equals(query.tenantId())) {
            return false;
        }
        if (query.appId() != null && !query.appId().equals(fact.appId())) {
            return false;
        }
        if (query.action() != null && !query.action().equals(fact.action())) {
            return false;
        }
        if (query.objectId() != null && !query.objectId().equals(fact.objectId())) {
            return false;
        }
        if (query.requestId() != null && !query.requestId().equals(fact.requestId().value())) {
            return false;
        }
        if (query.actorId() != null && !query.actorId().equals(fact.actorId())) {
            return false;
        }
        if (query.from() != null && fact.occurredAt().isBefore(query.from())) {
            return false;
        }
        return query.to() == null || fact.occurredAt().isBefore(query.to());
    }
}
