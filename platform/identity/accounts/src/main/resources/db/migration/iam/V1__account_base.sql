-- H02 IAM 账号基础（DB-005/065/066）：池内主体、登录标识与外部映射分表存储
CREATE TABLE account (
    id varchar(64) PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    state varchar(40) NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    admin boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    CONSTRAINT ck_account_state CHECK (state IN ('PENDING_PASSWORD', 'ACTIVE', 'LOCKED', 'DISABLED', 'CLOSED'))
);
CREATE INDEX ix_account_pool ON account (pool_id, state);

CREATE TABLE login_identifier (
    id varchar(64) PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    account_id varchar(64) NOT NULL REFERENCES account(id),
    normalized varchar(320) NOT NULL,
    raw_display varchar(320) NOT NULL,
    state varchar(40) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    -- 标识全生命周期唯一：注销后仍占据，禁止静默复用
    CONSTRAINT ux_identifier_pool_normalized UNIQUE (pool_id, normalized),
    CONSTRAINT ck_identifier_state CHECK (state IN ('ACTIVE', 'CLOSED'))
);

CREATE TABLE external_mapping (
    id varchar(64) PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    account_id varchar(64) NOT NULL REFERENCES account(id),
    provider varchar(64) NOT NULL,
    external_subject varchar(320) NOT NULL,
    state varchar(40) NOT NULL,
    verified_by varchar(128) NOT NULL,
    verification_ref varchar(320) NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    unbound_at timestamptz,
    CONSTRAINT ck_mapping_state CHECK (state IN ('VERIFIED', 'UNBOUND'))
);
CREATE UNIQUE INDEX ux_mapping_active ON external_mapping (pool_id, provider, external_subject) WHERE state = 'VERIFIED';
