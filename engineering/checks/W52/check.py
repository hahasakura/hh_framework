#!/usr/bin/env python3
"""W52 检查器：运行发行来源视图模型契约测试，覆盖 AC01–AC04。

仅本地契约夹具真实运行；不连接集群、不启动业务服务、不宣称现场 UI 或真实集群已验证。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEST = ROOT / "engineering" / "studio" / "builds" / "provenance-contract.test.mjs"
TSX = ROOT / "engineering" / "studio" / "builds" / "Provenance.tsx"

TASK = "W52"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")


def main():
    groups = {key: {} for key in REQUIRED}
    errors = []
    if not TEST.is_file() or not TSX.is_file():
        errors.append("missing provenance files: 模型契约测试或组件缺失")
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0, "errors": errors,
        }, ensure_ascii=False))
        return 1

    proc = subprocess.run(
        ["node", str(TEST)], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    for line in proc.stdout.splitlines():
        if not line.startswith("CASE "):
            continue
        rest = line[len("CASE "):].strip()
        if " " not in rest:
            continue
        name, status = rest.rsplit(" ", 1)
        group = next((g for g in REQUIRED if g in name), None)
        if group:
            groups[group][name] = {"status": status, "detail": "node provenance-contract.test.mjs"}
    if proc.returncode != 0:
        errors.append((proc.stdout + proc.stderr)[-300:])

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = (proc.returncode == 0 and not errors
          and all(groups[key] for key in REQUIRED) and passed == total)
    print(json.dumps({
        "task": TASK, "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
