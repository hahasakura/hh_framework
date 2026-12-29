# TASK-P12 发布受控登录主题

## 1. 任务基本信息

TASK-P12 · 发布受控登录主题 · BC-001 应用登记 · P0 · 领域与适配 · 复杂度 中  
REQ-036 / FR-36 · V0.2 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

发布受控登录主题，交付双端首屏、回退截图与策略测试。

## 3. 前置条件

P02、P04、U02、P15 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P12`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `7bbd84c9ffb7ad7983ad72eb8ca14709568e4715a342f2a0f64e184fc45c2aa0`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P12 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-36
- docs/03-系统架构/领域驱动设计.md 的 BC-001 行和战术实现
- docs/platform-v3.md §5 的 5.3
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/themes/src/main/java/hh/themes/infrastructure/BrandResolver.java`、`engineering/checks/P12/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/themes/`、`engineering/cli/themes/`、`engineering/checks/P12/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/provider/src/main/java/hh/provider/infrastructure/OidcAdapter.java`、`platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java`、`foundation/web/tokens/tokens.ts`、`platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P12/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按 ADR-09 验证 IAM 默认页、应用维护的受控主题与自定义入口经同源 BFF 跳转。让应用提供布局标识、文案、标志和配色，认证中心渲染公共表单。支持租户入口、入口、应用和默认主题分级选择。登录、注册、找回、验证、退出确认和退出结果使用一致品牌，应用入口不收集凭证。V0.2 使用真实 HH IAM 自研签发端和两个独立测试入口演示托管主题与同池免重复认证。未开放的管理权限保持关闭。按 API-025/083 管理不可覆盖的主题版本和回退，绑定必须通过 P04 已核验入口。

BC-001 应用登记。聚合根 Application，值对象 EntryId、ClientPolicy、Theme、PoolSet。不变量为客户端池⊆产品池，先读回后开放，撤销先收紧。不维护登录因子。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 原生 Pro/antd 基线或可信认证端原生控件。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-002 品牌登录 /login，A 仅 P，B 可挑 P 或 Q，认证后清除地址中授权码，失败回入口。

该上下文的领域行为为 Application.register(entry, clientPolicy) → ApplicationChanged。协作端口为 ApplicationRepository.saveIfVersion，ProviderPort.read/diff。反例要求为回调冲突拒绝，增权待对账，撤销本地先行。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/themes/src/main/java/hh/themes/infrastructure/BrandResolver.java` 定义入口。租户入口、入口、产品、默认 → 品牌布局。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 按层级首次有效命中，登录注册找回验证退出均托管。注入非法脚本拒绝并保持上版。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`租户入口、入口、产品、默认 → 品牌布局`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-004 | GET /v1/auth/start | `entry_id pool_id return_key → redirect` | 匿名 |
| API-005 | GET /v1/auth/callback | `state iss:u code? error? → redirect` | 协议 |
| API-025 | POST /v1/themes | `entry_id brand_id layout logo_ref primary:s copy:s expected_version:n app_id → version:n status` | 接入管理 |
| API-083 | GET /v1/themes | `entry_id → brand_id layout logo_ref primary:s copy:s version:n` | 接入管理 |

API-004 合成请求 `{"entry_id":"webA","pool_id":"P","return_key":"home"}` → `{"Location":"https://id.example.invalid/P/authorize"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-002、PAGE-007 · 组件 CMP-001、CMP-002、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008 · 接口 API-004、API-005、API-025、API-083 · 模型 DB-016、DB-017、DB-018。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

布局标识、文案、标志、配色，租户入口/入口/应用/默认分级，主题不降低认证要求。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

按层级首次有效命中，登录注册找回验证退出均托管。注入非法脚本拒绝并保持上版。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P12 platform/identity/themes/src/main/java/hh/themes/infrastructure/BrandResolver.java engineering/checks/P12/check.py
python engineering/verify.py P12
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template P12
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P12`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-036-AC01 验证 DEFAULT、THEME、CUSTOM 三种入口，应用侧不接触凭据。两个新浏览器首次访问各自出现正确品牌。主题资源缺失回到安全默认样式，表单和验证仍可用。验证版本冲突、旧版本回退、错误入口及主题失效时安全降级。
- [ ] AC02 · TEST-036-AC02 不可信租户选择、外部脚本和未经批准的模板被拒。主题不得降低认证要求。

- [ ] 双端首屏、回退截图与策略测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-API-025、TEST-API-083、TEST-036-UI02。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
