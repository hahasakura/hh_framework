# TASK-V03 发现并跟踪升级任务

## 1. 任务基本信息

TASK-V03 · 发现并跟踪升级任务 · BC-015 版本中心 · P2 · 领域与适配 · 复杂度 中  
REQ-078 / FR-77 · V0.9 · R2 · 版本中心负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

发现并跟踪升级任务，交付事件顺序、转移记录及未闭合差异。

## 3. 前置条件

V02、M01、S07 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt V03`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `cfce398181626090b0369781b996396215b1d95bcb0ca2af648f32a4defa0774`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/08.md 的 V03 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.8 FR-77
- docs/03-系统架构/领域驱动设计.md 的 BC-015 行和战术实现
- docs/platform-v3.md §7 状态与发布判断
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `release/tracking/src/main/java/hh/tracking/domain/Upgrade.java`、`engineering/checks/V03/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `release/tracking/`、`release/reconcile/`、`engineering/checks/V03/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `release/receipts/src/main/java/hh/receipts/domain/Observation.java`、`platform/events/src/main/java/hh/events/domain/Delivery.java`、`platform/jobs/src/main/java/hh/jobs/domain/Schedule.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/V03/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现通知触发、周期补漏和发布前复核。按发行编号、接入方、环境与目标组合去重。记录待评估、无影响、待升级、需迁移、阻塞、灰度中、已验证、已回退和待核实。通过公开接口接收 M01 的通知并登记 S07 周期补漏。保留发布流程主动复核入口，通知或调度中断后按消费位置核对，禁止在业务请求中反向同步调用版本中心。

BC-015 版本中心。聚合根 Artifact、Observation、Upgrade、CompatibilityRule，值对象 Digest、Batch、EvidenceWindow。不变量为声明和观测分离，混合不关单，未知不放行。不进入业务请求。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 Upgrade.observe(batch, verified) → UpgradeState，CompatibilityRule.evaluate(candidate, clock) → Decision。协作端口为 ObservationReader.byBatch，PolicyStore.validAt。反例要求为过期策略不放行，回退必重开。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以A 单条、B 批量、同旧版 SDK、两批次与可控时间建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `release/tracking/src/main/java/hh/tracking/domain/Upgrade.java` 定义入口。release_id, app_id, env, target → upgrade_id。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 通知和扫描竞争用唯一键，断流补扫，混合不关单，回退重开。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`release_id, app_id, env, target → upgrade_id`。合成样本为A 单条、B 批量、同旧版 SDK、两批次与可控时间。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-074 | POST /v1/upgrades/reconcile | `release_id app_id env target → upgrade_id status` | 发布集成 |

API-074 合成请求 `{"release_id":"sample1","app_id":"A","env":"test","target":"2.0.0"}` → `{"upgrade_id":"sample1","status":"PENDING","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 — · 组件 — · 接口 API-074 · 模型 DB-054。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

通知触发、周期补漏、发布前复核，按发行编号/接入方/环境/目标去重，状态机与未闭合差异。

## 10. 异常与边界条件

通知和扫描竞争用唯一键，断流补扫，混合不关单，回退重开。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

无环境授权不接触现场。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope V03 release/tracking/src/main/java/hh/tracking/domain/Upgrade.java engineering/checks/V03/check.py
python engineering/verify.py V03
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template V03
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof V03`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-078-AC01 V3-D01 模拟丢失、重复、乱序通知，补扫只形成一项有效任务，按最新策略重新评估。回退后重开任务。
- [ ] AC02 · TEST-078-AC02 只有所有目标实例一致、旧版本退出、验证证据完整才能关闭。风险缓解不得改写为升级完成。
- [ ] V3-D01 丢弃、重复、倒序发送发布通知，再触发周期和发布前核对 → 同一发布、应用、环境和目标只有一个有效任务，最新策略不倒退
- [ ] 事件顺序、转移记录及未闭合差异。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-074。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
