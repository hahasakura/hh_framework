# K03 本地 K8s 环境隔离与最小部署权限

- 实测时间：2026-12-30
- 目标别名：`hh-dev`、`hh-test`（同一本地 K8s 集群内的两个隔离命名空间）
- 入口清单：`engineering/k8s/bootstrap/roles.yaml`
- 验证命令：`HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K03/check.py`
- 凭据说明：通过显式交接目录调用 kubectl，仅执行清单应用、权限查询与脱敏读回；未输出 kubeconfig、连接地址或 Secret 内容。

## 环境划分与资源预算

`hh-dev` 与 `hh-test` 使用相同配额与隔离基线，资源配额独立计算：

| 项目 | 配置 |
|---|---|
| Pods | 20 |
| requests.cpu / requests.memory | 1500m / 2Gi |
| limits.cpu / limits.memory | 4 / 4Gi |
| Services / ConfigMaps / Secrets / PVC | 10 / 20 / 20 / 4 |
| LimitRange 默认 | requests 50m/64Mi，limits 500m/512Mi，单容器上限 2 CPU / 1Gi |
| NetworkPolicy | `hh-default-deny-ingress` 默认拒绝入站；`hh-allow-local-and-ingress` 允许同命名空间 Pod 互通及 ingress-nginx/80、8080；`hh-allow-egress-local-dns` 限制出站为同命名空间与 kube-system DNS 53 |
| 网络策略执行能力 | 集群 CNI 为 `calico-node` DaemonSet，3/3 Ready；K8s NetworkPolicy 对象已落地。K03 核对控制器就绪与策略实际存在，未做破坏性跨 Pod 连通性探测 |

## 权限矩阵（实测结果）

| 身份 | 作用域 | 允许 | 拒绝 |
|---|---|---|---|
| `hh-deployer` 日常发布 | 各自命名空间独立 RoleBinding | get/list/watch/create/update/patch/delete：pods、services、configmaps、serviceaccounts、PVC、deployments、statefulsets、jobs、cronjobs、ingresses、networkpolicies | 不授予 secrets 任何权限；不能 update roles/rolebindings；不能 create clusterroles/namespaces；不能访问另一隔离命名空间 |
| `hh-readonly` 只读核验 | 各自命名空间独立 RoleBinding | get/list/watch：pods、services、configmaps、PVC、events、deployments、statefulsets、jobs、ingresses、networkpolicies | 不能写资源、不能读 secrets |
| `hh-runtime` 应用运行 | ServiceAccount，无 K8s RoleBinding | 仅作为 Pod 运行身份；默认不挂载 ServiceAccount 令牌（`automountServiceAccountToken: false`） | get pods、get secrets、create deployments 均拒绝 |
| `hh-bootstrap` 一次性引导 | 各自命名空间临时 Role/RoleBinding，标注 one-shot 与 `expires-at=2026-12-30T23:59:59Z` | create/update/patch serviceaccounts、configmaps、services、resourcequotas、limitranges、roles、rolebindings、networkpolicies | 不能 create clusterroles/namespaces、不能读 secrets；撤销后连 create configmaps 也被拒绝 |

## 一次性引导与撤销

1. 应用 `roles.yaml` 后，通过 `kubectl auth can-i --as=system:serviceaccount:<ns>:hh-bootstrap` 核对引导身份仅具备命名空间初始化权限。
2. 验证完成后立即删除两个命名空间中的 `hh-bootstrap` RoleBinding、Role 与 ServiceAccount。
3. 撤销后再次核对 `create configmaps` 返回否，RoleBinding 读回为空；`check.py` 重跑会重新应用、验证、再次撤销，最终不残留引导资源。
4. 清单中的 `hh-bootstrap` 注入时钟边界：`now < expires-at` 才有效，到点或之后不得沿用。

## 实际应用与留痕

- 实际应用了 `engineering/k8s/bootstrap/roles.yaml`：两个命名空间标签、四个 ServiceAccount、三个 Role、三个 RoleBinding、配额、LimitRange、NetworkPolicy；`hh-deployer` 已移除此前存在的 secrets 读取/写入权限。
- 实测核对结果：AC01 11 项、AC02 3 项全部通过；`plan.py check`、`docs/check_docs.py` 退出 0。
- 未验证/缺口：既有 `hh-entry-smoke` 与 `postgres` Pod 是在 ServiceAccount 默认令牌修改前创建的，仍挂载旧令牌卷；K03 不重启既有工作负载，需在后续发布/升级 K09/K10 中滚动重建。新建 Pod 将继承 `automountServiceAccountToken: false`。
- 本卡未读取 Secret 内容；当前配置具备命名空间创建能力且 `hh-dev`/`hh-test` 已存在并完成隔离配置，因此无需“待完成交接清单”。