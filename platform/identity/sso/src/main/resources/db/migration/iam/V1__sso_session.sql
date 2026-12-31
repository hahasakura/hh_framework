-- H05 全局 SSO 会话（DB-061）与认证审计事实/发件箱（DB-068）
-- 会话主标识只保存 sid_hash（SHA-256），设备只保存摘要；审计不保存密码、令牌、验证码或完整登录标识
CREATE TABLE sso_session (
    id text PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    sid_hash text NOT NULL UNIQUE CHECK (length(sid_hash) = 64),
    strength integer NOT NULL CHECK (strength >= 1),
    device_digest text NOT NULL CHECK (length(device_digest) = 64),
    credential_version bigint NOT NULL CHECK (credential_version >= 1),
    state text NOT NULL CHECK (state IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
    auth_time timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    idle_expires_at timestamptz NOT NULL,
    absolute_expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoke_reason text,
    version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_sso_session_revoked CHECK (revoked_at IS NULL OR revoke_reason IS NOT NULL),
    CONSTRAINT ck_sso_session_window CHECK (idle_expires_at <= absolute_expires_at)
);
CREATE INDEX ix_sso_session_principal ON sso_session (pool_id, principal_id, state);
CREATE INDEX ix_sso_session_device ON sso_session (pool_id, principal_id, device_digest, state);

CREATE TABLE auth_audit (
    event_id text PRIMARY KEY,
    pool_id text NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('AUTH_SUCCESS', 'AUTH_REUSED', 'AUTH_DENIED',
        'AUTH_FAILURE', 'SESSION_REVOKED', 'SESSION_EXPIRED', 'SESSION_REJECTED')),
    result text NOT NULL CHECK (result IN ('SUCCESS', 'DENIED', 'REVOKED', 'EXPIRED', 'REJECTED')),
    reason text NOT NULL DEFAULT '',
    subject_digest text NOT NULL CHECK (length(subject_digest) = 32),
    identifier_masked text,
    session_id text,
    device_digest text,
    credential_version bigint,
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_auth_audit_pool ON auth_audit (pool_id, created_at);

CREATE TABLE auth_audit_outbox (
    event_id text PRIMARY KEY,
    pool_id text NOT NULL,
    payload text NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    delivered_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_auth_audit_outbox_pending ON auth_audit_outbox (delivered_at, created_at, event_id);
