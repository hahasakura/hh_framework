#!/usr/bin/env python3
"""H01 建立身份池与可信签发登记：真实 PostgreSQL 迁移/唯一约束/开关回执本地复核。"""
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
POOLS_JAVA = ROOT / "platform/identity/pools/src/main/java/hh/pools/application/Pools.java"
MIGRATION_V1 = ROOT / "platform/identity/pools/src/main/resources/db/migration/iam/V1__pool_base.sql"
MIGRATION_V2 = ROOT / "platform/identity/pools/src/main/resources/db/migration/iam/V2__pool_installation_and_verification.sql"
SUREFIRE = ROOT / "platform/identity/pools/target/surefire-reports/TEST-hh.pools.application.PoolsIntegrationTest.xml"
ENV_KEYS = [
    "HH_H01_MIGRATOR_JDBC_URL", "HH_H01_MIGRATOR_USER", "HH_H01_MIGRATOR_PASSWORD",
    "HH_H01_RUNTIME_JDBC_URL", "HH_H01_RUNTIME_USER", "HH_H01_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01EmptyDatabaseMigrateAndInitializePools",
    "ac01OldDatabaseUpgradeMatchesEmptyDatabase",
    "ac01RepeatInitializationProducesSingleRow",
    "ac01DuplicateIssuerAndPoolConflictRejectedWithRollback",
    "ac01ConcurrentSamePoolInitializationSingleRow",
    "ac01IssuerAndReferenceValidation",
    "ac02UnverifiedPoolStaysClosedUntilVerifiedAndReconciled",
    "ac02DatabaseConstraintBlocksDirectOpenWithoutVerification",
    "ac02TenantProvisioningNeverAutoCreatesPool",
}
REQUIRED = ("AC01", "AC02")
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
        result[f"HH_H01_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H01_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H01_{prefix}_PASSWORD"] = unquote(parsed.password or "")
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
        env["HH_H01_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/pools/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=600)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-1000:] + (proc.stderr or "")[-400:])})
            expect(proc.returncode == 0, f"command failed rc={proc.returncode}: {' '.join(cmd)} | {(proc.stdout or '')[-1600:]} {(proc.stderr or '')[-600:]}")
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
    pools_src = POOLS_JAVA.read_text(encoding="utf-8")
    v1 = MIGRATION_V1.read_text(encoding="utf-8") if MIGRATION_V1.is_file() else ""
    v2 = MIGRATION_V2.read_text(encoding="utf-8") if MIGRATION_V2.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)})
    else:
        record("AC01", "java_real_database_tests_execute", True, {
            "tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = name[:4].upper()
            record(group, _snake(name), java_summary["cases"].get(name) == "passed",
                   {"surefire": java_summary["cases"].get(name)})

    def ac01_migrations_and_constraints():
        expect(MIGRATION_V1.is_file() and MIGRATION_V2.is_file(), "migration V1/V2 files missing")
        expect(re.search(r"CREATE\s+TABLE\s+pool", v1, re.I) is not None, "V1 must create pool table")
        expect("UNIQUE (pool_id)" in v1, "V1 must enforce unique pool_id")
        expect("UNIQUE (issuer)" in v1, "V1 must enforce unique issuer")
        for column in ("id varchar(64) PRIMARY KEY", "version bigint", "state varchar(40)",
                       "created_at timestamptz", "updated_at timestamptz", "signing_key_ref", "trust_ref"):
            expect(column in v1, f"V1 missing column/constraint: {column}")
        for fragment in ("installation_id", "signing_config_verified", "reconcile_receipt",
                         "ck_pool_open_requires_verified", "ck_pool_reconcile_requires_verified",
                         "ux_pool_installation_pool"):
            expect(fragment in v2, f"V2 missing {fragment}")
        expect("state = 'PENDING_VERIFICATION' WHERE state = 'OPEN'" in v2,
               "V2 must downgrade legacy OPEN rows to closed pending verification")
        return {"v1Bytes": len(v1), "v2Bytes": len(v2), "uniquePool": True, "uniqueIssuer": True}

    check("AC01", "migration_files_and_unique_constraints", ac01_migrations_and_constraints)

    def ac01_source_typed_errors_and_idempotency():
        for token in ("PENDING_VERIFICATION", "PENDING_RECONCILE", "SIGNING_CONFIG_UNVERIFIED",
                      "DUPLICATE_ISSUER", "POOL_CONFLICT", "ON CONFLICT (installation_id,pool_id) DO NOTHING",
                      "rollbackQuietly", "initializeInstallation"):
            expect(token in pools_src, f"Pools.java missing {token}")
        expect("PRIVATE KEY" not in pools_src and "password=" not in pools_src,
               "Pools source must not contain key material/logging")
        return {"typedErrors": True, "idempotentConflictGuard": True}

    check("AC01", "source_typed_errors_and_idempotency", ac01_source_typed_errors_and_idempotency)

    def ac02_static_unverified_closed_and_tenant_read_only():
        for token in ("SIGNING_CONFIG_UNVERIFIED", "RECONCILE_RECEIPT_REQUIRED",
                      "requirePoolForTenant", "ck_pool_open_requires_verified",
                      "PoolState.PENDING_VERIFICATION", "entryOpen"):
            expect(token in pools_src or token in v2, f"guard missing {token}")
        start = pools_src.index("public PoolView requirePoolForTenant")
        end = pools_src.index("private static PoolView findByInstallationAndPool", start)
        block = pools_src[start:end]
        expect("INSERT" not in block and "UPDATE" not in block and "DELETE" not in block,
               "tenant provisioning path must not write pool table")
        expect("getPool(id)" in block, "tenant provisioning resolves existing pool only")
        return {"tenantReadOnly": True, "databaseCheck": "ck_pool_open_requires_verified"}

    check("AC02", "static_unverified_closed_and_tenant_read_only", ac02_static_unverified_closed_and_tenant_read_only)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {
        "task": "H01",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": {"javaTests": java_summary["tests"] if java_summary else 0},
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
