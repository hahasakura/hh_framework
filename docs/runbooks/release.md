# K09 首次安装、断点恢复与部署核验本地实测

本地 K8s 受控实测记录。部署目标 `hh-dev`，验证入口 `HH_K8S_HANDOFF=<交接目录> python -B engineering/checks/K09/check.py`。最近一次运行退出 0，**14 项通过**（AC01 4、AC02 4、AC04 2、V3-D04 4，其中 AC03 与 V3-D04 由同一组 4 个中断/并发/摘要用例覆盖）。未输出 kubeconfig、连接配置、数据库口令或 Secret 值；集群 UID 仅以哈希 `sha256:562be09d9d1614c6` 记录。

## 配置入口与实现文件

- `engineering/k8s/release/model.py`：发布模型纯函数。计算计划摘要 `plan_digest`（去掉 `planDigest` 后的 canonical 摘要）、配置摘要 `config_digest`、页面 HTML、对象名与标签；渲染 web/server ConfigMap/Deployment/Service。server Deployment 采用 `maxUnavailable: 0`、`maxSurge: 100%` 并行滚动，仅保留 readinessProbe（`/v1/health/ready`，带 `X-Probe-Ref`，initialDelay 1s、period 2s、timeout 2s、failureThreshold 120），不设置会因 K04 Java 启动较慢而误杀容器的 liveness/startup 探针。
- `engineering/cli/deploy/apply.py`：部署 CLI。`apply --intent install|resume|upgrade --plan --expected-digest --target-uid --namespace --handoff --kubectl [--lock-ttl] [--readiness-timeout] [--fault-inject after-migrate|after-start]` 与 `verify --plan --expected-digest --target-uid ...`。
  - 预检：计划形状、计划摘要一致、有效期、集群指纹、命名空间允许/保护范围、Argo CD 资源保护、外来资源保护、状态/意图约束（重复安装同计划返回 noop；旧摘要拒绝；升级要求已安装且计划变化；镜像同 tag 摘要不一致拒绝）。
  - 状态与锁：ConfigMap `hh-release-state-<id>` 保存状态/步骤/回执/已应用摘要；`hh-release-lock-<id>` 用 create 原子加锁，过期可由 `--lock-ttl 0` 接管；`hh-activation-<id>` 保存合成激活记录（`enabled:false, adapter:"synthetic", adminGranted:false`）。
  - 步骤顺序：install/resume 为 `migrate → config → workloads → verify → open-traffic → activate-first → receipt`；upgrade 为 `migrate → config → workloads → verify → open-traffic → receipt` 并输出 `activate-first=skipped-upgrade`。中断注入保留锁与进度状态并退出 66；resume 跳过已完成步骤，只补未完成步骤。
  - 退出码：0 成功；4 策略/状态拒绝（如 `PLAN_DIGEST_MISMATCH`、`PLAN_EXPIRED`、`IMAGE_MISMATCH`、`LOCK_HELD` 等）；5 执行失败（如 `READINESS_TIMEOUT`、`CONFIG_VERSION_MISMATCH`、`BUSINESS_READBACK_MISMATCH`）；66 中断注入。
  - 回退：升级失败恢复旧 ConfigMap（先配置与 Service，后 Deployment）、旧 state 与旧激活记录，并等待 Deployment 状态观察代次、就绪副本及旧终止中 Pod 清理完成；续跑失败保留进度状态不清理。
  - 迁移适配器：在 `hh-test` PostgreSQL 的独立 schema `hh_k09_demo` 中维护幂等台账 `release_migrations(version, script, checksum, applied_at)`，通过 `kubectl exec deploy/postgres -c postgres -- psql -U hh_migrator` 执行；对 PostgreSQL 重启/连接瞬时错误进行等待就绪与重试。
- `engineering/checks/K09/check.py`：真实 K8s 用例。创建/清理测试 schema 与 6 个 installId 资源；校验安装回执、HTTP 响应、重复应用快照、删除 Pod 恢复、过期/篡改计划、就绪超时/镜像不符回退、Argo CD 保护、配置/业务读回错配与修复重跑、迁移后/启动后中断续跑、并发安装与摘要/激活守卫。

## 实测结果（2026-12-31）

- **AC01 首次安装与核验**
  - `minimal-release-installed`：`hh-k09-main-c50957-server` 2/2 Ready，镜像 `hh-framework/hh-server:0.1.0-k04-c67cb6de2751`；回执 planDigest `sha256:8c1f846e…`、staticDigest `sha256:41772b97…`、configDigest `sha256:4a7ac0ec…`、modulesDigest `sha256:7abb1c3b…`、migrationDigest `sha256:7d7d082c…`、runtimeDigest `sha256:5a1541b6…`、version `0.1.0`、instances 2、modules `["boot","probe"]`、verified true；激活记录 `enabled=false, adminGranted=false`；路由 activePlanDigest 匹配。
  - `service-responses-verified`：独立 verify 退出 0；`/v1/version` 版本 `0.1.0` 与运行摘要匹配，`/v1/health/ready` 为 `READY`、`/v1/health/live` 为 `UP`，web 页面 HTTP 200，模块 `["boot","probe"]`，迁移清单 `1:sha256:3333…`。
  - `repeat-apply-no-extra-changes`：同计划重复 install 退出 0、`changed=false`、`steps=[]`、reason `ALREADY_INSTALLED_SAME_PLAN`；9 个对象前后摘要一致（无额外变更）。
  - `replica-recovery-consistent`：删除 2 个 server Pod 后重建 2 个新 UID 就绪；verify 退出 0，迁移台账 1 行，模块仍为 `["boot","probe"]`，管理员未授予。
