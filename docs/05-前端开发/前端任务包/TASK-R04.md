# TASK-R04 发布 Web 接入包

## 1. 任务基本信息

TASK-R04 · 发布 Web 接入包 · BC-011 能力开放 · P1 · 前端与交互 · 复杂度 中  
REQ-071 / FR-70 · V0.8 · R2 · 集成负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

发布 Web 接入包，交付最小示例、依赖树和浏览器证据。

## 3. 前置条件

R01、U05、U06、S01、S04 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt R04`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `f20abf765923145e94e5a424ced00c26b54874b1ec48b426145cf09d8b2d0450`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/07.md 的 R04 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.7 FR-70
- docs/03-系统架构/领域驱动设计.md 的 BC-011 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.3工程能力增强.md 的 R04 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 R04 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/web/platform-sdk/index.ts`、`engineering/checks/R04/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/web/platform-sdk/`、`engineering/fixtures/web-consumer/`、`engineering/checks/R04/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/open-platform/catalog/src/main/java/hh/catalog/domain/CapabilityVersion.java`、`foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`、`platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java`、`platform/file/src/main/java/hh/file/domain/QuotaAccount.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/R04/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

复用 U06 的同源会话 SDK，整合登录、应用切换、字典、文件、统一错误与权限组件。以 React 19 + Ant Design Pro v6 建立两个最小测试入口，分别连接自己的 BFF，验证独立配置与主题。公共包不依赖管理端私有路由或页面。Web SDK 消费公开运行配置和同源鉴权组件，向客户应用输出显式资源映射。

BC-011 能力开放。聚合根 CapabilityVersion、CallerGrant，值对象 Audience、ScopeSet、ContractVersion。不变量为调用方身份独立，能力及版本显式登记。不导出内部实现。只消费公开 DTO，不在浏览器重新实现聚合或策略。

可用组件 CMP-004、CMP-007、CMP-011。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-026 接入方 A 与 B /demo，各走自身 BFF，切池重建身份，不带管理端私有依赖。

该上下文的领域行为为 CallerGrant.authorize(audience, code, scope) → CallerDecision。协作端口为 CapabilityRegistry.lookup，QuotaPort.tryAcquire。反例要求为服务身份不能代替用户，未知能力默认拒绝。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以A/B、五条合成资源、三角色、断流一次建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/web/platform-sdk/index.ts` 定义入口。两端配置和发布包 → 同源 Web SDK。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 隔离 A/B 构建，验证会话、字典、附件与拒绝反馈，禁止导入后台私有路由。
5. Web SDK 消费公开运行配置和同源鉴权组件，向客户应用输出显式资源映射。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`两端配置和发布包 → 同源 Web SDK`。合成样本为A/B、五条合成资源、三角色、断流一次。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-004 | GET /v1/auth/start | `entry_id pool_id return_key → redirect` | 匿名 |
| API-006 | GET /v1/session | `无 → pool_id user_id expires_at:t csrf` | 会话 |
| API-007 | POST /v1/auth/logout | `intent=LOCAL → status=ENDED` | 会话 |
| API-008 | POST /v1/auth/revoke | `scope=SSO,ALL_DEVICES return_key → receipt_id pending:n` | 会话 |
| API-010 | GET /v1/entries | `app_id? → entries:*Entry` | 会话 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-032 | GET /v1/permissions/me | `无 → actions:*id revision:n` | 成员 |
| API-035 | POST /v1/uploads | `file:bin → object_id expires_at:t version:n` | 文件上传 |
| API-036 | POST /v1/references | `object_id owner_ref purpose action=BIND,UNBIND expected_version:n ref_id? → ref_id version:n` | 文件管理 |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |
| API-038 | GET /v1/dictionary | `app_id kind? codes:s? revision:n? # → items:*Item` | 成员 |

API-004 合成请求 `{"entry_id":"webA","pool_id":"P","return_key":"home"}` → `{"Location":"https://id.example.invalid/P/authorize"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-026 · 组件 CMP-004、CMP-007、CMP-011 · 接口 API-004、API-006、API-007、API-008、API-010、API-011、API-032、API-035、API-036、API-037、API-038 · 模型 DB-009、DB-013、DB-017、DB-018、DB-019、DB-022、DB-025、DB-028、DB-030、DB-031、DB-033。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

两个独立的 React 19 + Ant Design Pro v6 测试入口仅用发布包完成登录、应用切换、字典、文件、错误和权限处理。各自连接同源 BFF，不依赖管理端私有模块。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

隔离 A/B 构建，验证会话、字典、附件与拒绝反馈，禁止导入后台私有路由。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope R04 foundation/web/platform-sdk/index.ts engineering/checks/R04/check.py
python engineering/verify.py R04
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template R04
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof R04`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-071-AC01 在干净目录中用发布包独立构建两个入口，完成登录、切端与受限请求。每个入口只加载一份 React 运行时，无需导入平台后台内部文件。
- [ ] AC02 · TEST-071-AC02 错误入口、撤权、过期会话和加载失败可恢复。发布包不提供读取令牌的接口，不将机密或令牌写入前端存储和静态产物。
- [ ] AC03 · TEST-071-AC03 干净应用复用同一静态包，切换允许配置无重构建。非法来源与未登记动作在接入验证中被拒。

- [ ] 最小示例、依赖树和浏览器证据。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-071-UI26。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
