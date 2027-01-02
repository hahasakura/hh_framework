#!/usr/bin/env python3
"""W03 核对工作台宿主检查器：执行宿主契约夹具并归档 AC01–AC04（不宣称现场 UI 已验证）。

仅运行本地 Node 契约测试：装配 HH 工程壳、扩展注册、授权代次、离线回放宿主、
授权门控正文、离线禁用在线执行器、SV12 安全呈现与 SV64 三种进入场景。
不连接集群、不读取凭据、不发起在线执行或写入。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEST = ROOT / "engineering" / "studio" / "host" / "host-contract.test.mjs"
MODEL = ROOT / "engineering" / "studio" / "host" / "hostModel.mjs"
TSX = ROOT / "engineering" / "studio" / "host" / "StudioShell.tsx"

GROUPS = ("AC01", "AC02", "AC03", "AC04")


def main():
    groups = {key: {} for key in GROUPS}
    errors = []
    if not TEST.is_file() or not MODEL.is_file() or not TSX.is_file():
        missing = [p.name for p in (TEST, MODEL, TSX) if not p.is_file()]
        print(json.dumps({
            "task": "W03", "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"missing host files: {', '.join(missing)}"],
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
        group = next((g for g in GROUPS if g in name), None)
        if group is None:
            errors.append(f"case 未归属验收组: {name}")
            continue
        groups[group][name] = {"status": status, "detail": "node host-contract.test.mjs"}

    if proc.returncode != 0:
        errors.append((proc.stdout + proc.stderr)[-300:])

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for cases in groups.values() for c in cases.values() if c["status"] == "passed")
    ok = proc.returncode == 0 and total >= len(GROUPS) and passed == total and not errors
    print(json.dumps({
        "task": "W03", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