- **AC02 拒绝与保护**
  - `plan-expired-and-digest-mismatch-rejected`：过期计划退出 4 `PLAN_EXPIRED` 且无 state；篡改计划退出 4 `PLAN_DIGEST_MISMATCH` 且无 state。
  - `readiness-timeout-preserves-old-instance`：升级 `--readiness-timeout 1` 退出 5 `READINESS_TIMEOUT`（web Deployment 超时）；旧 Pod UID 保留且 2 个就绪、旧 state/配置摘要/路由恢复，旧实例 verify 退出 0。
  - `image-mismatch-rejected-preserves-old-instance`：同 tag 声明错误摘要升级退出 4 `IMAGE_MISMATCH`（deployedRuntimeDigest `sha256:5a1541b6…`）；旧 Pod 保留、旧 state 与路由匹配，verify 退出 0。
  - `argo-cd-application-not-taken-over`：目标页面 ConfigMap 带 `argocd.argoproj.io/instance` 时 install 退出 4 `ARGO_CD_APPLICATION_DETECTED`；原对象 UID/resourceVersion/data 不变，未创建 state 或其它资源。
- **AC04 配置/业务读回错配与修复**
  - `config-mismatch-blocks-traffic-and-fix-rerun`：配置摘要错配升级退出 5 `CONFIG_VERSION_MISMATCH`（actualDigest `sha256:ffdfe5b8…` vs expectedDigest `sha256:4a7ac0ec…`），旧 state/配置 v1/路由恢复，旧实例 verify 退出 0；修复计划 B2 升级退出 0、verified true、迁移 `applied=[] alreadyApplied=["1"]`、台账 1 行、路由切新、verify 退出 0；重放旧计划退出 4 `OLD_PLAN_DIGEST_REJECTED`；激活记录仍绑定首次计划且 `adminGranted=false`。
  - `business-readback-mismatch-blocks-traffic-and-fix-rerun`：版本不符升级退出 5 `BUSINESS_READBACK_MISMATCH`（actual `0.1.0` expected `9.9.9`），旧 state/配置 v2/路由恢复，旧实例 verify 退出 0；修复计划 C2 升级退出 0、verified true、迁移 `applied=[] alreadyApplied=["1"]`、台账 1 行、路由切新、verify 退出 0。
- **V3-D04 / AC03 中断、并发与摘要守卫**
  - `interrupt-after-migrate-then-resume`：install 注入 `after-migrate` 退出 66，state in_progress 且步骤仅 `["migrate"]`、台账 1 行、锁保留、workloads 未创建；resume 退出 0，`migrate=skipped`，其余 `config/workloads/verify/open-traffic/activate-first/receipt=done`，锁释放、state complete、台账仍 1 行。
  - `interrupt-after-start-then-resume`：install 注入 `after-start` 退出 66，state 步骤 `["config","migrate","workloads"]`、2 个 Pod 就绪、台账 1 行；resume 退出 0，`migrate/config/workloads=skipped`、其余 `verify/open-traffic/activate-first/receipt=done`，verify 退出 0。
  - `concurrent-install-single-advancer`：双进程并发 install，退出码 `[0,4]` 对应 `OK` 与 `LOCK_HELD`；唯一推进方完成全部 7 步，state complete，迁移台账 1 行。
  - `digest-replan-and-no-reactivation`：篡改摘要 resume 返回 4 `PLAN_DIGEST_MISMATCH`；新摘要 resume 返回 4 `PLAN_STALE`；原计划 upgrade 返回 4 `PLAN_UNCHANGED`；原计划 install 返回 4 `ALREADY_INSTALLED_USE_UPGRADE`；state 保持旧摘要，激活记录仍绑定首次计划且 `enabled=false, adminGranted=false, controlledEntry=synthetic-disabled`。
- **清理**：测试结束删除 6 个 installId 的 Deployment/Service/ConfigMap（含 state/lock/activation）并 `DROP SCHEMA IF EXISTS hh_k09_demo CASCADE`；`hh-dev` 保留原有 `postgres`、`hh-entry-*` 等前序资源。

## 限制与风险

- 本卡仅在本地单节点 K8s（1.32.13）与本地 PostgreSQL 16.16 上验证，`hh-dev` 受 `hh-quota`（limits 4 CPU/4Gi、requests.memory 2Gi 等）约束；测试在并发与升级前主动清理辅助安装、升级采用 `maxSurge: 100%` 并放宽就绪超时到 300 秒，未模拟跨节点调度与真实生产容量。
- `hh-test` PostgreSQL 的 `pg_isready` 探针超时 1 秒，在节点高负载时偶发 Pod 重启；本卡通过等待默认就绪与幂等重试规避瞬时连接失败，但未修改上游 PostgreSQL Deployment/探针配置。
- K04 Java 镜像在本地节点启动约 40–80 秒，故本地 Deployment 仅使用 readinessProbe + `maxSurge: 100%` 并行滚动，不启用 liveness/startupProbe；生产环境需结合更充足资源与启动探针另行评估。
- 本卡迁移步骤使用独立 schema `hh_k09_demo.release_migrations` 的幂等台账适配器验证迁移回执一致性，未直接调用 K07 Flyway Job 或重建迁移镜像；正式发布迁移仍以 K07 Job/契约流水线为准，两者集成由后续任务评审。
- 身份与管理员步骤仅使用合成适配器且明确 `enabled:false, adminGranted:false`，未启用真实 IAM/管理员授权；受控激活入口绑定首次 installId/planDigest，升级不会重新进入首次激活。
- 证据按本地复核模式输出：未修改 `docs/plan/progress.json`、未签收自批、未启动后继任务卡；`verify.py K09`（仅覆盖 F02 签收链）与 `plan.py template/proof K09`（前置签收未满足）按预期非零，具体见交付报告。
