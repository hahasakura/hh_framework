# TASK-P04 登记产品、入口和资源目录

## 1. 任务基本信息

TASK-P04 · 登记产品、入口和资源目录 · BC-001 应用登记 · P0 · 领域与适配 · 复杂度 中  
REQ-027 / FR-27 · V0.2 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

登记产品、入口和资源目录，交付同步前后目录和授予差异。

## 3. 前置条件

P03、F07、H01、F12 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P04`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `d818a5a04e66fc3852d945b9a6b48b123f2f060553c4822719724dcfe7a98941`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的契约、授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P04 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-27
- docs/03-系统架构/领域驱动设计.md 的 BC-001 行和战术实现
- docs/platform-v3.md §5 的 5.3
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 P04 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 P04 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 资源与授权 及 P04 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 契约 专题和 P04 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java`、`engineering/checks/P04/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/catalog/`、`engineering/cli/resource-sync/`、`engineering/checks/P04/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/directory/src/main/java/hh/directory/domain/Membership.java`、`engineering/cli/main.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P04/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现产品开通、入口与客户端映射、菜单页面功能及方法路径绑定。同步支持预览、幂等更新、读回及删除影响报告。登记 DEFAULT、THEME、CUSTOM 模式与可信入口，维护客户端期望版本和允许的身份源，提供幂等登记及认证引擎同步端口。发生配置分歧时禁止自动放宽回调、认证因子或授权范围。维护登记入口与登录模式的可信绑定，主题包由 P12 发布，未验证入口保持关闭。实现 API-022 的规范化资源差异、预览引用与清单摘要绑定，幂等回执和目录版本在本域原子提交。

BC-001 应用登记。聚合根 Application，值对象 EntryId、ClientPolicy、Theme、PoolSet。不变量为客户端池⊆产品池，先读回后开放，撤销先收紧。不维护登录因子。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 Application.register(entry, clientPolicy) → ApplicationChanged。协作端口为 ApplicationRepository.saveIfVersion，ProviderPort.read/diff。反例要求为回调冲突拒绝，增权待对账，撤销本地先行。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java` 定义入口。app_id=A, env=test, entry_id=webA → catalog_version。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 先解析方法路径映射再预览，显式删除才处理缺项，重复同步不增授权。
5. 实现 API-022 的规范化资源差异、预览引用与清单摘要绑定，幂等回执和目录版本在本域原子提交。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`app_id=A, env=test, entry_id=webA → catalog_version`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-019 | GET /v1/apps | `app_id? # → items:*App clients:*Client` | 接入管理 |
| API-020 | POST /v1/apps/save | `app:App client:Client enable:b expected_version:n tenant_id → version:n status` | 接入管理 |
| API-021 | GET /v1/resources | `app_id view? # → items:*ResourceView version:n` | 接入管理或授权管理（仅候选） |
| API-022 | POST /v1/resources/sync | `app_id mode=PREVIEW,APPLY entries:*Resource removed:*id expected_version:n preview_ref? manifest_digest? → added:*id removed:*id changed:*id blocked:*id affected_grants:n version:n manifest_digest mode preview_ref? expires_at?` | 接入管理 |

API-019 合成请求 `{}` → `{"items":[{"app_id":"A","name":"研发组","owner_id":"team1","enabled":true,"version":1}],"clients":[{"entry_id":"webA","client_id":"c1","env":"test","kind":"BFF","app_id":"A","callbacks":["https://a.example.invalid/callbacks"],"logout_uris":["https://a.example.invalid/logout_uris"],"audience":"hh-api","scopes":["openid"],"pool_ids":["P"],"grants":["authorization_code"]}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-007、PAGE-008 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009 · 接口 API-019、API-020、API-021、API-022 · 模型 DB-011、DB-012、DB-013、DB-014、DB-058。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

产品开通、入口与客户端映射、菜单/页面/功能与方法路径绑定，预览/幂等/读回/删除影响。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

先解析方法路径映射再预览，显式删除才处理缺项，重复同步不增授权。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P04 platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java engineering/checks/P04/check.py
python engineering/verify.py P04
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P04
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P04`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-027-AC01 双端产品清单导入两次无新增。新增功能后既有角色权限保持原样。三种模式和可信地址版本可读回，拒绝未登记外域。
- [ ] AC02 · TEST-027-AC02 未知功能、失配的 HTTP 方法、未绑定接口及隐式删除被阻止。
- [ ] AC03 · TEST-027-AC03 PREVIEW 零业务写。APPLY 缺绑定返回 400，换主体、改内容、过期或旧版本拒绝，显式删除有影响时整批阻止。并发不同意图仅一次成功，同键同参重放返回原回执。

- [ ] 同步前后目录和授予差异。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-INPUT、TEST-API-019、TEST-API-020、TEST-API-021、TEST-API-022。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 交付退出意图和影响端口契约。关闭后中断再恢复无重复，超限 101 项零写，预览缺引用或到期拒绝。

- [ ] EC332 验候选树、时钟偏差、到期瞬间、延迟取消与重复恢复，陈旧意图零写。

- [ ] EC332-P04-01 验候选树、时钟偏差、到期瞬间、延迟取消与重复恢复，陈旧意图零写。
- [ ] EC332-P04-02 API-021 首次授权可取当前代次，跨租户和非功能资源不可见。
- [ ] EC332-P04-03 关闭再恢复后代次递增，旧绑定无效。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
