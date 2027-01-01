package hh.audit.domain;

import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

/**
 * 审计事实聚合根：按事件追加、创建后不可修改；敏感差异在捕获时再次脱敏，
 * 对外输出只给脱敏后的不可变字段。
 */
public final class AuditFact {
    private static final Set<String> OUTCOMES = Set.of("SUCCESS", "FAILED", "REJECTED");

    /** 待捕获的已脱敏事件输入；capture 时仍会再次执行服务端脱敏作为纵深防御。 */
    public record RedactedEvent(String eventId, String tenantId, RequestId requestId, String appId, String actorId,
                                String objectId, String action, String outcome, Instant occurredAt,
                                Map<String, String> diff) {}

    private final String eventId;
    private final String tenantId;
    private final RequestId requestId;
    private final String appId;
    private final String actorId;
    private final String objectId;
    private final String action;
    private final String outcome;
    private final Instant occurredAt;
    private final RedactedDiff diff;

    private AuditFact(String eventId, String tenantId, RequestId requestId, String appId, String actorId,
                      String objectId, String action, String outcome, Instant occurredAt, RedactedDiff diff) {
        this.eventId = eventId;
        this.tenantId = tenantId;
        this.requestId = requestId;
        this.appId = appId;
        this.actorId = actorId;
        this.objectId = objectId;
        this.action = action;
        this.outcome = outcome;
        this.occurredAt = occurredAt;
        this.diff = diff;
    }

    /** 捕获审计事实：校验必填字段、归一化时间为 Instant，并在服务端完成脱敏。 */
    public static AuditFact capture(RedactedEvent event) {
        if (event == null) {
            throw new AuditDomainException("MALFORMED_EVENT");
        }
        requireText(event.eventId());
        requireText(event.tenantId());
        if (event.requestId() == null) {
            throw new AuditDomainException("INVALID_REQUEST_ID");
        }
        requireText(event.action());
        if (event.occurredAt() == null) {
            throw new AuditDomainException("INVALID_TIME");
        }
        if (event.outcome() == null || !OUTCOMES.contains(event.outcome())) {
            throw new AuditDomainException("INVALID_OUTCOME");
        }
        String appId = event.appId() == null ? "" : event.appId();
        String actorId = event.actorId() == null || event.actorId().isBlank() ? "anonymous" : event.actorId();
        String objectId = event.objectId() == null ? "" : event.objectId();
        return new AuditFact(event.eventId(), event.tenantId(), event.requestId(), appId, actorId, objectId,
                event.action(), event.outcome(), event.occurredAt(), RedactedDiff.redact(event.diff()));
    }

    private static void requireText(String value) {
        if (value == null || value.isBlank()) {
            throw new AuditDomainException("MALFORMED_EVENT");
        }
    }

    /** 对外审计项：字段与 API-034 契约一致，差异已脱敏且返回不可变映射。 */
    public Map<String, Object> toApiMap() {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("request_id", requestId.value());
        item.put("actor_id", actorId);
        item.put("object_id", objectId);
        item.put("action", action);
        item.put("outcome", outcome);
        item.put("occurred_at", DateTimeFormatter.ISO_INSTANT.format(occurredAt));
        item.put("diff", diff.render());
        item.put("app_id", appId);
        return Collections.unmodifiableMap(item);
    }

    public String eventId() { return eventId; }
    public String tenantId() { return tenantId; }
    public RequestId requestId() { return requestId; }
    public String appId() { return appId; }
    public String actorId() { return actorId; }
    public String objectId() { return objectId; }
    public String action() { return action; }
    public String outcome() { return outcome; }
    public Instant occurredAt() { return occurredAt; }
    public RedactedDiff diff() { return diff; }
}
