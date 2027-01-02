#!/usr/bin/env python3
"""TASK-R07 检查器：执行可复用服务底座验收并输出统一分组 JSON。

真实环境要求：设置 HH_K8S_HANDOFF 指向本地 K8s 交接目录（包含 kubeconfig.yaml），
检查器会在 hh-dev 真实部署并清理核心组合与全量组合；不得用跳过或伪造用例替代。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "engineering" / "acceptance" / "platform-release" / "reuse.py"
REQUIRED = (
    "AC01", "AC02", "AC03", "AC04",
    "V3-A01", "V3-A02", "V3-A03", "V3-A04", "V3-A05", "V3-A06", "V3-A07",
    "V3-G01", "V3-G05", "V3-G06", "V3-G07",
)


def _load_reuse():
    spec = importlib.util.spec_from_file_location("r07_platform_release_reuse", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 R07 验收模块")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    errors: list[str] = []
    groups: dict[str, dict[str, dict]] = {key: {} for key in REQUIRED}
    try:
        if not MODULE_PATH.is_file():
            raise RuntimeError("缺少 engineering/acceptance/platform-release/reuse.py")
        module = _load_reuse()
        handoff = os.environ.get("HH_K8S_HANDOFF")
        kubectl = os.environ.get("HH_KUBECTL") or shutil.which("kubectl") or "kubectl"
        raw_groups = module.run_all(handoff=handoff, kubectl=kubectl)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{type(exc).__name__}: {exc}")
        raw_groups = {}

    for key in REQUIRED:
        cases = (raw_groups or {}).get(key) or {}
        normalized: dict[str, dict] = {}
        for name, value in cases.items():
            if not isinstance(value, dict):
                normalized[name] = {"status": "failed", "detail": "用例结果格式无效"}
                continue
            status = value.get("status", "failed")
            normalized[name] = {
                "status": "passed" if status == "passed" else "failed",
                "detail": value.get("detail"),
            }
        groups[key] = normalized
        if not normalized:
            errors.append(f"{key} 无可执行用例")
        for name, item in normalized.items():
            if item["status"] != "passed":
                errors.append(f"{key}/{name}: {str(item.get('detail') or '')[:300]}")

    total = sum(len(items) for items in groups.values())
    passed = sum(1 for items in groups.values() for item in items.values() if item["status"] == "passed")
    ok = not errors and total > 0 and passed == total and all(groups[key] for key in REQUIRED)
    result = {
        "task": "R07",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
