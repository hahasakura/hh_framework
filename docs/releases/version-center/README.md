# 版本中心首期（V07）交付与验收说明

本目录归档 TASK-V07「验收版本中心首期四项能力」的验收口径、执行环境与脱敏报告。

## 首期四项能力

1. **版本登记与不可变版本历史**：API-070 受控登记，同版异摘要拒绝，登记拒绝不改变受控状态。
2. **兼容检查与候选评估**：API-075 在同版本不同能力下保留混合批次灰度，区分期限前、有效例外、过期例外、合规修复、未知候选与显式拒绝；无有效策略暂停。
3. **升级跟踪与通知收敛**：API-074 通知丢弃/重复/倒序不产生重复任务，策略版本不倒退；周期补扫与发布前核对收敛到同一升级任务；回退后重开、再升级可复用同一升级 ID。
4. **只读查询与页面**：API-076/077/078 独立只读上下文，缺声明/缺构建/缺回执/过期/部分/回退均不标记完成；复用 V05 只读页面与三视口截图，无写入入口。

## 验收范围与真实边界

- 执行环境：Windows 本地离线；不访问 K8s，不接触现场凭据，不修改 `docs/plan/progress.json`。
- 复用上游：D01 发行锁与信任锚验签；V06 `release/rehearsals/compatibility.py`；D03 观测脱敏引擎；R07 故障替身契约结论；V05 只读页面、检查器与真实 Chromium 工作台。
- 真实模块：`release/contracts`、`release/tracking`、`release/compatibility`、`release/receipts`、`release/query` 的 Maven 单元测试在检查器中真实执行；宿主治理隔离与恢复为本地进程内受控时序，不宣称已完成真实集群部署。
- 脱敏：合成证据不包含真实凭据、Cookie、手机号或私钥；敏感值仅使用测试替身并验证零泄漏。

## 运行与证据

```powershell
python docs/plan/plan.py check
python docs/plan/plan.py scope V07 engineering/acceptance/version-center/version_e2e.py engineering/checks/V07/check.py
python -B engineering/verify.py V07
```

`verify.py V07` 自动生成 `.hh-evidence/V07/{result.json,tests.json,report.md}`。当前上游 V05/V06 未正式签收、本卡未领取，本地复核按 `local-only` 记录，不伪造签收链，不代维护人更新进度。

## 限制与后续

- 未在真实 K8s 对两个独立测试接入方部署双副本与故障注入；本卡按无环境授权处理，使用本地受控环境与既有真实模块测试，待具备集群授权后由独立验收补充现场证据。
- 页面未新增实现；三视口键盘、长文、空态与拒绝由 V05 既有真实 Chromium 工作台复核，截图不自行签收。
- 详细实测项与结果见 `acceptance-report.md` 及 `.hh-evidence/V07/`。
