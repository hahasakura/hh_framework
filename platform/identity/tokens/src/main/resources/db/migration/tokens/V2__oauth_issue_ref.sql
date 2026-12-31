-- R02：为访问令牌签发记录补充幂等关联字段（issue_ref），不改写已应用的 V1 迁移
ALTER TABLE oauth_token ADD COLUMN issue_ref text;

-- 仅约束活跃令牌的幂等关联：已补偿撤销的失败签发不阻塞同一代次重试
CREATE UNIQUE INDEX oauth_token_issue_ref_idx ON oauth_token (issue_ref) WHERE issue_ref IS NOT NULL AND status = 'ACTIVE';
