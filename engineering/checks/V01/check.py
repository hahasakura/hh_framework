#!/usr/bin/env python3
"""V01 定义版本对象和登记契约：契约/领域/应用服务真实测试、登记样本、版本目录与不可变性反例复核。"""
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
MODULE = "release/contracts"
CONTRACT_JAVA = ROOT / MODULE / "src/main/java/hh/contracts/api/VersionContract.java"
REGISTRY_JAVA = ROOT / MODULE / "src/main/java/hh/contracts/application/VersionRegistry.java"
UPGRADE_JAVA = ROOT / MODULE / "src/main/java/hh/contracts/domain/Upgrade.java"
RULE_JAVA = ROOT / MODULE / "src/main/java/hh/contracts/domain/CompatibilityRule.java"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.contracts.api.VersionContractTest.xml"
FIXTURES = ROOT / "engineering/fixtures/versions"
EXPECTED = {
    "ac01ArtifactRegistrationIsDeterministicAndSameDigestIsIdempotent",
    "ac01TwoEnvironmentsQueryTargetBaselineAndCapabilitiesIndependently",
    "ac01NewSemverAllocatesNextVersionAndSourceIsTraceable",
    "ac02SameVersionDifferentDigestIsBlockedWithoutWrites",
    "ac02UnknownApplicationAndUnauthorizedPublisherRejectedWithoutWrites",
    "ac02BomRecommendationCannotBeRegisteredAsDeployedCapability",
    "ac02InvalidInputsRejectedAndOldVersionNeverOverwritten",
    "ac02UpgradeObserveSeparatesDeclarationObservationAndRollbackReopens",
    "ac02CompatibilityRuleDeniesExpiredUnknownAndExplicitDenyPolicies",
}
REQUIRED = ("AC01", "AC02")
KINDS = ["PARENT", "BOM", "STARTER", "SDK", "SERVICE", "CONTRACT", "TEMPLATE", "RULE", "MIGRATION", "ADOPTER_ARTIFACT"]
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


