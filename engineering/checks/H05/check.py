#!/usr/bin/env python3
"""H05 实现全局 SSO 会话与认证审计：真实 PostgreSQL 集成测试与源码约束复核。"""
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
SSO_JAVA = ROOT / "platform/identity/sso/src/main/java/hh/sso/application/Sso.java"
MIG_V1 = ROOT / "platform/identity/sso/src/main/resources/db/migration/iam/V1__sso_session.sql"
SUREFIRE = ROOT / "platform/identity/sso/target/surefire-reports/TEST-hh.sso.application.SsoIntegrationTest.xml"
ENV_KEYS = [
    "HH_H05_MIGRATOR_JDBC_URL", "HH_H05_MIGRATOR_USER", "HH_H05_MIGRATOR_PASSWORD",
    "HH_H05_RUNTIME_JDBC_URL", "HH_H05_RUNTIME_USER", "HH_H05_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01SamePoolReuseAndDeviceDigestStored",
    "ac01CrossPoolAndInsufficientStrengthNotReused",
    "ac01IdleAndAbsoluteExpiryInvalidAcrossReplicas",
    "ac01RevokedOrStaleSessionsNotReused",
    "ac02CredentialChangeProactiveAndLazyRevocation",
    "ac02AccountRevocationRejectsOldSessionsAcrossPools",
    "ac02RestartDoesNotResurrectAndRevokedStaysDenied",
    "ac02UnknownStateFailsClosedWithoutStateChange",
    "ac03AuditFailureRetriesWithoutDuplicates",
    "ac03AuditFailureMaskedIdentifierAndNoSecretsStored",
    "ac03IdempotentRevocationAndOutboxEventMapping",
    "ac03ConcurrentDeliveryClaimsEachEventOnce",
}
REQUIRED = ("AC01", "AC02", "AC03")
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
        result[f"HH_H05_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H05_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H05_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H05_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/sso/pom.xml", "verify"],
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
    src = SSO_JAVA.read_text(encoding="utf-8")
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

    def ac01_source_reuse_window_and_storage():
        for token in ("AUTH_REUSED", "candidate.strength < strength", "listActiveCandidates",
                      "IDLE_EXPIRED", "ABSOLUTE_EXPIRED", "sid_hash = ?", "idle_expires_at", "rotatedSecret"):
            expect(token in src, f"Sso.java missing {token}")
        for token in ("CREATE TABLE sso_session", "sid_hash text NOT NULL UNIQUE", "device_digest text NOT NULL",
                      "ck_sso_session_window", "CHECK (state IN ('ACTIVE', 'REVOKED', 'EXPIRED'))"):
            expect(token in v1, f"V1 missing {token}")
        return {"reuseWindow": True, "hashOnly": True}
    check("AC01", "source_reuse_window_and_hash_only_session_storage", ac01_source_reuse_window_and_storage)

    def ac02_source_revocation_and_fail_closed():
        for token in ("CREDENTIAL_CHANGED", "CREDENTIAL_STALE", "ACCOUNT_DISABLED", "ACCOUNT_CLOSED",
                      "STATE_UNKNOWN", "revokeByCredentialChange", "revokeByAccount", "readCredentialVersion",
                      "readAccount", "FOR UPDATE"):
            expect(token in src, f"Sso.java missing {token}")
        start = src.find("public Verification verifySession(")
        end = src.find("// ---------- 撤销 ----------")
        body = src[start:end]
        expect(body.count('Verification.denied("STATE_UNKNOWN"') >= 2, "unknown state must deny twice")
        expect("return new Verification(true" in body, "allowed path required")
        return {"revokePaths": True, "failClosed": True}
    check("AC02", "source_revocation_credential_version_and_fail_closed", ac02_source_revocation_and_fail_closed)

    def ac03_source_redacted_audit_and_delivery():
        for token in ("auth_audit_outbox", "FOR UPDATE SKIP LOCKED", "delivered_at IS NULL",
                      "maskIdentifier", "identifier_masked", "AUTH_FAILURE", "attempts = attempts + 1",
                      "auditFailure", "subject_digest"):
            expect(token in src, f"Sso.java missing {token}")
        start = src.find("private String writeAudit(")
        end = src.find("private Row selectByHashForUpdate(")
        expect(start > 0 and end > start, "writeAudit slice missing")
        slice_ = src[start:end]
        for forbidden in ("rawSecret", "deviceLabel", "password", "otp"):
            expect(forbidden not in slice_, f"writeAudit must not receive {forbidden}")
        return {"redactedAudit": True, "retryableOutbox": True}
    check("AC03", "source_redacted_audit_outbox_and_retry_delivery", ac03_source_redacted_audit_and_delivery)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H05", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
