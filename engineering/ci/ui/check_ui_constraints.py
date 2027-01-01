#!/usr/bin/env python3
"""U09 UI 约束 CI 接口：调用受保护 rules.ts 规则，只读扫描并输出 JSON 违规清单。

用法：python engineering/ci/ui/check_ui_constraints.py [--root <仓库根>] [--changes <changes.json>]
退出码：0 全部通过；1 存在违规；2 规则或输入无法读取。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "engineering" / "governance" / "ui" / "cli.ts"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="U09 UI 样式与组件约束检查")
    parser.add_argument("--root", default=str(ROOT), help="仓库根目录")
    parser.add_argument("--changes", default=None, help="变更清单 JSON（数组或 {changes: []}）")
    args = parser.parse_args(argv)
    command = ["node", str(CLI), "--root", args.root]
    if args.changes:
        command += ["--changes", args.changes]
    try:
        proc = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"task": "U09", "ok": False, "error": f"runner unavailable: {exc}",
                          "violations": []}, ensure_ascii=False))
        return 2
    output = proc.stdout.strip()
    if output:
        try:
            parsed = json.loads(output)
            print(json.dumps(parsed, ensure_ascii=False, indent=2))
        except json.JSONDecodeError:
            print(output)
    elif proc.stderr:
        print(proc.stderr.strip(), file=sys.stderr)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
