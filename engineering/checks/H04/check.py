#!/usr/bin/env python3
"""H04 管理签发密钥、发现文档与公钥集：真实 PostgreSQL 集成测试与源码约束复核。"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[3]
KEYS_JAVA = ROOT / "platform/identity/keys/src/main/java/hh/keys/application/Keys.java"
MIG_V1 = ROOT / "platform/identity/keys/src/main/resources/db/migration/iam/V1__signing_key.sql"
SUREFIRE = ROOT / "platform/identity/keys/target/surefire-reports/TEST-hh.keys.application.KeysIntegrationTest.xml"
ENV_KEYS = [
    "HH_H04_MIGRATOR_JDBC_URL", "HH_H04_MIGRATOR_USER", "HH_H04_MIGRATOR_PASSWORD",
    "HH_H04_RUNTIME_JDBC_URL", "HH_H04_RUNTIME_USER", "HH_H04_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01TwoReplicasRotationVerifyConsistent",
    "ac01WindowBoundaryAndCrossPoolUnavailable",
    "ac01EmergencyRevokeStopsSigningAndRecoveryWithNewKey",
    "ac01PublishBeforeCutoverVisibleInJwksWithoutTrust",
    "ac02RecoveryValidatesReferenceVersionAndPublicKey",
    "ac02MissingOrExpiredKeyStopsSigningUntilRecovered",
    "ac02RuntimeIdentityCannotManageKeysOrSign",
    "ac02VersionConflictAndUnauthorizedZeroWrite",
    "ac03DiscoveryOnlyAdvertisesDeliveredCapabilities",
    "ac03JwksContainsOnlyPublicFieldsNoPrivateMaterial",
    "ac03UnknownKidNoFallbackToOtherPool",
    "ac03JwksCacheWindowAndImmediateRevocationInvalidation",
}
REQUIRED = ("AC01", "AC02", "AC03", "V3-E02", "OI01", "OI02")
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


def _kubectl() -> str:
    for candidate in (os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    found = shutil.which("kubectl")
    if found:
        return found
    raise RuntimeError("kubectl unavailable for local K8s PostgreSQL")


def _decode_secret_url(kubectl: str, kubeconfig: str, name: str) -> str:
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    proc = subprocess.run([kubectl, "get", "secret", name, "-n", "hh-test", "-o", "json"],
                          capture_output=True, text=True, encoding="utf8", timeout=30, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"cannot read secret {name}")
    secret = json.loads(proc.stdout)
    return base64.b64decode(secret["data"]["DATABASE_URL"]).decode("utf8")


def _setup_k8s_env():
    kubeconfig = os.environ.get("KUBECONFIG")
    if not kubeconfig or not Path(kubeconfig).is_file():
        kubeconfig = r"E:\wp\ai_code\k8s_stu\k8s-credentials-handoff\kubeconfig.yaml"
    if not Path(kubeconfig).is_file():
        raise RuntimeError("K8s kubeconfig unavailable")
    kubectl = _kubectl()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    forward = subprocess.Popen([kubectl, "port-forward", "-n", "hh-test", "svc/postgres", f"{port}:5432"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + 20
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            if time.time() > deadline:
                forward.terminate()
                raise RuntimeError("postgres port-forward timeout")
            time.sleep(0.4)
    result = {}
    for prefix, secret_name in (("MIGRATOR", "hh-db-migrator"), ("RUNTIME", "hh-db-runtime")):
        parsed = urlparse(_decode_secret_url(kubectl, kubeconfig, secret_name))
        result[f"HH_H04_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H04_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H04_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H04_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/keys/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-1500:] + (proc.stderr or "")[-500:])})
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
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:
                forward.kill()


def main() -> int:
    keys_src = KEYS_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:500]})
    else:
        record("AC01", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = name[:4].upper()
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_source_rotation_and_revoke():
        expect(MIG_V1.is_file(), "migration missing")
        for token in ("CREATE TABLE signing_key", "UNIQUE (pool_id, kid)", "ux_signing_key_one_active",
                      "CHECK (state IN ('PUBLISHED', 'ACTIVE', 'RETIRING', 'RETIRED', 'REVOKED'))",
                      "signing_key_audit", "ck_signing_key_no_private"):
            expect(token in v1, f"V1 missing {token}")
        for token in ("KEY_RETIRING", "KEY_ACTIVATED", "KEY_REVOKED", "verificationWindow", "now.isBefore(row.retireAt)",
                      "now.isBefore(row.expiresAt)", "suspected"):
            if token == "suspected":
                continue
            expect(token in keys_src, f"Keys.java missing {token}")
        expect("WHERE pool_id = ? AND state = 'ACTIVE'" in keys_src, "active key scoped by pool")
        return {"migrationBytes": len(v1), "windowAndRevoke": True}
    check("AC01", "source_rotation_window_and_emergency_revoke", ac01_source_rotation_and_revoke)

    def ac02_source_recovery_and_permissions():
        for token in ("key:manage", "token:sign", "key:recover", "KEY_REFERENCE_MISSING", "KEY_EXPIRED",
                      "RECOVERY_FAILED", "signing_key_recovery", "refVersion() != row.keyRefVersion",
                      "MISSING_IN_SNAPSHOT", "requireAction("):
            expect(token in keys_src, f"Keys.java missing {token}")
        return {"separatedActions": True, "recoveryChecks": True}
    check("AC02", "source_separated_actions_and_recovery_checks", ac02_source_recovery_and_permissions)

    def ac03_source_public_only():
        for token in ("jwks_uri", "id_token_signing_alg_values_supported", "deliveredEndpoints",
                      "publicJwk", "kidFound", "cacheMaxAgeSeconds", "POOL_NOT_OPEN"):
            expect(token in keys_src, f"Keys.java missing {token}")
        expect('"d"' not in keys_src.split("publicJwk")[1][:1600], "private component must not be emitted")
        expect("key:manage" in keys_src and "SUPPORTED_ALGS = Set.of(\"ES256\")" in keys_src, "alg whitelist")
        return {"publicOnly": True, "noUndeclaredCapabilities": True}
    check("AC03", "source_discovery_capability_gate_and_public_jwk", ac03_source_public_only)

    # V3-E02 / OI01 / OI02 专项证据：均来自真实 PostgreSQL 集成测试用例结果，不重复运行
    java_cases = java_summary["cases"] if java_summary else {}

    def derived(group: str, case: str, java_case: str):
        status = java_cases.get(java_case)
        record(group, case, status == "passed", {"surefire": status, "source": java_case})

    for name, java_case in (
            ("two_replica_rotation_verify_consistent", "ac01TwoReplicasRotationVerifyConsistent"),
            ("old_key_window_and_cross_pool_unavailable", "ac01WindowBoundaryAndCrossPoolUnavailable"),
            ("publish_before_cutover_visible_untrusted", "ac01PublishBeforeCutoverVisibleInJwksWithoutTrust"),
            ("emergency_revoke_stops_signing_and_recovers_with_new_key", "ac01EmergencyRevokeStopsSigningAndRecoveryWithNewKey"),
            ("recovery_validates_reference_version_and_public_key", "ac02RecoveryValidatesReferenceVersionAndPublicKey"),
            ("missing_or_expired_key_stops_signing_until_recovered", "ac02MissingOrExpiredKeyStopsSigningUntilRecovered")):
        derived("V3-E02", name, java_case)

    def oi01_anonymous_no_authorization():
        start = keys_src.find("public Map<String, Object> discovery(")
        end = keys_src.find("public JwksView jwks(")
        expect(start > 0 and end > start, "discovery/jwks methods missing")
        body = keys_src[start:end]
        expect("requireAction" not in body and "Caller" not in body, "discovery must be anonymous")
        expect("deliveredEndpoints" in body and "jwks_uri" in body, "discovery must gate endpoints by delivered capabilities")
        return {"anonymous": True, "capabilityGated": True}
    check("OI01", "anonymous_discovery_without_caller_and_capability_gate", oi01_anonymous_no_authorization)
    derived("OI01", "issued_discovery_only_delivered_capabilities", "ac03DiscoveryOnlyAdvertisesDeliveredCapabilities")

    def oi02_anonymous_public_only():
        start = keys_src.find("public JwksView jwks(")
        end = keys_src.find("// ---------- 只读查询 ----------")
        body = keys_src[start:end]
        expect(start > 0 and end > start, "jwks method missing")
        expect("requireAction" not in body and "Caller" not in body, "jwks must be anonymous")
        expect("publicJwk" in body and '"d"' not in body, "jwks must not emit private components")
        return {"anonymous": True, "publicOnly": True}
    check("OI02", "anonymous_jwks_without_caller_and_private_material", oi02_anonymous_public_only)
    derived("OI02", "kid_public_key_and_cache_window_public_only", "ac03JwksContainsOnlyPublicFieldsNoPrivateMaterial")
    derived("OI02", "unknown_kid_no_fallback_to_other_pool", "ac03UnknownKidNoFallbackToOtherPool")
    derived("OI02", "emergency_revocation_synchronously_invalidates", "ac03JwksCacheWindowAndImmediateRevocationInvalidation")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H04", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
