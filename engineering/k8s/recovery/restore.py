#!/usr/bin/env python3
"""D04 备份与独立恢复入口：隔离备份和目标、一致性清单、RPO/RTO。

仅使用本地目录夹具与合成样本（旧版/新版/失配摘要/隔离恢复点），
不连接真实集群或真实用户数据。恢复前先核验备份摘要与目标占用，
失败时不改写目标与源环境；未演练目标在报告中明确标为 UNVERIFIED。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


class RecoveryBlocked(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_digest(root: Path) -> str:
    root = Path(root)
    h = hashlib.sha256()
    if not root.exists():
        return "MISSING"
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8") + b"\0")
        if p.is_file():
            h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def create_backup(source_dir: Path, backup_dir: Path, version: str, data_timestamp: str) -> dict:
    """从源环境读取合成数据生成只读备份副本，不修改源目录。"""
    source = Path(source_dir)
    backup = Path(backup_dir)
    if backup.exists() and any(backup.iterdir()):
        raise RecoveryBlocked("BACKUP_TARGET_OCCUPIED")
    backup.mkdir(parents=True, exist_ok=True)
    required = ["accounts.json", "audit_events.json", "permissions.json", "attachments"]
    files: Dict[str, str] = {}
    for name in required:
        src = source / name
        if name == "attachments":
            if not src.is_dir():
                raise RecoveryBlocked("SOURCE_INCOMPLETE")
            dst = backup / name
            dst.mkdir(parents=True, exist_ok=True)
            for p in sorted(src.rglob("*")):
                if p.is_file():
                    rel = "attachments/" + p.relative_to(src).as_posix()
                    target = backup / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(p, target)
                    files[rel] = _sha256_file(target)
        else:
            if not src.is_file():
                raise RecoveryBlocked("SOURCE_INCOMPLETE")
            shutil.copyfile(src, backup / name)
            files[name] = _sha256_file(backup / name)
    manifest = {
        "format": 1,
        "version": version,
        "data_timestamp": data_timestamp,
        "files": files,
        "accounts_count": len(json.loads((source / "accounts.json").read_text(encoding="utf-8"))),
        "audit_events_count": len(json.loads((source / "audit_events.json").read_text(encoding="utf-8"))),
    }
    _write_json(backup / "manifest.json", manifest)
    return manifest


def verify_backup(backup_dir: Path) -> dict:
    """恢复前校验备份一致性清单与全部文件摘要，损坏即阻断。"""
    backup = Path(backup_dir)
    manifest_path = backup / "manifest.json"
    if not manifest_path.is_file():
        raise RecoveryBlocked("BACKUP_MANIFEST_MISSING")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RecoveryBlocked("BACKUP_MANIFEST_INVALID") from exc
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise RecoveryBlocked("BACKUP_MANIFEST_INVALID")
    for rel, digest in files.items():
        if ".." in Path(rel).parts or Path(rel).is_absolute():
            raise RecoveryBlocked("BACKUP_PATH_UNSAFE")
        p = backup / rel
        if not p.is_file() or _sha256_file(p) != digest:
            raise RecoveryBlocked(f"BACKUP_CORRUPT:{rel}")
    return manifest


def login(target_dir: Path, username: str, password: str) -> Optional[dict]:
    """恢复后核对账号可登录并返回该账号权限。"""
    target = Path(target_dir)
    accounts = json.loads((target / "accounts.json").read_text(encoding="utf-8"))
    permissions = json.loads((target / "permissions.json").read_text(encoding="utf-8"))
    for acc in accounts:
        if acc.get("username") == username:
            digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
            if acc.get("password_sha256") == digest:
                return {"user_id": acc["id"], "permissions": permissions.get(acc["id"], [])}
    return None


def restore(backup_dir: Path, target_dir: Path, source_dir: Optional[Path] = None,
            unverified_targets: Optional[List[str]] = None) -> dict:
    """恢复到隔离目标：先核验目标与备份，失败前后源环境与目标保持不变。"""
    target = Path(target_dir)
    if target.exists() and any(target.iterdir()):
        raise RecoveryBlocked("TARGET_OCCUPIED")
    manifest = verify_backup(backup_dir)
    source = Path(source_dir) if source_dir else None
    source_before = tree_digest(source) if source is not None else None
    started_wall = datetime.now(timezone.utc)
    started = time.perf_counter()
    # 先写入隔离临时目录并复核，成功后再落到目标，避免半恢复状态
    staging = target.parent / (target.name + ".restoring")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=False)
    try:
        for rel, digest in manifest["files"].items():
            src = Path(backup_dir) / rel
            dst = staging / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            if _sha256_file(dst) != digest:
                raise RecoveryBlocked(f"RESTORE_DIGEST_MISMATCH:{rel}")
        # 复核恢复后的记录数、历史、附件摘要与权限可读
        accounts = json.loads((staging / "accounts.json").read_text(encoding="utf-8"))
        events = json.loads((staging / "audit_events.json").read_text(encoding="utf-8"))
        permissions = json.loads((staging / "permissions.json").read_text(encoding="utf-8"))
        if len(accounts) != manifest["accounts_count"] or len(events) != manifest["audit_events_count"]:
            raise RecoveryBlocked("RESTORE_COUNT_MISMATCH")
        for acc in accounts:
            if acc["id"] not in permissions:
                raise RecoveryBlocked("RESTORE_PERMISSION_MISSING")
        if target.exists():
            target.rmdir()
        staging.rename(target)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    finished = time.perf_counter()
    finished_wall = datetime.now(timezone.utc)
    if source is not None and tree_digest(source) != source_before:
        raise RecoveryBlocked("SOURCE_MUTATED")
    duration_ms = round((finished - started) * 1000.0, 3)
    backup_ts = manifest["data_timestamp"]
    try:
        backup_dt = datetime.fromisoformat(backup_ts.replace("Z", "+00:00"))
        rpo_seconds = max(0.0, round((started_wall - backup_dt).total_seconds(), 3))
    except Exception:
        rpo_seconds = -1.0
    report = {
        "task": "D04",
        "backup_version": manifest.get("version"),
        "target": str(target_dir),
        "started_at": started_wall.isoformat().replace("+00:00", "Z"),
        "finished_at": finished_wall.isoformat().replace("+00:00", "Z"),
        "duration_ms": duration_ms,
        "rto_ms": duration_ms,
        "data_timestamp": backup_ts,
        "rpo_seconds": rpo_seconds,
        "accounts": len(accounts),
        "audit_events": len(events),
        "attachments_verified": sum(1 for k in manifest["files"] if k.startswith("attachments/")),
        "source_unchanged": True if source is not None else None,
        "unverified_targets": [{"target": t, "status": "UNVERIFIED"} for t in (unverified_targets or [])],
    }
    _write_json(target / "restore-report.json", report)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="HH Framework 备份与独立恢复（D04）")
    parser.add_argument("--backup", required=True, help="备份目录")
    parser.add_argument("--target", required=True, help="隔离恢复目标目录（须为空或不存在）")
    parser.add_argument("--source", default=None, help="源环境目录，用于核验恢复前后摘要不变")
    parser.add_argument("--unverified-target", action="append", default=[], help="未演练目标，报告标为 UNVERIFIED")
    parser.add_argument("--report", default=None, help="额外写出恢复报告 JSON 路径")
    args = parser.parse_args(argv)
    try:
        report = restore(Path(args.backup), Path(args.target),
                         Path(args.source) if args.source else None, args.unverified_target)
        if args.report:
            _write_json(Path(args.report), report)
        print(json.dumps({"ok": True, "report": report}, ensure_ascii=False))
        return 0
    except RecoveryBlocked as exc:
        print(json.dumps({"ok": False, "reason": exc.reason}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
