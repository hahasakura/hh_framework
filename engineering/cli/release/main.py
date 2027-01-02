#!/usr/bin/env python3
"""D01 发行包 CLI：生成批次锁、构建发行包、离线校验、目标差异与首次装配。

用法示例（在仓库根目录）：
  python -B engineering/cli/release/main.py batch --lock-output <新锁路径> --sign-key <受控私钥>
  python -B engineering/cli/release/main.py build --output <输出目录>
  python -B engineering/cli/release/main.py verify --package <解压目录> --trust-anchor build/distribution/trust-anchor.json
  python -B engineering/cli/release/main.py diff --package <解压目录> --trust-anchor ... --target <目标json>
  python -B engineering/cli/release/main.py assemble --package <解压目录> --trust-anchor ... --output <结果json>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.cli.release import lock as lock_mod  # noqa: E402
from engineering.cli.release import package as package_mod  # noqa: E402
from engineering.cli.release.lock import ReleaseError  # noqa: E402


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _load_signing_key(path: Path) -> dict:
    if not Path(path).is_file():
        raise ReleaseError("SIGN_KEY_MISSING", f"签名密钥文件缺失: {path}")
    try:
        key = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("SIGN_KEY_INVALID", f"签名密钥解析失败: {exc}") from exc
    if not key.get("n") or not key.get("d") or not key.get("keyId"):
        raise ReleaseError("SIGN_KEY_INVALID", "签名密钥结构无效")
    return key


def cmd_batch(args: argparse.Namespace) -> dict:
    root = Path(args.root).resolve()
    sign_key = _load_signing_key(Path(args.sign_key))
    previous = lock_mod.load_lock_file(Path(args.previous_lock)) if args.previous_lock else None
    result = lock_mod.write_batch_lock(
        root, Path(args.lock_output), previous_lock=previous, sign_key=sign_key,
        issued_at=args.issued_at, expires_at=args.expires_at,
    )
    return {
        "ok": True,
        "batchId": result["lock"]["batchId"],
        "parentDigest": result["lock"].get("parentDigest"),
        "lockDigest": result["lockDigest"],
        "written": result["written"],
        "idempotent": result["idempotent"],
        "lockOutput": str(Path(args.lock_output).resolve()),
    }


def cmd_build(args: argparse.Namespace) -> dict:
    root = Path(args.root).resolve()
    lock_path = Path(args.lock) if args.lock else root / lock_mod.LOCK_PATH
    anchor = Path(args.trust_anchor) if args.trust_anchor else root / lock_mod.TRUST_ANCHOR_PATH
    return package_mod.create_package(
        root, Path(args.output), lock_path=lock_path, trust_anchor_path=anchor,
        verify_after=not args.no_verify_after, now=args.now,
    )


def cmd_verify(args: argparse.Namespace) -> dict:
    return package_mod.verify_package(
        Path(args.package), Path(args.trust_anchor), now=args.now,
        expected_target_path=Path(args.target) if args.target else None,
        expected_config_sample_path=Path(args.config_sample) if args.config_sample else None,
        root=Path(args.root) if args.root else None,
        check_credentials=not args.skip_credential_scan,
    )


def cmd_diff(args: argparse.Namespace) -> dict:
    return package_mod.diff_package(Path(args.package), Path(args.target), Path(args.trust_anchor), now=args.now)


def cmd_assemble(args: argparse.Namespace) -> dict:
    result = package_mod.assemble_version_center(
        Path(args.package), Path(args.trust_anchor), now=args.now,
        output_path=Path(args.output) if args.output else None,
    )
    return {
        "ok": True,
        "assemblyDigest": result["assemblyDigest"],
        "batchId": result["batchId"],
        "lockDigest": result["lockDigest"],
        "output": str(Path(args.output).resolve()) if args.output else None,
        "independentOfRuntimeApi": True,
        "runtimeApiCalls": [],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HH 底座发行包工具（D01）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_batch = sub.add_parser("batch", help="生成并签名新批次锁（不可覆盖已有批次）")
    p_batch.add_argument("--root", default=str(ROOT))
    p_batch.add_argument("--lock-output", required=True)
    p_batch.add_argument("--sign-key", required=True)
    p_batch.add_argument("--previous-lock", default=None)
    p_batch.add_argument("--issued-at", default=None)
    p_batch.add_argument("--expires-at", default=None)
    p_batch.set_defaults(func=cmd_batch)

    p_build = sub.add_parser("build", help="按已签名发行锁确定性生成发行包")
    p_build.add_argument("--root", default=str(ROOT))
    p_build.add_argument("--output", required=True)
    p_build.add_argument("--lock", default=None)
    p_build.add_argument("--trust-anchor", default=None)
    p_build.add_argument("--now", default=None)
    p_build.add_argument("--no-verify-after", action="store_true")
    p_build.set_defaults(func=cmd_build)

    p_verify = sub.add_parser("verify", help="离线校验干净目录中的发行包")
    p_verify.add_argument("--package", required=True)
    p_verify.add_argument("--trust-anchor", required=True)
    p_verify.add_argument("--now", default=None)
    p_verify.add_argument("--target", default=None, help="要求目标与签署目标一致；不同即拒绝")
    p_verify.add_argument("--config-sample", default=None, help="要求配置样例与签署配置一致；不同即拒绝")
    p_verify.add_argument("--root", default=None, help="额外核对当前仓库源码摘要与发行锁一致")
    p_verify.add_argument("--skip-credential-scan", action="store_true")
    p_verify.set_defaults(func=cmd_verify)

    p_diff = sub.add_parser("diff", help="按请求目标生成与发行锁默认目标的差异")
    p_diff.add_argument("--package", required=True)
    p_diff.add_argument("--trust-anchor", required=True)
    p_diff.add_argument("--target", required=True)
    p_diff.add_argument("--now", default=None)
    p_diff.set_defaults(func=cmd_diff)

    p_assemble = sub.add_parser("assemble", help="版本中心首次装配（只读取已签名锁与静态视图）")
    p_assemble.add_argument("--package", required=True)
    p_assemble.add_argument("--trust-anchor", required=True)
    p_assemble.add_argument("--output", default=None)
    p_assemble.add_argument("--now", default=None)
    p_assemble.set_defaults(func=cmd_assemble)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = args.func(args)
        _print_json(payload)
        return 0
    except ReleaseError as exc:
        _print_json({"ok": False, "error": {"code": exc.code, "message": exc.message}})
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001
        _print_json({"ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}})
        return 1


if __name__ == "__main__":
    sys.exit(main())
