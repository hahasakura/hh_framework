-- H08 MFA 因子注册、挑战与安全变更（DB-063、DB-069）：因子绑定、一次性挑战（仅存摘要）、失败窗口、替换记录与脱敏审计事件
CREATE TABLE mfa_factor (
    factor_id text PRIMARY KEY,
    pool_id text NOT NULL,
    subject text NOT NULL,
    factor_type text NOT NULL CHECK (factor_type IN ('TOTP', 'WEBAUTHN')),
    label text NOT NULL DEFAULT '',
    status text NOT NULL CHECK (status IN ('ACTIVE', 'REPLACED', 'REVOKED')),
    version integer NOT NULL DEFAULT 1,
    replaced_by text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE INDEX mfa_factor_subject_idx ON mfa_factor (pool_id, subject, status);

CREATE TABLE mfa_challenge (
    challenge_id text PRIMARY KEY,
    token_hash text NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    pool_id text NOT NULL,
    subject text NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('BOOTSTRAP', 'ENROLL', 'VERIFY', 'REPLACE')),
    factor_type text NOT NULL CHECK (factor_type IN ('TOTP', 'WEBAUTHN')),
    status text NOT NULL CHECK (status IN ('PENDING', 'CONFIRMED', 'EXPIRED', 'FAILED')),
    attempt_count integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 5,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz
);

CREATE TABLE mfa_throttle (
    pool_id text NOT NULL,
    subject text NOT NULL,
    purpose text NOT NULL,
    window_started_at timestamptz NOT NULL,
    failures integer NOT NULL DEFAULT 0,
    locked_until timestamptz NOT NULL,
    PRIMARY KEY (pool_id, subject, purpose)
);

CREATE TABLE mfa_replacement (
    replacement_id text PRIMARY KEY,
    pool_id text NOT NULL,
    subject text NOT NULL,
    old_factor_id text NOT NULL,
    new_factor_id text NOT NULL,
    strong_auth_ref text NOT NULL,
    status text NOT NULL CHECK (status IN ('COMPLETED')),
    created_at timestamptz NOT NULL
);

CREATE TABLE mfa_event (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL DEFAULT '-',
    subject text NOT NULL DEFAULT '-',
    factor_id text NOT NULL DEFAULT '-',
    stage text NOT NULL,
    result text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
