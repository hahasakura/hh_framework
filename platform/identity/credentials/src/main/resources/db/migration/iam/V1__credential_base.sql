-- H03 本地密码凭据权威状态（DB-059）与单次重置资格（DB-067）
-- password_hash 仅保存成熟 bcrypt 哈希（$2b$），reset_grant 仅保存 SHA-256 摘要，均不保存明文凭据
CREATE TABLE credential (
    id text PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('PASSWORD')),
    password_hash text NOT NULL,
    algo text NOT NULL CHECK (algo IN ('BCRYPT')),
    params text NOT NULL,
    state text NOT NULL CHECK (state IN ('ACTIVE', 'RESET_REQUIRED', 'DISABLED')),
    password_version bigint NOT NULL DEFAULT 1 CHECK (password_version >= 1),
    must_change boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL,
    failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    window_start timestamptz,
    locked_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_credential_pool_principal_kind UNIQUE (pool_id, principal_id, kind),
    CONSTRAINT ck_credential_hash_is_bcrypt CHECK (password_hash LIKE '$2b$%' AND length(password_hash) = 60)
);
CREATE INDEX ix_credential_pool ON credential (pool_id, principal_id);

CREATE TABLE reset_grant (
    id text PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('INITIAL_SET', 'ADMIN_RESET')),
    token_hash text NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    state text NOT NULL CHECK (state IN ('ISSUED', 'CONSUMED', 'REVOKED')),
    issued_by text NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_reset_grant_consumed CHECK (state <> 'CONSUMED' OR consumed_at IS NOT NULL)
);
CREATE INDEX ix_reset_grant_lookup ON reset_grant (pool_id, principal_id, purpose, state);

CREATE TABLE credential_audit (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    action text NOT NULL,
    actor text NOT NULL,
    before_version bigint,
    after_version bigint,
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_credential_audit_principal ON credential_audit (pool_id, principal_id, id);

CREATE TABLE credential_outbox (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('CREDENTIAL_ESTABLISHED', 'SESSION_REVOKE')),
    credential_version bigint NOT NULL,
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_credential_outbox_principal ON credential_outbox (pool_id, principal_id, id);
