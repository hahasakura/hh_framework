# HH Framework 已提交代码专项整改任务（RM01–RM08）

本目录登记本轮专项整改卡。来源是用户提交的《HH Framework 已提交代码专项整改指令》，用于修正
H06/H07/H08/H09/P02/P06/P15 及其直接依赖公共模块之间的契约不一致和工程验证缺陷。

## 登记基线

| 项目 | 值 |
|---|---|
| 参考提交 | `a0a960a8ae0aa638d90f3f7fc0a4ac1729f3e6f8`（feat(P06): 实现请求认证与入口隔离） |
| 开始审查时 HEAD | `4c50383`（chore/frontend-dep-security-overrides，相对 `a0a960a` 仅 6 个前端依赖文件差异，未改 P06 代码） |
| 开始审查时主分支 | `main` = `55bb3a1`（合并 PR #70，内容包含 `a0a960a`） |
| 整改工作分支 | `fix/identity-chain-remediation`（自 `main` 创建） |
| 工作区初始状态 | 干净（`git status --short` 无输出）；用户并行会话已把此前未提交的 6 个前端依赖文件提交到 `chore/frontend-dep-security-overrides`，本轮未覆盖、未改动这些文件 |
| 计划检查 | `python -B docs/plan/plan.py check` 通过；`python -B docs/plan/plan.py ready` 无输出 |
| 正式任务登记状态 | `docs/plan/progress.json` 仅登记 F01「执行中」，H06/H07/H08/H09/P02/P06/P15 均为“尚无有效签收”，`plan.py prompt` 对七张卡均输出“仅供评审，当前不得自动执行” |
| 正式签收链 | 缺失（无受控签名端、无独立审批方），本轮**未**伪造领取、未写 `progress.json`、未生成 `run.sig`/`approval.sig` |

因正式上游签收缺失，正式领取会被 `docs/plan/register.py` 拒绝（`plan.expected` 要求上游已签收）。
本轮按仓库既有本地开发例外执行：使用 `engineering/verify.py <编号>` 的 `local-only` 模式记录本地证据，
不把任何卡登记为 DONE；正式领取/签收状态在最终汇总报告中单列为“受阻（上游未签收）”。

## 整改卡清单

| 整改卡 | 对应整改项 | 责任模块 | 路径范围 | 依赖 | 验收摘要 |
|---|---|---|---|---|---|
| RM01 | R01 统一访问令牌契约 | H07 令牌域、P06 网关 | `platform/identity/tokens/`、`platform/gateway/`、`engineering/checks/H07/`、`engineering/checks/P06/` | 无 | 访问令牌携带可信 `pool`；租户只来自服务端操作上下文；未选企业、多企业、多标签页、禁用/伪造拒绝全部通过 |
| RM02 | R02 统一刷新后访问令牌签发 | H09 刷新域、H07 令牌域 | `platform/identity/refresh/`、`platform/identity/tokens/`、`engineering/checks/H09/`、`engineering/checks/H07/` | RM01 | 刷新后访问令牌由 H07 公开端口真实签发（RS256 JWT），可被 P06 验签和 H07 UserInfo 接受；失败/回滚/未知不遗留错误状态 |
| RM03 | R03 完善刷新请求幂等及对账 | H09 刷新域 | `platform/identity/refresh/`、`engineering/checks/H09/` | RM02 | `request_id` 对账核对 pool/client/token 摘要/族；同请求重试、并发、跨客户端/池/令牌、未知结果、回滚、退出迟到均不重复签发、不错误归属、不恢复已撤销会话；新增迁移不改历史迁移 |
| RM04 | R04 完善网关状态管理与多副本一致性 | P06 网关、上下文 | `platform/gateway/`、`platform/identity/context/`、`engineering/checks/P06/` | RM01 | 区分本地可重建缓存、权威业务状态、运行时临时状态、测试内存适配器；两个独立网关实例共享权威状态并一致；撤销/成员变化在时限内生效；重启恢复；并发与标签页隔离 |
| RM05 | R05 打通 BFF 真实续期链路 | P02 BFF Starter、H09、H07 | `foundation/java/hh-auth-bff-starter/`、`platform/identity/integration/`、`engineering/checks/P02/` | RM01、RM02、RM03 | BFF 服务端持有刷新令牌并连接 H09 真实续期；并发续期合并；迟到结果不覆盖；区分暂时故障/授权失效/未知；退出撤销会话及授权状态；完整调用链通过 |
| RM06 | R06 跨模块集成测试 | 集成装配 | `platform/identity/integration/`、`engineering/checks/RM06/` | RM01–RM05 | 新增 IT-01 至 IT-18 真实集成测试，调用真实上游生产代码和真实 PostgreSQL；保留全部原有单测；记录修复前失败与修复后通过 |
| RM07 | R07 检查工程验证机制 | 工程验证 | `engineering/verify.py`、`engineering/checks/H06/`、`H07/`、`H08/`、`H09/`、`P02/`、`P06/`、`P15/`、`RM06/` | 无（可并行） | 核查编译/测试真实执行、退出码传播、源码关键词检查边界、测试计数、生产装配检查、跨模块契约检查、旧报告复用；跨模块回归接入统一入口，不建第二套验证系统 |
| RM08 | R08 已提交代码整体复查 | 全部已提交范围 | 只读复查 + 整改卡登记簿、汇总报告 | RM01–RM07 | 形成问题清单（文件/行号/证据/分类/影响/优先级），登记新整改卡或纳入现有卡；产出最终汇总报告与每卡脱敏证据 |

