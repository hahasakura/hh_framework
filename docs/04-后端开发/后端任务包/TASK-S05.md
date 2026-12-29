# TASK-S05 审计中心与留存策略

## 1. 任务基本信息

TASK-S05 · 审计中心与留存策略 · BC-012 审计 · P1 · 领域与适配 · 复杂度 中  
REQ-055 / FR-54 · V0.4 · R3 · 公共服务负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

审计中心与留存策略，交付审计查询、保留边界与脱敏结果。

## 3. 前置条件

P10、P08、U05、U06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `1ae4748d65b83571f21db14ea5e894e90d0b7633b50bef7f2ae55b1bf6982841`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-54
- docs/03-系统架构/领域驱动设计.md 的 BC-012 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/audit/src/main/java/hh/audit/domain/RetentionPolicy.java`、`engineering/checks/S05/check.py`、`platform/audit/web/AuditPage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/audit/`、`engineering/checks/S05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`foundation/java/field-policy/src/main/java/hh/fieldpolicy/domain/FieldPolicy.java`、`foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

提供按租户、产品、动作、时间和请求号检索的审计页。实现敏感字段屏蔽、留存配置及只读清理预览，业务调用方不得修改已记录事件。

BC-012 审计。聚合根 AuditFact、RetentionPolicy，值对象 RedactedDiff、RequestId。不变量为按事件追加，冻结与未审批数据仅预览。不回写源域。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-008。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-012 审计中心 /audit，按请求号回查，展开展示变动，预览留存零删除，受权调整策略。

该上下文的领域行为为 AuditFact.capture(redactedEvent) → AuditFact，RetentionPolicy.preview(asOf) → Preview。协作端口为 AuditRepository.appendOnce，FreezeReader.isFrozen。反例要求为重投无额外记录，预览零删除。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/audit/src/main/java/hh/audit/domain/RetentionPolicy.java` 定义入口。时间段、请求号、冻结标记 → 脱敏列表和预览计数。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 服务端脱敏再返回，冻结记录不纳入可清数量，未定保留期禁止清理。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`时间段、请求号、冻结标记 → 脱敏列表和预览计数`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-034 | GET /v1/audit | `app_id? action? object_id? request_id? from:t? to:t? # actor_id? → items:*Audit` | 审计 |
| API-044 | GET /v1/retention/preview | `before:t → count:n frozen:n version:n days:n` | 审计 |
| API-045 | POST /v1/retention | `days:n freeze:b expected_version:n → version:n` | 审计管理 |

API-034 合成请求 `{}` → `{"items":[{"request_id":"req-1","actor_id":"u1","object_id":"file1","action":"sample1","outcome":"SUCCESS","occurred_at":"2027-01-01T00:00:00Z","diff":"sample1","app_id":"A"}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-012 · 组件 CMP-001、CMP-003、CMP-006、CMP-007、CMP-008 · 接口 API-034、API-044、API-045 · 模型 DB-029、DB-057。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

按租户/产品/动作/时间/请求号检索，敏感字段屏蔽，留存可配且清理只读预览，禁止业务调用方更改历史。

## 10. 异常与边界条件

服务端脱敏再返回，冻结记录不纳入可清数量，未定保留期禁止清理。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S05 platform/audit/src/main/java/hh/audit/domain/RetentionPolicy.java engineering/checks/S05/check.py platform/audit/web/AuditPage.tsx
python engineering/verify.py S05
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template S05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-055-AC01 从一次授权变更定位操作者、资源、结果和请求标识，预览按时区边界准确命中合成样本。
- [ ] AC02 · TEST-055-AC02 越权读取、篡改历史、审计导出泄漏敏感字段均不允许，预览不删除真实数据。

- [ ] 审计查询、保留边界与脱敏结果。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-API-044、TEST-API-045、TEST-055-UI12。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
