# TASK-S01 租户级数据字典

## 1. 任务基本信息

TASK-S01 · 租户级数据字典 · BC-005 字典配置 · P1 · 领域与适配 · 复杂度 低  
REQ-051 / FR-50 · V0.5 · R2 · 公共服务负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

租户级数据字典，交付管理页、批量响应与缓存断言。

## 3. 前置条件

P07、P10、U05、U06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt S01`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `9fc9f07edac62386cbf2658ecbf1659a64a3035cfee0746cc9eff8abd4eb0706`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/05.md 的 S01 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.5 FR-50
- docs/03-系统架构/领域驱动设计.md 的 BC-005 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java`、`engineering/checks/S01/check.py`、`platform/dictionary/web/DictionaryPage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/dictionary/`、`engineering/checks/S01/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/policy/src/main/java/hh/policy/domain/DecisionService.java`、`platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`、`foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/S01/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现字典类型、条目、排序、启停、历史标签及批量查询。提供字典管理界面和应用只读接口，按租户及产品隔离缓存。

BC-005 字典配置。聚合根 Dictionary、SettingHistory，值对象 ItemCode、Layer、Revision。不变量为历史只追加，按产品覆盖优先取值。不存秘密。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

可用组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-011。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-013 数据字典 /data/dictionaries，切产品查询，编辑排序和启停，历史仍可取旧标签。

该上下文的领域行为为 Dictionary.revise(item, version) → Revision，SettingHistory.restore(revision) → NewRevision。协作端口为 ConfigurationReader.resolve(app, tenant, key)。反例要求为旧标签仍能解析，类型错不改生效值。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以T1/T2、成员 m1、旧版本 v1、撤权后的 v2建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java` 定义入口。kind, code, revision → 当前与历史标签。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 缓存按租户产品版本区分，禁用后新选择不可用，旧记录标签仍在。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`kind, code, revision → 当前与历史标签`。合成样本为T1/T2、成员 m1、旧版本 v1、撤权后的 v2。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-038 | GET /v1/dictionary | `app_id kind? codes:s? revision:n? # → items:*Item` | 成员 |
| API-039 | POST /v1/dictionary/save | `item:Item expected_version:n action=UPSERT,DISABLE → version:n` | 字典管理 |

API-038 合成请求 `{"app_id":"A"}` → `{"items":[{"app_id":"A","kind":"status","code":"item1","label":"已启用","ordinal":1,"enabled":true,"revision":1}],"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-013、PAGE-026 · 组件 CMP-001、CMP-003、CMP-004、CMP-005、CMP-006、CMP-007、CMP-011 · 接口 API-038、API-039 · 模型 DB-033。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

类型/条目/排序/启停/历史标签/批量查询，管理页与只读接口，租户与产品隔离缓存。

## 10. 异常与边界条件

缓存按租户产品版本区分，禁用后新选择不可用，旧记录标签仍在。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope S01 platform/dictionary/src/main/java/hh/dictionary/domain/Dictionary.java engineering/checks/S01/check.py platform/dictionary/web/DictionaryPage.tsx
python engineering/verify.py S01
.\mvnw.cmd -B verify
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template S01
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof S01`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-051-AC01 两个租户使用同一编码显示不同标签。停用后新选择项消失，历史值仍能解析。
- [ ] AC02 · TEST-051-AC02 重复编码、未知类型、越权写入被拒。修改后无跨租户缓存串读。

- [ ] 管理页、批量响应与缓存断言。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-API-038、TEST-API-039、TEST-051-UI13。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
