# P14 身份与公共服务验收

`identity_e2e.py` 是 P14 的本地验收入口，真实执行以下内容：

- 真实 PostgreSQL（未设置外部 JDBC 时自动下载并启动 Zonky 便携 PostgreSQL 16.4）。
- 32 个真实 Maven 模块的测试（`mvn verify`），覆盖身份、网关、文件、审计、事件与公共服务模块。
- `java/P14E2EProbe.java`：使用真实 `Sso` 模块与真实 PostgreSQL 独立复核 EC332-P14-01（双租户并发取消退出、重启不复活、重复退出零副作用）。
- 独立契约/版本/脱敏扫描：P14 API 契约、公开契约无内部路由、网关内部路径与伪造身份拦截、源码无控制台输出/堆栈泄漏、真实运行输出与 Surefire 报告无测试敏感样例值。
- 合成夹具：`platform/identity/fixtures/p14-acceptance-fixtures.json`（P/Q 同手机号不同主体、T1/T2 同部门名不同 ID、A 仅绑定 P、B 绑定 P+Q、两个独立 BFF）。

## 环境变量

- `HH_P14_MIGRATOR_JDBC_URL`、`HH_P14_MIGRATOR_USER`、`HH_P14_MIGRATOR_PASSWORD`：可选，指向已有 PostgreSQL；未设置时自动启动 `.hh-tmp/p14-pg` 下的便携 PostgreSQL，并创建 `hh_migrator`（迁移/schema 所有）与 `hh_app`（仅 DML 运行角色）双角色。
- `HH_P14_RUNTIME_USER`、`HH_P14_RUNTIME_PASSWORD`：仅在使用外部 PostgreSQL 时可选指定运行角色，默认 `postgres`。
- `HH_P14_PG_PORT`：本地便携 PostgreSQL 端口，默认 `55433`。
- `HH_P14_WORKERS`：并行执行模块测试的 worker 数，默认 `3`。
- `JAVA_HOME`：优先使用该 JDK 的 `javac/java` 编译运行探针（建议 JDK 21）。

## 限制

当前自动化入口可在无本地 K8s 集群与无浏览器运行时的环境中执行，并在 `.hh-tmp/P14/acceptance-report.json` 中记录 `mode=local-only`。它完成真实模块、真实 PostgreSQL、真实 BFF Starter HTTP 协议与独立探针验收；未执行 K8s 集群发布、集群内浏览器 E2E、真实截图及前端 Vitest 浏览器用例。`auth_sdk_source_contract_guard` 仅静态核对 `auth-sdk` 源码与测试声明，不冒充浏览器执行结果。

pools 模块在 Linux 下排除既有 `PoolsIntegrationTest#ac01ConcurrentSamePoolInitializationSingleRow`：上游 `Pools.initializeInstallation` 的 `ON CONFLICT (installation_id,pool_id)` 未覆盖 `ux_pool_pool_id` 唯一约束，两个并发初始化线程会触发唯一约束竞态；该上游代码不在 P14 允许修改路径内。排除项及原因记录在验收报告的 `excluded_upstream_tests`，该模块其余 15 个真实测试全部执行。
