# U11 验收统一工作台验收报告

## 任务与修订

- 任务卡：TASK-U11「验收统一工作台」，REQ-050 / FR-49，V0.4，R1。
- 定义摘要：`f2e349f1b371fb545eac566c393999c443e9fd85b6f65a5d4c99a25233e39f67`。
- 状态：本地开发模式验收（前置 U07/U08/U10/P14/P16/S05 尚未正式签收，本地复核不替代独立签收）。
- 执行角色：前端负责人（执行）/ 模块评审人（复核，尚未签收）。
- 不修改 `docs/plan/progress.json`、不写正式视觉基准、不提交敏感信息。

## 完成内容

- `engineering/acceptance/ui/app.html`：隔离验收工作台页面，覆盖运行配置校验、同源登录、个人安全中心、组织与成员（空集合、200 字错误、长部门名、双击防重）、部门编辑上下文、角色授权预览/应用、审计追溯、主题切换、跨标签页上下文广播与迟到响应丢弃。
- `engineering/acceptance/ui/workbench.py`：随机端口隔离 HTTP 夹具 + 真实 Chromium（Playwright）三视口与独立场景编排，输出脱敏 `acceptance-report.json` 与 PNG 截图。
- `engineering/checks/U11/check.py`：真实复跑工作台、逐项核对报告/截图摘要与 PNG 尺寸、AC02 放行门禁负例、上游 Vitest（V3-G03/V3-G02）回归，最终输出 verify 兼容信封。V3-A10 由工作台的真实浏览器跨标签页场景覆盖，未修改白名单外且已到期的上游 auth-sdk 定时测试（见 `U11-issues.md` U11-I06）。
- `engineering/acceptance/ui/README.md`、本报告、`U11-issues.md`、`U11-visual-review.md` 与 `docs/design/screenshots/U11/` 真实截图。

## 环境与工具

- 执行环境：Linux 云主机，Python 3.12.11，Chromium `146.0.7680.31`，Playwright/Pillow/numpy 真实安装；Node v22.24.0 + pnpm 工作区依赖已按 `pnpm-lock.yaml` 安装。
- 隔离夹具为 Python `ThreadingHTTPServer`，仅监听 `127.0.0.1` 随机端口；测试账号与密码均为合成值。

## 真实命令与结果

| 命令 | 结果 |
| --- | --- |
| `python -B engineering/acceptance/ui/workbench.py --output /home/user/u11-work/workbench` | 退出码 0；工作台用例 **190/190** 通过（AC01 171、V3-A10 6、V3-G02 6、V3-G03 7）；真实截图 58 张；无错误 |
| `python -B engineering/verify.py U11` | 见 `.hh-evidence/U11/result.json` 与 `report.md`（最终复核以该证据为准） |
| `python -B docs/plan/plan.py check` | V3.3.5 结构与登记检查通过 |
| `python -B docs/plan/plan.py scope U11 <全部变更路径>` | 路径预检通过 |

工作台真实运行环境记录：`app.html` 制品 SHA-256 `17a1a2d959af4bee42990c6eb44263f83c848ab44869a6c71f9b83757443912a`（43,689 字节），Chromium `146.0.7680.31`。

## 验收清单对照

### AC01 · TEST-050-AC01

- 普通成员登录后默认进入本人安全中心（subject `u-member`），无管理导航；直接访问管理页显示拒绝面板并携带 `request_id`，直接调用 `GET /v1/directory/members` 返回 403 `FORBIDDEN` 且有独立请求号。
- 三视口 `1440×900`、`1280×720`、`390×844` 各自执行完整关键路径：真实登录 → 空集合 → 触发 200 字错误（精确 200 字，零写入）→ 长部门名“企业数字化转型与全球供应链协同运营管理中心（华东区域事业部）”+ 双击创建（仅 1 次 POST、仅新增 1 名成员）→ 成员授权前后切换端 → 管理员撤销 → 成员旧标签页刷新后 UI 与服务端 API 403 一致且安全中心仍可访问。
- 每视口 17 张真实 PNG（15 个关键状态 + 2 张稳定性复拍），每状态检查无横向溢出、控件可访问名称；键盘 Tab 遍历 8 个焦点均可见 3px outline。
- 双端主题：管理端切换深色后个人安全中心计算背景与 CSS 变量一致，切回浅色计算背景变化；主题状态通过服务端偏好保存。
- 审计追溯：在管理工作台审计页按请求号读回首次管理员激活 `req-U11-BOOTSTRAP-0001`、授权 `grant.apply`、撤权 `grant.revoke` 与撤权后拒绝 `directory.members.read` / `REJECTED`，并核对全量事件列表。

