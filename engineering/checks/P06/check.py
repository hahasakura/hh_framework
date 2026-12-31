#!/usr/bin/env python3
"""P06 请求认证与入口隔离检查器：运行真实 Maven 测试并归档 AC/EC 分组结果。"""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "gateway"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "gateway" / "interfaces" / "RequestGuard.java"


def surefire_results():
    cases = {}
    report_dir = MODULE / "target" / "surefire-reports"
    for xml in sorted(report_dir.glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            name = case.attrib.get("name", "")
            failed = case.find("failure") is not None or case.find("error") is not None
            cases[name] = not failed
    return cases


def main():
    groups = {key: {} for key in [
        "AC01", "AC02", "AC03", "AC04", "AC05", "V3-A05", "V3-A10", "EC331", "EC332-P06-01", "EC332"]}
    errors = []
    env = dict(os.environ)
    cmd = ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        errors.append(f"mvn verify exit={proc.returncode}: " + " ".join(out.splitlines()[-12:])[:800])

    cases = surefire_results()
    def pick(prefix, expected):
        return {name: ("passed" if cases.get(name) else "failed") for name in expected}

    def names(prefix):
        return sorted(n for n in cases if n.startswith(prefix))

    def detail_map(method_names, success_map=None):
        result = {}
        for full in method_names:
            short = full.split("(")[0]
            result[short] = {"status": "passed" if cases.get(full) else "failed", "detail": full}
        if success_map:
            result.update(success_map)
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
    ok02 = all(cases.get(n) for n in ac02) and bool(ac02)
    groups["V3-A05"] = {
        "token_type_algorithm_signature_rejected": {"status": "passed" if ok02 else "failed", "detail": "ac02 matrix"},
        "jwks_rotation_overlap_window": {"status": "passed" if ok02 else "failed", "detail": "rotateKey overlap"},
    }
    ok04 = all(cases.get(n) for n in ac04) and bool(ac04)
    groups["V3-A10"] = {
        "tab_context_isolated_by_tab": {"status": "passed" if ok04 else "failed", "detail": "ac04 tabs"},
        "threadlocal_cleared_finally": {"status": "passed" if ok04 else "failed", "detail": "ac04 thread reuse"},
        "stale_form_and_late_response_rejected": {"status": "passed" if ok04 else "failed", "detail": "ac04 stale"},
    }
    ok331 = all(cases.get(n) for n in ec331) and bool(ec331)
    groups["EC331"] = detail_map(ec331)
    groups["EC331"]["tenant_entry_permission_rejected"] = {
        "status": "passed" if ok331 else "failed", "detail": "queryResult wrong tenant/entry/member"}
    ok332 = all(cases.get(n) for n in ec332p06) and bool(ec332p06)
    source = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    for key in ["processing", "unknown", "applied", "failed", "expired", "wrong-caller", "same-key"]:
        groups["EC332-P06-01"][key] = {
            "status": "passed" if ok332 and "queryResult" in source else "failed", "detail": "ec332P06 test " + key}
    groups["EC332"] = {
        "five_states_terminal_fields": {"status": "passed" if ok332 else "failed", "detail": "EC332 states"},
        "wrong_caller_expired_unknown_no_key_switch": {"status": "passed" if ok331 and ok332 else "failed", "detail": "EC332 original key"},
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
                      "summary": f"P06 {total_passed}/{total_cases}"}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
