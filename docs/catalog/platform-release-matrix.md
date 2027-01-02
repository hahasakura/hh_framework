# 可复用服务底座验收矩阵（R07）

本目录补充 TASK-R07 的服务矩阵、两套模块组合与真实接入边界说明。机器可读矩阵为
`docs/catalog/platform-services-matrix.json`，验收入口为
`engineering/acceptance/platform-release/reuse.py`，检查器为 `engineering/checks/R07/check.py`。

## 服务矩阵与两套模块组合

| 模块 | 中心/职责 | 公开契约 | 核心组合 | 全量组合 | 说明 |
| --- | --- | --- | --- | --- | --- |
| iam | 身份与访问 | API-006 / API-029 / API-035 / API-037 | 是 | 是 | SSO、数据范围、文件入口 |
| basic | 基础数据与参数 | API-038 / API-040 / API-042 | 是 | 是 | 配置、字典、编号 |
| file | 文件与数据交换 | API-035 / API-037 / API-052 / API-054 / API-055 | 是 | 是 | import/export 为可选能力 |
| message | 消息与收件箱 | API-059 / API-061 | 是 | 是 | 站内信、未读与补读 |
| workflow | 审批与流程 | API-065 | 是 | 是 | 本人申请与待办 |
| open | 开放集成与能力目录 | API-029 | 是 | 是 | 按动作决策与能力目录 |
| ops | 任务执行与审计 | API-034 / API-047 | 是 | 是 | 后台任务、审计检索 |
| release | 版本治理与发布回执 | API-076 / API-077 / API-078 | 否 | 是 | 版本治理可选，离线不阻塞业务 |

- **核心组合**：7 个基础模块，`import`/`export` 可选能力关闭；不安装任何下游产品即可启动，关闭可选能力只禁用相关入口。
- **全量组合**：在核心组合上启用 `release` 与 `import`/`export`；两个测试接入方 A（绑定池 P）与 B（绑定池 P、Q）在两种组合下都复跑公开契约。
- 合成样本固定为 A/B、五条合成资源、三角色（owner/operator/viewer）与断流一次。

## 发布版接入包版本

- Java Starter：`hh:hh-platform-sdk:1.0.0`（见 `build/java/sdk-publication/README.md`）。
- Web SDK：`@hh/web-platform-sdk@0.1.0`（见 `foundation/web/platform-sdk/package.json`）。
- 两个测试接入方在请求处携带并核对上述发布版本；消费入口只通过发布包导入，不引用平台内部源码或私有表。

## 真实环境与验收边界

- **真实本地 K8s**：R07 检查器在设置 `HH_K8S_HANDOFF=<交接目录>` 后，复用 `engineering.cli.deploy.apply` 在
  `hh-dev` 分别部署核心组合与全量组合，核对 ConfigMap `modules.json`、Deployment 就绪、`/v1/version`、
  `/v1/health/ready`、`/v1/health/live` 与页面探针；部署后清理本次资源与临时迁移 schema。当前发布镜像仍为
  既有最小 `hh-server` 探针镜像，组合部署验证的是组合拓扑、模块清单与运行时探针；业务公开契约由 R07 合成夹具
  与上游真实检查器共同补证，不宣称已完成所有业务模块的容器打包联调。
- **真实上游复跑**：R07 检查器执行 P15（V3-A01）、P16（V3-A02）、P02（V3-A03）、P06（V3-A05）、
  P13（V3-A06）、R02（V3-A07）、R06（V3-G07）、S10（V3-G06）与 R03（发布版 Java Starter）检查器，真实运行
  Maven/HTTP/夹具用例；V3-G01 复用基础框架 workspace CLI 与锁校验，V3-G05 使用公开契约故障替身复验回滚、重投与
  敏感值扫描。
- **故障替身与 V07 后续**：版本治理离线为公开契约故障替身模拟（契约模拟），只证明已有正常业务无同步强依赖；真实 V07 中断与
  恢复演练另列，**未提前记为已验收**（`v07Accepted=false`）。身份授权不可用时受保护操作拒绝且无副作用。
- **浏览器边界**：R07 不修改前端页面，也不重复执行真实 Chromium 三视口；浏览器与截图证据沿用 R04 已交付验收，
  R07 以公开契约夹具和上游检查器复验。

## 复核命令

```powershell
python docs/plan/plan.py scope R07 engineering/acceptance/platform-release/reuse.py engineering/checks/R07/check.py
$env:HH_K8S_HANDOFF = '<本地 K8s 交接目录>'
python -B engineering/verify.py R07
```
