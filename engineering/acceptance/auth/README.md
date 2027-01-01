# H12 独立认证验收

本目录是 `TASK-H12` 的独立验收编排，不改变任何身份模块实现，只按公开契约与真实模块测试归档 19 个检查键
（AC01–AC04、V3-E05、V3-G04、V3-E01–E04、OI01–OI09）的证据。

## 入口

```powershell
python -B engineering/verify.py H12
```

`engineering/checks/H12/check.py` 调用 `engineering/acceptance/auth/verify.py`，由统一验证入口写入
`.hh-evidence/H12/{result.json,tests.json,report.md}`。

## 真实依赖

- **PostgreSQL**：优先使用 `HH_H12_MIGRATOR_JDBC_URL/USER/PASSWORD` 指向的真实实例；未配置时在
  `.hh-tmp/h12-pg/` 下载并启动 zonky 可移植 PostgreSQL 16（Windows `16.4` / Linux x64 `16.4.0`，
  端口 `HH_H12_PG_PORT`，默认 55432）。数据库不可用直接失败，不以模拟代替。
- **真实 IAM 模块测试**：安装父 POM 与集成依赖后，并发运行 14 个模块的真实 Maven `verify`
  （`keys/authorization-code/tokens/refresh/service-accounts/session/bootstrap/account-web/factors/
  credentials/accounts/sso/integration/gateway`），逐模块校验本次新生成的 surefire XML，拒绝零测试、
  失败、跳过或低于既有测试数量下限。
- **独立契约复核**：直接读取 `identity.openapi.json`、`IdentityContract.java`、`docs/03-系统架构/openapi.json`
  与网关/身份模块主源码，核对 OI01–OI09 协议矩阵、登录模式、客户端类型、审计事件、无外置 IdP 依赖、
  公开契约无内部路由以及源码控制台脱敏扫描。
- **分段性能探针**：`java/StageLatencyProbe.java` 直接实例化真实 `AuthorizationCode/Tokens/RsaJwtSigner/
  Refresh/RequestGuard`，在独立 schema 上测 login、code_exchange、refresh、authorize、session_query
  的 P50/P95/P99，对照 `docs/03-系统架构/V3.2模块化单体与认证契约.md` 的初始验收预算
  （2000/500/500/100/200 ms，P95）。换码与刷新的造数步骤在计时外执行，只度量目标阶段。
  Windows 本机便携 PostgreSQL 每次新建 JDBC 连接需派生 `postgres.exe` 进程（约 100 ms），
  会让多连接阶段超出预算；建议在 Linux 环境运行以获得与容器部署一致的分位数。

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `HH_H12_MIGRATOR_JDBC_URL` / `_USER` / `_PASSWORD` | 外部真实 PostgreSQL，设置后跳过分片启动 |
| `HH_H12_PG_PORT` | 本地便携 PostgreSQL 端口，默认 55432 |
| `HH_H12_WORKERS` | 模块测试并发数，默认 3（2 核机器建议 2） |
| `HH_H12_LATENCY_REPORT` | 性能探针 JSON 输出路径（verify 自动传入） |

## 限制

- 验收使用真实模块测试与真实 PostgreSQL；本环境没有可用的 Kubernetes 集群与浏览器，因此未执行
  真实集群发布/浏览器端到端验证，任务卡要求以独立标准客户端与模块测试留证的部分已逐项映射。
- 性能预算为设计目标，需在 Linux 环境用相同负载与资源前提复核；Windows 本机连接派生开销导致的分位数
  超限不会被静默容忍，会如实报告为失败。
