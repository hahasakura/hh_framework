"""HH offline workspace CLI: init-app, compose, check. No cluster, network or IAM writes."""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COMMANDS = {
    "init-app": "engineering.cli.workspace.init_app",
    "compose": "engineering.cli.workspace.compose",
    "check": "engineering.cli.workspace.check",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hh-cli", description="HH offline workspace commands")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-app", help="render an independent offline workspace/app")
    init.add_argument("--root", default=".")
    init.add_argument("--app-id", required=True)
    init.add_argument("--module-id")
    init.add_argument("--delivery", choices=["ui", "api"], default="ui")
    for name, help_text in (("compose", "render stable resource/source manifests and workspace lock"),
                            ("check", "read-only provenance and consistency check")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--root", default=".")
        cmd.add_argument("--workspace", default="workspace.yaml")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    module = importlib.import_module(COMMANDS[args.command])
    try:
        code, payload = module.run(args)
    except Exception as exc:  # noqa: BLE001
        from engineering.cli.workspace import common
        if isinstance(exc, common.CliError):
            payload = {"command": args.command, "ok": False, "code": exc.code,
                       "message": exc.message, "errors": exc.details}
            code = exc.exit_code
        else:
            payload = {"command": args.command, "ok": False, "code": "INTERNAL_ERROR",
                       "message": str(exc), "errors": []}
            code = 1
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())