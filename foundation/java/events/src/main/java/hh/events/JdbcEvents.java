package hh.events;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

/** JDBC transactional outbox, post-commit scan and consumer inbox dedupe. */
public final class JdbcEvents {
    private JdbcEvents() {}

    public static int append(Connection connection, EventEnvelope event) throws SQLException {
        String sql = "INSERT INTO hh_outbox(event_id, tenant_id, event_type, payload, seq, published, occurred_at) "
                + "VALUES (?, ?, ?, ?, ?, false, ?) ON CONFLICT (event_id) DO NOTHING";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, event.eventId());
            statement.setString(2, event.tenantId());
            statement.setString(3, event.eventType());
            statement.setString(4, event.payload());
            statement.setLong(5, event.seq());
            statement.setTimestamp(6, java.sql.Timestamp.from(event.occurredAt()));
            return statement.executeUpdate();
        }
    }

    public static List<EventEnvelope> claimPending(Connection connection, int limit) throws SQLException {
        if (limit < 1 || limit > 100) throw new IllegalArgumentException("invalid limit");
        String sql = "SELECT event_id, tenant_id, event_type, payload, seq, occurred_at FROM hh_outbox "
                + "WHERE published = false ORDER BY seq, event_id FOR UPDATE SKIP LOCKED LIMIT ?";
        List<EventEnvelope> events = new ArrayList<>();
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setInt(1, limit);
            try (ResultSet rs = statement.executeQuery()) {
                while (rs.next()) {
                    events.add(new EventEnvelope(rs.getString(1), rs.getString(2), rs.getString(3),
                            rs.getString(4), rs.getLong(5),
                            rs.getTimestamp(6) == null ? Instant.EPOCH : rs.getTimestamp(6).toInstant()));
                }
            }
        }
        return events;
    }

    public static int markPublished(Connection connection, String eventId) throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement(
                "UPDATE hh_outbox SET published = true WHERE event_id = ? AND published = false")) {
            statement.setString(1, eventId);
            return statement.executeUpdate();
        }
    }

    public static Optional<EventEnvelope> recoverByEventId(Connection connection, String eventId) throws SQLException {
        String sql = "SELECT event_id, tenant_id, event_type, payload, seq, occurred_at FROM hh_outbox "
                + "WHERE event_id = ?";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, eventId);
            try (ResultSet rs = statement.executeQuery()) {
                if (!rs.next()) return Optional.empty();
                return Optional.of(new EventEnvelope(rs.getString(1), rs.getString(2), rs.getString(3),
                        rs.getString(4), rs.getLong(5),
                        rs.getTimestamp(6) == null ? Instant.EPOCH : rs.getTimestamp(6).toInstant()));
            }
        }
    }

    /** Returns true exactly once per consumer/event pair; duplicate delivery has no second effect. */
    public static boolean dedupe(Connection connection, String consumer, String eventId) throws SQLException {
        String sql = "INSERT INTO hh_inbox_dedupe(consumer, event_id, processed_at) "
                + "VALUES (?, ?, current_timestamp) ON CONFLICT (consumer, event_id) DO NOTHING";
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setString(1, consumer);
            statement.setString(2, eventId);
            return statement.executeUpdate() == 1;
        }
    }
}