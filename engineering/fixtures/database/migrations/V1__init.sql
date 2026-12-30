-- F08 sample domain migration: single owner per table, composite tenant uniqueness.
CREATE TABLE hh_fact (
    tenant_id varchar(64) NOT NULL,
    business_key varchar(128) NOT NULL,
    value varchar(256),
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant_id, business_key)
);
CREATE UNIQUE INDEX ux_hh_note_tenant_business ON hh_fact (tenant_id, business_key);
CREATE TABLE hh_page_item (
    id varchar(64) PRIMARY KEY,
    created_at bigint NOT NULL,
    value varchar(256)
);
CREATE TABLE hh_job (
    id varchar(64) PRIMARY KEY,
    state varchar(32) NOT NULL,
    worker varchar(64)
);