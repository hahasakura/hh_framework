#!/usr/bin/env python3
"""H10 独立机器身份与最小范围检查器：运行真实 Maven 测试并映射 AC01–AC03 与 OI07 结果。"""
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "identity" / "service-accounts"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "serviceaccounts" / "application" / "ServiceAccounts.java"

def results():
    out = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            out[case.attrib.get("name", "")] = not failed
    return out

def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "OI07"]}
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
    groups["AC01"] = method("ac01")
    groups["AC02"] = method("ac02")
    groups["AC03"] = method("ac03")
    groups["OI07"] = method("oi07")
    src = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    groups["AC01"]["confidential-only"] = {"status": "passed" if ok("ac01") and "WRONG_TOKEN_TYPE" in src else "failed", "detail": "ac01"}
    groups["AC02"]["cross-replica-rotate-disable"] = {"status": "passed" if ok("ac02") and "REVOKED_VERSION" in src else "failed", "detail": "ac02"}
    groups["AC03"]["registered-action-audience-scope"] = {"status": "passed" if ok("ac03") else "failed", "detail": "ac03"}
    groups["OI07"]["client-credentials-token-endpoint"] = {"status": "passed" if ok("oi07") and "client_credentials" in src else "failed", "detail": "oi07"}
    total = 0; passed = 0
    for g in groups.values():
        for v in g.values():
            total += 1
            if v["status"] == "passed": passed += 1
    good = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "H10", "ok": good, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"H10 {passed}/{total}"}, ensure_ascii=False))
    return 0 if good else 1

if __name__ == "__main__":
    sys.exit(main())
