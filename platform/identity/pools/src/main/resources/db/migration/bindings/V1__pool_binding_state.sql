-- R13：P15 绑定服务持久化状态（单文档 + 乐观版本，独立于既有 iam 池基线迁移，不改写历史迁移）
CREATE TABLE pool_binding_state (
    id integer PRIMARY KEY CHECK (id = 1),
    revision bigint NOT NULL CHECK (revision >= 1),
    payload text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
