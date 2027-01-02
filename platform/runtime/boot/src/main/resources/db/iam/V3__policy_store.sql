-- P07 授权策略持久化表：管理台授权策略（原内存种子）迁入 PostgreSQL
CREATE SCHEMA IF NOT EXISTS iam_policy;

CREATE TABLE IF NOT EXISTS iam_policy.policy_row (
  policy_id text PRIMARY KEY,
  subject_kind text NOT NULL,
  subject_id text NOT NULL,
  resource_id text NOT NULL,
  action_id text NOT NULL,
  scope_kind text NOT NULL,
  org_ids text NOT NULL DEFAULT '',
  allowed_fields text NOT NULL DEFAULT '',
  denied_fields text NOT NULL DEFAULT '',
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL,
  revision bigint NOT NULL DEFAULT 1,
  enabled boolean NOT NULL DEFAULT true,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_policy_row_subject ON iam_policy.policy_row (subject_kind, subject_id);
CREATE INDEX IF NOT EXISTS idx_policy_row_resource_action ON iam_policy.policy_row (resource_id, action_id);
