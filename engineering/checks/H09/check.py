#!/usr/bin/env python3
"""H09 实现刷新令牌族与跨副本续期：真实 PostgreSQL 集成测试（双副本并发、重用撤销、退出并发、对账、限时与脱敏）复核。"""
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
MODULE = "platform/identity/refresh"
MAIN_JAVA = ROOT / MODULE / "src/main/java/hh/refresh/application/Refresh.java"
MIG_V1 = ROOT / MODULE / "src/main/resources/db/migration/refresh/V1__refresh.sql"
TEST_JAVA = ROOT / MODULE / "src/test/java/hh/refresh/application/RefreshIntegrationTest.java"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.refresh.application.RefreshIntegrationTest.xml"
ENV_KEYS = [
    "HH_H09_MIGRATOR_JDBC_URL", "HH_H09_MIGRATOR_USER", "HH_H09_MIGRATOR_PASSWORD",
    "HH_H09_RUNTIME_JDBC_URL", "HH_H09_RUNTIME_USER", "HH_H09_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01TwoReplicasConcurrentRotationOnlyOneNewGeneration",
    "ac02ConfirmedReuseRevokesWholeFamilyOthersUnaffected",
    "ac02LogoutConcurrentWithRefreshOldSessionCannotRecover",
    "ac03UnknownResponseReconcilesWithoutDuplicateIssuance",
    "ac03StorageInterruptionRollsBackAndRetryIssuesOnce",
    "ac03RotationIsTimeBoundedNeverExtendsFamily",
    "ac03RequestReconciliationRejectsDifferentOwnerAndNeverLeaks",
    "ac03AccessTokenFailureRollsBackRotationAndCompensatesOnCommitFailure",
    "oi06TokenEndpointClientBindingErrorMatrixConcurrencyAndRedaction",
}
REQUIRED = ("AC01", "AC02", "AC03", "OI06")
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
        result[f"HH_H09_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H09_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H09_{prefix}_PASSWORD"] = unquote(parsed.password or "")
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
        env["HH_H09_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-q", "-f", "platform/identity/tokens/pom.xml", "-DskipTests", "install"],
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
    src = MAIN_JAVA.read_text(encoding="utf-8")
    sql = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""
    test_src = TEST_JAVA.read_text(encoding="utf-8")

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_real_database_tests_execute", True, {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            prefix = re.match(r"^([a-z0-9]+)", name).group(1)
            group = "OI06" if prefix == "oi06" else "AC0" + prefix[3]
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})
    jc = java_summary["cases"] if java_summary else {}

    def ac01_atomic_rotation_single_generation():
        for token in ("FOR UPDATE", "version = version + 1", "current_generation = ?, version = version + 1",
                      "CONCURRENT_DUPLICATE", "reuseGrace", "ROTATED_GEN_", "generation = ? AND status = 'ACTIVE'"):
            expect(token in src, f"Refresh.java missing {token}")
        for token in ("CREATE TABLE refresh_family", "current_generation integer NOT NULL", "version integer NOT NULL",
                      "CREATE TABLE refresh_token", "UNIQUE (family_id, generation)",
                      "status text NOT NULL CHECK (status IN ('ACTIVE', 'ROTATED', 'REVOKED', 'EXPIRED'))"):
            expect(token in sql, f"V1 missing {token}")
        return {"atomic": True, "rowLock": True, "versionCas": True, "singleNewGeneration": True}
    check("AC01", "source_atomic_rotation_row_lock_version_cas_and_single_new_generation",
          ac01_atomic_rotation_single_generation)

    def ac02_reuse_and_logout_locks():
        for token in ("TOKEN_REUSE", "revokeFamily(connection, family.familyId(), \"TOKEN_REUSE\"",
                      "TOKEN_REUSE_REVOKED", "SESSION_REVOKED", "SESSION_LOGOUT", "SESSION_ENDED",
                      "SET revoked = true, version = version + 1", "WHERE pool_id = ? AND subject = ? AND status = 'ACTIVE'",
                      "统一锁顺序：共享会话 → 刷新族 → 令牌"):
            expect(token in src, f"Refresh.java missing {token}")
        for token in ("CREATE TABLE shared_session", "revoked boolean NOT NULL DEFAULT false", "version integer NOT NULL"):
            expect(token in sql, f"V1 missing {token}")
        for evidence in ("TOKEN_REUSE_REVOKED", "SESSION_ENDED", "req-after-logout",
                         "assertTrue(replicaA.session(POOL_P, \"alice\").revoked())"):
            expect(evidence in test_src, f"test must assert {evidence}")
        return {"reuseRevokesFamily": True, "logoutLockOrder": ["shared_session", "refresh_family", "refresh_token"]}
    check("AC02", "source_reuse_revokes_family_and_logout_concurrency_locks", ac02_reuse_and_logout_locks)

    def ac03_reconcile_and_bounded_lifetime():
        for token in ("request_already_applied", "request_in_progress", "unknown_result", "server_error",
                      "FAMILY_MAX_LIFETIME", "FAMILY_EXPIRED", "TOKEN_EXPIRED", "earlier(now.plus(config.tokenTtl()), family.maxExpiresAt())",
                      "failBeforeCommitOnce", "loseResponseAfterCommitOnce", "rollbackQuietly(connection)",
                      "injectFailBeforeCommitOnce", "injectLoseResponseAfterCommitOnce", "status = 'APPLIED'"):
            expect(token in src, f"Refresh.java missing {token}")
        for token in ("CREATE TABLE refresh_request", "CHECK (status IN ('PROCESSING', 'APPLIED', 'FAILED'))",
                      "response_generation integer", "issued_token_hash text", "access_token_hash text",
                      "max_expires_at timestamptz NOT NULL"):
            expect(token in sql, f"V1 missing {token}")
        for evidence in ("injectFailBeforeCommitOnce", "injectLoseResponseAfterCommitOnce", "unknown_result",
                         "request_already_applied", "FAMILY_MAX_LIFETIME", "TOKEN_EXPIRED", "assertEquals(sec(600), svc.family(grant.familyId()).maxExpiresAt())"):
            expect(evidence in test_src, f"test must assert {evidence}")
        return {"reconcile": ["PROCESSING", "APPLIED", "FAILED"], "bounded": ["tokenTtl", "familyMaxLifetime"]}
    check("AC03", "source_unknown_result_reconcile_rollback_and_bounded_lifetime", ac03_reconcile_and_bounded_lifetime)

    def oi06_token_endpoint_and_redaction():
        for token in ("invalid_client", "invalid_request", "invalid_grant", "request_already_applied",
                      "BINDING_MISMATCH", "TOKEN_NOT_FOUND", "accessTokenPort.issue", "IssueCommand",
                      "COMPENSATION", "revokeBySession", "revokeIssued", "compensateAccessToken",
                      "requestMatches", "REQUEST_BINDING_MISMATCH", "REQUEST_RETENTION", "purgeExpiredRequests",
                      "issued.tokenHash()", "token_hash", "issued_token_hash", "access_token_hash", "Bearer",
                      "refresh_token", "generation", "脱敏", "不回显刷新令牌"):
            expect(token in src, f"Refresh.java missing {token}")
        for token in ("token_hash text PRIMARY KEY CHECK (length(token_hash) = 64)", "CREATE TABLE refresh_event",
                      "family_id text NOT NULL REFERENCES refresh_family (family_id)"):
            expect(token in sql, f"V1 missing {token}")
        v2_path = ROOT / MODULE / "src/main/resources/db/migration/refresh/V2__refresh_reconciliation.sql"
        v2 = v2_path.read_text(encoding="utf-8") if v2_path.is_file() else ""
        for token in ("ADD COLUMN scope", "ADD COLUMN session_ref", "ADD COLUMN retain_until",
                      "length(token_hash) = 64"):
            expect(token in v2, f"V2 missing {token}")
        for evidence in ("wrong-secret", "BINDING_MISMATCH", "unknown-refresh-token-value", "sha256Hex(newRefresh)",
                         "same-req", "request_already_applied", "REQUEST_BINDING_MISMATCH",
                         "ac03RequestReconciliationRejectsDifferentOwnerAndNeverLeaks",
                         "ac03AccessTokenFailureRollsBackRotationAndCompensatesOnCommitFailure"):
            expect(evidence in test_src, f"OI06 test must assert {evidence}")
        rotate_body = src.split("public RefreshResponse rotate")[1]
        expect("issueAccessToken(family, newGeneration, now)" in rotate_body,
               "rotate must issue access token through H07 AccessTokenPort")
        expect("body.put(\"access_token\", issued.accessToken())" in rotate_body,
               "rotate response access_token must come from H07 port, not local random token")
        expect("randomToken(32)" in rotate_body and "newHash = sha256Hex(newRaw)" in rotate_body,
               "refresh token generation and digest persistence expected")
        return {"clientAuth": ["invalid_client", "invalid_request", "invalid_grant"], "binding": ["pool", "client", "family"],
                "reconcile": ["request_already_applied", "request_in_progress"], "hashOnly": True,
                "accessTokenFromH07Port": True, "redaction": True}
    check("OI06", "token_endpoint_client_binding_reconcile_and_redaction_evidence", oi06_token_endpoint_and_redaction)

    # OI06 专项：状态差异与脱敏由真实库用例派生
    for case, needed in (("reconcile_unknown_response_no_duplicate", ["ac03UnknownResponseReconcilesWithoutDuplicateIssuance"]),
                         ("client_binding_and_redaction_matrix", ["oi06TokenEndpointClientBindingErrorMatrixConcurrencyAndRedaction",
                                                                  "ac01TwoReplicasConcurrentRotationOnlyOneNewGeneration"])):
        states = {name: jc.get(name) for name in needed}
        record("OI06", case, all(v == "passed" for v in states.values()), {"surefire": states})

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H09", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
