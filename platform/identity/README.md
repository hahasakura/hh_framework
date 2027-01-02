# 身份中心模块说明

`platform/identity/` 是身份中心（HH IAM）的聚合目录，根 `pom.xml` 通过 `platform/identity/pom.xml` 统一编排以下 21 个 Maven 子模块；`web/` 为前端页面目录，不是 Maven 模块。

## 模块职责

| 分组 | 模块 | 职责 |
| --- | --- | --- |
| 令牌与授权 | `tokens`、`refresh`、`authorization-code`、`grants`、`pools` | 访问令牌签发、刷新与重用检测、授权码与 PKCE、授权关系、令牌池 |
| 凭证与认证 | `credentials`、`factors`、`keys`、`session`、`sso` | 凭证校验、多因素认证、签名密钥、会话管理、外部身份源接入 |
| 目录与策略 | `catalog`、`directory`、`policy`、`themes` | 应用/资源目录、组织与用户目录、访问策略、租户主题 |
| 账号与主体 | `accounts`、`service-accounts` | 用户账号生命周期、服务账号 |
| 契约与装配 | `contracts`、`bootstrap`、`integration`、`diagnostics` | 身份契约、运行装配、跨模块集成、诊断能力 |
| 接入层 | `account-web` | 账户相关 Web 接口 |
| 前端页面 | `web/diagnostics`、`web/directory`、`web/products`、`web/roles` | 身份中心控制台页面与页面级测试 |

## 构建与测试

- 默认根构建不包含本目录；启用聚合：`mvnw.cmd -B -Pidentity verify`（Windows，macOS/Linux 用 `./mvnw`）。
- `integration` 等模块的测试为集成测试，需要 PostgreSQL 与 `HH_H07_MIGRATOR_*` 环境变量；未准备数据环境时使用 `-DskipTests` 只验证编译与打包。
- 新增能力优先在现有模块内以包组织；只有需要独立发布、严格依赖隔离或安全域隔离时才新增 Maven 子模块，并同步更新本表与 `platform/identity/pom.xml`。
