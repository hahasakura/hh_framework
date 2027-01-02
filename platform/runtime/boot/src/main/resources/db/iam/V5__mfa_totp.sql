-- H08 MFA（TOTP）：成员 TOTP 因子与一次性登录挑战票据
CREATE SCHEMA IF NOT EXISTS iam_mfa;

CREATE TABLE IF NOT EXISTS iam_mfa.totp_factor (
  pool_id text NOT NULL,
  subject text NOT NULL,
  secret text NOT NULL,
  status text NOT NULL CHECK (status IN ('PENDING', 'ACTIVE')),
  failed_count integer NOT NULL DEFAULT 0,
  locked_until timestamptz,
  created_at timestamptz NOT NULL,
  confirmed_at timestamptz,
  PRIMARY KEY (pool_id, subject)
);

CREATE TABLE IF NOT EXISTS iam_mfa.login_ticket (
  ticket_hash text PRIMARY KEY,
  pool_id text NOT NULL,
  subject text NOT NULL,
  purpose text NOT NULL,
  request_ref text,
  expires_at timestamptz NOT NULL,
  consumed boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mfa_ticket_expires ON iam_mfa.login_ticket (expires_at);
