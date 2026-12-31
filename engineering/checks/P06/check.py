#!/usr/bin/env python3
"""P06 请求认证与入口隔离检查器：运行真实 Maven 测试并归档 AC/EC 分组结果。

R07 增强：执行前清理旧 surefire 报告并校验报告新鲜度，固定测试方法清单与计数/跳过统计，
补充 P06 状态归属与共享存储适配器的源码/装配约束检查（运行验证仍以真实 Maven 测试为准）。
"""
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "gateway"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "gateway" / "interfaces" / "RequestGuard.java"
STATE_DIR = MODULE / "src" / "main" / "java" / "hh" / "gateway" / "state"
MIGRATION = MODULE / "src" / "main" / "resources" / "db" / "migration" / "gateway" / "V1__gateway_state.sql"
REPORT_DIR = MODULE / "target" / "surefire-reports"
SUREFIRE = REPORT_DIR / "TEST-hh.gateway.interfaces.RequestGuardTest.xml"
EXPECTED = {
    "ac01TabContextBoundToSubjectTenantMemberAppClientAndPool": "AC01",
    "ac01NoTenantSelectionMultiEnterpriseAndContextIsolation": "AC01",
    "ac02TokenValidationMatrixJwksRotationAndRejections": "AC02",
    "ac03ForgedTenantHeaderCrossClientInternalPathAndDisabledMemberRejected": "AC03",
    "ac04TwoTabsSameDeptSwitchTenantOldFormAndLateResponseRejected": "AC04",
    "ac04SharedAuthorityStoreTwoReplicasCacheInvalidationRestartAndConcurrency": "AC04",
    "ac05AuthorityAndStateStoreUnavailableFailClosed": "AC05",
    "ac05PathAmbiguityInternalPathsForgedSourceHeaderAndIdentityMixRejected": "AC05",
    "ec331ResultQueryFiveStatesAndTenantEntryPermissionRejected": "EC331",
    "ec332P06Api086FiveStatesTerminalWrongCallerExpiredUnknownNoKeySwitch": "EC332-P06-01",
}


def surefire_results(report_dir: Path, started: float):
    """只读取本次运行后新生成的报告；缺失或过期直接失败，避免复用旧报告。调用前已清理目录。"""
    xml = report_dir / SUREFIRE.name
    if not xml.is_file():
        raise AssertionError(f"missing fresh surefire report {SUREFIRE}")
    if xml.stat().st_mtime + 1.0 < started:
        raise AssertionError(f"stale surefire report {SUREFIRE}")
    root = ET.parse(xml).getroot()
    total = int(root.attrib.get("tests", "0"))
    failures = int(root.attrib.get("failures", "0"))
    errors = int(root.attrib.get("errors", "0"))
    skipped = int(root.attrib.get("skipped", "0"))
    if total != len(EXPECTED) or failures or errors or skipped:
        raise AssertionError(f"java tests total={total} failures={failures} errors={errors} skipped={skipped}")
    cases = {}
    for case in root.findall("testcase"):
        name = case.attrib.get("name", "").split("(")[0]
        failed = case.find("failure") is not None or case.find("error") is not None or case.find("skipped") is not None
        cases[name] = not failed
    missing = sorted(set(EXPECTED) - set(cases))
    failed = sorted(name for name in EXPECTED if not cases.get(name))
    if missing or failed:
        raise AssertionError(f"coverage missing={missing} failed={failed}")
    return cases


