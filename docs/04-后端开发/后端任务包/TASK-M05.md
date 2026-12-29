# TASK-M05 审批实例与待办

## 1. 任务基本信息

TASK-M05 · 审批实例与待办 · BC-009 审批 · P1 · 领域与适配 · 复杂度 高  
REQ-065 / FR-64 · V0.7 · R2 · 协同负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

审批实例与待办，交付状态和事务断言、并发轨迹。

## 3. 前置条件

M04、M01 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt M05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `eeeda9de495c927b6dd9073589a3d54ebd67f33e1cfb6db2995720df27046294`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/06.md 的 M05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.6 FR-64
- docs/03-系统架构/领域驱动设计.md 的 BC-009 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 M05 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/approval/runtime/src/main/java/hh/runtime/domain/ApprovalInstance.java`、`engineering/checks/M05/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/approval/runtime/`、`engineering/checks/M05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/approval/definition/src/main/java/hh/definition/domain/Definition.java`、`platform/events/src/main/java/hh/events/domain/Delivery.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/M05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现按调用方对象引用发起、我的待办、通过、驳回、撤回、历史和终态事件。明确自审限制、重复请求与期望版本。

BC-009 审批。聚合根 Definition、ApprovalInstance，值对象 Step、ActorRule、ObjectRef。不变量为固定发布版，当前节点唯一胜者，拒自审和无人自动通过。不修改申请对象。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 ApprovalInstance.decide(step, actor, action, version) → NextStep 或 ApprovalConcluded。协作端口为 DefinitionReader.byRevision，ActorEligibility.current。反例要求为并发只有一个胜者，终态事件仅一次。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以两级定义 v1/v2、两名审批人、同序号重复事件建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/approval/runtime/src/main/java/hh/runtime/domain/ApprovalInstance.java` 定义入口。instance_id, step, version → 结论及事件。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 自审拒绝，两人同时办理一胜。无人保留节点，禁自动通过，未授权不得改派。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`instance_id, step, version → 结论及事件`。合成样本为两级定义 v1/v2、两名审批人、同序号重复事件。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-064 | POST /v1/approvals/start | `definition_id object_ref business_key → instance_id version:n` | 申请 |
| API-065 | GET /v1/approvals | `view=TODO,MINE # → items:*Approval total_pending:n` | 成员 |
| API-066 | GET /v1/approvals/history | `instance_id → steps:*History actions:*id version:n` | 参与者 |
| API-067 | POST /v1/approvals/act | `instance_id step:n action=APPROVE,REJECT,WITHDRAW reason:s expected_version:n → status step:n version:n` | 参与者 |

API-064 合成请求 `{"definition_id":"def1","object_ref":"doc1","business_key":"sample1"}` → `{"instance_id":"approval1","version":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-022 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-012 · 接口 API-064、API-065、API-066、API-067 · 模型 DB-045、DB-046、DB-047。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

按调用方对象引用发起，我的待办，通过/驳回/撤回，历史与终态事件，自审限制、幂等、期望版本。Q-28 无人可办停原节点，不自动通过。改派或终止权另定，默认无该动作。

撤回仅限申请人且首节点尚未办理。无人可办只恢复原处理资格，禁止自动改派。

## 10. 异常与边界条件

自审拒绝，两人同时办理一胜。无人保留节点，禁自动通过，未授权不得改派。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope M05 platform/approval/runtime/src/main/java/hh/runtime/domain/ApprovalInstance.java engineering/checks/M05/check.py
python engineering/verify.py M05
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template M05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof M05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-065-AC01 旧实例依原定义完成。相同请求幂等，并发通过和驳回仅一项成功，产生一条终态事件。
- [ ] AC02 · TEST-065-AC02 自审、代替他人处理、越权撤回和终态再写均拒绝，失败不产生成功事件。

- [ ] 状态和事务断言、并发轨迹。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-Q28、TEST-RACE、TEST-API-064、TEST-API-065、TEST-API-066、TEST-API-067。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC332 待办展示后关闭资源，提交重新授权，拒绝时节点不推进。

- [ ] EC332-M05-01 待办展示后关闭资源，提交重新授权，拒绝时节点不推进。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
