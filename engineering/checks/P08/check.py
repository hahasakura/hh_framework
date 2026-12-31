#!/usr/bin/env python3
"""P08 字段策略与写入检查器：运行真实 Maven 测试并映射 AC/EC332 场景结果。"""
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "foundation" / "java" / "field-policy"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "fieldpolicy" / "domain" / "FieldPolicy.java"
def results():
    out = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            out[case.attrib.get("name", "")] = not failed
    return out
def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "EC332-P08-01", "EC332"]}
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
    good = ok("ec332P08") and "SENSITIVE_SORT_DENIED" in src and "evaluate" in src
    for key in ["plaintext", "sort", "write", "row-source"]:
        groups["EC332-P08-01"][key] = {"status": "passed" if good else "failed", "detail": "ec332P08_01:" + key}
    groups["EC332"] = {
        "plaintext-masked-by-row": {"status": "passed" if ok("ec332P08") and ok("ac01") else "failed", "detail": "EC332-P08-01"},
        "probes-and-write-forbidden": {"status": "passed" if ok("ac02") and ok("ac03") else "failed", "detail": "AC02/AC03"},
    }
    total = 0; passed = 0
    for g in groups.values():
        for v in g.values():
            total += 1
            if v["status"] == "passed": passed += 1
    okall = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "P08", "ok": okall, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"P08 {passed}/{total}"}, ensure_ascii=False))
    return 0 if okall else 1
if __name__ == "__main__":
    sys.exit(main())
