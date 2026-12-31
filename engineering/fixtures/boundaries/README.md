# F12 边界验证夹具说明

本目录服务 `engineering/checks/F12/`（`boundary_test.py` + `check.py`）与 `foundation/java/database/boundary/` 的 Java 测试。
所有夹具均为合成样本，不含真实业务数据与凭据。

## workspaces/（包边界与编译边界夹具）

每个工作区包含 `modules.json`（模块 id、基础包、源码根目录、公开端口包 `port`、允许依赖 `allows`）与 `modules/<模块>/...` 下的最小 Java 源码；`modules/<模块>/migrations/*.sql` 表示该模块的迁移与表归属。

| 工作区 | 用途 | 预期被检出 |
|---|---|---|
| `good` | 正例：beta 只依赖 `alpha.api` 公开端口，`boot.Main` 为唯一启动入口 | 无违规；真实编译并运行输出 `OK beta(alpha:entity:order-1)` |
| `bad-cycle` | alpha 与 beta 互相依赖 | `MODULE_DEPENDENCY_CYCLE`（调用链 `alpha -> beta -> alpha`） |
| `bad-private` | beta 导入 alpha 包私有内部实体 | javac 编译失败（`not public ... cannot be accessed`）与 `CROSS_MODULE_INTERNAL_ACCESS` |
| `bad-internal` | beta 导入 alpha 公开内部实体（可编译） | ArchUnit 与静态扫描的跨模块内部包/实体访问 |
| `bad-leak` | 公开端口 `alpha.api.AlphaPort` 签名返回内部实体 | `PORT_LEAKS_INTERNAL_IMPLEMENTATION`（ArchUnit 签名扫描） |
| `bad-adapter` | 远程适配器额外公开方法返回内部实体 | `REMOTE_ADAPTER_LEAKS_INTERNAL`（ArchUnit 签名扫描） |
| `bad-second-entry` | 除 `boot` 外出现第二个 `@SpringBootApplication` 入口 | `SECOND_ENTRY_POINT`（静态扫描与 ArchUnit） |
| `bad-domain` | 领域层分别引用 Spring、JDBC、HTTP DTO、跨上下文内部包 | `DOMAIN_IMPORTS_SPRING` / `_JDBC` / `_HTTP_DTO` / `_OTHER_CONTEXT`（ArchUnit 各独立规则） |
| `bad-domain-dialect` | 领域层直接依赖 `hh.database.api.DatabasePorts.PostgresDialect` | `DOMAIN_IMPORTS_JDBC_DIALECT`（源码扫描） |
| `bad-write` | beta 的 SQL 字符串写入 alpha 私有表 `alpha_fact` | `CROSS_MODULE_WRITE` |
| `bad-migrations` | beta 迁移引用 alpha 表（跨域外键）且两个模块都声明 `shared_fact` | `CROSS_DOMAIN_FOREIGN_KEY`、`MIGRATION_TABLE_CONFLICT` |

## wiring/（EC331 执行器装配夹具）

`good-wiring.json` 与真实 `hh.core.Budgets` 的 `LIMITS` 一致（每个工作负载独占线程池，`iam` 预留 4 线程/4 连接）；
`shared-wiring.json` 让 `export` 与 `governance` 共用 `hh-iam` 线程池，应被装配门禁以 `SHARED_EXECUTOR_WIRING` 拒绝。
