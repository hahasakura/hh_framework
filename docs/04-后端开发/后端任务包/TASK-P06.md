# TASK-P06 实现请求认证与入口隔离

## 1. 任务基本信息

TASK-P06 · 实现请求认证与入口隔离 · BC-002 会话 · P0 · 领域与适配 · 复杂度 高  
REQ-030 / FR-30 · V0.3 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

实现请求认证与入口隔离，交付请求矩阵和拒绝原因。

## 3. 前置条件

P15 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P06`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `dfe4c874d68c6caf79bfabcc2393c239a17a8f1e09f438364b51d2cc9badaad5`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的契约、授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P06 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-30
- docs/03-系统架构/领域驱动设计.md 的 BC-002 行和战术实现
- docs/platform-v3.md §5 的 5.5
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3工程能力增强.md 的 P06 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 P06 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 资源与授权 及 P06 行。

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 契约 专题和 P06 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java`、`engineering/checks/P06/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/gateway/`、`platform/identity/context/`、`foundation/java/security-starter/`、`engineering/checks/P06/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P06/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

建立服务端可信身份与当前租户解析。资源服务独立校验访问令牌类型、签名算法、签发方、受众、有效期、调用方和范围。JWT 使用受信任的 JWKS 并支持密钥轮换。核对产品开通和端授权，内部路径不向外发布。公开接口显式登记。把登录会话与操作上下文分开。每个标签页使用服务端校验的上下文标识和版本，关联租户、成员、应用、客户端及池。不得根据最后一次切换静默选企业。按登记的路由与身份类别分流。入口与服务端统一路径语义，拒绝外部声称的内部身份，保留协议端点独立校验。

BC-002 会话。聚合根 LoginTransaction、SessionFamily、Installation，值对象 PoolSubject、Issuer、SessionGeneration。不变量为事务一次消费，刷新代次互斥，迟到通知只作用旧会话。不签业务角色。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 LoginTransaction.consume(state, issuer, now) → VerifiedLogin，SessionFamily.rotate(generation) → SessionRef。协作端口为 IdentityProvider.exchange，SessionStore.compareAndSet。反例要求为重复消费或签发方不符时零新会话。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java` 定义入口。aud, scope, context_ref → TrustedContext。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 严格校验访问令牌及入口，按标签签发上下文，finally 清线程请求态。伪造租户头不能切换。
5. 按登记的路由与身份类别分流。入口与服务端统一路径语义，拒绝外部声称的内部身份，保留协议端点独立校验。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`aud, scope, context_ref → TrustedContext`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-010 | GET /v1/entries | `app_id? → entries:*Entry` | 会话 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-012 | GET /v1/navigation | `无 → actions:*id menus:*Resource fields:*Field` | 成员 |
| API-079 | GET /v1/operations | `action idem_key → status result_ref?` | 服务 |
| API-086 | GET /v1/results | `action idem_key → status result_ref?` | 成员 |

API-010 合成请求 `{}` → `{"entries":[{"entry_id":"webA","app_id":"A","tenant_id":"T1","member_id":"m1","org_id":"o1","name":"研发组","launch_key":"sample1"}],"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-003、PAGE-008、PAGE-016、PAGE-022、PAGE-026 · 组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-011、CMP-012 · 接口 API-010、API-011、API-012、API-079、API-086 · 模型 DB-003、DB-009、DB-013、DB-014、DB-019。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

资源服务独立校验令牌（类型/算法/签名/JWKS/iss/aud/exp/调用方/scope），标签页上下文，内部路径不公开。

## 10. 异常与边界条件

严格校验访问令牌及入口，按标签签发上下文，finally 清线程请求态。伪造租户头不能切换。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P06 platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java engineering/checks/P06/check.py
python engineering/verify.py P06
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P06
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P06`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-030-AC01 同一账号切换租户后权限缓存隔离。双端会话分别建立，单端授权者无法进入另一端。
- [ ] AC02 · TEST-030-AC02 V3-A05 在隔离身份源演练密钥轮换，新密钥生效，允许窗口内有效旧令牌仍可核验。错误类型、签名、签发方、受众、过期、撤销、不可核验的密钥和范围不足均拒绝。
- [ ] AC03 · TEST-030-AC03 伪造租户头、跨客户端令牌、终端调用内部接口、停用成员均失败。
- [ ] AC04 · TEST-030-AC04 V3-A10 同一会话打开甲乙两个标签页，分别读取同号记录。乙切换企业后，甲原表单只能在甲的有效上下文提交，失效时拒绝并要求刷新。并发请求、异步执行和连接复用均不串租户。
- [ ] AC05 · TEST-030-AC05 终端不能访问内部路径。路径歧义、伪造来源及身份类别混用均失败。跨模块本地调用也要检查可信上下文。
- [ ] V3-A05 用可信测试身份源轮换签名密钥，分别提交有效、过期、错误签发方、错误受众、错误类型和不可验证的令牌 → 应用仅接受授权范围内的有效访问令牌。拒绝 ID Token 访问 API，密钥轮换不误拒过渡期合法请求
- [ ] V3-A10 两页同号资源分别属于甲乙租户，一页切换后另一页提交旧表单，并模拟旧响应迟到 → 原操作仅在原上下文仍有效时生效，否则拒绝。无跨租户写入、旧数据显示或异步串用
- [ ] 请求矩阵和拒绝原因。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-010、TEST-API-011、TEST-API-012、TEST-API-079、TEST-API-086。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 API-086 验证 PAGE-008 同主体原键五态，换租户、换入口、无权均拒绝。

- [ ] EC332 API-086 验五态、终态字段、错主体与过期查证，未知不得换键。

- [ ] EC332-P06-01 API-086 验五态、终态字段、错主体与过期查证，未知不得换键。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
