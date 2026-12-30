"""Shared offline helpers for hh CLI workspace commands."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

FRAMEWORK_ROOT = Path(__file__).resolve().parents[3]
if str(FRAMEWORK_ROOT / "engineering/schemas") not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_ROOT / "engineering/schemas"))
import validator as v  # noqa: E402


class CliError(Exception):
    def __init__(self, code: str, message: str, details=None, exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []
        self.exit_code = exit_code


def canonical_json(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf8")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def parse_text(text: str):
    import yaml
    return yaml.safe_load(text)


def resolve_root(root_arg: str) -> Path:
    root = Path(root_arg or ".").resolve()
    if not root.is_dir():
        raise CliError("ROOT_MISSING", f"工作区根目录不存在：{root}", exit_code=2)
    return root


def resolve_workspace_file(root: Path, workspace_arg: str) -> tuple[Path, str]:
    candidate = (root / workspace_arg).resolve() if not Path(workspace_arg).is_absolute() else Path(workspace_arg).resolve()
    if candidate != root and root not in candidate.parents:
        raise CliError("PATH_ESCAPE", "workspace 文件越出工作区根目录", exit_code=2)
    if not candidate.is_file():
        raise CliError("WORKSPACE_MISSING", f"缺少工作区清单：{workspace_arg}", exit_code=2)
    rel = candidate.relative_to(root).as_posix()
    if rel == ".":
        raise CliError("WORKSPACE_INVALID", "workspace 路径非法", exit_code=2)
    return candidate, rel


def path_allowed(rel: str, allowed: list[str]) -> bool:
    if rel in allowed:
        return True
    return v.within(rel, [a for a in allowed if a not in (rel,) and not a.endswith(".json")])


def plan_file_changes(root: Path, outputs: dict[str, bytes], allowed: list[str]) -> dict:
    """Compare desired outputs to disk in staging; detect handwritten/generated conflicts without writes."""
    pending = []
    unchanged = []
    for rel in sorted(outputs):
        if not v.check_rel_path(rel, rel, []):
            raise CliError("PATH_INVALID", f"输出路径非法：{rel}", exit_code=2)
        if not path_allowed(rel, allowed):
            raise CliError("WRITE_PATH_NOT_ALLOWED", f"输出路径不在 allowedWritePaths 内：{rel}", exit_code=2)
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise CliError("PATH_ESCAPE", f"输出路径越界：{rel}", exit_code=2)
        if target.exists():
            if not target.is_file():
                raise CliError("FILE_CONFLICT", f"目标不是普通文件：{rel}", exit_code=3)
            if target.read_bytes() != outputs[rel]:
                raise CliError("FILE_CONFLICT", f"已有手写或不同内容文件冲突，中止且不覆盖：{rel}", exit_code=3)
            unchanged.append(rel)
        else:
            pending.append(rel)
    return {"pending": pending, "unchanged": unchanged}


def apply_file_changes(root: Path, outputs: dict[str, bytes], planned: dict) -> None:
    for rel in planned["pending"]:
        target = (root / rel).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".hh-cli-", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(outputs[rel])
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)


def validate_or_raise(result: dict, label: str) -> None:
    if result.get("errors"):
        raise CliError("VALIDATION_FAILED", f"{label} 校验失败", result["errors"][:20], exit_code=2)


def load_manifest(root: Path, rel: str):
    path = (root / rel).resolve()
    if path != root and root not in path.parents:
        raise CliError("OUT_OF_BOUNDS_REFERENCE", f"清单路径越界：{rel}", exit_code=2)
    if not path.is_file():
        raise CliError("MISSING_RESOURCE", f"清单不存在：{rel}", exit_code=2)
    try:
        return v.load_structured(path)
    except Exception as exc:  # noqa: BLE001
        raise CliError("MANIFEST_PARSE_ERROR", f"清单解析失败：{rel}: {exc}", exit_code=2) from exc