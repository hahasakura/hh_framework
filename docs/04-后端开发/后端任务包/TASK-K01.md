# TASK-K01 只读核实本地集群

## 1. 任务基本信息

TASK-K01 · 只读核实本地集群 · 本地集群 · P0 · 工程准备与交付 · 复杂度 中  
REQ-014 / FR-14 · V0.1 · R1 · 集群负责人 / 模块评审人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

只读核实本地集群，交付脱敏实测清单、时间、工具兼容性与风险处置。

## 3. 前置条件

F01 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt K01`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `86f9ca78811285089356da13c96570fc25705f08b3e76f7353a8f6181001114b`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/02.md 的 K01 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.2 FR-14
- docs/plan/cluster.md 中与 只读核实本地集群 有关的操作边界

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/preflight/k8s/probe.py`、`engineering/preflight/k8s/test_probe.py`、`docs/environments/k01.md`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `engineering/preflight/k8s/`、`docs/environments/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `engineering/preflight/doctor.py`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/K01/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

按集群说明编写预检。区分交接快照和在线值。显式指定交接目录、配置及预期集群标识，核对 API 版本、节点、可用容量、StorageClass、入口实现、镜像路径、命名空间与必要权限。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 先以批准的独立目标、另一空间标识及不符摘要建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `engineering/preflight/k8s/probe.py` 定义入口。--offline 或 --read-only + 明确目标 → snapshot, observed, gaps。
3. 在受控副本先走只读解析和差异核对，条件齐备再执行卡内动作。禁止验证入口隐式发布。
4. 先查脱敏本地状态，再由只读身份核对目标 UID。缺权限记未验证，禁止回退管理员。
5. 只在获准身份和目标下运行 --read-only，离线与在线输出分栏。按第 13 节顺序归档验证。

## 8. 输入输出契约

`--offline 或 --read-only + 明确目标 → snapshot, observed, gaps`。合成样本为批准的独立目标、另一空间标识及不符摘要。

按本卡验收条件传入显式标识和版本，不猜运行目标。结果至少映射到 `{"task":"K01","checks":{"AC01":{"command":"实际命令","tests":0,"exit_code":null,"status":"not_run"}}}`，此片段只说明未验证初始值，完整字段以 template 命令为准。

页面 — · 组件 — · 接口 — · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

交接快照与在线值分离，API/节点/容量/存储/入口/镜像路径/命名空间/权限，不输出 Secret。

## 10. 异常与边界条件

先查脱敏本地状态，再由只读身份核对目标 UID。缺权限记未验证，禁止回退管理员。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

无环境授权不接触现场。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope K01 engineering/preflight/k8s/probe.py engineering/preflight/k8s/test_probe.py docs/environments/k01.md
python -B -m unittest discover -s engineering/preflight/k8s -p test_probe.py -v
python engineering/preflight/k8s/probe.py --offline
python docs/plan/plan.py check
python docs/plan/plan.py template K01
~~~

K01 获准后再以专用只读身份执行 python engineering/preflight/k8s/probe.py --read-only 并按实现帮助显式传入目标。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof K01`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-014-AC01 离线用脱敏样本跑预检。授权在线只读时核对集群身份、可访问能力和证书有效期，分别记录已确认与未知。
- [ ] AC02 · TEST-014-AC02 模拟 UID 不匹配、凭据过期、API 不通或工具缺失时停止在线步骤。不得列出 Secret 内容或输出连接配置。在线未核对时任务不能通过。

- [ ] 脱敏实测清单、时间、工具兼容性与风险处置。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
