#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "identity" / "session"
# 结果项 → JUnit 测试方法前缀
GROUPS = [("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03"), ("V3-A02", "v3a02"), ("OI08", "oi08"), ("OI09", "oi09")]


def main():
    errors = []
    proc = subprocess.run(["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "clean", "verify"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=dict(os.environ))
    if proc.returncode != 0:
        tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500]
        errors.append("mvn exit=" + str(proc.returncode) + ": " + tail)
    cases = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name", "")] = c.find("failure") is None and c.find("error") is None
    groups = {}
    for key, prefix in GROUPS:
        groups[key] = {}
        found = [n for n in cases if n.startswith(prefix)]
        if not found:
            groups[key][prefix] = {"status": "failed", "detail": "not run"}
        for name in found:
            groups[key][name.split("(")[0]] = {"status": "passed" if cases[name] else "failed", "detail": name}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "P16", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"P16 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
