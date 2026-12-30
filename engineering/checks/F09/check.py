#!/usr/bin/env python3
"""F09 持续集成与模块依赖检查本地复核。"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WORK = HERE / "fixtures"


def load_changed():
    spec = importlib.util.spec_from_file_location("hh_ci_changed", ROOT / "engineering/ci/changed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


changed = load_changed()
passed = {"AC01": {}, "AC02": {}, "AC03": {}, "EC331": {}, "EC332-F09-01": {}, "EC332-F09-02": {}, "EC332": {}}
errors_out = []


def record(group, case, ok, detail):
    passed[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def codes(errors):
    return {e.get("code") for e in errors}


def fields(errors):
    return {e.get("path") for e in errors}


def valid_fixture(root: Path):
    (root / "contracts").mkdir(parents=True, exist_ok=True)
    (root / "applications/demo/src").mkdir(parents=True, exist_ok=True)
    (root / "migrations").mkdir(parents=True, exist_ok=True)
    (root / "build/ci").mkdir(parents=True, exist_ok=True)
    (root / "contracts/demo.md").write_text("# demo\n", "utf-8")
    (root / "applications/demo/src/routes.ts").write_text("export const routes = ['/demo'];\n", "utf-8")
    (root / "migrations/V1__init.sql").write_text("create table demo(id int);\n", "utf-8")
    (root / "platform.yaml").write_text(
        "schemaVersion: '1.0'\nappId: hh-demo\ncontracts:\n  - id: demo-contract\n    ref: contracts/demo.md\n", "utf-8")
    module = {
        "schemaVersion": "1.0", "moduleId": "hh.demo", "semver": "1.0.0", "owner": "demo-owner",
        "resources": [{"resourceId": "demo.home", "type": "FEATURE", "actionId": ["demo.read", "demo.submit"]}],
        "interfaces": [
            {"interfaceId": "getDemo", "classification": "USER_OPERATION", "protocol": "HTTP",
             "method": "GET", "path": "/v1/demo", "operationId": "getDemo", "source": "applications/demo/src/routes.ts"},
            {"interfaceId": "submitDemo", "classification": "USER_OPERATION", "protocol": "HTTP",
             "method": "POST", "path": "/v1/demo/submit", "operationId": "submitDemo", "source": "applications/demo/src/routes.ts"}
        ],
        "actions": [
            {"actionId": "demo.read", "kind": "READ_ONLY", "primary": True, "interfaceId": "getDemo"},
            {"actionId": "demo.submit", "kind": "SIDE_EFFECT", "primary": True, "interfaceId": "submitDemo",
             "audit": {"mode": "REQUIRED", "owner": "demo-owner", "resource": "demo.item"}}
        ]
    }
    (root / "hh-module.json").write_text(json.dumps(module, ensure_ascii=False, indent=2), "utf-8")
    openapi = {"openapi": "3.0.3", "paths": {
        "/v1/demo": {"get": {"operationId": "getDemo"}},
        "/v1/demo/submit": {"post": {"operationId": "submitDemo"}}
    }}
    (root / "openapi.json").write_text(json.dumps(openapi, indent=2), "utf-8")
    rules = json.loads((ROOT / "build/ci/approved-rules.json").read_text("utf-8"))
    (root / "build/ci/approved-rules.json").write_text(json.dumps(rules, ensure_ascii=False), "utf-8")
    return [{"path": "platform.yaml", "status": "M"}, {"path": "hh-module.json", "status": "M"},
            {"path": "openapi.json", "status": "M"}, {"path": "migrations/V2__add.sql", "status": "A"}]


def base_changes():
    return [{"path": "platform.yaml", "status": "M"}, {"path": "hh-module.json", "status": "M"},
            {"path": "openapi.json", "status": "M"}, {"path": "migrations/V2__add.sql", "status": "A"}]


def run_eval(root, changes, executed=None, rules_root=None, units=None):
    return changed.evaluate(root, changes, units or ["fixture-unit"],
                            executed if executed is not None else ["F03", "F06", "F07"], rules_root)


def case_root(tmp: Path, name: str):
    p = tmp / name
    p.mkdir(parents=True, exist_ok=True)
    valid_fixture(p)
    return p


def main():
    # AC01: 干净副本最小构建 + 所有已注册离线检查
    with tempfile.TemporaryDirectory(prefix="hh-f09-ac01-") as td:
        clean = Path(td) / "clean"
        ignore = shutil.ignore_patterns("node_modules", "target", "dist", ".git", ".hh-evidence", ".hh-tmp", "__pycache__", "*.pyc", ".m2")
        shutil.copytree(ROOT, clean, ignore=ignore)
        registry = json.loads((clean / "engineering/ci/registry.json").read_text("utf-8"))
        results = []
        total_cases = 0
        compile_ok = subprocess.run([sys.executable, "-m", "py_compile", "engineering/ci/changed.py", "engineering/checks/F09/check.py"],
                                    cwd=clean, capture_output=True, text=True)
        results.append({"name": "min-build-pycompile", "exit_code": compile_ok.returncode, "tests": 2})
        for item in registry["offlineChecks"]:
            cmd = list(item["command"])
            if cmd and cmd[0] in ("python3", "python"):
                cmd[0] = sys.executable
            p = subprocess.run(cmd, cwd=clean, capture_output=True, text=True, timeout=180)
            cnt = 0
            try:
                data = json.loads(p.stdout.strip().splitlines()[-1])
                def count(x):
                    n = 0
                    if isinstance(x, dict):
                        for v in x.values():
                            if isinstance(v, str) and v in {"passed", "failed"}:
                                n += 1
                            else:
                                n += count(v)
                    return n
                cnt = count(data)
            except Exception:
                cnt = 1 if p.returncode == 0 else 0
            total_cases += cnt
            results.append({"name": item["id"], "exit_code": p.returncode, "tests": cnt,
                            "failure": "" if p.returncode == 0 else (p.stdout + p.stderr)[-500:]})
        ok = compile_ok.returncode == 0 and all(r["exit_code"] == 0 and r["tests"] > 0 for r in results) and total_cases > 0
        record("AC01", "clean-copy-all-offline", ok,
               {"executed": results, "total_cases": total_cases, "failure_reason": "" if ok else "clean copy check failed"})
        # 初态夹具 + 无效输入，拒绝且零写入
        empty = Path(td) / "empty"
        empty.mkdir()
        before = sorted(str(p.relative_to(empty)) for p in empty.rglob("*"))
        try:
            raw = json.loads((WORK / "invalid-changes.json").read_text("utf-8"))["changes"]
            rep = changed.evaluate(empty, raw, [], ["F03", "F06", "F07"])
            after = sorted(str(p.relative_to(empty)) for p in empty.rglob("*"))
            ok = (not rep["ok"] and rep["errors"][0]["code"] == "INVALID_INPUT" and before == after)
            record("AC02", "empty-invalid-no-write", ok, {"errors": rep["errors"], "before": before, "after": after})
        except Exception as exc:
            record("AC02", "empty-invalid-no-write", False, {"exception": str(exc)})

    # AC02 四个负例 + 正例
    with tempfile.TemporaryDirectory(prefix="hh-f09-ac02-") as td:
        tmp = Path(td)
        r = case_root(tmp, "positive")
        rep = run_eval(r, base_changes())
        record("AC02", "positive-baseline", rep["ok"], {"errors": rep["errors"]})

        # 1 平台引用应用私有类
        r = case_root(tmp, "platform-private")
        p = r / "platform.yaml"
        p.write_text(p.read_text("utf-8").replace("contracts/demo.md", "applications/demo/src/Private.java"), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and "PLATFORM_REFERENCES_APP_PRIVATE" in codes(rep["errors"]) and any(
            "platform.yaml:contracts[0].ref" == e["path"] for e in rep["errors"])
        record("AC02", "platform-private-class", ok, {"errors": rep["errors"]})

        # 2 越界写入
        r = case_root(tmp, "out-of-bounds")
        rep = run_eval(r, base_changes() + [{"path": "outside/evil.txt", "status": "A"}])
        ok = not rep["ok"] and any(e["code"] == "OUT_OF_BOUNDS_WRITE" and e["path"] == "outside/evil.txt" for e in rep["errors"])
        record("AC02", "out-of-bounds-write", ok, {"errors": rep["errors"]})

        # 3 缺清单引用
        r = case_root(tmp, "missing-ref")
        p = r / "platform.yaml"
        p.write_text(p.read_text("utf-8").replace("contracts/demo.md", "contracts/missing.md"), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "MANIFEST_REFERENCE_MISSING" and "platform.yaml:contracts[0].ref" == e["path"] for e in rep["errors"])
        record("AC02", "manifest-reference-missing", ok, {"errors": rep["errors"]})

        # 4 跳过必跑检查
        r = case_root(tmp, "skip-check")
        rep = run_eval(r, base_changes(), executed=["F03", "F06"])
        ok = not rep["ok"] and any(e["code"] == "REQUIRED_CHECK_SKIPPED" and "F07" in e.get("missing", []) for e in rep["errors"])
        record("AC02", "required-check-skipped", ok, {"errors": rep["errors"]})

        # 受控来源缺失 / 分支内同名规则
        r = case_root(tmp, "rules-missing")
        (r / "build/ci/approved-rules.json").unlink()
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and "RULES_SOURCE_MISSING" in codes(rep["errors"])
        record("AC02", "rules-source-missing", ok, {"errors": rep["errors"]})
        r = case_root(tmp, "rules-branch")
        rep = run_eval(r, base_changes() + [{"path": "build/ci/approved-rules.json", "status": "M"}])
        ok = not rep["ok"] and "RULES_FROM_TASK_BRANCH" in codes(rep["errors"])
        record("AC02", "rules-from-task-branch", ok, {"errors": rep["errors"]})

    # AC03 六个最小夹具负例
    with tempfile.TemporaryDirectory(prefix="hh-f09-ac03-") as td:
        tmp = Path(td)
        # 未分类接口
        r = case_root(tmp, "unclassified")
        m = json.loads((r / "hh-module.json").read_text("utf-8"))
        m["interfaces"][0].pop("classification")
        (r / "hh-module.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "UNCLASSIFIED_INTERFACE" and "interfaces[0].classification" in e["path"] for e in rep["errors"])
        record("AC03", "unclassified-interface", ok, {"errors": rep["errors"]})

        # 方法错配
        r = case_root(tmp, "method")
        o = json.loads((r / "openapi.json").read_text("utf-8"))
        o["paths"]["/v1/demo/submit"]["post"]["operationId"] = "wrongOp"
        (r / "openapi.json").write_text(json.dumps(o, ensure_ascii=False), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "METHOD_MISMATCH" and "interfaces[1].operationId" in e["path"] for e in rep["errors"])
        record("AC03", "method-mismatch", ok, {"errors": rep["errors"]})

        # 孤立按钮
        r = case_root(tmp, "orphan")
        m = json.loads((r / "hh-module.json").read_text("utf-8"))
        m["resources"][0]["actionId"] = ["demo.read"]
        (r / "hh-module.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "ORPHAN_ACTION" and "actions[1].actionId" in e["path"] for e in rep["errors"])
        record("AC03", "orphan-action", ok, {"errors": rep["errors"]})

        # 内部路径混入公开契约
        r = case_root(tmp, "internal-public")
        m = json.loads((r / "hh-module.json").read_text("utf-8"))
        m["interfaces"][0]["classification"] = "INTERNAL_CAPABILITY"
        (r / "hh-module.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "INTERNAL_PATH_IN_PUBLIC_CONTRACT" and "interfaces[0].path" in e["path"] for e in rep["errors"])
        record("AC03", "internal-path-public-contract", ok, {"errors": rep["errors"]})

        # 漏审计
        r = case_root(tmp, "audit")
        m = json.loads((r / "hh-module.json").read_text("utf-8"))
        m["actions"][1].pop("audit")
        (r / "hh-module.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")
        rep = run_eval(r, base_changes())
        ok = not rep["ok"] and any(e["code"] == "WRITE_AUDIT_MISSING" and "actions[1].audit" in e["path"] for e in rep["errors"])
        record("AC03", "missing-write-audit", ok, {"errors": rep["errors"]})

        # 旧迁移修改
        r = case_root(tmp, "old-migration")
        rep = run_eval(r, base_changes() + [{"path": "migrations/V1__init.sql", "status": "M", "applied": True}])
        ok = not rep["ok"] and any(e["code"] == "OLD_MIGRATION_MODIFIED" and e["path"] == "migrations/V1__init.sql" for e in rep["errors"])
        record("AC03", "old-migration-modified", ok, {"errors": rep["errors"]})

        # 恢复正例
        r = case_root(tmp, "restore")
        rep = run_eval(r, base_changes())
        record("AC03", "restore-positive", rep["ok"], {"errors": rep["errors"]})

    # EC331 响应变异、摘要格式、测试完整编号、恢复正例
    valid_result = {"task": "F09", "definition": "e5d24f8e952ac6e83443223cffa8d4da7ff06568575dca924b37bf44094b6ab8",
                    "revision": "a" * 64, "rule_version": "hh-governance/3.3.5", "run_id": "run-1",
                    "checks": {"AC01": {"status": "passed", "tests": 1, "exit_code": 0}}}
    valid_tests = {"suites": {"AC01": {"cases": {"TEST-010-AC01": {"status": "passed"}}}}}
    e = changed.validate_evidence_summary(valid_result, valid_tests)
    record("EC331", "positive-evidence-contract", not e, {"errors": e})
    mut = json.loads(json.dumps(valid_result)); mut["checks"]["AC01"]["status"] = "unknown"
    e = changed.validate_evidence_summary(mut, valid_tests)
    record("EC331", "response-mutation", any(x["code"] == "INVALID_CHECK_STATUS" and "AC01.status" in x["path"] for x in e), {"errors": e})
    mut = json.loads(json.dumps(valid_result)); mut["revision"] = "xyz"
    e = changed.validate_evidence_summary(mut, valid_tests)
    record("EC331", "summary-format-digest", any(x["code"] == "DIGEST_FORMAT_INVALID" and x["path"].endswith("revision") for x in e), {"errors": e})
    bad_tests = {"suites": {"AC01": {"cases": {}}}}
    e = changed.validate_evidence_summary(valid_result, bad_tests)
    record("EC331", "test-numbering-complete", any(x["code"] == "TEST_CASE_MISSING" for x in e), {"errors": e})
    restore = changed.validate_evidence_summary(valid_result, valid_tests)
    record("EC331", "restore-positive", not restore, {"errors": restore})
    summary = changed.render_summary({"ok": True, "rule_version": "hh-governance/3.3.5", "changes": [{}],
                                      "affected_units": ["fixture-unit"], "required_checks": ["F06"], "errors": [],
                                      "groups": {g: {"hits": [], "errors": []} for g in changed.GROUPS}})
    record("EC331", "summary-format", all(x in summary for x in ("G1", "G2", "G3", "G4", "G5", "hh-governance/3.3.5")), {"summary": summary})

    # EC332-F09-01 0/100/101、非法时间、重复、交集
    now = "2026-12-30T00:00:00Z"
    exp = "2026-12-30T01:00:00Z"
    e = changed.validate_change_intent([], [], exp, now)
    record("EC332-F09-01", "zero", any(x["code"] == "EMPTY_CHANGE_SET" and x["path"] == "entries" and x.get("total") == 0 for x in e), {"errors": e})
    e = changed.validate_change_intent([{"resource_id": f"r{i}"} for i in range(100)], [], exp, now)
    record("EC332-F09-01", "hundred", not e, {"errors": e, "total": 100})
    e = changed.validate_change_intent([{"resource_id": f"r{i}"} for i in range(101)], [], exp, now)
    record("EC332-F09-01", "overflow", any(x["code"] == "CHANGE_LIMIT_EXCEEDED" and x["path"] == "entries" and x.get("total") == 101 for x in e), {"errors": e})
    e = changed.validate_change_intent([{"resource_id": "r1"}], [], "2026/12/30 01:00", now)
    record("EC332-F09-01", "invalid-time", any(x["code"] == "INVALID_EXPIRY" and x["path"] == "expires_at" and x.get("expires_at") == "2026/12/30 01:00" for x in e), {"errors": e})
    e = changed.validate_change_intent([{"resource_id": "r1"}, {"resource_id": "r1"}], [], exp, now)
    record("EC332-F09-01", "duplicate", any(x["code"] == "DUPLICATE_ITEM" and x["path"] == "entries[1].resource_id" and x.get("resource_id") == "r1" for x in e), {"errors": e})
    e = changed.validate_change_intent([{"resource_id": "r1"}], [{"resource_id": "r1"}], exp, now)
    record("EC332-F09-01", "overlap", any(x["code"] == "OVERLAP_ITEM" and x["path"] == "removed[0].resource_id" and x.get("resource_id") == "r1" for x in e), {"errors": e})

    # EC332-F09-02 preview/apply/blocked/version/coverage/status-fields
    req = {"role": {"role_id": "r1", "name": "研发组", "version": 1}, "expected_version": 1, "mode": "PREVIEW",
           "binding_changes": [{"operation": "ADD", "resource_id": "r1"}, {"operation": "ADD", "resource_id": "r2"},
                               {"operation": "REMOVE", "resource_id": "r3"}]}
    preview = {"mode": "PREVIEW", "role_id": "r1", "version": 1, "preview_ref": "pv1",
               "expires_at": exp, "added": ["r1"], "reauthorized": ["r2"], "removed": ["r3"], "blocked": []}
    e = changed.validate_role_flow(req, preview, None, now)
    ok = not e and not changed.validate_role_flow(req, preview, {"mode": "APPLY", "role_id": "r1", "version": 1,
                                                                   "added": ["r1"], "reauthorized": ["r2"], "removed": ["r3"], "blocked": []}, now)
    record("EC332-F09-02", "preview", ok, {"errors": e})
    apply_bad = {"mode": "APPLY", "preview_ref": "pv1", "role_id": "r1", "version": 1}
    e = changed.validate_role_flow(req, preview, apply_bad, now)
    record("EC332-F09-02", "apply", any(x["code"] == "APPLY_HAS_PREVIEW_REF" and x["path"] == "apply.preview_ref" for x in e), {"errors": e})
    blocked_preview = dict(preview, added=["r1"], reauthorized=[], removed=["r3"], blocked=["r2"])
    e = changed.validate_role_flow(req, blocked_preview, {"mode": "APPLY"}, now)
    record("EC332-F09-02", "blocked", any(x["code"] == "BLOCKED_APPLY" and x["path"] == "preview.blocked" for x in e), {"errors": e})
    bad_req = json.loads(json.dumps(req)); bad_req["expected_version"] = 2
    e = changed.validate_role_flow(bad_req, None, None, now)
    record("EC332-F09-02", "version", any(x["code"] == "VERSION_MISMATCH" and x["path"] == "role.version" and x.get("expected") == 2 and x.get("actual") == 1 for x in e), {"errors": e})
    bad_prev = dict(preview, added=["r1"], reauthorized=[], removed=[], blocked=[])
    e = changed.validate_role_flow(req, bad_prev, None, now)
    record("EC332-F09-02", "coverage", any(x["code"] == "PREVIEW_COVERAGE_MISMATCH" and x["path"] == "preview.added" and "r2" in x.get("missing", []) for x in e), {"errors": e})
    status_cases = [
        ({"status": "PROCESSING"}, True), ({"status": "UNKNOWN"}, True),
        ({"status": "APPLIED", "result_ref": "op1"}, True), ({"status": "FAILED", "reason_code": "RATE_LIMITED"}, True),
        ({"status": "EXPIRED"}, True), ({"status": "APPLIED"}, False), ({"status": "APPLIED", "result_ref": "op1", "reason_code": "X"}, False),
        ({"status": "FAILED"}, False), ({"status": "FAILED", "reason_code": "X", "result_ref": "op1"}, False),
        ({"status": "PROCESSING", "result_ref": "op1"}, False), ({"status": "UNKNOWN", "reason_code": "X"}, False),
        ({"status": "EXPIRED", "result_ref": "op1"}, False), ({"status": "DONE"}, False)]
    status_ok = True
    details = []
    for obj, expected_pass in status_cases:
        es = changed.validate_lookup_status(obj)
        actual_pass = not es
        if actual_pass != expected_pass:
            status_ok = False
        details.append({"input": obj, "expected_pass": expected_pass, "errors": es})
    record("EC332-F09-02", "status-fields", status_ok, {"cases": details})

    # EC332 汇总组
    all_groups_ok = all(all(v["status"] == "passed" for v in passed[g].values()) for g in ("EC332-F09-01", "EC332-F09-02"))
    passed["EC332"]["summary"] = {"status": "passed" if all_groups_ok else "failed",
                                  "detail": {"EC332-F09-01": passed["EC332-F09-01"], "EC332-F09-02": passed["EC332-F09-02"]}}
    passed["EC332"]["coverage-complete"] = {"status": "passed" if set(passed["EC332-F09-01"]) == {"zero", "hundred", "overflow", "invalid-time", "duplicate", "overlap"} and set(passed["EC332-F09-02"]) == {"preview", "apply", "blocked", "version", "coverage", "status-fields"} else "failed", "detail": "all required scenario ids present"}

    out = {"task": "F09", "ok": not errors_out, "groups": passed, "total_passed": sum(1 for g in passed for v in passed[g].values() if v["status"] == "passed"), "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
