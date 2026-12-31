-- H06 授权码协议（DB-060）：授权请求事务、一次性授权码（仅保存 SHA-256 摘要）与脱敏阶段事件
CREATE TABLE authorize_request (
    request_ref text PRIMARY KEY,
    app_id text NOT NULL,
    env text NOT NULL,
    entry_id text NOT NULL,
    client_id text NOT NULL,
    pool_id text NOT NULL,
    redirect_uri text NOT NULL,
    scope text NOT NULL,
    state text NOT NULL DEFAULT '',
    nonce text,
    code_challenge text NOT NULL,
    code_challenge_method text NOT NULL CHECK (code_challenge_method = 'S256'),
    issuer text NOT NULL,
    status text NOT NULL CHECK (status IN ('PENDING', 'CODE_ISSUED', 'DENIED', 'ERROR')),
    error_code text,
    subject_principal text,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE TABLE auth_code (
    code_hash text PRIMARY KEY CHECK (length(code_hash) = 64),
    request_ref text NOT NULL,
    app_id text NOT NULL,
    env text NOT NULL,
    entry_id text NOT NULL,
    client_id text NOT NULL,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    redirect_uri text NOT NULL,
    scope text NOT NULL,
    nonce text,
    code_challenge text NOT NULL,
    code_challenge_method text NOT NULL,
    issuer text NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'CONSUMED', 'EXPIRED')),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    CONSTRAINT ck_auth_code_consumed CHECK (status <> 'CONSUMED' OR consumed_at IS NOT NULL)
);

-- 脱敏阶段事件：仅记录阶段、结果与原因码，不记录登录标识、密码、验证码、授权码或 verifier
CREATE TABLE authorize_event (
    id bigserial PRIMARY KEY,
    request_ref text NOT NULL DEFAULT '-',
    stage text NOT NULL CHECK (stage IN ('REQUEST_LOCAL', 'AUTHORIZE', 'LOGIN', 'EXCHANGE')),
    result text NOT NULL CHECK (result IN ('SUCCESS', 'DENIED', 'ERROR')),
    reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_authorize_event_request ON authorize_event (request_ref, id);
