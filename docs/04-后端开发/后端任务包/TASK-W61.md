# TASK-W61 部署单元启动停止与重启

## 1. 任务基本信息

TASK-W61 · HH Deploy Studio · REQ-169 · HDS-43

R3 · 发布负责人 / 独立安全复核人（决策 / 复核）。推荐 L3，独立核对授权和失败恢复。

## 2. 任务目标

在唯一部署 CLI 内扩展固定运维意图，预览共享影响，执行排空、恢复或滚动替换并读回。交付受理、步骤和健康回执及脱敏证据。

## 3. 前置条件

W19、W31、W54、W55、W57 已签收。正式启用并核对本人领取、claim_id、时间、工具和环境。定义摘要为 `5a42526cfec17b1e0d6b85634c87e598c709f2eb5317aa1815bffb5b21303dc8`。运行 python docs/plan/plan.py check、ready 和 prompt W61，未满足即停。

## 4. 最小必要上下文

按 AGENTS.md 及执行总规范核对以下段落和直接上游报告结论。
- docs/plan/10.md 的 W61 段及 docs/06-执行计划/HH-Deploy-Studio-开发任务拆分.md 的 W61 行。
- docs/01-产品需求/功能清单.md 的 REQ-169，docs/01-产品需求/HH-Deploy-Studio-PRD.md 的 HDS-43。
- docs/03-系统架构/HH-Deploy-Studio-技术架构设计.md 的 架构第1节、架构第2节、架构第10节。
- docs/07-测试与验收/HH-Deploy-Studio-验收矩阵.md 的 SV90、SV91、SV92，docs/07-测试与验收/测试用例.md 的 TEST-169。
- docs/03-系统架构/V3.3.5正式冻结基线候选.md 的签收规则及 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

## 5. 文件修改范围

主入口 `engineering/studio/app-center/w61/operations.py`，自检 `engineering/checks/W61/check.py`。可写上限为 `engineering/studio/app-center/w61/`、`engineering/cli/deploy/operations.py`、`engineering/cli/deploy/apply.py`、`engineering/checks/W61/`。保留其他修改，其余上游与计划只读。

## 6. 已确定的技术方案

复用受控工程工具及公开端口。写入经过所属聚合和本域事务，目标变更仅经唯一部署 CLI。在唯一部署 CLI 内扩展固定运维意图，预览共享影响，执行排空、恢复或滚动替换并读回。

## 7. 详细执行步骤

1. 核对 W19、W31、W54、W55、W57 的签收与输入，固定基线及授权范围。
2. 先写失败用例，验证“拒绝模块级启停和未知归属，禁止直接操作数据库或绕过锁”。
3. 在 `engineering/studio/app-center/w61/operations.py` 实现本卡契约。在唯一部署 CLI 内扩展固定运维意图，预览共享影响，执行排空、恢复或滚动替换并读回。
4. 逐项验证 SV90、SV91、SV92，记录前后差异、回执与退出码。
5. 复核实际差异和第 13 节必测项，提交独立验收。

## 8. 输入输出契约

`目标安装、独立部署单元、原状态及批准意图 → 受理、步骤和健康回执`。按目标和请求标识核对来源。缺少公共契约先由所有者处理，不自行扩权。

## 9. 业务规则

在唯一部署 CLI 内扩展固定运维意图，预览共享影响，执行排空、恢复或滚动替换并读回。目标安装、独立部署单元、原状态及批准意图 → 受理、步骤和健康回执。拒绝模块级启停和未知归属，禁止直接操作数据库或绕过锁。

## 10. 异常与边界条件

拒绝模块级启停和未知归属，禁止直接操作数据库或绕过锁。状态未知先查原操作，输入漂移重新预览，缺少现场授权不得以模拟结果替代。

## 11. 禁止事项

不得修改无关依赖、伪造结果、改写进度或上游基准。禁止读取真实私钥、泄漏凭据、绕过同源授权或另建集群写入通道。禁止自批与自动启动后继。

## 12. 自检步骤

先检查身份与实际授权。将 $env:HH_ACTOR 核实为登记执行人后执行。以下 scope 为路径样例，应追加全部真实路径并按实际工具补齐 F03 参数。verify 在本卡检查器实现后执行。

~~~powershell
python docs/plan/plan.py scope W61 engineering/studio/app-center/w61/operations.py engineering/cli/deploy/operations.py engineering/cli/deploy/apply.py engineering/checks/W61/check.py
python -B engineering/governance/scope.py W61 --actor $env:HH_ACTOR --tool edit --tool test --environment local
python engineering/verify.py W61
python docs/plan/plan.py check
python docs/plan/plan.py template W61
~~~

测试数为零、跳过必测或非零退出一律阻止通过。 按 template 归档后运行 `python docs/plan/plan.py proof W61` 核对摘要，不能替代验签。

## 13. 验收清单

- [ ] AC01 · TEST-169-AC01 SV90 · 选择内置 iam、共享入口或外部控制器管理的对象请求停止。模块与外部资源拒绝，共享宿主需完整影响预览及独立批准，拒绝时零写入。
- [ ] AC02 · TEST-169-AC02 SV91 · 获准停止独立单元、重复停止，再按原记录启动。先排空再停止，重复请求幂等，按确认的副本与配置恢复，数据卷和迁移记录不变。
- [ ] AC03 · TEST-169-AC03 SV92 · 滚动重启中探测失败、响应丢失并与升级并发。禁止并发写，失败暂停并保留可用副本，断线先对账，不能盲目重启。

## 14. 失败处理

先停受影响操作，标明失败键、输入快照与恢复条件。仅修复本卡授权差异，保留现场和其他修改。迁移只向前修复。授权或契约变化交维护人复核，恢复后重验全部受影响项。

## 15. 交付报告

按统一模板报告执行人与修订、环境授权、文件差异、契约影响、逐项测试数和退出码、未验证项、风险及恢复说明。将 result.json、report.md、tests.json 放入 `.hh-evidence/W61/`，由独立验证方和审批方提供 run.sig 与 approval.sig。执行人不得登记验收，R2/R3 决策人与复核人分离。
