"""F08 real PostgreSQL verification: Maven verify + surefire report aggregation (local-only)."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
ENV_KEYS = [
    "HH_F08_MIGRATOR_JDBC_URL", "HH_F08_MIGRATOR_USER", "HH_F08_MIGRATOR_PASSWORD",
    "HH_F08_RUNTIME_JDBC_URL", "HH_F08_RUNTIME_USER", "HH_F08_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01EmptyDatabaseMigrate", "ac01UpgradeWithOldData", "ac01RepeatStartIdempotent",
    "ac01ConcurrentCasSameVersionSingleWinner",
    "ac02ChecksumTamperRejected", "ac02RuntimeCannotAlterTable", "ac02InterruptedMigrationLeavesNoPartialHistory",
    "ac03CommitAndRollbackFactWithOutbox", "ac03PostCommitScanRecoveryDedupe", "ac03TenantUniqueConstraint",
    "ac03FailureAfterInsertRollsBackFactAndOutbox", "ac03CasWithOutboxReceipt", "ac03InTransactionRollbackHelper",
    "ac04StablePaginationSameTimestamp", "ac04ConcurrentClaimEachRowOnce",
    "ac04DuplicateKeyConcurrentAndTenantScoped", "ac04MissingCapabilityNoFallbackSql",
    "ac04MigrationOwnerConflictRejected",
    "ec331RealDatabaseCapabilityMatrix", "ec331DisconnectNoFallback",
}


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


def _setup_k8s_env() -> tuple[dict, subprocess.Popen | None]:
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
    forward = subprocess.Popen([kubectl, "port-forward", "-n", "hh-test", "svc/postgres",
                                f"{port}:5432"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
        result[f"HH_F08_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_F08_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_F08_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def _surefire_cases() -> dict[str, str]:
    cases = {}
    for module in ("database", "events"):
        folder = ROOT / "foundation/java" / module / "target/surefire-reports"
        for report in sorted(folder.glob("TEST-*.xml")):
            tree = ET.parse(report)
            for testcase in tree.getroot().iter("testcase"):
                name = testcase.attrib.get("name", "").split("(")[0]
                failed = testcase.find("failure") is not None or testcase.find("error") is not None \
                    or testcase.find("skipped") is not None
                cases[name] = "failed" if failed else "passed"
    return cases


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def run(context) -> dict:
    if Path(context.get("root", "")).resolve() != ROOT:
        raise AssertionError("invalid root")
    provided = all(os.environ.get(k) for k in ENV_KEYS)
    forward = None
    env = os.environ.copy()
    try:
        if not provided:
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_F08_ROOT"] = str(ROOT)
        if not env.get("JAVA_HOME") and Path(r"E:\Programs\jdk-21").is_dir():
            env["JAVA_HOME"] = r"E:\Programs\jdk-21"
            env["Path"] = str(Path(r"E:\Programs\jdk-21\bin")) + os.pathsep + env.get("Path", "")
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        args = [str(wrapper), "-B", "-f", "build/java/pom.xml", "verify"]
        if os.name == "nt":
            args = ["cmd", "/c", *args]
        proc = subprocess.run(args, cwd=str(ROOT), env=env, capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=900)
        if proc.returncode != 0:
            tail = (proc.stdout or "")[-1800:] + (proc.stderr or "")[-600:]
            raise AssertionError("F08 maven verify failed: " + tail)
        raw = _surefire_cases()
        missing = sorted(EXPECTED - set(raw))
        failed = sorted(name for name in EXPECTED if raw.get(name) != "passed")
        if missing or failed:
            raise AssertionError(f"F08 test coverage failure: missing={missing} failed={failed}")
        if len(raw) < len(EXPECTED):
            raise AssertionError("unexpected fewer F08 tests")
        groups = {key: {} for key in ("AC01", "AC02", "AC03", "AC04", "EC331")}
        for name in sorted(EXPECTED):
            prefix = name[:4].upper() if name.startswith("ac") else "EC331"
            groups[prefix][_snake(name)] = "passed"
        # Static evidence: one database contract document and explicit migration ownership samples.
        if not (ROOT / "docs/contracts/database.md").is_file():
            raise AssertionError("missing docs/contracts/database.md")
        for rel in ("engineering/fixtures/database/migrations/V1__init.sql",
                    "engineering/fixtures/database/migrations/V2__outbox_note.sql",
                    "engineering/fixtures/database/owner-a/V1__owner_a.sql",
                    "engineering/fixtures/database/owner-b/V1__owner_b.sql"):
            if not (ROOT / rel).is_file():
                raise AssertionError("missing fixture " + rel)
        groups["AC01"]["database_contract_and_fixtures"] = "passed"
        return groups
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:  # noqa: BLE001
                forward.kill()


if __name__ == "__main__":
    print(json.dumps(run({"root": str(ROOT)}), ensure_ascii=False))