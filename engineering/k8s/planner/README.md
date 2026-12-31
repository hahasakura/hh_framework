# K08 部署计划与目标校验

入口：`python -B -m engineering.cli.plan.plan --mode <offline|readonly> --desired <desired.json> --target-uid <uid> --namespace <ns> [--observed <observed.json>] [--policy <policy.json>] [--handoff <交接目录>] [--kubectl <路径>]`。
（`engineering/cli/main.py` 属上游只读文件，本卡未改名或修改其 `COMMANDS` 表；通过模块方式调用同一 `run/main` 入口。）

契约：`target_uid, namespace, desired, observed → diff, digest`。

## 输入

- `desired`：`target.clusterUid / target.namespace`、`selector.labels`（受管资源范围）、`resources`（Deployment 的 image/digest/replicas/resources，Service 的 port/targetPort，ConfigMap 的 data）、`config`、`migrations`、`permissions`、`routes`、`deletions`（显式声明删除）。
- `observed`：`target.clusterUid / target.namespace` 及同构的资源与分类字段；离线模式读取本地快照，只读模式由 `engineering/k8s/planner/observer.py` 仅执行 `kubectl get` 采集（deployments/services/configmaps/ingresses/roles/rolebindings，不读 Secret 值）。
- `policy`：`allowedNamespaces`（`hh-dev`、`hh-test`）、`protectedNamespaces`（`kube-system`、`default`、`argocd`、`ingress-nginx`、`shared-infra` 等）、敏感键/值模式与未核对项列表。

## 校验与拒绝（退出码 3，`ok=false`，`digest=null`，`writeOperations=0`）

| 错误码 | 触发条件 |
| --- | --- |
| `SENSITIVE_VALUE_DETECTED` | 敏感键（password/token/secret/apiKey…）或凭据形态值（带口令的 URL、私钥、Bearer、内联口令）；仅返回路径，不回显值 |
| `PROTECTED_NAMESPACE` / `NAMESPACE_NOT_ALLOWED` / `NAMESPACE_MISMATCH` | 受保护空间、非批准空间、desired/observed 与目标空间不一致 |
| `TARGET_DRIFT` | desired/observed 集群指纹与显式 `--target-uid` 不一致 |
| `UNDECLARED_DELETION` | 受管范围内观测到的资源不在 desired 且未列入 `desired.deletions`（显式声明后允许并输出 `delete/declared=true`） |
| `INVALID_INPUT` | schema/形状/重复资源或迁移版本错误 |
| `WRITE_VERB_FORBIDDEN` | 只读观测器仅允许 `get`，写动词（apply/delete/patch/create/scale 等）在子进程启动前拒绝 |

## 差异与摘要

- 分类：`clusterFingerprint`、`namespace`、`resources`、`images`、`config`、`migrations`、`permissions`、`routes`；`affectedResources` 列出资源级 add/change/delete。
- 所有列表按固定键排序；资源字段差异逐字段比较；配置值只输出 `sha256` 摘要；路由/权限输出结构化差异。
- `digest = sha256(canonical({schemaVersion, task, mode, targetUid, namespace, clusterFingerprint, namespaceDiff, affectedResources, diff, unverified}))`，不含时间戳或易变元数据，同输入重放摘要一致。
- 离线模式 `unverified` 显式列出 `clusterFingerprint:observed-from-supplied-snapshot`、`liveClusterState:not-queried`、`imageDigests:not-verified-in-registry`、`rbacEffective:not-live-verified`、`routeReachability:not-live-verified`、`migrationHistory:not-live-verified`、`writeAuthorization:not-verified`；纯离线路径不导入/不调用网络与子进程。
- 只读模式 `unverified` 列出 `imageDigests:not-verified-in-registry`、`rbacEffective:not-enforced-probe`、`routeReachability:not-live-verified`、`migrationHistory:not-live-verified`、`writeAuthorization:not-verified`、`mutation:not-performed`。

## 夹具与验证

`fixtures/` 包含 `policy.json`、`desired-hh-test.json`、`observed-hh-test.json`（离线正例：覆盖 8 类差异）、`desired-live-hh-test.json`（只读对照模板，`__TARGET_UID__` 由验证脚本以真实集群指纹替换）。验证入口 `python -B engineering/checks/K08/check.py`（可选 `HH_K8S_HANDOFF`）。
