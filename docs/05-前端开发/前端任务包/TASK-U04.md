# TASK-U04 实现表单与标准操作区

## 1. 任务基本信息

TASK-U04 · 实现表单与标准操作区 · 前端公共层 · P0 · 前端与交互 · 复杂度 低  
REQ-043 / FR-42 · V0.4 · R1 · 前端负责人 / 模块评审人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

实现表单与标准操作区，交付组件状态矩阵和交互测试。

## 3. 前置条件

U02 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U04`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `433b1c3dd2cba9a10f35c4d8bac51b1a80a1e7d0400c617b9ee16b80cc1e05ee`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U04 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-42
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/web/components/HHForm.tsx`、`engineering/checks/U04/check.py`、`foundation/web/components/HHStatus.tsx`、`foundation/web/components/HHConfirmDiff.tsx`、`foundation/web/components/HHUpload.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/web/components/`、`applications/sandbox-web/`、`engineering/checks/U04/`。沙箱只写 src/forms/ 子树，公共路由由 U05 合入。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/web/tokens/tokens.ts`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U04/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

优先复用 ProForm 和 Ant Design 6 基础控件，用 React 组件和自定义 Hook 封装共用行为。统一字段、字典选择、必填原因确认框、提交状态、危险操作、上传状态和只读展示。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-003、CMP-005、CMP-008、CMP-011。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/web/components/HHForm.tsx` 定义入口。FieldDef[] + initial → Values 或逐字段错误。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 原因校验、取消零写、忙锁和上传中断独立测试，重复点击只产生一个意图。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`FieldDef[] + initial → Values 或逐字段错误`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。

按本卡验收条件传入显式标识和版本，不猜运行目标。结果至少映射到 `{"task":"U04","checks":{"AC01":{"command":"实际命令","tests":0,"exit_code":null,"status":"not_run"}}}`，此片段只说明未验证初始值，完整字段以 template 命令为准。

页面 PAGE-006、PAGE-009、PAGE-015 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-010、CMP-011 · 接口 — · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

字段、字典选择、必填原因确认、提交状态、危险操作、上传状态、只读展示，错误定位与防连点。

## 10. 异常与边界条件

原因校验、取消零写、忙锁和上传中断独立测试，重复点击只产生一个意图。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U04 foundation/web/components/HHForm.tsx engineering/checks/U04/check.py foundation/web/components/HHStatus.tsx foundation/web/components/HHConfirmDiff.tsx foundation/web/components/HHUpload.tsx
python engineering/verify.py U04
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U04
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U04`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-043-AC01 输入错误定位字段，提交中防连点，取消不发送请求，失败保留合法输入。
- [ ] AC02 · TEST-043-AC02 未授权控件不触发请求。字段缺失、上传中断与版本冲突均有反馈且可恢复。

- [ ] 组件状态矩阵和交互测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。沙箱只写 src/forms/ 子树，公共路由由 U05 合入。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
