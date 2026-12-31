# TASK-W17 记录与恢复

## 1. 任务基本信息

TASK-W17 · HH Deploy Studio · REQ-125 · HDS-12

R3 · 发布负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，需独立复核目标、授权和失败恢复。模型不改变权限。

## 2. 任务目标

断线重开先查询，区分已完成、中断与结果未知。交付查询结果或恢复预览、逐项命令与退出码、受控前后差异和脱敏回执。

## 3. 前置条件

W16 已签收。正式启用后核对直接上游与实际领取记录。定义摘要为 `b9f8eb2740cfe02559d86dde2e11b20cd8f6b8537956924def200ecce4052005`。在项目根目录运行 `python docs/plan/plan.py check`、`python docs/plan/plan.py ready`、`python docs/plan/plan.py prompt W17`。核实本人、领取时间、claim_id、工具及环境，未满足即停。

## 4. 最小必要上下文

先读 AGENTS.md 和执行总规范，只补读下列对应段落及直接上游报告结论。

- docs/plan/10.md 的 W17 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W17 行。
- docs/01-产品需求/功能清单.md 的 REQ-125，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-12。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第5节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV19、SV20，docs/07-测试与验收/测试用例.md 的 TEST-125。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。
- docs/02-UI设计规范/Design-Tokens.md 的映射段、docs/02-UI设计规范/页面详细设计.md 与 docs/05-前端开发/组件接口契约.md 的关联段。

## 5. 文件修改范围

主入口 `engineering/studio/resume/Recovery.tsx`，专用自检 `engineering/checks/W17/check.py`。可写上限为 `engineering/studio/resume/`、`engineering/checks/W17/`。已存在的文件仅增补本卡职责部分。上游输入、计划、基准和其他卡检查器只读。实际工具和全部差异逐路径预检，改名两端均查。

## 6. 已确定的技术方案

复用 React 19、Ant Design Pro v6、Umi Max 4 与 HH 组件。在线访问仅走同源 BFF，输入来自授权投影，切换上下文丢弃旧结果。

按原操作查询、断线重开、恢复预览、未知结果阻断与历史回放。只消费已登记的上游输入，不因本卡引用而扩展授权。

## 7. 详细执行步骤

1. 核对 W16（确认与受理对接） 的签收摘要、输入与限制。记录现有差异并验证工作区归属。
2. 在 `engineering/checks/W17/check.py` 先写失败用例，覆盖“未知不重发，变更目标或计划后拒绝恢复”，固定前后状态。
3. 在 `engineering/studio/resume/Recovery.tsx` 落实本卡交付。断线重开先查询，区分已完成、中断与结果未知。
4. 独立重建场景，先验证“提交后超时，分别模拟已完成、中断和受理未知”，再按第 13 节逐项验证。保留每个断言的输入与结果。
5. 复核重试、权限变化和无越界写入。更新脱敏材料，按第 12 节运行完整自检。

## 8. 输入输出契约

`原操作引用及恢复点 → 查询结果或恢复预览`。对应页面 PAGE-029，组件 CMP-006、CMP-008、CMP-012。仅为来源关系，未登记的公共 API 与存储变化须先由所有者处理。检查结果与 template 返回的全部验收键一一对应。

## 9. 业务规则

断线重开先查询，区分已完成、中断与结果未知。原操作引用及恢复点 → 查询结果或恢复预览。未知不重发，变更目标或计划后拒绝恢复。

## 10. 异常与边界条件

真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。 对于“未知不重发，变更目标或计划后拒绝恢复”保留可核对的差异与原因。输入不完整、冲突、过期或权限不足时不作通过结论。结果未知先查原记录。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W17 engineering/studio/resume/Recovery.tsx engineering/checks/W17/check.py
python -B engineering/governance/scope.py W17 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W17
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template W17
~~~

测试数为零、跳过必测或非零退出一律阻止通过。界面在 1440×900、1280×720、390×844 各跑三轮，验证键盘、空集合、拒绝及长文，截图由独立维护人复核。 按 template 归档后运行 `python docs/plan/plan.py proof W17` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-125-AC01 断线重开先查询，区分已完成、中断与结果未知。
- [ ] AC02 · TEST-125-AC02 未知不重发，变更目标或计划后拒绝恢复。
- [ ] AC03 · TEST-125-AC03 SV19 · 提交后超时，分别模拟已完成、中断和受理未知。先查原记录，已完成返回原结果，未知不重发。核对时序。
- [ ] AC04 · TEST-125-AC04 SV20 · 同计划恢复，再尝试换计划、换目标、无恢复权时继续。只允许原绑定且获授权的恢复，不重复初始化或降级数据库。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W17/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
