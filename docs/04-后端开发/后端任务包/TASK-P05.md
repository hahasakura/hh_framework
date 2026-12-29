# TASK-P05 实现角色授予与分级管理

## 1. 任务基本信息

TASK-P05 · 实现角色授予与分级管理 · BC-004 授权 · P0 · 领域与适配 · 复杂度 高  
REQ-028 / FR-28 · V0.3 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

实现角色授予与分级管理，交付授予矩阵和变更差异。

## 3. 前置条件

P04 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `9c1d1b77a3acc70f9409a857cc846d4d3e3a0f2b9ef5c760b07b1f8a08a52db9`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的契约、授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-28
- docs/03-系统架构/领域驱动设计.md 的 BC-004 行和战术实现
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 资源与授权 及 P05 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 P05 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/grants/src/main/java/hh/grants/domain/GrantBatch.java`、`engineering/checks/P05/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/grants/`、`engineering/checks/P05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按租户、产品、角色、生效组织与期限授予成员或组。提供批量预览、撤销、授权上限、互斥职责检查和版本控制。

BC-004 授权。聚合根 Role、GrantBatch、PolicySet，值对象 TimeWindow、Scope、FieldUse、Decision。不变量为同租户同产品同角色一批，先全量校验再原子增撤，策略按命中行合并。不替业务判断状态。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 GrantBatch.apply(delta, actorCeiling, expectedVersion) → GrantsChanged，DecisionService.authorize(facts) → Decision。协作端口为 GrantRepository.saveIfVersion，EpochPort.current。反例要求为单项受阻整批回滚，禁止按多个来源拼出额外字段。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/grants/src/main/java/hh/grants/domain/GrantBatch.java` 定义入口。role_id=r1, changes[2], expected_version=1 → added[], removed[], version。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 以 role.version 为批次版本，预览引用绑定操作者、上下文、版本及变更摘要，APPLY 必传 preview_ref，先验互斥和上限再单批 CAS。一名目标冲突全批零写。服务时钟含起不含止。最后管理员失效先撤权，接替独立核验。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`role_id=r1, changes[2], expected_version=1 → added[], removed[], version`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-026 | GET /v1/roles | `app_id role_id? binding_page:n? # → roles:*Role grants:*Grant groups:*Pair` | 授权管理 |
| API-027 | POST /v1/roles/save | `mode role:Role expected_version:n binding_changes:*BindingChange? preview_ref? → mode version:n role_id，预览另返差异、人数、凭证、期限` | 授权管理 |
| API-028 | POST /v1/grants | `role_id mode=PREVIEW,APPLY changes:*Grant expected_version:n reason:s preview_ref? → added:*id removed:*id blocked:*id version:n unchanged:*id preview_ref?` | 授权管理 |
| API-081 | POST /v1/groups | `group_id members:*id expected_version:n → version:n group_id` | 授权管理 |

API-026 合成请求 `{"app_id":"A"}` → `{"roles":[{"role_id":"r1","name":"研发组","app_id":"A","ceiling":["sample1"],"conflicts":[],"version":1,"enabled":true,"bindings":[],"binding_total":0}],"grants":[{"id":"sample1","principal_kind":"MEMBER","principal_id":"m1","org_id":"o1","starts_at":"2027-01-01T00:00:00Z","policy_id":"pol1","operation":"ADD","role_id":"r1"}],"groups":[{"key":"name","value":"on"}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-009 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-008、CMP-009、CMP-010 · 接口 API-026、API-027、API-028、API-081 · 模型 DB-023、DB-024、DB-025、DB-070、DB-071。— 表示本卡没有直接映射，关联不扩大写权限。

DB-070 由 P05 迁移与维护，影响查询和关停仅通过授权端口暴露。

## 9. 业务规则

按租户/产品/角色/生效组织/期限授予，批量预览、撤销、授权上限、互斥职责、版本控制。Q-26 冲突整批零写，剔除受阻对象重新预览。 Q-27 最后管理员失效先撤权。接替人独立核验，未确认具体人之前保持恢复受限。 Q-29 服务端判断含开始不含结束，界面标明时区。

API-028 预览用 role.version，返回 preview_ref。确认必须用同一角色、主体集合、版本、原因和原预览引用，另分配提交幂等键。到期、被修改或身份变化则拒绝，重新预览。API-031 策略单独读回和保存。

## 10. 异常与边界条件

以 role.version 为批次版本，预览引用绑定操作者、上下文、版本及变更摘要，APPLY 必传 preview_ref，先验互斥和上限再单批 CAS。一名目标冲突全批零写。服务时钟含起不含止。最后管理员失效先撤权，接替独立核验。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P05 platform/identity/grants/src/main/java/hh/grants/domain/GrantBatch.java engineering/checks/P05/check.py
python engineering/verify.py P05
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-028-AC01 验证上海经理兼深圳普通成员的管理范围仅覆盖上海。查看权限与可转授权限分别判断。
- [ ] AC02 · TEST-028-AC02 禁止自行提权、借岗位扩大可授范围和同时持有冲突职责。并发保存旧版本被拒。
- [ ] AC03 · TEST-028-AC03 处理 P03 的管理员绑定请求。仅在生命周期与目标主体都满足条件时生效，重复请求无重复授予，租户管理员不能因此获得平台管理权。

- [ ] 授予矩阵和变更差异。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-Q26、TEST-API-026、TEST-API-027、TEST-API-028、TEST-API-081。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 实现只读影响端口和门闩。两事务交换提交顺序，先授权必可见，先关停必拒绝，旧代次重放零写。

- [ ] EC332 迁移 DB-071，API-026、API-027 验越权、并发增撤、跨租户、旧代次和重新授权。

- [ ] EC332-P05-01 迁移 DB-071，API-026、API-027 验越权、并发增撤、跨租户、旧代次和重新授权。
- [ ] EC332-P05-02 API-027 重复资源或相反操作均拒绝，整批零写。
- [ ] EC332-P05-03 预览后成员、角色、代次变化或到期，提交返回冲突。
- [ ] EC332-P05-04 显式 REAUTHORIZE 更新唯一行且审计保留前后值，关闭时仍能 REMOVE。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
