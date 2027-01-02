-- IAM 管理台会话与签发密钥持久化（P02/H04 装配切片）
-- iam_session.portal_session：管理台/BFF 会话，只存令牌 SHA-256 摘要
CREATE SCHEMA IF NOT EXISTS iam_session AUTHORIZATION hh_migrator;

CREATE TABLE IF NOT EXISTS iam_session.portal_session (
    session_hash text PRIMARY KEY,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    display_name text NOT NULL,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_reason text,
    user_agent text
);

CREATE INDEX IF NOT EXISTS portal_session_principal_idx
    ON iam_session.portal_session (pool_id, principal_id);

-- iam_keys.signing_key：身份池 RSA 签名密钥持久化（重启、多副本共用同一密钥）
CREATE SCHEMA IF NOT EXISTS iam_keys AUTHORIZATION hh_migrator;

CREATE TABLE IF NOT EXISTS iam_keys.signing_key (
    pool_id text PRIMARY KEY,
    kid text NOT NULL,
    issuer text NOT NULL,
    resource_audience text NOT NULL,
    private_key text NOT NULL,
    public_key text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
