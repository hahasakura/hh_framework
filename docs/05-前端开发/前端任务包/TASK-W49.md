# TASK-W49 应用部署清单

## 1. 任务基本信息

TASK-W49 · HH Deploy Studio · REQ-157 · HDS-31

R3 · 平台负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，需独立复核目标、授权和失败恢复。模型不改变权限。

## 2. 任务目标

按应用标识去重，失败行跳转并返回复检，分开显示运行和配置状态。交付部署清单及修复入口、逐项命令与退出码、受控前后差异和脱敏回执。

## 3. 前置条件

W06、W14、W38、W40、W43 已签收。正式启用后核对直接上游与实际领取记录。定义摘要为 `9febb60dd801299f70bd75d897568b72eb2b85c6156257757501cb9f3fa6220b`。在项目根目录运行 `python docs/plan/plan.py check`、`python docs/plan/plan.py ready`、`python docs/plan/plan.py prompt W49`。核实本人、领取时间、claim_id、工具及环境，未满足即停。

## 4. 最小必要上下文

先读 AGENTS.md 和执行总规范，只补读下列对应段落及直接上游报告结论。

- docs/plan/10.md 的 W49 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W49 行。
- docs/01-产品需求/功能清单.md 的 REQ-157，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-31。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第7节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV61、SV62、SV63，docs/07-测试与验收/测试用例.md 的 TEST-157。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。
- docs/02-UI设计规范/Design-Tokens.md 的映射段、docs/02-UI设计规范/页面详细设计.md 与 docs/05-前端开发/组件接口契约.md 的关联段。

## 5. 文件修改范围

主入口 `engineering/studio/applications/Inventory.tsx`，专用自检 `engineering/checks/W49/check.py`。可写上限为 `engineering/studio/applications/`、`engineering/checks/W49/`。已存在的文件仅增补本卡职责部分。上游输入、计划、基准和其他卡检查器只读。实际工具和全部差异逐路径预检，改名两端均查。

## 6. 已确定的技术方案

复用 React 19、Ant Design Pro v6、Umi Max 4 与 HH 组件。在线访问仅走同源 BFF，输入来自授权投影，切换上下文丢弃旧结果。

应用分组检索、当前运行与候选条件双栏、失败项跳转与返回复检。共享模块不可单独部署。只消费已登记的上游输入，不因本卡引用而扩展授权。

## 7. 详细执行步骤

1. 核对 W06（工作区和依赖列表）、W14（更换后复核）、W38（档案读取与动作授权）、W40（配置工作区）、W43（检测批次与复验） 的签收摘要、输入与限制。记录现有差异并验证工作区归属。
2. 在 `engineering/checks/W49/check.py` 先写失败用例，覆盖“换应用不得串用证据，模块不可单独部署”，固定前后状态。
3. 在 `engineering/studio/applications/Inventory.tsx` 落实本卡交付。按应用标识去重，失败行跳转并返回复检，分开显示运行和配置状态。
4. 独立重建场景，先验证“应用含多个入口、hh-server 启用八模块，按名称和 ID 搜索并刷新”，再按第 13 节逐项验证。保留每个断言的输入与结果。
5. 复核重试、权限变化和无越界写入。更新脱敏材料，按第 12 节运行完整自检。

## 8. 输入输出契约

`授权应用、运行观测和候选检查 → 部署清单及修复入口`。对应页面 —，组件 —。仅为来源关系，未登记的公共 API 与存储变化须先由所有者处理。检查结果与 template 返回的全部验收键一一对应。

## 9. 业务规则

按应用标识去重，失败行跳转并返回复检，分开显示运行和配置状态。授权应用、运行观测和候选检查 → 部署清单及修复入口。换应用不得串用证据，模块不可单独部署。

## 10. 异常与边界条件

真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。 对于“换应用不得串用证据，模块不可单独部署”保留可核对的差异与原因。输入不完整、冲突、过期或权限不足时不作通过结论。结果未知先查原记录。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W49 engineering/studio/applications/Inventory.tsx engineering/checks/W49/check.py
python -B engineering/governance/scope.py W49 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W49
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template W49
~~~

测试数为零、跳过必测或非零退出一律阻止通过。界面在 1440×900、1280×720、390×844 各跑三轮，验证键盘、空集合、拒绝及长文，截图由独立维护人复核。 按 template 归档后运行 `python docs/plan/plan.py proof W49` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-157-AC01 按应用标识去重，失败行跳转并返回复检，分开显示运行和配置状态。
- [ ] AC02 · TEST-157-AC02 换应用不得串用证据，模块不可单独部署。
- [ ] AC03 · TEST-157-AC03 SV61 · 应用含多个入口、hh-server 启用八模块，按名称和 ID 搜索并刷新。按授权应用去重计数，模块不能独立部署，刷新不执行检查。
- [ ] AC04 · TEST-157-AC04 SV62 · 应用 A 运行正常但候选证书缺失，B 尚未安装但配置齐全。A 运行中且配置受阻，B 可完成配置准备。切换后原因、检测和按钮不串用。
- [ ] AC05 · TEST-157-AC05 SV63 · 从清单进入失败字段，修复并复检，返回、交接、重开。选中项保留，新证据解除阻断，能追到交接版本。交接动作不直接执行发布。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W49/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
