# TASK-S06 后台任务执行内核

## 1. 任务基本信息

TASK-S06 · 后台任务执行内核 · BC-013 作业 · P1 · 领域与适配 · 复杂度 高  
REQ-056 / FR-55 · V0.6 · R2 · 公共服务负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

后台任务执行内核，交付状态图、竞争与恢复记录。

## 3. 前置条件

P07、P09、P10、F08 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S06`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `8ceba444ad6bb563923fa4f18bda452bfbb84903d349999cab9d547ea5a8cdec`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S06 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-55
- docs/03-系统架构/领域驱动设计.md 的 BC-013 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3工程能力增强.md 的 S06 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 S06 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/jobs/src/main/java/hh/jobs/domain/Job.java`、`engineering/checks/S06/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/jobs/`、`engineering/checks/S06/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`、`platform/identity/diagnostics/src/main/java/hh/diagnostics/infrastructure/EpochReader.java`、`platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S06/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现注册式处理器、租户上下文、任务提交、幂等、领取租约、失败分类、有限重试、取消和结果查询。只执行预注册处理器。以单调递增的执行代次作为租约凭证。领取、续租、取消和最终提交均核对任务、代次、持有者和有效期。提交外部动作复用稳定业务幂等键，结果未知时先查回执。设置按租户并发配额、退避和人工核对队列。经 F08 支持的方言与租约条件领取任务，锁能力不足时拒绝就绪。

BC-013 作业。聚合根 Job、Schedule，值对象 Lease、Generation、TriggerKey。不变量为同代且未过期才可续租和提交。不决定业务结果。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 Job.claim(now, owner) → Lease，Job.complete(lease, receipt) → JobFinished。协作端口为 JobRepository.compareAndSet，EffectPort.lookup。反例要求为租约过期不得提交，未知先对账。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/jobs/src/main/java/hh/jobs/domain/Job.java` 定义入口。job_id, owner, generation, lease_until → 单次有效结果。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 领取增代，续租与提交同条件。A 过期 B 接管后 A 提交影响零行，未知先查证。
5. 经 F08 支持的方言与租约条件领取任务，锁能力不足时拒绝就绪。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`job_id, owner, generation, lease_until → 单次有效结果`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-046 | POST /v1/jobs | `handler payload_ref business_key → job_id status` | 服务 |
| API-047 | GET /v1/jobs | `job_id? # → items:*Job` | 任务读取 |
| API-048 | POST /v1/jobs/cancel | `job_id generation:n expected_version:n reason:s → status version:n generation:n` | 任务运维 |

API-046 合成请求 `{"handler":"summary","payload_ref":"sample1","business_key":"sample1"}` → `{"job_id":"job1","status":"QUEUED","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-016、PAGE-017、PAGE-018 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-011、CMP-012 · 接口 API-046、API-047、API-048 · 模型 DB-037。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

注册式处理器、租户上下文、幂等、租约与执行代次、失败分类、有限重试、取消、结果查询、人工核对队列。

## 10. 异常与边界条件

领取增代，续租与提交同条件。A 过期 B 接管后 A 提交影响零行，未知先查证。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S06 platform/jobs/src/main/java/hh/jobs/domain/Job.java engineering/checks/S06/check.py
python engineering/verify.py S06
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template S06
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S06`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-056-AC01 两实例竞争一个任务只产生一次可观察结果。重建工作 Pod 后租约过期可恢复并可追溯尝试次数。
- [ ] AC02 · TEST-056-AC02 未知处理器、跨租户任务和无权限取消失败。重试耗尽进入终态且不无限循环。
- [ ] AC03 · TEST-056-AC03 V3-B04 A 租约过期，B 接管后 A 恢复。旧代次无法续租、提交或覆盖 B 的结果。租户暂停时停止领取并拦截新的外部副作用。
- [ ] AC04 · TEST-056-AC04 两个工作者同时领取同批任务无重复，过期持有者提交零行，缺少必要能力不能退化成无锁领取。
- [ ] V3-B04 执行者 A 暂停，租约过期后 B 接管，再恢复 A → 只有新代次可提交。旧持有者不能续租，外部系统按业务键查回执或转人工，不重复作用
- [ ] 状态图、竞争与恢复记录。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-LEASE、TEST-API-046、TEST-API-047、TEST-API-048。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
