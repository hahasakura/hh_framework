#!/usr/bin/env python3
"""H02 管理本地账号、登录标识与外部映射：真实 PostgreSQL 集成测试与源码约束复核。"""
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
ACCOUNTS_JAVA = ROOT / "platform/identity/accounts/src/main/java/hh/accounts/application/Accounts.java"
MIG_V1 = ROOT / "platform/identity/accounts/src/main/resources/db/migration/iam/V1__account_base.sql"
MIG_V2 = ROOT / "platform/identity/accounts/src/main/resources/db/migration/iam/V2__account_audit_history.sql"
SUREFIRE = ROOT / "platform/identity/accounts/target/surefire-reports/TEST-hh.accounts.application.AccountsIntegrationTest.xml"
ENV_KEYS = [
    "HH_H02_MIGRATOR_JDBC_URL", "HH_H02_MIGRATOR_USER", "HH_H02_MIGRATOR_PASSWORD",
    "HH_H02_RUNTIME_JDBC_URL", "HH_H02_RUNTIME_USER", "HH_H02_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01SamePoolDuplicateConcurrentSingleRow",
    "ac01CrossPoolSameIdentifierAllowed",
    "ac01DirectoryUnavailableStillCreatesLocalPrincipal",
    "ac01FirstAdminRestrictedOncePerPool",
    "ac02DisableUnlockCloseVersionedWithAudit",
    "ac02UnauthorizedTransitionRejected",
    "ac02DuplicateSubmitVersionConflictAndCloseOnce",
    "ac02ClosedIdentifierNotSilentlyReusable",
    "ac03UnverifiedMergeRejectedZeroWrite",
    "ac03ImpersonationBlockedKeepsOriginalMappingAndHistory",
    "ac03AutoMergeForbiddenAndLastLoginMethodProtected",
    "ac03EmptyDatabaseMigrateAndUpgradeKeepsLegacyRows",
}
REQUIRED = ("AC01", "AC02", "AC03")
groups: dict[str, dict[str, dict]] = {g: {} for g in REQUIRED}
errors: list[str] = []


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:400]}")


def check(group: str, case: str, fn):
    try:
        detail = fn()
        record(group, case, True, detail)
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # pragma: no cover
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"})
    else:
        return


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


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
        result[f"HH_H02_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H02_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H02_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H02_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/accounts/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-1200:] + (proc.stderr or "")[-500:])})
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
    accounts_src = ACCOUNTS_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""
    v2 = MIG_V2.read_text(encoding="utf-8") if MIG_V2.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:400]})
    else:
        record("AC01", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = name[:4].upper()
            record(group, _snake(name), java_summary["cases"].get(name) == "passed",
                   {"surefire": java_summary["cases"].get(name)})

    def ac01_source_constraints():
        expect(MIG_V1.is_file() and MIG_V2.is_file(), "migration V1/V2 missing")
        for token in ("CREATE TABLE account", "CREATE TABLE login_identifier", "CREATE TABLE external_mapping",
                      "UNIQUE (pool_id, normalized)", "CREATE UNIQUE INDEX ux_mapping_active",
                      "REFERENCES account(id)"):
            expect(token in v1, f"V1 missing {token}")
        for token in ("account_audit", "external_mapping_history", "admin_bootstrap", "local_credential_ready"):
            expect(token in v2, f"V2 missing {token}")
        for token in ("normalizeIdentifier", "Normalizer.Form.NFC", "Locale.ROOT", "IDENTIFIER_REUSED_AFTER_CLOSED",
                      "FIRST_ADMIN_ALREADY_GRANTED", "DirectoryUnavailableException"):
            expect(token in accounts_src, f"Accounts.java missing {token}")
        return {"v1Bytes": len(v1), "v2Bytes": len(v2), "uniqueLifetime": True}
    check("AC01", "source_unique_lifetime_and_first_admin_guard", ac01_source_constraints)

    def ac02_source_authorization_audit():
        for token in ("requireAction(", "UNAUTHORIZED", "VERSION_CONFLICT", "ALREADY_CLOSED", "account_audit",
                      "version = version + 1", "SET state = 'CLOSED'"):
            expect(token in accounts_src, f"Accounts.java missing {token}")
        return {"authorizedPort": True, "auditInSameTx": True}
    check("AC02", "source_authorized_port_and_versioned_audit", ac02_source_authorization_audit)

    def ac03_source_mapping_guards():
        for token in ("UNVERIFIED_MERGE_REJECTED", "IMPERSONATION_BLOCKED", "LAST_LOGIN_METHOD_REQUIRED",
                      "external_mapping_history", "MAPPING_UNBOUND", "禁止静默复用"):
            expect(token in accounts_src or token in v1 or token in v2, f"missing guard {token}")
        expect("自动合并" in accounts_src, "auto-merge guard comment missing")
        return {"separateMapping": True, "explicitVerification": True}
    check("AC03", "source_mapping_verification_and_last_method_guard", ac03_source_mapping_guards)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H02", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
