# TASK-W58 应用模板与快速创建

## 1. 任务基本信息

TASK-W58 · HH Deploy Studio · REQ-166 · HDS-40

R3 · 发布负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，独立核对授权和失败恢复。

## 2. 任务目标

复用 init-app、compose、check，校验 UI 与 API 交付类型及版本锁，记录生成清单。交付生成预览和来源清单及脱敏证据。

## 3. 前置条件

W25、W26、W41 已签收。正式启用并核对本人领取、claim_id、时间、工具和环境。定义摘要为 `b2288b9ed4572ba3d5dc28a4b090601196de654ae0ad700aa7d285ee02397a0d`。运行 python docs/plan/plan.py check、ready 和 prompt W58，未满足即停。

## 4. 最小必要上下文

按 AGENTS.md 及执行总规范核对以下段落和直接上游报告结论。
- docs/plan/10.md 的 W58 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W58 行。
- docs/01-产品需求/功能清单.md 的 REQ-166，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-40。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第10节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV81、SV82、SV83，docs/07-测试与验收/测试用例.md 的 TEST-166。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/app-center/w58/create.py`，自检 `engineering/checks/W58/check.py`。可写上限为 `engineering/studio/app-center/w58/`、`engineering/checks/W58/`。保留其他修改，其余上游与计划只读。

## 6. 已确定的技术方案

复用受控工程工具及公开端口。写入经过所属聚合和本域事务，目标变更仅经唯一部署 CLI。复用 init-app、compose、check，校验 UI 与 API 交付类型及版本锁，记录生成清单。

## 7. 详细执行步骤

1. 核对 W25、W26、W41 的签收与输入，固定基线及授权范围。
2. 先写失败用例，验证“冲突停止，不能覆盖本地改动或复制环境秘密”。
3. 在 `engineering/studio/app-center/w58/create.py` 实现本卡契约。复用 init-app、compose、check，校验 UI 与 API 交付类型及版本锁，记录生成清单。
4. 逐项验证 SV81、SV82、SV83，记录前后差异、回执与退出码。
5. 复核实际差异和第 13 节必测项，提交独立验收。

## 8. 输入输出契约

`模板版本、应用标识及批准目录 → 生成预览和来源清单`。按目标和请求标识核对来源。缺少公共契约先由所有者处理，不自行扩权。

## 9. 业务规则

复用 init-app、compose、check，校验 UI 与 API 交付类型及版本锁，记录生成清单。模板版本、应用标识及批准目录 → 生成预览和来源清单。冲突停止，不能覆盖本地改动或复制环境秘密。

## 10. 异常与边界条件

冲突停止，不能覆盖本地改动或复制环境秘密。状态未知先查原操作，输入漂移重新预览，缺少现场授权不得以模拟结果替代。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W58 engineering/studio/app-center/w58/create.py engineering/checks/W58/check.py
python -B engineering/governance/scope.py W58 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W58
python docs/plan/plan.py check
python docs/plan/plan.py template W58
~~~

测试数为零、跳过必测或非零退出一律阻止通过。 按 template 归档后运行 `python docs/plan/plan.py proof W58` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-166-AC01 SV81 · 分别用 UI 和 API 模板在空白授权目录创建应用。清单与交付类型一致，来源检查通过，API 应用无虚构页面。
- [ ] AC02 · TEST-166-AC02 SV82 · 模板不兼容、目录越界、同名已有文件和创建前取消。预览指出冲突，目标文件无变化，不执行模板附带脚本。
- [ ] AC03 · TEST-166-AC03 SV83 · 生成中断后重开，文件已被本地修改。保留修改，列出已完成与冲突项，不重复生成或静默覆盖。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W58/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
