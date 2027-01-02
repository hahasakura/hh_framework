# TASK-D07 本地交付验收引擎

`delivery.py` 在独立临时目录以当前源码重建候选最终发行锁、清洁解包并验证发行包，再复用上游真实验收模块与受控夹具覆盖任务卡要求的 82 个检查组（AC01-AC04、41 项 V3、OI01-09、EC331、EC332 及 EC332 子场景）。

## 组成

- `delivery.py`：最终锁/包重建、真实上游调用、来源证据汇总与拒绝场景。
- `scenarios.py`：41 项跨模块受控状态机、OIDC 受控 Provider、EC332 专项夹具。
- `fixtures/delivery-ledger.json`：旧版、新版、失配摘要与隔离恢复点的初态事实。
- `../../checks/D07/check.py`：检查器入口，校验全部 required_checks 与 scenario_ids。

## 边界

- 不修改已提交的 `build/distribution/release-lock.json`、`docs/plan/progress.json`。
- 不访问集群、凭据或生产目标；真实上游执行限于本地现有检查与临时目录。
- 当前为 local-only 验收，不伪造正式签收、独立签名或集群回读。
- 中文提交与代码注释；运行：`python -B engineering/verify.py D07`。
