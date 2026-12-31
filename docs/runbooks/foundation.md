# 最小框架与客户工作区验收（F10）

本手册记录 F10「验收最小框架与客户工作区」的本地复核方式：六单元最小制品与版本锁、客户工作区从零复现步骤、拒绝码与证据位置。
所有命令在仓库根目录运行，只读为主；负例仅在临时副本执行。

## 版本锁与框架摘要

- 版本锁：`build/distribution/foundation-package.json`（确定性内容，无时间戳，可复算）。
- 生成/复算：`python -B engineering/acceptance/foundation/rebuild.py --write`（不加参数时只打印不写文件）。
- 六个交付单元按 `build/units/units.json` 登记顺序打包：

| 单元 | 版本来源 | 最小制品模式 | 构建入口 |
| --- | --- | --- | --- |
| contracts | `pom.xml`（hh-parent） | maven-jar | `contracts/pom.xml` |
| framework | `pom.xml`（hh-parent） | maven-jar | `pom.xml` |
| governance | `docs/plan/plan.py` 规则版本 | governance-entry | `engineering/verify.py` |
| release | `pom.xml`（hh-parent） | minimal-contract-sample | `release/pom.xml`（尚未交付，V0.9 前以契约样例打包） |
| server | `pom.xml`（hh-parent） | maven-jar | `platform/runtime/boot/pom.xml` |
| ui | `package.json` | web-workspace | `package.json` |

- 每个单元记录 `version`、`inputsDigest`（登记路径内源文件清单摘要，排除 `target/`、`node_modules/`、`dist/`、`build/distribution/`、`docs/ui/` 等构建产物、原型与归档）、`artifactDigest`（单元产物+版本+模式的最小契约摘要）与整体 `frameworkDigest`。
- 修改任一单元内部文件只会改变该单元的 `inputsDigest`/`artifactDigest`，其余五单元摘要与版本不变；`frameworkDigest` 重新生成。修改后需重新执行 `--write` 更新版本锁。

## 验证入口与复现步骤

```powershell
python -B engineering/verify.py F10            # 统一入口：运行 engineering/checks/F10/check.py 并固化证据
python -B engineering/checks/F10/check.py      # 单独运行（约 80 秒，含真实构建）
cmd /c mvnw.cmd -B verify                      # 根 Maven 自检（本卡未改动 Java 模块）
python -B docs/plan/plan.py check
python -B docs/check_docs.py
```

`check.py` 的真实步骤：

1. **六单元入口真实执行**：`contracts/pom.xml package`、根 `install`（framework）、`platform/runtime/boot/pom.xml package`、`pnpm -r build`（ui，构建后恢复被刷新的 `.umi-production/appData.json` 原字节以保证源码摘要稳定）、`engineering/verify.py --help`（governance）、release 以最小契约样例打包。
2. **客户工作区重建**：在全新临时目录调用只读 hh-cli（`engineering/cli/main.py init-app/compose/check`，以带 PyYAML 与 jsonschema 的 Python 运行）生成 `sample-app`：`apps/sample-app/*`、`foundation/web/core/schema/runtime-config.schema.json`、`workspace.yaml`、`workspace.lock.json`、`generated/{resource-manifest,source-index}.json`。第二次在空目录复用同一 `workspace.lock.json` 重建，字节级一致。
3. **拒绝路径（零覆盖）**：
   - 混入未声明清单：新增 module 引用但未列入 `inputs` → `compose` 退出 2，`INVALID_WORKSPACE` 内 `UNDECLARED_INPUT`（`$.modules[1].manifest`），目录字节不变；
   - 锁漂移：篡改 `workspace.lock.json` 摘要 → `compose` 退出 3 `STALE_LOCK`，`check` 退出 1 `GENERATED_FILE_MISMATCH`，目录字节不变；
   - 篡改框架锁：单元摘要或 `frameworkDigest` 失配 → `ARTIFACT_DIGEST_MISMATCH`/`FRAMEWORK_LOCK_MISMATCH`/`FRAMEWORK_DIGEST_MISMATCH`，不写入 `build/distribution/`；
   - 移除必要能力：缺失 `hh-release-lib`/`release-web` 等登记产物 → `CAPABILITY_MISSING` 并报告消费方（如 `platform-server`）或分发来源；
   - 缺真实数据库迁移记录：`MIGRATION_RECEIPT_MISSING`，不得通过装配门禁（迁移回执取自 H01 真实 PostgreSQL 空库迁移/升级用例的本地证据 `.hh-evidence/H01`）。

## 交付物与证据

- 版本锁：`build/distribution/foundation-package.json`；框架摘要：`frameworkDigest` 字段。
- 复现步骤：即本手册；F01–F09 证据索引由 `rebuild.evidence_index()` 汇总写入 `.hh-evidence/F10/` 的报告。
- 本地复核证据：`.hh-evidence/F10/{result.json,tests.json,report.md}`（required_checks：AC01 AC02 AC03 AC04 V3-G01）。
- 已知限制：release 单元入口 `release/pom.xml` 尚未交付，按任务要求以最小契约样例验证打包，D07 更换为实际发布物；本机 Windows 的 `python` 3.13 缺少 PyYAML/jsonschema，运行 hh-cli 需 `E:\Programs\Python\Python311\python.exe`（已补装 jsonschema 4.26.0）或通过 `HH_F10_PYTHON` 指定；F05 本地证据快照待刷新见 GitHub Issue #51。
