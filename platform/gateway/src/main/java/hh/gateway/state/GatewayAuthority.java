package hh.gateway.state;

import java.security.PublicKey;
import java.time.Instant;
import java.util.List;

/**
 * P06 网关权威状态读取端口：令牌撤销、共享会话版本、成员、应用入口与签名公钥分别归属
 * H07/H09/目录/目录服务等上游领域，网关只能经公开端口读取，禁止直接查询其他领域私有表。
 * 实现方应将权威数据保存在 PostgreSQL 等权威存储；不可用时应抛出 {@link AuthorityUnavailable}，网关失败关闭。
 */
public interface GatewayAuthority {

    /** 签名公钥视图（来源于 H04/JWKS 权威源）：state 为 ACTIVE/RETIRING/REVOKED。 */
    record SigningKeyView(String kid, PublicKey key, String state, Instant overlapUntil) {
    }

    /** 共享会话状态视图（来源于 H09 shared_session）：version 单调递增，revoked 表示会话撤销。 */
    record SessionView(int version, boolean revoked, Instant expiresAt) {
    }

    /** 成员状态视图（来源于目录服务公开成员查询）：disabled 包含停用/离职/生命周期失效。 */
    record MemberView(String memberId, String subject, String poolId, String tenantId, String orgId, boolean disabled) {
    }

    /** 应用入口视图（来源于目录/应用入口公开查询）。 */
    record EntryView(String entryId, String appId, String tenantId, String memberId, String orgId) {
    }

    /** 权威源不可用或读取失败：网关不得降级放权，应拒绝受保护请求并报告不可用。 */
    final class AuthorityUnavailable extends RuntimeException {
        public AuthorityUnavailable(String reason) {
            super(reason);
        }

        public AuthorityUnavailable(String reason, Throwable cause) {
            super(reason, cause);
        }
    }

    /** 当前可信签名公钥快照（用于本地可重建缓存加载）。 */
    List<SigningKeyView> signingKeys();

    /** 令牌撤销状态（按池 + jti）。 */
    boolean tokenRevoked(String poolId, String jti);

    /** 共享会话状态；未知返回 null。 */
    SessionView session(String poolId, String subject);

    /** 按用户池 + 主体返回全部企业成员身份（同一主体可在多个企业拥有成员身份）。 */
    List<MemberView> members(String poolId, String subject);

    /**
     * 带请求时间的成员权威读取：默认委托无时间重载以兼容既有适配器；
     * 生产适配器应覆盖本方法，按调用方请求时间判定成员/组织分配有效期并与网关缓存时间基准一致。
     */
    default List<MemberView> members(String poolId, String subject, Instant now) {
        return members(poolId, subject);
    }

    /** 按入口标识返回入口登记信息；未知返回 null。 */
    EntryView entry(String entryId);
}
