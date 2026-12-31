#!/usr/bin/env python3
"""P03 建立租户生命周期、成员与组织任职：真实 PostgreSQL 集成测试、纯领域测试与源码约束复核。"""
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
DOMAIN_MEMBERSHIP = ROOT / "platform/identity/directory/src/main/java/hh/directory/domain/Membership.java"
DOMAIN_TREE = ROOT / "platform/identity/directory/src/main/java/hh/directory/domain/OrganizationTree.java"
DOMAIN_LIFECYCLE = ROOT / "platform/identity/directory/src/main/java/hh/directory/domain/TenantLifecycle.java"
SERVICE_JAVA = ROOT / "platform/identity/directory/src/main/java/hh/directory/application/DirectoryService.java"
MIG_V1 = ROOT / "platform/identity/directory/src/main/resources/db/migration/org/V1__tenant_directory.sql"
SUREFIRE = ROOT / "platform/identity/directory/target/surefire-reports/TEST-hh.directory.application.DirectoryIntegrationTest.xml"
ENV_KEYS = [
    "HH_P03_MIGRATOR_JDBC_URL", "HH_P03_MIGRATOR_USER", "HH_P03_MIGRATOR_PASSWORD",
    "HH_P03_RUNTIME_JDBC_URL", "HH_P03_RUNTIME_USER", "HH_P03_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01AssignmentsQueriedAtSpecifiedTimeAndHistoryPreserved",
    "ac01OrgMoveSubtreeAccurateInDomain",
    "ac01ServiceOrgMoveAndSubtreeQuery",
    "ac01DisableMemberInOneTenantDoesNotAffectOther",
    "ac02CrossTenantParentAndOrgAssignmentRejected",
    "ac02CycleAndConcurrentParentSwapRejected",
    "ac02ForgedMemberIdAndStaleDirectoryVersionRejected",
    "ac02ExpiredAssignmentAndPrimaryOverlapRejected",
    "ac03ProvisioningInterruptedRetryCreatesSingleTenantRolesAndAdminRequest",
    "ac03SuspendAndExpireBlockNewOperations",
    "ac03RestoreRechecksEligibilityAndRequiresConfirmedAdmin",
    "ac03CloseArchiveBlocksRestoreAndRequestsSessionRevoke",
    "ac03QuotaEnforcedAndPreflightReadOnly",
    "ac03LifecycleVersionIdempotencyAndAuthorization",
}
REQUIRED = ("AC01", "AC02", "AC03", "V3-A09")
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
        result[f"HH_P03_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_P03_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_P03_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_P03_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/directory/pom.xml", "verify"],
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
    membership = DOMAIN_MEMBERSHIP.read_text(encoding="utf-8")
    tree = DOMAIN_TREE.read_text(encoding="utf-8")
    lifecycle = DOMAIN_LIFECYCLE.read_text(encoding="utf-8")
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
        for name in sorted(EXPECTED):
            group = name[:4].upper()
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_source_entry_assignments_and_subtree():
        for token in ("memberId(", "lifecycleVer()", "PRIMARY_OVERLAP", "changePrimary", "dismiss(",
                      "assignmentsAt", "AssignmentInterval", "overlaps("):
            expect(token in membership, f"Membership.java missing {token}")
        for token in ("descendants(", "subtree(", "CYCLE", "VERSION_CONFLICT", "CROSS_TENANT"):
            expect(token in tree, f"OrganizationTree.java missing {token}")
        for token in ("transferPrimary", "dismissMember", "assignmentsAt", "subtree(", "loadAssignments"):
            expect(token in service, f"DirectoryService.java missing {token}")
        for token in ("ux_org_name_per_parent", "ux_org_single_root", "ux_member_tenant_subject",
                      "directory_revision", "ck_org_not_self_parent"):
            expect(token in v1, f"V1 missing {token}")
        # 领域层保持纯业务：不导入 JDBC、数据库驱动或框架
        for domain in (membership, tree, lifecycle):
            for forbidden in ("java.sql", "org.postgresql", "springframework", "flyway"):
                expect(forbidden not in domain, f"domain must stay pure: {forbidden}")
        return {"pureDomain": True, "subtreeAndIntervals": True}
    check("AC01", "source_pure_domain_membership_tree_and_revision", ac01_source_entry_assignments_and_subtree)

    def ac02_source_rejections_zero_write():
        for token in ("FORGED_MEMBER", "CROSS_TENANT", "CYCLE", "VERSION_CONFLICT", "PRIMARY_OVERLAP",
                      "ASSIGNMENT_EXPIRED", "MEMBER_DISABLED", "lockTenant", "lockTree", "lockOperationalTenant",
                      "FOR UPDATE", "memberRow", "orgExistsInOtherTenant"):
            expect(token in service, f"DirectoryService.java missing {token}")
        return {"rejectionsMapped": True, "rowLocks": True}
    check("AC02", "source_forged_cross_tenant_cycle_locks_and_zero_write", ac02_source_rejections_zero_write)

    def ac03_source_lifecycle_provisioning_quota():
        for token in ("TenantLifecycle.next", "RESTORE_BLOCKED", "adminConfirmed", "SESSION_REVOKE_REQUIRED",
                      "tenant_provision_step", "tenant_request", "request_key", "QUOTA_EXCEEDED",
                      "NO_AUTO_CLEAN", "preflight", "TENANT_NOT_ACTIVE", "TenantLifecycle.blockReason",
                      "PROVISION_STEPS", "DEFAULT_ROLES_REQUEST", "ADMIN_BIND_REQUEST"):
            expect(token in service, f"DirectoryService.java missing {token}")
        for token in ("tenant_request", "tenant_provision_step", "tenant_notification", "CHECK (status IN",
                      "'PREPARING'", "'ARCHIVED'", "quota_members"):
            expect(token in v1, f"V1 missing {token}")
        for token in ("Status", "PREPARING", "SUSPENDED", "EXPIRED", "CLOSING", "ARCHIVED", "Quota"):
            expect(token in lifecycle, f"TenantLifecycle.java missing {token}")
        return {"lifecycleStateMachine": True, "idempotentProvisioning": True}
    check("AC03", "source_lifecycle_provisioning_idempotency_quota_and_preflight",
          ac03_source_lifecycle_provisioning_quota)

    # V3-A09 专项：租户开通中断重试、暂停、到期、恢复并申请注销（真实库用例证据映射）
    java_cases = java_summary["cases"] if java_summary else {}

    def derived(case: str, java_cases_needed: list[str]):
        states = {name: java_cases.get(name) for name in java_cases_needed}
        ok = all(state == "passed" for state in states.values())
        record("V3-A09", case, ok, {"surefire": states})

    derived("interrupted_provisioning_retry_single_tenant_roles_request_and_admin_binding_request",
            ["ac03ProvisioningInterruptedRetryCreatesSingleTenantRolesAndAdminRequest"])
    derived("suspend_and_expire_block_new_operations_single_tenant_scope",
            ["ac03SuspendAndExpireBlockNewOperations"])
    derived("restore_rechecks_product_and_member_eligibility_and_confirmed_admin",
            ["ac03RestoreRechecksEligibilityAndRequiresConfirmedAdmin"])
    derived("close_archive_and_session_revoke_request_without_restore",
            ["ac03CloseArchiveBlocksRestoreAndRequestsSessionRevoke"])
    derived("lifecycle_version_quota_preflight_and_idempotent_receipts",
            ["ac03QuotaEnforcedAndPreflightReadOnly", "ac03LifecycleVersionIdempotencyAndAuthorization",
             "ac01DisableMemberInOneTenantDoesNotAffectOther"])

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "P03", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
