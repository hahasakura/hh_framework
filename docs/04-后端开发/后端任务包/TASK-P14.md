# TASK-P14 验收身份与公共服务

## 1. 任务基本信息

TASK-P14 · 验收身份与公共服务 · 身份验收 · P0 · 集成验收 · 复杂度 高  
REQ-039 / FR-39 · V0.3 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

验收身份与公共服务，交付用例汇总、脱敏追踪与运行版本。

## 3. 前置条件

P08、P09、P11、P16、U06、K10、H12 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P14`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `231f6337b4b0ef78ea42c99aedaf8dfed934f2b83f26f0cf048cb4dea26f53f4`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P14 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-39
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 P14 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 P14 行。

- docs/plan/v3-acceptance.md 中第 13 节列出的场景。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 资源与授权 及 P14 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 P14 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/platform/identity_e2e.py`、`engineering/checks/P14/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/platform/`、`platform/identity/fixtures/`、`engineering/checks/P14/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java`、`platform/identity/diagnostics/src/main/java/hh/diagnostics/infrastructure/EpochReader.java`、`platform/file/src/main/java/hh/file/domain/FileObject.java`、`platform/identity/session/src/main/java/hh/session/domain/LogoutCoordinator.java`、`foundation/web/auth-sdk/session.ts`、`engineering/acceptance/k8s/smoke.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P14/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

在本地 K8s 以虚构双租户、双用户池与两个独立 BFF 测试端运行真实认证、浏览器与资源服务回归。核对目录同步、文件引用、授权、撤销和审计链。逐项复跑 V3-A01 至 V3-A06。复跑 V3-A08 至 A11、B05、B06、D04 和 D05。用真实引导完成首次登录、授权、撤销、升级再启动，核对一次性权限清退。复验敏感写操作及拒绝路径的审计、重试和脱敏结果。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-002。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/platform/identity_e2e.py` 定义入口。P/Q、T1/T2、A/B → 身份和撤权证据。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 真实浏览器完成激活、切换、撤权、旧链接及再启动。确认引导资格不可再次消费。
5. 复验敏感写操作及拒绝路径的审计、重试和脱敏结果。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`P/Q、T1/T2、A/B → 身份和撤权证据`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-004 | GET /v1/auth/start | `entry_id pool_id return_key → redirect` | 匿名 |
| API-005 | GET /v1/auth/callback | `state iss:u code? error? → redirect` | 协议 |
| API-006 | GET /v1/session | `无 → pool_id user_id expires_at:t csrf` | 会话 |
| API-007 | POST /v1/auth/logout | `intent=LOCAL → status=ENDED` | 会话 |
| API-008 | POST /v1/auth/revoke | `scope=SSO,ALL_DEVICES return_key → receipt_id pending:n` | 会话 |
| API-009 | POST /v1/activation | `installation_id challenge_ref mfa_ref → status=BOUND version:n` | 引导 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-028 | POST /v1/grants | `role_id mode=PREVIEW,APPLY changes:*Grant expected_version:n reason:s preview_ref? → added:*id removed:*id blocked:*id version:n unchanged:*id preview_ref?` | 授权管理 |
| API-034 | GET /v1/audit | `app_id? action? object_id? request_id? from:t? to:t? # actor_id? → items:*Audit` | 审计 |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |

