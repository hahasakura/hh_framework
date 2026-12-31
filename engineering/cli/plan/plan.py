#!/usr/bin/env python3
"""K08 部署计划 CLI：target_uid, namespace, desired, observed -> diff, digest。

两种模式：
- offline：只读取本地 desired/observed JSON，不启动子进程、不触网，报告显式列出未核对项。
- readonly：通过 engineering.k8s.planner.observer 仅执行 kubectl get 采集只读观测，不执行任何写入。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.k8s.planner import core, observer  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hh-cli plan", description="HH 部署计划与目标校验（离线/只读对照）")
    parser.add_argument("--mode", choices=["offline", "readonly"], required=True)
    parser.add_argument("--desired", required=True, help="desired JSON 文件")
    parser.add_argument("--observed", help="offline 模式必填：observed JSON 文件")
    parser.add_argument("--target-uid", required=True, help="显式目标集群指纹")
    parser.add_argument("--namespace", required=True, help="显式目标空间")
    parser.add_argument("--policy", help="可选策略文件")
    parser.add_argument("--handoff", default=__import__("os").environ.get("HH_K8S_HANDOFF"))
    parser.add_argument("--kubectl", default=__import__("os").environ.get("HH_KUBECTL"))
    return parser


def _reject(code: str, mode: str, errors: list) -> tuple[int, dict]:
    return 3, {"schemaVersion": core.SCHEMA_VERSION, "task": core.TASK, "ok": False, "mode": mode,
               "code": code, "errors": errors, "digest": None, "writeOperations": 0}


def run(args) -> tuple[int, dict]:
    policy = core.load_policy(args.policy)
    try:
        desired = json.loads(Path(args.desired).read_text(encoding="utf-8"))
    except Exception:
        return _reject("INVALID_INPUT", args.mode, [{"code": "INVALID_INPUT", "location": "desired"}])
    if args.mode == "offline":
        if not args.observed:
            return _reject("INVALID_INPUT", args.mode, [{"code": "MISSING_OBSERVED", "location": "--observed"}])
        try:
            observed = json.loads(Path(args.observed).read_text(encoding="utf-8"))
        except Exception:
            return _reject("INVALID_INPUT", args.mode, [{"code": "INVALID_INPUT", "location": "observed"}])
    else:
        observed = observer.collect_observed(handoff=args.handoff, namespace=args.namespace,
                                             kubectl=args.kubectl)
    plan = core.build_plan(desired, observed, args.target_uid, args.namespace, policy=policy, mode=args.mode)
    return 0, plan


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code, payload = run(args)
    except core.PlanRejected as exc:
        code, payload = _reject(exc.code, args.mode, exc.errors)
    except observer.ObserverError as exc:
        code, payload = _reject(exc.code, args.mode, [{"code": exc.code, "location": "observed"}])
    except Exception as exc:  # noqa: BLE001
        payload = {"schemaVersion": core.SCHEMA_VERSION, "task": core.TASK, "ok": False, "mode": args.mode,
                   "code": "INTERNAL_ERROR", "message": type(exc).__name__, "errors": [],
                   "digest": None, "writeOperations": 0}
        code = 1
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
