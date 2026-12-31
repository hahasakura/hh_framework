-- H01 IAM 独立迁移 V1：身份池 DB-004 旧库基线（池、精确 issuer、密钥/信任引用与状态）。
CREATE TABLE pool (
    id varchar(64) PRIMARY KEY,
    pool_id varchar(64) NOT NULL,
    issuer varchar(2048) NOT NULL,
    signing_key_ref varchar(2048),
    trust_ref varchar(2048),
    state varchar(40) NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_pool_pool_id UNIQUE (pool_id),
    CONSTRAINT ux_pool_issuer UNIQUE (issuer),
    CONSTRAINT ck_pool_base_state CHECK (state IN ('PENDING_VERIFICATION', 'OPEN', 'DISABLED'))
);
