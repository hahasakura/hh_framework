# 首个本地可交付版本（TASK-D07）

本目录记录 TASK-D07「验收首个本地可交付版本」的本地复核说明、检查清单与验收报告。

- [验收报告](acceptance-report.md)
- [验收清单](checklist.md)
- [已知限制与未验证项](known-limitations.md)
- [本地重建与复核说明](rebuild-runbook.md)

本地验收以独立临时空间重建候选最终锁与清洁发行包，不修改已提交旧锁，不修改 `docs/plan/progress.json`；证据保存于 `.hh-evidence/D07/{result.json,tests.json,report.md}`。
