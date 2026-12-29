# TASK-U11 验收统一工作台

## 1. 任务基本信息

TASK-U11 · 验收统一工作台 · 前端公共层 · P0 · 集成验收 · 复杂度 中  
REQ-050 / FR-49 · V0.4 · R1 · 前端负责人 / 模块评审人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

验收统一工作台，交付端到端录像或截图、审查结果与问题清单。

## 3. 前置条件

U07、U08、U10、P14、P16、S05 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U11`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `f2e349f1b371fb545eac566c393999c443e9fd85b6f65a5d4c99a25233e39f67`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U11 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-49
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/plan/v3-acceptance.md 中第 13 节列出的场景。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/ui/workbench.py`、`engineering/checks/U11/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/ui/`、`docs/design/`、`engineering/checks/U11/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/web/directory/DirectoryPage.tsx`、`platform/identity/web/roles/HHGrantMatrix.tsx`、`engineering/visual/scenarios/matrix.json`、`engineering/acceptance/platform/identity_e2e.py`、`platform/identity/session/src/main/java/hh/session/domain/LogoutCoordinator.java`、`platform/audit/src/main/java/hh/audit/domain/RetentionPolicy.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U11/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

验证公共认证、个人中心和管理后台的路由隔离及后端鉴权。在隔离环境按真实入口进入后台，从创建成员到授予角色、切换端和撤权。核对导航、授权和视觉回归。在工作台通过 S05 真实审计页追溯首次管理员激活、授权与撤权，跨标签页回归 V3-A10。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-010。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/ui/workbench.py` 定义入口。真实授权旅程 → 三视口和审计证据。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 从成员创建到撤权后再开旧页，界面与接口均拒绝并按请求号读回。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`真实授权旅程 → 三视口和审计证据`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-017 | POST /v1/directory/member | `member:Member expected_version:n → id version:n` | 组织管理 |
| API-028 | POST /v1/grants | `role_id mode=PREVIEW,APPLY changes:*Grant expected_version:n reason:s preview_ref? → added:*id removed:*id blocked:*id version:n unchanged:*id preview_ref?` | 授权管理 |
| API-034 | GET /v1/audit | `app_id? action? object_id? request_id? from:t? to:t? # actor_id? → items:*Audit` | 审计 |

API-017 合成请求 `{"member":{"id":"sample1","pool_id":"P","user_id":"u1","display_name":"测试成员","status":"ACTIVE","version":1,"group_ids":["g1"]},"expected_version":1}` → `{"id":"sample1","version":2,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-003、PAGE-006、PAGE-009、PAGE-012 · 组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-010 · 接口 API-017、API-028、API-034 · 模型 DB-009、DB-023、DB-024、DB-025、DB-029。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

创建成员→授予角色→切换端→撤权→审计追溯，三视口与旧标签页回归。Q-26 冲突整批零写，剔除受阻对象重新预览。

## 10. 异常与边界条件

从成员创建到撤权后再开旧页，界面与接口均拒绝并按请求号读回。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U11 engineering/acceptance/ui/workbench.py engineering/checks/U11/check.py
python engineering/verify.py U11
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U11
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U11`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-050-AC01 普通成员可访问本人安全中心，无管理授权时管理页与管理 API 均拒绝。三种视口通过关键路径。真实应用切换与双端主题正确，撤权后 UI 刷新和服务端拒绝一致。
- [ ] AC02 · TEST-050-AC02 缺少基准审查、授权反例或存在未说明视觉差异时不得放行。
- [ ] V3-A10 两页同号资源分别属于甲乙租户，一页切换后另一页提交旧表单，并模拟旧响应迟到 → 原操作仅在原上下文仍有效时生效，否则拒绝。无跨租户写入、旧数据显示或异步串用
- [ ] 端到端录像或截图、审查结果与问题清单。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] V3-G02 复验 · TEST-V3-G02 同一前端制品部署到两个隔离配置，再注入外域和未知键 → 静态摘要相同，配置版本可追溯，拒绝非法配置且未发登录请求。保留制品摘要、配置摘要和网络记录。

- [ ] V3-G03 复验 · TEST-V3-G03 资源预览后改路径、换操作者、并发提交及丢失回执 → 受篡改或过期计划零写，合法提交仅一次且无新增授权。保留脱敏差异、版本、角色快照和回执。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
