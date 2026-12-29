# TASK-F08 建立数据访问、迁移和本域事务发件箱

## 1. 任务基本信息

TASK-F08 · 建立数据访问、迁移和本域事务发件箱 · 工程与契约 · P0 · 工程准备与交付 · 复杂度 高  
REQ-009 / FR-09 · V0.1 · R2 · 框架负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L3，涉及信任边界、原子性或跨模块放行，必须独立技术复核。风险级别不因模型成本降低。

## 2. 任务目标

建立数据访问、迁移和本域事务发件箱，交付实际数据库版本、迁移前后结构与数据断言。

## 3. 前置条件

F04、F06 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt F08`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `f098e2e6b634f3500c6c65cc5bd951f89b5de20c80f8ea8a9bec167b13b70d92`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/01.md 的 F08 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.1 FR-09

- docs/03-系统架构/V3.3工程能力增强.md 的 F08 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 F08 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 配置与数据 及 F08 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java`、`engineering/checks/F08/check.py`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `foundation/java/database/`、`foundation/java/events/`、`build/java/`、`engineering/fixtures/database/`、`docs/contracts/database.md`、`engineering/checks/F08/`。独占 docs/contracts/database.md，禁止改 F06 清单。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/F08/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按 F01 选定的单一访问层实现 PostgreSQL 接入、事务和 Flyway 迁移。设计版本表归属、迁移与运行账号分离、分页稳定排序及条件更新。交付分域迁移、运行角色及租户组合唯一约束样例。将通用事件信封、事务发件表、提交后扫描和消费去重接口放在 Foundation，表跟随生产模块迁移。禁止依赖 IAM、审计、调度或消息中心。在现有数据库目录定义能力描述与 JdbcDialect，首期仅实现 PostgreSQL。登记分页、抢占、冲突写及迁移归属，未知能力拒绝启用。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 先以空工作区副本和一份无效输入建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java` 定义入口。tenant_id, event_id, seq, expected_version → affected, receipt。
3. 在受控副本先走只读解析和差异核对，条件齐备再执行卡内动作。禁止验证入口隐式发布。
4. 本域连接完成 CAS、outbox 和回执。插入后抛错须一起回滚，重复消费一次效果。
5. 在现有数据库目录定义能力描述与 JdbcDialect，首期仅实现 PostgreSQL。登记分页、抢占、冲突写及迁移归属，未知能力拒绝启用。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`tenant_id, event_id, seq, expected_version → affected, receipt`。合成样本为空工作区副本和一份无效输入。

按本卡验收条件传入显式标识和版本，不猜运行目标。结果至少映射到 `{"task":"F08","checks":{"AC01":{"command":"实际命令","tests":0,"exit_code":null,"status":"not_run"}}}`，此片段只说明未验证初始值，完整字段以 template 命令为准。

页面 — · 组件 — · 接口 — · 模型 DB-001、DB-002、DB-003。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

PostgreSQL 接入、Flyway、迁移与运行账号分离、条件更新、事件信封、发件表与去重接口。

## 10. 异常与边界条件

本域连接完成 CAS、outbox 和回执。插入后抛错须一起回滚，重复消费一次效果。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope F08 foundation/java/database/src/main/java/hh/database/api/DatabasePorts.java engineering/checks/F08/check.py
python engineering/verify.py F08
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template F08
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof F08`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-009-AC01 使用隔离 PostgreSQL 实例验证空库、带旧数据升级、重复启动三条路径。并发写相同版本只有一次成功。无本地实例时可等待 K06 提供隔离测试库。
- [ ] AC02 · TEST-009-AC02 修改已执行脚本校验失败，普通运行账号不能改表。事务中断不留半条历史。
- [ ] AC03 · TEST-009-AC03 同域事实和发件记录一起提交或一起回滚。提交后进程中断可用同一事件标识恢复扫描。相同业务键可跨租户使用，租户内冲突受约束。
- [ ] AC04 · TEST-009-AC04 在隔离真库验证相同时间的稳定分页、竞争领取与重复键并发结果。模拟缺失抢占能力不得执行宽松 SQL，两个迁移所有者声明同一表时失败。

- [ ] 实际数据库版本、迁移前后结构与数据断言。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] EC331 真库逐项验证能力矩阵，未知版本及断连不得降级为无锁写。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。独占 docs/contracts/database.md，禁止改 F06 清单。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
