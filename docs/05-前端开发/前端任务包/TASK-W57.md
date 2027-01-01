# TASK-W57 应用详情与实例管理

## 1. 任务基本信息

TASK-W57 · HH Deploy Studio · REQ-165 · HDS-39

R3 · 平台负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，独立核对授权和失败恢复。

## 2. 任务目标

按稳定应用标识整合总览、配置、构建、发布、实例和日志入口，复用现有视图与授权。交付应用详情与反向定位及脱敏证据。

## 3. 前置条件

W07、W10、W49 已签收。正式启用并核对本人领取、claim_id、时间、工具和环境。定义摘要为 `4a17819b93d899d6bfd7fdeecbc0a26edfce7c5460b1802c599a7b56aa8b075f`。运行 python docs/plan/plan.py check、ready 和 prompt W57，未满足即停。

## 4. 最小必要上下文

按 AGENTS.md 及执行总规范核对以下段落和直接上游报告结论。
- docs/plan/10.md 的 W57 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W57 行。
- docs/01-产品需求/功能清单.md 的 REQ-165，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-39。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第10节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV78、SV79、SV80，docs/07-测试与验收/测试用例.md 的 TEST-165。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/app-center/w57/Workspace.tsx`，自检 `engineering/checks/W57/check.py`。可写上限为 `engineering/studio/app-center/w57/`、`engineering/checks/W57/`。保留其他修改，其余上游与计划只读。

## 6. 已确定的技术方案

复用 React 19、Ant Design Pro v6、Umi Max 4 和 HH 组件，在线请求只走同源 BFF。按稳定应用标识整合总览、配置、构建、发布、实例和日志入口，复用现有视图与授权。

## 7. 详细执行步骤

1. 核对 W07、W10、W49 的签收与输入，固定基线及授权范围。
2. 先写失败用例，验证“切换目标时清除旧选择，拒绝将未知副本数当作实例明细”。
3. 在 `engineering/studio/app-center/w57/Workspace.tsx` 实现本卡契约。按稳定应用标识整合总览、配置、构建、发布、实例和日志入口，复用现有视图与授权。
4. 逐项验证 SV78、SV79、SV80，记录前后差异、回执与退出码。
5. 复核实际差异和第 13 节必测项，提交独立验收。

## 8. 输入输出契约

`获准应用、入口、目标及实例快照 → 应用详情与反向定位`。按目标和请求标识核对来源。缺少公共契约先由所有者处理，不自行扩权。

## 9. 业务规则

按稳定应用标识整合总览、配置、构建、发布、实例和日志入口，复用现有视图与授权。获准应用、入口、目标及实例快照 → 应用详情与反向定位。切换目标时清除旧选择，拒绝将未知副本数当作实例明细。

## 10. 异常与边界条件

切换目标时清除旧选择，拒绝将未知副本数当作实例明细。状态未知先查原操作，输入漂移重新预览，缺少现场授权不得以模拟结果替代。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W57 engineering/studio/app-center/w57/Workspace.tsx engineering/checks/W57/check.py
python -B engineering/governance/scope.py W57 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W57
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template W57
~~~

测试数为零、跳过必测或非零退出一律阻止通过。界面在 1440×900、1280×720、390×844 各跑三轮，验证键盘、空集合、拒绝及长文，截图由独立维护人复核。 按 template 归档后运行 `python docs/plan/plan.py proof W57` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-165-AC01 SV78 · 同一应用有两个入口、三个副本，切换分组后从异常实例返回。应用只计一次，返回保持筛选与选中项，实例能定位到批次和日志。
- [ ] AC02 · TEST-165-AC02 SV79 · 切换同名目标后旧请求迟到，随后撤销详情读取权。不残留原目标内容，受限字段、合计和快捷动作同步清除。
- [ ] AC03 · TEST-165-AC03 SV80 · 只有就绪数量，另有重建后同名实例。标明明细缺失，同名不同标识分列，禁止虚构实例或操作入口。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W57/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
