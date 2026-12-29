# TASK-U08 实现角色与数据授权工作台

## 1. 任务基本信息

TASK-U08 · 实现角色与数据授权工作台 · BC-004 授权 · P0 · 前端与交互 · 复杂度 中  
REQ-047 / FR-46 · V0.4 · R3 · 前端负责人 / 独立安全复核人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

实现角色与数据授权工作台，交付角色配置过程、审计和窄屏样例。

## 3. 前置条件

U05、U06、P09、P10 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt U08`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `87854c9b5d0557cb261d8291247d3f091038b4dbe128d7da8d485f6c21da6314`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。按必测场景表逐项记录 cases。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

读取 V3.3.2 与 docs/03-系统架构/V3.3.3架构冻结修订.md 的契约、授权、治理专题和本卡专项用例。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/04.md 的 U08 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.4 FR-46
- docs/03-系统架构/领域驱动设计.md 的 BC-004 行和战术实现
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.3.2架构冻结候选.md 的 授权 专题和 U08 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/web/roles/HHGrantMatrix.tsx`、`engineering/checks/U08/check.py`、`platform/identity/web/diagnostics/DiagnosticsPage.tsx`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/web/roles/`、`platform/identity/web/diagnostics/`、`engineering/checks/U08/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `foundation/web/templates/HHList.tsx`、`foundation/web/auth-sdk/session.ts`、`platform/identity/diagnostics/src/main/java/hh/diagnostics/infrastructure/EpochReader.java`、`platform/audit/src/main/java/hh/audit/infrastructure/AuditReceiver.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/U08/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

制作左侧角色列表、右侧功能矩阵、动作数据范围、字段授权、变更预览、我的权限及诊断视图。

BC-004 授权。聚合根 Role、GrantBatch、PolicySet，值对象 TimeWindow、Scope、FieldUse、Decision。不变量为同租户同产品同角色一批，先全量校验再原子增撤，策略按命中行合并。不替业务判断状态。只消费公开 DTO，不在浏览器重新实现聚合或策略。

可用组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-010。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-009 角色与授权 /manage/roles，搜索勾选或撤销，预览增撤人数再保存，单项冲突整批零写入。
- PAGE-010 我的权限 /me/permissions，切租户刷新且不能指定其他成员。
- PAGE-011 授权诊断 /manage/diagnostics，输入受管主体查判定，撤权后再查来源减少，越域无详情。

该上下文的领域行为为 GrantBatch.apply(delta, actorCeiling, expectedVersion) → GrantsChanged，DecisionService.authorize(facts) → Decision。协作端口为 GrantRepository.saveIfVersion，EpochPort.current。反例要求为单项受阻整批回滚，禁止按多个来源拼出额外字段。只实现本卡涉及的行为，其余端口只读。本卡只消费或定义契约，不复制领域行为。

## 7. 详细执行步骤

1. 先以长部门名、空集合、无权账号、200 字错误及双击建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/web/roles/HHGrantMatrix.tsx` 定义入口。角色、字段和主体快照 → 变更预览与请求号。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 未保存切角色需确认，冲突整批不写，人数按主体去重，时间标时区，诊断仅受权人。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`角色、字段和主体快照 → 变更预览与请求号`。合成样本为长部门名、空集合、无权账号、200 字错误及双击。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-006 | GET /v1/session | `无 → pool_id user_id expires_at:t csrf` | 会话 |
| API-021 | GET /v1/resources | app_id 与 view=GRANTABLE → 当前 generation、grantable | 授权管理 |
| API-086 | GET /v1/results | action=ROLE_SAVE_APPLY、idem_key → status | 原身份及当前授权 |
| API-026 | GET /v1/roles | `app_id role_id? binding_page:n? # → roles:*Role grants:*Grant groups:*Pair` | 授权管理 |
| API-027 | POST /v1/roles/save | `mode role:Role expected_version:n binding_changes:*BindingChange? preview_ref? → mode version:n role_id，预览另返差异、人数、凭证、期限` | 授权管理 |
| API-028 | POST /v1/grants | `role_id mode=PREVIEW,APPLY changes:*Grant expected_version:n reason:s preview_ref? → added:*id removed:*id blocked:*id version:n unchanged:*id preview_ref?` | 授权管理 |
| API-031 | POST /v1/policies/save | `role_id rules:*Scope fields:*Field mode=PREVIEW,APPLY expected_version:n reason:s → version:n blocked:*id` | 授权管理 |
| API-032 | GET /v1/permissions/me | `无 → actions:*id revision:n` | 成员 |
| API-033 | GET /v1/diagnostics | `member_id action object_ref → allowed:b reason:s sources:*id revision:n` | 诊断 |
| API-081 | POST /v1/groups | `group_id members:*id expected_version:n → version:n group_id` | 授权管理 |
| API-084 | GET /v1/policies | `role_id → rules:*Scope fields:*Field version:n actions:*Resource` | 授权管理 |

API-006 合成请求 `{}` → `{"pool_id":"P","user_id":"u1","expires_at":"2027-01-01T00:00:00Z","csrf":"sample1","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-009、PAGE-010、PAGE-011 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009、CMP-010 · 接口 API-006、API-021、API-026、API-027、API-028、API-031、API-032、API-033、API-081、API-084、API-086 · 模型 DB-014、DB-018、DB-023、DB-024、DB-025、DB-026、DB-027、DB-028、DB-070、DB-071。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

角色列表、功能矩阵、动作数据范围、字段授权、变更预览、我的权限、诊断视图。Q-26 冲突整批零写，剔除受阻对象重新预览。 Q-29 服务端判断含开始不含结束，界面标明时区。

API-028 预览用 role.version，返回 preview_ref。确认必须用同一角色、主体集合、版本、原因和原预览引用，另分配提交幂等键。到期、被修改或身份变化则拒绝，重新预览。API-031 策略单独读回和保存。

## 10. 异常与边界条件

未保存切角色需确认，冲突整批不写，人数按主体去重，时间标时区，诊断仅受权人。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope U08 platform/identity/web/roles/HHGrantMatrix.tsx engineering/checks/U08/check.py platform/identity/web/diagnostics/DiagnosticsPage.tsx
python engineering/verify.py U08
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template U08
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof U08`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-047-AC01 可搜索、勾选、查看半选、只看变更、撤销并保存。读回新增和撤销数量与后端审计一致。
- [ ] AC02 · TEST-047-AC02 切换角色前提示未保存修改。旧版本保存被拒，禁止扩大授权范围。

- [ ] 角色配置过程、审计和窄屏样例。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-047-UI09、TEST-047-UI10、TEST-047-UI11。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC332 展示角色功能差量和影响，确认后读回，冲突重新加载，重新开放无默认勾选。

- [ ] EC332-U08-01 展示角色功能差量和影响，确认后读回，冲突重新加载，重新开放无默认勾选。
- [ ] EC332-U08-02 API-021 候选与 API-026 旧绑定分开显示，PREVIEW 确认后 APPLY，未知用 API-086 原键查证。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
