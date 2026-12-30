# K05 本地浏览器入口与 TLS 记录

- 实测时间：2026-12-30
- 入口路由表：`engineering/k8s/entry/routes.yaml`
- 入口测试后端：`engineering/k8s/entry/mock-backends.yaml`（仅最小验证后端，不是业务实现）
- 入口实现：`ingress-nginx`（Controller Pod 在 k8s-node02，NodePort HTTP 32254 / HTTPS 30290）
- 目标环境：`hh-dev` / `hh-test`；本轮在 `hh-test` 实测四个入口
- 验证命令：`HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K05/check.py`

## 域名映射表

| host | entry_id | 目标服务（hh-test） | tls_ref | 同源 BFF 回调 |
|---|---|---|---|---|
| `auth.192.168.213.133.nip.io` | `auth-center` | `hh-entry-auth`:80 | `hh-entry-tls-k05` | `/bff/auth/callback`、`/bff/auth/logout-callback` |
| `app-a.192.168.213.133.nip.io` | `app-a` | `hh-entry-app-a`:80 | `hh-entry-tls-k05` | 同上，精确到各自主机 |
| `app-b.192.168.213.133.nip.io` | `app-b` | `hh-entry-app-b`:80 | `hh-entry-tls-k05` | 同上，精确到各自主机 |
| `admin.192.168.213.133.nip.io` | `admin-console` | `hh-entry-admin`:80 | `hh-entry-tls-k05` | 同上，精确到各自主机 |

- 所有入口使用 HTTPS NodePort `30290`，HTTP 入口强制 308 跳转 HTTPS。
- 每个入口规划独立的同源 BFF 会话 Cookie：`__Host-hh-session; Path=/; Secure; HttpOnly; SameSite=Lax`。
- 入口日志策略：`queryString=not_logged`、`credentials=never_logged`，Ingress 注解 `nginx.ingress.kubernetes.io/enable-access-log: "false"`。
- DNS 方案：使用 `nip.io` 通配解析将四个主机名解析到 k8s-node02 `192.168.213.133`。本机 Windows hosts 文件当前无写权限（未提权），未修改系统 hosts；集群 CoreDNS 上游 DNS 与工作站解析均实测返回 `192.168.213.133`。

## 证书元数据（脱敏）

- TLS Secret：`hh-entry-tls-k05`（`kubernetes.io/tls`，含 `tls.crt`、`tls.key`、`ca.crt`；私钥不写入仓库与证据）
- 证书 Subject：`CN=hh-entry-k05.local,O=HH Framework Local Test`
- 签发者：`CN=HH Framework Local Test CA,O=HH Framework Local Test`
- SAN：`auth.192.168.213.133.nip.io`、`app-a.192.168.213.133.nip.io`、`app-b.192.168.213.133.nip.io`、`admin.192.168.213.133.nip.io`
- 有效期：2026-12-30T07:57:24Z 至 2027-01-29T08:02:24Z（30 天，仅测试使用）
- 叶证书 SHA-256 指纹：`ad6e533aaca117704da63619abefaf988e076e117a405f58047426ca25d3441f`
- CA SHA-256 指纹：`3f9a2a07de9acbb696e65d3f8906a84395eec35c70f0a61c01118b599a42321d`
- 证书链包含 KeyUsage、ExtendedKeyUsage、AuthorityKeyIdentifier、SubjectKeyIdentifier，供标准 TLS 客户端校验。

## HTTPS 与 DNS 实测

- 工作站解析：四个主机名均通过系统 DNS 解析为 `192.168.213.133`。
- 集群解析：在 `hh-entry-auth` Pod 内 `getent hosts` 四个主机名均返回 `192.168.213.133`。
- TLS 客户端验证：使用显式 CA 文件与主机名校验（`ssl.create_default_context(cafile=<CA>)`，未关闭证书验证）访问四个入口：
  - `auth` → HTTP 200，命中 `entry=auth-center`
  - `app-a` → HTTP 200，命中 `entry=app-a`
  - `app-b` → HTTP 200，命中 `entry=app-b`
  - `admin` → HTTP 200，命中 `entry=admin-console`
- 未知主机：使用认证主机 SNI 但 HTTP Host 为 `unknown.192.168.213.133.nip.io`，返回 Nginx 404，未命中任何入口应用。
- HTTP → HTTPS：访问 `http://app-a...:32254/` 返回 308，Location 指向 `https://app-a...`。
- 回调日志脱敏：请求 `/bff/auth/callback?code=HHK05CALLBACKSENTINEL9f3c&token=HHK05CALLBACKSENTINEL9f3c` 后检查 ingress-nginx 最近 2 分钟日志，未出现 sentinel（未记录查询串与凭据）。

## 反例与保护验证

- 错误证书 SAN 不覆盖入口主机 → 路由校验 `CERT_HOSTNAME_MISMATCH`；使用错误 CA 校验 → `SSLCertVerificationError`，未关闭验证。
- 错误主机名连接入口（SNI 未命中路由，返回 ingress 默认证书）→ TLS 校验失败，无法通过。
- 重复域名/入口 → `DOMAIN_CONFLICT` / `ENTRY_ID_CONFLICT`。
- 不支持的入口实现 → `UNSUPPORTED_INGRESS`。
- 将端口转发声称为正式入口 → `PORT_FORWARD_DIAGNOSTIC_ONLY`；本轮验收未用端口转发替代入口。

## 限制与未验证项

- 未把测试 CA 导入 Windows/浏览器系统根存储（当前未提权且不改用户系统信任）；TLS 链与主机名使用显式 CA 客户端验证，浏览器需先信任测试 CA 后才能无告警打开。
- 依赖 `nip.io` 外部 DNS 解析到本地节点 IP；若外部 DNS 不可用，需管理员权限在 hosts 或内网 DNS 添加同样四条映射。未修改 CoreDNS 配置。
- 测试后端为最小 nginx 静态页，用于验证入口 host 命中与 BFF 路径/日志策略；真实认证中心/业务端由后续应用任务替换服务后端，不改变路由表契约。
- `ingress-nginx` 社区版本维护期已结束，仍仅用于隔离本地测试；生产前另行评审替代入口方案。
- 回退路径：删除 `hh-test` 中四条 Ingress、`hh-entry-route-table` ConfigMap、四个测试后端 Deployment/Service/ConfigMap 与 `hh-entry-tls-k05` Secret；未修改现有 `hh-entry-smoke` 资源、CoreDNS 或工作站 hosts。