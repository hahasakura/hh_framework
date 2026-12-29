# TASK-P10 建立操作审计

## 1. 任务基本信息

TASK-P10 · 建立操作审计 · BC-012 审计 · P0 · 领域与适配 · 复杂度 中  
REQ-034 / FR-34 · V0.3 · R3 · 审计负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

建立操作审计，交付脱敏日志及事务断言。

## 3. 前置条件

P03、F08、P07、H05 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P10`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `29a0e3d42c85f6ac77b1589f1d0f294f16daf83d0bec077db8a76640467373bc`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P10 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-34
- docs/03-系统架构/领域驱动设计.md 的 BC-012 行和战术实现
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 P10 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 P10 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 可靠性与交付 及 P10 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 治理 专题和 P10 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`engineering/checks/P10/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/audit/`、`foundation/java/audit/`、`engineering/checks/P10/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/directory/src/main/java/hh/directory/domain/Membership.java`、`foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java`、`platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P10/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

记录登录、拒绝、授权变更和关键写入的操作者、租户、资源、结果与请求标识。通过本域事务记录审计事实，再由审计中心幂等接收。提供按授权范围检索的接口，禁止跨中心共用写事务。使用 F08 持久化审计事件并以最小投递器完成发送和确认，按租户、来源和事件标识幂等接收。审计本身不递归产生同类事件。接收 H05 认证审计事实，去重和脱敏后按主体隔离查询。落实 F06 写操作审计声明，统一最小元信息、字段允许清单和脱敏差异采集，关联本域事件与拒绝原因。

BC-012 审计。聚合根 AuditFact、RetentionPolicy，值对象 RedactedDiff、RequestId。不变量为按事件追加，冻结与未审批数据仅预览。不回写源域。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 AuditFact.capture(redactedEvent) → AuditFact，RetentionPolicy.preview(asOf) → Preview。协作端口为 AuditRepository.appendOnce，FreezeReader.isFrozen。反例要求为重投无额外记录，预览零删除。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java` 定义入口。event_id, actor_id, request_id → 一条脱敏审计。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 使用 F08 最小扫描器，投影故障恢复后重投只追加一次，审计查询不递归。
5. 落实 F06 写操作审计声明，统一最小元信息、字段允许清单和脱敏差异采集，关联本域事件与拒绝原因。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`event_id, actor_id, request_id → 一条脱敏审计`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-034 | GET /v1/audit | `app_id? action? object_id? request_id? from:t? to:t? # actor_id? → items:*Audit` | 审计 |

API-034 合成请求 `{}` → `{"items":[{"request_id":"req-1","actor_id":"u1","object_id":"file1","action":"sample1","outcome":"SUCCESS","occurred_at":"2027-01-01T00:00:00Z","diff":"sample1","app_id":"A"}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-012 · 组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-008 · 接口 API-034 · 模型 DB-029。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

登录/拒绝/授权变更/关键写入，本域事务记录后幂等接收，按授权范围检索，不递归产生同类事件。

## 10. 异常与边界条件

使用 F08 最小扫描器，投影故障恢复后重投只追加一次，审计查询不递归。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P10 platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java engineering/checks/P10/check.py
python engineering/verify.py P10
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P10
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P10`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-034-AC01 由一条测试请求定位业务变更及审计记录，成功历史只写一次，失败尝试单独标记。认证拒绝可追溯，重投不重复，秘密扫描无命中。
- [ ] AC02 · TEST-034-AC02 回滚事务不得记录为业务成功，跨租户审计与敏感参数泄露测试失败即拦截。
- [ ] AC03 · TEST-034-AC03 V3-B05 审计接收方暂时不可用时，已提交的本域审计事实可追踪且恢复后只落库一次。未提交的成功事实不可见，失败尝试由独立路径记录。
- [ ] AC04 · TEST-034-AC04 缺策略及未登记字段阻止采集，认证正文始终不可采集。失败记录与成功事实分开，注入合成敏感值后扫描结果为零。
- [ ] V3-B05 审计接收端离线时提交与回滚各一次，恢复后重复投递 → 已提交事实可追溯且只入库一次，回滚无成功事实，失败尝试另记
- [ ] 脱敏日志及事务断言。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-034。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 注入代操作、重试、审计写失败，核对实际人和目标、单次成功事实、拒绝告警及秘密零命中。

- [ ] EC332 分别注入本域写失败、中心离线、格式错误、积压及运行日志失败，核对事务和告警。

- [ ] EC332-P10-01 分别注入本域写失败、中心离线、格式错误、积压及运行日志失败，核对事务和告警。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
