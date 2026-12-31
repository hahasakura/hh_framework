# K07 独立迁移步骤本地验证

本地 K8s 受控实测记录。目标空间 `hh-test`；验证入口 `HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K07/check.py`。最近一次运行退出 0，**18 项通过**（AC01 9、AC02 9）。未输出 kubeconfig、连接配置、数据库口令或 Secret 值。

## 配置入口

`engineering/k8s/migrations/job.yaml` 为多文档 YAML，包含两个 ConfigMap（`hh-test`）：

- `hh-migration-contract`（`contract.json`）：入口 `target=hh-test/hh, migration_ver=2, deadline=120s` → `migration_receipt` 契约；声明 Job 策略（`backoffLimit=0`、`activeDeadlineSeconds=120`、`serviceAccount=hh-runtime`、互斥机制 `flyway-postgres-advisory-lock`）、身份分离（`hh-db-migrator` 只给迁移 Job，`hh-db-runtime` 给业务探针）、发布闸门（仅 `succeeded` 且 `currentVersion==migration_ver` 且历史全成功才允许切换）。
- `hh-migration-job-template`（`job.json`）：带占位符的 Job 模板，渲染 `__JOB_NAME__ / __SCHEMA__ / __TARGET__ / __LOCATIONS__ / __DEADLINE_SECONDS__ / __SECRET_NAME__ / __RUNTIME_PVC__ / __MIGRATIONS_CM__`。单容器执行 `/opt/jre/bin/java -Djava.io.tmpdir=/tmp -cp /runtime/classes:/runtime/lib/* hh.migrate.Main --schema ... --target ... --locations /migrations --deadline-seconds ...`。

实现文件：

- `engineering/k8s/migrations/runner/Main.java`：调用 `hh-database` 的 `MigrationSupport.migrate`（Flyway 11.7.2，`createSchemas=false`、`validateOnMigrate=true`、`cleanDisabled=true`）；读取 `DATABASE_URL` 并解析出 JDBC；成功或失败均输出一行 `HH_MIGRATION_RECEIPT <json>`（含 `status/schema/requestedVersion/currentVersion/applied/historyRows/history/failedVersion/errorCode/error/deadlineSeconds/durationMs`），失败退出码 1。
- `engineering/k8s/migrations/scripts/good/`：`V1__create_k07_item.sql`（建 `hh_k07_item`、`pg_sleep(4)` 合成并发窗口、插入 `k07-seed-0001`）、`V2__add_k07_item_note.sql`（加列、回填、插入 `k07-seed-0002`）。
- `engineering/k8s/migrations/scripts/bad/V2__add_k07_item_note.sql`：坏副本 V2，先 `ALTER TABLE ADD COLUMN bad_column` 与插入坏行，再 `SELECT 1/0` 触发失败，用于验证整脚本回滚。
- `engineering/checks/K07/check.py`：构建并上传迁移运行器到专用 PVC（不新建镜像，复用 K04 不可变镜像的 JRE，通过临时上传 Pod 写入 `/runtime`，运行结束清空目录并删除 PV/PVC/ConfigMap 与测试 schema）；创建 schema（`AUTHORIZATION hh_migrator`、给 `hh_app` USAGE 与默认 SELECT 授权）；渲染并执行 Job、采集 Job 状态与日志接收 receipt；执行权限与失败反例；校验并清理。

## 实测结果（2026-12-30）

