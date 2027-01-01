package hh.audit.application;

import hh.audit.domain.RetentionPolicy;

import java.util.Optional;

/** 留存策略仓储端口：保存时按期望版本做乐观锁校验，禁止旧版本覆盖新版本。 */
public interface RetentionPolicyRepository {
    Optional<RetentionPolicy> findByTenant(String tenantId);

    RetentionPolicy save(RetentionPolicy policy, int expectedVersion);
}
