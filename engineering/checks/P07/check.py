#!/usr/bin/env python3
"""P07 按动作记录范围检查器：运行真实 Maven 测试并映射 AC/EC332 场景结果。"""
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "identity" / "policy"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "policy" / "domain" / "DecisionService.java"

def results():
    out = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            out[case.attrib.get("name", "")] = not failed
    return out

def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "AC04", "EC331", "EC332-P07-01", "EC332"]}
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
    for g, prefix in [("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03"), ("AC04", "ac04"), ("EC331", "ec331")]:
        groups[g] = method(prefix)
    src = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    good = ok("ec332P07") and "validateCached" in src and "revoke" in src
    for key in ["directory", "binding", "gate", "closed-remove"]:
        groups["EC332-P07-01"][key] = {"status": "passed" if good else "failed", "detail": "ec332P07_01:" + key}
    groups["EC332"] = {
        "generation-rejects-and-revoke-available": {"status": "passed" if good else "failed", "detail": "EC332-P07-01"},
        "stale-cache-directory-gate-unknown-version": {"status": "passed" if ok("ec331") else "failed", "detail": "EC331"},
    }
    total = 0; passed = 0
    for g in groups.values():
        for v in g.values():
            total += 1
            if v["status"] == "passed": passed += 1
    okall = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "P07", "ok": okall, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"P07 {passed}/{total}"}, ensure_ascii=False))
    return 0 if okall else 1

if __name__ == "__main__":
    sys.exit(main())
