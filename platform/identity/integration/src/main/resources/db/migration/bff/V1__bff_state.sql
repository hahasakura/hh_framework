-- R11：BFF 服务端会话与刷新凭据保险库（仅服务端持久化，敏感字段不得进入浏览器/日志）
CREATE TABLE bff_session (
    session_id text PRIMARY KEY,
    pool_id text NOT NULL,
    subject text NOT NULL,
    display_name text NOT NULL,
    auth_time timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    csrf_token text NOT NULL,
    invalidated boolean NOT NULL DEFAULT false,
    credential_revision integer NOT NULL DEFAULT 0 CHECK (credential_revision >= 0)
);

CREATE TABLE bff_credential_vault (
    session_id text PRIMARY KEY,
    access_token text NOT NULL,
    refresh_token text NOT NULL,
    pending_request_id text
);
