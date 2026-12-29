# TASK-S03 通用业务编号

## 1. 任务基本信息

TASK-S03 · 通用业务编号 · BC-006 编号 · P1 · 领域与适配 · 复杂度 中  
REQ-053 / FR-52 · V0.5 · R2 · 公共服务负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

通用业务编号，交付并发结果与边界测试。

## 3. 前置条件

P07、P10、F08 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S03`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `ab9f92884ebd01d7734ed790093eb9f4d1cbd50fa7836cfefcaaf7f53a627053`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S03 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-52
- docs/03-系统架构/领域驱动设计.md 的 BC-006 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/numbering/src/main/java/hh/numbering/domain/NumberSequence.java`、`engineering/checks/S03/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/numbering/`、`engineering/checks/S03/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`、`platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S03/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现按租户、产品、规则分区的编号 API，支持前缀、日期、时区、位数、周期及幂等请求。明确允许空号，不承诺无间隙。

BC-006 编号。聚合根 NumberSequence，值对象 Period、RuleKey。不变量为分区递增，同请求键只取一次。不保证连续。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 NumberSequence.allocate(period, intent) → NumberAllocated。协作端口为 SequenceRepository.lockPartition，Clock。反例要求为并发唯一，溢出拒绝，不回填空号。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/numbering/src/main/java/hh/numbering/domain/NumberSequence.java` 定义入口。rule_id, zone, period, idem_key → number。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 同分区锁计数行，跨周期用可控时钟，多线程不重复，重放返回原号，溢出拒绝。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`rule_id, zone, period, idem_key → number`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-042 | POST /v1/numbers | `app_id rule_id → number period` | 服务 |

API-042 合成请求 `{"app_id":"A","rule_id":"rule1"}` → `{"number":"A-202701-001","period":"202701","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 — · 组件 — · 接口 API-042 · 模型 DB-035、DB-036。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

按租户/产品/规则分区，前缀/日期/时区/位数/周期，幂等，允许空号。

## 10. 异常与边界条件

同分区锁计数行，跨周期用可控时钟，多线程不重复，重放返回原号，溢出拒绝。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S03 platform/numbering/src/main/java/hh/numbering/domain/NumberSequence.java engineering/checks/S03/check.py
python engineering/verify.py S03
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template S03
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S03`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-053-AC01 固定时钟验证跨期重置，同分区 100 个并发独立请求无重复。同键重试结果相同。
- [ ] AC02 · TEST-053-AC02 序列耗尽或同键异参明确拒绝。另一租户同编码不消耗本租户序列。

- [ ] 并发结果与边界测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-042。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
