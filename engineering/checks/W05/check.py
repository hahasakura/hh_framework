#!/usr/bin/env python3
"""W05 报告适配与隔离检查器：运行 Node 契约夹具并归档 AC01–AC05。

仅运行本地合成/脱敏夹具：字段白名单、脱敏投影、上下文代次、时效分区、
SV01 离线三种状态、SV02 目标切换/迟到丢弃/撤权清屏、SV03 到期边界、
无可信时间与同引用异内容冲突隔离。不宣称现场界面或真实集群已验证。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "engineering" / "studio" / "reports"
ADAPTER = REPORTS / "adapter.ts"
TEST = REPORTS / "adapter-contract.test.mjs"
GROUPS = ("AC01", "AC02", "AC03", "AC04", "AC05")


def emit(groups, errors):
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for cases in groups.values() for c in cases.values() if c["status"] == "passed")
    ok = total > 0 and passed == total and not errors and all(groups[g] for g in GROUPS)
    print(json.dumps({
        "task": "W05",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
    }, ensure_ascii=False))
    return 0 if ok else 1


def main():
    groups = {key: {} for key in GROUPS}
    errors = []
    missing = [p.name for p in (ADAPTER, TEST) if not p.is_file()]
    if missing:
        errors.append(f"missing report adapter files: {', '.join(missing)}")
        return emit(groups, errors)

    try:
        proc = subprocess.run(
            ["node", str(TEST)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        errors.append(f"node contract runner failed: {exc}")
        return emit(groups, errors)

    for line in proc.stdout.splitlines():
        if not line.startswith("CASE|"):
            continue
        parts = line.split("|", 4)
        if len(parts) < 4:
            errors.append(f"malformed case line: {line[:120]}")
            continue
        _, group, name, status = parts[0], parts[1], parts[2], parts[3]
        detail = parts[4] if len(parts) > 4 else ""
        if group not in groups:
            errors.append(f"case 未归属验收组: {group}/{name}")
            continue
        groups[group][name] = {"status": status, "detail": detail}
        if status != "passed":
            errors.append(f"{group}/{name}: {detail}")
    if proc.returncode != 0:
        tail = (proc.stdout + "\n" + proc.stderr).strip()[-600:]
        errors.append(f"node contract exit {proc.returncode}: {tail}")
    return emit(groups, errors)


if __name__ == "__main__":
    sys.exit(main())
