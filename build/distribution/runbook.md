# HH 底座发行包运行手册（TASK-D01）

本手册随 `build/distribution/release-lock.json` 锁定的底座发行包一起交付，供离线校验、目标环境差异核对和首次装配使用。包内不包含任何真实凭据。

## 1. 发行锁与包内容

- 发行锁：`release-lock.json`，采用 `RS256-PKCS1v1.5-SHA256` 签署，说明锁定的六单元制品、版本治理库与只读视图、单一后端镜像、Chart、数据库迁移、入口路由、IAM 资源、公开配置模式、资源清单和验证计划。
- 包清单：`MANIFEST.json`，登记包内每个文件的相对路径、字节数和 SHA-256 摘要，并绑定发行锁摘要。
- 包内目录：`units/`（六单元与模块登记）、`release-view/`（只读版本视图）、`chart/`（Helm Chart）、`migrations/`（数据库迁移脚本）、`routes/`（入口路由）、`iam/`（IAM 与访问控制资源）、`config/`（公开配置 Schema 与无凭据样例）、`targets/`（目标环境差异输入）、`resources/resource-manifest.json`（资源清单）、`validation/verification-plan.json`（验证计划）。

## 2. 离线和干净目录校验

1. 将发行包压缩包解压到全新空目录。
2. 使用**包外**信任根（`build/distribution/trust-anchor.json`，仅含公钥）和当前时间执行：

   ```powershell
   python -B engineering/cli/release/main.py verify --package <解压目录> --trust-anchor build/distribution/trust-anchor.json --now 2027-06-01T00:00:00Z
   ```

3. 校验器检查：包内路径安全且无目录越界、无未登记文件、无临时配置、文件摘要与包清单和发行锁一致、锁签名及有效期/撤销状态有效、验证计划字段与制品摘要绑定、公开配置样例符合 Schema、包内无真实凭据。任一失败均以非零退出码阻断发布。
4. 替换制品、漏掉入口、替换锁、同名替换制品、缺失签名、撤销密钥、过期签名、替换目标或配置、混入临时配置、额外未登记包或目录越界均必须阻断。

## 3. 目标环境差异

```powershell
python -B engineering/cli/release/main.py diff --package <解压目录> --trust-anchor build/distribution/trust-anchor.json --target <解压目录>/targets/hh-test.json
```

差异结果列出发行锁默认目标与请求目标之间的字段差异；不修改发行锁，也不覆盖已签批次。若目标与默认环境一致，差异列表为空。

## 4. 版本中心首次装配

首次装配只读取已签名发行锁及其包内只读视图文件，由独立发布流程校验文件摘要与锁签名，不调用尚未启动的版本中心 HTTP 接口：

```powershell
python -B engineering/cli/release/main.py assemble --package <解压目录> --trust-anchor build/distribution/trust-anchor.json --output <装配结果.json>
```

## 5. 新批次与不可覆盖

- 输入不变时重复构建得到相同批次号、相同发行锁字节和相同压缩包摘要。
- 任一输入变化时生成独立批次，新锁记录父摘要 `parentDigest` 指向旧锁摘要，旧锁和旧批次保持原样。
- 已存在的批次文件不可覆盖；使用 `batch` 命令写入相同内容时幂等返回，写入不同内容时以 `BATCH_IMMUTABLE` 和非零退出码拒绝。
- 签名私钥只存在于受控的独立发行流程中，不属于本发行包；本卡使用合成测试密钥验证签名与撤销/过期语义，不代表正式生产信任根。

## 6. 恢复与限制

- 需要回退时保留旧批次和旧锁文件，按验证计划的 `recoveryPath` 执行 `ROLLBACK` 并重新核对目标环境差异。
- 本卡交付可重复发行工具和初始锁，不执行生产发布、不写入正式签收、不修改 `docs/plan/progress.json`；真实签名与生产信任根由后续独立发行流程接入。
