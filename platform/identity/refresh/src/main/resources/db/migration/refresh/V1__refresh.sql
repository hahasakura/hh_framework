-- H09 刷新令牌族（DB-063/DB-069 续）：共享会话版本、刷新族、一次性轮换令牌（仅存摘要）、请求对账与脱敏事件
CREATE TABLE shared_session (
    pool_id text NOT NULL,
    subject text NOT NULL,
    version integer NOT NULL,
    revoked boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (pool_id, subject)
);

CREATE TABLE refresh_family (
    family_id text PRIMARY KEY,
    pool_id text NOT NULL,
    subject text NOT NULL,
    client_id text NOT NULL,
    session_version integer NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
    current_generation integer NOT NULL,
    version integer NOT NULL,
    max_expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    revoked_reason text
);

CREATE INDEX refresh_family_subject_idx ON refresh_family (pool_id, subject, status);

CREATE TABLE refresh_token (
    token_hash text PRIMARY KEY CHECK (length(token_hash) = 64),
    family_id text NOT NULL REFERENCES refresh_family (family_id),
    pool_id text NOT NULL,
    client_id text NOT NULL,
    subject text NOT NULL,
    generation integer NOT NULL,
    session_version integer NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'ROTATED', 'REVOKED', 'EXPIRED')),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    rotated_at timestamptz,
    replaced_by_hash text,
    used_at timestamptz,
    UNIQUE (family_id, generation)
);

CREATE TABLE refresh_request (
    request_id text PRIMARY KEY,
    family_id text,
    pool_id text NOT NULL,
    client_id text NOT NULL,
    subject text,
    token_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('PROCESSING', 'APPLIED', 'FAILED')),
    reason text,
    response_generation integer,
    issued_token_hash text,
    access_token_hash text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE refresh_event (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL DEFAULT '-',
    subject text NOT NULL DEFAULT '-',
    family_id text NOT NULL DEFAULT '-',
    stage text NOT NULL,
    result text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
