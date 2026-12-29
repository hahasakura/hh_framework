# TASK-P01 定义产品与身份契约

## 1. 任务基本信息

TASK-P01 · 定义产品与身份契约 · BC-002 会话 · P0 · 领域与适配 · 复杂度 高  
REQ-024 / FR-24 · V0.2 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

定义产品与身份契约，交付接口契约与映射测试。

## 3. 前置条件

F04、F06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P01`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `f507391fc4c24aa8401474b449182774e1c1deef302c4e4f95b45ab467c28b08`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P01 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-24
- docs/03-系统架构/领域驱动设计.md 的 BC-002 行和战术实现
- docs/platform-v3.md §5 的 5.1–5.3
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java`、`engineering/checks/P01/check.py`、`platform/identity/contracts/identity.openapi.json`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/contracts/`、`foundation/java/security-api/`、`engineering/checks/P01/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java`、`engineering/schemas/hh-module.schema.json`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P01/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按架构第 5 节定义自研签发端发现文档、端点、池内主体、签名密钥引用、令牌与撤销契约，定义应用、入口、用户池绑定、池内账号、外部身份、成员与租户开通关系。区分公共客户端、BFF 机密客户端、机器身份与用户委托。登记授权类型、回调、受众、范围及会话策略，交付可信上下文、错误码和双端样本。交付 HH IAM 应用登记与自研签发模块的字段归属表，确定IAM 配置端口的 create、read、diff、disable、reconcile 语义及失败分类。池映射要记录 issuer、稳定外部标识与信任策略，租户不自动建池。交付认证协议表、账号管理命令、登录模式及认证审计事件版本，表迁移归各 H 实现卡。

BC-002 会话。聚合根 LoginTransaction、SessionFamily、Installation，值对象 PoolSubject、Issuer、SessionGeneration。不变量为事务一次消费，刷新代次互斥，迟到通知只作用旧会话。不签业务角色。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 LoginTransaction.consume(state, issuer, now) → VerifiedLogin，SessionFamily.rotate(generation) → SessionRef。协作端口为 IdentityProvider.exchange，SessionStore.compareAndSet。反例要求为重复消费或签发方不符时零新会话。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java` 定义入口。issuer + sub → PoolSubject，entry + env → ClientPolicy。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 声明 ProviderPort 五动作与有类型错误，拒绝邮箱合并和公共客户端密钥。只发布值类型。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`issuer + sub → PoolSubject，entry + env → ClientPolicy`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-004 | GET /v1/auth/start | `entry_id pool_id return_key → redirect` | 匿名 |
| API-005 | GET /v1/auth/callback | `state iss:u code? error? → redirect` | 协议 |
| API-011 | POST /v1/contexts | `entry_id tenant_id member_id org_id → context_ref expires_at:t revision:n app_id` | 会话 |
| API-020 | POST /v1/apps/save | `app:App client:Client enable:b expected_version:n tenant_id → version:n status` | 接入管理 |
| API-024 | POST /v1/bindings/sync | `app_id env client_id pools:*id client_pools:*id mode=PREVIEW,APPLY expected_version:n → status version:n diff:*id` | 接入管理 |

API-004 合成请求 `{"entry_id":"webA","pool_id":"P","return_key":"home"}` → `{"Location":"https://id.example.invalid/P/authorize"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-002、PAGE-007 · 组件 CMP-001、CMP-002、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008 · 接口 API-004、API-005、API-011、API-020、API-024 · 模型 DB-004、DB-005、DB-011、DB-012、DB-013、DB-015、DB-017、DB-018、DB-019、DB-058。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

应用/入口/用户池绑定/池内账号/外部身份/成员/开通关系，授权类型、回调、受众、范围、会话策略。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

声明 ProviderPort 五动作与有类型错误，拒绝邮箱合并和公共客户端密钥。只发布值类型。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P01 platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java engineering/checks/P01/check.py platform/identity/contracts/identity.openapi.json
python engineering/verify.py P01
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P01
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P01`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-024-AC01 一个产品允许两个客户端，同一账号能切换两个租户并得到不同成员标识，服务身份不能作为用户。按双池逐端点核对认证、失败语义与全部协议样例。
- [ ] AC02 · TEST-024-AC02 公共客户端不能配置密钥或使用客户端凭据授权。禁止隐式和密码授权，授权码客户端不能关闭 PKCE 或选择 plain。Web 登录和退出回调逐环境精确登记。
- [ ] AC03 · TEST-024-AC03 相同邮箱不同身份不自动合并。入口、回调重复或错误归属被拒。

- [ ] 接口契约与映射测试。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
