package hh.gateway.state;

import java.security.PublicKey;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * P06 跨副本网关运行时状态存储端口：操作上下文（标签页）与操作结果五态必须跨实例共享，
 * 不能只保存在单个 JVM 的 Map 中。生产适配器使用 PostgreSQL（{@link JdbcGatewayStateStore}）；
 * {@link InMemoryGatewayStateStore} 仅用于单机测试/本地适配，明确不是多副本权威存储。
 */
public interface GatewayStateStore {

    /** 标签页操作上下文（与登录会话分离，绑定租户/成员/应用/入口/池/会话版本）。 */
    record ContextData(String contextRef, String subject, String poolId, String appId, String entryId,
                       String tenantId, String memberId, String orgId, String tabId, int revision,
                       Instant expiresAt, boolean superseded, int sessionVersion) {
    }

    /** 操作结果原键记录：状态 PROCESSING/UNKNOWN/APPLIED/FAILED/EXPIRED，终态不可变。 */
    record OperationData(String actor, String tenantId, String action, String idemKey, String state,
                         String resultRef, Instant expiresAt) {
    }

    /** 状态存储不可用或写入冲突：不得降级放权或假装成功。 */
    final class StateUnavailable extends RuntimeException {
        public StateUnavailable(String reason, Throwable cause) {
            super(reason, cause);
        }
    }

    ContextData findContext(String contextRef);

    void saveContext(ContextData context);

    /** 原子作废旧上下文：仅首次调用返回 true，其余（已作废/不存在）返回 false。 */
    boolean supersedeContext(String contextRef);

    OperationData findOperation(String idemKey);

    void saveOperation(OperationData operation);

    /** 原子推进：仅当当前状态/结果引用与期望一致时更新，返回是否成功。 */
    boolean compareAndSetOperation(String idemKey, String expectedState, String expectedResultRef,
                                   OperationData next);

    /** 是否存在未决 UNKNOWN 原键（用于禁止换键重试）。 */
    boolean hasOpenUnknown(String actor, String tenantId, String action, Instant now);
}
