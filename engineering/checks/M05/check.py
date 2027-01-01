#!/usr/bin/env python3
"""M05 检查器：运行 hh-approval-runtime 模块真实 JUnit 用例，按验收清单归组输出。
组：AC01（旧实例依原定义/幂等/并发唯一胜者）、AC02（自审/代办/越权撤回/终态再写拒绝）、
EC332-M05-01（closed/recheck/no-advance）、EC332（Q-28 停节点恢复、旧版本冲突）。"""
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]; MODULE = ROOT / "platform" / "approval" / "runtime"
CANON = {"ec332Closed": "closed", "ec332Recheck": "recheck", "ec332NoAdvance": "no-advance"}

def group_of(name):
    if name.startswith("ac01"): return "AC01"
    if name.startswith("ac02"): return "AC02"
    if name in CANON: return "EC332-M05-01"
    if name.startswith("q28") or name.startswith("race"): return "EC332"
    return None

def main():
    groups = {"AC01": {}, "AC02": {}, "EC332-M05-01": {}, "EC332": {}}; errors = []
    proc = subprocess.run(["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "clean", "verify"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=dict(os.environ))
    if proc.returncode != 0:
        errors.append("mvn exit=" + str(proc.returncode) + ": " + " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500])
    cases = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name", "")] = c.find("failure") is None and c.find("error") is None
    for name, ok in sorted(cases.items()):
        g = group_of(name)
        if g is None: continue
        groups[g][CANON.get(name, name)] = {"status": "passed" if ok else "failed", "detail": name}
    for g, items in groups.items():
        if not items: errors.append("group empty: " + g)
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({"task": "M05", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"M05 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
