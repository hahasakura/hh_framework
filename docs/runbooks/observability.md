# 观测与故障定位排障手册（D03）

- 任务：TASK-D03「交付观测与故障定位」
- 规则版本：`hh-governance/3.3.5`
- 责任角色：发布负责人（决策与放行）；模块评审人（复核）；证据位置：`.hh-evidence/D03/`
- 观测信令契约：`platform/runtime/observability/signals.json`
- 锁定发行计划：`build/distribution/release-lock.json`（只读，不修改）
- 受控配置模板：`engineering/k8s/observability/{collector-config.yaml,alert-rules.yaml,views.yaml}`（声明式模板，本卡与检查器不隐式发布到集群）

## 1. 观测范围与数据流

观测链路贯通四类部署/执行单元，并统一以 `request_id` 与 `trace_id` 关联：

| 单元 | 来源 | 结构化日志/指标约定 |
| --- | --- | --- |
| `entry` | 入口代理与同源 BFF 请求日志 | JSON 单行，含 `request_id`、`trace_id`、`version`、`operation`、`result`、`reason` |
| `service` | `hh-server` stdout | 沿用 F04 `hh.requests`（`module`、`operation`、`result`、`version`）与 `hh.readiness`、`hh.version_info` |
| `file` | 文件域事件 | 记录 `file_ref`，失败时保持 `request_id` 与 `reason` |
| `migration` | `hh.migrate.Main` | 沿用 `HH_MIGRATION_RECEIPT ` JSON 行，记录 `migration_ref` 与 `version` |

所有日志输出必须通过 `platform/runtime/observability/engine.py` 的 `structured_log_line()` 校验必填信封并脱敏；异步交接必须由 `async_handoff()` 显式携带 `request_id` 与 `trace_id`。

## 2. 脱敏规则

输出（日志、诊断结果、告警时间线、评估报告）不得出现：

- 令牌与凭据：`authorization`、`cookie`、`token`、`access_token`、`refresh_token`、`client_secret`，以及 `Bearer <token>`、JWT 形态字符串；
- 完整手机号：仅允许 `138****5678` 形式掩码；
- 请求正文：`request_body`、`body`、`payload`、`content` 一律替换为 `[REDACTED]`；
- 测试注入的假凭据字符串：合成测试可在隔离输入中出现假凭据，但必须验证输出命中数为 0。

指标标签仅允许 `signals.json` 的 `allowedLabelKeys`；严禁将 `user`、`user_id`、`tenant`、`tenant_id`、`request_id`、`trace_id`、`phone`、`email`、`url`、`uri`、`body`、`payload` 用作标签。`record_metric()` 会以 `HIGH_CARDINALITY_LABEL` 或 `METRIC_LABEL_NOT_ALLOWED` 拒绝违规记录。

## 3. 四类视图

| 视图 | 指标 | 允许标签 | 说明 |
| --- | --- | --- | --- |
| 延迟 `latency` | `hh.requests` | `module`、`operation`、`version` | 沿用 F04 `Requests.java`，展示 P95 与最大值 |
| 错误 `errors` | `hh.errors` | `module`、`reason`、`version` | 结合结构化错误日志与就绪探测 |
| 就绪 `readiness` | `hh.readiness` | `module`、`readiness`、`version` | `/readyz` 与 `/v1/health/ready` 的最小值 |
| 版本 `versions` | `hh.version_info` | `version`、`module` | 标记当前运行版本，识别新旧版本并存 |

受控配置模板见 `engineering/k8s/observability/views.yaml`。

## 4. 故障定位流程：request_id 与服务版本 → 跨实例诊断

1. 记录故障请求的 `request_id` 与目标服务版本 `version`（从发行锁 `image.tag` 或镜像读取，不猜测运行目标）。
2. 在日志中按 `request_id` 与 `version` 过滤，跨 `entry → service → file/migration` 单元与多个实例（`instance`）排序串联。
3. 运行诊断：

   ```powershell
   python -B platform/runtime/observability/main.py diagnose --events events.json --request-id <request_id> --service-version <version>
   ```

4. 诊断输出包含 `diagnosis.application`（具体应用）、`diagnosis.version`（版本）、`diagnosis.reason`（原因）、`diagnosis.path` 与失败事件；若同时存在旧版/新版日志，以传入版本为准，不混用版本结论。
5. 若 `request_id` 在指定版本下无匹配，返回 `REQUEST_NOT_FOUND`，退出码 4，不得据此推断成功。

### 4.1 注入一次失败演练（迁移或文件）

