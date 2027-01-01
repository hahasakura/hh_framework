#!/usr/bin/env python3
"""P14 检查器：调用 engineering/acceptance/platform/identity_e2e.py 校验 27 个检查组。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VERIFY = ROOT / "engineering" / "acceptance" / "platform" / "identity_e2e.py"
REQUIRED = [
    "AC01", "AC02", "AC03", "V3-G05",
    "V3-E01", "V3-E02", "V3-E03", "V3-E04", "V3-E05",
    "V3-A01", "V3-A02", "V3-A03", "V3-A04", "V3-A05", "V3-A06",
    "V3-A08", "V3-A09", "V3-A10", "V3-A11",
    "V3-B05", "V3-B06", "V3-D04", "V3-D05", "V3-G04",
    "EC331", "EC332-P14-01", "EC332",
]
SCENARIO_KEYS = ("tenants", "cancel", "exit", "replay")


def main() -> int:
    errors: list[str] = []
    groups: dict[str, dict] = {key: {} for key in REQUIRED}
    try:
        proc = subprocess.run([sys.executable, "-B", str(VERIFY)], cwd=str(ROOT), capture_output=True,
                              text=True, encoding="utf8", errors="replace", timeout=1650)
    except Exception as exc:  # noqa: BLE001
        proc = None
        errors.append(f"verify 执行失败: {type(exc).__name__}: {exc}")
    payload = None
    if proc is not None:
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else None
        except Exception as exc:  # noqa: BLE001
            errors.append(f"无法解析 verify 输出: {exc}")
        if proc.returncode != 0 and not errors:
            errors.append(f"verify 退出码 {proc.returncode}")
        if payload is None:
            tail = ((proc.stdout or "")[-800:] + (proc.stderr or "")[-800:]) if proc else ""
            errors.append(f"verify 无 JSON 输出: {tail}")
    if payload:
        raw_groups = payload.get("groups") or {}
        for key in REQUIRED:
            cases = raw_groups.get(key) or {}
            groups[key] = {name: value.get("status", "failed") if isinstance(value, dict) else value
                           for name, value in cases.items()}
        errors.extend(payload.get("errors") or [])
    for key in REQUIRED:
        if not groups[key]:
            groups[key] = {"no_cases": "failed"}
            errors.append(f"{key}: 缺少真实用例")
    scenario = groups.get("EC332-P14-01", {})
    for case_key in SCENARIO_KEYS:
        if scenario.get(case_key) != "passed":
            errors.append(f"EC332-P14-01: 缺少或未通过场景用例 {case_key}")
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for v in g.values() if v == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "P14",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors[:20],
        "summary": f"P14 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
