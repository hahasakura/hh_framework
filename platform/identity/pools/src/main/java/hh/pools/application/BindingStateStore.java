package hh.pools.application;

/**
 * P15 应用与用户池绑定状态持久化端口（R13）：把绑定、账户、成员、会话与回执状态保存到权威 PostgreSQL；
 * 采用单文档 + 乐观版本 CAS，保存时版本必须等于加载时的版本，防止多实例无锁覆盖导致丢数据。
 */
public interface BindingStateStore {

    /** 持久化快照：revision 单调递增，payload 为服务内部编码的状态文本（不含明文凭据）。 */
    record Snapshot(long revision, String payload) {
    }

    /** 读取当前权威状态；空库返回 revision=0、payload="" 的快照。 */
    Snapshot load();

    /** 保存并递增版本；expectedRevision 与当前不一致时抛出 VERSION_CONFLICT，返回新版本。 */
    long save(String payload, long expectedRevision);
}
