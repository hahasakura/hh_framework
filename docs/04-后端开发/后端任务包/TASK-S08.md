# TASK-S08 受控异步导出

## 1. 任务基本信息

TASK-S08 · 受控异步导出 · BC-008 数据交换 · P1 · 领域与适配 · 复杂度 高  
REQ-058 / FR-57 · V0.6 · R3 · 公共服务负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

受控异步导出，交付文件字段断言、三次授权和审计。

## 3. 前置条件

S04、S06、P08、P09 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S08`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `0a23b7b4141e4c070628fda71602cac2280d8f188723cff5d38bc4c0b0930648`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S08 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-57
- docs/03-系统架构/领域驱动设计.md 的 BC-008 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.3工程能力增强.md 的 S08 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 S08 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 S08 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/data-transfer/export/src/main/java/hh/export/domain/ExportRequest.java`、`engineering/checks/S08/check.py`、`platform/data-transfer/export/web/ExportRequestPage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/data-transfer/export/`、`engineering/checks/S08/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/file/src/main/java/hh/file/domain/QuotaAccount.java`、`platform/jobs/src/main/java/hh/jobs/domain/Job.java`、`foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java`、`platform/identity/diagnostics/src/main/java/hh/diagnostics/infrastructure/EpochReader.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S08/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

定义注册式数据源与字段白名单。创建、执行、下载分别授权，查询范围只能收窄，生成临时文件并记录导出审计。绑定租户、应用、请求主体和用途，保存初始范围、字段及来源版本。执行时取提交范围与当前权限的交集，下载时按当前有效范围检查整个制品。权限收窄、原记录转移或不能证明覆盖时废止旧交付并重新生成。按稳定复合键分批读取已授权主对象，批量加载关联数据，保留快照边界及字段策略版本。

BC-008 数据交换。聚合根 ImportBatch、ExportRequest，值对象 TemplateVersion、ScopeSnapshot。不变量为提交重验，导出只缩小范围，导入整批成功或零写。不跨域批量写库。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 CMP-001、CMP-003、CMP-005、CMP-011、CMP-012。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-017 导出记录 /exchange/exports，选字段创建后查执行结果，范围缩小废止旧件并提示重建。

该上下文的领域行为为 ImportBatch.confirm(digest, version) → BatchReceipt，ExportRequest.revalidate(scope) → DownloadDecision。协作端口为 BatchWriter.commitAll，ExportSource.query。反例要求为预检与提交数据不同需重验，不得交付越权行。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/data-transfer/export/src/main/java/hh/export/domain/ExportRequest.java` 定义入口。source, fields, filter_ref → job_id, ref_id。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 取提交与执行范围交集，下载重验整个制品，撤掉一行也废旧链接。
5. 按稳定复合键分批读取已授权主对象，批量加载关联数据，保留快照边界及字段策略版本。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`source, fields, filter_ref → job_id, ref_id`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |
| API-047 | GET /v1/jobs | `job_id? # → items:*Job` | 任务读取 |
| API-051 | POST /v1/exports | `source fields:*id filter_ref → job_id status` | 导出 |
| API-052 | GET /v1/exports/result | `job_id → status ref_id?` | 导出 |

API-037 合成请求 `{"ref_id":"ref1","purpose":"view"}` → `"hello"`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-017 · 组件 CMP-001、CMP-003、CMP-005、CMP-011、CMP-012 · 接口 API-037、API-047、API-051、API-052 · 模型 DB-030、DB-031、DB-037、DB-039。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

注册式数据源与字段白名单，创建/执行/下载分别授权，范围交集，范围收窄即废止旧文件。

## 10. 异常与边界条件

取提交与执行范围交集，下载重验整个制品，撤掉一行也废旧链接。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S08 platform/data-transfer/export/src/main/java/hh/export/domain/ExportRequest.java engineering/checks/S08/check.py platform/data-transfer/export/web/ExportRequestPage.tsx
python engineering/verify.py S08
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template S08
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S08`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-058-AC01 使用五条合成记录，授权三条时文件仅含三条，电话按导出策略脱敏，无权字段不在文件中。
- [ ] AC02 · TEST-058-AC02 执行前或下载前撤权均不得交付，任意 SQL 或列名不可作为客户端输入。
- [ ] AC03 · TEST-058-AC03 V3-A12 剩余导出权限有效，但可见范围由三个部门收窄至一个，或某字段由明文变为脱敏。旧文件和历史直链拒绝，重建结果只含允许的记录与字段。
- [ ] AC04 · TEST-058-AC04 同时间多关联样本跨页无漏重，游标换主体、改筛选或权限变化不得沿用旧范围。
- [ ] V3-A12 保留导出功能，收窄部门范围、转移记录或调整字段为脱敏，再下载旧文件 → 旧文件不可交付，旧链接失效。重建只包含当前允许且未超出原申请范围的内容
- [ ] 文件字段断言、三次授权和审计。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-EXPORT、TEST-API-051、TEST-API-052、TEST-058-UI17。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC332 生成中及下载前换代，旧文件与直链均拒绝。

- [ ] EC332-S08-01 生成中及下载前换代，旧文件与直链均拒绝。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
