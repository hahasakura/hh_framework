-- H02 升级迁移：审计、映射历史、本地凭据标记与首位管理员受限引导
ALTER TABLE account ADD COLUMN local_credential_ready boolean NOT NULL DEFAULT false;

CREATE TABLE account_audit (
    id bigserial PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    account_id varchar(64) NOT NULL,
    action varchar(64) NOT NULL,
    actor varchar(128) NOT NULL,
    before_state varchar(40),
    after_state varchar(40),
    before_version bigint,
    after_version bigint,
    detail varchar(400),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_account ON account_audit (pool_id, account_id, id);

CREATE TABLE external_mapping_history (
    id bigserial PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    mapping_id varchar(64) NOT NULL,
    account_id varchar(64) NOT NULL,
    provider varchar(64) NOT NULL,
    external_subject varchar(320) NOT NULL,
    action varchar(64) NOT NULL,
    actor varchar(128) NOT NULL,
    detail varchar(400),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 首位管理员每个池仅允许授予一次（受限创建）
CREATE TABLE admin_bootstrap (
    pool_id varchar(64) PRIMARY KEY,
    installation_id varchar(64) NOT NULL,
    account_id varchar(64) NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT now()
);
