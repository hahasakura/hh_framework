# TASK-P03 建立租户生命周期、成员与组织任职

## 1. 任务基本信息

TASK-P03 · 建立租户生命周期、成员与组织任职 · BC-003 租户组织 · P0 · 领域与适配 · 复杂度 高  
REQ-026 / FR-26 · V0.2 · R3 · 身份负责人 / 独立安全复核人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

建立租户生命周期、成员与组织任职，交付状态转换、初始化幂等、配额及受限恢复测试和迁移记录。

## 3. 前置条件

P01、F08、H02 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt P03`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `c9497ab2e7ee5e2e4e8582115b11831a3ffdbb2585d1d92d9e36cefa0b9fe9a4`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/03.md 的 P03 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.3 FR-26
- docs/03-系统架构/领域驱动设计.md 的 BC-003 行和战术实现
- docs/platform-v3.md §5 的 5.4
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/identity/directory/src/main/java/hh/directory/domain/Membership.java`、`engineering/checks/P03/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `platform/identity/directory/`、`platform/identity/migrations/`、`platform/identity/tenants/`、`engineering/checks/P03/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java`、`foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/P03/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

实现成员、部门树、岗位、主兼职、生效期间、调岗与停用。给甲乙两租户建同名部门及双重成员样本，独立维护历史。实现准备、激活、暂停、到期、恢复、注销申请与归档状态机，维护生命周期版本、配额及模块通知。初始化以租户与请求键去重，持久化分步进度。给导出、迁移及保留期后清理定义接口与预检，不自动清理客户数据。

BC-003 租户组织。聚合根 Tenant、OrganizationTree、Membership，值对象 AssignmentInterval、Quota。不变量为树无环，主职不重叠，暂停提交即阻断。不复制账号。只在本卡负责的命令内写相应聚合。查询、契约与消费卡不另建写模型。

该上下文的领域行为为 OrganizationTree.move(node, parent, version) → TreeRevision，Membership.assign(period) → MembershipChanged。协作端口为 TreeRepository.lockTree，TenantProvisioning.requestBinding。反例要求为循环、跨租户、重叠主职均零写。只实现本卡涉及的行为，其余端口只读。

## 7. 详细执行步骤

1. 先以P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/identity/directory/src/main/java/hh/directory/domain/Membership.java` 定义入口。租户 T1、P/u1、任职区间 → member_id 和 lifecycle_ver。
3. 按聚合写纯规则测试，应用层注入仓储和时钟，接口层映射命令与拒绝。若本卡只交付契约或只读适配器，仅实现相应端口及兼容样例。
4. 初始化逐步入账，调岗锁组织、成员版本后关旧开新。并发互换父级不能形成环。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`租户 T1、P/u1、任职区间 → member_id 和 lifecycle_ver`。合成样本为P/Q 同手机号的两主体，T1/T2 同名部门，A 仅 P、B 双池。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-013 | GET /v1/tenants | `tenant_id? # → items:*Tenant version:n` | 平台 |
| API-014 | POST /v1/tenants/change | `tenant_id name:s action=CREATE,RETRY,SUSPEND,RESTORE,CLOSE,ARCHIVE expected_version:n → status version:n step` | 平台 |
| API-015 | GET /v1/directory | `org_id? member_id? # → orgs:*Org members:*Member assignments:*Assignment history:*Assignment version:n` | 组织管理 |
| API-016 | POST /v1/directory/org | `org:Org expected_version:n → id version:n` | 组织管理 |
| API-017 | POST /v1/directory/member | `member:Member expected_version:n → id version:n` | 组织管理 |
| API-018 | POST /v1/directory/assign | `assignment:Assignment expected_version:n → id version:n` | 组织管理 |
| API-080 | GET /v1/tenants/preflight | `tenant_id action=EXPORT,MOVE,CLEAN → plan_ref blockers:*id` | 平台 |

API-013 合成请求 `{}` → `{"items":[{"tenant_id":"T1","name":"研发组","status":"ACTIVE","step":"ACTIVATED","version":1}],"version":1,"total":1,"request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-005、PAGE-006 · 组件 CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008、CMP-009 · 接口 API-013、API-014、API-015、API-016、API-017、API-018、API-080 · 模型 DB-006、DB-007、DB-008、DB-009、DB-010。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

部门树、岗位、主兼职、生效期间、调岗停用，准备/激活/暂停/到期/恢复/注销/归档状态机。Q-27 最后管理员失效先撤权。接替人独立核验，未确认具体人之前保持恢复受限。

## 10. 异常与边界条件

初始化逐步入账，调岗锁组织、成员版本后关旧开新。并发互换父级不能形成环。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope P03 platform/identity/directory/src/main/java/hh/directory/domain/Membership.java engineering/checks/P03/check.py
python engineering/verify.py P03
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P03
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof P03`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-026-AC01 按指定时间查询正确任职，部门移动后下级集合准确。只停用甲企业成员不影响乙企业。
- [ ] AC02 · TEST-026-AC02 跨租户父节点、循环部门、失效任职和客户端伪造的成员标识均拒绝。
- [ ] AC03 · TEST-026-AC03 V3-A09 初始化中断后重试只产生一个租户、一组默认角色请求和一个管理员绑定请求。暂停或到期阻止新操作，恢复时重查产品与成员资格。P03 先验证幂等请求和租户状态，P05 实际授予，P14、S10 分别复验会话和作业。
- [ ] V3-A09 租户开通中断重试，随后暂停、到期、恢复并申请注销 → 无重复组织和初始授权。暂停阻止访问与新作业，恢复重验资格，归档租户旧会话不恢复
- [ ] 状态转换、初始化幂等、配额及受限恢复测试和迁移记录。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-013、TEST-API-014、TEST-API-015、TEST-API-016、TEST-API-017、TEST-API-018、TEST-API-080。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
