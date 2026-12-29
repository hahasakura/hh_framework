# TASK-U06 登录 SDK 与页面授权

## 1. 任务基本信息

TASK-U06 · 登录 SDK 与页面授权 · BC-002 会话 · P0 · 前端与交互 · 复杂度 中  
REQ-045 / FR-44 · V0.3 · R3 · 前端负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

登录 SDK 与页面授权，交付浏览器时序和授权组件测试。

## 3. 前置条件

P06、P08、U03 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U06`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `f06574aa493117d3a42320c3fd3563b80bf038cc0b81fe1caa4ffb3bf5d15918`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U06 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-44
- docs/03-系统架构/领域驱动设计.md 的 BC-002 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 U06 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 U06 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/web/auth-sdk/session.ts`、`engineering/checks/U06/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/web/auth-sdk/`、`foundation/web/permissions/`、`engineering/checks/U06/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java`、`foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java`、`foundation/web/shell/HHShell.tsx`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U06/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

Web SDK 只发起登录、查询同源 BFF 会话、提交带 CSRF 保护的退出和租户切换请求。回调换码和令牌续期归 BFF。用服务端会话摘要和授权结果驱动 Umi 路由可见性、菜单、记录级动作和字段展示，服务端独立鉴权。按标签页隔离操作上下文，切换时只重置当前页的旧请求和缓存，忽略迟到响应。登录 SDK 仅使用已核实的同源 BFF 路径，运行配置切换时检查应用及会话上下文。

BC-002 会话。聚合根 LoginTransaction、SessionFamily、Installation，值对象 PoolSubject、Issuer、SessionGeneration。不变量为事务一次消费，刷新代次互斥，迟到通知只作用旧会话。不签业务角色。只消费公开 DTO，不在浏览器重新实现聚合或策略。

可用组件 CMP-001、CMP-004。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

该上下文的领域行为为 LoginTransaction.consume(state, issuer, now) → VerifiedLogin，SessionFamily.rotate(generation) → SessionRef。协作端口为 IdentityProvider.exchange，SessionStore.compareAndSet。反例要求为重复消费或签发方不符时零新会话。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/web/auth-sdk/session.ts` 定义入口。同源 Cookie 和 context_ref → 菜单及动作视图。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 每标签维护请求序号。过期丢弃迟到结果，CSRF 错误清敏感值。扩展退出按 P16 能力启用。
5. 登录 SDK 仅使用已核实的同源 BFF 路径，运行配置切换时检查应用及会话上下文。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`同源 Cookie 和 context_ref → 菜单及动作视图`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-004 | GET /v1/auth/start | `entry_id pool_id return_key → redirect` | 匿名 |
| API-006 | GET /v1/session | `无 → pool_id user_id expires_at:t csrf` | 会话 |
| API-007 | POST /v1/auth/logout | `intent=LOCAL → status=ENDED` | 会话 |
| API-008 | POST /v1/auth/revoke | `scope=SSO,ALL_DEVICES return_key → receipt_id pending:n` | 会话 |
| API-010 | GET /v1/entries | `app_id? → entries:*Entry` | 会话 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-012 | GET /v1/navigation | `无 → actions:*id menus:*Resource fields:*Field` | 成员 |
| API-032 | GET /v1/permissions/me | `无 → actions:*id revision:n` | 成员 |

API-004 合成请求 `{"entry_id":"webA","pool_id":"P","return_key":"home"}` → `{"Location":"https://id.example.invalid/P/authorize"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-003、PAGE-010、PAGE-026 · 组件 CMP-001、CMP-003、CMP-004、CMP-007、CMP-011 · 接口 API-004、API-006、API-007、API-008、API-010、API-011、API-012、API-032 · 模型 DB-009、DB-013、DB-014、DB-017、DB-018、DB-019、DB-022、DB-025、DB-028。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

登录/会话查询/CSRF 退出/切租户，菜单、记录动作、字段策略，标签页上下文隔离与迟到响应忽略。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

每标签维护请求序号。过期丢弃迟到结果，CSRF 错误清敏感值。扩展退出按 P16 能力启用。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U06 foundation/web/auth-sdk/session.ts engineering/checks/U06/check.py
python engineering/verify.py U06
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U06
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U06`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-045-AC01 切换租户清空过期状态，页面和按钮跟随服务器结果。记录级拒绝有反馈，不出现重定向循环。
- [ ] AC02 · TEST-045-AC02 V3-A04 验证会话 Cookie 不对脚本开放且不跨主机共享，浏览器不持有 OAuth 令牌。合法写入成功，来源不符或缺 CSRF 校验值的写入被拒。
- [ ] AC03 · TEST-045-AC03 应用会话过期、失去权限或接口拒绝时清理旧敏感字段，不在前端刷新令牌或重复提交写操作。
- [ ] AC04 · TEST-045-AC04 复跑 V3-A10，过期表单明确提示刷新，绝不自动换租户重提。
- [ ] AC05 · TEST-045-AC05 切换入口或配置版本不复用旧上下文。外域、协议相对地址和无效版本均不能触发认证跳转。
- [ ] V3-A04 从浏览器检查登录跳转、Cookie、前端存储、会话查询、正常写入、非法来源和缺失 CSRF 校验值的写入 → BFF 独占令牌，应用会话 Cookie 为 Secure、HttpOnly、仅本主机。合法写成功，非法写无副作用
- [ ] V3-A10 两页同号资源分别属于甲乙租户，一页切换后另一页提交旧表单，并模拟旧响应迟到 → 原操作仅在原上下文仍有效时生效，否则拒绝。无跨租户写入、旧数据显示或异步串用
- [ ] 浏览器时序和授权组件测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-STALE。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
