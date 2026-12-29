# TASK-V07 验收版本中心首期四项能力

## 1. 任务基本信息

TASK-V07 · 验收版本中心首期四项能力 · 版本验收 · P2 · 集成验收 · 复杂度 高  
REQ-086 / FR-81 · V0.9 · R2 · 版本中心负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

验收版本中心首期四项能力，交付真实回执、双端演练与故障恢复报告。

## 3. 前置条件

V05、V06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt V07`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `a9ddb091f337a31449e11f7ce11d1b954980f389de0781aec820185be30e8f78`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按证据节绑定 D03 最终发行锁。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/08.md 的 V07 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.8 FR-81
- docs/platform-v3.md §7 状态与发布判断
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/plan/v3-acceptance.md 中第 13 节列出的场景。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/version-center/version_e2e.py`、`engineering/checks/V07/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/version-center/`、`docs/releases/version-center/`、`engineering/checks/V07/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `release/web/HHVersionCompare.tsx`、`release/rehearsals/compatibility.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/V07/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

在本地 K8s 对两个独立测试接入方贯通版本登记、兼容检查、升级跟踪与只读页面。模拟 A 正常使用，B 先混合再全量，验证观察、回退和重新升级。使用宿主内真实版本治理模块在隔离环境复核 R07 故障替身的结论，记录中断、已授权请求继续、失效策略暂停发布与恢复后补扫的证据。实测唯一运行镜像、八模块装配、发行锁、模块故障和宿主多副本恢复。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-012、CMP-014。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以A 单条、B 批量、同旧版 SDK、两批次与可控时间建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/version-center/version_e2e.py` 定义入口。双接入方与真实版本治理模块 → 治理离线证据。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 混合、全量、回退、再升级，停服务后旧访问继续，失效策略阻断发布。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`双接入方与真实版本治理模块 → 治理离线证据`。合成样本为A 单条、B 批量、同旧版 SDK、两批次与可控时间。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-070 | POST /v1/registry | `kind name semver digest source owner_id → artifact_id version:n` | 发布集成 |
| API-071 | POST /v1/declarations | `app_id env revision_id owner_id baseline capabilities:*id → id version:n` | 发布集成 |
| API-072 | POST /v1/builds | `app_id revision_id digest resolved:*Pair evidence_ref → id version:n` | 发布集成 |
| API-073 | POST /v1/receipts | `receipt:Receipt → id status` | 发布集成 |
| API-074 | POST /v1/upgrades/reconcile | `release_id app_id env target → upgrade_id status` | 发布集成 |
| API-075 | POST /v1/compatibility | `app_id env candidate rule_ver:n → decision reason:s evidence_ref` | 发布集成 |
| API-076 | GET /v1/versions | `app_id? env? owner_id? capability? status? # → items:*Target unknown:n` | 版本查询 |
| API-077 | GET /v1/versions/detail | `app_id env → targets:*Target builds:*Build batches:*Receipt confidence` | 版本查询 |
| API-078 | GET /v1/versions/upgrades | `app_id env status? overdue:b? # → items:*Upgrade pending:n` | 版本查询 |

API-070 合成请求 `{"kind":"SDK","name":"message-sdk","semver":"1.0.0","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","source":"documents","owner_id":"team1"}` → `{"artifact_id":"sample1","version":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-023、PAGE-024、PAGE-025 · 组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-012、CMP-014 · 接口 API-070、API-071、API-072、API-073、API-074、API-075、API-076、API-077、API-078 · 模型 DB-050、DB-051、DB-052、DB-053、DB-054、DB-055、DB-056。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

两接入方贯通登记/兼容/跟踪/只读页，混合→全量→回退→再升级，真实治理离线与恢复补扫。

## 10. 异常与边界条件

混合、全量、回退、再升级，停服务后旧访问继续，失效策略阻断发布。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

无环境授权不接触现场。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope V07 engineering/acceptance/version-center/version_e2e.py engineering/checks/V07/check.py
python engineering/verify.py V07
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template V07
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof V07`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-086-AC01 V3-D01 至 D03 全部重跑，界面、接口、实际批次和任务状态一致。版本治理模块不可用时既有授权请求仍工作。V3-E06 单一镜像中八个模块按清单装配，模拟治理模块不可用时不阻断有效访问，无有效策略时停发。
- [ ] AC02 · TEST-086-AC02 成功构建、部分升级、过期回执、回退或只关闭高风险能力都不算完成。没有可验证策略时不得继续常规发布。
- [ ] V3-D01 丢弃、重复、倒序发送发布通知，再触发周期和发布前核对 → 同一发布、应用、环境和目标只有一个有效任务，最新策略不倒退
- [ ] V3-D02 在同版本不同能力下制造混合批次、到期例外和合规修复 → 部分升级保留灰度状态，例外过期后拦截受影响候选包，其他合规包与修复仍可正常评估
- [ ] V3-D03 新客户端仍在使用新契约时尝试降级提供方 → 阻止不兼容降级，列出调用方、关闭新特性或向前修复路径
- [ ] 真实回执、双端演练与故障恢复报告。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] V3-E06 按跨模块验收清单独立复核本版真实制品及回执。

- [ ] V3-G08 复验 · TEST-V3-G08 候选实例就绪但业务失败，另测空样本、告警和观测中断 → 证据不全暂停扩批，失败不放行，恢复后重新观察完整窗口。保留基线、窗口、样本数、判定和版本回执。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
