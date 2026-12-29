# TASK-F06 定义模块与工作区清单

## 1. 任务基本信息

TASK-F06 · 定义模块与工作区清单 · 工程与契约 · P0 · 工程准备与交付 · 复杂度 低  
REQ-007 / FR-07 · V0.1 · R2 · 框架负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

定义模块与工作区清单，交付格式定义、合法样例和错误定位表。

## 3. 前置条件

F03、F05 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt F06`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `cca2540af17392d7d9d8d6e298291bb7d14f76de0bfb93f41dabaeb696c6db37`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/01.md 的 F06 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.1 FR-07

- docs/03-系统架构/V3.3工程能力增强.md 的 F06 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 F06 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 配置与数据、可靠性与交付 及 F06 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/schemas/hh-module.schema.json`、`engineering/checks/F06/check.py`、`engineering/schemas/platform.schema.json`、`engineering/schemas/workspace.schema.json`、`engineering/schemas/workspace-lock.schema.json`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/schemas/`、`engineering/fixtures/manifests/`、`docs/contracts/`、`engineering/checks/F06/`。docs/contracts/database.md 只归 F08，本卡禁写。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `engineering/governance/scope.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/F06/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

定义 platform.yaml 接入声明以及 hh-module.json、workspace.yaml、workspace.lock.json 的版本化格式，覆盖产品、入口、能力、IAM、契约、迁移、配置、部署、测试、可写目录与制品摘要。提供最小正例和反例。为所有公共能力定义统一登记项，包含能力标识、版本、所有者、公开契约、授权与数据范围、错误码、幂等和超时、可选依赖、兼容样例及健康条件。区分 API、SDK、Starter、UI、服务端的交付适用性。定义单源资源树、接口分类、审计模式、迁移归属、方言需求和运行配置版本，外层工作区显式指定输入清单。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 先以空工作区副本和一份无效输入建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/schemas/hh-module.schema.json` 定义入口。module_id, semver, capabilities[], paths[] → 四清单校验结果。
3. 在受控副本先走只读解析和差异核对，条件齐备再执行卡内动作。禁止验证入口隐式发布。
4. 采用 JSON Schema，逐层查入口与能力引用及锁定版本，重复能力和未声明路径拒绝。
5. 定义单源资源树、接口分类、审计模式、迁移归属、方言需求和运行配置版本，外层工作区显式指定输入清单。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`module_id, semver, capabilities[], paths[] → 四清单校验结果`。合成样本为空工作区副本和一份无效输入。

按本卡验收条件传入显式标识和版本，不猜运行目标。结果至少映射到 `{"task":"F06","checks":{"AC01":{"command":"实际命令","tests":0,"exit_code":null,"status":"not_run"}}}`，此片段只说明未验证初始值，完整字段以 template 命令为准。

页面 — · 组件 — · 接口 — · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

`platform.yaml`、`hh-module.json`、`workspace.yaml`、`workspace.lock.json` 版本化格式，能力统一登记项。

## 10. 异常与边界条件

采用 JSON Schema，逐层查入口与能力引用及锁定版本，重复能力和未声明路径拒绝。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope F06 engineering/schemas/hh-module.schema.json engineering/checks/F06/check.py engineering/schemas/platform.schema.json engineering/schemas/workspace.schema.json engineering/schemas/workspace-lock.schema.json
python engineering/verify.py F06
python docs/plan/plan.py check
python docs/plan/plan.py template F06
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof F06`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-007-AC01 一个双端应用和一个无 UI 模块均可通过解析。每类资源只有一个维护位置，可输出按标识排序的依赖图。
- [ ] AC02 · TEST-007-AC02 未知版本、重复入口、缺少资源、绝对路径、越界引用、环依赖和明文凭据分别失败。
- [ ] AC03 · TEST-007-AC03 以最小只读 API 和带副作用的动作各验证一次，缺少写入幂等语义或责任人时报告具体字段。纯接口能力允许不提供 UI 包。
- [ ] AC04 · TEST-007-AC04 允许纯 API 能力独立声明。无来源、无主动作、目录环、重复方法路径、未声明内部接口和写操作缺审计策略分别失败。

- [ ] 格式定义、合法样例和错误定位表。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

- [ ] EC331 校验 F05 引用和摘要，拒绝第二份定义。交付验证计划 Schema，缺窗口、单位、来源或恢复路径均失败。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。docs/contracts/database.md 只归 F08，本卡禁写。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
