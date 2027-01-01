package hh.runtime.domain;

import java.util.List;

/**
 * M05 仓储端口：按乐观版本保存实例。保存时校验期望版本，旧版本不得覆盖（写结果未知先读回）。
 */
public interface ApprovalInstanceRepository {
    ApprovalInstance find(String instanceId);

    /** 以 expectedVersion 做乐观锁保存；版本已前进抛 VERSION_CONFLICT。 */
    void save(ApprovalInstance instance, int expectedVersion);

    /** 全量实例视图，用于待办与本人申请查询（生产实现由基础设施提供）。 */
    List<ApprovalInstance> findAll();
}
