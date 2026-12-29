# TASK-M07 验收消息与审批复用

## 1. 任务基本信息

TASK-M07 · 验收消息与审批复用 · 协同验收 · P1 · 集成验收 · 复杂度 中  
REQ-067 / FR-66 · V0.7 · R1 · 协同负责人 / 模块评审人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

验收消息与审批复用，交付独立运行及组合运行报告。

## 3. 前置条件

M03、M06、S10 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt M07`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `01fa107889371a1ee6fc0c97bc589f0e5d7cba23200a6b8a22bc20e2e6c9a0a4`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/06.md 的 M07 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.6 FR-66
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/acceptance/collaboration/collaboration.py`、`engineering/checks/M07/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/acceptance/collaboration/`、`docs/catalog/`、`engineering/checks/M07/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/realtime/src/main/java/hh/realtime/infrastructure/NoticeStream.java`、`platform/approval/web/ApprovalPage.tsx`、`engineering/acceptance/services/services.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/M07/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

通过测试调用方发起两级审批。验证通知、换版、撤权、恢复、终态事件和审计。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-012、CMP-013。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 

## 7. 详细执行步骤

1. 先以两级定义 v1/v2、两名审批人、同序号重复事件建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/acceptance/collaboration/collaboration.py` 定义入口。两级定义、两个版本 → 终态和通知回执。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 一级完成后换版撤权再恢复，被拒阶段零推进，最终仅一次结论。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`两级定义、两个版本 → 终态和通知回执`。合成样本为两级定义 v1/v2、两名审批人、同序号重复事件。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-059 | GET /v1/messages | `after:n? # → items:*Message unread:n cursor:n` | 成员 |
| API-060 | POST /v1/messages/read | `message_id → unread:n` | 成员 |
| API-063 | POST /v1/definitions/change | `definition:Definition action=DRAFT,PUBLISH,DISABLE expected_version:n → version:n status` | 流程管理 |
| API-064 | POST /v1/approvals/start | `definition_id object_ref business_key → instance_id version:n` | 申请 |
| API-065 | GET /v1/approvals | `view=TODO,MINE # → items:*Approval total_pending:n` | 成员 |
| API-066 | GET /v1/approvals/history | `instance_id → steps:*History actions:*id version:n` | 参与者 |
| API-067 | POST /v1/approvals/act | `instance_id step:n action=APPROVE,REJECT,WITHDRAW reason:s expected_version:n → status step:n version:n` | 参与者 |

API-059 合成请求 `{}` → `{"items":[{"id":"sample1","summary":"有一项新待办","seq":1,"read":false}],"unread":1,"cursor":1,"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-020、PAGE-022 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-012、CMP-013 · 接口 API-059、API-060、API-063、API-064、API-065、API-066、API-067 · 模型 DB-043、DB-044、DB-045、DB-046、DB-047。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

两级审批，通知/换版/撤权/恢复/终态/审计，停用审批后站内信仍可独立工作。Q-28 无人可办停原节点，不自动通过。改派或终止权另定，默认无该动作。

## 10. 异常与边界条件

一级完成后换版撤权再恢复，被拒阶段零推进，最终仅一次结论。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope M07 engineering/acceptance/collaboration/collaboration.py engineering/checks/M07/check.py
python engineering/verify.py M07
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template M07
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof M07`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-067-AC01 K8s 重新调度后，历史、未读数量和待办正确。不同调用方同名对象互不串读。
- [ ] AC02 · TEST-067-AC02 停用审批模块后站内信仍可单独工作，禁止依赖行业表、状态或业务枚举。

- [ ] 独立运行及组合运行报告。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
