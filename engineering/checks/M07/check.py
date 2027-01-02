#!/usr/bin/env python3
"""M07 检查器：加载 collaboration 入口并输出 verify.py 统一 JSON 信封。

任何必测项未执行、任一用例失败或出现异常均返回非零，不伪造证据。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engineering" / "acceptance" / "collaboration"))


def main() -> int:
    try:
        import collaboration  # type: ignore
        report = collaboration.run_all()
    except Exception as exc:  # pragma: no cover - 异常路径仅输出失败信封
        payload = {
            "task": "M07",
            "ok": False,
            "groups": {"AC01": {"checker-entry": {"status": "failed", "detail": str(exc)}},
                       "AC02": {"checker-entry": {"status": "failed", "detail": str(exc)}}},
            "total_passed": 0,
            "total_cases": 2,
            "errors": [f"collaboration entry failed: {exc}"],
            "summary": "M07 0/2",
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 1
    groups = report.get("checks") or {}
    errors = list(report.get("errors") or [])
    for group in ("AC01", "AC02"):
        if not isinstance(groups.get(group), dict) or not groups[group]:
            errors.append(f"group empty: {group}")
            groups.setdefault(group, {})
    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values()
                 for item in cases.values() if item.get("status") == "passed")
    ok = not errors and total > 0 and total == passed
    payload = {
        "task": "M07",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"M07 {passed}/{total}",
        "independent": report.get("independent"),
        "static": report.get("static"),
        "combined": report.get("combined"),
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
