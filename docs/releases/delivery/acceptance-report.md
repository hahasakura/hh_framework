# TASK-D07 首个本地可交付版本验收报告（本地复核版）

- 任务：TASK-D07 验收首个本地可交付版本
- 基线/分支：`origin/main` `5404aff`，分支 `feat/d07-local-delivery-acceptance`
- 边界：本地离线复核；不访问集群或凭据，不伪造签收，不修改 `docs/plan/progress.json`；**不宣称正式签收**。

## 交付物

- `engineering/acceptance/delivery/delivery.py`：最终锁/清洁包重建、真实上游复核、来源证据、拒绝场景
- `engineering/acceptance/delivery/scenarios.py`：41 项跨模块受控场景、OIDC 受控 Provider、EC332 专项夹具
- `engineering/acceptance/delivery/fixtures/delivery-ledger.json`：旧版、新版、失配摘要与隔离恢复点事实
- `engineering/acceptance/delivery/README.md`
- `engineering/checks/D07/check.py`
- `docs/releases/delivery/{README.md,acceptance-report.md,checklist.md,known-limitations.md,rebuild-runbook.md}`

## 验收方法

1. 在独立临时空间由当前源码重建候选最终发行锁（绑定旧锁父摘要、使用 D01 合成测试密钥），保持已提交旧锁 `d01-c80134340d0d84a5`（110 个文件）字节不变；清洁解包并验证 111 个候选包文件。
2. 真实执行上游本地模块：V07 版本中心引擎（18 项）、V06 兼容发布检查（23 项）、D03 可观测性检查（25 项）、F13 受保护规则检查、扩展同步检查（24 项）、G01 外层工作区检查（4 项）、D05 回退/向前修复自检（3 项）、D06 容量预算自检与场景。
3. 运行 41 项 V3 跨模块演练、OI01-OI09 OIDC 协议矩阵（发现/JWKS/授权/PKCE/令牌/userinfo/刷新/机器令牌/撤销/退出）、EC331 主线逐项核对（X01 不阻塞）与 EC332 20 张来源卡 + D07 来源证据/最终锁/失配拒绝场景。

## 实测结果

最终命令：`python -B engineering/verify.py D07`（退出码 0，`local-only D07 215 passed`，约 1 分钟）。

- 85 个必需检查组全部通过：AC01-AC04（每项 4-6 个用例）、41 项 V3 演练、OI01-OI09、EC331、EC332 及全部 EC332 子场景（`scenario_ids` 精确匹配）。
- 候选最终锁由当前源码重建并校验签名；旧锁保持字节不变，父摘要链指向旧锁；清洁重建、旧版升级、独立安装/断点/并发恢复受控状态机通过。
- 来源证据覆盖 20 张 EC332 来源卡全部场景并绑定最终锁；缺来源卡、缺场景、失配摘要、复用历史/旧锁证据、替换制品均被拒绝且零写入。
- 41 项跨模块演练全部出具实测记录；OI 协议正反例全部拒绝越权/无效参数。

## 未验证项与限制

见 [known-limitations.md](known-limitations.md)：真实集群安装/升级回读、K09/P15/P13 集群复跑、上游正式独立签收均未执行；已提交旧锁与当前源码不一致，候选最终锁仅在隔离临时空间生成，正式发布前需由发布负责人重建并独立签署。当前为本地受控验收，**不宣称正式签收**。
