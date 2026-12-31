# K10 验收本地 K8s 最小发布本地实测

本地 K8s 受控实测记录。入口为 `HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K10/check.py --screenshot-dir .hh-evidence/K10/screenshots`（等价于 `python -B -m engineering.acceptance.k8s.smoke`）。最近一次运行退出 0，**18 项通过**（AC01 5、AC02 5、AC03 4、V3-G02 4；其中 AC03 与 V3-G02 共用同一组 4 个配置与制品摘要用例，不重复计数为 14 个独立场景）。未输出 kubeconfig、节点口令、数据库口令、私钥或 Secret 值；集群 UID 仅以哈希 `sha256:562be09d9d1614c6` 记录。

## 配置入口与实现文件

- `engineering/acceptance/k8s/smoke.py`：K10 主验收脚本与测试夹具。
  - **基础发布**：调用 K09 `engineering/cli/deploy/apply.py` 在 `hh-dev` 创建一份 `installId=k10-<6hex>` 的最小发布（1 副本、readiness-timeout 300s、`configVersion=k10-base-<suffix>`、`probeRef=k10-probe-<suffix>`），读取 state 与合成激活记录（`enabled:false, adminGranted:false, adapter:"synthetic", controlledEntry:"synthetic-disabled"`），并执行 K09 verify。K09 基础能力与后续身份/激活保持分离展示。
  - **固定前端制品**：读取 `applications/sandbox-web/dist`（37 个文件、2,561,019 字节）计算 `static_digest`，与 K04 约定值 `sha256:3aba0f041a7f8e1ca96303368057f10d28c13a52a1f28b47361433968f7db2d0` 一致；把文本文件按 700,000 字节上限（预留 40KB 余量）拆分为 4 个 ConfigMap 分片 `k10-<suffix>-seed-{0..3}`（首片附 `manifest.tsv`），每个前端 Pod 的 initContainer `static-seed`（nginx 镜像）按 manifest 还原到 emptyDir `/html`，主容器 nginx 只读挂载 `/usr/share/nginx/html`。该方式满足命名空间 PodSecurity baseline，无需 hostPath、节点 SSH 或额外镜像构建；对象应用使用 `kubectl apply --server-side --force-conflicts`，避免大 ConfigMap 触发 `last-applied-configuration` 256KiB 注解限制。
  - **隔离配置与入口**：四个独立 runtime-config ConfigMap 分别挂载 `runtime-config.json`：`a`（`apiBase="/"`、`configVersion=k10-a-<suffix>`）、`b`（`apiBase="/api"`、`probeRefresh:true`）、`ext`（外域 `apiBase=https://evil.example.com`）、`unknown`（多出 `unexpectedKey`）。每个槽位独立 Deployment/Service/Ingress，nginx ConfigMap 代理 `/v1/` 与 `/api/v1/`（重写到后端 `/v1/`）并注入 `X-Probe-Ref`；TLS Secret 由本次自建 CA 签发含四个 nip.io SAN 的叶证书，入口为 ingress-nginx HTTPS NodePort `30290`，不依赖端口转发或 Helm 渲染。
  - **真实浏览器**：调用 `engineering/acceptance/k8s/browser_probe.py`（Playwright Chromium，自动兼容本地 ms-playwright 浏览器版本目录，显式禁用环境代理，忽略仅本地测试证书告警），通过 HTTPS 访问 `a`（1440×900、1280×720、390×844）、`b`（1440×900、390×844）、以及 `ext`/`unknown`（1280×720）；收集 DOM、可见输入框长文填充、Tab 键盘焦点、页面横向溢出、请求/响应网络记录、资源体 SHA-256 与截图；严格 TLS 与后端摘要/请求编号由 Python `ssl` 客户端另行校验。
  - **漂移与重建**：验证过期/篡改计划、另一空间标识、受保护命名空间、其他命名空间指纹不变；删除 server 与前端 A Pod 后等待新 UID 就绪，复查迁移台账仍 1 行、K09 verify 与浏览器仍返回 0.1.0/READY/UP 且请求编号在页面可见。
  - **清理**：finally 按标签删除本次资源（Deployment/Service/ConfigMap/Ingress/Secret），`DROP SCHEMA IF EXISTS hh_k09_demo CASCADE`，保留 `hh-dev` 原 postgres 与前序资源。
