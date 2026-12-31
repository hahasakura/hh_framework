# TASK-W09 批次流量

## 1. 任务基本信息

TASK-W09 · HH Deploy Studio · REQ-117 · HDS-05

R2 · 平台负责人 / 前端评审人（决策 / 复核）。推荐 L2，需验证多源输入和状态一致性。模型不改变权限。

## 2. 任务目标

按同一范围去重，分开展示就绪数、实测比例和全切换证据。交付混用和流量覆盖、逐项命令与退出码、受控前后差异和脱敏回执。

## 3. 前置条件

W07、W08 已签收。正式启用后核对直接上游与实际领取记录。定义摘要为 `81567b57d28a6dc883d31eb5fc6d177ad4c01aab5972e6d0d000306f9646d956`。在项目根目录运行 `python docs/plan/plan.py check`、`python docs/plan/plan.py ready`、`python docs/plan/plan.py prompt W09`。核实本人、领取时间、claim_id、工具及环境，未满足即停。

## 4. 最小必要上下文

先读 AGENTS.md 和执行总规范，只补读下列对应段落及直接上游报告结论。

- docs/plan/10.md 的 W09 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W09 行。
- docs/01-产品需求/功能清单.md 的 REQ-117，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-05。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第4节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV09、SV10，docs/07-测试与验收/测试用例.md 的 TEST-117。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。
- docs/02-UI设计规范/Design-Tokens.md 的映射段、docs/02-UI设计规范/页面详细设计.md 与 docs/05-前端开发/组件接口契约.md 的关联段。

## 5. 文件修改范围

主入口 `engineering/studio/traffic/BatchTraffic.tsx`，专用自检 `engineering/checks/W09/check.py`。可写上限为 `engineering/studio/traffic/`、`engineering/checks/W09/`。已存在的文件仅增补本卡职责部分。上游输入、计划、基准和其他卡检查器只读。实际工具和全部差异逐路径预检，改名两端均查。

## 6. 已确定的技术方案

复用 React 19、Ant Design Pro v6、Umi Max 4 与 HH 组件。在线访问仅走同源 BFF，输入来自授权投影，切换上下文丢弃旧结果。

回执去重、流量来源、混用与未测量展示。只消费已登记的上游输入，不因本卡引用而扩展授权。

## 7. 详细执行步骤

1. 核对 W07（拓扑与实例面板）、W08（版本与配置对照） 的签收摘要、输入与限制。记录现有差异并验证工作区归属。
2. 在 `engineering/checks/W09/check.py` 先写失败用例，覆盖“未知不补零，窗口不一致不得归一化”，固定前后状态。
3. 在 `engineering/studio/traffic/BatchTraffic.tsx` 落实本卡交付。按同一范围去重，分开展示就绪数、实测比例和全切换证据。
4. 独立重建场景，先验证“在 双批次样本 `engineering/k8s/receipts/deployment-receipts-sample.json` 的有效期内回放”，再按第 13 节逐项验证。保留每个断言的输入与结果。
5. 复核重试、权限变化和无越界写入。更新脱敏材料，按第 12 节运行完整自检。

## 8. 输入输出契约

`批次回执、窗口与来源 → 混用和流量覆盖`。对应页面 PAGE-027，组件 CMP-007、CMP-009。仅为来源关系，未登记的公共 API 与存储变化须先由所有者处理。检查结果与 template 返回的全部验收键一一对应。

## 9. 业务规则

按同一范围去重，分开展示就绪数、实测比例和全切换证据。批次回执、窗口与来源 → 混用和流量覆盖。未知不补零，窗口不一致不得归一化。

## 10. 异常与边界条件

使用合成样本与获准报告，按授权范围核对结果，未提供的数据显式标为未知。 对于“未知不补零，窗口不一致不得归一化”保留可核对的差异与原因。输入不完整、冲突、过期或权限不足时不作通过结论。结果未知先查原记录。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W09 engineering/studio/traffic/BatchTraffic.tsx engineering/checks/W09/check.py
python -B engineering/governance/scope.py W09 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W09
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template W09
~~~

测试数为零、跳过必测或非零退出一律阻止通过。界面在 1440×900、1280×720、390×844 各跑三轮，验证键盘、空集合、拒绝及长文，截图由独立维护人复核。 按 template 归档后运行 `python docs/plan/plan.py proof W09` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-117-AC01 按同一范围去重，分开展示就绪数、实测比例和全切换证据。
- [ ] AC02 · TEST-117-AC02 未知不补零，窗口不一致不得归一化。
- [ ] AC03 · TEST-117-AC03 SV09 · 在 双批次样本 `engineering/k8s/receipts/deployment-receipts-sample.json` 的有效期内回放。6/6 就绪、70% 与 30%、MIXED、未证明全切换，保留两条来源引用。
- [ ] AC04 · TEST-117-AC04 SV10 · 流量未测、实测零、窗口不同、总量不全分别加载。未测不等于零，不补比例，不以副本数推流量，不宣称已切换。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W09/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