- 演练位置：隔离测试夹具或受控副本，禁止在正式集群直接注入。
- 构造带 `request_id`、`trace_id`、`version` 的 `migration.failed`（`migration_ref`）或 `file.fail`（`file_ref`）记录，并在事件中注入合成假凭据字段（如 `token`、`authorization`、`phone`、`request_body`）。
- 经 `structured_log_line()` 输出后，断言：诊断能定位到具体应用、版本和原因；日志输出中假凭据、Bearer/JWT、完整手机号和请求正文均零命中。

## 5. 告警时间线与恢复通知

告警定义位于 `platform/runtime/observability/signals.json`，受控模板位于 `engineering/k8s/observability/alert-rules.yaml`：

- `hh.downstream.unavailable`（`HhDownstreamUnavailable`）：下游不可用，阻断放行；
- `hh.collection.disconnected`（`HhCollectionDisconnected`）：采集心跳缺失或超过采样间隔，阻断放行；
- `hh.observation.stale`（`HhObservationStale`）：观测窗口或最后样本超过数据新鲜度，阻断放行。

演练一个可恢复的下游不可用告警：

1. 构造 `firing` 告警事件（含 `timestamp`、`alert_id`、`state`、`request_id`、`app`、`version`、`reason`）。
2. 构造同一告警的 `resolved` 恢复事件。
3. 运行时间线命令：

   ```powershell
   python -B platform/runtime/observability/main.py alerts --events alert-events.json
   ```

4. 断言时间线按时间排序、`firing` 产生 `openAlerts`、`resolved` 关闭告警并产生一条 `recoveryNotifications` 恢复通知（记录持续时间与关联请求/应用/版本）。未恢复的告警必须留在 `openAlerts` 并阻断放行。

## 6. 按发行计划采集与判定

采集输入字段、计划字段、窗口与阈值全部来自已签署的 `build/distribution/release-lock.json` 的 `validationPlan` 与 `signals.json`，调用方传显式 `planId`、`targetVersion` 与时间基准：

- 观测窗口：覆盖 `observation.windowSeconds`（当前锁为 300 秒）；
- 采样间隔：`observation.samplingIntervalSeconds`（15 秒），采集心跳不得超采样间隔的 2 倍；
- 最少样本：`observation.minimumSamples`（10）；
- 证据时效：`observation.dataFreshnessSeconds`（30 秒），`now - window.end` 与 `now - 最后有效样本` 均不得超过；
- 业务阈值：`metrics.login_success_rate >= 0.99`，边界值 0.99 通过、0.98 超限失败；
- 阻断告警：`alertSource.blocking = true`，任一阻断告警 `firing` 即失败。

评估命令：

```powershell
python -B platform/runtime/observability/main.py evaluate --observations observations.json --now <ISO8601-UTC>
```

退出码约定：`PASS=0`、`FAIL=1`、`UNKNOWN=3`、输入/验签错误=2。判定优先级为 `FAIL > UNKNOWN > PASS`；无有效数据、零流量、断采、空窗口、错版本、失配摘要或过期窗口均不得判为通过（`unknownCannotPass=true`）。

### 6.1 场景与判定矩阵

| 场景 | 输入差异 | 预期判定 | 主要证据码 |
| --- | --- | --- | --- |
| 正常 | 来源/计划/版本/摘要一致，窗口完整，样本≥10，阈值满足，无阻断告警 | `PASS`（退出码 0） | 无 |
| 超限 | 业务探测成功率低于 0.99（如 98/100=0.98） | `FAIL`（退出码 1） | `THRESHOLD_BREACH` |
| 零流量 | `samples=[]` | `UNKNOWN`（退出码 3） | `ZERO_TRAFFIC` 等 |
| 错版本 | `targetVersion` 与发行锁 `image.tag` 不一致 | `FAIL`（退出码 1） | `WRONG_VERSION` |
| 失联/断采 | `collector.connected=false` 或 `missingIntervals>0` 或心跳过期 | `UNKNOWN`（退出码 3） | `COLLECTION_DISCONNECTED` |
| 过期窗口 | `now - window.end > freshnessSeconds` | `UNKNOWN`（退出码 3） | `STALE_EVIDENCE` |
| 错源 | `source.id` 非 `hh-observability-collector` 或环境不符 | `FAIL`（退出码 1） | `WRONG_SOURCE` |
| 空窗口 | 窗口开始等于结束，或无窗口内样本 | `UNKNOWN`（退出码 3） | `EMPTY_WINDOW` |
| 阈值边界 | 成功率恰为 0.99 | `PASS`（退出码 0） | 无 |
| 失配摘要 | 任一制品摘要与锁定计划不一致 | `FAIL`（退出码 1） | `ARTIFACT_MISMATCH` |
| 隔离恢复点 | 仅在合成夹具中回退到旧版本/旧批次，不改锁文件 | `FAIL`/`UNKNOWN`，旧锁字节不变 | `WRONG_VERSION` / `STALE_EVIDENCE` |
| 阻断告警 | 任一阻断告警为 `firing` | `FAIL`（退出码 1） | `ALERT_FIRING` |
| 告警已恢复 | 同一告警存在恢复事件 | 告警不再阻断，时间线产生恢复通知 | 无 |

