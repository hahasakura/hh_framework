# TASK-U07 实现组织、应用接入与资源目录后台

## 1. 任务基本信息

TASK-U07 · 实现组织、应用接入与资源目录后台 · BC-001 应用登记 · P0 · 前端与交互 · 复杂度 中  
REQ-046 / FR-45 · V0.4 · R3 · 前端负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

实现组织、应用接入与资源目录后台，交付四条管理路径、资源树与接口对照及反例截图。

## 3. 前置条件

U05、U06、P15、P12、P13、P10 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U07`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `6a4745491d1dd0172c6c2155535f3e4bbbb8bf109c80aa0c23a5b0d371bc5c5f`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的契约、授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U07 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-45
- docs/03-系统架构/领域驱动设计.md 的 BC-001 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 U07 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 U07 行。

- docs/plan/v3-acceptance.md 中第 13 节列出的场景。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 资源与授权 及 U07 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 契约 专题和 U07 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/web/directory/DirectoryPage.tsx`、`engineering/checks/U07/check.py`、`platform/identity/web/products/ProductsPage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/web/directory/`、`platform/identity/web/products/`、`engineering/checks/U07/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`、`platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java`、`platform/identity/themes/src/main/java/hh/themes/infrastructure/BrandResolver.java`、`platform/identity/session/src/main/java/hh/session/domain/SessionFamily.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U07/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

在 HH IAM 管理入口 /admin 配置三种登录模式及回退绑定。按两步提交。先接入租户成员、组织树、任职和产品入口维护页面，使用标准表单配置应用与用户池绑定、客户端允许子集、登录及退出回调、主题引用。再对接 P04，以左侧可搜索资源树、右侧详情和已绑定接口展示功能目录。提供清单同步前的变更预览与冲突提示。展示租户初始化、暂停、恢复和注销申请状态、引擎同步差异及重试入口，禁止在前端写入认证引擎或直接清理数据。通过 H02 和 H03 的受控端口接入账号管理及发起重置，不展示密码。展示来源、方法路径变化、受影响授权和阻断原因。确认沿用 API-022 的原预览引用与摘要，变更或冲突必须重新预览。

BC-001 应用登记。聚合根 Application，值对象 EntryId、ClientPolicy、Theme、PoolSet。不变量为客户端池⊆产品池，先读回后开放，撤销先收紧。不维护登录因子。只消费公开 DTO，不在浏览器重新实现聚合或策略。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-005 企业开通 /manage/tenants，失败从原步骤重试，暂停立即失效，归档仅可预检。
- PAGE-006 组织与成员 /manage/directory，新建部门，选成员调岗，读回新旧任职，循环父节点不可保存。
- PAGE-007 应用接入 /manage/apps，登记入口，预览对账，读回一致才放开新增池，禁止回显机密。
- PAGE-008 资源目录 /manage/resources，选产品和节点查看绑定，显式预览再同步，新增权限初始为空。

该上下文的领域行为为 Application.register(entry, clientPolicy) → ApplicationChanged。协作端口为 ApplicationRepository.saveIfVersion，ProviderPort.read/diff。反例要求为回调冲突拒绝，增权待对账，撤销本地先行。只实现本卡涉及的行为，其余端口只读。组织部分另用 BC-003 租户组织契约。接入和任职分别保存，不能跨域共用写事务。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/web/directory/DirectoryPage.tsx` 定义入口。组织、客户端和资源 DTO → 读回差异。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 按两个授权目录分目录页与接入页，产品切换清资源选择，客户端池超集禁止提交。
5. 展示来源、方法路径变化、受影响授权和阻断原因。确认沿用 API-022 的原预览引用与摘要，变更或冲突必须重新预览。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`组织、客户端和资源 DTO → 读回差异`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-013 | GET /v1/tenants | `tenant_id? # → items:*Tenant version:n` | 平台 |
| API-014 | POST /v1/tenants/change | `tenant_id name:s action=CREATE,RETRY,SUSPEND,RESTORE,CLOSE,ARCHIVE expected_version:n → status version:n step` | 平台 |
| API-015 | GET /v1/directory | `org_id? member_id? # → orgs:*Org members:*Member assignments:*Assignment history:*Assignment version:n` | 组织管理 |
| API-016 | POST /v1/directory/org | `org:Org expected_version:n → id version:n` | 组织管理 |
| API-017 | POST /v1/directory/member | `member:Member expected_version:n → id version:n` | 组织管理 |
| API-018 | POST /v1/directory/assign | `assignment:Assignment expected_version:n → id version:n` | 组织管理 |
| API-019 | GET /v1/apps | `app_id? # → items:*App clients:*Client` | 接入管理 |
| API-020 | POST /v1/apps/save | `app:App client:Client enable:b expected_version:n tenant_id → version:n status` | 接入管理 |
| API-021 | GET /v1/resources | `app_id view? # → items:*ResourceView version:n` | 接入管理或授权管理（仅候选） |
| API-022 | POST /v1/resources/sync | `app_id mode=PREVIEW,APPLY entries:*Resource removed:*id expected_version:n preview_ref? manifest_digest? → added:*id removed:*id changed:*id blocked:*id affected_grants:n version:n manifest_digest mode preview_ref? expires_at?` | 接入管理 |
| API-023 | GET /v1/bindings | `app_id client_id env → desired:*id observed:*id version:n checked_at:t?` | 接入管理 |
| API-024 | POST /v1/bindings/sync | `app_id env client_id pools:*id client_pools:*id mode=PREVIEW,APPLY expected_version:n → status version:n diff:*id` | 接入管理 |
| API-025 | POST /v1/themes | `entry_id brand_id layout logo_ref primary:s copy:s expected_version:n app_id → version:n status` | 接入管理 |
| API-080 | GET /v1/tenants/preflight | `tenant_id action=EXPORT,MOVE,CLEAN → plan_ref blockers:*id` | 平台 |
| API-082 | GET /v1/pools | `app_id → items:*Pool` | 接入管理 |
| API-083 | GET /v1/themes | `entry_id → brand_id layout logo_ref primary:s copy:s version:n` | 接入管理 |
| API-085 | POST /v1/service-clients | `app_id client_id audience scopes:*id secret_ref expected_version:n → version:n` | 平台 |

