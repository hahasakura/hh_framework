#!/usr/bin/env python3
"""RM06 跨模块集成测试检查器：真实 PostgreSQL 上运行 H06/H07/H09/P02/P06/P15 装配后的 IT-01 至 IT-18。

跨模块回归统一从 engineering/verify.py RM06 调用；本脚本只负责执行真实 Maven 测试并汇总逐项结果。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[3]
MODULE = "platform/identity/integration"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.integration.IdentityChainTest.xml"
ENV_KEYS = [
    "HH_RM_MIGRATOR_JDBC_URL", "HH_RM_MIGRATOR_USER", "HH_RM_MIGRATOR_PASSWORD",
    "HH_RM_RUNTIME_JDBC_URL", "HH_RM_RUNTIME_USER", "HH_RM_RUNTIME_PASSWORD",
]
EXPECTED = {
    "it01H06AuthorizationCodeWithH07TokenExchange",
    "it02H07IssuedTokenAcceptedByRealP06Gateway",
    "it03H07IssuedTokenWithUserInfo",
    "it04H09RefreshAccessTokenVerifiedByRealP06",
    "it05H09RefreshTokenAcceptedByH07UserInfo",
    "it06BffLoginRenewalLogoutFullChain",
    "it07SameSubjectMultipleEnterpriseMemberships",
    "it08TwoTabsEnterpriseContextIsolationWithSharedStore",
    "it09P15AppPoolBindingIsolationAndReconciliation",
    "it10SessionLogoutAndRefreshConcurrencyWithRealPorts",
    "it11TwoReplicasConcurrentRenewalWithRealIssuerAndGateway",
    "it12UnknownResultReconciliationNoDuplicateIssuance",
    "it13DatabaseTransactionFailureRollsBackAndCompensatesAccessToken",
    "it14MemberStateChangeInvalidatesContextWithinStalenessWindow",
    "it15RestartRecoveryWithSharedPostgresState",
    "it16IssuedTokenCompatibilityFailsClosedForLegacyAndAcceptsNew",
    "it17RefreshScopeConsistencyNoEscalation",
    "it18ProductionAssemblyStartupCheck",
    "it19CatalogEntryLookupPowersProductionGatewayAuthority",
    "it20MultiPoolGatewayRoutesRealPoolTokensAndIsolatesContext",
    "it21RetentionSchedulerPurgesExpiredRequestsAndDirectoryUsesInjectedTime",
    "it22BffSessionAndVaultPersistAcrossRestartAndUnknownResultReconcilesSafely",
    "it23P15BindingStatePersistsAndBffProductionBindingDirectoryUsesFormalService",
}
DEPENDENCY_MODULES = [
    "platform/identity/tokens",
    "platform/identity/refresh",
    "platform/identity/authorization-code",
    "platform/identity/directory",
    "platform/identity/catalog",
    "platform/identity/pools",
    "platform/gateway",
    "foundation/java/hh-auth-bff-starter",
]
groups: dict[str, dict[str, dict]] = {f"IT-{n:02d}": {} for n in range(1, 24)}
errors: list[str] = []


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:500]}")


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
        result[f"HH_RM_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_RM_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_RM_{prefix}_PASSWORD"] = unquote(parsed.password or "")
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
        env["HH_RM_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [[str(wrapper), "-B", "-q", "-N", "install"]]
        for module in DEPENDENCY_MODULES:
            cmds.append([str(wrapper), "-B", "-q", "-f", f"{module}/pom.xml", "-DskipTests", "install"])
        cmds.append([str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "verify"])
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=1200)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-3000:] + (proc.stderr or "")[-1000:])})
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
    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("IT-18", "java_real_cross_module_tests_execute", False, {"error": str(exc)[:1200]})
    else:
        record("IT-18", "java_real_cross_module_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "IT-" + name[2:4]
            record(group, name, java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in groups)
    out = {"task": "RM06", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

