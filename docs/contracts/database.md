# 数据库访问、迁移与本域事务发件箱 v1.0

TASK-F08 / REQ-009 / FR-09。单库先行，PostgreSQL 为首期唯一启用方言；Foundation 只交付通用数据访问、迁移适配、事件信封、事务发件与消费去重能力，不建业务聚合、不依赖 IAM/审计/调度/消息中心。

## 公开入口与 API

- `foundation/java/database`（`hh-database`）：`hh.database.api.DatabasePorts` 定义单一访问端口。输入契约 `tenant_id, event_id, seq, expected_version → affected, receipt`：
  - `conditionalUpdate(connection, table, MutationCommand, value)` 只有 `version == expected_version` 时条件更新并返回 `affected=1` 与 `MutationReceipt(tenantId,eventId,seq,newVersion)`；陈旧版本返回 `affected=0, receipt=null`，不覆盖旧版本。
  - `pageAfter(connection, table, afterCreatedAt, afterId, limit)` 使用 `(created_at, id)` 键集稳定分页，相同时间以唯一 id 兜底，不跳行、不重复。
  - `claim(connection, table, worker, limit)` 使用 `FOR UPDATE SKIP LOCKED` 竞争领取，行状态由 `PENDING` 条件更新为 `CLAIMED`。
  - `DatabasePorts.inTransaction(dataSource, work)` 在同一连接开启事务，成功提交、异常回滚。
- `foundation/java/events`（`hh-events`）：`EventEnvelope(eventId, tenantId, eventType, payload, seq, occurredAt)` 与 `JdbcEvents`（事务发件 `append`、提交后扫描 `claimPending`、按事件标识恢复 `recoverByEventId`、发布标记 `markPublished`、消费去重 `dedupe`）。表 `hh_outbox`、`hh_inbox_dedupe` 由生产模块迁移拥有，Foundation 不自动建表。
- `MigrationSupport`：Flyway 适配器与 `MigrationOwnership` 单表所有者登记；同一表被两个所有者声明时抛出 `MIGRATION_TABLE_CONFLICT:<table>`。

## 版本与能力矩阵

- 支持 PostgreSQL 14–17；当前真库实测 PostgreSQL 16.16。能力枚举：`KEYSET_PAGINATION`、`FOR_UPDATE_SKIP_LOCKED`、`ON_CONFLICT_UPSERT`、`LOCAL_TRANSACTION`。
- `PostgresDialect.discover(connection)` 通过真实连接与元数据/事务探针逐项返回 `PASS/FAIL/NOT_TESTED`；未知产品、未知版本、断连分别抛出 `UNKNOWN_DATABASE_PRODUCT`、`UNSUPPORTED_DATABASE_VERSION:<n>`、`DATABASE_UNREACHABLE`，要求能力未通过时抛出 `CAPABILITY_NOT_VERIFIED:<capability>`，且在任何宽松/降级 SQL 之前拒绝。
- 运行账号 `hh_app` 只拥有表级 DML 权限，不能建表或改表；迁移账号 `hh_migrator` 独立执行 Flyway；表跟随生产域迁移，版本历史表 `flyway_schema_history` 归迁移器所有。

## 迁移与数据契约

- 样例迁移位于 `engineering/fixtures/database/migrations/`：`V1__init.sql` 创建 `hh_fact`（主键 `(tenant_id,business_key)`，租户内业务键唯一、跨租户可复用）、`hh_page_item`、`hh_job`；`V2__outbox_note.sql` 创建 `hh_outbox`、`hh_inbox_dedupe` 并为 `hh_fact` 增加 `category` 默认 `general`，升级保留旧数据。
- `engineering/fixtures/database/failing-migrations/` 模拟 V2 中断：PostgreSQL 事务化 DDL 回滚，`hh_partial` 不残留，`flyway_schema_history` 无半条 V2 记录。
- `engineering/fixtures/database/owner-a|owner-b/` 声明同一表，用于验证两个迁移所有者冲突拒绝。
- 已执行脚本不得修改；Flyway 校验和不匹配时启动/迁移失败。

## 验证环境与脱敏

`engineering/checks/F08/check.py` 在本地 Windows 经 `kubectl` 读取 K8s 交接 Kubeconfig 与 `hh-test` 命名空间 Secret，在内存中建立到 `svc/postgres` 的端口转发并注入 `HH_F08_MIGRATOR_*`、`HH_F08_RUNTIME_*` 环境变量运行 `mvnw -B -f build/java/pom.xml verify`；密码不写入仓库、日志或证据。每个用例创建随机 `f08_*` 隔离 schema，结束清理。未知能力、断连、校验失败与运行账号 DDL 拒绝均不得降级或覆盖。