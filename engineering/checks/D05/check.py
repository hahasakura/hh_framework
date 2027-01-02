#!/usr/bin/env python3
"""D05 检查器：验证回退与向前修复演练验收。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "acceptance" / "release" / "rollback.py"


def main():
    groups = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors = []
    if not MODULE.is_file():
        print(json.dumps({"task": "D05", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing rollback.py"], "summary": "D05 0/0"},
                         ensure_ascii=False))
        return 1
    spec = importlib.util.spec_from_file_location("d05_rollback", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    for name, passed in mod.self_test().items():
        group = "AC01" if "AC01" in name else "AC02" if "AC02" in name else "AC03"
        groups[group][name] = {"status": "passed" if passed else "failed", "detail": "self_test"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 3 and passed == total and not errors
    print(json.dumps({"task": "D05", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"D05 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