- **契约与运行器**：`contract-and-template-valid`（apply 退出 0，契约/模板校验 0 错误）；`migrator-runtime-prepared`（临时 PV/PVC Bound，上传 `Main.class` + 9 个 jar，tar `sha256:ce719904…94229`）。
- **首轮迁移**：Job `Complete`、succeeded=1、Pod 退出码 0；receipt `status=succeeded, applied=2, historyRows=2, currentVersion=2, requestedVersion=2, errorCode=OK, failedVersion=null`；历史 `V1 checksum=1462325211`、`V2 checksum=827739145`，均 `success=true`；业务表 2 行（`k07-seed-0001,k07-seed-0002`）且含 `note` 列。
- **同版本重跑**：`same-version-rerun-not-duplicate` 第二次 `applied=0`、历史 2 行/校验和与首轮一致、行数仍 2；`history-table-checksum-stable` 数据库 `flyway_schema_history` 与 receipt 历史逐项一致。
- **双实例并发**：`concurrent-dual-job-single-migration` 新鲜 schema 同时创建两个 Job（Pod startTime 13:31:05Z / 13:31:06Z），两者均 `Complete`，`applied={a:2,b:0}`（仅一个执行迁移），历史各 2 行，业务表 2 行；receipt durationMs 17880 / 18791（第二个等待 Flyway PostgreSQL advisory lock 后空跑）。
- **权限边界**：`migrator-and-runtime-identities-separate`（`hh_migrator` 与 `hh_app` 为不同非超级用户，`hh_app` 无 public CREATE、`hh_migrator` 有，schema 属主 `hh_migrator`）；`runtime-role-has-no-migration-privileges` 用 `hh-db-runtime` Secret 运行探针 Pod：`CREATE TABLE public...` 与 `ALTER TABLE <demo>.hh_k07_item` 均退出 1（`permission denied` / `must be owner of table`），非法列与越权表均未落地。
- **坏脚本阻断**：`bad-migration-job-failed` 坏副本先成功迁到 V1（applied=1），再跑坏 V2：Job `Failed`（`BackoffLimitExceeded`）、Pod 退出码 1、receipt `status=failed, errorCode=MIGRATION_FAILED, failedVersion=2, currentVersion=1, historyRows=1`；`bad-migration-rolled-back-no-partial` 坏副本列仍 `id,business_key,payload`、行数 1、历史仅 `1:true`（无 V2、无 `bad_column`、无坏行）；`release-gate-blocks-failed-switch` 失败 receipt 返回 `MIGRATION_NOT_VERIFIED_BLOCKS_SWITCH`，成功 receipt 返回 `ALLOW_SWITCH`；`original-instance-readable-after-bad-copy` 业务身份 `hh_app` 读取 demo 实例 `COUNT=2`、列 `id,business_key,payload,note`、历史 `1:true,2:true`。
- **历史校验**：`checksum-mismatch-blocked` 篡改副本 V1 后跑 demo schema：Job `Failed`、receipt `errorCode=CHECKSUM_MISMATCH, failedVersion=1, currentVersion=2, historyRows=2`，历史校验和未变且闸门阻断；`history-validation-rejects-tampered` 静态夹具拒绝 `success=false`、重复版本、缺失 checksum、乱序 rank；`contract-negative-rejected` 缺失 deadline/外来 target/超范围 deadline/`runtimeCanMigrate=true`/`releaseGate=continue`/模板缺占位符均返回对应错误码。
- **超时**：`deadline-exceeded-no-partial-migration` `activeDeadlineSeconds=2` 的 Job（V1 含 4 秒暂停）`Failed` 条件 `DeadlineExceeded`，无 receipt，业务表不存在、历史表不存在（无部分迁移）。
- **清理**：`k07-test-resources-cleaned` 四个测试 schema 已 DROP，`hh-migrate-k07-*` Job/Pod、`hh-k07-runtime` PVC/PV、脚本 ConfigMap 无残留；`hh-migration-contract`/`hh-migration-job-template` 保留；K06 合成样本 `hh_k06_samples.sample_records` 仍为 5 行。

## 限制与风险

- 本地验证通过临时 PVC 提供迁移运行器（复用 K04 不可变镜像内置 JRE，不新建镜像），运行结束即删除；面向正式发布应把运行器固化进专用不可变迁移镜像，由后续发布任务评审，本卡未修改镜像构建与 Chart。
- 仅验证单一合成域 schema（`hh_k07_*` 测试 schema），未覆盖八域角色矩阵（`hh_iam_writer` 等）与真实业务迁移；未改动历史迁移、公共契约或业务表（收尾已 DROP 合成 schema）。
- 并发互斥依赖 Flyway PostgreSQL advisory lock；只在单 PostgreSQL 16.16 实例上验证双 Job，不覆盖多库或非事务 DDL 方言。
- “后续切换被阻止”以发布闸门函数与 receipt 契约验证并阻断，本卡未执行应用 Deployment 切换（发布先看迁移结果再切应用，实际滚动切换属 K09/K10 等发布链）；超时用例中 Pod 被 `activeDeadlineSeconds` 终止后断言无残留结构。
- 超时与失败日志依赖 Kubernetes Job 状态与 Pod 日志；`activeDeadlineSeconds` 终止时不会有 receipt（`receipt_present=false`），此时发布闸门按失败阻断。
- Kubernetes 1.32 与社区 ingress-nginx 维护期结束的既有风险同 K01/K05，不影响本次迁移验证结论。
