#!/usr/bin/env python3
"""RM07 检查工程验证机制：审计统一验证入口与关键检查器的防绕过/新鲜度/计数/装配约束，并做行为自检。"""
from __future__ import annotations

import json
import re
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECKERS = {
    "H06": ROOT / "engineering/checks/H06/check.py",
    "H07": ROOT / "engineering/checks/H07/check.py",
    "H08": ROOT / "engineering/checks/H08/check.py",
    "H09": ROOT / "engineering/checks/H09/check.py",
    "P02": ROOT / "engineering/checks/P02/check.py",
    "P06": ROOT / "engineering/checks/P06/check.py",
    "P15": ROOT / "engineering/checks/P15/check.py",
    "RM06": ROOT / "engineering/checks/RM06/check.py",
}
VERIFY = ROOT / "engineering/verify.py"
cases = {}
errors = []


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def record(name, fn):
    try:
        detail = fn()
    except Exception as exc:  # noqa: BLE001
        cases[name] = {"status": "failed", "detail": {"error": f"{type(exc).__name__}: {exc}"}}
        errors.append(f"{name}: {exc}")
    else:
        cases[name] = {"status": "passed", "detail": detail or {}}


def load_verify():
    spec = importlib.util.spec_from_file_location("hh_verify_audit", VERIFY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def audit_verify_entry():
    src = VERIFY.read_text(encoding="utf-8")
    for token in ("re.fullmatch(r\"[A-Z]\\d{2}|RM\\d{2}\"", "def remediation_cards()", "if payload.get(\"errors\"):",
                  "if proc.returncode:", "state.read_bytes() != before", "checker.is_symlink()",
                  "if set(groups) != set(card[\"required_checks\"])", "any(\n                not isinstance(k, str) or not k.strip() or v != \"passed\""):
        expect(token in src, f"verify.py missing guard: {token}")
    return {"guards": ["exit_code", "errors", "coverage", "input_immutability", "symlink_check", "rm_id"]}


def audit_checker_freshness():
    details = {}
    for name, path in CHECKERS.items():
        src = path.read_text(encoding="utf-8")
        if name == "P06":
            need = ["started = time.time()", "shutil.rmtree(REPORT_DIR", "missing fresh surefire report",
                    "stale surefire report", "skipped", "failures", "errors", "EXPECTED", "proc.returncode"]
        elif name == "RM06":
            need = ["started = time.time()", "shutil.rmtree(SUREFIRE.parent", "missing or stale surefire report",
                    "skipped == 0", "failures == 0", "errors_count == 0", "total == len(EXPECTED)", "proc.returncode == 0"]
        else:
            need = ["started = time.time()", "shutil.rmtree(SUREFIRE.parent", "missing or stale surefire report",
                    "skipped == 0", "failures == 0", "errors_count == 0", "total == len(EXPECTED)", "proc.returncode == 0",
                    "EXPECTED"]
        missing = [token for token in need if token not in src]
        expect(not missing, f"{name} missing freshness/count guards: {missing}")
        details[name] = "fresh-report+counts+skipped+exit"
    return details


def audit_no_dead_code_bypass():
    bad = []
    pattern = re.compile(r"if False|or True|if True")
    for name, path in CHECKERS.items():
        src = path.read_text(encoding="utf-8")
        for idx, line in enumerate(src.splitlines(), 1):
            if pattern.search(line):
                bad.append(f"{name}:{idx}:{line.strip()[:80]}")
    expect(not bad, f"dead-code bypass in checkers: {bad}")
    return {"scanned": sorted(CHECKERS), "deadCodeBypass": 0}


def audit_source_assertions_not_only_gate():
    # 每个检查器都必须有真实子进程 Maven 执行与用例计数，源码关键词只能作为附加约束
    for name, path in CHECKERS.items():
        src = path.read_text(encoding="utf-8")
        expect("subprocess.run" in src and "mvnw" in src, f"{name} must execute real Maven build")
        expect("total_cases" in src or "total_cases" in src or "total_passed" in src, f"{name} must report counts")
    p06 = CHECKERS["P06"].read_text(encoding="utf-8")
    for token in ("GatewayAuthority", "GatewayStateStore", "JdbcGatewayStateStore", "gateway_context", "POOL_CLAIM_MISSING"):
        expect(token in p06, f"P06 checker missing state contract assertion: {token}")
    h09 = CHECKERS["H09"].read_text(encoding="utf-8")
    for token in ("accessTokenFromH07Port", "requestMatches", "REQUEST_BINDING_MISMATCH", "compensateAccessToken"):
        expect(token in h09, f"H09 checker missing reconciliation contract assertion: {token}")
    return {"realMaven": True, "p06StateContracts": True, "h09ReconcileContracts": True}


def audit_production_assembly():
    assembly = ROOT / "platform/identity/integration/src/main/java/hh/integration/IdentityAssembly.java"
    chain = ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java"
    base = ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainBase.java"
    rm06 = CHECKERS["RM06"].read_text(encoding="utf-8")
    expect(assembly.is_file() and "AccessTokenPort" in assembly.read_text(encoding="utf-8"),
           "production assembly must inject H07 AccessTokenPort")
    chain_src = chain.read_text(encoding="utf-8")
    base_src = base.read_text(encoding="utf-8")
    expect("it18ProductionAssemblyStartupCheck" in chain_src and "DomainGatewayAuthority" in chain_src
           and "JdbcGatewayStateStore" in base_src and "applyGatewaySchema" in base_src,
           "IT-18 real production assembly test required")
    for token in ("DEPENDENCY_MODULES", "platform/identity/integration", "HH_RM_ROOT", "SUREFIRE"):
        expect(token in rm06, f"RM06 checker missing assembly integration token: {token}")
    return {"assembly": "IdentityAssembly+IT-18", "crossModule": "platform/identity/integration"}


def audit_verify_behavior():
    verify = load_verify()
    groups = verify.normalize({"task": "X", "ok": True, "groups": {"ALL": {"a": {"status": "passed"}}}})
    expect(groups == {"ALL": {"a": "passed"}}, "normalize envelope failed")
    verify.validate({"required_checks": ["ALL"], "scenario_ids": {"ALL": []}}, groups)
    for bad_payload in ({"task": "X", "ok": False, "groups": {"ALL": {"a": "passed"}}},
                        {"task": "X", "ok": True, "errors": ["boom"], "groups": {"ALL": {"a": "passed"}}}):
        try:
            verify.normalize(bad_payload)
        except ValueError:
            pass
        else:
            raise AssertionError("normalize must reject failed/error payload")
    for card, bad_groups in (({"required_checks": ["ALL", "EXTRA"], "scenario_ids": {"ALL": [], "EXTRA": []}}, groups),
                             ({"required_checks": ["ALL"], "scenario_ids": {"ALL": []}}, {"ALL": {"a": "failed"}})):
        try:
            verify.validate(card, bad_groups)
        except ValueError:
            pass
        else:
            raise AssertionError("validate must reject coverage/status violation")
    cards = verify.remediation_cards()
    expect({f"RM{n:02d}" for n in range(1, 9)} <= set(cards), f"remediation cards incomplete: {sorted(cards)}")
    expect({f"RM{n:02d}" for n in range(9, 14)} <= set(cards), f"follow-up remediation cards missing: {sorted(cards)}")
    expect(cards["RM06"]["required_checks"] == [f"IT-{n:02d}" for n in range(1, 24)],
           "RM06 required IT-01..IT-23 must be wired into unified verify")
    expect(len({c["definition"] for c in cards.values()}) == len(cards), "remediation definitions must be unique")
    try:
        verify.execute("engineering/checks/RM07/no_such_checker.py")
    except ValueError:
        pass
    else:
        raise AssertionError("execute must reject non-zero/missing checker")
    return {"normalize": True, "validate": True, "remediationCards": 8, "executeRejectsMissing": True}


record("verify_entry_guards", audit_verify_entry)
record("checker_freshness_stale_report_and_counts", audit_checker_freshness)
record("no_dead_code_bypass", audit_no_dead_code_bypass)
record("source_assertions_supplement_real_tests", audit_source_assertions_not_only_gate)
record("production_assembly_and_cross_module_wiring", audit_production_assembly)
record("verify_harness_behavior_self_test", audit_verify_behavior)

passed = sum(1 for v in cases.values() if v["status"] == "passed")
ok = not errors and passed == len(cases)
print(json.dumps({"task": "RM07", "ok": ok, "groups": {"ALL": cases}, "total_passed": passed,
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
