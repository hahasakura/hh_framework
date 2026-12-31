#!/usr/bin/env python3
"""P04 登记产品、入口和资源目录：真实 PostgreSQL 集成测试、预览/幂等/影响/代次专项与源码约束复核。"""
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
DOMAIN_JAVA = ROOT / "platform/identity/catalog/src/main/java/hh/catalog/domain/Application.java"
SERVICE_JAVA = ROOT / "platform/identity/catalog/src/main/java/hh/catalog/application/CatalogService.java"
MIG_V1 = ROOT / "platform/identity/catalog/src/main/resources/db/migration/catalog/V1__catalog.sql"
SUREFIRE = ROOT / "platform/identity/catalog/target/surefire-reports/TEST-hh.catalog.application.CatalogIntegrationTest.xml"
ENV_KEYS = [
    "HH_P04_MIGRATOR_JDBC_URL", "HH_P04_MIGRATOR_USER", "HH_P04_MIGRATOR_PASSWORD",
    "HH_P04_RUNTIME_JDBC_URL", "HH_P04_RUNTIME_USER", "HH_P04_RUNTIME_PASSWORD",
]
EXPECTED_AC = {
    "ac01ImportTwiceNoNewAndExistingGrantsUnchanged",
    "ac01ModesTrustedEntriesReadbackAndExternalRejected",
    "ac01CallbackPoolAndGrantInvariants",
    "ac01AppAndClientReadback",
    "ac02UnknownFeatureAndUnboundInterfaceRejected",
    "ac02MethodMismatchRejected",
    "ac02ImplicitDeleteRejectedExplicitAllowed",
    "ac03PreviewZeroBusinessWrites",
    "ac03ApplyBindingSubjectContentExpiryOldVersionRejected",
    "ac03ExplicitDeleteWithImpactBlocksWholeBatch",
    "ac03ConcurrentIntentSingleWinnerAndReplayReceipt",
}
EXPECTED_EC331 = {
    "ec331ExitIntentAndResumeIdempotent",
    "ec331BatchLimit101ZeroWriteAndPreviewRejections",
}
EXPECTED_EC332_01 = {
    "ec332P0401Tree": "tree",
    "ec332P0401Clock": "clock",
    "ec332P0401Expiry": "expiry",
    "ec332P0401DelayedCancel": "delayed-cancel",
    "ec332P0401Replay": "replay",
}
EXPECTED_EC332_02 = {
    "ec332P0402FirstGrant": "first-grant",
    "ec332P0402Tenant": "tenant",
    "ec332P0402Feature": "feature",
}
EXPECTED_EC332_03 = {
    "ec332P0403Generation": "generation",
    "ec332P0403Stale": "stale",
}
EXPECTED = (EXPECTED_AC | EXPECTED_EC331 | set(EXPECTED_EC332_01) | set(EXPECTED_EC332_02) | set(EXPECTED_EC332_03))
REQUIRED = ("AC01", "AC02", "AC03", "EC331", "EC332-P04-01", "EC332-P04-02", "EC332-P04-03", "EC332")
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
        result[f"HH_P04_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_P04_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_P04_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_P04_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/catalog/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-1800:] + (proc.stderr or "")[-500:])})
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
    domain = DOMAIN_JAVA.read_text(encoding="utf-8")
    service = SERVICE_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:600]})
    else:
        record("AC01", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED_AC | EXPECTED_EC331):
            group = "AC0" + name[3] if name.startswith("ac0") else "EC331"
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})
        for java_case, case in EXPECTED_EC332_01.items():
            record("EC332-P04-01", case, java_summary["cases"].get(java_case) == "passed",
                   {"surefire": java_summary["cases"].get(java_case), "source": java_case})
        for java_case, case in EXPECTED_EC332_02.items():
            record("EC332-P04-02", case, java_summary["cases"].get(java_case) == "passed",
                   {"surefire": java_summary["cases"].get(java_case), "source": java_case})
        for java_case, case in EXPECTED_EC332_03.items():
            record("EC332-P04-03", case, java_summary["cases"].get(java_case) == "passed",
                   {"surefire": java_summary["cases"].get(java_case), "source": java_case})

    def ac01_source_register_modes_and_protected_uri():
        for token in ("Application.register", "resolveTrustedEntry", "POOL_NOT_ALLOWED", "CALLBACK_CONFLICT",
                      "GRANT_NOT_ALLOWED", "UNTRUSTED_ENTRY", "\"DEFAULT\"", "\"THEME\"", "\"CUSTOM\"",
                      "refresh_token", "authorization_code"):
            expect(token in domain, f"Application.java missing {token}")
        for token in ("importProducts", "saveClient", "setMode", "resolveLoginEntry", "trusted_entries"):
            expect(token in service, f"CatalogService.java missing {token}")
        for token in ("client_policy", "trusted_entries", "mode text NOT NULL DEFAULT 'DEFAULT'",
                      "CHECK (mode IN ('DEFAULT', 'THEME', 'CUSTOM'))"):
            expect(token in v1, f"V1 missing {token}")
        for forbidden in ("java.sql", "org.postgresql", "springframework", "flyway"):
            expect(forbidden not in domain, f"domain must stay pure: {forbidden}")
        return {"pureDomain": True, "modesGated": True}
    check("AC01", "source_pure_domain_register_modes_and_trusted_entry", ac01_source_register_modes_and_protected_uri)

    def ac02_source_resource_rules():
        for token in ("IMPLICIT_DELETE", "UNKNOWN_FEATURE", "UNBOUND_INTERFACE", "METHOD_MISMATCH", "BATCH_LIMIT",
                      "BATCH_LIMIT = 100", "METHODS = Set.of"):
            expect(token in domain, f"Application.java missing {token}")
        for token in ("mapDomain", "IMPLICIT_DELETE", "METHOD_MISMATCH", "UNBOUND_INTERFACE", "UNKNOWN_FEATURE"):
            expect(token in service, f"CatalogService.java missing {token}")
        return {"rejectionsMapped": True}
    check("AC02", "source_unknown_feature_method_mismatch_unbound_implicit_delete", ac02_source_resource_rules)

    def ac03_source_preview_binding_and_receipts():
        for token in ("resource_preview", "sync_receipt", "paramsDigest", "PREVIEW_BINDING_REQUIRED",
                      "PREVIEW_SUBJECT_MISMATCH", "PREVIEW_CONTENT_MISMATCH", "PREVIEW_EXPIRED",
                      "PREVIEW_ALREADY_USED", "DELETE_HAS_IMPACT", "REQUEST_KEY_CONFLICT", "FOR UPDATE",
                      "PREVIEW_CLOCK_SKEW", "PREVIEW_STALE_GENERATION"):
            expect(token in service, f"CatalogService.java missing {token}")
        for token in ("resource_preview", "sync_receipt", "manifest_digest", "expires_at", "preview_ref",
                      "subject text NOT NULL"):
            expect(token in v1, f"V1 missing {token}")
        return {"bindingVerified": True, "idempotentReceipt": True}
    check("AC03", "source_preview_binding_impact_block_and_idempotent_receipt", ac03_source_preview_binding_and_receipts)

    def ec331_source_exit_intent_port():
        for token in ("ExitIntentPort", "ExitImpact", "disableApp", "enableApp", "exit_intent",
                      "app.generation + 1", "affectedGrants"):
            expect(token in service, f"CatalogService.java missing {token}")
        for token in ("exit_intent", "impact_grants", "CHECK (action IN ('DISABLE', 'ENABLE'))"):
            expect(token in v1, f"V1 missing {token}")
        expect("BATCH_LIMIT = 100" in domain, "batch limit contract")
        return {"exitIntentContract": True, "impactPort": True}
    check("EC331", "source_exit_intent_impact_contract_and_batch_limit", ec331_source_exit_intent_port)

    def ec332_source_candidate_and_generation():
        for token in ("STALE_GENERATION", "listResources", "RESOURCES_HIDDEN", "\"candidate\"", "\"FUNCTION\"",
                      "validateBinding", "grantResource", "expectedGeneration"):
            expect(token in service, f"CatalogService.java missing {token}")
        expect("resource_grant" in v1 and "generation bigint NOT NULL" in v1, "binding generation persisted")
        return {"candidateView": True, "generationStale": True}
    check("EC332", "source_candidate_tree_visibility_and_generation_binding", ec332_source_candidate_and_generation)

    # EC332 汇总证据：由真实库用例结果派生，不重复运行
    jc = java_summary["cases"] if java_summary else {}
    for case, needed in (("candidate-tree-clock-expiry-delayed-cancel-replay",
                          ["ec332P0401Tree", "ec332P0401Clock", "ec332P0401Expiry", "ec332P0401DelayedCancel",
                           "ec332P0401Replay"]),
                         ("first-grant-current-generation-tenant-and-feature-visibility",
                          ["ec332P0402FirstGrant", "ec332P0402Tenant", "ec332P0402Feature"]),
                         ("generation-increment-and-stale-binding-preview-grant-zero-write",
                          ["ec332P0403Generation", "ec332P0403Stale"])):
        states = {name: jc.get(name) for name in needed}
        record("EC332", case, all(v == "passed" for v in states.values()), {"surefire": states})

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "P04", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
