-- R02/R03：刷新族固化原始授权范围与会话引用；刷新请求补充归属对账与保留期限（向前新增迁移，不改写已应用的 V1）
ALTER TABLE refresh_family ADD COLUMN scope text NOT NULL DEFAULT '';
ALTER TABLE refresh_family ADD COLUMN session_ref text;

ALTER TABLE refresh_request ADD COLUMN retain_until timestamptz;
UPDATE refresh_request SET retain_until = created_at + interval '90 days' WHERE retain_until IS NULL;
ALTER TABLE refresh_request ALTER COLUMN retain_until SET NOT NULL;
ALTER TABLE refresh_request ADD CONSTRAINT refresh_request_token_hash_len CHECK (length(token_hash) = 64);
