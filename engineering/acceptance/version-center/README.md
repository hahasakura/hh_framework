# TASK-V07 版本中心首期四项能力本地验收引擎

本目录提供本地离线、可重复的版本中心端到端验收夹具与受控状态引擎，不访问集群、不写入已签名发行锁。

## 文件

- `version_e2e.py`：双接入方 A（单条使用）与 B（批量使用）与版本治理离线证据的本地契约验收引擎。
- `fixtures/version-center-sample.json`：A/B 共用旧版 SDK、两批次与可控时间、策略例外、候选包、观测窗口、回退/再升级与降级调用方合成夹具。

## 覆盖范围

- API-070 版本登记：不可变、幂等、摘要冲突、未授权/未知应用/BOM 推荐误用等拒绝零写入。
- API-071/072/073：声明、构建、回执录入与混合批次/过期/不健康/回退状态推导。
- API-074：升级任务唯一键、通知丢弃/重复/倒序防回退、周期与发布前核对同一任务。
- API-075：同版本不同能力候选、期限前/有效例外/过期例外/合规修复/未知/显式拒绝与无策略暂停。
- API-076/077/078：受控只读上下文、跨范围拒绝、只读查询不产生写入。
- V3-E06：复用 D01 发行锁与 R07 故障替身契约，记录宿主双副本、治理隔离与恢复补扫。
- V3-D03：复用 `release/rehearsals/compatibility.py` 真实降级阻断与恢复路径。
- V3-G08：复用 V06 批次控制器，验证业务失败/空样本/告警/中断暂停扩批与新鲜完整窗口恢复。

## 运行

```powershell
python -B engineering/checks/V07/check.py
python -B engineering/verify.py V07
```

需要真实 Java 版本治理模块测试与既有 V05 只读页面三视口 Chromium 工作台时，检查器会同时执行 `release/{contracts,tracking,compatibility,receipts,query}` 的 Maven 测试与 `engineering/checks/V05/workbench.py`。

## 限制

本地离线校验不替代集群现场验收；页面采用 V05 现有只读页面和交付截图，未新增写入口或前端实现。证据仅输出脱敏合成数据。
