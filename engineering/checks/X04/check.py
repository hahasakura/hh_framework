#!/usr/bin/env python3
"""X04 检查器：执行证书引用模型契约测试并归档 AC01–AC03。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEST = ROOT / "engineering" / "studio" / "certificates" / "certificates-contract.test.mjs"
TSX = ROOT / "engineering" / "studio" / "certificates" / "CertificatePage.tsx"


def main():
    groups = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors = []
    if not TEST.is_file() or not TSX.is_file():
        print(json.dumps({"task": "X04", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing certificate files"], "summary": "X04 0/0"},
                         ensure_ascii=False))
        return 1
    proc = subprocess.run(["node", str(TEST)], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    for line in proc.stdout.splitlines():
        if line.startswith("CASE "):
            rest = line[len("CASE "):].strip()
            if " " not in rest:
                continue
            name, status = rest.rsplit(" ", 1)
            group = "AC01" if "AC01" in name else "AC02" if "AC02" in name else "AC03"
            groups[group][name] = {"status": status, "detail": "node certificates-contract.test.mjs"}
    if proc.returncode != 0:
        errors.append((proc.stdout + proc.stderr)[-300:])
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and total == 4 and passed == 4 and not errors
    print(json.dumps({"task": "X04", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"X04 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
