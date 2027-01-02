#!/usr/bin/env python3
"""D03 观测与故障定位 CLI：校验信令、跨实例诊断、告警时间线与发行计划判定。"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENGINE_PATH = Path(__file__).resolve().with_name("engine.py")
_SPEC = importlib.util.spec_from_file_location("hh_d03_observability_engine", _ENGINE_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("无法加载 D03 观测引擎")
engine = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = engine
_SPEC.loader.exec_module(engine)
ObservabilityError = engine.ObservabilityError

VERDICT_EXIT = {"PASS": 0, "FAIL": 1, "UNKNOWN": 3}


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_validate(args: argparse.Namespace) -> int:
    signals = engine.load_signals(Path(args.signals) if args.signals else None)
    _print({"ok": True, "kind": signals["kind"], "task": signals["task"], "version": signals["observabilityArtifact"]["version"]})
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    events = json.loads(Path(args.events).read_text(encoding="utf-8"))
    result = engine.correlate_request(events, args.request_id, args.service_version)
    _print(result)
    return 0 if result["diagnosis"].get("found") else 4


def cmd_alerts(args: argparse.Namespace) -> int:
    events = json.loads(Path(args.events).read_text(encoding="utf-8"))
    result = engine.build_alert_timeline(engine.load_signals(), events)
    _print(result)
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    context = engine.load_locked_plan(trust_anchor_path=args.trust_anchor, now=args.now)
    observations = json.loads(Path(args.observations).read_text(encoding="utf-8"))
    result = engine.evaluate_collection(context, observations, now=args.now)
    _print(result)
    return VERDICT_EXIT.get(result["verdict"], 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HH 观测与故障定位工具（D03）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate-signals", help="校验观测信令契约")
    p_validate.add_argument("--signals", default=None)
    p_validate.set_defaults(func=cmd_validate)

    p_diag = sub.add_parser("diagnose", help="按 request_id 与服务版本做跨实例诊断")
    p_diag.add_argument("--events", required=True)
    p_diag.add_argument("--request-id", required=True)
    p_diag.add_argument("--service-version", default=None)
    p_diag.set_defaults(func=cmd_diagnose)

    p_alert = sub.add_parser("alerts", help="生成脱敏告警时间线与恢复通知")
    p_alert.add_argument("--events", required=True)
    p_alert.set_defaults(func=cmd_alerts)

    p_eval = sub.add_parser("evaluate", help="按已签署发行锁的验证计划判定观测证据")
    p_eval.add_argument("--observations", required=True)
    p_eval.add_argument("--now", required=True)
    p_eval.add_argument("--trust-anchor", default=None)
    p_eval.set_defaults(func=cmd_evaluate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ObservabilityError as exc:
        _print({"ok": False, "error": {"code": exc.code, "message": exc.message}})
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001
        _print({"ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}})
        return 1


if __name__ == "__main__":
    sys.exit(main())