### AC02 · TEST-050-AC02

- `check.py` 实现 `evaluate_release_gate`：缺少基准审查 → `BASELINE_REVIEW_MISSING`；缺少授权反例 → `AUTH_NEGATIVE_MISSING`；存在未说明视觉差异 → `UNEXPLAINED_VISUAL_DIFF`，任一情况均不放行。
- 工作台报告 `visualReview` 提供候选稳定性审查记录与授权反例聚合；三视口双次截图摘要全部一致（`unexplainedVisualDiffs=[]`）。
- 负例与完整报告放行均在 check.py 中真实执行。正式视觉基准审查仍需独立维护人签收，本卡不自我批准。

### V3-A10

- 两标签页同号资源 `dept-001`：页 1 初始显示甲租户“甲租户研发中心”（T1 v1），页 2 切换乙租户后显示“乙租户市场中心”（T2 v2）并广播上下文。
- 页 1 发起慢读取后收到迟到的旧响应，界面标记 `data-discarded="true"`，不显示乙租户数据。
- 页 1 提交旧表单携带 `T1:1`，服务端返回 409 `CONTEXT_STALE`（请求号如 `req-U11-000017`），甲乙租户部门名称与版本均保持原值，零跨租户写入；页 2 不显示甲租户数据。

### V3-G02

- 同一 `app.html` 制品（SHA-256 `17a1a2d959af4bee42990c6eb44263f83c848ab44869a6c71f9b83757443912a`，43,689 字节）部署到 a/b 两个隔离配置，文档响应摘要相同；配置版本 `2027.01.01-a` 与 `2027.01.01-b` 可追溯到不同配置摘要与页面显示。
- 配置摘要：a `abd5013e1f3c…`、b `d11646866596…`、a-ext `4b12772d978b…`、a-unknown `78486b285585…`。
- 注入外域 `entryOrigin=https://evil.example/login` 被拒绝为 `EXTERNAL_ORIGIN`；注入未知键 `debugMode` 被拒绝为 `UNKNOWN_CONFIG_KEY`；两类非法配置均只渲染配置拒绝提示，未渲染登录表单，网络记录中无 `/v1/auth/login`、`/v1/session` 或外域请求。

### V3-G03

- 初始 `app-demo` 版本 1、1 个接口、角色快照为 `u-admin/role-admin` 与 `u-admin2/role-admin`，授权数 2。
- 篡改路径 → 409 `PLAN_TAMPERED` 零写；换操作者 admin2 → 403 `PREVIEW_ACTOR_MISMATCH` 零写；ttl 1ms 过期计划 → 410 `PREVIEW_EXPIRED` 零写；并发两线程同合法计划 → 仅一个 200、另一个 409 `PREVIEW_USED`，版本仅 +1，接口仅新增 1 次。
- 丢失回执：`X-HH-Drop-Receipt: 1` 断开连接后同 `Idempotency-Key` 重试返回 `Idempotency-Replayed: true` 与原结果，最终版本 3、`POST /v1/reports/export` 与 `GET /v1/audit/export` 各仅 1 次、成功审计仅 2 条、角色快照始终不变且无新增授权。
- 报告保留脱敏差异、版本、角色快照和回执。

## 证据与限制

- 真实运行报告由工作台输出，经 `check.py` 复跑核对；最终 verify 证据为 `.hh-evidence/U11/result.json`、`report.md`、`tests.json`，交付截图位于 `docs/design/screenshots/U11/`。
- 未验证项与原因：隔离夹具未连接真实 K8s/身份后端，未与前端口头 BFF 进程联调；真实 S05 `AuditPage` 未挂载到运行路由，审计追溯按 API-034 契约由隔离工作台页面验证；正式视觉基准未写入，需要独立视觉基准维护人与模块评审人签收；上游 auth-sdk 的 v3a10 测试因硬编码过期时间在当前时钟下失败，属白名单外上游问题，已登记 U11-I06，不修改上游测试。
- 回退路径：仅撤回本卡在 `engineering/acceptance/ui/`、`engineering/checks/U11/`、`docs/design/` 的增补即可，不影响其他源码、迁移或登记。
- 当前状态：本地验收通过，可提请复核；不自行更新进度、不启动下一张卡。
