# HH Framework · 企业级应用开发底座

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Website](https://img.shields.io/badge/Website-hahasakura.github.io%2Fhh--framework-254eec)](https://hahasakura.github.io/hh-framework/)
[![Java 21](https://img.shields.io/badge/Java-21-orange.svg)](https://adoptium.net/)
[![React 19](https://img.shields.io/badge/React-19-149eca.svg)](https://react.dev/)

<img align="right" width="180" alt="HH Framework 模块化架构插画" src="https://hahasakura.github.io/hh-framework/assets/modules.png">

HH Framework 让企业内的多个应用共用身份认证、权限管理、审批和消息服务。各应用保留自己的业务数据与决策权，通过公开接口和事件协作。

开发下层应用时，团队可以用 **Harness 工程约束**规定 AI 能改哪些文件、应复用哪些接口，以及交付前必须验证哪些场景。

**[访问官网](https://hahasakura.github.io/hh-framework/)** · [体验 AI Coding](https://hahasakura.github.io/hh-framework/#harness) · [应用场景演示](https://hahasakura.github.io/hh-framework/#scenarios) · [技术架构](https://hahasakura.github.io/hh-framework/#architecture)

<br clear="right">

## AI Coding 与 Harness

以「给通讯录增加成员导出」为例。团队把需求、可写目录、公开契约和验收条件交给 AI。提交前，Harness 依据实际改动检查以下三项。

| 检查项 | 需要拦截的改动 | 符合项目规范的做法 |
| --- | --- | --- |
| 修改范围 | 为方便导出，直接改动底座权限模块 | 只改通讯录应用及其测试，保留其他人的已有改动 |
| 接口依赖 | 直接查询组织模块的数据表 | 页面复用 HH 组件，通过同源 BFF 发起请求，后端通过公开 SDK 查询获准访问的成员 |
| 测试覆盖 | 只验证成功导出 | 补测无导出权限、文件生成后撤权、通过旧链接再次下载等场景 |

检查通过后，AI 汇总变更清单、测试命令、退出码和逐项结果，交给独立复核人验收。详见[代码修改规范](docs/08-Agent执行规范/Agent代码修改规范.md)和[自检规范](docs/08-Agent执行规范/Agent自检规范.md)。

## 九大服务中心

| 服务中心 | 应用可以复用的能力 |
| --- | --- |
| 应用管理 | 登记应用入口、回调地址和用户池，预览菜单、功能与接口的变更影响 |
| 身份认证 | 通过 HH IAM 实现同一用户池内的单点登录、多因素认证和设备会话管理 |
| 组织与权限 | 按租户、部门和角色授权，分别控制查看、编辑和导出的记录范围与可用字段 |
| 基础数据 | 共享数据字典、分层配置和编号规则，保留租户与产品差异 |
| 通用业务 | 管理受限文件、批量导入与导出，下载时重新核验权限 |
| 流程协同 | 定义审批节点和处理人，通过待办处理申请，向业务应用发送审批结论 |
| 消息通知 | 统一消息模板、个人收件箱与实时提醒，按事件和收件人去重 |
| 开放集成 | 通过开放接口、Java SDK 和 Web SDK 接入，按调用方限制能力范围 |
| 安全治理 | 追踪操作审计、后台作业和事件投递，定位失败原因 |

**发布治理**独立于九大服务中心。版本中心对照目标声明、构建产物与各实例的部署回执，识别仍在运行旧版本的副本。

## HH Deploy Studio

HH Deploy Studio 是 HH Framework 的官方配套开发运维工具，可独立选装。它围绕两项工作设计，帮助团队**把已验证的版本快速部署到其他获准环境**，并从应用入口追踪到实际运行的实例。

按[总体设计](docs/00-项目总览/HH-Deploy-Studio-总体设计.md)，工作台从应用拓扑进入环境配置中心，按应用准备参数、检测依赖并生成交接版本。快速部署复用已核实的制品和配置版本，运行核验、诊断与恢复共用交付记录。全部能力统一验收。

[详细 PRD](docs/01-产品需求/HH-Deploy-Studio-PRD.md) · [技术架构](docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md) · [开发任务](docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md) · [验收矩阵](docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md)

## 体验应用场景

打开[官网交互演示](https://hahasakura.github.io/hh-framework/#scenarios)，无需登录即可用示例数据体验四个场景。

- **跨应用登录**　从办公门户切换到协作空间，再访问使用独立用户池的伙伴中心。
- **数据权限**　切换项目成员和部门负责人，对比可见人数、手机号脱敏和导出权限。
- **审批协同**　提交资料访问申请，分别查看通过和驳回后的待办与通知。
- **版本治理**　切换部署批次，从线上回执找出尚未升级的实例。

## 技术架构

项目采用领域驱动设计（DDD）。一个工作区包含六个独立构建单元，分别负责公共库、契约、服务端、前端、工程治理和发布治理。

运行时由 `hh-server` 统一装配八个模块。应用管理、身份认证、组织与权限由 `iam` 承载，其余六个服务中心各对应一个模块，发布治理由 `release` 承载。模块通过公开端口和事件协作，数据写入限定在所属领域的事务内。

| 层次 | 技术选型 |
| --- | --- |
| 前端 | React 19、TypeScript、Ant Design Pro v6、Umi Max 4、HH 组件 |
| 后端 | Java 21、Spring Boot、Spring JDBC |
| 身份与会话 | HH IAM、OpenID Connect、PKCE、同源 BFF |
| 存储与迁移 | PostgreSQL、Flyway |
| 构建与部署 | Maven、pnpm、Kubernetes、Helm |

详见[模块化单体与认证契约](docs/03-系统架构/V3.2模块化单体与认证契约.md)及[项目目录结构](docs/03-系统架构/项目目录结构.md)。

## 开发与验收

[V3.3.5 正式冻结基线候选版](docs/03-系统架构/V3.3.5正式冻结基线候选.md) 优先。21 张主线卡、29 个 EC332 子项、511 条测试设计。D07 逐项复核，正式冻结待评审。

[V3.3.1 工程一致性修订](docs/03-系统架构/V3.3.1工程一致性修订.md) 覆盖旧版冲突项。20 张卡追加独立 EC331 检查，含选做 X01。

[V3.3 工程能力增强](docs/03-系统架构/V3.3工程能力增强.md) · [43 张任务卡增量](docs/06-执行计划/V3.3任务分解.md) · [自动化验收](docs/07-测试与验收/V3.3自动化验收.md)

从 [文档索引](docs/00-项目总览/文档索引.md) 和 [AGENTS.md](AGENTS.md) 开始。开发前先看[全部任务与派发提示词](docs/06-执行计划/任务执行顺序.md)。本轮确认的身份、授权和审批规则见[技术决策记录](docs/00-项目总览/技术决策记录.md)。规划中的接口、页面、模型和命令须经对应任务实现与验收。

| 当前入口 | 内容 |
|---|---|
| [执行版 PRD](docs/01-产品需求/PRD.md) · [原评审稿](docs/prd.md) | 首期范围、用户任务、业务规则、验收标准与待确认决策 |
| [领域驱动设计](docs/03-系统架构/领域驱动设计.md) · [OpenAPI](docs/03-系统架构/openapi.json) | 限界上下文、聚合、不变量、端口与共享接口 |
| [需求追踪矩阵](docs/07-测试与验收/需求追踪矩阵.md) · [审查报告](docs/00-项目总览/最终一致性审查报告.md) | 由需求追查页面、组件、接口、模型、任务及测试 |
| [架构定稿](docs/platform-v3.md) | 系统边界、服务职责、统一身份与版本中心 |
| [开发计划](docs/plan/README.md) | 102 张主线卡、6 张选做卡、[56 张 Studio 卡](docs/plan/10.md)、可写范围与验收证据 |
| [增量交付](docs/plan/milestones.md) | V0.1 到 V1.0 十个版本的演示与恢复条件 |
| [验收清单](docs/plan/v3-acceptance.md) | 41 项跨模块场景及证据要求 |
| [本地集群](docs/plan/cluster.md) | 现场预检与操作边界 |

在项目根目录使用 Python 3.10 或更高版本运行以下只读检查。

```bash
python -B docs/check_docs.py          # 核对执行文档
python docs/plan/plan.py check        # 核对计划及登记
python docs/plan/plan.py milestones   # 查看各版进度
python docs/plan/plan.py ready        # 查看可开始的任务
python docs/plan/plan.py prompt F01   # 示例，替换为已指派的任务编号
```

日常开发只使用现行文档和任务卡。历史资料不参与任务派发、构建或验收。

## 参与贡献

欢迎通过 Issue 和 Pull Request 参与 HH Framework。开始前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)、[AGENTS.md](AGENTS.md) 和 [Agent 总执行规范](docs/08-Agent执行规范/Agent总执行规范.md)，并遵循任务卡的可写范围与验收要求。

## 安全

发现安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告，不要在公开 Issue 中披露漏洞细节或完整凭据。

## 许可

本项目基于 [MIT License](LICENSE) 开源。
