# TASK-M02 消息模板与站内信

## 1. 任务基本信息

TASK-M02 · 消息模板与站内信 · BC-010 消息 · P1 · 领域与适配 · 复杂度 中  
REQ-062 / FR-61 · V0.7 · R2 · 协同负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

消息模板与站内信，交付契约、页面和计数断言。

## 3. 前置条件

M01、U05、U06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt M02`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `5dc53e01a4e8db38a697b85a7e91737688fafc70e28d0552cfed69245b1f880c`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/06.md 的 M02 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.6 FR-61
- docs/03-系统架构/领域驱动设计.md 的 BC-010 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/messaging/src/main/java/hh/messaging/domain/InboxMessage.java`、`engineering/checks/M02/check.py`、`platform/messaging/web/InboxMessagePage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/messaging/`、`engineering/checks/M02/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/events/src/main/java/hh/events/domain/Delivery.java`、`foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/M02/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

建设模板版本、变量校验、接收人解析、投递记录、未读计数、分页和已读接口。提供模板后台与个人收件箱。

BC-010 消息。聚合根 Template、InboxMessage，值对象 Recipient、Cursor。不变量为按事件收件人去重，仅本人可读。不替调用方扩大摘要。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-019 站内模板 /messages/templates，保存新版本，未声明变量阻止发布。
- PAGE-020 我的站内信 /messages/inbox，打开标已读，断线按游标补读，实时关闭后可刷新。

该上下文的领域行为为 InboxMessage.markRead(recipient) → ReadState，Template.render(variables) → Summary。协作端口为 InboxRepository.insertOnce，ReceiverResolver.resolve。反例要求为错误接收人拒绝，重复已读计数不变。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以两级定义 v1/v2、两名审批人、同序号重复事件建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/messaging/src/main/java/hh/messaging/domain/InboxMessage.java` 定义入口。template_id, variables, recipients → unread, cursor。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 去重后分页，缺变量整次拒绝，重复已读未读数不再变。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`template_id, variables, recipients → unread, cursor`。合成样本为两级定义 v1/v2、两名审批人、同序号重复事件。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-056 | GET /v1/templates | `code? # → items:*Template` | 模板管理 |
| API-057 | POST /v1/templates/save | `template:Template expected_version:n → version:n` | 模板管理 |
| API-058 | POST /v1/messages/send | `template_id recipients:*id variables:*Pair event_id → accepted:n` | 服务 |
| API-059 | GET /v1/messages | `after:n? # → items:*Message unread:n cursor:n` | 成员 |
| API-060 | POST /v1/messages/read | `message_id → unread:n` | 成员 |
| API-061 | GET /v1/stream | `after:n? → sse` | 成员 |

API-056 合成请求 `{}` → `{"items":[{"code":"item1","revision":1,"variables":["name"],"body":"你好，{name}","id":"sample1"}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-019、PAGE-020 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-013 · 接口 API-056、API-057、API-058、API-059、API-060、API-061 · 模型 DB-042、DB-043。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

模板版本、变量校验、接收人解析、投递记录、未读计数、分页、已读，模板后台与个人收件箱。

## 10. 异常与边界条件

去重后分页，缺变量整次拒绝，重复已读未读数不再变。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope M02 platform/messaging/src/main/java/hh/messaging/domain/InboxMessage.java engineering/checks/M02/check.py platform/messaging/web/InboxMessagePage.tsx
python engineering/verify.py M02
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template M02
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof M02`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-062-AC01 一个测试事件投递给两个接收人，各自的已读状态互不影响。重复投递无重复消息。
- [ ] AC02 · TEST-062-AC02 缺变量、越权指定接收人、已停用成员和跨租户读取均无未授权投递或内容泄露。

- [ ] 契约、页面和计数断言。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-API-056、TEST-API-057、TEST-API-058、TEST-API-059、TEST-API-060、TEST-062-UI19、TEST-062-UI20。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
