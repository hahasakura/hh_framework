# TASK-U03 统一后台导航和应用切换

## 1. 任务基本信息

TASK-U03 · 统一后台导航和应用切换 · 前端公共层 · P0 · 前端与交互 · 复杂度 低  
REQ-042 / FR-41 · V0.3 · R1 · 前端负责人 / 模块评审人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

统一后台导航和应用切换，交付组件测试和弹层截图。

## 3. 前置条件

U02、P01、P04 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U03`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `353b52edf05cd286db375d5172084c564e09d18fc537af87ab9552d711f1a1bf`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U03 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-41
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 U03 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 U03 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/web/shell/HHShell.tsx`、`engineering/checks/U03/check.py`、`foundation/web/shell/HHLauncher.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/web/shell/`、`applications/sandbox-web/`、`engineering/checks/U03/`。沙箱只写 src/shell/ 子树，公共路由由 U05 合入。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/web/tokens/tokens.ts`、`platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U03/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

划分公共认证、管理后台和个人安全三个入口，公共认证页不加载管理壳。由 Umi Max 管理路由，在 ProLayout 中呈现侧栏、面包屑、账号区域、应用九宫格与当前入口标识。通过适配器将获授权入口映射到已登记路由，初期使用契约数据。移除模板示例菜单。为七个管理入口独立登记应用、权限与导航，使用共享壳且按入口独立构建。入口从已核实的运行配置与资源清单读取导航，菜单可见性叠加服务端决策。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-004。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-003 应用与租户选择 /switch，键盘选择后只更新当前标签页，外部入口跳至登记地址。

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/web/shell/HHShell.tsx` 定义入口。Entry[] → 选中入口和返回焦点。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 先用 P01 类型和受控回调，不直调未建服务。键盘开关弹层，切换先清旧菜单。
5. 入口从已核实的运行配置与资源清单读取导航，菜单可见性叠加服务端决策。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`Entry[] → 选中入口和返回焦点`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-006 | GET /v1/session | `无 → pool_id user_id expires_at:t csrf` | 会话 |
| API-007 | POST /v1/auth/logout | `intent=LOCAL → status=ENDED` | 会话 |
| API-008 | POST /v1/auth/revoke | `scope=SSO,ALL_DEVICES return_key → receipt_id pending:n` | 会话 |
| API-010 | GET /v1/entries | `app_id? → entries:*Entry` | 会话 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-012 | GET /v1/navigation | `无 → actions:*id menus:*Resource fields:*Field` | 成员 |
| API-086 | GET /v1/results | `action idem_key → status result_ref?` | 成员 |

API-006 合成请求 `{}` → `{"pool_id":"P","user_id":"u1","expires_at":"2027-01-01T00:00:00Z","csrf":"sample1","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-003 · 组件 CMP-001、CMP-003、CMP-004 · 接口 API-006、API-007、API-008、API-010、API-011、API-012、API-086 · 模型 DB-003、DB-009、DB-013、DB-014、DB-018、DB-019、DB-022。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

侧栏、面包屑、账号区、应用九宫格、当前入口标识，按授权显示入口，换租户不保留旧菜单。

## 10. 异常与边界条件

先用 P01 类型和受控回调，不直调未建服务。键盘开关弹层，切换先清旧菜单。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U03 foundation/web/shell/HHShell.tsx engineering/checks/U03/check.py foundation/web/shell/HHLauncher.tsx
python engineering/verify.py U03
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U03
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U03`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-042-AC01 按授权显示不同入口，弹层可用键盘选择和关闭，焦点返回触发按钮。切换入口不串菜单与缓存，未获权入口不可见。
- [ ] AC02 · TEST-042-AC02 无入口时提供可理解状态，禁止使用任意跳转地址，换租户后不保留前一租户菜单。
- [ ] AC03 · TEST-042-AC03 不同应用切换不复用旧菜单，无绑定按钮不能发布，客户端开关不能提升服务端授权。

- [ ] 组件测试和弹层截图。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-042-UI03。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。沙箱只写 src/shell/ 子树，公共路由由 U05 合入。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
