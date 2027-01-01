# TASK-W62 应用生命周期与联合验收

## 1. 任务基本信息

TASK-W62 · HH Deploy Studio · REQ-170 · HDS-44

R3 · 平台负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，独立核对授权和失败恢复。

## 2. 任务目标

贯通从创建或导入到归档的完整操作，分列登记、构建、运行和交付状态。交付生命周期时间线和联调证据及脱敏证据。

## 3. 前置条件

W35、W36、W56、W60、W61 已签收。正式启用并核对本人领取、claim_id、时间、工具和环境。定义摘要为 `e4ec031dbc3efed8bfe72a3b88c142c85253e09b7f2b533ce43816bb41136bd7`。运行 python docs/plan/plan.py check、ready 和 prompt W62，未满足即停。

## 4. 最小必要上下文

按 AGENTS.md 及执行总规范核对以下段落和直接上游报告结论。
- docs/plan/10.md 的 W62 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W62 行。
- docs/01-产品需求/功能清单.md 的 REQ-170，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-44。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第10节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV93、SV94、SV95，docs/07-测试与验收/测试用例.md 的 TEST-170。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/app-center/w62/Lifecycle.tsx`，自检 `engineering/checks/W62/check.py`。可写上限为 `engineering/studio/app-center/w62/`、`engineering/checks/W62/`。保留其他修改，其余上游与计划只读。

## 6. 已确定的技术方案

复用 React 19、Ant Design Pro v6、Umi Max 4 和 HH 组件，在线请求只走同源 BFF。贯通从创建或导入到归档的完整操作，分列登记、构建、运行和交付状态。

## 7. 详细执行步骤

1. 核对 W35、W36、W56、W60、W61 的签收与输入，固定基线及授权范围。
2. 先写失败用例，验证“权限不足或共享影响未清退时不得归档，禁止级联删除”。
3. 在 `engineering/studio/app-center/w62/Lifecycle.tsx` 实现本卡契约。贯通从创建或导入到归档的完整操作，分列登记、构建、运行和交付状态。
4. 逐项验证 SV93、SV94、SV95，记录前后差异、回执与退出码。
5. 复核实际差异和第 13 节必测项，提交独立验收。

## 8. 输入输出契约

`应用登记、构建、安装与退役记录 → 生命周期时间线和联调证据`。按目标和请求标识核对来源。缺少公共契约先由所有者处理，不自行扩权。

## 9. 业务规则

贯通从创建或导入到归档的完整操作，分列登记、构建、运行和交付状态。应用登记、构建、安装与退役记录 → 生命周期时间线和联调证据。权限不足或共享影响未清退时不得归档，禁止级联删除。

## 10. 异常与边界条件

权限不足或共享影响未清退时不得归档，禁止级联删除。状态未知先查原操作，输入漂移重新预览，缺少现场授权不得以模拟结果替代。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W62 engineering/studio/app-center/w62/Lifecycle.tsx engineering/checks/W62/check.py
python -B engineering/governance/scope.py W62 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W62
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template W62
~~~

测试数为零、跳过必测或非零退出一律阻止通过。界面在 1440×900、1280×720、390×844 各跑三轮，验证键盘、空集合、拒绝及长文，截图由独立维护人复核。 按 template 归档后运行 `python docs/plan/plan.py proof W62` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-170-AC01 SV93 · 在获准隔离目标从创建、登记、构建走到部署和核验。同一应用标识串联来源、发行、配置、计划与实例回执，任一步失败不误报完成。
- [ ] AC02 · TEST-170-AC02 SV94 · 已运行应用的新版本构建失败，随后执行受控停止与重新启动。旧版状态独立保留，停止不注销，启动后重新验证入口与业务。
- [ ] AC03 · TEST-170-AC03 SV95 · 应用有多个目标和共享依赖，先退役一个目标再申请归档。其余目标不受影响，存在活动引用时拒绝归档，清退完保留可审计历史。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W62/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
