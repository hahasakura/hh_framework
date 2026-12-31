-- H01 IAM 独立迁移 V2：按安装实例幂等登记、签发配置核验与关闭/开放守卫。
ALTER TABLE pool ADD COLUMN installation_id varchar(64);
ALTER TABLE pool ADD COLUMN signing_config_verified boolean NOT NULL DEFAULT false;
ALTER TABLE pool ADD COLUMN verified_by varchar(128);
ALTER TABLE pool ADD COLUMN verified_at timestamptz;
ALTER TABLE pool ADD COLUMN reconcile_receipt varchar(2048);
ALTER TABLE pool ADD COLUMN opened_at timestamptz;

-- 旧库已有行一律回到待核验关闭态，未验签发配置不得在升级后开放。
UPDATE pool SET signing_key_ref = COALESCE(signing_key_ref, 'legacy://unverified');
UPDATE pool SET trust_ref = COALESCE(trust_ref, 'legacy://unverified');
UPDATE pool SET installation_id = COALESCE(installation_id, 'legacy');
UPDATE pool SET state = 'PENDING_VERIFICATION' WHERE state = 'OPEN';

ALTER TABLE pool ALTER COLUMN installation_id SET NOT NULL;
ALTER TABLE pool ALTER COLUMN signing_key_ref SET NOT NULL;
ALTER TABLE pool ALTER COLUMN trust_ref SET NOT NULL;
ALTER TABLE pool DROP CONSTRAINT ck_pool_base_state;
ALTER TABLE pool ADD CONSTRAINT ck_pool_state CHECK (state IN ('PENDING_VERIFICATION', 'PENDING_RECONCILE', 'OPEN', 'DISABLED'));
ALTER TABLE pool ADD CONSTRAINT ck_pool_open_requires_verified CHECK (state <> 'OPEN' OR signing_config_verified);
ALTER TABLE pool ADD CONSTRAINT ck_pool_reconcile_requires_verified CHECK (state NOT IN ('PENDING_RECONCILE', 'OPEN') OR signing_config_verified);
ALTER TABLE pool ADD CONSTRAINT ux_pool_installation_pool UNIQUE (installation_id, pool_id);
ALTER TABLE pool ADD CONSTRAINT ck_pool_installation_id CHECK (length(installation_id) > 0);
CREATE INDEX ix_pool_issuer_state ON pool (issuer, state);
