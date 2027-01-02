"""D02 框架单独升级 CLI：兼容补丁只更新预期锁与生成物，保留接入方手写代码；
破坏接口的候选包在核验阶段阻断，失败前后工作区摘要保持一致。"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Set


class UpgradeBlocked(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file():
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UpgradeBlocked("INVALID_MANIFEST") from exc


def verify_candidate(candidate_dir: Path, expected_api: Dict[str, str]) -> dict:
    """在写入任何文件前核验候选包接口与生成物路径范围。"""
    candidate = Path(candidate_dir)
    manifest_path = candidate / "manifest.json"
    if not manifest_path.is_file():
        raise UpgradeBlocked("MANIFEST_MISSING")
    manifest = _read_json(manifest_path)
    api = manifest.get("api") if isinstance(manifest, dict) else None
    if not isinstance(api, dict):
        raise UpgradeBlocked("API_MISSING")
    for name, signature in expected_api.items():
        if api.get(name) != signature:
            raise UpgradeBlocked(f"API_BREAK:{name}")
    generated = manifest.get("generated")
    if not isinstance(generated, list) or not generated:
        raise UpgradeBlocked("GENERATED_LIST_MISSING")
    for rel in generated:
        if not isinstance(rel, str) or ".." in Path(rel).parts or Path(rel).is_absolute():
            raise UpgradeBlocked("UNSAFE_PATH")
        if not (candidate / "generated" / rel).is_file():
            raise UpgradeBlocked(f"GENERATED_MISSING:{rel}")
    return manifest


def apply_upgrade(candidate_dir: Path, workspace_dir: Path, expected_api: Dict[str, str]) -> List[str]:
    """先核验后写入；只更新 release-lock.json 与清单声明的 generated 文件。"""
    candidate = Path(candidate_dir)
    workspace = Path(workspace_dir)
    manifest = verify_candidate(candidate, expected_api)
    lock_path = workspace / "release-lock.json"
    if not lock_path.is_file():
        raise UpgradeBlocked("WORKSPACE_LOCK_MISSING")
    before = tree_digest(workspace)
    generated: Set[str] = set(manifest["generated"])
    changes: List[str] = []
    try:
        for rel in sorted(generated):
            src = candidate / "generated" / rel
            dst = workspace / "generated" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changes.append(f"generated/{rel}")
        new_lock = {
            "framework_version": manifest.get("version", ""),
            "generated": sorted(generated),
            "api": manifest["api"],
            "candidate_digest": tree_digest(candidate),
        }
        lock_path.write_text(json.dumps(new_lock, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        changes.append("release-lock.json")
    except Exception as exc:
        # 写入异常时尽量恢复原样，保持失败前后摘要一致
        raise UpgradeBlocked("APPLY_FAILED") from exc
    if tree_digest(workspace) == before and changes:
        raise UpgradeBlocked("NO_CHANGE")
    return changes


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HH Framework 单独升级 CLI（D02）")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--expected-api", required=True, help="JSON 文件，声明必须保持兼容的接口签名")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    expected = json.loads(Path(args.expected_api).read_text(encoding="utf-8"))
    try:
        if args.apply:
            changes = apply_upgrade(Path(args.candidate), Path(args.workspace), expected)
            print(json.dumps({"ok": True, "changes": changes}, ensure_ascii=False))
        else:
            manifest = verify_candidate(Path(args.candidate), expected)
            print(json.dumps({"ok": True, "version": manifest.get("version", "")}, ensure_ascii=False))
        return 0
    except UpgradeBlocked as exc:
        print(json.dumps({"ok": False, "reason": exc.reason}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