## 领取记录

本轮由 MainAgent（本地执行身份 `doubao-main`）按 RM01→RM02→RM03→RM04→RM05→RM06→RM07→RM08 顺序逐卡实施。
每张卡的领取时间、`claim_id`、状态和路径预检结果记录在 `registry.json`。正式 `progress.json` 未改动。

## 实施与交付状态

| 整改卡 | 状态 | 证据 | 说明 |
|---|---|---|---|
| RM01 | 已修复/已验证（本地复核） | `.hh-evidence/RM01/` | H07+P06 真实测试委托运行通过；未独立签收（受阻） |
| RM02 | 已修复/已验证（本地复核） | `.hh-evidence/RM02/` | H09 + 跨模块 IT 真实运行通过；未独立签收（受阻） |
| RM03 | 已修复/已验证（本地复核） | `.hh-evidence/RM03/` | H09 真实库对账测试通过；未独立签收（受阻） |
| RM04 | 已修复/已验证（本地复核） | `.hh-evidence/RM04/` | P06 + 跨模块 IT 真实运行通过；遗留 RM09/RM10/RM12 已由第二轮修复；未独立签收（受阻） |
| RM05 | 已修复/已验证（本地复核） | `.hh-evidence/RM05/` | P02 + 跨模块 IT 真实运行通过；遗留 RM11 已由第二轮修复；未独立签收（受阻） |
| RM06 | 已补全/已验证（本地复核） | `.hh-evidence/RM06/` | IT-01..IT-23 真实 PostgreSQL 全部通过（含第二轮 RM09–RM13 场景）；未独立签收（受阻） |
| RM07 | 已修复/已验证（本地复核） | `.hh-evidence/RM07/` | 统一入口与检查器防绕过审计/自检通过；未独立签收（受阻） |
| RM08 | 已复查/已交付（本地复核） | `.hh-evidence/RM08/` | 复查清单 F-01..F-11、W-01..W-03 与最终汇总报告；未独立签收（受阻） |

第二轮已实施并本地验证（`status=claimed`）：

| 整改卡 | 状态 | 证据 | 说明 |
|---|---|---|---|
| RM09 | 已修复/已验证（本地复核） | `.hh-evidence/RM09/` | CatalogService.lookupEntry + CatalogEntryDirectory 生产入口适配器；IT-19 通过；未独立签收（受阻） |
| RM10 | 已修复/已验证（本地复核） | `.hh-evidence/RM10/` | MultiPoolRequestGuard 多池/多签发方路由装配；IT-20 双池真实令牌通过；未独立签收（受阻） |
| RM11 | 已修复/已验证（本地复核） | `.hh-evidence/RM11/` | JdbcBffSessionStore/JdbcCredentialVault 持久化与未知结果对账；IT-22 通过；未独立签收（受阻） |
| RM12 | 已修复/已验证（本地复核） | `.hh-evidence/RM12/` | RequestRetentionScheduler 调度器与请求时间注入；IT-21 通过；未独立签收（受阻） |
| RM13 | 已修复/已验证（本地复核） | `.hh-evidence/RM13/` | BindingStateStore + JdbcPoolBindingStateStore 持久化与 BFF P15 绑定目录；IT-23 通过；未独立签收（受阻） |

未修改 `docs/plan/progress.json`，未生成 `run.sig`/`approval.sig`，没有任何任务登记为 DONE。详见 `代码复查清单.md` 与 `最终汇总报告.md`。

