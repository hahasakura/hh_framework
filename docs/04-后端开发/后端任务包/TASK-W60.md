# TASK-W60 构建打包与镜像管理

## 1. 任务基本信息

TASK-W60 · HH Deploy Studio · REQ-168 · HDS-42

R3 · 发布负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，独立核对授权和失败恢复。

## 2. 任务目标

按交付类型委托构建和打包，校验摘要、来源、兼容性及仓库读回。交付构建记录、制品清单及发行引用及脱敏证据。

## 3. 前置条件

W29、W52、W59 已签收。正式启用并核对本人领取、claim_id、时间、工具和环境。定义摘要为 `e6a3c457f789a032d1786a8afde3d525cad66f7d63c6ffaed943e5fec1e6a988`。运行 python docs/plan/plan.py check、ready 和 prompt W60，未满足即停。

## 4. 最小必要上下文

按 AGENTS.md 及执行总规范核对以下段落和直接上游报告结论。
- docs/plan/10.md 的 W60 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W60 行。
- docs/01-产品需求/功能清单.md 的 REQ-168，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-42。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第10节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV87、SV88、SV89，docs/07-测试与验收/测试用例.md 的 TEST-168。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/app-center/w60/artifacts.py`，自检 `engineering/checks/W60/check.py`。可写上限为 `engineering/studio/app-center/w60/`、`engineering/checks/W60/`。保留其他修改，其余上游与计划只读。

## 6. 已确定的技术方案

复用受控工程工具及公开端口。写入经过所属聚合和本域事务，目标变更仅经唯一部署 CLI。按交付类型委托构建和打包，校验摘要、来源、兼容性及仓库读回。

## 7. 详细执行步骤

1. 核对 W29、W52、W59 的签收与输入，固定基线及授权范围。
2. 先写失败用例，验证“同标签不同摘要不得覆盖，未验证候选禁止交付”。
3. 在 `engineering/studio/app-center/w60/artifacts.py` 实现本卡契约。按交付类型委托构建和打包，校验摘要、来源、兼容性及仓库读回。
4. 逐项验证 SV87、SV88、SV89，记录前后差异、回执与退出码。
5. 复核实际差异和第 13 节必测项，提交独立验收。

## 8. 输入输出契约

`源码修订、工作区锁和批准流水线 → 构建记录、制品清单及发行引用`。按目标和请求标识核对来源。缺少公共契约先由所有者处理，不自行扩权。

## 9. 业务规则

按交付类型委托构建和打包，校验摘要、来源、兼容性及仓库读回。源码修订、工作区锁和批准流水线 → 构建记录、制品清单及发行引用。同标签不同摘要不得覆盖，未验证候选禁止交付。

## 10. 异常与边界条件

同标签不同摘要不得覆盖，未验证候选禁止交付。状态未知先查原操作，输入漂移重新预览，缺少现场授权不得以模拟结果替代。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W60 engineering/studio/app-center/w60/artifacts.py engineering/checks/W60/check.py
python -B engineering/governance/scope.py W60 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W60
python docs/plan/plan.py check
python docs/plan/plan.py template W60
~~~

测试数为零、跳过必测或非零退出一律阻止通过。 按 template 归档后运行 `python docs/plan/plan.py proof W60` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-168-AC01 SV87 · 构建静态入口和后端，核对版本锁、迁移与制品摘要。产物可追到源码、构建和验证结果，八个内置模块仅对应一个后端镜像。
- [ ] AC02 · TEST-168-AC02 SV88 · 测试失败、推送中断或仓库同标签异摘要。分别显示失败步骤，保持旧标签不变，未核验产物不能进入发行目录。
- [ ] AC03 · TEST-168-AC03 SV89 · 向另一目标交付同一不可变版本，随后预览清理。复用原摘要，重新验证拉取条件，活动计划和恢复点引用的制品不可删除。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W60/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
