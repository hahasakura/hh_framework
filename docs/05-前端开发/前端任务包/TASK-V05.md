# TASK-V05 交付只读版本管理页

## 1. 任务基本信息

TASK-V05 · 交付只读版本管理页 · BC-015 版本中心 · P2 · 前端与交互 · 复杂度 中  
REQ-080 / FR-79 · V0.9 · R2 · 版本中心负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

交付只读版本管理页，交付权限测试、三视口截图和查询响应。

## 3. 前置条件

V04、U11 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt V05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `2ec9611deb7c753741144647837f5682f5f53942609ad9dd59c39915315f8326`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/08.md 的 V05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.8 FR-79
- docs/03-系统架构/领域驱动设计.md 的 BC-015 行和战术实现
- docs/platform-v3.md §7 状态与发布判断
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `release/web/HHVersionCompare.tsx`、`engineering/checks/V05/check.py`、`release/query/src/main/java/hh/query/interfaces/VersionQuery.java`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `release/query/`、`release/web/`、`engineering/checks/V05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `release/compatibility/src/main/java/hh/compatibility/domain/CompatibilityRule.java`、`engineering/acceptance/ui/workbench.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/V05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

在 `platform-release` 内用 React 19 + Ant Design Pro v6 独立构建只读页面。引用已发布的 HH 列表与详情模板，展示接入方、环境、目标版本、构建实际值、在线批次、升级任务、责任人、证据时效和阻塞原因。只读接口另行鉴权。

BC-015 版本中心。聚合根 Artifact、Observation、Upgrade、CompatibilityRule，值对象 Digest、Batch、EvidenceWindow。不变量为声明和观测分离，混合不关单，未知不放行。不进入业务请求。只消费公开 DTO，不在浏览器重新实现聚合或策略。

可用组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-012、CMP-014。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-023 接入清单 /versions，筛选有权应用，选行去详情，缺失声明显式标记。
- PAGE-024 版本详情 /versions/detail，展开混合批次并跳转跟踪，缺失回执标待核实。
- PAGE-025 升级跟踪 /versions/upgrades，筛选升级，灰度不关单，查询身份无写入口。

该上下文的领域行为为 Upgrade.observe(batch, verified) → UpgradeState，CompatibilityRule.evaluate(candidate, clock) → Decision。协作端口为 ObservationReader.byBatch，PolicyStore.validAt。反例要求为过期策略不放行，回退必重开。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以A 单条、B 批量、同旧版 SDK、两批次与可控时间建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `release/web/HHVersionCompare.tsx` 定义入口。app_id, env → Targets、Builds、Receipts。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. release/query 独立校验只读权，三列逐批展开，无写路由和操作。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`app_id, env → Targets、Builds、Receipts`。合成样本为A 单条、B 批量、同旧版 SDK、两批次与可控时间。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-076 | GET /v1/versions | `app_id? env? owner_id? capability? status? # → items:*Target unknown:n` | 版本查询 |
| API-077 | GET /v1/versions/detail | `app_id env → targets:*Target builds:*Build batches:*Receipt confidence` | 版本查询 |
| API-078 | GET /v1/versions/upgrades | `app_id env status? overdue:b? # → items:*Upgrade pending:n` | 版本查询 |

API-076 合成请求 `{}` → `{"items":[{"app_id":"A","env":"test","baseline":"1.0.0","owner_id":"team1","capabilities":["messages.bulk"],"revision_id":"rev1","status":"MIXED"}],"unknown":0,"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-023、PAGE-024、PAGE-025 · 组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-012、CMP-014 · 接口 API-076、API-077、API-078 · 模型 DB-051、DB-052、DB-053、DB-054、DB-056。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

版本中心独立构建，复用 HH 的 Pro 列表与详情模板，并列核对声明、构建和在线批次，跟踪升级。只读接口独立鉴权，无发布、审批、改规则、豁免或回滚操作。

## 10. 异常与边界条件

release/query 独立校验只读权，三列逐批展开，无写路由和操作。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

无环境授权不接触现场。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope V05 release/web/HHVersionCompare.tsx engineering/checks/V05/check.py release/query/src/main/java/hh/query/interfaces/VersionQuery.java
python engineering/verify.py V05
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template V05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof V05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-080-AC01 无需构建平台管理端源码即可生成只读视图。同一应用能对比两个环境，定位旧实例及影响能力。能筛选混合、待核实、逾期和回退状态并查看脱敏依据。
- [ ] AC02 · TEST-080-AC02 无权限或跨范围看不到详情。页面及只读身份均无发布、审批、修改策略、豁免或回滚能力。缺回执不得绘制成功状态。

- [ ] 权限测试、三视口截图和查询响应。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-READONLY、TEST-API-076、TEST-API-077、TEST-API-078、TEST-080-UI23、TEST-080-UI24、TEST-080-UI25。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
