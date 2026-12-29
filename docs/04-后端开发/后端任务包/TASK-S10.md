# TASK-S10 验收通用数据与任务服务

## 1. 任务基本信息

TASK-S10 · 验收通用数据与任务服务 · 数据验收 · P1 · 集成验收 · 复杂度 中  
REQ-060 / FR-59 · V0.6 · R1 · 公共服务负责人 / 模块评审人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

验收通用数据与任务服务，交付服务接入目录、读回证据和跨租户反例。

## 3. 前置条件

S01、S02、S03、S05、S07、S08、S09、P14、U11 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S10`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `a4f59ccc89c6885adcc8da84700e0fc66f0f62074e43d2dc2ea492e339ca9792`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S10 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-59
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.3工程能力增强.md 的 S10 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 S10 行。

- docs/plan/v3-acceptance.md 中第 13 节列出的场景。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/services/services.py`、`engineering/checks/S10/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/services/`、`docs/catalog/`、`engineering/checks/S10/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java`、`platform/settings/src/main/java/hh/settings/domain/SettingHistory.java`、`platform/numbering/src/main/java/hh/numbering/domain/NumberSequence.java`、`platform/audit/src/main/java/hh/audit/domain/RetentionPolicy.java`、`platform/jobs/src/main/java/hh/jobs/domain/Schedule.java`、`platform/data-transfer/export/src/main/java/hh/export/domain/ExportRequest.java`、`platform/data-transfer/import/src/main/java/hh/import/domain/ImportBatch.java`、`engineering/acceptance/platform/identity_e2e.py`、`engineering/acceptance/ui/workbench.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S10/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

用两个隔离的测试调用方接入上述能力。在 K8s 执行配置读取、编号、导入、调度、导出、下载及审计回查。复跑 V3-A09、A12、B04 和 B06，证明暂停租户隔离、配额与异步执行边界。复核同一主对象在列表、详情、计数、汇总和导出中的范围，核对撤权后的旧文件。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-011、CMP-012。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/services/services.py` 定义入口。两租户、旧文件与租约 → 作业及文件证据。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 接管任务后重放旧提交，缩权后下载旧件，两个负例均无新增效果。
5. 复核同一主对象在列表、详情、计数、汇总和导出中的范围，核对撤权后的旧文件。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`两租户、旧文件与租约 → 作业及文件证据`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |
| API-038 | GET /v1/dictionary | `app_id kind? codes:s? revision:n? # → items:*Item` | 成员 |
| API-040 | GET /v1/settings | `app_id key → value:s type source version:n history:*Pair` | 配置读取 |
| API-042 | POST /v1/numbers | `app_id rule_id → number period` | 服务 |
| API-047 | GET /v1/jobs | `job_id? # → items:*Job` | 任务读取 |
| API-052 | GET /v1/exports/result | `job_id → status ref_id?` | 导出 |
| API-054 | POST /v1/imports/validate | `file_ref template_ver:n source → batch_id errors:n error_ref? version:n` | 导入 |
| API-055 | POST /v1/imports/confirm | `batch_id expected_version:n → job_id status` | 导入 |

API-037 合成请求 `{"ref_id":"ref1","purpose":"view"}` → `"hello"`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-016、PAGE-017、PAGE-018 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-011、CMP-012 · 接口 API-037、API-038、API-040、API-042、API-047、API-052、API-054、API-055 · 模型 DB-030、DB-031、DB-033、DB-034、DB-035、DB-036、DB-037、DB-039、DB-040。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

两个隔离调用方接入，K8s 执行配置/编号/导入/调度/导出/下载/审计回查，复跑 A09、A12、B04、B06。

## 10. 异常与边界条件

接管任务后重放旧提交，缩权后下载旧件，两个负例均无新增效果。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S10 engineering/acceptance/services/services.py engineering/checks/S10/check.py
python engineering/verify.py S10
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template S10
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S10`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-060-AC01 每个服务有公开契约、权限目录、最小调用样例及独立测试。重建工作负载后任务结果和文件可追溯。
- [ ] AC02 · TEST-060-AC02 无任何行业应用时全套可运行。禁用可选模块不会造成无关服务启动失败。
- [ ] AC03 · TEST-060-AC03 V3-G06 冻结夹具核对有序主键集合，再缩窄授权。旧交付拒绝，新文件符合当前行列范围。
- [ ] V3-A09 租户开通中断重试，随后暂停、到期、恢复并申请注销 → 无重复组织和初始授权。暂停阻止访问与新作业，恢复重验资格，归档租户旧会话不恢复
- [ ] V3-A12 保留导出功能，收窄部门范围、转移记录或调整字段为脱敏，再下载旧文件 → 旧文件不可交付，旧链接失效。重建只包含当前允许且未超出原申请范围的内容
- [ ] V3-B04 执行者 A 暂停，租约过期后 B 接管，再恢复 A → 只有新代次可提交。旧持有者不能续租，外部系统按业务键查回执或转人工，不重复作用
- [ ] V3-B06 同一对象绑定两个独立引用，撤销其中之一并访问旧地址 → 禁止通过失权引用访问，合法引用不受影响，清理不误删
- [ ] 服务接入目录、读回证据和跨租户反例。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] V3-G06 主验 · TEST-V3-G06 同一主对象多条关联，排序时间相同，翻页后收窄权限并导出 → 稳定快照内无漏重，计数和汇总按主对象，权限收窄后旧文件失效。保留主键集合、计数、导出列及拒绝回执。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
