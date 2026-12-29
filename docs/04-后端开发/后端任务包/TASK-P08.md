# TASK-P08 实现字段策略与写入检查

## 1. 任务基本信息

TASK-P08 · 实现字段策略与写入检查 · BC-004 授权 · P0 · 领域与适配 · 复杂度 高  
REQ-032 / FR-32 · V0.3 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

实现字段策略与写入检查，交付脱敏样本和读写反例。

## 3. 前置条件

P07 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P08`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `30bf8e5472558c134e6e7d51c5635b83bc51d60e7ab2b269b04ef480e25113ec`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P08 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-32
- docs/03-系统架构/领域驱动设计.md 的 BC-004 行和战术实现
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3工程能力增强.md 的 P08 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 P08 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 P08 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java`、`engineering/checks/P08/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/java/field-policy/`、`platform/identity/fields/`、`engineering/checks/P08/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P08/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按记录匹配可读、脱敏、筛选、排序、导出和修改字段。提供写入白名单及原归属与目标归属双重检查。复用 P07 的逐条授予结果，保留记录条件与字段集的关联，不将全量可见与个人敏感字段合并为全量明文。把可筛选、可排序、可统计、可导出与可读字段按当前动作及命中行分别计算。

BC-004 授权。聚合根 Role、GrantBatch、PolicySet，值对象 TimeWindow、Scope、FieldUse、Decision。不变量为同租户同产品同角色一批，先全量校验再原子增撤，策略按命中行合并。不替业务判断状态。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 GrantBatch.apply(delta, actorCeiling, expectedVersion) → GrantsChanged，DecisionService.authorize(facts) → Decision。协作端口为 GrantRepository.saveIfVersion，EpochPort.current。反例要求为单项受阻整批回滚，禁止按多个来源拼出额外字段。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java` 定义入口。decision_id, object_ref, usage → visible/masked/rejected。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 只合并命中当前行的来源，原归属和新归属分别校验。拒绝未声明字段及侧信道排序。
5. 把可筛选、可排序、可统计、可导出与可读字段按当前动作及命中行分别计算。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`decision_id, object_ref, usage → visible/masked/rejected`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-030 | POST /v1/field-policies | `decision_id object_ref usage=READ,WRITE,SORT,FILTER,EXPORT → visible:*id masked:*id rejected:*id revision:n` | 服务 |
| API-031 | POST /v1/policies/save | `role_id rules:*Scope fields:*Field mode=PREVIEW,APPLY expected_version:n reason:s → version:n blocked:*id` | 授权管理 |
| API-084 | GET /v1/policies | `role_id → rules:*Scope fields:*Field version:n actions:*Resource` | 授权管理 |

API-030 合成请求 `{"decision_id":"sample1","object_ref":"doc1","usage":"READ"}` → `{"visible":["title"],"masked":["phone"],"rejected":["privateNote"],"revision":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-009 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-008、CMP-009、CMP-010 · 接口 API-030、API-031、API-084 · 模型 DB-023、DB-026、DB-027。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

可读/脱敏/筛选/排序/导出/修改字段，写入白名单，原归属与目标归属双重检查。

## 10. 异常与边界条件

只合并命中当前行的来源，原归属和新归属分别校验。拒绝未声明字段及侧信道排序。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P08 foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java engineering/checks/P08/check.py
python engineering/verify.py P08
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P08
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P08`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-032-AC01 两条授权分别给本人明文和全租户脱敏，结果中仅本人明文。字段裁剪发生在返回浏览器之前。
- [ ] AC02 · TEST-032-AC02 敏感字段排序探测、越权改负责人、额外提交管理字段和未授权导出均拒绝。
- [ ] AC03 · TEST-032-AC03 同一敏感字段在本人和非本人行权限不同，借排序、聚合、筛选或导出探测受限值均拒绝。

- [ ] 脱敏样本和读写反例。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-030、TEST-API-031、TEST-API-084。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC332 旧代次不得读取明文、排序或写字段，逐行关联不丢失。

- [ ] EC332-P08-01 旧代次不得读取明文、排序或写字段，逐行关联不丢失。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