- `engineering/acceptance/k8s/browser_probe.py`：Playwright 浏览器探测，输出配置门禁、DOM、网络与截图证据。
- `engineering/acceptance/{__init__.py,k8s/__init__.py}` 与 `engineering/checks/K10/{__init__.py,check.py}`：包初始化与薄入口。
- 本卡未修改 K04/K09 上游实现、Chart、数据库迁移、公共契约或 `applications/sandbox-web` 源码。

## 实测结果（2026-12-31，installId `k10-98b1bf`）

- **AC01 真实浏览器、响应式与恢复（5 项）**
  - `base-install-and-activation-separated`：基础发布 planDigest `sha256:052336d7…`；回执 staticDigest `sha256:41772b97…`、configDigest `sha256:f3c6b725…`、runtimeDigest `sha256:5a1541b6…`、version `0.1.0`、instances 1、modules `["boot","probe"]`、verified true；verify 退出 0（0.1.0、READY、UP、page 200、routeChecked true）；激活 `enabled=false, adminGranted=false, adapter=synthetic, controlledEntry=synthetic-disabled`。
  - `real-browser-https-frontend-backend`：入口 `https://k10-a-98b1bf.192.168.213.133.nip.io:30290/`；浏览器 Chromium 156.0.8078.4 headless；严格 TLS TLSv1.3 / TLS_AES_256_GCM_SHA384，证书 `2c6a2177…`，hostname_verified true；HTTPS 后端 `/v1/version` 返回 0.1.0、摘要 `sha256:5a1541b6…`，响应头与 body request_id 一致（`ed3e9089…`）；浏览器内版本/摘要/请求编号与页面显示一致，配置版本 `k10-a-98b1bf` 可见。
  - `responsive-keyboard-overflow-screenshots`：7 张截图齐全（见下），1440×900/1280×720/390×844 均无页面横向溢出，Tab 键盘焦点顺序含可交互控件，可见输入框填充 40 字符备注成功。
  - `plan-drift-and-target-guards-captured`：旧/篡改/目标漂移/防保护空间均被拒绝，受影响资源与 state 未被改动；其他命名空间指纹在守卫前后一致。
  - `pod-replacement-preserves-data-and-service`：删除 server 与前端 A Pod 后均重建为新 UID；迁移台账 `before=1, after=1`；K09 verify 退出 0（verified true）；替换后浏览器页面仍为 0.1.0/READY/UP，请求编号可见，摘要与运行时一致。
- **AC02 真实集群入口、网络与边界（5 项）**
  - `live-cluster-ingress-tls-dns-endpoints`：真实 `hh-dev` 前端 4 个 Pod/Deployment、4 个 Service/Ingress，server 1 副本与稳定 Endpoint；ingress-nginx controller 就绪，HTTPS NodePort 30290、HTTP 32254；不是端口转发、不是 Helm 渲染、不是模拟响应。
  - `browser-network-real-backend-not-mocked`：浏览器网络记录显示经 `https://k10-a-…:30290/` 加载静态资源与 `/runtime-config.json`，并请求 `/v1/version`、`/v1/health/ready`、`/v1/health/live` 均 200；版本响应含 0.1.0 与运行摘要，页面显示同一请求编号。
  - `other-namespaces-unaffected`：对比除 `hh-dev` 外全部命名空间的 Deployment/Service/ConfigMap/Ingress 指纹，新增/移除/修改均为 0。
  - `local-risk-and-production-boundary-recorded`：记录 6 项本地限制与生产边界（单节点/已过维护期 K8s 1.32、旧 ingress-nginx、本地测试 CA 未入系统信任、ConfigMap 种子夹具非生产发布路径、共享 PostgreSQL 与合成禁用激活、未验证外部网络与生产 IAM）。
  - `cleanup`：资源 clean、schema 已删除、本次未创建 hostPath；保留 7 张浏览器截图清单。
