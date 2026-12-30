# 发行验证计划格式 v1.0

TASK-F06 EC331 交付的验证计划 Schema 为 `engineering/schemas/verification-plan.schema.json`（`$id=urn:hh:schema:verification-plan:1.0`）。D01 后续只签冻结实例；D03 只按计划采集判定，不修改已签计划。

## 必填语义

- `environment.name` 与 `environment.targetFingerprint`：环境与目标指纹（`sha256:` 加 64 位小写十六进制）。
- `artifacts[]`、`ruleDigest`、`configVersion`：被测制品摘要、规则摘要与公开运行配置版本。
- `readinessProbe`：类型、来源、目标与预期，缺来源拒绝（`PLAN_SOURCE_MISSING`）。
- `businessScenario`：场景标识、来源与步骤，至少一步。
- `observation`：`windowSeconds`（观察窗口）、`samplingIntervalSeconds`（采样间隔）、`minimumSamples`（最少样本）、`dataFreshnessSeconds`（数据新鲜度）；缺窗口或窗口内无法采满拒绝（`PLAN_WINDOW_MISSING`、`PLAN_SAMPLE_WINDOW_INCONSISTENT`）。
- `metrics[]`：指标名称、`unit`（单位枚举 `ratio/ms/s/count/bytes/percent`）、`source`（来源）与阈值操作符/数值；缺单位或来源拒绝（`PLAN_UNIT_MISSING`、`PLAN_SOURCE_MISSING`）。
- `alertSource`：阻断告警源；缺来源拒绝。
- `owner`、`runbook`（手册引用和责任人）、`compatibility`（数据兼容性与回退说明）、`recoveryPath`（策略、责任人与步骤）；缺恢复路径拒绝（`PLAN_RECOVERY_MISSING`）。

## 正反例

- 正例：`engineering/fixtures/manifests/verification-plan-valid.json`（只读校验退出 0）。
- 反例：
  - `invalid-plan-missing-window.json`：缺少 `observation.windowSeconds`。
  - `invalid-plan-missing-unit.json`：缺少 `metrics[0].unit`。
  - `invalid-plan-missing-source.json`：缺少 `metrics[0].source`。
  - `invalid-plan-missing-recovery.json`：缺少 `recoveryPath`。

错误路径与 `docs/contracts/manifests.md` 错误定位表一致；所有断言由 `engineering/checks/F06/check.py` 按真实输入执行，未执行项不得视为通过。