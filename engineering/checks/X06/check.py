#!/usr/bin/env python3
"""X06 检查器：运行平台 AI 授权检索边界真实 JUnit 用例并归档分组结果。"""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
POM = ROOT / "platform" / "ai" / "pom.xml"
REPORT_DIR = ROOT / "platform" / "ai" / "target" / "surefire-reports"


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    if not POM.is_file():
        print(json.dumps({"task": "X06", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing platform/ai/pom.xml"],
                          "summary": "X06 0/0"}, ensure_ascii=False))
        return 1
    wrapper = "mvnw.cmd" if os.name == "nt" else "./mvnw"
    command = [str(ROOT / wrapper), "-B", "-q", "-f", str(POM), "test"]
    env = dict(os.environ)
    env.setdefault("JAVA_HOME", env.get("JAVA_HOME", ""))
    proc = subprocess.run(command, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        errors.append("maven test failed: " + (proc.stdout + proc.stderr)[-400:])
    for xml in sorted(REPORT_DIR.glob("TEST-*.xml")):
        try:
            tree = ET.parse(xml)
        except ET.ParseError as exc:
            errors.append(f"invalid surefire report {xml.name}: {exc}")
            continue
        for case in tree.getroot().iter("testcase"):
            name = case.attrib.get("name", "")
            if name.startswith("ac01"):
                group = "AC01"
            elif name.startswith("ac02"):
                group = "AC02"
            else:
                continue
            failed = case.find("failure") is not None or case.find("error") is not None
            skipped = case.find("skipped") is not None
            status = "failed" if failed or skipped else "passed"
            groups[group][name] = {"status": status, "detail": f"{xml.name}#{name}"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    if total == 0:
        errors.append("no test cases parsed")
    ok = proc.returncode == 0 and total == 6 and passed == 6 and not errors
    print(json.dumps({"task": "X06", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"X06 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
