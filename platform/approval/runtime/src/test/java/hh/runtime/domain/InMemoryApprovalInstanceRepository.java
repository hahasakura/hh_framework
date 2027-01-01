package hh.runtime.domain;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * M05 测试夹具：内存仓储。乐观版本控制由聚合保证，夹具只负责存取与列举；
 * 生产实现按 DB-045/046/047 落库并在这里的语义上拒绝旧版本覆盖。
 */
public final class InMemoryApprovalInstanceRepository implements ApprovalInstanceRepository {
    private final Map<String, ApprovalInstance> store = new HashMap<>();

    @Override
    public synchronized ApprovalInstance find(String instanceId) {
        ApprovalInstance instance = store.get(instanceId);
        if (instance == null) throw new ApprovalInstance.ApprovalException("INSTANCE_NOT_FOUND");
        return instance;
    }

    @Override
    public synchronized void save(ApprovalInstance instance, int expectedVersion) {
        // 旧版本不得覆盖：同实例已保存的版本更晚则拒绝
        ApprovalInstance existing = store.get(instance.instanceId());
        if (existing != null && existing.version() > instance.version()) {
            throw new ApprovalInstance.ApprovalException("VERSION_CONFLICT");
        }
        store.put(instance.instanceId(), instance);
    }

    @Override
    public synchronized List<ApprovalInstance> findAll() {
        return new ArrayList<>(store.values());
    }
}
