# V06 兼容发布与回退限制演练

本目录保存 V06 的合成演练夹具与只读说明，实际演练入口与判定逻辑位于
`release/rehearsals/compatibility.py`，验证入口为 `engineering/checks/V06/check.py`。

- `fixtures/release-order-sample.json`：A 单条、B 批量、同旧版 SDK、两批次与可控时间的合成夹具；所有标识、版本、记录与时间均为测试数据，不含真实凭据。
- 演练范围：消息/可选字段兼容顺序（服务先兼容 → 消费者双读 → 生产者切换）、扩展/回填/核对/切读/延后收缩、认证按池与客户端分批及规则先观察、已签署计划的基线/候选分批观察与失败暂停、V3-D03 不兼容降级阻断、V3-G08 就绪但业务失败/告警/空样本/观测中断不扩批、EC331 候选版本变化使旧观察失效、EC332 新锁重跑升级与整窗观察且旧批次记录不得放行。
- 见证证据由 `python -B engineering/verify.py V06` 生成至 `.hh-evidence/V06/`；本卡仅做本地复核，不自行签收或修改 `docs/plan/progress.json`。