def artifact_id(kind: str, name: str) -> str:
    return "art-" + hashlib.sha256(f"{kind}|{name}".encode("utf8")).hexdigest()[:16]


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
    contract = CONTRACT_JAVA.read_text(encoding="utf-8")
    registry = REGISTRY_JAVA.read_text(encoding="utf-8")
    upgrade = UPGRADE_JAVA.read_text(encoding="utf-8") if UPGRADE_JAVA.is_file() else ""
    rule = RULE_JAVA.read_text(encoding="utf-8") if RULE_JAVA.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_contract_and_registry_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_contract_and_registry_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "AC01" if name.startswith("ac01") else "AC02"
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_contract_and_api070_sample():
        for token in ("RegisterCommand", "Receipt", "ArtifactVersion", "TargetBaseline", "CapabilityView",
                      "EnvironmentView", "ApplicationDirectoryPort", "PublisherAuthPort", "RegistryRepository",
                      "ARTIFACT", "TARGET_BASELINE", "CAPABILITY"):
            expect(token in contract, f"VersionContract.java missing {token}")
        for kind in KINDS:
            expect(re.search(rf"\b{kind}\b", contract) is not None, f"missing artifact kind {kind}")
        for token in ("artifactId", "sha256Hex", "nextVersion", "bindingExists", "DIGEST_CONFLICT",
                      "BOM_RECOMMENDATION_ONLY", "UNKNOWN_APPLICATION", "UNAUTHORIZED", "setTargetBaseline",
                      "putCapability", "environment("):
            expect(token in registry, f"VersionRegistry.java missing {token}")
        sample = json.loads((FIXTURES / "api-070-sample.json").read_text(encoding="utf-8"))
        req, exp = sample["request"], sample["expected"]
        expect(sample["operation"] == "API-070" and sample["method"] == "POST" and sample["path"] == "/v1/registry",
               "API-070 fixture metadata mismatch")
        expect(req["kind"] == "SDK" and req["name"] == "message-sdk" and req["semver"] == "1.0.0"
               and req["digest"] == "a" * 64 and req["source"] == "documents" and req["owner_id"] == "team1",
               "API-070 sample request drift")
        expect(exp["artifact_id"] == artifact_id(req["kind"], req["name"]), "artifact_id formula mismatch")
        expect(exp["version"] == 1 and exp["request_id"] == "req-1", "sample receipt mismatch")
        expect(REGISTRY_JAVA.is_file() and CONTRACT_JAVA.is_file(), "entry files missing")
        return {"api070": True, "kinds": len(KINDS), "artifactId": exp["artifact_id"]}
    check("AC01", "source_version_contract_api070_sample_and_stable_artifact_id", ac01_contract_and_api070_sample)

    def ac01_version_catalog_and_two_environments():
        catalog = json.loads((FIXTURES / "version-catalog.json").read_text(encoding="utf-8"))
        expect(catalog["artifactKinds"] == KINDS, "catalog kinds must equal the 10 contract kinds")
        version_by_key = {}
        for item in catalog["artifacts"]:
            expect(item["kind"] in KINDS, f"unknown kind {item['kind']}")
            expect(SEMVER.match(item["semver"]) is not None, f"bad semver {item['semver']}")
            expect(DIGEST.match(item["digest"]) is not None, f"bad digest for {item['name']}")
            key = (item["kind"], item["name"])
            version_by_key.setdefault(key, []).append(item["version"])
            expect(item["version"] >= 1 and item["source"], f"invalid version entry {item}")
        for key, versions in version_by_key.items():
            expect(versions == sorted(set(versions)) and versions == list(range(1, len(versions) + 1)),
                   f"versions must be append-only contiguous for {key}: {versions}")
        envs = catalog["environments"]
        expect(len(envs) == 2 and all(e["application_id"] == "app-1" for e in envs), "two app-1 environments required")
        expect({e["environment"] for e in envs} == {"dev", "prod"}, "dev/prod environments required")
        dev, prod = next(e for e in envs if e["environment"] == "dev"), next(e for e in envs if e["environment"] == "prod")
        expect(dev["target_baseline"]["semver"] != prod["target_baseline"]["semver"], "environment baselines must differ")
        for env in envs:
            baseline = env["target_baseline"]
            expect(baseline["kind"] in KINDS and SEMVER.match(baseline["semver"]) and DIGEST.match(baseline["digest"]),
                   f"invalid baseline in {env['environment']}")
            expect(len(env["capabilities"]) >= 1, f"capabilities required in {env['environment']}")
            for cap in env["capabilities"]:
                expect(cap["kind"] != "BOM" and cap["kind"] in KINDS, f"BOM/unregistered kind cannot be a capability: {cap}")
                expect(SEMVER.match(cap["semver"]) and DIGEST.match(cap["digest"]), f"invalid capability {cap}")
        expect({c["name"] for c in dev["capabilities"]} != {c["name"] for c in prod["capabilities"]}
               or any(c["semver"] != next((x["semver"] for x in prod["capabilities"] if x["name"] == c["name"]), None)
                      for c in dev["capabilities"]), "dev and prod capabilities must differ in catalog sample")
        return {"kinds": len(KINDS), "artifacts": len(catalog["artifacts"]), "environments": 2, "baselineIsolation": True}
    check("AC01", "version_catalog_append_only_and_environment_views", ac01_version_catalog_and_two_environments)

    def ac02_immutability_counterexamples():
        data = json.loads((FIXTURES / "immutability-counterexamples.json").read_text(encoding="utf-8"))
        codes = set(re.findall(r"\b([A-Z_]{3,})\b", contract.split("public enum ErrorCode {")[1].split("}")[0]))
        names = [c["name"] for c in data["cases"]]
        for required in ("same-version-different-digest", "same-version-different-digest-bound", "unknown-application",
                         "unauthorized-publisher", "bom-as-deployed-capability", "bom-recommendation-source", "invalid-semver"):
            expect(required in names, f"missing counterexample {required}")
        for case in data["cases"]:
            expect(case["expectedError"] in codes, f"{case['name']} expected error not in ErrorCode: {case['expectedError']}")
            req = case["request"]
            expect(req.get("kind") in KINDS and req.get("name") and req.get("source") and req.get("owner_id"), f"bad request in {case['name']}")
            if case["name"] == "bom-as-deployed-capability":
                expect(req["kind"] == "BOM" and req["role"] == "CAPABILITY", "BOM deployed counterexample must bind CAPABILITY")
        expect(any(c["expectedError"] == "BOM_RECOMMENDATION_ONLY" for c in data["cases"]), "BOM recommendation rejection required")
        for item in data["upgradeCounterexamples"]:
            if "expectedError" in item:
                expect(item["expectedError"] in codes, f"unknown error {item['expectedError']}")
            expect(item.get("expectedState") in ("OPEN", "REOPENED"), f"bad upgrade state {item}")
        for item in data["policyCounterexamples"]:
            expect(item.get("expectedDecision") == "DENY", f"policy counterexample must DENY: {item}")
        for token in ("EVIDENCE_MIXED", "mixedDeclarations()", "REOPENED", "COMPLETED", "EvidenceWindow"):
            expect(token in upgrade, f"Upgrade.java missing {token}")
        for token in ("Decision.DENY", "expiresAt()", "effectiveFrom()", "validAt(clock)", "matched"):
            expect(token in rule, f"CompatibilityRule.java missing {token}")
        return {"registrationCases": len(data["cases"]), "upgradeCases": len(data["upgradeCounterexamples"]),
                "policyCases": len(data["policyCounterexamples"])}
    check("AC02", "immutability_counterexamples_and_domain_invariants", ac02_immutability_counterexamples)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "V01", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
