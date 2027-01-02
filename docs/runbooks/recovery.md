# 备份与独立恢复演练手册（D04）

本手册对应本地/隔离夹具中的合成数据恢复演练，不连接真实生产集群、不使用真实用户数据；未演练的环境与目标必须保持“未验证”。

## 1. 备份

- 备份对象：数据库导出（账号、审计事件、权限）、附件文件、资源版本清单；使用合成样本。
- 指定显式版本与数据时间点：
  `python engineering/k8s/recovery/restore.py --backup <backup-dir> --target <isolated-target-dir> --source <source-dir>`
- 备份目录生成 `manifest.json`，记录文件 SHA-256、账号/审计计数与数据时间点（`data_timestamp`）。

## 2. 恢复到隔离目标

- 目标必须是不存在或空目录；已占用目标会被阻断（`TARGET_OCCUPIED`），不会覆盖源库或现有目录。
- 恢复前先校验备份清单与全部文件摘要，损坏副本返回 `BACKUP_CORRUPT` 并阻断，不写入目标。
- 恢复后复核账号可登录、既有审计事件和附件可读、附件摘要与计数一致、权限快照存在；报告记录真实恢复时长（`duration_ms`/`rto_ms`）、数据时间点与 `rpo_seconds`。
- 校验源环境前后摘要不变（`source_unchanged=true`）。

## 3. 限制与未验证项

- 真实 V07 中断与恢复演练不在本卡范围，需单独演练。
- 任何未实际演练的恢复目标由 `--unverified-target` 显式列出并在报告中标记为 `UNVERIFIED`，不得记为已验证。
- 本演练仅证明隔离夹具下的恢复流程、一致性核验与阻断行为，不代表生产 RPO/RTO 承诺。
