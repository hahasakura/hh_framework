#!/usr/bin/env python3
"""S10 检查器：运行通用数据与任务服务契约级本地验收并输出分组结果。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SERVICES = ROOT / "engineering" / "acceptance" / "services" / "services.py"
CATALOG = ROOT / "docs" / "catalog" / "services-catalog.json"
REQUIRED = ("AC01", "AC02", "AC03", "V3-G06", "V3-A09", "V3-A12", "V3-B04", "V3-B06")


def main() -> int:
    groups: dict[str, dict] = {key: {} for key in REQUIRED}
    errors: list[str] = []
    if not SERVICES.is_file():
        errors.append("缺少 engineering/acceptance/services/services.py")
    elif not CATALOG.is_file():
        errors.append("缺少 docs/catalog/services-catalog.json")
    else:
        try:
            spec = importlib.util.spec_from_file_location("s10_services", SERVICES)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            raw = module.run_all()
            for key in REQUIRED:
                cases = raw.get(key) or {}
                groups[key] = {
                    name: {
                        "status": value.get("status", "failed") if isinstance(value, dict) else "failed",
                        "detail": value.get("detail") if isinstance(value, dict) else value,
                    }
                    for name, value in cases.items()
                }
                if not groups[key]:
                    errors.append(f"{key}: 缺少真实用例")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"验收脚本执行失败: {type(exc).__name__}: {exc}")
    failed = [f"{key}.{name}" for key, cases in groups.items()
              for name, value in cases.items() if value["status"] != "passed"]
    errors.extend(f"用例未通过: {name}" for name in failed[:20])
    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for value in cases.values() if value["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S10",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors[:20],
        "summary": f"S10 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
