#!/usr/bin/env python3
"""H08 实现 MFA 注册、挑战与安全变更：真实 PostgreSQL 集成测试与源码约束复核。"""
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
MODULE = "platform/identity/factors"
FACTORS_JAVA = ROOT / MODULE / "src/main/java/hh/factors/application/Factors.java"
MIG_V1 = ROOT / MODULE / "src/main/resources/db/migration/factors/V1__factors.sql"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.factors.application.FactorsIntegrationTest.xml"
ENV_KEYS = [
    "HH_H08_MIGRATOR_JDBC_URL", "HH_H08_MIGRATOR_USER", "HH_H08_MIGRATOR_PASSWORD",
    "HH_H08_RUNTIME_JDBC_URL", "HH_H08_RUNTIME_USER", "HH_H08_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01ChallengeBindsSubjectPoolPurposeFactorTypeTokenAndExpiry",
    "ac01ReplayAndConcurrentConfirmationOnlyOneSucceeds",
    "ac01FailureWindowLocksAndResets",
    "ac01BootstrapEnrollVerifyBindFactorsWithoutSelfBypass",
    "ac02ReplacementRequiresNewFactorProofAndStrongAuthFailuresKeepBinding",
    "ac02ConfirmRechecksStrongAuthAndRevocationFailureRollsBack",
    "ac02LostAllFactorsGoesToIndependentVerificationWithoutSelfServiceBypass",
}
REQUIRED = ("AC01", "AC02")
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
        result[f"HH_H08_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H08_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H08_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H08_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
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
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:
                forward.kill()


def main() -> int:
    src = FACTORS_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "AC01" if name.startswith("ac01") else "AC02"
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_challenge_binding_single_use_window():
        for token in ("FOR UPDATE", "AND status = 'PENDING'", "CHALLENGE_REPLAY", "CHALLENGE_EXPIRED", "POOL_MISMATCH",
                      "SUBJECT_MISMATCH", "PURPOSE_MISMATCH", "FACTOR_MISMATCH", "TOKEN_MISMATCH", "CHALLENGE_TTL",
                      "CHALLENGE_NOT_FOUND", "INVALID_PROOF", "MAX_ATTEMPTS = 5", "FAILURE_WINDOW", "mfa_throttle",
                      "locked_until", "sha256Hex(token)", "BOOTSTRAP_BOUND"):
            expect(token in src, f"Factors.java missing {token}")
        for token in ("CREATE TABLE mfa_challenge", "token_hash text NOT NULL UNIQUE CHECK (length(token_hash) = 64)",
                      "purpose text NOT NULL CHECK (purpose IN ('BOOTSTRAP', 'ENROLL', 'VERIFY', 'REPLACE'))",
                      "status text NOT NULL CHECK (status IN ('PENDING', 'CONFIRMED', 'EXPIRED', 'FAILED'))",
                      "CREATE TABLE mfa_throttle"):
            expect(token in v1, f"V1 missing {token}")
        return {"binding": ["pool", "subject", "purpose", "factorType", "tokenHash"], "singleUse": True, "window": True}
    check("AC01", "source_challenge_binding_single_use_and_failure_window", ac01_challenge_binding_single_use_window)

    def ac02_replacement_strong_auth_revoke_audit():
        for token in ("STRONG_AUTH_WINDOW", "requireRecentStrongAuth", "recentStrongAuthOrNull(req.poolId()",
                      "revokeSessions", "FACTOR_REPLACED", "SESSION_REVOKE_FAILED", "connection.rollback()",
                      "mfa_replacement", "COMPLETED", "NOT_ELIGIBLE", "ALREADY_ENROLLED", "NO_ACTIVE_FACTOR",
                      "SELF_SERVICE_FORBIDDEN", "requestIndependentVerification", "INDEPENDENT_VERIFICATION",
                      "replaced_by", "version"):
            expect(token in src, f"Factors.java missing {token}")
        for token in ("CREATE TABLE mfa_factor", "CREATE TABLE mfa_replacement", "replaced_by text",
                      "status text NOT NULL CHECK (status IN ('ACTIVE', 'REPLACED', 'REVOKED'))",
                      "CREATE TABLE mfa_event"):
            expect(token in v1, f"V1 missing {token}")
        for forbidden in ("proof", "secret", "token"):
            expect(re.search(rf"(?<![a-z_]){forbidden}\s+text", v1, re.IGNORECASE) is None,
                   f"V1 must not store secret column: {forbidden}")
        return {"strongAuth": True, "rollback": True, "revoke": True, "audit": True}
    check("AC02", "source_replacement_strong_auth_revoke_and_audit", ac02_replacement_strong_auth_revoke_audit)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H08", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
