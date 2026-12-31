#!/usr/bin/env python3
"""RM04 完善网关状态管理与多副本一致性：复用 P06 与跨模块集成检查器真实运行结果汇总本地整改证据。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DELEGATES = [("P06", "engineering/checks/P06/check.py"), ("RM06", "engineering/checks/RM06/check.py")]


def parse(stdout: str):
    text = stdout.strip()
    try:
        return json.loads(text)
    except Exception:
        lines = text.splitlines()
        for idx in range(len(lines) - 1, -1, -1):
            if lines[idx].lstrip().startswith("{"):
                return json.loads("\n".join(lines[idx:]))
        raise ValueError("no json output")


def main():
    cases = {}
    errors = []
    for label, rel in DELEGATES:
        proc = subprocess.run([sys.executable, "-B", rel], cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=1800)
        try:
            payload = parse(proc.stdout)
        except Exception as exc:  # noqa: BLE001
            cases[f"{label}:runner"] = {"status": "failed", "detail": {"error": f"rc={proc.returncode} {str(exc)[:200]}"}}
            errors.append(f"{label}: invalid output")
            continue
        if proc.returncode != 0 or payload.get("ok") is not True or payload.get("errors"):
            errors.append(f"{label}: rc={proc.returncode} ok={payload.get('ok')}")
        before = len(cases)
        for group, items in (payload.get("groups") or {}).items():
            for name, value in items.items():
                state = value if isinstance(value, str) else (value or {}).get("status")
                cases[f"{label}:{group}.{name}"] = {"status": state, "detail": f"{label} live checker result"}
        if len(cases) == before:
            cases[f"{label}:runner"] = {"status": "failed", "detail": {"error": "no cases"}}
            errors.append(f"{label}: empty result")
    passed = sum(1 for v in cases.values() if v["status"] == "passed")
    ok = not errors and bool(cases) and passed == len(cases)
    print(json.dumps({"task": "RM04", "ok": ok, "groups": {"ALL": cases}, "total_passed": passed,
                      "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
