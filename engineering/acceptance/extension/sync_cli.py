#!/usr/bin/env python3
"""R06 样例扩展同步命令行：install / withdraw / check，输出 JSON 与稳定退出码。

退出码：0 成功；3 被规则拦截（清单/迁移/样式等缺陷）；2 参数非法。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "extension.py"


def _load_engine():
    spec = importlib.util.spec_from_file_location("hh_r06_extension_engine", ENGINE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="r06-sync", description="R06 样例扩展清单同步")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--fixture-root", required=True)
    parser.add_argument("--action", required=True, choices=["install", "withdraw", "check"])
    args = parser.parse_args(argv)
    engine = _load_engine()
    workspace = Path(args.workspace).resolve()
    fixture_root = Path(args.fixture_root).resolve()
    if args.action == "install":
        if not workspace.is_dir():
            print(json.dumps({"ok": False, "exit_code": 2, "rules": [{"code": "WORKSPACE_MISSING",
                                                                     "path": str(workspace), "message": "工作区不存在"}]},
                             ensure_ascii=False))
            return 2
        payload = engine.install(workspace, fixture_root)
    elif args.action == "withdraw":
        payload = engine.withdraw(workspace)
    else:
        payload = engine.check_only(fixture_root)
    print(json.dumps(payload, ensure_ascii=False))
    return int(payload.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
