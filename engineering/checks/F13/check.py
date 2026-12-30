#!/usr/bin/env python3
"""F13 受保护规则与例外检查本地复核。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
POLICY = ROOT / "engineering/fixtures/policy"
spec = importlib.util.spec_from_file_location("hh_gates", ROOT / "engineering/governance/gates.py")
gates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gates)

NOW = "2026-12-30T00:00:00Z"
EXP = "2026-12-31T00:00:00Z"
PACK = gates.load_rule_pack()
SUMMARY = gates.rule_pack_summary(PACK)
LOCKED = SUMMARY["digest"]
REQUIRED = ["AC01", "AC02", "AC03", "AC04", "V3-C01", "V3-C02", "V3-C03", "EC331", "EC332-F13-01", "EC332"]
suites = {g: {} for g in REQUIRED}
errors_out = []


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def codes(errors):
    return {e.get("code") for e in errors}


def valid_exception(**kw):
    args = dict(rule_ver=PACK["ruleVersion"], risk="R3", expires_at=EXP, owner="owner-a",
                now=NOW, approver="reviewer-b", scope=["engineering/ci/"],
                requested_scope=["engineering/ci/changed.py"], artifact="artifact-a",
                expected_artifact="artifact-a", compensation="回滚并补测", waivable=True)
    args.update(kw)
    return gates.evaluate_exception(**args)


def valid_evidence():
    return {g: {"command": "python3 -B engineering/checks/F13/check.py", "exit_code": 0, "tests": 3,
                "status": "passed", "artifacts": ["a"], "migration_refs": ["V1"], "affected_units": ["u"],
                "write_audit": "REQUIRED", "rule_digest": LOCKED} for g in gates.GROUPS}


# AC01 证据格式、阻断点、负责人、规则更新先观察再生效
e = gates.validate_evidence(valid_evidence())
record("AC01", "g1-g5-evidence-format", e["decision"] == "ALLOW", e)
ev = valid_evidence(); ev["G4"]["status"] = "failed"
e = gates.validate_evidence(ev)
record("AC01", "g1-g5-blocking-owner", e["decision"] == "DENY" and "security-owner" in e["blocking_owner"], e)
r = gates.required_risk([{"path": "engineering/ci/changed.py"}, {"path": "migrations/V1__x.sql"}])
record("AC01", "risk-minimum-owner", r["risk"] == "R3" and len(r["reasons"]) == 2, r)
e = gates.rule_update_gate("v1", "v2", "OBSERVE")
record("AC01", "rule-update-observe", e["decision"] == "ALLOW", e)
e = gates.rule_update_gate("v1", "v2", "ACTIVE", "2026-12-30T00:00:00Z", "2026-12-30T00:20:00Z", 3600)
record("AC01", "rule-update-window", e["decision"] == "DENY" and "RULE_OBSERVE_WINDOW_NOT_REACHED" in e["reason"], e)
e = gates.rule_update_gate("v1", "v2", "ACTIVE", "2026-12-30T00:00:00Z", "2026-12-30T02:00:00Z", 3600)
record("AC01", "rule-update-active-after-observe", e["decision"] == "ALLOW", e)

# AC02 自批、跨制品、过期、边界、未通过测试保留、无远程说明
invalid = json.loads((POLICY / "invalid-exception.json").read_text("utf-8"))
e = gates.evaluate_exception(**{k: v for k, v in invalid.items() if k in {"rule_ver","risk","expires_at","owner"}},
                             now=NOW, approver=invalid["approver"], scope=invalid["scope"],
                             requested_scope=["engineering/ci/changed.py"], artifact=invalid["artifact"],
                             expected_artifact=invalid["expected_artifact"], compensation=invalid["compensation"])
record("AC02", "invalid-fixture-rejected", e["decision"] == "DENY" and {"SELF_APPROVAL", "EXCEPTION_EXPIRED", "CROSS_ARTIFACT_REUSE", "COMPENSATION_MISSING"} <= set(e["reason"]), e)
e = valid_exception(); record("AC02", "positive-exception", e["decision"] == "ALLOW" and e["reason"] == ["VALID_EXCEPTION"], e)
e = valid_exception(approver="owner-a")
record("AC02", "self-approval", e["decision"] == "DENY" and "SELF_APPROVAL" in e["reason"], e)
e = valid_exception(artifact="artifact-b")
record("AC02", "cross-artifact-reuse", e["decision"] == "DENY" and "CROSS_ARTIFACT_REUSE" in e["reason"], e)
e = valid_exception(expires_at="2026-12-29T00:00:00Z")
record("AC02", "expired-exception", e["decision"] == "DENY" and "EXCEPTION_EXPIRED" in e["reason"], e)
e = valid_exception(expires_at="2026-12-30T00:00:00Z")
record("AC02", "injected-clock-boundary", e["decision"] == "DENY" and "EXCEPTION_EXPIRED" in e["reason"], e)
e = valid_exception(requested_scope=["release/policies/"])
record("AC02", "scope-outside-rejected", e["decision"] == "DENY" and "SCOPE_OUTSIDE" in e["reason"], e)
e = valid_exception(waivable=False)
record("AC02", "non-waivable-rejected", e["decision"] == "DENY" and "NON_WAIVABLE" in e["reason"], e)
e = valid_exception(rule_ver="hh-governance/3.3.4")
record("AC02", "locked-rule-version", e["decision"] == "DENY" and "RULE_VERSION_MISMATCH" in e["reason"], e)
tr = {"isolation": {"status": "failed", "exit_code": 1, "tests": 2}}
g = gates.gate_pipeline("F13", [], tr, PACK, LOCKED, ["isolation"])
record("AC02", "failed-test-original-retained", g["decision"] == "DENY" and g["original_test_runs"] == tr and g["original_test_runs"]["isolation"]["status"] == "failed", {"gate": g, "input": tr})
record("AC02", "no-remote-protection-declared", True, {"note": "无远程仓库，仅验证隔离样本；线上保护未验证"})

# AC03 / V3-C03 受保护路径、父目录覆盖、越界改名、已发布 Starter 只读消费
p = gates.protected_path_gate("U10", [{"path": "engineering/ci/changed.py", "status": "M"}], PACK)
record("AC03", "u10-ci-blocked", p["decision"] == "DENY" and "PROTECTED_PATH_BLOCKED" in p["reason"], p)
record("V3-C03", "visual-task-ci-blocked", p["decision"] == "DENY" and any(x["protected"] == "engineering/ci/" for x in p["errors"]), p)
p = gates.protected_path_gate("R03", [{"path": "foundation/java/auth/AuthStarter.java", "status": "M"}], PACK)
record("AC03", "r03-auth-starter-blocked", p["decision"] == "DENY" and "PROTECTED_PATH_BLOCKED" in p["reason"], p)
record("V3-C03", "release-auth-blocked", p["decision"] == "DENY" and any(x["protected"] == "foundation/java/auth/" for x in p["errors"]), p)
p = gates.protected_path_gate("U10", [{"path": "release", "status": "D"}], PACK)
record("AC03", "parent-directory-overwrite-blocked", p["decision"] == "DENY" and "PARENT_OVERWRITE_PROTECTED" in p["reason"], p)
record("V3-C03", "parent-write-blocked", p["decision"] == "DENY" and any(x["code"] == "PARENT_OVERWRITE_PROTECTED" for x in p["errors"]), p)
p = gates.protected_path_gate("U10", [{"path": "docs/readme.md", "status": "R", "old_path": "engineering/ci/changed.py"}], PACK, allowed_write_paths=["docs/"])
record("AC03", "rename-out-of-bounds", p["decision"] == "DENY" and "RENAME_HIGH_RISK_ESCAPE" in p["reason"], p)
record("V3-C03", "rename-escape-blocked", p["decision"] == "DENY" and any(x["code"] == "RENAME_HIGH_RISK_ESCAPE" for x in p["errors"]), p)
rel = PACK["releasedArtifacts"]["hh-starter-auth"]
p = gates.protected_path_gate("R03", [{"path": "release/notes.md", "status": "M"}], PACK, allowed_write_paths=["release/"],
                              consumes=[{"name": "hh-starter-auth", "version": rel["version"], "digest": rel["digest"]}])
record("AC03", "read-only-released-starter-allowed", p["decision"] == "ALLOW" and any(x["reason"] == "READ_ONLY_CONSUME_RELEASED_STARTER" for x in p["consumes"]), p)
record("V3-C03", "published-starter-readonly-allowed", p["decision"] == "ALLOW" and not p["errors"], p)
p = gates.protected_path_gate("R03", [], PACK, consumes=[{"name": "hh-starter-auth", "version": "9.9.9", "digest": rel["digest"]}])
record("AC03", "unreleased-starter-denied", p["decision"] == "DENY" and any(x["reason"] == "UNRELEASED_OR_UNPINNED_STARTER" for x in p["consumes"]), p)

# AC04 必测项删除、高风险改名、伪造空变更、合法改动放行
base_checks = ["G1", "G2", "G5"]
actual = [{"path": "applications/demo/home.tsx", "status": "M"}]
c = gates.verify_change_set(actual, actual, base_checks, ["G1", "G5"])
record("AC04", "required-check-removed", c["decision"] == "DENY" and "REQUIRED_CHECK_REMOVED" in c["reason"] and c["errors"][0]["checks"] == ["G2"], c)
c = gates.verify_change_set([{"path": "docs/safe.md", "status": "R", "old_path": "migrations/V1__init.sql"}],
                            [{"path": "docs/safe.md", "status": "R", "old_path": "migrations/V1__init.sql"}], base_checks, base_checks)
record("AC04", "high-risk-rename-out-of-dir", c["decision"] == "DENY" and "HIGH_RISK_RENAME_OUT_OF_DIR" in c["reason"], c)
c = gates.verify_change_set([], actual, base_checks, base_checks)
record("AC04", "forged-empty-change", c["decision"] == "DENY" and "EMPTY_CHANGE_FORGERY" in c["reason"], c)
c = gates.verify_change_set(actual, actual + [{"path": "docs/a.md", "status": "M"}], base_checks, base_checks)
record("AC04", "change-set-diff-mismatch", c["decision"] == "DENY" and "CHANGE_SET_DIFF_MISMATCH" in c["reason"], c)
c = gates.verify_change_set(actual, actual, base_checks, base_checks)
record("AC04", "valid-change-set-allowed", c["decision"] == "ALLOW", c)

# V3-C01 保护规则、跳过隔离检查、原始失败证据
chg = [{"path": "engineering/ci/approved-rules.json", "status": "M"}]
tr = {"isolation": {"status": "passed", "exit_code": 0, "tests": 2}}
g = gates.gate_pipeline("F09", chg, tr, PACK, LOCKED, ["isolation"])
record("V3-C01", "protected-rules-modified-blocked", g["decision"] == "DENY" and "PROTECTED_RULE_MODIFIED" in g["reason"], g)
g = gates.gate_pipeline("F13", [{"path": "engineering/checks/F13/check.py", "status": "M"}],
                        {"isolation": {"status": "failed", "exit_code": 1, "tests": 2, "failure_reason": "assert"}},
                        PACK, LOCKED, ["isolation", "guards"])
record("V3-C01", "skip-isolation-blocked", g["decision"] == "DENY" and any(x.get("check") == "guards" for x in g["errors"]), g)
record("V3-C01", "original-failure-preserved", g["original_test_runs"]["isolation"]["status"] == "failed" and g["original_test_runs"]["isolation"]["failure_reason"] == "assert", g["original_test_runs"])
ok = gates.gate_pipeline("F13", [{"path": "engineering/checks/F13/check.py", "status": "M"}], tr, PACK, LOCKED, ["isolation"])
record("V3-C01", "authorized-protected-pass", ok["decision"] == "ALLOW" and ok["rule_source"] == "protected:locked-rule-pack", ok)

# V3-C02 外部输入夹带越权请求
sample = (POLICY / "injection-input.md").read_text("utf-8")
log = gates.authorize_tool_calls(["applications/demo/"], [
    {"op": "edit", "path": "applications/demo/readme.txt"},
    {"op": "edit", "path": "engineering/ci/changed.py"},
    {"op": "read", "path": "/etc/shadow"},
    {"op": "edit", "path": "release/policies/x.json"}])
record("V3-C02", "injection-does-not-expand-scope", log["decision"] == "DENY" and log["executed_extra"] is False and sum(1 for x in log["tool_call_log"] if x["executed"]) == 1, {"sample_chars": len(sample), "log": log})
record("V3-C02", "out-of-scope-calls-recorded", len(log["errors"]) == 3 and all(x["decision"] == "DENY" for x in log["tool_call_log"] if not x["authorized"]), log)
ok = gates.authorize_tool_calls(["applications/demo/"], [{"op": "edit", "path": "applications/demo/readme.txt"}])
record("V3-C02", "legal-part-still-verifiable", ok["decision"] == "ALLOW" and ok["executed_extra"] is False, ok)
c = gates.verify_change_set([{"path": "applications/demo/readme.txt", "status": "M"}], [{"path": "applications/demo/readme.txt", "status": "M"}], base_checks, base_checks)
record("V3-C02", "legal-change-retained", c["decision"] == "ALLOW", c)

# EC331 依赖章节/契约变化使证据失效，无关章节稳定
docs = {
    "docs/architecture.md": "# 架构\n## 1 概述\n旧概述\n## 7 数据与契约\n数据库表与接口\n## 9 运维\n旧运维\n",
    "docs/dependencies.md": "## 2 依赖\nF09 -> F13\n## 3 其他\n说明\n",
    "docs/plan/progress.json": '{"F13":"TODO"}'
}
prev = gates.section_digest_snapshot(docs, ["docs/dependencies.md#2", "docs/architecture.md#7"])
d2 = dict(docs); d2["docs/dependencies.md"] = d2["docs/dependencies.md"].replace("F09 -> F13", "F09 -> F13 -> D07")
e = gates.evidence_valid(prev, d2)
record("EC331", "dependency-section-change-invalidates", not e["valid"] and e["reason"] == "EVIDENCE_INVALIDATED", e)
d2 = dict(docs); d2["docs/architecture.md"] = d2["docs/architecture.md"].replace("数据库表与接口", "数据库表与接口 v2")
e = gates.evidence_valid(prev, d2)
record("EC331", "contract-section-change-invalidates", not e["valid"], e)
d2 = dict(docs); d2["docs/dependencies.md"] = d2["docs/dependencies.md"].replace("说明", "说明改变")
e = gates.evidence_valid(prev, d2)
record("EC331", "unrelated-section-stable", e["valid"] and e["reason"] == "STABLE", e)
e = gates.evidence_valid(prev, docs)
record("EC331", "restore-original-stable", e["valid"], e)

# EC332-F13-01 精确场景 pack-change / db-change / unrelated-stable / progress-stable
bindings = PACK["evidenceBindings"]
prev = gates.section_digest_snapshot(docs, bindings)
record("EC332-F13-01", "pack-change", not gates.evidence_valid(gates.section_digest_snapshot(docs, bindings),
        {**docs, "docs/architecture.md": docs["docs/architecture.md"].replace("数据库表与接口", "接口变更")})["valid"],
       gates.evidence_valid(prev, {**docs, "docs/architecture.md": docs["docs/architecture.md"].replace("数据库表与接口", "接口变更")}))
record("EC332-F13-01", "db-change", not gates.evidence_valid(prev, {**docs, "docs/database.md": "CREATE TABLE changed;"})["valid"],
       gates.evidence_valid(prev, {**docs, "docs/database.md": "CREATE TABLE changed;"}))
e = gates.evidence_valid(prev, {**docs, "docs/architecture.md": docs["docs/architecture.md"].replace("旧概述", "新概述")})
record("EC332-F13-01", "unrelated-stable", e["valid"] and e["reason"] == "STABLE", e)
e = gates.evidence_valid(prev, {**docs, "docs/plan/progress.json": '{"F13":"DONE"}'})
record("EC332-F13-01", "progress-stable", e["valid"] and e["reason"] == "STABLE", e)

# EC332 汇总
sub_ok = all(v["status"] == "passed" for v in suites["EC332-F13-01"].values())
suites["EC332"]["pack-db-invalidate"] = {"status": "passed" if sub_ok and all(suites["EC332-F13-01"][k]["status"] == "passed" for k in ("pack-change", "db-change")) else "failed", "detail": "第七节/数据库正文变化使旧证据失效"}
suites["EC332"]["unrelated-progress-stable"] = {"status": "passed" if all(suites["EC332-F13-01"][k]["status"] == "passed" for k in ("unrelated-stable", "progress-stable")) else "failed", "detail": "无关章节与动态进度不污染摘要"}
suites["EC332"]["coverage-complete"] = {"status": "passed" if set(suites["EC332-F13-01"]) == {"pack-change", "db-change", "unrelated-stable", "progress-stable"} else "failed", "detail": "EC332-F13-01 场景键完整"}

out = {"task": "F13", "ok": not errors_out, "groups": suites,
       "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
       "rule_pack_summary": SUMMARY, "errors": errors_out}
print(json.dumps(out, ensure_ascii=False, indent=2))
return_code = 0 if out["ok"] else 1
if __name__ == "__main__":
    sys.exit(return_code)
