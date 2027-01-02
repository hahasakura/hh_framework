#!/usr/bin/env python3
"""D06 检查器：运行资源预算与性能验收夹具。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "performance" / "capacity.py"


def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "EC331", "EC332-D06-01", "EC332"]}
    errors = []
    if not MODULE.is_file():
        print(json.dumps({"task": "D06", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing capacity.py"], "summary": "D06 0/0"},
                         ensure_ascii=False))
        return 1
    spec = importlib.util.spec_from_file_location("d06_capacity", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    for name, passed in mod.self_test().items():
        group = "AC01" if "AC01" in name else "AC02" if "AC02" in name else "AC03"
        groups[group][name] = {"status": "passed" if passed else "failed", "detail": "self_test"}
    scenarios = mod.scenario_results()
    for key, passed in scenarios.items():
        groups["EC332-D06-01"][key] = {"status": "passed" if passed else "failed", "detail": "capacity scenario"}
    ac_names = ["AC01", "AC02", "AC03"]
    ac_ok = all(all(x["status"] == "passed" for x in groups[g].values()) and groups[g] for g in ac_names)
    groups["EC331"]["EC331 budget-boundary-and-stop-recorded"] = {
        "status": "passed" if ac_ok else "failed", "detail": "performance budget acceptance"}
    groups["EC332"]["EC332 D06 capacity scenarios"] = {
        "status": "passed" if all(scenarios.values()) else "failed", "detail": "EC332-D06-01"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 13 and passed == total and not errors
    print(json.dumps({"task": "D06", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"D06 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
