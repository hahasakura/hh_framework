# TASK-V07 验收报告（本地复核版）

- 任务：TASK-V07 验收版本中心首期四项能力（REQ-086 / FR-81）
- 执行环境：Windows 本地离线，PowerShell 7.6.4，Python 3.13.16，Node.js 22，真实 Chromium 156.0.8078.4（Playwright 1.64 驱动）
- 证据边界：不访问集群、不伪造签收、不修改 `docs/plan/progress.json`；仅写入 `.hh-evidence/V07/{result.json,tests.json,report.md}`
- 修订记录：V07 本地验收首次实现与复核（分支 `feat/v07-version-center-acceptance`，基 `origin/main` `36d41ea`，实现提交后以 Git 记录为准）

## 交付物

- `engineering/acceptance/version-center/version_e2e.py`：双接入方端到端受控引擎与场景执行
- `engineering/acceptance/version-center/fixtures/version-center-sample.json`：合成夹具
- `engineering/acceptance/version-center/README.md`：运行说明与限制
- `engineering/checks/V07/check.py`：检查器（组合离线引擎、真实 Java 模块测试、真实 Chromium 只读页工作台）
- `docs/releases/version-center/README.md`、`acceptance-report.md`：交付与验收说明

## 实测结果

最终命令：`python -B engineering/verify.py V07`（退出码 0，`local-only V07 20 passed`，约 117 秒）。检查器输出 7 个必需检查组共 20 个用例全部通过；其中 V3-E06 额外包含 5 个真实 Java 版本治理模块 Maven 测试（contracts 9、tracking 2、compatibility 2、receipts 9、query 13，共 35 个测试、0 失败），AC01 额外包含既有 V05 只读页面真实 Chromium 三视口工作台 113 个浏览器用例（98+15 全部通过）、39 张截图与三视口（1440x900、1280x720、390x844）校验，且无写入入口、空态、拒绝、长文与键盘场景全部通过。

| 验收项 | 场景 | 命令 | 用例数 | 预期与实测 |
| --- | --- | --- | --- | --- |
| AC01 | API-070 不可变/幂等/拒绝零写入；A 单条、B 批量贯通 API-070~078；只读页三视口 | `python -B engineering/verify.py V07` | 4 组内用例（+113 浏览器用例） | 预期通过；实测全部 passed，退出码 0 |
| AC02 | 成功构建/部分升级/仅关闭高风险能力/过期回执/回退均不算完成；无有效策略暂停；回退后重开再升级同一任务 | 同上 | 3 | 预期通过；实测全部 passed |
| V3-E06 | 唯一运行镜像、八模块与发行锁/矩阵一致；双副本宿主治理隔离既有访问继续、发布暂停与恢复补扫；R07 对照；证据脱敏；真实 Java 模块 Maven 测试 35 项 | 同上 | 5（含 35 Java 测试） | 预期通过；实测全部 passed，Maven 0 失败 |
| V3-D01 | 丢弃/重复/倒序通知后周期与发布前核对仅单任务、策略不倒退 | 同上 | 2 | 预期通过；实测全部 passed |
| V3-D02 | 同版本混合批次保留灰度、到期例外拦截受影响候选、合规修复/未受影响继续允许、未知/显式拒绝/无策略暂停 | 同上 | 2 | 预期通过；实测全部 passed |
| V3-D03 | 新客户端活跃时阻断降级并列调用方与关闭新特性/向前修复；排空后允许且状态不变 | 同上 | 2 | 预期通过；实测全部 passed |
| V3-G08 | 就绪但业务失败/空样本/告警/观测中断暂停扩批；恢复需新鲜完整窗口并保留基线/窗口/样本/判定/版本回执 | 同上 | 2 | 预期通过；实测全部 passed |

## 未验证项与风险

- 未在真实 K8s 集群部署两个测试接入方与执行故障注入：本环境无集群授权，按任务卡“无环境授权不接触现场”仅做本地离线与既有真实模块测试。
- 页面验证复用 V05 现有只读页面、交付截图与真实浏览器工作台，未新增前端代码；截图和独立签收仍由独立验收方执行。
- 正式 `plan.py template V07` / `proof V07` 依赖 V05/V06 签收与正式领取链；当前历史版本为 `local-only`，不宣称正式签收或放行下游。