每条评估报告（即使 `FAIL`/`UNKNOWN`）都包含 `owner`（发布负责人）、`report.runbook`（锁定计划恢复手册）、`troubleshootingRunbook`（本手册）与 `report.recoveryPath`（回退/恢复路径，来自锁定计划），并带 `resultDigest` 摘要。

## 7. 锁定计划与旧锁不变（EC331）

- 观测判定只读已签署发行锁的 `validationPlan`，验签使用信任锚，不修改 `build/distribution/release-lock.json`。
- 每次检查/演练前后核对旧锁文件 SHA-256 相等，锁的 `batchId`、`lockDigest` 与 `resultDigest` 在报告中保留；错源、断采、空窗口、阈值边界与失配摘要都在临时目录或内存构造，不回写锁文件。
- 如果检测到旧锁字节变化，立即以 `OLD_LOCK_MODIFIED` 阻断。

## 8. 观测制品变更与独立重发（EC332 / EC332-D03-01）

当 `platform/runtime/observability/signals.json` 发生变化时：

1. 提交方角色必须为 `release_engineer`；若由发布工程师本人或未授权角色/密钥尝试签署，`authorize_signer()` / `reissue_observation_artifact()` 以 `SIGNER_UNAUTHORIZED`、`SIGNER_NOT_INDEPENDENT` 或 `SIGNER_KEY_UNTRUSTED` 拒绝（退出码非零），不产生目标锁文件、不改旧锁、不改输入制品。
2. 独立签署方角色必须为 `independent_release_signer`，其密钥来自包外信任锚（测试为合成签名夹具），且密钥未撤销；旧发行锁字节保持不变。
3. 复用 D01 既有工具 `engineering/cli/release/` 的 `write_batch_lock` 与 `create_package`（通过 `platform/runtime/observability/engine.py` 的 `reissue_observation_artifact()` 封装）：以旧锁为父、只覆盖 `platform/runtime/observability/signals.json` 的变更字节，生成新 `batchId`、新锁摘要与服务单元输入摘要，并由独立签署方签名；可用时同时生成/校验发行包。
4. 独立签署结果需由包含独立公钥的信任锚验签（测试夹具：`engineering/checks/D03/fixtures/trust-anchor-independent.json`）；原 D01 信任锚不得接受独立签署密钥（`KEY_UNKNOWN`）。
5. 旧仓库中的 `build/distribution/release-lock.json` 永不被覆盖；新批次只写入临时输出目录供复核与证据归档。

## 9. 恢复路径与责任分工

- 责任角色：发布负责人负责判定放行与启动恢复；模块评审人复核证据与恢复结果。
- 恢复优先级按锁定计划 `recoveryPath.strategy` 执行：先阻断流量/关闭入口闸门，回退到上一个已签署、镜像摘要与配置版本均匹配的发行批次，再重新按本手册采集完整窗口证据，`PASS` 后才恢复流量。
- 恢复路径完整步骤以锁定计划 `validationPlan.recoveryPath.steps` 与 `runbook.ref` 为准；当前锁的恢复手册为 `build/distribution/runbook.md`。禁止在窗口过期、采集断开、版本不匹配或旧锁被改写时继续放行。
- 若观测数据缺失或矛盾，保持阻断状态并升级至发布负责人；不得以 `UNKNOWN` 或旧证据替代新采集。

## 10. 限制与未验证项

- 本手册与受控配置模板未在本机之外的真实集群执行 `kubectl apply`；按本卡边界未经授权不接触现场集群与凭据，实际集群应用需由授权发布流程在受控副本核对后执行。
- 测试使用合成密钥夹具与合成业务探测样本，仅用于验证观测引擎、判定逻辑、脱敏与发行守卫；不包含真实用户流量或生产凭据。
- D01 旧发行锁的源码快照对应 D01 时点；D03 新增文件后本卡只验证旧锁签名、计划字段与旧锁字节不变，不要求旧锁匹配 D03 新源码。

## 11. 修订记录

- 2027-01-02：D03 初版。建立结构化日志信封与四单元约定、脱敏规则、四类视图、跨实例诊断、告警时间线与恢复通知、按锁定发行计划判定的场景矩阵、EC331 旧锁不变与 EC332 独立重发流程。
