#!/usr/bin/env python3
"""V02 汇合声明、构建清单与 K8s 部署回执：真实测试、三份脱敏样本与混合状态断言复核。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = "release/receipts"
OBS_JAVA = ROOT / MODULE / "src/main/java/hh/receipts/domain/Observation.java"
SVC_JAVA = ROOT / MODULE / "src/main/java/hh/receipts/application/ReceiptService.java"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.receipts.application.ReceiptServiceTest.xml"
META = ROOT / "engineering/metadata/platform.yaml"
RECEIPTS = ROOT / "engineering/k8s/receipts"
EXPECTED = {
    "ac01TwoBatchesDifferentDigestsPreserveDetailsAndMeasuredTrafficShares",
    "ac01UnmeasurableTrafficIsMarkedUnknownNotFabricated",
    "ac01HigherBuildVersionDoesNotOverwriteOnlineBatchDetails",
    "ac01DisabledBuildDoesNotChangeCurrentRunningVersion",
    "ac02MissingStaleUntrustedReceiptsNeedVerification",
    "ac02ConflictingDigestsForSameBatchKeepHistoryAndNeedVerification",
    "ac02ReplicaCountOrLatestPodAloneCannotProveFullSwitch",
    "ac02TrafficSharesSumInvalidNeedsVerification",
    "ac02UnauthorizedAndInvalidInputsRejectedWithoutWrites",
}
REQUIRED = ("AC01", "AC02")
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
DIGEST = re.compile(r"^[a-f0-9]{64}$")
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


def stable_id(prefix: str, app: str, env: str, revision: str) -> str:
    return prefix + hashlib.sha256(f"{app}|{env}|{revision}".encode("utf8")).hexdigest()[:12]


def run_java_tests():
    env = os.environ.copy()
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    cmds = [
        [str(wrapper), "-B", "-q", "-N", "install"],
        [str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "verify"],
    ]
    if os.name == "nt":
        cmds = [["cmd", "/c", *c] for c in cmds]
    logs = []
    for cmd in cmds:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=600)
        logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                     "tail": ((proc.stdout or "")[-2500:] + (proc.stderr or "")[-800:])})
        expect(proc.returncode == 0, f"command failed rc={proc.returncode}: {' '.join(cmd)} | {logs[-1]['tail']}")
    expect(SUREFIRE.is_file(), f"missing surefire report {SUREFIRE}")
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
    obs = OBS_JAVA.read_text(encoding="utf-8")
    svc = SVC_JAVA.read_text(encoding="utf-8")

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_or_domain_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_real_tests_execute", True, {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "AC01" if name.startswith("ac01") else "AC02"
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_observation_domain_and_samples():
        for token in ("TrafficMeasure.UNKNOWN", "LATEST_POD_ONLY", "PARTIAL_REPLICAS", "TRAFFIC_UNKNOWN",
                      "MISSING_RECEIPT", "STALE_RECEIPT", "UNTRUSTED_SOURCE", "observedAt", "expiresAt",
                      "Status.VERIFIED", "Status.PARTIAL", "Status.NEEDS_VERIFICATION"):
            expect(token in obs, f"Observation.java missing {token}")
        for token in ("DECLARATION_CONFLICT", "BUILD_CONFLICT", "DIGEST_CONFLICT", "METADATA_CONFLICT",
                      "TRAFFIC_SUM_INVALID", "FULL_SWITCH_NOT_PROVEN", "NO_RECEIPT", "measuredTotalRatio",
                      "fullSwitchProven", "EnvironmentState.MIXED", "EnvironmentState.SINGLE", "activated()"):
            expect(token in svc, f"ReceiptService.java missing {token}")
        expect("history.add(observation)" in svc and "observations" in svc, "append-only observation history required")
        expect("latestByBatch.put" in svc, "per-batch latest observation required")
        expect("conflict" in svc, "conflict tracking required")
        return {"entry": "Observation.java", "states": ["SINGLE", "MIXED", "NEEDS_VERIFICATION", "UNKNOWN"]}
    check("AC01", "source_observation_domain_and_reconciliation_invariants", ac01_observation_domain_and_samples)

    def ac01_three_samples_and_mixed_state_assertion():
        platform = META.read_text(encoding="utf-8") if META.is_file() else ""
        expect("kind: Platform" in platform and "baseline: 1.0.0" in platform and "messages.bulk" in platform,
               "platform.yaml sample target missing")
        expect("env: test" in platform and "env: prod" in platform, "platform.yaml must declare two environments")
        decl = json.loads((RECEIPTS / "declaration-sample.json").read_text(encoding="utf-8"))
        expect(decl["operation"] == "API-071" and decl["method"] == "POST" and decl["path"] == "/v1/declarations",
               "API-071 sample metadata mismatch")
        req, exp = decl["request"], decl["expected"]
        expect(req["app_id"] == "A" and req["env"] == "test" and req["revision_id"] == "rev1" and req["owner_id"] == "team1"
               and SEMVER.match(req["baseline"]) and req["capabilities"] == ["messages.bulk"], "API-071 sample request drift")
        expect(exp["id"] == stable_id("decl-", req["app_id"], req["env"], req["revision_id"]), "API-071 id formula mismatch")
        expect(exp["version"] == 1 and exp["request_id"] == "req-1", "API-071 sample receipt mismatch")
        expect(req["app_id"] in platform and req["baseline"] in platform and all(c in platform for c in req["capabilities"]),
               "declaration sample must align with platform.yaml target")
        build = json.loads((RECEIPTS / "build-manifest-sample.json").read_text(encoding="utf-8"))
        expect(build["operation"] == "API-072" and build["method"] == "POST" and build["path"] == "/v1/builds",
               "API-072 sample metadata mismatch")
        breq, bexp = build["request"], build["expected"]
        expect(breq["app_id"] == "A" and breq["env"] == "test" and breq["revision_id"] == "rev1"
               and DIGEST.match(breq["digest"]) and breq["resolved"] and breq["evidence_ref"] and breq["activated"] is True,
               "API-072 sample request drift")
        expect(bexp["id"] == stable_id("bld-", breq["app_id"], breq["env"], breq["revision_id"]), "API-072 id formula mismatch")
        expect(bexp["version"] == 1 and bexp["request_id"] == "req-2", "API-072 sample receipt mismatch")
        receipts = json.loads((RECEIPTS / "deployment-receipts-sample.json").read_text(encoding="utf-8"))
        expect(receipts["operation"] == "API-073" and receipts["method"] == "POST" and receipts["path"] == "/v1/receipts",
               "API-073 sample metadata mismatch")
        expect(receipts.get("sanitized") is True, "deployment receipt sample must be marked sanitized")
        batches = receipts["receipts"]
        expect(len(batches) == 2, "two receipts expected in API-073 sample")
        assertion = receipts["mixedStateAssertion"]
        expect(assertion["expectedState"] == "MIXED" and assertion["expectedFullSwitchProven"] is False,
               "mixed state assertion drift")
        digests = [b["digest"] for b in batches]
        expect(len(set(digests)) == 2 and all(DIGEST.match(d) for d in digests), "two distinct valid digests required")
        expect([b["batch_id"] for b in batches] == [x["batch_id"] for x in assertion["batches"]], "batch detail order mismatch")
        ratios = [b["traffic_ratio"] for b in batches]
        expect(all(b["traffic_measured"] and 0.0 <= b["traffic_ratio"] <= 1.0 for b in batches), "measured traffic required")
        expect(abs(sum(ratios) - assertion["expectedMeasuredTotalRatio"]) < 1e-9 and abs(sum(ratios) - 1.0) < 1e-9,
               "measured traffic total ratio drift")
        for b, asserted in zip(batches, assertion["batches"]):
            expect(b["digest"] == asserted["digest"] and b["traffic_ratio"] == asserted["traffic_ratio"], "batch assertion drift")
            expect(b["observed_at"] and b["expires_at"] and b["receipt_ref"] and b["source"] == "k8s-verify" and b["source_trusted"] is True,
                   "receipt must retain observation time and trusted source")
            expect(b["latest_pod_only"] is False and b["ready_replicas"] == b["desired_replicas"], "sample should carry full evidence")
        serialized = json.dumps(receipts, ensure_ascii=False).lower()
        for secret in ("password", "client_secret", "authorization", "kubeconfig", "private_key"):
            expect(secret not in serialized, f"sample must be sanitized: {secret}")
        return {"samples": 3, "api071": exp["id"], "api072": bexp["id"], "mixedState": assertion["expectedState"],
                "batches": 2, "trafficRatios": ratios}
    check("AC01", "three_sanitized_samples_and_mixed_state_assertion", ac01_three_samples_and_mixed_state_assertion)

    def ac02_counterexample_invariants_in_tests_and_source():
        for token in ("DIGEST_CONFLICT", "METADATA_CONFLICT", "MISSING_RECEIPT", "STALE_RECEIPT", "UNTRUSTED_SOURCE",
                      "LATEST_POD_ONLY", "PARTIAL_REPLICAS", "UNAUTHORIZED", "INVALID_INPUT", "DECLARATION_CONFLICT",
                      "BUILD_CONFLICT", "enabled" if False else "activated"):
            expect(token in svc or token in obs, f"missing counterexample token {token}")
        test_src = (ROOT / MODULE / "src/test/java/hh/receipts/application/ReceiptServiceTest.java").read_text(encoding="utf-8")
        for evidence in ("NEEDS_VERIFICATION", "FULL_SWITCH_NOT_PROVEN", "DIGEST_CONFLICT", "METADATA_CONFLICT",
                         "UNTRUSTED_SOURCE", "STALE_RECEIPT", "MISSING_RECEIPT", "LATEST_POD_ONLY", "PARTIAL_REPLICAS",
                         "TRAFFIC_SUM_INVALID", "UNAUTHORIZED", "DECLARATION_CONFLICT", "BUILD_CONFLICT"):
            expect(evidence in test_src, f"test must assert counterexample {evidence}")
        return {"counterexamplesAsserted": 13}
    check("AC02", "counterexample_assertions_for_unverified_and_conflicting_receipts",
          ac02_counterexample_invariants_in_tests_and_source)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "V02", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
