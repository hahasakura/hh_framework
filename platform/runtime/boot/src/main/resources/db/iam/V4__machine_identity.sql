-- H10 机器身份：持久化机器客户端（client_credentials）
CREATE SCHEMA IF NOT EXISTS iam_machine;

CREATE TABLE IF NOT EXISTS iam_machine.machine_client (
  client_id text PRIMARY KEY,
  name text NOT NULL,
  secret_salt text NOT NULL,
  secret_hash text NOT NULL,
  scopes text NOT NULL DEFAULT '',
  audiences text NOT NULL DEFAULT '',
  enabled boolean NOT NULL DEFAULT true,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_machine_client_enabled ON iam_machine.machine_client (enabled);
