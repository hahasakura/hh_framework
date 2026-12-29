# TASK-P16 区分本端退出、单点退出与全设备撤销

## 1. 任务基本信息

TASK-P16 · 区分本端退出、单点退出与全设备撤销 · BC-002 会话 · P0 · 领域与适配 · 复杂度 高  
REQ-038 / FR-38 · V0.3 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

区分本端退出、单点退出与全设备撤销，交付两浏览器与第二设备的退出矩阵、重试和审计。

## 3. 前置条件

P12、P13 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P16`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `fede343e97abbffa4259058c636a12280bfb6d959aecd8c454abd426f5fea7fc`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P16 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-38
- docs/03-系统架构/领域驱动设计.md 的 BC-002 行和战术实现
- docs/platform-v3.md §5 的 5.2
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/API接口契约.md 的个人安全入口，认证域页面在本卡 themes 范围内实现。

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/session/src/main/java/hh/session/domain/LogoutCoordinator.java`、`engineering/checks/P16/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/session/`、`platform/identity/provider/`、`platform/identity/themes/`、`foundation/java/hh-auth-bff-starter/`、`engineering/checks/P16/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/themes/src/main/java/hh/themes/infrastructure/BrandResolver.java`、`platform/identity/session/src/main/java/hh/session/domain/SessionFamily.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P16/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现仅本端、同一 SSO 关联会话、池内该主体所有设备三种操作。预登记退出回调。关联通知逐端记录已确认、待确认和重试，处理重复与延迟。提供本人会话查询和退出端口供 H11 使用，按可信主体限制访问。

BC-002 会话。聚合根 LoginTransaction、SessionFamily、Installation，值对象 PoolSubject、Issuer、SessionGeneration。不变量为事务一次消费，刷新代次互斥，迟到通知只作用旧会话。不签业务角色。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 原生 Pro/antd 基线或可信认证端原生控件。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

该上下文的领域行为为 LoginTransaction.consume(state, issuer, now) → VerifiedLogin，SessionFamily.rotate(generation) → SessionRef。协作端口为 IdentityProvider.exchange，SessionStore.compareAndSet。反例要求为重复消费或签发方不符时零新会话。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/session/src/main/java/hh/session/domain/LogoutCoordinator.java` 定义入口。scope, sid_hash, generation → 各端状态。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 区分本端、同 SSO、池内全设备，重复通知幂等，延迟通知不能清掉新会话。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`scope, sid_hash, generation → 各端状态`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-008 | POST /v1/auth/revoke | `scope=SSO,ALL_DEVICES return_key → receipt_id pending:n` | 会话 |

API-008 合成请求 `{"scope":"SSO","return_key":"home"}` → `{"receipt_id":"sample1","pending":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-003、PAGE-026 · 组件 CMP-001、CMP-003、CMP-004、CMP-007、CMP-011 · 接口 API-008 · 模型 DB-018、DB-022。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

三种范围，预登记回调，关联通知逐端记录已确认/待确认/重试，迟到通知不清新会话。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

区分本端、同 SSO、池内全设备，重复通知幂等，延迟通知不能清掉新会话。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P16 platform/identity/session/src/main/java/hh/session/domain/LogoutCoordinator.java engineering/checks/P16/check.py
python engineering/verify.py P16
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template P16
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P16`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-038-AC01 V3-A02 本端退出后另一端仍可用。单点退出只清理关联会话，未确认端可追踪。全设备撤销要求独立高权限，另一池同手机号不受影响。
- [ ] AC02 · TEST-038-AC02 个人中心使用的会话端口不能列出或注销其他主体的会话。退出清除对应 BFF 会话、Cookie 和服务端令牌记录，按退出范围撤销关联授权。重建 Pod 后旧会话不得恢复。后台退出通知校验签发方、受众及会话绑定。
- [ ] AC03 · TEST-038-AC03 未登记回调、无效通知和无权撤销均拒绝。旧会话的迟到通知不清除新登录。未确认不得报告全部成功。
- [ ] V3-A02 两端同池登录，分别执行本地退出、单点退出、全设备撤销和非法回调 → 本端退出只影响本端，单点退出跟踪关联会话与未确认端，全设备撤销不越池，非法地址拒绝
- [ ] 两浏览器与第二设备的退出矩阵、重试和审计。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-API-008。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] OI08 POST /oauth2/revoke。认证客户端提交所属令牌，成功或已失效均幂等。客户端错误拒绝，不暴露令牌存活性。独立记录版本、状态差异和脱敏证据。
- [ ] OI09 POST /oauth2/end-session。可信会话、退出确认、防 CSRF、登记回调，关联退出回执。错误回调不跳转，通知逐端验证并去重。独立记录版本、状态差异和脱敏证据。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
