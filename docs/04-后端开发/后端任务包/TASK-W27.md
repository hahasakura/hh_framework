# TASK-W27 发行与兼容验证

## 1. 任务基本信息

TASK-W27 · HH Deploy Studio · REQ-135 · HDS-18

R3 · 发布负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，需独立复核目标、授权和失败恢复。模型不改变权限。

## 2. 任务目标

核验制品来源、升级失败恢复、卸载范围与离线导入限制。交付工具发行包及兼容表、逐项命令与退出码、受控前后差异和脱敏回执。

## 3. 前置条件

W26、X02 已签收。正式启用后核对直接上游与实际领取记录。定义摘要为 `6babe89317da6378d181fd8d9bde28225a508403abe79db7eef9e350ff8954da`。在项目根目录运行 `python docs/plan/plan.py check`、`python docs/plan/plan.py ready`、`python docs/plan/plan.py prompt W27`。核实本人、领取时间、claim_id、工具及环境，未满足即停。

## 4. 最小必要上下文

先读 AGENTS.md 和执行总规范，只补读下列对应段落及直接上游报告结论。

- docs/plan/10.md 的 W27 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W27 行。
- docs/01-产品需求/功能清单.md 的 REQ-135，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-18。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第3节、架构第9节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV29，docs/07-测试与验收/测试用例.md 的 TEST-135。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/distribution/compatibility.py`，专用自检 `engineering/checks/W27/check.py`。可写上限为 `engineering/studio/distribution/`、`engineering/checks/W27/`。已存在的文件仅增补本卡职责部分。上游输入、计划、基准和其他卡检查器只读。实际工具和全部差异逐路径预检，改名两端均查。

## 6. 已确定的技术方案

沿用工程工具与受控端口。业务写入须经过所属聚合和本域事务，禁止跨域查询。部署写入只经已批准的唯一 CLI。

固定支持平台、制品校验、兼容表、安装升级和卸载回退。若复用 X02，单独核对适用范围。只消费已登记的上游输入，不因本卡引用而扩展授权。

## 7. 详细执行步骤

1. 核对 W26（受控准备）、X02 的签收摘要、输入与限制。记录现有差异并验证工作区归属。
2. 在 `engineering/checks/W27/check.py` 先写失败用例，覆盖“不兼容或损坏制品停止安装，保留项目与独立证据”，固定前后状态。
3. 在 `engineering/studio/distribution/compatibility.py` 落实本卡交付。核验制品来源、升级失败恢复、卸载范围与离线导入限制。
4. 独立重建场景，先验证“对支持组合演练干净安装、升级失败恢复、卸载和不兼容报告读取”，再按第 13 节逐项验证。保留每个断言的输入与结果。
5. 复核重试、权限变化和无越界写入。更新脱敏材料，按第 12 节运行完整自检。

## 8. 输入输出契约

`发行索引、支持组合和旧记录 → 工具发行包及兼容表`。对应页面 —，组件 —。仅为来源关系，未登记的公共 API 与存储变化须先由所有者处理。检查结果与 template 返回的全部验收键一一对应。

## 9. 业务规则

核验制品来源、升级失败恢复、卸载范围与离线导入限制。发行索引、支持组合和旧记录 → 工具发行包及兼容表。不兼容或损坏制品停止安装，保留项目与独立证据。

## 10. 异常与边界条件

真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。 对于“不兼容或损坏制品停止安装，保留项目与独立证据”保留可核对的差异与原因。输入不完整、冲突、过期或权限不足时不作通过结论。结果未知先查原记录。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W27 engineering/studio/distribution/compatibility.py engineering/checks/W27/check.py
python -B engineering/governance/scope.py W27 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W27
python docs/plan/plan.py check
python docs/plan/plan.py template W27
~~~

测试数为零、跳过必测或非零退出一律阻止通过。 按 template 归档后运行 `python docs/plan/plan.py proof W27` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-135-AC01 核验制品来源、升级失败恢复、卸载范围与离线导入限制。
- [ ] AC02 · TEST-135-AC02 不兼容或损坏制品停止安装，保留项目与独立证据。
- [ ] AC03 · TEST-135-AC03 SV29 · 对支持组合演练干净安装、升级失败恢复、卸载和不兼容报告读取。旧工具可恢复，项目与独立证据保留，兼容表与实际演练对应。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W27/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
