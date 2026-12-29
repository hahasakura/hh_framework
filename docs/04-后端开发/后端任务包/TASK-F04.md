# TASK-F04 搭建 Java 最小运行壳

## 1. 任务基本信息

TASK-F04 · 搭建 Java 最小运行壳 · 工程与契约 · P0 · 工程准备与交付 · 复杂度 中  
REQ-005 / FR-05 · V0.1 · R2 · 框架负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

搭建 Java 最小运行壳，交付构建记录、健康响应、请求与日志对照。

## 3. 前置条件

F11 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt F04`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `092a3605a4c02422aa9f012d7ad3d2c98e2d366b542edcfd5461e537fef163c9`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/01.md 的 F04 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.1 FR-05
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 可靠性与交付 及 F04 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java`、`engineering/checks/F04/check.py`、`pom.xml`、`mvnw`、`mvnw.cmd`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `pom.xml`、`mvnw`、`mvnw.cmd`、`.mvn/`、`build/java/`、`contracts/`、`foundation/java/core/`、`foundation/java/observability/`、`platform/runtime/boot/`、`engineering/checks/F04/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `build/units/units.json`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/F04/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按决策加入 Maven Wrapper、Parent、BOM、Starter、公开契约独立打包与单体唯一启动入口，保存生效 POM、插件与解析版本。实现存活、就绪、版本、请求标识及统一错误响应。仅用公开模块接口。从第一条请求贯通 requestId、traceId、模块、结果和耗时。提供低基数指标，异步交接延续关联标识，禁止打印原始凭据或个人字段。在 platform/runtime/boot/ 维护唯一组合根。发布治理库由 V 系列构建后按版本嵌入。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 先以空工作区副本和一份无效输入建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java` 定义入口。revision, port → live, ready, request_id。
3. 在受控副本先走只读解析和差异核对，条件齐备再执行卡内动作。禁止验证入口隐式发布。
4. 按锁定 BOM 建 Parent、Starter 和契约产物，启动端口置零做 HTTP 测试。模拟依赖未就绪时存活仍可读。
5. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`revision, port → live, ready, request_id`。合成样本为空工作区副本和一份无效输入。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-001 | GET /v1/health/live | `无 → status=UP` | 探针 |
| API-002 | GET /v1/health/ready | `无 → status=READY` | 探针 |
| API-003 | GET /v1/version | `无 → version digest` | 隔离探针 |

API-001 合成请求 `{}` → `{"status":"UP","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-001 · 组件 CMP-003 · 接口 API-001、API-002、API-003 · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

Maven Wrapper、Parent/BOM/Starter、契约独立打包，存活/就绪/版本/请求标识/统一错误，日志脱敏。

## 10. 异常与边界条件

按锁定 BOM 建 Parent、Starter 和契约产物，启动端口置零做 HTTP 测试。模拟依赖未就绪时存活仍可读。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope F04 platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java engineering/checks/F04/check.py pom.xml mvnw mvnw.cmd
python engineering/verify.py F04
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template F04
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof F04`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-005-AC01 Windows 下用 .\mvnw.cmd -B verify 构建，启动测试进程读取版本、存活和就绪结果，响应与日志可按请求标识关联。一个可执行包独立启动，模块只经契约通信，不导入其他模块私有实现。
- [ ] AC02 · TEST-005-AC02 传入非法参数返回稳定错误码，无堆栈和密钥。测试依赖不可用时就绪失败，存活不受无关依赖影响。
- [ ] AC03 · TEST-005-AC03 在同一 trace 下能定位失败请求与原因，健康探测和日志均不包含假凭据。指标标签不使用用户、租户或请求编号。

- [ ] 构建记录、健康响应、请求与日志对照。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] 另核对 TEST-API-001、TEST-API-002、TEST-API-003。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 核对每副本 IAM 预留与总额度，队列饱和快速拒绝，超时释放资源。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
