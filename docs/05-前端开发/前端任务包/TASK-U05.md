# TASK-U05 提供列表与详情模板

## 1. 任务基本信息

TASK-U05 · 提供列表与详情模板 · 前端公共层 · P0 · 前端与交互 · 复杂度 中  
REQ-044 / FR-43 · V0.4 · R2 · 前端负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

提供列表与详情模板，交付示例、类型反例及页面状态截图。

## 3. 前置条件

U03、U04 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `73c8393b048620e380c905a591b5918b3639a6eb98450e8afbf5322560ea4db2`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-43
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/web/templates/HHList.tsx`、`engineering/checks/U05/check.py`、`foundation/web/templates/HHDetail.tsx`、`foundation/web/templates/HHTreePane.tsx`、`foundation/web/templates/HHHistory.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/web/templates/`、`foundation/web/schema/`、`applications/sandbox-web/`、`engineering/checks/U05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/web/shell/HHShell.tsx`、`foundation/web/components/HHForm.tsx`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

基于 ProTable、ProDescriptions 和 U04 表单封装 HH 模板，用类型化配置生成查询、重置、分页、列表、详情、状态栏和操作区。复杂业务按标识引用已注册的 React 组件，不执行配置内脚本。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-012。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/web/templates/HHList.tsx` 定义入口。Query, rows, total → onQuery/onOpen。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 复用同一 schema 渲染表单和详情，未注册扩展拒绝，新筛选重置 page。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`Query, rows, total → onQuery/onOpen`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。

按本卡验收条件传入显式标识和版本，不猜运行目标。结果至少映射到 `{"task":"U05","checks":{"AC01":{"command":"实际命令","tests":0,"exit_code":null,"status":"not_run"}}}`，此片段只说明未验证初始值，完整字段以 template 命令为准。

页面 PAGE-006、PAGE-008、PAGE-012、PAGE-024 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-012、CMP-014 · 接口 — · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

基于 ProComponents 封装 HH 列表与详情。类型化配置支持查询、重置、分页及操作区，扩展仅引用已注册组件，区分空、无权和失败。

## 10. 异常与边界条件

复用同一 schema 渲染表单和详情，未注册扩展拒绝，新筛选重置 page。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U05 foundation/web/templates/HHList.tsx engineering/checks/U05/check.py foundation/web/templates/HHDetail.tsx foundation/web/templates/HHTreePane.tsx foundation/web/templates/HHHistory.tsx
python engineering/verify.py U05
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-044-AC01 同一份字段定义用于列表和表单，两个示例均无需业务 CSS。切换查询后正确回到第一页。
- [ ] AC02 · TEST-044-AC02 未注册组件、非法操作标识、错误字段类型应被检查器拒绝。空、无权、失败三种状态明确分开。

- [ ] 示例、类型反例及页面状态截图。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-EMPTY。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
