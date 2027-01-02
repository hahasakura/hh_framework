#!/usr/bin/env python3
"""D08 检查器：验证单一写入权切换、冻结反向补齐对账与阻断降级。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "acceptance" / "cutover" / "cutover.py"


def main():
    groups = {"AC01": {}, "AC02": {}, "V3-B03": {}}
    errors = []
    if not MODULE.is_file():
        print(json.dumps({"task": "D08", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing cutover.py"], "summary": "D08 0/0"},
                         ensure_ascii=False))
        return 1
    spec = importlib.util.spec_from_file_location("d08_cutover", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    results = mod.self_test()
    for name, passed in results.items():
        if "AC01" in name:
            group = "AC01"
        elif "AC02" in name:
            group = "AC02"
        else:
            group = "V3-B03"
        groups[group][name] = {"status": "passed" if passed else "failed", "detail": "self_test"}
    # V3-B03 汇总校验：无新写入直接恢复 + 已有新写入冻结反向补齐对账
    v3_ok = all(v for n, v in results.items() if "AC01" in n)
    groups["V3-B03"]["V3-B03 single-writer-cutover-direct-restore-and-reconcile"] = {
        "status": "passed" if v3_ok else "failed", "detail": "cutover restore scenarios"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 6 and passed == total and not errors
    print(json.dumps({"task": "D08", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"D08 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
