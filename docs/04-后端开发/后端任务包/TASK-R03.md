# TASK-R03 发布 Java 接入包

## 1. 任务基本信息

TASK-R03 · 发布 Java 接入包 · BC-011 能力开放 · P1 · 领域与适配 · 复杂度 中  
REQ-070 / FR-69 · V0.8 · R2 · 集成负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

发布 Java 接入包，交付依赖清单、示例与失败路径。

## 3. 前置条件

R02、S01、S03、S04、S06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt R03`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `01eadae391585b52e2cb3a02684e7d70d3373f3bf573a1f437957a9ced85d8e7`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/07.md 的 R03 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.7 FR-69
- docs/03-系统架构/领域驱动设计.md 的 BC-011 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/java/platform-sdk/src/main/java/hh/platformsdk/api/PlatformClient.java`、`engineering/checks/R03/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/java/platform-sdk/`、`build/java/sdk-publication/`、`engineering/fixtures/java-consumer/`、`engineering/checks/R03/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/gateway/src/main/java/hh/gateway/domain/CallerGrant.java`、`platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java`、`platform/numbering/src/main/java/hh/numbering/domain/NumberSequence.java`、`platform/file/src/main/java/hh/file/domain/QuotaAccount.java`、`platform/jobs/src/main/java/hh/jobs/domain/Job.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/R03/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

将 P02 已验证的 hh-auth-bff-starter 发布为独立可引用制品，提供用户授权码登录与机器调用的独立配置样例。提供类型化身份、授权、字典、编号、文件、任务与审计调用接口，明确超时、错误码、幂等和上下文传播边界。Starter 只消费独立验证后的固定制品。此卡仅维护发布清单与消费示例，需要更改认证实现时转交 R3 复核。

BC-011 能力开放。聚合根 CapabilityVersion、CallerGrant，值对象 Audience、ScopeSet、ContractVersion。不变量为调用方身份独立，能力及版本显式登记。不导出内部实现。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 CallerGrant.authorize(audience, code, scope) → CallerDecision。协作端口为 CapabilityRegistry.lookup，QuotaPort.tryAcquire。反例要求为服务身份不能代替用户，未知能力默认拒绝。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以A/B、五条合成资源、三角色、断流一次建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/java/platform-sdk/src/main/java/hh/platformsdk/api/PlatformClient.java` 定义入口。公开制品坐标和配置 → Java 客户端。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 在空消费工程验证固定 Starter 和独立机器配置，缺制品阻断，禁改认证。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`公开制品坐标和配置 → Java 客户端`。合成样本为A/B、五条合成资源、三角色、断流一次。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-029 | POST /v1/decisions | `context_ref resource_id action object_ref → allowed:b decision_id revision:n scopes:*Scope reason:s` | 服务 |
| API-030 | POST /v1/field-policies | `decision_id object_ref usage=READ,WRITE,SORT,FILTER,EXPORT → visible:*id masked:*id rejected:*id revision:n` | 服务 |
| API-034 | GET /v1/audit | `app_id? action? object_id? request_id? from:t? to:t? # actor_id? → items:*Audit` | 审计 |
| API-035 | POST /v1/uploads | `file:bin → object_id expires_at:t version:n` | 文件上传 |
| API-036 | POST /v1/references | `object_id owner_ref purpose action=BIND,UNBIND expected_version:n ref_id? → ref_id version:n` | 文件管理 |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |
| API-038 | GET /v1/dictionary | `app_id kind? codes:s? revision:n? # → items:*Item` | 成员 |
| API-042 | POST /v1/numbers | `app_id rule_id → number period` | 服务 |
| API-046 | POST /v1/jobs | `handler payload_ref business_key → job_id status` | 服务 |
| API-047 | GET /v1/jobs | `job_id? # → items:*Job` | 任务读取 |
| API-079 | GET /v1/operations | `action idem_key → status result_ref?` | 服务 |

API-029 合成请求 `{"context_ref":"sample1","resource_id":"docList","action":"document.read","object_ref":"doc1"}` → `{"allowed":true,"decision_id":"sample1","revision":1,"scopes":[{"policy_id":"pol1","action_id":"document.read","scope":"SELF","org_ids":[]}],"reason":"命中本人范围","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 — · 组件 — · 接口 API-029、API-030、API-034、API-035、API-036、API-037、API-038、API-042、API-046、API-047、API-079 · 模型 DB-003、DB-025、DB-026、DB-027、DB-029、DB-030、DB-031、DB-033、DB-035、DB-036、DB-037。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

发布 Starter 为独立制品，类型化身份/授权/字典/编号/文件/任务/审计接口，超时/错误码/幂等/上下文边界。

## 10. 异常与边界条件

在空消费工程验证固定 Starter 和独立机器配置，缺制品阻断，禁改认证。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope R03 foundation/java/platform-sdk/src/main/java/hh/platformsdk/api/PlatformClient.java engineering/checks/R03/check.py
python engineering/verify.py R03
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template R03
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof R03`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-070-AC01 干净临时项目仅依赖发布包，完成一条受限查询和一次重复文件确认，结果与直接 API 一致。
- [ ] AC02 · TEST-070-AC02 只用发布包接入 BFF，复验 PKCE S256、CSRF、防重复刷新与注销，不复制平台登录代码。机密配置仅由服务端环境提供。
- [ ] AC03 · TEST-070-AC03 没有传入可信用户上下文时不以高权机器身份兜底。禁止传递未验证的客户端身份头。

- [ ] 依赖清单、示例与失败路径。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
