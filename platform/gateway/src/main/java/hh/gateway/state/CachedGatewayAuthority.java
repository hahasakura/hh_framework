package hh.gateway.state;

import java.time.Duration;
import java.security.PublicKey;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * P06 本地可重建缓存包装：签名公钥、令牌撤销、共享会话版本、成员与入口均带 TTL；
 * 到期后按原键重新向权威端口加载（明确失效与重载机制），上游不可用时失败关闭。
 * 缓存只保存可重建副本，不承担权威写入；撤销/停用/授权变化的生效上限由 maxStaleness 控制。
 */
public final class CachedGatewayAuthority implements GatewayAuthority {
    private final GatewayAuthority source;
    private final Duration maxStaleness;
    private final Map<String, CacheSlot<?>> slots = new ConcurrentHashMap<>();

    private static final class CacheSlot<T> {
        volatile T value;
        volatile long loadedAtMillis;
        volatile boolean loaded;
    }

    public CachedGatewayAuthority(GatewayAuthority source, Duration maxStaleness) {
        if (source == null || maxStaleness == null || maxStaleness.isNegative()) {
            throw new IllegalArgumentException("invalid authority cache configuration");
        }
        this.source = source;
        this.maxStaleness = maxStaleness;
    }

    public GatewayAuthority source() {
        return source;
    }

    public Duration maxStaleness() {
        return maxStaleness;
    }

    /** 主动失效全部缓存：密钥轮换/撤销事件或测试变更后使用。 */
    public void invalidateAll() {
        slots.clear();
    }

    public void invalidate(String key) {
        slots.remove(key);
    }

    @SuppressWarnings("unchecked")
    private <T> T cached(String key, Instant now, Loader<T> loader) {
        CacheSlot<T> slot = (CacheSlot<T>) slots.computeIfAbsent(key, ignored -> new CacheSlot<T>());
        T value = slot.value;
        long nowMillis = now == null ? System.currentTimeMillis() : now.toEpochMilli();
        boolean stale = !slot.loaded || nowMillis - slot.loadedAtMillis >= maxStaleness.toMillis()
                || nowMillis < slot.loadedAtMillis;
        if (stale) {
            synchronized (slot) {
                value = slot.value;
                long currentMillis = now == null ? System.currentTimeMillis() : now.toEpochMilli();
                if (!slot.loaded || currentMillis - slot.loadedAtMillis >= maxStaleness.toMillis()
                        || currentMillis < slot.loadedAtMillis) {
                    try {
                        value = loader.load();
                    } catch (AuthorityUnavailable failure) {
                        throw failure;
                    } catch (RuntimeException failure) {
                        throw new AuthorityUnavailable("AUTHORITY_READ_FAILED", failure);
                    }
                    slot.value = value;
                    slot.loadedAtMillis = currentMillis;
                    slot.loaded = true;
                }
            }
        }
        return value;
    }

    private interface Loader<T> {
        T load();
    }

    public List<SigningKeyView> signingKeys(Instant now) {
        return cached("keys", now, () -> List.copyOf(source.signingKeys()));
    }

    @Override
    public List<SigningKeyView> signingKeys() {
        return signingKeys(null);
    }

    public boolean tokenRevoked(String poolId, String jti, Instant now) {
        String key = "revoked|" + poolId + "|" + jti;
        return cached(key, now, () -> source.tokenRevoked(poolId, jti));
    }

    @Override
    public boolean tokenRevoked(String poolId, String jti) {
        return tokenRevoked(poolId, jti, null);
    }

    public SessionView session(String poolId, String subject, Instant now) {
        return cached("session|" + poolId + "|" + subject, now, () -> source.session(poolId, subject));
    }

    @Override
    public SessionView session(String poolId, String subject) {
        return session(poolId, subject, null);
    }

    public List<MemberView> members(String poolId, String subject, Instant now) {
        List<MemberView> loaded = cached("members|" + poolId + "|" + subject, now,
                () -> List.copyOf(source.members(poolId, subject, now)));
        return loaded == null ? List.of() : loaded;
    }

    @Override
    public List<MemberView> members(String poolId, String subject) {
        return members(poolId, subject, null);
    }

    public EntryView entry(String entryId, Instant now) {
        if (entryId == null) {
            return null;
        }
        return cached("entry|" + entryId, now, () -> source.entry(entryId));
    }

    @Override
    public EntryView entry(String entryId) {
        return entry(entryId, null);
    }
}

