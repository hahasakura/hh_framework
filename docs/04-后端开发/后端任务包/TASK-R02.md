# TASK-R02 开放网关与调用方授权

## 1. 任务基本信息

TASK-R02 · 开放网关与调用方授权 · BC-011 能力开放 · P1 · 领域与适配 · 复杂度 高  
REQ-069 / FR-68 · V0.8 · R3 · 集成负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

开放网关与调用方授权，交付调用矩阵和审计记录。

## 3. 前置条件

R01、P13 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt R02`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `45523450757eccf1714d3ac9f75b1af4d68c5dbdb2b3873eb786aedb29f1763d`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/07.md 的 R02 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.7 FR-68
- docs/03-系统架构/领域驱动设计.md 的 BC-011 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.3工程能力增强.md 的 R02 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 R02 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/gateway/src/main/java/hh/gateway/domain/CallerGrant.java`、`engineering/checks/R02/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/gateway/`、`platform/open-platform/access/`、`engineering/checks/R02/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/open-platform/catalog/src/main/java/hh/catalog/domain/CapabilityVersion.java`、`platform/identity/session/src/main/java/hh/session/domain/SessionFamily.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/R02/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

为单个只读能力登记独立机密客户端，验证 Client Credentials 的受众、产品范围、限额、撤销和审计。区分无人值守服务与用户委托。对外使用明确允许的路由，内部契约保持隔离。开放入口只发布登记的外部能力，校验调用方、受众、动作和委托边界。

BC-011 能力开放。聚合根 CapabilityVersion、CallerGrant，值对象 Audience、ScopeSet、ContractVersion。不变量为调用方身份独立，能力及版本显式登记。不导出内部实现。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 CallerGrant.authorize(audience, code, scope) → CallerDecision。协作端口为 CapabilityRegistry.lookup，QuotaPort.tryAcquire。反例要求为服务身份不能代替用户，未知能力默认拒绝。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以A/B、五条合成资源、三角色、断流一次建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/gateway/src/main/java/hh/gateway/domain/CallerGrant.java` 定义入口。audience, client_id, scope → 单能力读取。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 机器令牌禁止当人，错误受众、超限、撤销后访问分别拒绝。
5. 开放入口只发布登记的外部能力，校验调用方、受众、动作和委托边界。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`audience, client_id, scope → 单能力读取`。合成样本为A/B、五条合成资源、三角色、断流一次。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-069 | GET /v1/open/capability | `app_id code → capability:Capability` | 机器 |

API-069 合成请求 `{"app_id":"A","code":"item1"}` → `{"capability":{"code":"item1","semver":"1.0.0","status":"ACTIVE","contract_ref":"ref1","dependencies":["sample1"],"app_id":"A","visibility":"INTERNAL"},"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 — · 组件 — · 接口 API-069 · 模型 DB-048、DB-049。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

单只读能力登记独立机密客户端，Client Credentials 的受众/产品范围/限额/撤销/审计，区分服务与用户委托。

## 10. 异常与边界条件

机器令牌禁止当人，错误受众、超限、撤销后访问分别拒绝。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope R02 platform/gateway/src/main/java/hh/gateway/domain/CallerGrant.java engineering/checks/R02/check.py
python engineering/verify.py R02
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template R02
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof R02`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-069-AC01 测试调用方只能在授权产品范围内读取，超过测试配额可识别并按策略恢复。
- [ ] AC02 · TEST-069-AC02 V3-A07 机器调用不触发交互登录或 PKCE，公共客户端不能取得机器授权。代表用户的操作缺少有效委托时拒绝，不能回退到服务身份。
- [ ] AC03 · TEST-069-AC03 未开通产品、撤权、超范围和越过网关直接调用也无法读取数据。
- [ ] AC04 · TEST-069-AC04 内部动作不得从外部入口调用，用户与机器凭证混用、旧撤销版本及伪造转发头均被拒。
- [ ] V3-A07 分别以服务身份、公共客户端和有无有效委托的用户上下文请求受控能力 → Client Credentials 仅对机密客户端开放，机器调用不要求 PKCE。没有有效用户委托时拒绝用户专属动作
- [ ] 调用矩阵和审计记录。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-069。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
