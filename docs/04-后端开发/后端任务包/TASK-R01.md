# TASK-R01 统一能力目录与契约版本

## 1. 任务基本信息

TASK-R01 · 统一能力目录与契约版本 · BC-011 能力开放 · P1 · 领域与适配 · 复杂度 低  
REQ-068 / FR-67 · V0.8 · R2 · 集成负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

统一能力目录与契约版本，交付目录、差异和反例。

## 3. 前置条件

P14、F07 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt R01`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `63b145bf9ea750e0f9eae5210d83d4ce115bb1d690bdf7e89964ec081e818752`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/07.md 的 R01 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.7 FR-67
- docs/03-系统架构/领域驱动设计.md 的 BC-011 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3工程能力增强.md 的 R01 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 R01 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/open-platform/catalog/src/main/java/hh/catalog/domain/CapabilityVersion.java`、`engineering/checks/R01/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/open-platform/catalog/`、`engineering/cli/catalog/`、`engineering/checks/R01/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `engineering/acceptance/platform/identity_e2e.py`、`engineering/cli/main.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/R01/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

汇总产品、入口、API、事件和资源绑定，标识版本、可见性、依赖、状态及弃用信息。导出公开契约并与运行时读回比对。按受众区分公开契约和内部端口描述，版本化登记兼容性样例。

BC-011 能力开放。聚合根 CapabilityVersion、CallerGrant，值对象 Audience、ScopeSet、ContractVersion。不变量为调用方身份独立，能力及版本显式登记。不导出内部实现。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 CallerGrant.authorize(audience, code, scope) → CallerDecision。协作端口为 CapabilityRegistry.lookup，QuotaPort.tryAcquire。反例要求为服务身份不能代替用户，未知能力默认拒绝。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以A/B、五条合成资源、三角色、断流一次建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/open-platform/catalog/src/main/java/hh/catalog/domain/CapabilityVersion.java` 定义入口。清单、API、事件 → 可见版本目录。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 用运行时反查资源绑定，不一致输出缺失与多余项，禁止按路径猜权限。
5. 按受众区分公开契约和内部端口描述，版本化登记兼容性样例。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`清单、API、事件 → 可见版本目录`。合成样本为A/B、五条合成资源、三角色、断流一次。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-068 | GET /v1/catalog | `app_id code? # → items:*Capability` | 服务 |

API-068 合成请求 `{"app_id":"A"}` → `{"items":[{"code":"item1","semver":"1.0.0","status":"ACTIVE","contract_ref":"ref1","dependencies":["sample1"],"app_id":"A","visibility":"INTERNAL"}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 — · 组件 — · 接口 API-068 · 模型 DB-048。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

汇总产品/入口/API/事件/资源绑定，版本、可见性、依赖、状态、弃用，公开契约与运行时读回比对。

## 10. 异常与边界条件

用运行时反查资源绑定，不一致输出缺失与多余项，禁止按路径猜权限。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope R01 platform/open-platform/catalog/src/main/java/hh/catalog/domain/CapabilityVersion.java engineering/checks/R01/check.py
python engineering/verify.py R01
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template R01
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof R01`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-068-AC01 生成可检索目录，双次生成无差异，公开操作与方法路径一一对应。
- [ ] AC02 · TEST-068-AC02 内部路由、重复标识、未知操作或未声明的破坏性变更被阻断。
- [ ] AC03 · TEST-068-AC03 公开包与生成文档无内部路径、私有模型或秘密引用。纯 API 样例无需生成虚假菜单。

- [ ] 目录、差异和反例。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-068。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
