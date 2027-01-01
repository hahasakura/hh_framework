# U11 验收统一工作台

本目录是 TASK-U11 的隔离验收夹具与真实浏览器编排入口，不替代正式前端应用，也不写入正式视觉基准。

## 文件

- `app.html`：隔离验收前端页面（同源登录、个人安全中心、组织与成员、部门上下文、角色授权、审计追溯、主题切换、跨标签页广播），按 PAGE-003/006/009/012 与 API-017/028/034 公开契约实现。
- `workbench.py`：启动随机本地端口的隔离 HTTP 夹具，用真实 Chromium（Playwright）执行三视口关键路径与 V3-A10/V3-G02，并用真实 HTTP 客户端执行 V3-G03，输出 `acceptance-report.json` 与 PNG 截图。

## 真实运行

要求 Python ≥ 3.10、`playwright`、`PIL`、`numpy` 以及真实 Chromium（默认从 PATH 查找 `chromium`，也可用 `HH_CHROMIUM_EXECUTABLE` 指定）。

```bash
python -B engineering/acceptance/ui/workbench.py --output .hh-tmp/U11/workbench
```

隔离夹具使用合成账号与内存状态，每个场景新建服务实例；所有密码均为合成测试值，不包含真实凭据。运行结果只写入指定输出目录。

检查入口：

```bash
python -B engineering/verify.py U11
```

`check.py` 会真实复跑工作台、核对截图文件摘要/PNG 尺寸/用例清单、执行 AC02 视觉放行门禁负例，并通过上游 Vitest 复跑 V3-G03、V3-G02 回归。V3-A10 由工作台的真实浏览器跨标签页场景覆盖；上游 `auth-sdk` 的 v3a10 测试硬编码 `2027-01-01T00:00:00Z` 过期时间，在当前时钟下必然到期，已登记为白名单外限制，不在本卡修改。

## 隔离边界与限制

- 这是隔离合成 HTTP 夹具 + 真实浏览器/HTTP 的本地验收，不连接 K8s 或真实身份后台，不冒充已联调生产后端；真实 S05 `AuditPage` 组件未挂载到可运行路由，审计追溯按 API-034 契约由隔离工作台页面验证。
- 截图仅作为候选验收证据与视觉稳定性审查输入，不写入 `engineering/visual/baselines` 正式视觉基准，也不能自我签收；正式基线审查由独立视觉基准维护人完成。
- 前置任务在本地开发模式下未正式签收，本目录结果仅供本地复核，DONE 状态由独立验收与进度维护人按证据确认。