- **AC03 / V3-G02 同制品双合法配置与非法配置拒绝（4 项共享用例）**
  - `same-static-artifact-two-valid-configs`：`a` 与 `b` 使用同一静态摘要 `sha256:3aba0f04…`（与 K04 一致），共享 4 个 seed ConfigMap + emptyDir 与相同 nginx 镜像，runtime-config ConfigMap 相互独立；配置版本 `k10-a-98b1bf` 与 `k10-b-98b1bf` 可追溯，配置摘要分别为 `sha256:cd898771…` 与 `sha256:a2bb5dc2…`；`a` 浏览器走 `/v1/version`，`b` 走 `/api/v1/version`，均返回 0.1.0 与运行摘要。
  - `external-origin-config-rejected-no-login`：`ext` 页面显示“运行配置不可用”与 `CONFIG_PATH_INVALID`，配置响应体含 `evil.example.com`；网络记录无 `/login`、无 `/v1/`、无外域请求；截图 `k10-ext-1280x720.png`。
  - `unknown-key-config-rejected-no-login`：`unknown` 页面显示“运行配置不可用”与 `CONFIG_UNKNOWN_KEY`，配置响应体含 sentinel；网络记录无登录或业务请求；截图 `k10-unknown-1280x720.png`。
  - `artifact-config-digests-and-network-records`：制品摘要、本地主 JS SHA-256 `e621c00a…`、浏览器实际加载主 JS SHA-256、两份配置摘要、网络响应体哈希与 `runtime-config.json` 严格 TLS 响应哈希全部对齐并归档；原始网络记录与浏览器证据位于 `.hh-evidence/K10/result.json` 的 `details.browserEvidence` 与 `tests.json`。
- **运行版本与截图**
  - backend：`hh-framework/hh-server:0.1.0-k04-c67cb6de2751`，version `0.1.0`，runtime digest `sha256:5a1541b61e24337c94b43b872562dba50b9f239c17e240a1d81070ab394ee73c`（`imagePullPolicy: Never` 固定镜像）；web：`registry.cn-hangzhou.aliyuncs.com/acs/nginx:latest`。
  - 截图位于 `.hh-evidence/K10/screenshots/`：`k10-a-1440x900.png`、`k10-a-1280x720.png`、`k10-a-390x844.png`、`k10-b-1440x900.png`、`k10-b-390x844.png`、`k10-ext-1280x720.png`、`k10-unknown-1280x720.png`。
- **事件与重建**：最终运行完整流程成功（退出 0），Pod 替换产生新 UID 且 verify/浏览器核验通过；运行中 PostgreSQL 探针短超时偶发重启由既有重试规避，未改上游资源。清理后 `hh-dev` 无 `k10-<suffix>` 残留资源，schema 已删除。

## 限制与风险

- 仅在本地单节点 `hh-dev`（Kubernetes 1.32.13，节点 k8s-node01）与本地 ingress-nginx 1.15.1 上验证；两者均已过社区维护期，不能据此承诺生产高可用、跨节点调度、容量或安全基线。
- 本地测试 CA 未导入系统/浏览器根信任；严格 TLS 用客户端 CA 校验，Playwright 仅对本地测试入口忽略证书告警；依赖 nip.io 解析到 `192.168.213.133` 与 NodePort `30290` 可达，未验证外部 DNS/公网入口/生产镜像仓库/生产存储。
- 固定前端制品以 ConfigMap 分片 + initContainer 写入 emptyDir 的夹具方式提供，仅为在 `hh-dev` PodSecurity baseline 与配额内完成本地验收，不是生产镜像/对象存储交付路径；该夹具随清理删除。
- 复用 `hh-test` 本地 PostgreSQL 的独立 schema `hh_k09_demo`，身份/激活仍为合成禁用状态；未接入真实 OIDC/IAM 或授予管理员。
- `engineering/acceptance/k8s/` 为新文件（当前未跟踪），不改 `docs/plan/progress.json`、不签收自批、不启动后继任务卡；`verify.py K10` 仅覆盖 F02 签收链，`plan.py template/proof K10` 因上游未正式签收，按本地复核模式预期非零。

## 自检命令

```powershell
python -B docs/plan/plan.py check
python -B docs/check_docs.py
python -B docs/plan/plan.py scope K10 <全部实际源码与说明路径>
python -B docs/plan/plan.py snapshot K10 <全部实际源码与说明路径>
python -B engineering/verify.py K10
python -B docs/plan/plan.py template K10
python -B docs/plan/plan.py proof K10
```
