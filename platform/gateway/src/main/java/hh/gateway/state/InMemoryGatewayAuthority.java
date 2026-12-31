package hh.gateway.state;

import java.security.PublicKey;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P06 单机/测试内存权威适配器：仅用于本地单实例测试与既有样例，不是生产运行实现，也不跨副本共享。
 * 正式运行由集成装配接入 H07/H09/目录/应用的公开端口实现 {@link GatewayAuthority}。
 */
public final class InMemoryGatewayAuthority implements GatewayAuthority {

    private final Map<String, SigningKeyView> keys = new ConcurrentHashMap<>();
    private final Set<String> revokedJtis = ConcurrentHashMap.newKeySet();
    private final Map<String, List<MemberView>> members = new ConcurrentHashMap<>();
    private final Map<String, EntryView> entries = new ConcurrentHashMap<>();
    private final Map<String, SessionView> sessions = new ConcurrentHashMap<>();

    @Override
    public synchronized List<SigningKeyView> signingKeys() {
        return List.copyOf(keys.values());
    }

    @Override
    public boolean tokenRevoked(String poolId, String jti) {
        return jti != null && revokedJtis.contains(jti);
    }

    @Override
    public SessionView session(String poolId, String subject) {
        return sessions.get(poolId + "|" + subject);
    }

    @Override
    public List<MemberView> members(String poolId, String subject) {
        return List.copyOf(members.getOrDefault(poolId + "|" + subject, List.of()));
    }

    @Override
    public EntryView entry(String entryId) {
        return entryId == null ? null : entries.get(entryId);
    }

    // ---------- 以下为测试/本地适配器可控写入接口 ----------

    public synchronized void registerKey(String kid, PublicKey key, String state, Instant overlapUntil) {
        keys.put(kid, new SigningKeyView(kid, key, state, overlapUntil));
    }

    public synchronized void rotateKey(String newKid, PublicKey newKey, Instant now, Duration overlap) {
        Map<String, SigningKeyView> next = new LinkedHashMap<>();
        for (Map.Entry<String, SigningKeyView> entry : keys.entrySet()) {
            SigningKeyView view = entry.getValue();
            if ("ACTIVE".equals(view.state())) {
                next.put(entry.getKey(), new SigningKeyView(view.kid(), view.key(), "RETIRING", now.plus(overlap)));
            } else {
                next.put(entry.getKey(), view);
            }
        }
        next.put(newKid, new SigningKeyView(newKid, newKey, "ACTIVE", null));
        keys.clear();
        keys.putAll(next);
    }

    public synchronized void revokeKey(String kid) {
        SigningKeyView view = keys.get(kid);
        if (view != null) {
            keys.put(kid, new SigningKeyView(view.kid(), view.key(), "REVOKED", null));
        }
    }

    public void revokeToken(String jti) {
        if (jti != null && !jti.isBlank()) {
            revokedJtis.add(jti);
        }
    }

    public synchronized void registerMember(String memberId, String subject, String poolId, String tenantId,
                                            String orgId, boolean disabled) {
        String key = poolId + "|" + subject;
        List<MemberView> current = new ArrayList<>(members.getOrDefault(key, List.of()));
        current.removeIf(member -> member.memberId().equals(memberId));
        current.add(new MemberView(memberId, subject, poolId, tenantId, orgId, disabled));
        members.put(key, List.copyOf(current));
        // 本地测试默认给主体一个活跃共享会话（版本 1），生产由 H09 权威会话端口提供
        sessions.putIfAbsent(key, new SessionView(1, false, Instant.parse("2999-01-01T00:00:00Z")));
    }

    public synchronized void registerEntry(String entryId, String appId, String tenantId, String memberId, String orgId) {
        entries.put(entryId, new EntryView(entryId, appId, tenantId, memberId, orgId));
    }

    /** 测试模拟会话撤销/版本推进（真实环境由 H09 退出/重登推进）。 */
    public void setSession(String poolId, String subject, int version, boolean revoked, Instant expiresAt) {
        sessions.put(poolId + "|" + subject, new SessionView(version, revoked, expiresAt));
    }
}
