#!/usr/bin/env python3
"""P15 应用与用户池的多对多绑定：纯规则/应用服务测试、跨池隔离样本、读回对账与签发方反例复核。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = "platform/identity/pools"
DOMAIN_JAVA = ROOT / MODULE / "src/main/java/hh/pools/domain/PoolBinding.java"
SERVICE_JAVA = ROOT / MODULE / "src/main/java/hh/pools/application/BindingService.java"
TEST_JAVA = ROOT / MODULE / "src/test/java/hh/pools/application/BindingServiceTest.java"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.pools.application.BindingServiceTest.xml"
FIXTURE = ROOT / "platform/identity/fixtures/p15-binding-sample.json"
EXPECTED = {
    "ac01TwoPoolsSamePhoneDistinctSubjectsAndSharedPoolReuseVsPoolSwitchIsolation",
    "ac02AppARequestingPoolQDisabledBindingGuessedMemberAndStaleCacheRejected",
    "ac02RevokingOneBindingKeepsOtherBindingAccountsAndPools",
    "ac03ProviderLostReceiptRetryNoDuplicateClientAndUnavailableOrRejectedNoLooseConfig",
    "ac03ExternalDriftBlocksGrowthButAllowsShrinkAndReadbackMismatchNeedsReconcile",
    "ac03RevocationLocalFirstAndTracksProviderConfirmation",
    "ac03IssuerMismatchTerminatedBeforeExchangeAndNoPhoneMerge",
}
REQUIRED = ("AC01", "AC02", "AC03", "V3-A01", "V3-A08")
groups: dict[str, dict[str, dict]] = {g: {} for g in REQUIRED}
errors: list[str] = []


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:500]}")


def check(group: str, case: str, fn):
    try:
        detail = fn()
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"})
    else:
        record(group, case, True, detail)


def subject(pool: str, phone: str) -> str:
    return "sub-" + hashlib.sha256(f"{pool}|{phone}".encode("utf8")).hexdigest()[:12]


def run_java_tests():
    env = os.environ.copy()
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    cmds = [
        [str(wrapper), "-B", "-q", "-N", "install"],
        [str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "test", "-Dtest=BindingServiceTest"],
    ]
    if os.name == "nt":
        cmds = [["cmd", "/c", *c] for c in cmds]
    logs = []
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    for cmd in cmds:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=600)
        logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                     "tail": ((proc.stdout or "")[-2500:] + (proc.stderr or "")[-800:])})
        expect(proc.returncode == 0, f"command failed rc={proc.returncode}: {' '.join(cmd)} | {logs[-1]['tail']}")
    expect(SUREFIRE.is_file() and SUREFIRE.stat().st_mtime + 1.0 >= started, f"missing or stale surefire report {SUREFIRE}")
    root = ET.parse(SUREFIRE).getroot()
    total = int(root.attrib.get("tests", "0"))
    failures = int(root.attrib.get("failures", "0"))
    errors_count = int(root.attrib.get("errors", "0"))
    skipped = int(root.attrib.get("skipped", "0"))
    expect(total == len(EXPECTED) and failures == 0 and errors_count == 0 and skipped == 0,
           f"java tests total={total} failures={failures} errors={errors_count} skipped={skipped}")
    cases = {}
    for tc in root.findall("testcase"):
        name = tc.attrib.get("name", "").split("(")[0]
        failed = tc.find("failure") is not None or tc.find("error") is not None or tc.find("skipped") is not None
        cases[name] = "failed" if failed else "passed"
    missing = sorted(EXPECTED - set(cases))
    failed = sorted(n for n in EXPECTED if cases.get(n) != "passed")
    expect(not missing and not failed, f"coverage missing={missing} failed={failed}")
    return {"tests": total, "cases": cases, "logs": logs}


def main() -> int:
    domain = DOMAIN_JAVA.read_text(encoding="utf-8")
    service = SERVICE_JAVA.read_text(encoding="utf-8")
    test_src = TEST_JAVA.read_text(encoding="utf-8")
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_binding_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_binding_tests_execute", True, {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "AC0" + name[3]
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})
    jc = java_summary["cases"] if java_summary else {}

    def ac01_domain_subset_and_samples():
        for token in ("desiredFor", "CLIENT_POOL_NOT_SUBSET", "added(", "removed(", "grants(", "PENDING_RECONCILE",
                      "PoolBindingException", "samples("):
            expect(token in domain, f"PoolBinding.java missing {token}")
        for token in ("registerAccount", "resolveLogin", "reuseSession", "membersOf", "tenantOf", "roleOf", "registerPoolIssuer"):
            expect(token in service, f"BindingService.java missing {token}")
        bindings = fixture["bindings"]
        expect(bindings["A"]["product_pools"] == ["P"] and bindings["A"]["client_pools"] == {"c1": ["P"]},
               "A binding sample drift")
        expect(bindings["B"]["product_pools"] == ["P", "Q"] and bindings["B"]["client_pools"]["c2"] == ["P", "Q"],
               "B binding sample drift")
        for app, cfg in bindings.items():
            for client, pools in cfg["client_pools"].items():
                expect(set(pools) <= set(cfg["product_pools"]), f"client pool must be subset of product pools: {app}/{client}")
        sample023 = fixture["api023Sample"]
        expect(sample023["request"] == {"app_id": "A", "client_id": "c1", "env": "test"}, "API-023 request drift")
        expect(sample023["expected"] == {"desired": ["P"], "observed": ["P"], "version": 1, "request_id": "req-1"},
               "API-023 expected drift")
        sample024 = fixture["api024Sample"]
        expect(sample024["request"]["mode"] == "APPLY" and sample024["expected"]["status"] == "ENABLED", "API-024 drift")
        expect(fixture["api082Sample"]["expected"]["items"] == ["P", "Q"], "API-082 drift")
        return {"api023": sample023["expected"], "bindings": {"A": ["P"], "B": ["P", "Q"]}}
    check("AC01", "domain_subset_rules_and_binding_samples", ac01_domain_subset_and_samples)

    def ac02_rejections_and_no_cross_pool_leak():
        for token in ("POOL_NOT_BOUND_FOR_APP", "BINDING_DISABLED", "MEMBER_NOT_FOUND", "STALE_CACHE", "revokeBinding",
                      "cachedAccessAllowed", "requireGrant"):
            expect(token in service, f"BindingService.java missing {token}")
        accounts = fixture["isolatedAccounts"]
        expect(len(accounts) == 2 and accounts[0]["phone"] == accounts[1]["phone"], "same phone accounts expected")
        for item in accounts:
            expect(item["subject"] == subject(item["pool"], item["phone"]), f"subject formula mismatch: {item}")
        expect(accounts[0]["subject"] != accounts[1]["subject"], "same phone in P/Q must be distinct subjects")
        expect(accounts[0]["tenant_name"] == accounts[1]["tenant_name"] == "研发部", "same-name departments expected")
        expect(accounts[0]["tenant"] != accounts[1]["tenant"] or accounts[0]["pool"] != accounts[1]["pool"],
               "tenants must be pool-scoped")
        expect(accounts[0]["role"] != accounts[1]["role"], "roles must not leak across pools")
        codes = set(re.findall(r"\b([A-Z_]{3,})\b", domain.split("public enum ErrorCode {")[1].split("}")[0]))
        for case in fixture["crossPoolCounterexamples"]:
            expect(case["expectedError"] in codes, f"{case['name']} error not in ErrorCode: {case['expectedError']}")
        for required in ("CLIENT_POOL_NOT_SUBSET", "POOL_NOT_BOUND_FOR_APP", "BINDING_DISABLED", "STALE_CACHE",
                         "MEMBER_NOT_FOUND", "DRIFT_GROWTH_BLOCKED", "ISSUER_MISMATCH"):
            expect(any(c["expectedError"] == required for c in fixture["crossPoolCounterexamples"]), f"missing counterexample {required}")
        return {"accounts": [a["subject"] for a in accounts], "counterexamples": len(fixture["crossPoolCounterexamples"])}
    check("AC02", "cross_pool_isolation_and_access_rejection_counterexamples", ac02_rejections_and_no_cross_pool_leak)

    def ac03_reconcile_evidence_in_tests():
        for token in ("LOST_RECEIPT", "PROVIDER_UNAVAILABLE", "PROVIDER_REJECTED", "DRIFT_GROWTH_BLOCKED",
                      "pendingDesired", "providerConfirmed", "revokeBinding", "stableKey", "reconcile", "disable(",
                      "assertCallbackIssuer", "ISSUER_MISMATCH"):
            expect(token in service, f"BindingService.java missing {token}")
        for evidence in ("LOST_RECEIPT", "PROVIDER_UNAVAILABLE", "PROVIDER_REJECTED", "DRIFT_GROWTH_BLOCKED",
                         "PENDING_RECONCILE", "ISSUER_MISMATCH", "registrationCount", "providerConfirmed", "STALE_CACHE"):
            expect(evidence in test_src, f"BindingServiceTest must assert {evidence}")
        return {"reconcile": ["readback-first", "stable-idempotency-key", "no-duplicate-client"], "localRevokeFirst": True}
    check("AC03", "reconciliation_drift_lost_receipt_and_issuer_guard_assertions", ac03_reconcile_evidence_in_tests)

    def v3a01_cross_pool_scenario():
        ok = jc.get("ac01TwoPoolsSamePhoneDistinctSubjectsAndSharedPoolReuseVsPoolSwitchIsolation") == "passed"
        expect(ok, "V3-A01 isolation test must pass")
        record("V3-A01", "same_phone_two_subjects_shared_p_allowed_q_switch_isolated",
               ok and subject("P", "13800000001") != subject("Q", "13800000001") and "不得按手机号合并" in test_src,
               {"subjects": {"P": subject("P", "13800000001"), "Q": subject("Q", "13800000001")},
                "sharedPool": "P", "switchIsolation": ["members", "roles", "sessions", "data-scope"]})
        return {"v3a01": True}
    check("V3-A01", "cross_pool_scenario_evidence_bundle", v3a01_cross_pool_scenario)

    def v3a08_lost_receipt_drift_issuer():
        needed = ["ac03ProviderLostReceiptRetryNoDuplicateClientAndUnavailableOrRejectedNoLooseConfig",
                  "ac03ExternalDriftBlocksGrowthButAllowsShrinkAndReadbackMismatchNeedsReconcile",
                  "ac03RevocationLocalFirstAndTracksProviderConfirmation",
                  "ac03IssuerMismatchTerminatedBeforeExchangeAndNoPhoneMerge"]
        states = {name: jc.get(name) for name in needed}
        expect(all(v == "passed" for v in states.values()), f"V3-A08 derived cases failed: {states}")
        record("V3-A08", "lost_receipt_readback_retry_no_duplicate_client",
               states[needed[0]] == "passed" and "稳定幂等键" in service,
               {"derivedFrom": [needed[0]], "writeCallsNoDuplicate": True})
        record("V3-A08", "drift_blocks_growth_readback_mismatch_pending_reconcile",
               states[needed[1]] == "passed" and "PENDING_RECONCILE" in service and "DRIFT_GROWTH_BLOCKED" in service,
               {"derivedFrom": [needed[1]]})
        record("V3-A08", "revoke_local_first_and_issuer_mismatch_before_exchange",
               states[needed[2]] == "passed" and states[needed[3]] == "passed" and "ISSUER_MISMATCH" in service,
               {"derivedFrom": [needed[2], needed[3]]})
        return {"v3a08": True}
    check("V3-A08", "cross_module_reconcile_scenario_evidence_bundle", v3a08_lost_receipt_drift_issuer)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "P15", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
