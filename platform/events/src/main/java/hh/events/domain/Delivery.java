package hh.events.domain;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * M01 复用基础事务发件箱并交付可靠投递：事件与业务同事务暂存，仅提交后对外可见；
 * 回滚无外发；未知版本隔离不投递；扫描者必须持有必要锁能力；
 * 领取使用租约 + 代次 fencing，延迟返回的旧代次不能确认新一轮投递；
 * 发送后确认前中断可恢复重派，消费者按事件标识幂等只产生一次业务效果；
 * 无法去重的外部渠道缺少回执时先核对、不盲目补发。
 */
public final class Delivery {
    public static final class DeliveryException extends RuntimeException {
        private final String reason;
        public DeliveryException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Lease(String leaseId, String eventId, long generation, String worker) {
    }

    public record EventView(String eventId, String txId, String type, String payload, int schemaVersion,
                            String status, long generation, String result) {
    }

    public record ChannelResult(String state, boolean businessApplied) {
    }

    private static final class OutboxEvent {
        String eventId;
        String txId;
        String type;
        String payload;
        int schemaVersion;
        String status = "STAGED";
        int attempts = 0;
        long generation = 0;
        String leaseOwner;
        Instant leaseUntil;
        String result;
    }

    private static final class Tx {
        String txId;
        boolean open = true;
        final List<OutboxEvent> staged = new ArrayList<>();
    }

    public static final class ExternalChannel {
        final boolean dedupCapable;
        final Map<String, Integer> deliveries = new LinkedHashMap<>();
        final Map<String, String> receipts = new LinkedHashMap<>();
        final Set<String> businessEffects = new LinkedHashSet<>();

        public ExternalChannel(boolean dedupCapable) { this.dedupCapable = dedupCapable; }
        public synchronized Map<String, Integer> deliveries() { return Map.copyOf(deliveries); }
        public synchronized Set<String> businessEffects() { return Set.copyOf(businessEffects); }
        public synchronized void putReceipt(String eventId, String receipt) { receipts.put(eventId, receipt); }
        public synchronized void clearReceipt(String eventId) { receipts.remove(eventId); }
        public synchronized boolean hasReceipt(String eventId) { return receipts.containsKey(eventId); }
    }

    private final Map<String, Tx> txs = new LinkedHashMap<>();
    private final Map<String, OutboxEvent> events = new LinkedHashMap<>();
    private final Set<String> delivered = new LinkedHashSet<>();
    private final Set<String> appliedConsumers = new LinkedHashSet<>();
    private final int supportedSchemaVersion;
    private final String requiredLockCapability;
    private long seq = 0;

    public Delivery(int supportedSchemaVersion, String requiredLockCapability) {
        if (supportedSchemaVersion <= 0 || requiredLockCapability == null || requiredLockCapability.isBlank()) {
            throw new DeliveryException("INVALID_INPUT");
        }
        this.supportedSchemaVersion = supportedSchemaVersion;
        this.requiredLockCapability = requiredLockCapability;
    }

    public synchronized void beginTx(String txId) {
        if (txId == null || txId.isBlank() || txs.containsKey(txId)) throw new DeliveryException("INVALID_INPUT");
        Tx tx = new Tx();
        tx.txId = txId;
        txs.put(txId, tx);
    }

    /** 在同事务内登记外发事件（尚未对外可见）。 */
    public synchronized String append(String txId, String type, String payload, int schemaVersion) {
        Tx tx = txs.get(txId);
        if (tx == null || !tx.open) throw new DeliveryException("TX_NOT_OPEN");
        OutboxEvent e = new OutboxEvent();
        e.eventId = "evt-" + (++seq);
        e.txId = txId; e.type = type; e.payload = payload; e.schemaVersion = schemaVersion;
        e.status = "STAGED";
        tx.staged.add(e);
        events.put(e.eventId, e);
        return e.eventId;
    }

    /** 提交事务：暂存事件转 QUEUED（未知 schema 版本隔离），未提交前不可见不可投递。 */
    public synchronized void commitTx(String txId) {
        Tx tx = txs.get(txId);
        if (tx == null || !tx.open) throw new DeliveryException("TX_NOT_OPEN");
        tx.open = false;
        for (OutboxEvent e : tx.staged) {
            e.status = e.schemaVersion == supportedSchemaVersion ? "QUEUED" : "QUARANTINED_UNKNOWN_VERSION";
        }
    }

    /** 回滚事务：无外发事件可见。 */
    public synchronized void rollbackTx(String txId) {
        Tx tx = txs.get(txId);
        if (tx == null || !tx.open) throw new DeliveryException("TX_NOT_OPEN");
        tx.open = false;
        for (OutboxEvent e : tx.staged) {
            events.remove(e.eventId);
        }
        tx.staged.clear();
    }

