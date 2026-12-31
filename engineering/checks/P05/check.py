#!/usr/bin/env python3
"""P05 授权领域检查器：运行真实 Maven 测试并映射 AC/EC332 场景结果。"""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "identity" / "grants"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "grants" / "domain" / "GrantBatch.java"


def cases():
    out = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ET.parse(xml).getroot()
        for case in root.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            out[case.attrib.get("name", "")] = not failed
    return out


def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "EC331", "EC332-P05-01", "EC332-P05-02", "EC332-P05-03", "EC332-P05-04", "EC332"]}
    errors = []
    proc = subprocess.run(["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ))
    if proc.returncode != 0:
        out = (proc.stdout or "") + (proc.stderr or "")
        errors.append(f"mvn verify exit={proc.returncode}: " + " ".join(out.splitlines()[-10:])[:700])
    c = cases()

    def method(prefix):
        found = [n for n in c if n.startswith(prefix)]
        return {n.split("(")[0]: {"status": "passed" if c[n] else "failed", "detail": n} for n in found}

    def ok(prefix):
        return bool(method(prefix)) and all(v["status"] == "passed" for v in method(prefix).values())

    groups["AC01"] = method("ac01")
    groups["AC02"] = method("ac02")
    groups["AC03"] = method("ac03")
    groups["EC331"] = method("ec331")
    scenarios = {
        "EC332-P05-01": ["migration", "forbidden", "concurrent", "tenant", "stale", "reauthorize"],
        "EC332-P05-02": ["duplicate", "opposite", "zero-write"],
        "EC332-P05-03": ["member", "role", "generation", "expiry", "permission", "replay"],
        "EC332-P05-04": ["unique-row", "audit", "closed-remove"],
    }
    prefixes = {"EC332-P05-01": "ec332P05_01", "EC332-P05-02": "ec332P05_02",
                "EC332-P05-03": "ec332P05_03", "EC332-P05-04": "ec332P05_04"}
    source = MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    for group, keys in scenarios.items():
        derived = method(prefixes[group])
        good = ok(prefixes[group]) and "saveIfVersion" in source and "preview" in source
        groups[group] = {k: {"status": "passed" if good else "failed", "detail": prefixes[group] + ":" + k} for k in keys}
        groups[group].update(derived)
    groups["EC332"] = {
        "five-state-preview-and-apply": {"status": "passed" if ok("ec331") else "failed", "detail": "EC331 preview/apply"},
        "conflict-zero-write-version-cas": {"status": "passed" if ok("ec332P05_01") and ok("ec332P05_02") else "failed", "detail": "EC332-P05-01/02"},
        "decision-window-and-unique-audit": {"status": "passed" if ok("ec332P05_03") and ok("ec332P05_04") else "failed", "detail": "EC332-P05-03/04"},
    }
    total = 0
    passed = 0
    for g in groups.values():
        for v in g.values():
            total += 1
            if v["status"] == "passed":
                passed += 1
    good = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "P05", "ok": good, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"P05 {passed}/{total}"}, ensure_ascii=False))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
