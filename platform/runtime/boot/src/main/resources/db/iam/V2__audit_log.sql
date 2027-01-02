-- IAM 操作审计表（P10 最小切片）：记录管理台登录/退出与写操作结果
CREATE SCHEMA IF NOT EXISTS iam_audit;

CREATE TABLE IF NOT EXISTS iam_audit.audit_event (
  id bigserial PRIMARY KEY,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  action text NOT NULL,
  target text NOT NULL DEFAULT '',
  outcome text NOT NULL,
  detail text NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_audit_event_occurred ON iam_audit.audit_event (occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_event_actor ON iam_audit.audit_event (actor);
