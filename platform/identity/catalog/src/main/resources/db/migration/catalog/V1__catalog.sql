-- P04 BC-001 应用登记：产品、客户端策略、资源目录、授权绑定、预览、同步回执与退出意图
CREATE TABLE app (
    app_id text PRIMARY KEY,
    name text NOT NULL,
    owner_id text NOT NULL,
    tenant_id text NOT NULL,
    pools text NOT NULL,
    mode text NOT NULL DEFAULT 'DEFAULT' CHECK (mode IN ('DEFAULT', 'THEME', 'CUSTOM')),
    trusted_entries text NOT NULL DEFAULT '',
    enabled boolean NOT NULL DEFAULT true,
    version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
    generation bigint NOT NULL DEFAULT 1 CHECK (generation >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE client_policy (
    app_id text NOT NULL,
    env text NOT NULL,
    entry_id text NOT NULL,
    client_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('BFF', 'PUBLIC')),
    callbacks text NOT NULL,
    logout_uris text NOT NULL,
    audience text NOT NULL DEFAULT '',
    scopes text NOT NULL DEFAULT '',
    pool_ids text NOT NULL,
    grants text NOT NULL,
    PRIMARY KEY (app_id, env, entry_id)
);

CREATE TABLE resource (
    app_id text NOT NULL,
    resource_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('MENU', 'PAGE', 'FUNCTION', 'API')),
    name text NOT NULL,
    parent_id text,
    http_method text,
    path text,
    candidate boolean NOT NULL DEFAULT false,
    generation bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (app_id, resource_id),
    CONSTRAINT ck_resource_api_binding CHECK (kind <> 'API' OR (http_method IS NOT NULL AND path IS NOT NULL))
);

-- 授权绑定：记录绑定时的目录代次；关闭再恢复后旧代次绑定失效
CREATE TABLE resource_grant (
    binding_id text PRIMARY KEY,
    app_id text NOT NULL,
    resource_id text NOT NULL,
    grantee text NOT NULL,
    generation bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_resource_grant_app ON resource_grant (app_id, resource_id);

-- 同步预览：绑定主体、内容摘要、版本、代次与到期时间
CREATE TABLE resource_preview (
    preview_ref text PRIMARY KEY,
    app_id text NOT NULL,
    subject text NOT NULL,
    expected_version bigint NOT NULL,
    generation bigint NOT NULL,
    manifest_digest text NOT NULL,
    added_ids text NOT NULL,
    removed_ids text NOT NULL,
    changed_ids text NOT NULL,
    blocked_ids text NOT NULL,
    affected_grants integer NOT NULL DEFAULT 0,
    inserted_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('ISSUED', 'CONSUMED', 'CANCELLED'))
);

-- 同步幂等回执：同键同参重放返回原回执
CREATE TABLE sync_receipt (
    request_key text PRIMARY KEY,
    app_id text NOT NULL,
    params_digest text NOT NULL,
    mode text NOT NULL,
    status text NOT NULL,
    version bigint NOT NULL,
    generation bigint NOT NULL,
    added_ids text NOT NULL,
    removed_ids text NOT NULL,
    changed_ids text NOT NULL,
    blocked_ids text NOT NULL,
    affected_grants integer NOT NULL DEFAULT 0,
    manifest_digest text NOT NULL,
    preview_ref text NOT NULL DEFAULT '',
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 退出意图与影响记录
CREATE TABLE exit_intent (
    intent_id text PRIMARY KEY,
    app_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('DISABLE', 'ENABLE')),
    state text NOT NULL,
    impact_clients integer NOT NULL DEFAULT 0,
    impact_resources integer NOT NULL DEFAULT 0,
    impact_grants integer NOT NULL DEFAULT 0,
    generation bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_exit_intent_app ON exit_intent (app_id, created_at);