    /** 扫描并领取可投递事件：必须持有必要锁能力，否则拒绝启动领取器。 */
    public synchronized Lease claim(String worker, Set<String> capabilities, Instant now, Duration ttl) {
        if (worker == null || worker.isBlank() || now == null || ttl == null || ttl.isNegative()) {
            throw new DeliveryException("INVALID_INPUT");
        }
        if (capabilities == null || !capabilities.contains(requiredLockCapability)) {
            // 缺少必要锁能力拒绝领取，不退化成无锁扫描
            throw new DeliveryException("MISSING_LOCK_CAPABILITY");
        }
        for (OutboxEvent e : events.values()) {
            if (!"QUEUED".equals(e.status) && !"IN_FLIGHT".equals(e.status)) continue;
            boolean expired = "IN_FLIGHT".equals(e.status) && (e.leaseUntil == null || !now.isBefore(e.leaseUntil));
            if ("IN_FLIGHT".equals(e.status) && !expired) continue;
            e.status = "IN_FLIGHT";
            e.attempts++;
            e.generation++;
            e.leaseOwner = worker;
            e.leaseUntil = now.plus(ttl);
            return new Lease("lease-" + e.eventId + "-" + e.generation, e.eventId, e.generation, worker);
        }
        return null;
    }

    /**
     * 投递到外部渠道并模拟消费者业务效果（按事件标识幂等仅一次）。
     * 无法去重渠道缺少回执时返回 RECONCILE_REQUIRED，不盲目补发。
     */
    public synchronized ChannelResult send(Lease lease, ExternalChannel channel, Instant now) {
        OutboxEvent e = validLease(lease, now);
        if (channel == null) throw new DeliveryException("INVALID_INPUT");
        if (channel.dedupCapable) {
            // 支持去重：同事件重投不会再次产生业务效果
            channel.deliveries.merge(e.eventId, 1, Integer::sum);
            channel.businessEffects.add(e.eventId);
            return new ChannelResult("SENT", true);
        }
        if (!channel.receipts.containsKey(e.eventId)) {
            // 无法去重且缺少回执：先核对，不盲目补发
            return new ChannelResult("RECONCILE_REQUIRED", false);
        }
        channel.deliveries.merge(e.eventId, 1, Integer::sum);
        channel.businessEffects.add(e.eventId);
        return new ChannelResult("SENT", true);
    }

    /** 确认投递：仅当前有效代次可确认；延迟返回的旧代次不得确认新一轮投递；重复确认幂等。 */
    public synchronized boolean confirm(Lease lease, String receipt, Instant now) {
        OutboxEvent e = events.get(lease.eventId());
        if (e == null) throw new DeliveryException("EVENT_NOT_FOUND");
        if (e.generation != lease.generation() || !lease.worker().equals(e.leaseOwner) || !"IN_FLIGHT".equals(e.status)) {
            throw new DeliveryException("STALE_GENERATION");
        }
        if (e.leaseUntil == null || !now.isBefore(e.leaseUntil)) {
            throw new DeliveryException("STALE_GENERATION");
        }
        if (receipt == null || receipt.isBlank()) throw new DeliveryException("RECEIPT_REQUIRED");
        e.status = "DELIVERED";
        e.result = receipt;
        e.leaseOwner = null; e.leaseUntil = null;
        delivered.add(e.eventId);
        return true;
    }

    /** 无法去重渠道核对回执后补记确认（仅当前代次），核对前不重复发送。 */
    public synchronized boolean reconcileAndConfirm(Lease lease, ExternalChannel channel, Instant now) {
        OutboxEvent e = validLease(lease, now);
        if (channel == null || !channel.receipts.containsKey(e.eventId)) {
            throw new DeliveryException("RECONCILE_REQUIRED");
        }
        return confirm(lease, channel.receipts.get(e.eventId), now);
    }

    /** 消费者业务效果：同一消费者对同一事件只产生一次业务效果（重复投递不再执行）。 */
    public synchronized boolean applyBusinessEffect(String consumer, String eventId) {
        if (consumer == null || eventId == null) throw new DeliveryException("INVALID_INPUT");
        OutboxEvent e = events.get(eventId);
        if (e == null || !"DELIVERED".equals(e.status) && !"IN_FLIGHT".equals(e.status)) {
            return false;
        }
        String key = consumer + "|" + eventId;
        if (!appliedConsumers.add(key)) {
            return false; // 重复投递不再次执行业务操作
        }
        return true;
    }

    public synchronized boolean isVisible(String eventId) {
        OutboxEvent e = events.get(eventId);
        return e != null && !"STAGED".equals(e.status);
    }

    public synchronized EventView view(String eventId) {
        OutboxEvent e = events.get(eventId);
        if (e == null) throw new DeliveryException("EVENT_NOT_FOUND");
        return new EventView(e.eventId, e.txId, e.type, e.payload, e.schemaVersion, e.status, e.generation, e.result);
    }

    public synchronized List<EventView> all() {
        List<EventView> out = new ArrayList<>();
        for (OutboxEvent e : events.values()) out.add(view(e.eventId));
        return out;
    }

    private OutboxEvent validLease(Lease lease, Instant now) {
        if (lease == null || now == null) throw new DeliveryException("INVALID_INPUT");
        OutboxEvent e = events.get(lease.eventId());
        if (e == null) throw new DeliveryException("EVENT_NOT_FOUND");
        if (e.generation != lease.generation() || !Objects.equals(lease.worker(), e.leaseOwner)
                || !"IN_FLIGHT".equals(e.status) || e.leaseUntil == null || !now.isBefore(e.leaseUntil)) {
            throw new DeliveryException("STALE_GENERATION");
        }
        return e;
    }
}
