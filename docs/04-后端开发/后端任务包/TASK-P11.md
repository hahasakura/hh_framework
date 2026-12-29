# TASK-P11 建立受限文件服务

## 1. 任务基本信息

TASK-P11 · 建立受限文件服务 · BC-007 文件 · P0 · 领域与适配 · 复杂度 高  
REQ-035 / FR-35 · V0.3 · R3 · 文件负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

建立受限文件服务，交付文件生命周期和并发测试。

## 3. 前置条件

P06、P07、P09、P10、K06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P11`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `29c63326fad231edc275849455b50456d4cadfac12904ccdb5e8f982d448e9d1`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P11 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-35
- docs/03-系统架构/领域驱动设计.md 的 BC-007 行和战术实现
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/file/src/main/java/hh/file/domain/FileObject.java`、`engineering/checks/P11/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/file/`、`foundation/java/file-api/`、`engineering/checks/P11/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java`、`platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`、`platform/identity/diagnostics/src/main/java/hh/diagnostics/infrastructure/EpochReader.java`、`platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`engineering/k8s/data/volumes.yaml`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P11/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现临时上传、业务确认、下载及过期清理。绑定时调用业务授权接口，保存租户、用途、对象关系和状态。将对象与业务引用分开。每次读取按租户、引用、用途和当前授权重新判定。受即时撤权约束的下载通过受控代理或可在线撤销的入口交付。

BC-007 文件。聚合根 FileObject、QuotaAccount，值对象 Reference、Purpose、Bytes。不变量为绑定与计数在对象根内，配额预占后确认，失败释放。不持有业务对象。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 QuotaAccount.reserve(bytes, key) → Hold，FileObject.bind(ref, hold) → FileBound。协作端口为 ObjectStore.put，ReferenceAccess.check。反例要求为同键不多扣，过期占用只释放一次。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/file/src/main/java/hh/file/domain/FileObject.java` 定义入口。object_id, owner_ref, purpose → ref_id。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 临时对象确认后才能下载，锁根更新计数，解绑一引用后另一合法引用仍能读。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`object_id, owner_ref, purpose → ref_id`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-035 | POST /v1/uploads | `file:bin → object_id expires_at:t version:n` | 文件上传 |
| API-036 | POST /v1/references | `object_id owner_ref purpose action=BIND,UNBIND expected_version:n ref_id? → ref_id version:n` | 文件管理 |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |

API-035 合成请求 `{"file":"hello"}` → `{"object_id":"file1","expires_at":"2027-01-01T00:00:00Z","version":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-015、PAGE-017、PAGE-018、PAGE-026 · 组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-008、CMP-011、CMP-012 · 接口 API-035、API-036、API-037 · 模型 DB-030、DB-031。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

临时上传、业务确认、下载、过期清理，按租户/引用/用途/当前授权每次重判，可撤销入口。

## 10. 异常与边界条件

临时对象确认后才能下载，锁根更新计数，解绑一引用后另一合法引用仍能读。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P11 platform/file/src/main/java/hh/file/domain/FileObject.java engineering/checks/P11/check.py
python engineering/verify.py P11
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P11
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P11`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-035-AC01 真实文件上传、确认和授权下载后摘要一致。重复确认不增加关联，清理仅命中过期未绑定对象。
- [ ] AC02 · TEST-035-AC02 错误租户、未确认对象、超限文件、权限撤销后直链均不能访问，清理与确认竞争不误删。
- [ ] AC03 · TEST-035-AC03 V3-B06 同一对象绑定两个不同授权范围的引用。撤掉其中一个引用权限后其旧地址立即失效，另一合法引用仍能下载。
- [ ] AC04 · TEST-035-AC04 用实际下载接口复验 V3-A11 的跨副本撤权和权威状态故障。
- [ ] V3-B06 同一对象绑定两个独立引用，撤销其中之一并访问旧地址 → 禁止通过失权引用访问，合法引用不受影响，清理不误删
- [ ] V3-A11 保留旧缓存并延迟通知，撤权后立即访问第二副本，随后阻断权威版本查询 → 首个新请求即拒绝。无法核实版本时，受限读、写、下载均无旧授权放行
- [ ] 文件生命周期和并发测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-035、TEST-API-036、TEST-API-037。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
