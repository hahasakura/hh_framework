# HH Framework · 企业应用开发与交付底座

[![License MIT](https://img.shields.io/badge/License-MIT-176b54.svg)](LICENSE)
[![Java 21](https://img.shields.io/badge/Java-21-e76f22.svg)](https://adoptium.net/)
[![React 19](https://img.shields.io/badge/React-19-087ea4.svg)](https://react.dev/)
[![Website](https://img.shields.io/badge/HH_Framework-交互演示-245be7.svg)](https://hahasakura.github.io/hh-framework/)

<img align="right" width="176" alt="HH Framework 模块化架构" src="https://hahasakura.github.io/hh-framework/assets/modules.png">

HH Framework 让企业内的多个应用共享登录、权限、文件、审批和消息服务。业务团队通过公开接口和 SDK 接入，保留各自的数据、业务规则和发布节奏。

**HH Deploy Studio** 是配套的开发运维工作台。从同一份构建产物出发，为不同环境准备配置、检查依赖、核对发布计划，再沿着应用入口追踪到实际运行的实例。

**[访问官网](https://hahasakura.github.io/hh-framework/)** · [跨环境部署演示](https://hahasakura.github.io/hh-framework/#studio) · [应用场景](https://hahasakura.github.io/hh-framework/#scenarios) · [AI 编程检查](https://hahasakura.github.io/hh-framework/#harness) · [架构图](https://hahasakura.github.io/hh-framework/#architecture)

<br clear="right">

> 官网用浏览器内的示例数据演示完整产品流程，无需登录或连接集群。框架与 Studio 的实际可用范围以[发行记录](https://github.com/hahasakura/hh_framework/releases)和[验收登记](docs/plan/progress.json)为准。

## 从一个通讯录应用开始

| 想解决的问题 | HH Framework 如何处理 | 相关资料 |
| --- | --- | --- |
| 员工已登录办公门户，再打开通讯录还要登录吗？ | HH IAM 在同一用户池内复用登录状态。应用分别校验访问权限，进入其他用户池须重新认证。 | [身份与会话](docs/03-系统架构/V3.2模块化单体与认证契约.md) |
| 成员能看本组名单，谁可以导出整个部门？ | 查看与导出分别授权。按身份筛选记录、隐藏敏感字段，下载前再次检查权限。 | [权限与安全](docs/03-系统架构/权限与安全设计.md) |
| 申请已经审批通过，业务数据由谁更新？ | 流程中心发出审批结论，业务应用在自己的事务中更新数据。消息中心按收件人去重。 | [领域模型与事件](docs/03-系统架构/领域驱动设计.md) |
| 新版本的副本都已就绪，用户还会访问旧版吗？ | 在同一观察窗口内核对实例摘要、批次流量和业务结果，找出仍在接收流量的旧版本。 | [Studio 总体设计](docs/00-项目总览/HH-Deploy-Studio-总体设计.md) |

## 本地快速开始

在仓库根目录使用 Python 3.10 或更高版本，环境中需有 `PyYAML` 和支持 Draft 2020-12 的 `jsonschema`。选择一个新的空目录，运行以下命令创建示例工作区。

```bash
mkdir directory-demo
python -B engineering/cli/main.py init-app --root directory-demo --app-id directory
python -B engineering/cli/main.py compose --root directory-demo
python -B engineering/cli/main.py check --root directory-demo
```

最后一条命令返回 `"ok": true`，表示清单及来源校验通过。打开 `directory-demo/apps/directory/` 查看应用入口与模块声明，在工作区的 `workspace.lock.json` 和 `generated/` 中查看版本锁、资源清单与来源索引。

这组命令在本地生成应用骨架，不会启动服务或部署集群。继续接入可阅读[最小工作区说明](docs/runbooks/foundation.md)、[OpenAPI 契约](docs/03-系统架构/openapi.json)和[代码归属与操作指南](docs/agent-guides/operations.md)。

## HH Deploy Studio

[应用中心演示](https://hahasakura.github.io/hh-framework/#applications)按应用整合模板创建、导入登记、构建制品、实例与归档记录。选择独立报表服务可模拟启停与滚动重启。共享后端的内置模块随 hh-server 统一运行。

**一次构建，交付到不同环境。** 例如将团队通讯录从 R6 升级到 R7，测试环境沿用自己的数据库、管理员和证书引用。团队只需处理目标差异，无需复制开发环境的凭据或业务数据。

1. **选定应用和目标**　从工作区选择已验证的发行物，核对目标集群、命名空间与安装身份。
2. **准备环境配置**　复用模板，保留目标绑定，检查数据库权限、入口解析和证书覆盖。修复问题后重新检查，生成不可修改的配置版本。
3. **复核部署计划**　查看资源、路由和迁移影响。计划获准后，由唯一的部署 CLI 执行。遇到中断先查原操作，避免重复迁移。
4. **核验交付结果**　从入口追到实例，核对制品、配置、流量和业务观察。证据不足时暂停扩批，保留可交接的回执。

[![HH Deploy Studio 发布核验演示，六个副本全部就绪，旧版本仍承载 70% 的流量](docs/assets/hh-deploy-studio.png)](https://hahasakura.github.io/hh-framework/#studio)

图中六个副本都已就绪，R6 仍在处理 70% 的流量。切换到[交互演示](https://hahasakura.github.io/hh-framework/#studio)，查看下一次核验如何改变交付结论。

[详细产品需求](docs/01-产品需求/HH-Deploy-Studio-PRD.md) · [技术架构](docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md) · [开发任务](docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md) · [验收矩阵](docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md)

## 九大服务中心

| 服务中心 | 应用可复用的能力 |
| --- | --- |
| 应用管理 | 登记入口、回调地址与用户池，预览菜单、功能和接口变更的影响 |
| 身份认证 | HH IAM 单点登录、多因素认证、设备与会话管理 |
| 组织与权限 | 租户、组织、成员、角色，以及按动作区分的记录与字段授权 |
| 基础数据 | 数据字典、分层设置、业务编号与配置历史 |
| 通用业务 | 受限文件、批量导入、异步导出与下载复核 |
| 流程协同 | 审批定义、处理人规则、待办与结果事件 |
| 消息通知 | 消息模板、个人收件箱、去重和实时提醒 |
| 开放集成 | 开放接口、Java SDK、Web SDK、调用方身份与契约版本 |
| 安全治理 | 操作审计、后台作业、事件投递和失败追踪 |

**发布治理**独立于九大服务中心。版本中心只读展示目标声明、构建产物和运行回执。Studio 可独立选装，负责环境准备和授权操作，框架自身运行不依赖工作台。

## 架构与工程约束

项目采用领域驱动设计。一个工作区包含公共库、契约、服务端、前端、工程治理和发布治理六个构建单元。运行时由 `hh-server` 装配八个模块，模块之间通过公开端口和事件协作。

| 层次 | 技术与边界 |
| --- | --- |
| 前端 | React 19、TypeScript、Ant Design Pro v6、Umi Max 4、HH 组件 |
| 身份与会话 | HH IAM、OpenID Connect、PKCE、同源 BFF |
| 后端 | Java 21、Spring Boot、Spring JDBC |
| 数据与迁移 | PostgreSQL、Flyway，按领域隔离数据与事务 |
| 构建与交付 | Maven、pnpm、Kubernetes、Helm |

**AI Coding 与 Harness**　以新增成员导出为例，提交前检查改动是否限于获准目录、是否通过公开 SDK 读取数据、是否覆盖无权导出和撤权后下载等场景。AI 汇总实际差异与测试结果，独立复核人负责验收。[体验工程检查](https://hahasakura.github.io/hh-framework/#harness) · [修改规范](docs/08-Agent执行规范/Agent代码修改规范.md) · [自检规范](docs/08-Agent执行规范/Agent自检规范.md)

## 本地构建与测试

在仓库根目录执行（Windows 用 `mvnw.cmd`，macOS/Linux 用 `./mvnw`）：

```bash
# 后端默认全量：契约、公共库、网关、运行壳（无需外部依赖）
mvnw.cmd -B verify

# 按需启用身份中心聚合模块（platform/identity 下 21 个子模块）
# 需要先准备好 PostgreSQL 并设置 HH_H07_MIGRATOR_* 环境变量；只构建不跑测试可加 -DskipTests
mvnw.cmd -B -Pidentity verify

# 单模块及其依赖
mvnw.cmd -B -pl platform/identity/tokens -am test

# 前端工作区
pnpm install --frozen-lockfile
pnpm -r typecheck
pnpm -r test
```

身份中心模块与职责见 [platform/identity/README.md](platform/identity/README.md)。

## 文档与贡献

- **了解产品**　[文档索引](docs/00-项目总览/文档索引.md) · [产品需求](docs/01-产品需求/PRD.md) · [技术决策](docs/00-项目总览/技术决策记录.md)
- **开发与接入**　[系统架构](docs/03-系统架构/系统架构设计.md) · [项目目录](docs/03-系统架构/项目目录结构.md) · [工作区规则](AGENTS.md)
- **交付与验收**　[统一执行计划](docs/plan/README.md) · [任务顺序](docs/06-执行计划/任务执行顺序.md) · [需求追踪](docs/07-测试与验收/需求追踪矩阵.md) · [集群操作边界](docs/plan/cluster.md)

提交前可在仓库根目录执行只读检查。

```bash
python -B docs/check_docs.py
python -B docs/plan/plan.py check
python -B docs/plan/plan.py ready
```

欢迎通过 Issue 或 Pull Request 参与开发，请先阅读[贡献指南](CONTRIBUTING.md)。安全问题请按[安全政策](SECURITY.md)私下报告。

本项目采用 [MIT License](LICENSE)。