API-004 合成请求 `{"entry_id":"webA","pool_id":"P","return_key":"home"}` → `{"Location":"https://id.example.invalid/P/authorize"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-002、PAGE-004 · 组件 CMP-002、CMP-003、CMP-005 · 接口 API-004、API-005、API-006、API-007、API-008、API-009、API-011、API-028、API-034、API-037 · 模型 DB-017、DB-018、DB-019、DB-020、DB-022、DB-023、DB-024、DB-025、DB-029、DB-030、DB-031。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

真实双租户/双池/双 BFF 回归，复跑 A01–A06、A08–A11、B05、B06、D04、D05，真实引导激活与清退。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。 Q-26 冲突整批零写，剔除受阻对象重新预览。

## 10. 异常与边界条件

真实浏览器完成激活、切换、撤权、旧链接及再启动。确认引导资格不可再次消费。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P14 engineering/acceptance/platform/identity_e2e.py engineering/checks/P14/check.py
python engineering/verify.py P14
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template P14
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P14`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-039-AC01 两端登录、当前租户切换、本人数据、授权下载、拒绝诊断全部通过。记录运行版本和请求标识。
- [ ] AC02 · TEST-039-AC02 停用成员后旧页面和直接 API 都被拒。不得用模拟登录或管理员凭据代替普通用户验收。
- [ ] AC03 · TEST-039-AC03 V3-G05 比较提交前后事件、回滚与重投次数，认证正文及唯一合成标记不得出现于日志、指标和追踪。
- [ ] V3-A01 A 绑定 P，B 绑定 P 与 Q，两池创建同手机号测试账号 → 共享 P 时可复用认证，切到 Q 后不继承 P 的成员、角色、缓存和文件访问权
- [ ] V3-A02 两端同池登录，分别执行本地退出、单点退出、全设备撤销和非法回调 → 本端退出只影响本端，单点退出跟踪关联会话与未确认端，全设备撤销不越池，非法地址拒绝
- [ ] V3-A03 成功登录一次，再分别验证缺挑战、plain、错误或缺少 verifier、重复授权码、错误 state、nonce 和未登记回调 → 只有符合授权码与 PKCE S256 约束的完整事务可以建立新会话。每个反例在对应步骤被拒
- [ ] V3-A04 从浏览器检查登录跳转、Cookie、前端存储、会话查询、正常写入、非法来源和缺失 CSRF 校验值的写入 → BFF 独占令牌，应用会话 Cookie 为 Secure、HttpOnly、仅本主机。合法写成功，非法写无副作用
- [ ] V3-A05 用可信测试身份源轮换签名密钥，分别提交有效、过期、错误签发方、错误受众、错误类型和不可验证的令牌 → 应用仅接受授权范围内的有效访问令牌。拒绝 ID Token 访问 API，密钥轮换不误拒过渡期合法请求
- [ ] V3-A06 让同一会话从两个 BFF 副本并发续期，随后验证旧刷新令牌重用与会话撤销 → 并发合并为一次有效刷新。确认重用后相应令牌族及会话失效，其他会话不受影响
- [ ] V3-A08 IAM 内部签发模块写入成功但回执丢失，再模拟配置漂移和第二签发方的响应 → 按稳定标识读回再重试，不重复注册。未核实配置不开放，签发方不符在换码前拒绝
- [ ] V3-A09 租户开通中断重试，随后暂停、到期、恢复并申请注销 → 无重复组织和初始授权。暂停阻止访问与新作业，恢复重验资格，归档租户旧会话不恢复
- [ ] V3-A10 两页同号资源分别属于甲乙租户，一页切换后另一页提交旧表单，并模拟旧响应迟到 → 原操作仅在原上下文仍有效时生效，否则拒绝。无跨租户写入、旧数据显示或异步串用
- [ ] V3-A11 保留旧缓存并延迟通知，撤权后立即访问第二副本，随后阻断权威版本查询 → 首个新请求即拒绝。无法核实版本时，受限读、写、下载均无旧授权放行
- [ ] V3-B05 审计接收端离线时提交与回滚各一次，恢复后重复投递 → 已提交事实可追溯且只入库一次，回滚无成功事实，失败尝试另记
- [ ] V3-B06 同一对象绑定两个独立引用，撤销其中之一并访问旧地址 → 禁止通过失权引用访问，合法引用不受影响，清理不误删
- [ ] V3-D04 迁移后和启动后分别中断，重复安装与并发恢复 → 独占推进、按现场状态续跑。计划漂移需重算，升级不进入初装路径
- [ ] V3-D05 两次并发激活，随后尝试过期凭据、重放和升级重启 → 仅一个受验证的首位管理员激活。已撤销的临时权限不再有效，升级不覆盖管理员配置
- [ ] 用例汇总、脱敏追踪与运行版本。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] V3-E01 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-E02 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-E03 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-E04 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-E05 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-G04 复验 · TEST-V3-G04 经正式入口及内部适配器分别验证用户与机器身份、受众和动作范围 → 只允许登记的调用组合，外部无内部路由，拒绝事件可定位。保留路由表、身份矩阵、拒绝原因和审计记录。

- [ ] V3-G05 主验 · TEST-V3-G05 写事务回滚、成功后重复投递及敏感值注入 → 回滚无成功事实，重投只有一次效果，日志、指标和追踪无敏感值。保留事件计数和敏感值扫描结果。

- [ ] EC331 真实并发验证授权与删除、停用、影响端口失联和重启，确认无失效资源访问及重复写。

- [ ] EC332 两租户同时取消退出和再次退出，旧授权零复活，重放零副作用。

- [ ] EC332-P14-01 两租户同时取消退出和再次退出，旧授权零复活，重放零副作用。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
