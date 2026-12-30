package hh.events;

import java.time.Instant;
import java.util.Objects;

/** Generic event envelope; tables are owned by the producing module migration. */
public record EventEnvelope(String eventId, String tenantId, String eventType, String payload,
                            long seq, Instant occurredAt) {
    public EventEnvelope {
        Objects.requireNonNull(eventId);
        Objects.requireNonNull(tenantId);
        Objects.requireNonNull(eventType);
        Objects.requireNonNull(payload);
        Objects.requireNonNull(occurredAt);
    }
}