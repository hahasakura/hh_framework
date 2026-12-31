-- P03 BC-003 租户组织：租户生命周期与幂等开通、组织树、成员、任职与通知（DB-006~010）
CREATE TABLE tenant (
    tenant_id text PRIMARY KEY,
    name text NOT NULL,
    status text NOT NULL CHECK (status IN ('PREPARING', 'ACTIVE', 'SUSPENDED', 'EXPIRED', 'CLOSING', 'ARCHIVED')),
    version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
    step text NOT NULL,
    quota_members integer NOT NULL CHECK (quota_members >= 0),
    quota_orgs integer NOT NULL CHECK (quota_orgs >= 0),
    quota_assignments integer NOT NULL CHECK (quota_assignments >= 0),
    expires_at timestamptz,
    admin_subject text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- 初始化请求键去重与回执：同键同参重放返回原回执，不同目标拒绝
CREATE TABLE tenant_request (
    request_key text PRIMARY KEY,
    tenant_id text NOT NULL,
    action text NOT NULL,
    status text NOT NULL,
    step text NOT NULL,
    version bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 开通分步进度：每步独立入账，重试只补未完成步骤
CREATE TABLE tenant_provision_step (
    tenant_id text NOT NULL,
    step_name text NOT NULL,
    request_key text NOT NULL,
    done_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, step_name)
);

-- 模块通知（默认角色请求、管理员绑定请求、生命周期事件、归档会话撤销请求）
CREATE TABLE tenant_notification (
    id bigserial PRIMARY KEY,
    tenant_id text NOT NULL,
    event_type text NOT NULL,
    request_key text NOT NULL,
    payload text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_tenant_notification_tenant ON tenant_notification (tenant_id, id);

-- 部门树：每租户一个根，同租户同父下名称唯一（跨租户可同名）
CREATE TABLE org_unit (
    tenant_id text NOT NULL,
    org_id text NOT NULL,
    parent_id text,
    name text NOT NULL,
    version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, org_id),
    CONSTRAINT ux_org_name_per_parent UNIQUE (tenant_id, parent_id, name),
    CONSTRAINT ck_org_not_self_parent CHECK (parent_id IS NULL OR parent_id <> org_id)
);
CREATE UNIQUE INDEX ux_org_single_root ON org_unit (tenant_id) WHERE parent_id IS NULL;

-- 成员：只引用池与主体，不复制账号；生命周期版本随任职/停用变化递增
CREATE TABLE member (
    tenant_id text NOT NULL,
    member_id text NOT NULL,
    pool_id text NOT NULL,
    principal_id text NOT NULL,
    display_name text NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'DISABLED')),
    lifecycle_ver bigint NOT NULL DEFAULT 1 CHECK (lifecycle_ver >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, member_id),
    CONSTRAINT ux_member_tenant_subject UNIQUE (tenant_id, pool_id, principal_id)
);

-- 任职区间 [valid_from, valid_until)
CREATE TABLE assignment (
    tenant_id text NOT NULL,
    assignment_id text NOT NULL,
    member_id text NOT NULL,
    org_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('PRIMARY', 'PART_TIME')),
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, assignment_id),
    CONSTRAINT ck_assignment_window CHECK (valid_until IS NULL OR valid_until > valid_from)
);
CREATE INDEX ix_assignment_member ON assignment (tenant_id, member_id);

-- 目录版本：组织/成员/任职每次写入递增，用于乐观并发
CREATE TABLE directory_revision (
    tenant_id text PRIMARY KEY,
    version bigint NOT NULL DEFAULT 1 CHECK (version >= 1)
);
