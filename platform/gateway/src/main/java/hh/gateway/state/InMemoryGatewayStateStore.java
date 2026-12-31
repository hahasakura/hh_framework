package hh.gateway.state;

import java.time.Instant;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P06 单机/测试内存状态适配器：仅用于单实例测试与本地样例，不跨副本共享，不是生产运行实现。
 * 生产环境由 {@link hh.gateway.state.GatewayStateStore} 的 PostgreSQL 适配器
 * （{@link JdbcGatewayStateStore}）保存操作上下文与操作结果。
 */
public final class InMemoryGatewayStateStore implements GatewayStateStore {
    private final Map<String, ContextData> contexts = new ConcurrentHashMap<>();
    private final Map<String, OperationData> operations = new ConcurrentHashMap<>();

    @Override
    public ContextData findContext(String contextRef) {
        return contextRef == null ? null : contexts.get(contextRef);
    }

    @Override
    public void saveContext(ContextData context) {
        contexts.put(context.contextRef(), context);
    }

    @Override
    public synchronized boolean supersedeContext(String contextRef) {
        ContextData current = contexts.get(contextRef);
        if (current == null || current.superseded()) {
            return false;
        }
        contexts.put(contextRef, new ContextData(current.contextRef(), current.subject(), current.poolId(),
                current.appId(), current.entryId(), current.tenantId(), current.memberId(), current.orgId(),
                current.tabId(), current.revision(), current.expiresAt(), true, current.sessionVersion()));
        return true;
    }

    @Override
    public OperationData findOperation(String idemKey) {
        return idemKey == null ? null : operations.get(idemKey);
    }

    @Override
    public void saveOperation(OperationData operation) {
        operations.put(operation.idemKey(), operation);
    }

    @Override
    public synchronized boolean compareAndSetOperation(String idemKey, String expectedState, String expectedResultRef,
                                                       OperationData next) {
        OperationData current = operations.get(idemKey);
        if (current == null || !current.state().equals(expectedState)
                || !Objects.equals(current.resultRef(), expectedResultRef)) {
            return false;
        }
        operations.put(idemKey, next);
        return true;
    }

    @Override
    public boolean hasOpenUnknown(String actor, String tenantId, String action, Instant now) {
        for (OperationData operation : operations.values()) {
            if (operation.actor().equals(actor) && operation.tenantId().equals(tenantId)
                    && operation.action().equals(action) && "UNKNOWN".equals(operation.state())
                    && now.isBefore(operation.expiresAt())) {
                return true;
            }
        }
        return false;
    }
}
