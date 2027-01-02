-- P05 授权工作台持久化：角色、授权批次行与审计（iam_grants）
CREATE SCHEMA IF NOT EXISTS iam_grants;

CREATE TABLE IF NOT EXISTS iam_grants.role (
  tenant_id text NOT NULL,
  role_id text NOT NULL,
  app_id text NOT NULL DEFAULT 'hh-iam',
  name text NOT NULL,
  permissions text NOT NULL DEFAULT '',
  enabled boolean NOT NULL DEFAULT true,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, role_id)
);

CREATE TABLE IF NOT EXISTS iam_grants.grant_row (
  id bigserial PRIMARY KEY,
  tenant_id text NOT NULL,
  role_id text NOT NULL,
  member_id text NOT NULL,
  org_id text NOT NULL DEFAULT '',
  permissions text NOT NULL DEFAULT '',
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'REVOKED')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_grant_row_member ON iam_grants.grant_row (tenant_id, member_id, status);

CREATE TABLE IF NOT EXISTS iam_grants.grant_audit (
  seq bigserial PRIMARY KEY,
  batch_id text NOT NULL,
  actor text NOT NULL,
  tenant_id text NOT NULL,
  role_id text NOT NULL DEFAULT '-',
  action text NOT NULL,
  detail text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
