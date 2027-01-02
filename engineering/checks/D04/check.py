#!/usr/bin/env python3
"""D04 检查器：验证隔离备份/恢复、一致性清单、RPO/RTO、损坏与占用阻断。"""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "engineering" / "k8s" / "recovery" / "restore.py"


def _load():
    spec = importlib.util.spec_from_file_location("d04_restore", MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_source(root: Path, version_suffix: str) -> Path:
    src = root / f"source-{version_suffix}"
    (src / "attachments").mkdir(parents=True)
    pw = hashlib.sha256(b"pass-alice").hexdigest()
    (src / "accounts.json").write_text(json.dumps([
        {"id": "u1", "username": "alice", "password_sha256": pw},
        {"id": "u2", "username": "bob", "password_sha256": hashlib.sha256(b"pass-bob").hexdigest()},
    ], ensure_ascii=False), encoding="utf-8")
    (src / "audit_events.json").write_text(json.dumps([
        {"id": "e1", "actor": "u1", "action": "login", "version": version_suffix},
        {"id": "e2", "actor": "u2", "action": "file.read", "version": version_suffix},
    ], ensure_ascii=False), encoding="utf-8")
    (src / "permissions.json").write_text(json.dumps({
        "u1": ["audit.read", "attachments.read"],
        "u2": ["attachments.read"],
    }, ensure_ascii=False), encoding="utf-8")
    (src / "attachments" / "a1.txt").write_text(f"attachment-content-{version_suffix}", encoding="utf-8")
    return src


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    try:
        mod = _load()
        with tempfile.TemporaryDirectory(prefix="d04-") as td:
            base = Path(td)
            results = {}
            for suffix, label in (("old", "旧版"), ("new", "新版")):
                src = _make_source(base, suffix)
                src_before = mod.tree_digest(src)
                backup = base / f"backup-{suffix}"
                manifest = mod.create_backup(src, backup, f"0.9.{'0' if suffix == 'old' else '1'}",
                                             "2027-01-02T00:00:00Z" if suffix == "old" else "2027-01-02T01:00:00Z")
                target = base / f"restore-{suffix}"
                report = mod.restore(backup, target, src, unverified_targets=["staging-unverified"])
                # 恢复后账号登录、审计事件、附件摘要与权限均可用
                session = mod.login(target, "alice", "pass-alice")
                events = json.loads((target / "audit_events.json").read_text(encoding="utf-8"))
                att = target / "attachments" / "a1.txt"
                att_digest = hashlib.sha256(att.read_bytes()).hexdigest()
                ok = (session is not None and "audit.read" in session["permissions"]
                      and len(events) == 2 and att_digest == manifest["files"]["attachments/a1.txt"]
                      and report["accounts"] == 2 and report["audit_events"] == 2
                      and report["attachments_verified"] == 1 and report["duration_ms"] >= 0
                      and report["data_timestamp"].startswith("2027-01-02T0")
                      and report["source_unchanged"] is True
                      and mod.tree_digest(src) == src_before
                      and (target / "restore-report.json").is_file()
                      and report["unverified_targets"] == [{"target": "staging-unverified", "status": "UNVERIFIED"}])
                results[label] = ok
            # 通过真实 CLI 验证新版恢复入口
            src_new = _make_source(base, "cli")
            backup_cli = base / "backup-cli"
            mod.create_backup(src_new, backup_cli, "0.9.1", "2027-01-02T02:00:00Z")
            target_cli = base / "restore-cli"
            report_cli = base / "report-cli.json"
            proc = subprocess.run([sys.executable, str(MODULE), "--backup", str(backup_cli),
                                   "--target", str(target_cli), "--source", str(src_new),
                                   "--report", str(report_cli), "--unverified-target", "prod-not-run"],
                                  capture_output=True, text=True, timeout=30)
            cli_ok = proc.returncode == 0 and report_cli.is_file() and json.loads(
                report_cli.read_text(encoding="utf-8"))["unverified_targets"][0]["status"] == "UNVERIFIED"
            ac01 = all(results.values()) and cli_ok
            groups["AC01"]["TEST-084-AC01 restore-duration-data-timestamp-login-audit-attachment-source-unchanged"] = {
                "status": "passed" if ac01 else "failed", "detail": f"old/new/cli={results}/ {cli_ok}"}
            # AC02: 损坏副本阻断、已占用目标阻断、不覆盖源库；未演练目标标为 UNVERIFIED 已在 AC01 断言
            corrupt_src = _make_source(base, "corrupt")
            corrupt_src_before = mod.tree_digest(corrupt_src)
            corrupt_backup = base / "backup-corrupt"
            mod.create_backup(corrupt_src, corrupt_backup, "0.9.1", "2027-01-02T01:00:00Z")
            (corrupt_backup / "attachments" / "a1.txt").write_text("tampered", encoding="utf-8")
            corrupt_target = base / "restore-corrupt"
            corrupt_blocked = None
            try:
                mod.restore(corrupt_backup, corrupt_target, corrupt_src)
            except mod.RecoveryBlocked as exc:
                corrupt_blocked = exc.reason
            corrupt_ok = bool(corrupt_blocked and corrupt_blocked.startswith("BACKUP_CORRUPT")
                              and not corrupt_target.exists())
            # 已占用目标
            occ_src = _make_source(base, "occ")
            occ_src_before = mod.tree_digest(occ_src)
            occ_backup = base / "backup-occ"
            mod.create_backup(occ_src, occ_backup, "0.9.1", "2027-01-02T01:00:00Z")
            occ_target = base / "restore-occupied"
            occ_target.mkdir()
            (occ_target / "keep.txt").write_text("do-not-overwrite", encoding="utf-8")
            occ_before = mod.tree_digest(occ_target)
            occ_blocked = None
            try:
                mod.restore(occ_backup, occ_target, occ_src)
            except mod.RecoveryBlocked as exc:
                occ_blocked = exc.reason
            occ_ok = occ_blocked == "TARGET_OCCUPIED" and mod.tree_digest(occ_target) == occ_before \
                and (occ_target / "keep.txt").read_text(encoding="utf-8") == "do-not-overwrite"
            src_unchanged = mod.tree_digest(corrupt_src) == corrupt_src_before and mod.tree_digest(occ_src) == occ_src_before
            ac02 = corrupt_ok and occ_ok and src_unchanged
            groups["AC02"]["TEST-084-AC02 corrupt-backup-and-occupied-target-blocked-source-preserved-unverified-label"] = {
                "status": "passed" if ac02 else "failed",
                "detail": f"corrupt={corrupt_blocked} occupied={occ_blocked} src_ok={src_unchanged}"}
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        for g in groups.values():
            if not g:
                g["error"] = {"status": "failed", "detail": str(exc)}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 2 and passed == total and not errors
    print(json.dumps({"task": "D04", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"D04 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
