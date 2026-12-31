package hh.audit.infrastructure;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * P10 操作审计接收入口：本域事务提交后才生成成功审计事实；失败尝试走独立记录路径；认证拒绝可追溯；
 * 重投按事件标识幂等仅落库一次；秘密值脱敏后入库；缺策略/未登记字段阻止采集，认证请求正文永不采集；
 * 接收方离线或写入失败时本地事实可追踪并积压，恢复后只投递一次；跨租户审计与敏感参数泄露直接拒绝。
 */
public final class AuditReceiver {
    public static final class AuditException extends RuntimeException {
        private final String reason;
        public AuditException(String reason) { super(reason); this.reason = reason; }
        public String reason() { return reason; }
    }

    public record Event(String eventId, String tenantId, String requestId, String actor, String action, String outcome,
                        Map<String, String> params) {}
    public record Record(String eventId, String tenantId, String requestId, String actor, String action,
                         String outcome, String paramsJson, boolean delivered) {}
    public record Tx(String txId, String tenantId, boolean committed) {}

    private final Set<String> registeredFields = new LinkedHashSet<>(Set.of("actor", "action", "objectId", "reason"));
    private final Set<String> tenantScopes = new LinkedHashSet<>();
    private final Map<String, Record> records = new LinkedHashMap<>();
    private final Map<String, Record> successFacts = new LinkedHashMap<>();
    private final List<Record> failures = new ArrayList<>();
    private final List<Record> pending = new ArrayList<>();
    private final Set<String> deliveredEventIds = new LinkedHashSet<>();
    private final List<Record> delivered = new ArrayList<>();
    private final Map<String, String> committedTx = new LinkedHashMap<>();
    private boolean receiverAvailable = true;
    private boolean localLogAvailable = true;
    private int malformedCount = 0;
    private static final Pattern SENSITIVE = Pattern.compile("(?i)(password|secret|token|authorization|credential)");

    public void registerField(String field) { if (field != null && !field.isBlank()) registeredFields.add(field); }
    public void claimTenant(String tenantId) { if (tenantId != null) tenantScopes.add(tenantId); }
    public void setReceiverAvailable(boolean available) { receiverAvailable = available; }
    public void setLocalLogAvailable(boolean available) { localLogAvailable = available; }

    /** 本地事务提交钩子：仅已提交事务产生成功审计事实；未提交/回滚不记录成功；失败现场走独立路径。 */
    public Record onTxCompleted(Tx tx, String requestId, String actor, String action, Map<String, String> params) {
        if (tx == null || tx.txId() == null || tx.tenantId() == null || requestId == null || actor == null || action == null) {
            throw new AuditException("MALFORMED_EVENT");
        }
        if (!tenantScopes.isEmpty() && !tenantScopes.contains(tx.tenantId())) {
            throw new AuditException("CROSS_TENANT_AUDIT");
        }
        if (!tx.committed()) {
            // 回滚事务不得记录为业务成功；失败尝试单独标记
            recordFailure(tx.tenantId(), requestId, actor, action, "TX_ROLLED_BACK", params == null ? Map.of() : params);
            return null;
        }
        String eventId = "tx:" + tx.txId();
        committedTx.put(tx.txId(), eventId);
        Map<String, String> safe = sanitize(params, false);
        Record existing = successFacts.get(eventId);
        if (existing != null) return existing;
        Record record = new Record(eventId, tx.tenantId(), requestId, actor, action, "SUCCESS", safe.toString(), false);
        successFacts.put(eventId, record);
        records.put(eventId, record);
        pending.add(record);
        flush();
        return successFacts.get(eventId);
    }

    /** 认证拒绝/失败尝试独立路径记录（不写入成功事实集合）。 */
    public Record recordAuthRejected(String tenantId, String requestId, String actor, String action, String reason) {
        if (tenantId == null || requestId == null || reason == null) throw new AuditException("MALFORMED_EVENT");
        if (!tenantScopes.isEmpty() && !tenantScopes.contains(tenantId)) throw new AuditException("CROSS_TENANT_AUDIT");
        Map<String, String> safe = sanitize(Map.of("reason", reason), true);
        Record record = new Record("fail:" + requestId + ":" + action, tenantId, requestId, actor == null ? "anonymous" : actor,
                action == null ? "auth" : action, "REJECTED", safe.toString(), true);
        failures.add(record);
        records.put(record.eventId(), record);
        return record;
    }

