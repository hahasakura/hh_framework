#!/usr/bin/env python3
"""R05 检查器：运行跨模块授权一致性验证夹具。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "engineering" / "acceptance" / "access" / "matrix.py"


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    if not FIXTURE.is_file():
        print(json.dumps({"task": "R05", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing matrix.py"], "summary": "R05 0/0"},
                         ensure_ascii=False))
        return 1
    spec = importlib.util.spec_from_file_location("r05_matrix", FIXTURE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    for case in mod.self_test():
        group = "AC01" if "AC01" in case["name"] else "AC02"
        groups[group][case["name"]] = {"status": "passed" if case["passed"] else "failed", "detail": "self_test"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 2 and passed == total and not errors
    print(json.dumps({"task": "R05", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"R05 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