API-013 合成请求 `{}` → `{"items":[{"tenant_id":"T1","name":"研发组","status":"ACTIVE","step":"ACTIVATED","version":1}],"version":1,"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-005、PAGE-006、PAGE-007、PAGE-008 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009 · 接口 API-013、API-014、API-015、API-016、API-017、API-018、API-019、API-020、API-021、API-022、API-023、API-024、API-025、API-080、API-082、API-083、API-085、API-086 · 模型 DB-003、DB-004、DB-006、DB-007、DB-008、DB-009、DB-010、DB-011、DB-012、DB-013、DB-014、DB-015、DB-016、DB-021、DB-058。— 表示本卡没有直接映射，关联不扩大写权限。

API-086 GET /v1/results 按原键查证，使用当前上下文及接入管理权限，关联 DB-003。

## 9. 业务规则

成员/组织树/任职/产品入口维护，池绑定与客户端子集，资源树与已绑定接口，同步预览与冲突提示。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。 Q-27 最后管理员失效先撤权。接替人独立核验，未确认具体人之前保持恢复受限。

## 10. 异常与边界条件

按两个授权目录分目录页与接入页，产品切换清资源选择，客户端池超集禁止提交。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U07 platform/identity/web/directory/DirectoryPage.tsx engineering/checks/U07/check.py platform/identity/web/products/ProductsPage.tsx
python engineering/verify.py U07
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U07
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U07`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-046-AC01 在测试租户完成新增兼职、调岗、产品开通和入口修改，刷新后与接口读回一致。验证账号停用、授权解锁、单次重置及登录模式版本冲突。
- [ ] AC02 · TEST-046-AC02 应用允许 P、Q 两池而客户端只允许 P 时，页面与后端均不得选择 Q，解绑后旧授权不继续生效。
- [ ] AC03 · TEST-046-AC03 切换产品后仅展示该产品的菜单、页面和操作。选择功能节点后，右侧接口数量、方法与路径和资源清单一致。同步新功能不得自动给角色授权。
- [ ] AC04 · TEST-046-AC04 重复回调、组织循环、无管理权和跨租户保存被拒，未保存变更有提示。界面不能关闭 PKCE、改为 plain、启用隐式或密码授权，客户端机密不得回显。
- [ ] AC05 · TEST-046-AC05 V3-G03 逐项验证改路径、换主体、过期、并发确认与丢回执查证。拒绝后无新增授权，成功结果可读回并关联审计。

- [ ] 四条管理路径、资源树与接口对照及反例截图。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-046-UI05、TEST-046-UI06、TEST-046-UI07、TEST-046-UI08。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] V3-G03 主验 · TEST-V3-G03 资源预览后改路径、换操作者、并发提交及丢失回执 → 受篡改或过期计划零写，合法提交仅一次且无新增授权。保留脱敏差异、版本、角色快照和回执。

- [ ] EC331 模拟响应丢失与过期，原键查证并读回，输入变化重新预览，关联树超限不得拆分。

- [ ] EC332 过期重预览、原键查证五态、超限禁止提交，未知不能重复执行。

- [ ] EC332-U07-01 过期重预览、原键查证五态、超限禁止提交，未知不能重复执行。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
