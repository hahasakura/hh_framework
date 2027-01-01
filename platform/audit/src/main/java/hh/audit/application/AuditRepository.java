package hh.audit.application;

import hh.audit.domain.AuditFact;

import java.util.List;
import java.util.Optional;

/**
 * 审计事实仓储端口：只提供追加与只读查询，不暴露修改或删除能力，
 * 业务调用方无法篡改已记录事件；重投由 appendOnce 保证幂等。
 */
public interface AuditRepository {
    /** 追加一次；同一事件标识重投返回已有记录，不产生额外记录。 */
    AuditFact appendOnce(AuditFact fact);

    List<AuditFact> findByTenant(String tenantId);

    Optional<AuditFact> findByEventId(String tenantId, String eventId);
}