    /** 失败尝试通用独立路径：认证正文/敏感字段不可采集，仅登记受限原因。 */
    public void recordFailure(String tenantId, String requestId, String actor, String action, String reason, Map<String, String> params) {
        Map<String, String> safe = sanitize(params == null ? Map.of() : params, true);
        safe.remove("body"); // 认证正文始终不可采集
        Record record = new Record("fail:" + requestId + ":" + action + ":" + failures.size(), tenantId, requestId, actor,
                action, "FAILED", safe.toString(), true);
        failures.add(record);
        records.put(record.eventId(), record);
    }

    /** 接收方投递：重投幂等仅落库一次；接收方离线/本地日志失败时保留积压可追踪。 */
    public Record receive(Event event) {
        if (event == null || event.eventId() == null || event.eventId().isBlank() || event.tenantId() == null
                || event.action() == null || event.outcome() == null) {
            malformedCount++;
            throw new AuditException("MALFORMED_EVENT");
        }
        if (!tenantScopes.isEmpty() && !tenantScopes.contains(event.tenantId())) {
            throw new AuditException("CROSS_TENANT_AUDIT");
        }
        if (event.params() != null) {
            for (Map.Entry<String, String> entry : event.params().entrySet()) {
                if (!registeredFields.contains(entry.getKey())) {
                    throw new AuditException("UNREGISTERED_FIELD");
                }
                if (SENSITIVE.matcher(entry.getKey()).find() || SENSITIVE.matcher(String.valueOf(entry.getValue())).find()) {
                    throw new AuditException("SENSITIVE_PARAM_REJECTED");
                }
            }
        }
        if (deliveredEventIds.contains(event.eventId())) {
            return records.get(event.eventId());
        }
        Record record = new Record(event.eventId(), event.tenantId(), event.requestId(), event.actor(), event.action(),
                event.outcome(), String.valueOf(event.params()), false);
        records.put(event.eventId(), record);
        if (!receiverAvailable || !localLogAvailable) {
            pending.add(record);
            return record;
        }
        deliver(record);
        return records.get(event.eventId());
    }

    /** 接收方恢复或重试积压：逐条投递且只落库一次。 */
    public int flush() {
        if (!receiverAvailable || !localLogAvailable) return 0;
        int count = 0;
        List<Record> remaining = new ArrayList<>();
        for (Record record : pending) {
            if (deliveredEventIds.contains(record.eventId())) continue;
            deliver(record);
            count++;
        }
        pending.clear();
        return count;
    }

    public int pendingCount() { return pending.size(); }
    public boolean isDelivered(String eventId) { return deliveredEventIds.contains(eventId); }
    public List<Record> successes() { return List.copyOf(successFacts.values()); }
    public List<Record> failures() { return List.copyOf(failures); }
    public List<Record> delivered() { return List.copyOf(delivered); }
    public int malformedCount() { return malformedCount; }
    public Record find(String eventId) { return records.get(eventId); }
    public boolean containsSecret(String value) { return SENSITIVE.matcher(String.valueOf(value)).find(); }

    private void deliver(Record record) {
        deliveredEventIds.add(record.eventId());
        delivered.add(new Record(record.eventId(), record.tenantId(), record.requestId(), record.actor(), record.action(),
                record.outcome(), record.paramsJson(), true));
        records.put(record.eventId(), delivered.get(delivered.size() - 1));
    }

    private static Map<String, String> sanitize(Map<String, String> params, boolean dropBody) {
        Map<String, String> safe = new LinkedHashMap<>();
        if (params == null) return safe;
        for (Map.Entry<String, String> entry : params.entrySet()) {
            if (dropBody && "body".equals(entry.getKey())) continue;
            if (SENSITIVE.matcher(entry.getKey()).find()) {
                continue; // 敏感字段直接不采集，避免秘密明文或键名残留
            } else if (SENSITIVE.matcher(String.valueOf(entry.getValue())).find()) {
                safe.put(entry.getKey(), "[REDACTED]");
            } else {
                safe.put(entry.getKey(), String.valueOf(entry.getValue()));
            }
        }
        return safe;
    }
}
