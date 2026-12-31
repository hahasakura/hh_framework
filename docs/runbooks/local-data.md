# K06 本地数据卷与恢复验证

本地 K8s 只读/模拟之外的受控实测记录。目标空间 `hh-test`；验证入口 `HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K06/check.py`。最近一次运行退出 0，**24 项通过**（AC01 13、AC02 11）。不输出 kubeconfig、连接配置或 Secret 值。

## 配置入口

`engineering/k8s/data/volumes.yaml` 以 ConfigMap `hh-data-volume-table`（`hh-test`）承载 `volumes.json`：

- 输入：`storage_class=hh-local-retain`、`db_size=3Gi`、`file_size=1Gi`。
- 输出：独立数据库卷 + 独立附件卷 + 临时恢复点定义。
- 实测存储能力：`hh-local-retain` 为 `kubernetes.io/no-provisioner`、`Retain`、`WaitForFirstConsumer`；节点 `k8s-node01` 上的静态 hostPath PV；共有 4 个同类本地存储类，本卡仅使用自有 `hh-local-retain`。

| 卷 | PVC | PV | 容量 | 宿主路径（k8s-node01） | 容器挂载 | 策略 |
| --- | --- | --- | --- | --- | --- | --- |
| 数据库 | `hh-postgres-data` | `hh-test-postgres-pv` | 3Gi | `/var/lib/hh-framework/hh-test/postgres` | `/var/lib/postgresql/data` | RWO / Retain |
| 附件 | `hh-files-data` | `hh-test-files-pv` | 1Gi | `/var/lib/hh-framework/hh-test/files` | `/var/lib/hh-framework/files` | RWO / Retain |

两项均为 `app.kubernetes.io/part-of=hh-framework`、`hh-framework/owner=platform` 的平台归属资源；PV 具备 `k8s-node01` 节点亲和，PVC/PV 容量、存储类、claimRef 与配置表逐项核对一致。外部专用 PostgreSQL/对象存储作为可选配置保留在 `externalAlternative`，默认关闭，不借用其他项目数据库或凭据。

## 保留与恢复策略

- 回收策略 `Retain`：删除 PVC/Pod 不触发卷回收；Pod 受控重建后数据保留。
- 恢复点：逻辑导出（`pg_dump`）到**独立临时目标**——新 PV/PVC/Pod 与独立宿主目录 `/var/lib/hh-framework/hh-test/restore/<suffix>/`，与源卷 UID/路径/PVC 均不同；恢复后核对记录数与摘要。验证完成清空临时目录并删除临时 K8s 对象，源卷不动。
- 缺恢复目标时 `plan_restore` 返回 `MISSING_RESTORE_TARGET` 并中止，`deleteVolumes=[]`；任何路径都不删除源卷。
- 不接管既有 MySQL、PVC 或其他项目数据：静态校验只接受 `hh-` 前缀、`hh-test` 空间、`/var/lib/hh-framework/hh-test/` 宿主路径；运行前后对非 hh-framework 的 PV/PVC 做 UID/规格指纹对照。

## 实测结果（2026-12-30）

- **配置与卷**：`volumes-config-valid`（配置校验 0 错误、apply 退出 0、ConfigMap 读回一致）、`storage-class-capability`、`isolated-claims-bound`（两卷 12 项断言全通过且 PVC/PV/hostPath/mount 互不相同）。
- **合成样本写入**：数据库写入 `hh_k06_samples.sample_records` 5 行，摘要 `sha256:77f44ed303b6d7b5392e6b69d2f9c8fc5ae516fce33736b320b1bd48b3db3446`；附件卷写入 3 个文件（`k06-samples/manifest.json`、`records.csv`、`notes.txt`），SHA-256 本地与容器读回一致。
- **受控重建**：`kubectl rollout restart deployment/postgres -n hh-test` 退出 0、rollout status 退出 0，新 Pod UID 变化并仍挂载 `hh-postgres-data`，重建后 5 行与摘要一致；附件探针 Pod 删除重建后 UID 变化，3 个文件摘要仍一致。
- **独立临时目标恢复**：临时 PV/PVC/Pod 就绪且与源卷无关；`pg_dump` 退出 0、`psql` 导入退出 0，临时库 5 行摘要与源库一致；源 PVC/PV UID 与数据不变。随后清空临时宿主目录并移除临时对象成功。
- **拒绝与边界**：外来 PVC/命名空间、非批准存储类、`ReclaimPolicy=Delete`、尺寸不匹配均在配置阶段拒绝；未绑定 PVC 的 Deployment `rollout status` 退出 1、`readyReplicas=0`、Pod `Pending`，保留 `FailedScheduling` 事件（`didn't find available persistent volumes to bind`）；只读挂载的就绪探针写文件失败，Deployment 不可用、Pod 容器未就绪，保留 `Unhealthy: Readiness probe failed: ... Read-only file system` 事件且探针文件未落盘；本次与既有外来 PV/PVC 指纹对照 32 个共同对象无变化；测试后无 `hh-k06-*` 残留对象，源 PVC UID 不变。

## 限制与风险

- `hh-local-retain` 为单节点 hostPath 静态卷，无动态供给、无跨节点副本或异地备份；节点故障不可自动切换。容量仅用于本地试点。
- 逻辑恢复仅验证 PostgreSQL 合成样本（整库 `pg_dump` / `psql`）；未覆盖物理备份、PITR、对象存储与真实业务数据规模。
- 临时恢复目标位于 `hh-test` 内独立 PV/PVC 与独立宿主目录，不是跨命名空间/跨集群灾备目标；验证后已清空目录并删除对象。
- 既有 `postgres` Deployment 的存活/就绪探针超时 1 秒、历史重启 21 次（本地 F08 阶段遗留）；本卡未改其清单，仅在 K06 验证中确认重建后就绪与数据一致，探针加固留待后续修订。
- 集群为 Kubernetes 1.32（社区维护期已结束）与社区 ingress-nginx 停维护背景；与 K01/K05 风险一致，不影响本次持久化结论。
- 本卡未创建/修改业务表结构、公共接口或迁移；仅写入合成 schema `hh_k06_samples`（`hh-test` 测试库）。
