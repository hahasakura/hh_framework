#!/usr/bin/env python3
"""TASK-D07 检查器：委托本地交付验收引擎并校验必需组与场景集合。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENGINE = ROOT / "engineering/acceptance/delivery/delivery.py"


def main() -> int:
    try:
        spec = importlib.util.spec_from_file_location("hh_d07_delivery", ENGINE)
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载 D07 引擎")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        payload = mod.run_all(ROOT)
        missing = [g for g in mod.REQUIRED_CHECKS if not payload["groups"].get(g)]
        scenario_errors = []
        for group, names in mod.SCENARIO_IDS.items():
            actual = payload["groups"].get(group, {})
            for name in names:
                if name not in actual or actual[name]["status"] != "passed":
                    scenario_errors.append(f"{group}/{name}")
        if missing or scenario_errors:
            payload["ok"] = False
            payload.setdefault("errors", []).extend(
                [f"缺少检查组: {g}" for g in missing] + [f"场景未通过: {x}" for x in scenario_errors])
        payload["task"] = "D07"
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return 0 if payload.get("ok") else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"task": "D07", "ok": False, "groups": {}, "total_passed": 0, "total_cases": 0,
                          "errors": [f"{type(exc).__name__}: {exc}"], "summary": "D07 0/0"},
                         ensure_ascii=False, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
