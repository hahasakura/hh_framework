# Agent自检规范

## 退出前

- [ ] 对照 prompt、definition、前置摘要、实际路径清单和 scope 结果，确认既有变更保留。
- [ ] 各 AC、主责场景、复验场景均有正反例和必要的真实环境证据。失败和跳过不算通过。
- [ ] 领域写入验证回滚、同键重放、并发冲突、权限变化和读回。页面保留视口、键盘、拒绝与脱敏截图。
- [ ] 用 template 生成字段结构，核对领取人和 claim_id，填写 sources、revision、run_id、environment、checks。每项保留原命令、状态、整数退出码、真实用例数。逐项对照 tests.json，附 report.md、run.sig，各文件不超过 4 MiB。
- [ ] 独立方核对 proof、运行来源与实际修订，签收后 check 通过。即使 proof 可计算也不代表签收完成。
