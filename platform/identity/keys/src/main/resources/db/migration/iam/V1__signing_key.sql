-- H04 签发密钥权威状态（DB-062）：仅保存密钥引用、公钥与轮换窗口，不保存任何私钥材料
CREATE TABLE signing_key (
    id text PRIMARY KEY,
    pool_id text NOT NULL,
    issuer text NOT NULL,
    kid text NOT NULL,
    alg text NOT NULL CHECK (alg IN ('ES256')),
    key_ref text NOT NULL,
    key_ref_version integer NOT NULL CHECK (key_ref_version >= 1),
    public_key text NOT NULL,
    public_key_digest text NOT NULL,
    version bigint NOT NULL CHECK (version >= 1),
    state text NOT NULL CHECK (state IN ('PUBLISHED', 'ACTIVE', 'RETIRING', 'RETIRED', 'REVOKED')),
    publish_at timestamptz NOT NULL,
    activate_at timestamptz,
    retire_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_signing_key_pool_kid UNIQUE (pool_id, kid),
    -- 数据库层兜底：禁止把私钥写入公钥列
    CONSTRAINT ck_signing_key_no_private CHECK (public_key NOT LIKE '%PRIVATE KEY%' AND public_key NOT LIKE '%"d"%')
);
-- 每池同一时刻仅一把 ACTIVE 签发键
CREATE UNIQUE INDEX ux_signing_key_one_active ON signing_key (pool_id) WHERE state = 'ACTIVE';
CREATE INDEX ix_signing_key_pool_state ON signing_key (pool_id, state);

CREATE TABLE signing_key_audit (
    id bigserial PRIMARY KEY,
    pool_id text NOT NULL,
    kid text NOT NULL,
    action text NOT NULL,
    actor text NOT NULL,
    before_version bigint,
    after_version bigint,
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_signing_key_audit_pool_kid ON signing_key_audit (pool_id, kid, id);

CREATE TABLE signing_key_recovery (
    id text PRIMARY KEY,
    pool_id text NOT NULL,
    actor text NOT NULL,
    checked_count integer NOT NULL,
    ok_count integer NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('VERIFIED', 'FAILED')),
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_signing_key_recovery_pool ON signing_key_recovery (pool_id, created_at);
