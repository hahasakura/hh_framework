-- Outbox and inbox tables are owned by the producing module migration, not auto-created by Foundation.
CREATE TABLE hh_outbox (
    event_id varchar(128) PRIMARY KEY,
    tenant_id varchar(64) NOT NULL,
    event_type varchar(128) NOT NULL,
    payload text NOT NULL,
    seq bigint NOT NULL,
    published boolean NOT NULL DEFAULT false,
    occurred_at timestamptz NOT NULL DEFAULT current_timestamp
);
CREATE INDEX ix_hh_outbox_pending ON hh_outbox (seq, event_id) WHERE published = false;
CREATE TABLE hh_inbox_dedupe (
    consumer varchar(128) NOT NULL,
    event_id varchar(128) NOT NULL,
    processed_at timestamptz NOT NULL,
    PRIMARY KEY (consumer, event_id)
);
ALTER TABLE hh_fact ADD COLUMN category varchar(32) NOT NULL DEFAULT 'general';