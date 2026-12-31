-- H07 令牌签发与用户信息（DB-061、DB-062）：令牌权威状态（不保存原始令牌，仅存摘要）、撤销状态与脱敏阶段事件
CREATE TABLE oauth_token (
    jti text PRIMARY KEY,
    token_use text NOT NULL CHECK (token_use IN ('id', 'access')),
    token_hash text NOT NULL CHECK (length(token_hash) = 64),
    pool_id text NOT NULL,
    subject text NOT NULL,
    client_id text NOT NULL,
    scope text NOT NULL DEFAULT '',
    audience text NOT NULL,
    issuer text NOT NULL,
    session_ref text,
    nonce text,
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED')),
    revoked_at timestamptz,
    revoked_reason text,
    version integer NOT NULL DEFAULT 1,
    UNIQUE (token_hash)
);

CREATE INDEX oauth_token_session_idx ON oauth_token (pool_id, session_ref);
CREATE INDEX oauth_token_subject_idx ON oauth_token (pool_id, subject, client_id);

CREATE TABLE oauth_event (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL DEFAULT '-',
    client_id text NOT NULL DEFAULT '-',
    stage text NOT NULL,
    result text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
