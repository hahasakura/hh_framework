package hh.audit.domain;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Collection;

/**
 * 留存策略聚合根：按租户保存保留天数、冻结标记与乐观锁版本。
 * 预览只读计算可清数量，冻结记录不计入可清数量，未定保留期禁止清理。
 */
public final class RetentionPolicy {
    private final String tenantId;
    private final Integer days;
    private final boolean freeze;
    private final int version;

    /** 保留预览结果：只返回计数与策略元数据，不执行任何删除。 */
    public record Preview(long count, long frozen, int version, Integer days) {
        public Preview {
            if (count < 0 || frozen < 0) {
                throw new AuditDomainException("INVALID_PREVIEW");
            }
        }
    }

    public RetentionPolicy(String tenantId, Integer days, boolean freeze, int version) {
        if (tenantId == null || tenantId.isBlank()) {
            throw new AuditDomainException("INVALID_TENANT");
        }
        if (days != null && days <= 0) {
            throw new AuditDomainException("INVALID_RETENTION_DAYS");
        }
        if (version < 1) {
            throw new AuditDomainException("INVALID_VERSION");
        }
        this.tenantId = tenantId;
        this.days = days;
        this.freeze = freeze;
        this.version = version;
    }

    /** 未定保留期的初始策略：允许存在但禁止清理与预览放行。 */
    public static RetentionPolicy undecided(String tenantId) {
        return new RetentionPolicy(tenantId, null, false, 1);
    }

    /** 调整策略：校验期望版本与保留天数，旧版本不得覆盖，成功后版本递增。 */
    public RetentionPolicy update(Integer newDays, boolean newFreeze, int expectedVersion) {
        if (expectedVersion != version) {
            throw new AuditDomainException("VERSION_CONFLICT");
        }
        if (newDays == null || newDays <= 0) {
            throw new AuditDomainException("RETENTION_UNDECIDED");
        }
        return new RetentionPolicy(tenantId, newDays, newFreeze, version + 1);
    }

    /**
     * 只读清理预览：以 asOf 的瞬时时间减去保留天数得到截止点，
     * 早于截止点且未冻结的记录计入 count；冻结记录计入 frozen；截止点本身不计入。
     * 时区偏移在调用方已归一为 Instant，因此跨时区边界按同一时刻准确命中。
     */
    public Preview preview(Instant asOf, Collection<AuditFact> facts, FreezeReader freezeReader) {
        if (asOf == null) {
            throw new AuditDomainException("INVALID_TIME");
        }
        if (facts == null || freezeReader == null) {
            throw new AuditDomainException("MALFORMED_QUERY");
        }
        if (days == null) {
            throw new AuditDomainException("RETENTION_UNDECIDED");
        }
        Instant cutoff = asOf.minus(days, ChronoUnit.DAYS);
        long cleanable = 0;
        long frozenCount = 0;
        for (AuditFact fact : facts) {
            if (fact == null) {
                continue;
            }
            if (!tenantId.equals(fact.tenantId())) {
                throw new AuditDomainException("CROSS_TENANT_AUDIT");
            }
            if (!fact.occurredAt().isBefore(cutoff)) {
                continue;
            }
            if (freeze || freezeReader.isFrozen(fact)) {
                frozenCount++;
            } else {
                cleanable++;
            }
        }
        return new Preview(cleanable, frozenCount, version, days);
    }

    public String tenantId() { return tenantId; }
    public Integer days() { return days; }
    public boolean freeze() { return freeze; }
    public int version() { return version; }
}
