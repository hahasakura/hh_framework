# TASK-R05 验证跨模块授权一致性

## 1. 任务基本信息

TASK-R05 · 验证跨模块授权一致性 · 开放验收 · P1 · 工程准备与交付 · 复杂度 高  
REQ-072 / FR-71 · V0.8 · R3 · 集成负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

验证跨模块授权一致性，交付八组期望值与真实服务结果。

## 3. 前置条件

R03、R04 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt R05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `d78c23c2ad9a695c207ac3119c0ebd40e77609813f445a6071ade4b9a222985c`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/07.md 的 R05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.7 FR-71
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/access/matrix.py`、`engineering/checks/R05/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/access/`、`engineering/checks/R05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/java/platform-sdk/src/main/java/hh/platformsdk/api/PlatformClient.java`、`foundation/web/platform-sdk/index.ts`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/R05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

准备本人、同部门、下级、其他部门、其他租户五条通用资源。三角色分别为本人读写且电话明文、部门树读和脱敏导出、本租户脱敏只读。穷举八组组合。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 先以A/B、五条合成资源、三角色、断流一次建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/access/matrix.py` 定义入口。三角色 × 五记录 → 八组判定快照。
3. 在受控副本先走只读解析和差异核对，条件齐备再执行卡内动作。禁止验证入口隐式发布。
4. 逐组查列表、详情、计数、字段、导出和附件，任一跨租户泄漏失败。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`三角色 × 五记录 → 八组判定快照`。合成样本为A/B、五条合成资源、三角色、断流一次。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-029 | POST /v1/decisions | `context_ref resource_id action object_ref → allowed:b decision_id revision:n scopes:*Scope reason:s` | 服务 |
| API-030 | POST /v1/field-policies | `decision_id object_ref usage=READ,WRITE,SORT,FILTER,EXPORT → visible:*id masked:*id rejected:*id revision:n` | 服务 |
| API-037 | GET /v1/downloads | `ref_id purpose → binary` | 文件下载 |

API-029 合成请求 `{"context_ref":"sample1","resource_id":"docList","action":"document.read","object_ref":"doc1"}` → `{"allowed":true,"decision_id":"sample1","revision":1,"scopes":[{"policy_id":"pol1","action_id":"document.read","scope":"SELF","org_ids":[]}],"reason":"命中本人范围","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-026 · 组件 CMP-004、CMP-007、CMP-011 · 接口 API-029、API-030、API-037 · 模型 DB-025、DB-026、DB-027、DB-030、DB-031。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

五条通用资源、三角色、八种组合逐一验证，列表/详情/计数/文件一致，调岗撤权后不增可见范围。Q-29 服务端判断含开始不含结束，界面标明时区。

## 10. 异常与边界条件

逐组查列表、详情、计数、字段、导出和附件，任一跨租户泄漏失败。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope R05 engineering/acceptance/access/matrix.py engineering/checks/R05/check.py
python engineering/verify.py R05
python docs/plan/plan.py check
python docs/plan/plan.py template R05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof R05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-072-AC01 三角色全开时可读 4、可写 1、可导出 3，查看明文仅 1，导出全部脱敏。零角色无权。列表、详情、计数和文件一致。
- [ ] AC02 · TEST-072-AC02 跨入口、跨租户和调岗撤权后，旧缓存、异步任务和直链均不能增加可见范围。

- [ ] 八组期望值与真实服务结果。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
