# TASK-P15 实现应用与用户池的多对多绑定

## 1. 任务基本信息

TASK-P15 · 实现应用与用户池的多对多绑定 · BC-001 应用登记 · P0 · 领域与适配 · 复杂度 高  
REQ-029 / FR-29 · V0.2 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

实现应用与用户池的多对多绑定，交付真实认证记录、关联表和跨池反例。

## 3. 前置条件

P02、P04、K09、K10 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P15`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `680d46855d5035ab8449bacaeb3dda28a30a3d202ddf530840a4c0aa9c60583c`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P15 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-29
- docs/03-系统架构/领域驱动设计.md 的 BC-001 行和战术实现
- docs/platform-v3.md §5 的 5.3
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/系统架构设计.md 的 HH IAM 平台边界与交付、登录页面职责与验收

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java`、`engineering/checks/P15/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/pools/`、`platform/identity/catalog/`、`platform/identity/provider/`、`platform/identity/fixtures/`、`engineering/checks/P15/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/provider/src/main/java/hh/provider/infrastructure/OidcAdapter.java`、`platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java`、`engineering/cli/deploy/apply.py`、`engineering/acceptance/k8s/smoke.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P15/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

建立应用池绑定及客户端允许子集。测试应用 A 绑定池 P，B 绑定 P、Q。将池内账号与外部身份映射分开，可信绑定后再加载成员、租户和入口，禁止按联系方式自动归并。实现IAM 内部签发模块适配器、期望值与现场读回对账，续接 K09 建立默认池和平台自身客户端。由 HH IAM 内部配置端口核对池、issuer、密钥引用与生效版本。同步完成前入口保持关闭，撤销本地授权立即生效并追踪签发模块确认。

BC-001 应用登记。聚合根 Application，值对象 EntryId、ClientPolicy、Theme、PoolSet。不变量为客户端池⊆产品池，先读回后开放，撤销先收紧。不维护登录因子。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 Application.register(entry, clientPolicy) → ApplicationChanged。协作端口为 ApplicationRepository.saveIfVersion，ProviderPort.read/diff。反例要求为回调冲突拒绝，增权待对账，撤销本地先行。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java` 定义入口。A={P}, B={P,Q}, client={P} → desired 与 observed。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 先算子集再同步，读回不一致禁止增权，解绑先本地拒绝。用 P/Q 同手机号验证隔离。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`A={P}, B={P,Q}, client={P} → desired 与 observed`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-023 | GET /v1/bindings | `app_id client_id env → desired:*id observed:*id version:n checked_at:t?` | 接入管理 |
| API-024 | POST /v1/bindings/sync | `app_id env client_id pools:*id client_pools:*id mode=PREVIEW,APPLY expected_version:n → status version:n diff:*id` | 接入管理 |
| API-082 | GET /v1/pools | `app_id → items:*Pool` | 接入管理 |

API-023 合成请求 `{"app_id":"A","client_id":"c1","env":"test"}` → `{"desired":["P"],"observed":["P"],"version":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-007 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008 · 接口 API-023、API-024、API-082 · 模型 DB-004、DB-015。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

应用允许池集合与客户端子集，池内账号与外部身份分离，期望值与现场对账，撤销本地即时生效。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。

## 10. 异常与边界条件

先算子集再同步，读回不一致禁止增权，解绑先本地拒绝。用 P/Q 同手机号验证隔离。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P15 platform/identity/pools/src/main/java/hh/pools/domain/PoolBinding.java engineering/checks/P15/check.py
python engineering/verify.py P15
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P15
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P15`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-029-AC01 V3-A01 两池同手机号产生两个独立主体。A 与 B 共池可按策略复用认证，B 选 Q 时不继承 P 的成员、会话和数据范围。
- [ ] AC02 · TEST-029-AC02 A 指定 Q、猜测其他成员标识、已禁用绑定和陈旧缓存均拒绝。撤销某条绑定不误删其他绑定的账号。
- [ ] AC03 · TEST-029-AC03 V3-A08 模拟 IAM 内部配置提交成功但回执丢失、外部配置漂移和失联，重试无重复客户端或宽松配置。回调签发方不符时终止，旧账号不被按手机号合并。
- [ ] V3-A01 A 绑定 P，B 绑定 P 与 Q，两池创建同手机号测试账号 → 共享 P 时可复用认证，切到 Q 后不继承 P 的成员、角色、缓存和文件访问权
- [ ] V3-A08 IAM 内部签发模块写入成功但回执丢失，再模拟配置漂移和第二签发方的响应 → 按稳定标识读回再重试，不重复注册。未核实配置不开放，签发方不符在换码前拒绝
- [ ] 真实认证记录、关联表和跨池反例。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-Q03、TEST-API-023、TEST-API-024、TEST-API-082。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
