#!/usr/bin/env python3
"""P09 撤权及授权诊断检查器：运行真实 Maven 测试并映射 AC/V3-A11/EC332 场景结果。"""
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "identity" / "diagnostics"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "diagnostics" / "infrastructure" / "EpochReader.java"
def results():
    out = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            out[case.attrib.get("name", "")] = not failed
    return out
def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "V3-A11", "EC332-P09-01", "EC332"]}
    errors = []
    proc = subprocess.run(["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ))
    if proc.returncode != 0:
        out = (proc.stdout or "") + (proc.stderr or "")
        errors.append(f"mvn verify exit={proc.returncode}: " + " ".join(out.splitlines()[-10:])[:700])
    c = results()
    def method(prefix):
        return {n.split("(")[0]: {"status": "passed" if c[n] else "failed", "detail": n} for n in c if n.startswith(prefix)}
    def ok(prefix):
        m = method(prefix)
        return bool(m) and all(v["status"] == "passed" for v in m.values())
    groups["AC01"] = method("ac01"); groups["AC02"] = method("ac02"); groups["AC03"] = method("ac03")
    src = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    a11 = ok("ac03") and "AUTHORITATIVE_UNAVAILABLE" in src and "recheckHighRiskBeforeEffect" in src
    groups["V3-A11"] = {
        "delayed-notification-and-old-cache-rejected": {"status": "passed" if a11 else "failed", "detail": "ac03"},
        "authoritative-unavailable-fail-closed": {"status": "passed" if a11 else "failed", "detail": "ac03"},
        "high-risk-recheck-before-effect": {"status": "passed" if a11 else "failed", "detail": "ac03"},
    }
    good = ok("ec332P09") and "diagnose" in src and "cacheAllow" in src
    for key in ["notification-loss", "stale-cache", "diagnosis"]:
        groups["EC332-P09-01"][key] = {"status": "passed" if good else "failed", "detail": "ec332P09_01:" + key}
    groups["EC332"] = {
        "revoked-first-request-all-instances": {"status": "passed" if ok("ac01") and a11 else "failed", "detail": "AC01/V3-A11"},
        "diagnosis-permission-and-policy-unknown": {"status": "passed" if ok("ac02") and ok("ec332P09") else "failed", "detail": "AC02/EC332-P09-01"},
    }
    total = 0; passed = 0
    for g in groups.values():
        for v in g.values():
            total += 1
            if v["status"] == "passed": passed += 1
    okall = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "P09", "ok": okall, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"P09 {passed}/{total}"}, ensure_ascii=False))
    return 0 if okall else 1
if __name__ == "__main__":
    sys.exit(main())
