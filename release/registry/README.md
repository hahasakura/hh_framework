# 版本中心登记契约（BC-015 / V01）

本目录记录版本中心契约与登记语义说明，代码实现位于 `release/contracts/`，登记样本、版本目录与不可变性反例位于 `engineering/fixtures/versions/`。

## 公开契约

- 入口：`hh.contracts.api.VersionContract`（API-070 `POST /v1/registry`：`kind, name, semver, digest, source, owner_id → artifact_id, version`）。
- 应用服务：`hh.contracts.application.VersionRegistry`，提供 `register(...)`、`environment(applicationId, environment)`、`version(kind, name, semver)`。
- 纯领域：`hh.contracts.domain.Upgrade`（`observe(batch, verified, now)`）、`hh.contracts.domain.CompatibilityRule`（`evaluate(...)`）。

## 关键规则

- 制品类型覆盖 Parent、BOM、Starter、SDK、服务、契约、模板、规则、数据库迁移、接入方制品十类。
- `artifact_id = "art-" + sha256(kind + "|" + name)[0:16]`，为应用稳定标识，不复制应用表；每个制品的新 semver 按登记顺序追加版本号，旧版本不可覆盖。
- 同版本同摘要重复登记幂等，返回原始回执与来源；同版本不同摘要返回 `DIGEST_CONFLICT`，零写入。
- 声明与观测分离：`TARGET_BASELINE` 为应用环境目标基线（声明），`CAPABILITY` 为已部署所用能力（观测）；BOM 推荐值不得登记为已部署能力（`BOM_RECOMMENDATION_ONLY`）。
- `UNAUTHORIZED`、`UNKNOWN_APPLICATION` 先于写入拒绝；升级观测中混合声明与观测的批次返回 `EVIDENCE_MIXED` 且不关单，回退观测必重开；兼容性规则对过期策略、未知候选与显式拒绝一律 `DENY`。

## 验证

```powershell
python -B engineering/verify.py V01
```