def main():
    required_groups = ["AC01", "AC02", "AC03", "AC04", "AC05", "V3-A05", "V3-A10", "EC331", "EC332-P06-01", "EC332"]
    groups = {key: {} for key in required_groups}
    errors = []
    started = time.time()
    if REPORT_DIR.exists():
        shutil.rmtree(REPORT_DIR, ignore_errors=True)
    env = dict(os.environ)
    cmd = ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        errors.append(f"mvn verify exit={proc.returncode}: " + " ".join(out.splitlines()[-12:])[:800])

    cases = {}
    try:
        cases = surefire_results(REPORT_DIR, started)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"fresh report check failed: {exc}")

    def names(prefix):
        return sorted(n for n in EXPECTED if n.startswith(prefix))

    def detail_map(method_names):
        result = {}
        for full in method_names:
            result[full] = {"status": "passed" if cases.get(full) else "failed", "detail": full}
        return result

    ac01 = names("ac01")
    ac02 = names("ac02")
    ac03 = names("ac03")
    ac04 = names("ac04")
    ac05 = names("ac05")
    ec331 = names("ec331")
    ec332p06 = names("ec332P06")
    groups["AC01"] = detail_map(ac01)
    groups["AC02"] = detail_map(ac02)
    groups["AC03"] = detail_map(ac03)
    groups["AC04"] = detail_map(ac04)
    groups["AC05"] = detail_map(ac05)
    source = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    state_files = sorted(p.name for p in STATE_DIR.glob("*.java")) if STATE_DIR.is_dir() else []
    migration = MIGRATION.read_text(encoding="utf-8") if MIGRATION.is_file() else ""
    ok02 = all(cases.get(n) for n in ac02) and bool(ac02)
    groups["V3-A05"] = {
        "token_type_algorithm_signature_rejected": {
            "status": "passed" if ok02 and "POOL_CLAIM_MISSING" in source and "verifyAccessToken" in source else "failed",
            "detail": "ac02 matrix + pool claim contract"},
        "jwks_rotation_overlap_window": {
            "status": "passed" if ok02 and "GatewayAuthority" in source else "failed",
            "detail": "rotateKey overlap + authority keys"},
    }
    ok04 = all(cases.get(n) for n in ac04) and bool(ac04)
    groups["V3-A10"] = {
        "tab_context_isolated_by_tab": {
            "status": "passed" if ok04 and "tabId" in source and "x-hh-tab" in source else "failed",
            "detail": "ac04 tabs + shared store tab binding"},
        "threadlocal_cleared_finally": {
            "status": "passed" if ok04 and "requestContext.remove()" in source else "failed",
            "detail": "ac04 thread reuse"},
        "stale_form_and_late_response_rejected": {
            "status": "passed" if ok04 and "CONTEXT_STALE" in source and "sessionVersion" in source else "failed",
            "detail": "ac04 stale + session version binding"},
    }
    ok331 = all(cases.get(n) for n in ec331) and bool(ec331)
    groups["EC331"] = detail_map(ec331)
    groups["EC331"]["tenant_entry_permission_rejected"] = {
        "status": "passed" if ok331 and "queryResult" in source and "TENANT_NOT_SELECTED" in source else "failed",
        "detail": "queryResult wrong tenant/entry/member + required tenant selection"}
    ok332 = all(cases.get(n) for n in ec332p06) and bool(ec332p06)
    state_tokens_present = all(token in source for token in
                               ("processing", "unknown", "applied", "failed", "expired", "queryResult",
                                "GatewayStateStore", "AUTHORITY_UNAVAILABLE", "STATE_UNAVAILABLE", "CONCURRENT_UPDATE"))
    for key in ["processing", "unknown", "applied", "failed", "expired", "wrong-caller", "same-key"]:
        groups["EC332-P06-01"][key] = {
            "status": "passed" if ok332 and state_tokens_present else "failed", "detail": "ec332P06 test " + key}
    adapters_ok = all(name in state_files for name in
                      ["GatewayAuthority.java", "CachedGatewayAuthority.java", "InMemoryGatewayAuthority.java",
                       "GatewayStateStore.java", "InMemoryGatewayStateStore.java", "JdbcGatewayStateStore.java"])
    migration_ok = all(token in migration for token in
                       ("CREATE TABLE IF NOT EXISTS gateway_context", "CREATE TABLE IF NOT EXISTS gateway_operation",
                        "session_version integer", "CHECK (state IN ('PROCESSING', 'UNKNOWN', 'APPLIED', 'FAILED', 'EXPIRED'))"))
    jdbc_ok = "JdbcGatewayStateStore.java" in state_files and "gateway_context" in (
        (STATE_DIR / "JdbcGatewayStateStore.java").read_text(encoding="utf-8") if (STATE_DIR / "JdbcGatewayStateStore.java").is_file() else "")
    groups["EC332"] = {
        "five_states_terminal_fields": {
            "status": "passed" if ok332 and state_tokens_present and adapters_ok else "failed",
            "detail": "EC332 states + shared state adapters"},
        "wrong_caller_expired_unknown_no_key_switch": {
            "status": "passed" if ok331 and ok332 and adapters_ok and jdbc_ok and migration_ok else "failed",
            "detail": "EC332 original key + PostgreSQL schema"},
    }

    total_cases = 0
    total_passed = 0
    for group, items in groups.items():
        for item in items.values():
            total_cases += 1
            if item["status"] == "passed":
                total_passed += 1
    ok = proc.returncode == 0 and not errors and total_cases > 0 and total_passed == total_cases
    print(json.dumps({"task": "P06", "ok": ok, "groups": groups, "total_passed": total_passed,
                      "total_cases": total_cases, "errors": errors,
                      "summary": f"P06 {total_passed}/{total_cases} javaTests={len(cases)}"}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
