-- P06 网关跨副本共享运行时状态（网关自有 schema，不存其他领域私有数据）
-- 操作上下文：按标签页签发，绑定租户/成员/应用/入口/池与会话版本
CREATE TABLE IF NOT EXISTS gateway_context (
    context_ref text PRIMARY KEY,
    subject text NOT NULL,
    pool_id text NOT NULL,
    app_id text NOT NULL,
    entry_id text NOT NULL,
    tenant_id text NOT NULL,
    member_id text NOT NULL,
    org_id text NOT NULL,
    tab_id text NOT NULL,
    revision integer NOT NULL,
    expires_at timestamptz NOT NULL,
    superseded boolean NOT NULL DEFAULT false,
    session_version integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS gateway_context_subject_idx ON gateway_context (pool_id, subject);

-- 操作结果五态与原键幂等：PROCESSING/UNKNOWN/APPLIED/FAILED/EXPIRED，终态不可变
CREATE TABLE IF NOT EXISTS gateway_operation (
    idem_key text PRIMARY KEY,
    actor text NOT NULL,
    tenant_id text NOT NULL,
    action text NOT NULL,
    state text NOT NULL CHECK (state IN ('PROCESSING', 'UNKNOWN', 'APPLIED', 'FAILED', 'EXPIRED')),
    result_ref text,
    expires_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS gateway_operation_actor_idx ON gateway_operation (actor, tenant_id, action);
