"""D01 发行包：确定性打包、干净目录离线校验、目标差异与首次装配。

所有校验基于真实文件摘要、包外信任锚和签名，不访问网络，不调用版本中心
自身运行时接口，也不写入伪造证据。
"""
from __future__ import annotations

import copy
import gzip
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import lock as lock_mod
from .lock import (
    CONFIG_SAMPLE_PATH, DEFAULT_TARGET_NAME, LOCK_PATH, ReleaseError, TRUST_ANCHOR_PATH,
    _derived_contents, _safe_rel_path, _tree_digest, canonical_bytes, load_trust_anchor,
    load_lock_file, lock_digest, parse_config_sample, parse_time, pretty_bytes,
    read_source, sha256_bytes, validate_pre_sign, validate_plan_fields, verify_signature,
)

REQUIRED_PACKAGE_ENTRIES = ("MANIFEST.json", "release-lock.json")
FORBIDDEN_PATH_RE = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|.*\.tmp|.*\.bak|.*\.swp|.*\.orig|.*\.local|local[-_]?config.*|fixture-signing-key\.json|trust-anchor\.json)(?:/|$)",
    re.IGNORECASE,
)
FORBIDDEN_NAMES = {"fixture-signing-key.json", "trust-anchor.json"}
CREDENTIAL_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ASIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
)


def _check_relative_package_path(path: str) -> str:
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        raise ReleaseError("PATH_TRAVERSAL", f"包路径越界: {path!r}")
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise ReleaseError("PATH_TRAVERSAL", f"包路径包含越界片段: {path!r}")
    if not lock_mod.REL_PATH_RE.match(path):
        raise ReleaseError("PATH_TRAVERSAL", f"包路径非法: {path!r}")
    if FORBIDDEN_PATH_RE.search(path) or Path(path).name.lower() in FORBIDDEN_NAMES:
        raise ReleaseError("TEMP_CONFIG_IN_PACKAGE", f"发行包混入临时配置或凭据文件: {path}")
    return path


def _forbidden_package_path(path: str) -> bool:
    return bool(FORBIDDEN_PATH_RE.search(path)) or Path(path).name.lower() in FORBIDDEN_NAMES


def scan_credentials(package_dir: Path) -> list[dict]:
    """扫描包内真实凭据痕迹；返回命中列表（空列表表示通过）。"""
    findings: list[dict] = []
    for path in sorted(p for p in Path(package_dir).rglob("*") if p.is_file()):
        rel = path.relative_to(package_dir).as_posix()
        if _forbidden_package_path(rel):
            findings.append({"path": rel, "reason": "forbidden-sensitive-filename"})
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in CREDENTIAL_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append({"path": rel, "reason": f"secret-pattern:{pattern.pattern[:32]}", "offset": match.start()})
                break
        if rel.endswith("config.sample.yaml"):
            sample = parse_config_sample(text)
            for key, value in sample.items():
                if key in {"password", "secret", "token", "clientSecret", "accessKey", "privateKey"}:
                    findings.append({"path": rel, "reason": f"credential-field:{key}"})
                if isinstance(value, str) and any(word in value.lower() for word in ("password=", "token=", "secret=", "bearer ")):
                    findings.append({"path": rel, "reason": "embedded-credential-value"})
    return findings


def _deterministic_tar_gz(staging_dir: Path, archive_path: Path) -> None:
    files = sorted(p for p in staging_dir.rglob("*") if p.is_file())
    raw_buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw_buffer, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for path in files:
                rel = path.relative_to(staging_dir).as_posix()
                data = path.read_bytes()
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
    archive_path.write_bytes(raw_buffer.getvalue())


def safe_extract_archive(archive_path: Path, dest_dir: Path) -> list[str]:
    """安全解包到全新目录：拒绝绝对路径、.. 越界、链接和特殊文件。"""
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise ReleaseError("PACKAGE_MISSING", f"发行包不存在: {archive_path}")
    dest_dir = Path(dest_dir)
    if dest_dir.exists() and any(dest_dir.iterdir()):
        raise ReleaseError("EXTRACT_DIR_NOT_EMPTY", f"解包目录不是干净目录: {dest_dir}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    extracted: list[str] = []
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            for member in tar.getmembers():
                name = member.name
                if member.isdir():
                    _check_archive_member_path(name, dest_root)
                    continue
                if not member.isfile():
                    raise ReleaseError("PATH_TRAVERSAL", f"压缩包含链接或特殊成员: {name}")
                if member.issym() or member.islnk():
                    raise ReleaseError("PATH_TRAVERSAL", f"压缩包含链接成员: {name}")
                target = _check_archive_member_path(name, dest_root)
                data = tar.extractfile(member)
                if data is None:
                    raise ReleaseError("PACKAGE_INVALID", f"无法读取压缩包成员: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data.read())
                extracted.append(name)
    except tarfile.TarError as exc:
        raise ReleaseError("PACKAGE_INVALID", f"发行包解包失败: {exc}") from exc
    return sorted(extracted)


def _check_archive_member_path(name: str, dest_root: Path) -> Path:
    if not name or name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name):
        raise ReleaseError("PATH_TRAVERSAL", f"压缩包成员路径越界: {name!r}")
    normalized = name.rstrip("/")
    if not normalized:
        raise ReleaseError("PATH_TRAVERSAL", f"压缩包成员路径为空: {name!r}")
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ReleaseError("PATH_TRAVERSAL", f"压缩包成员路径包含越界片段: {name!r}")
    target = (dest_root / normalized).resolve()
    try:
        target.relative_to(dest_root)
    except ValueError as exc:
        raise ReleaseError("PATH_TRAVERSAL", f"压缩包成员越出目标目录: {name!r}") from exc
    return target


def create_package(root: Path, out_dir: Path, *, lock: dict | None = None,
                   lock_path: Path | None = None, overrides: dict[str, bytes] | None = None,
                   trust_anchor_path: Path | None = None, verify_after: bool = True,
                   now: datetime | str | None = None) -> dict:
    """按已签名发行锁确定性生成发行包压缩包和包清单。"""
    root = Path(root).resolve()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if lock is None:
        lock_source = Path(lock_path) if lock_path else root / LOCK_PATH
        lock = load_lock_file(lock_source)
        lock_bytes = pretty_bytes(lock)
        if lock_source.exists() and lock_source.read_bytes() != lock_bytes:
            # 允许外部锁文件非规范排版，但签名与锁内容必须自身一致；打包使用规范字节
            pass
    else:
        lock_bytes = pretty_bytes(lock)
    anchor_path = Path(trust_anchor_path) if trust_anchor_path else root / TRUST_ANCHOR_PATH
    anchor = load_trust_anchor(anchor_path)
    verify_signature(lock, anchor, now=now)
    validate_pre_sign(lock)

    derived = _derived_contents(lock)
    declared = {entry["path"]: entry for entry in lock["package"]["files"]}
    staging = Path(tempfile.mkdtemp(prefix="hh-release-stage-", dir=str(out_dir)))
    try:
        manifest_entries: list[dict] = []
        for path, entry in sorted(declared.items()):
            _check_relative_package_path(path)
            if entry.get("source"):
                data = read_source(root, entry["source"], overrides)
            else:
                derived_key = entry.get("derived") or path
                if derived_key not in derived:
                    raise ReleaseError("PACKAGE_LAYOUT_INVALID", f"未知派生文件: {path}")
                data = derived[derived_key]
            if sha256_bytes(data) != entry["digest"] or len(data) != entry["bytes"]:
                raise ReleaseError("SOURCE_CHANGED", f"发行包输入摘要与发行锁不一致: {path}")
            target_path = staging / path
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(data)
            manifest_entries.append({"path": path, "digest": sha256_bytes(data), "bytes": len(data)})
        # 发行锁位于包根目录，不放入 package.files 造成自引用
        lock_file_path = staging / lock["package"]["lockPath"]
        lock_file_path.write_bytes(lock_bytes)
        manifest_entries.append({"path": lock["package"]["lockPath"], "digest": sha256_bytes(lock_bytes), "bytes": len(lock_bytes)})
        manifest_entries.sort(key=lambda e: e["path"])
        manifest = {
            "schemaVersion": "1.0",
            "kind": "HHReleasePackageManifest",
            "format": lock["package"]["format"],
            "batchId": lock["batchId"],
            "lockDigest": lock_digest(lock),
            "lockKeyId": lock["signature"]["keyId"],
            "lockExpiresAt": lock["expiresAt"],
            "credentialPolicy": lock["package"]["credentialPolicy"],
            "files": manifest_entries,
        }
        manifest_path = staging / lock["package"]["manifestPath"]
        manifest_path.write_bytes(pretty_bytes(manifest))
        archive_path = out_dir / f"hh-foundation-release-{lock['batchId']}.tar.gz"
        tmp_archive = out_dir / f".{archive_path.name}.building"
        if tmp_archive.exists():
            tmp_archive.unlink()
        _deterministic_tar_gz(staging, tmp_archive)
        if archive_path.exists():
            same = archive_path.read_bytes() == tmp_archive.read_bytes()
            tmp_archive.unlink()
            if not same:
                raise ReleaseError("BATCH_IMMUTABLE", f"已存在不同内容的发行包不可覆盖: {archive_path}")
            idempotent = True
        else:
            os.replace(tmp_archive, archive_path)
            idempotent = False
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    summary = {
        "ok": True,
        "batchId": lock["batchId"],
        "lockDigest": lock_digest(lock),
        "packageDigest": sha256_bytes(archive_path.read_bytes()),
        "archivePath": str(archive_path.resolve()),
        "archiveName": archive_path.name,
        "fileCount": len(manifest_entries),
        "manifestFileCount": len(manifest_entries) + 1,
        "idempotent": idempotent,
        "lockPath": str((Path(lock_path) if lock_path else root / LOCK_PATH).resolve()),
    }
    if verify_after:
        verification = verify_package_archive(archive_path, anchor_path, now=now)
        summary["verification"] = verification
    return summary


def verify_package(package_dir: Path, trust_anchor_path: Path, *,
                   now: datetime | str | None = None,
                   expected_target: dict | None = None,
                   expected_target_path: Path | None = None,
                   expected_config_sample_path: Path | None = None,
                   root: Path | None = None,
                   check_credentials: bool = True) -> dict:
    """离线校验解包后的发行包：清单、路径、摘要、签名、绑定、配置与凭据。"""
    package_dir = Path(package_dir)
    if not package_dir.is_dir():
        raise ReleaseError("PACKAGE_MISSING", f"发行包目录不存在: {package_dir}")
    checks: list[str] = []

    disk_files: dict[str, Path] = {}
    for path in sorted(package_dir.rglob("*")):
        rel = path.relative_to(package_dir).as_posix()
        if path.is_symlink():
            raise ReleaseError("PATH_TRAVERSAL", f"发行包包含符号链接: {rel}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ReleaseError("PACKAGE_INVALID", f"发行包包含非普通文件: {rel}")
        _check_relative_package_path(rel)
        disk_files[rel] = path
    checks.append("paths-safe")

    for entry in REQUIRED_PACKAGE_ENTRIES:
        if entry not in disk_files:
            raise ReleaseError("PACKAGE_FILE_MISSING", f"发行包缺少入口文件: {entry}")

    manifest_path = disk_files["MANIFEST.json"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("PACKAGE_MANIFEST_INVALID", f"包清单解析失败: {exc}") from exc
    if manifest.get("schemaVersion") != "1.0" or manifest.get("kind") != "HHReleasePackageManifest":
        raise ReleaseError("PACKAGE_MANIFEST_INVALID", "包清单标识无效")
    if not isinstance(manifest.get("files"), list) or not manifest["files"]:
        raise ReleaseError("PACKAGE_MANIFEST_INVALID", "包清单 files 为空")
    manifest_map: dict[str, dict] = {}
    for item in manifest["files"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ReleaseError("PACKAGE_MANIFEST_INVALID", "包清单条目无效")
        path = item["path"]
        if path.startswith("/") or "\\" in path or any(part in {"", ".", ".."} for part in path.split("/")):
            raise ReleaseError("PATH_TRAVERSAL", f"包清单包含越界路径: {path!r}")
        _safe_rel_path(path)
        if path in manifest_map:
            raise ReleaseError("PACKAGE_MANIFEST_INVALID", f"包清单路径重复: {path}")
        if path == "MANIFEST.json":
            raise ReleaseError("PACKAGE_MANIFEST_INVALID", "包清单不得登记自身")
        manifest_map[path] = item
    disk_without_manifest = set(disk_files) - {"MANIFEST.json"}
    manifest_set = set(manifest_map)
    missing = sorted(manifest_set - disk_without_manifest)
    extra = sorted(disk_without_manifest - manifest_set)
    if extra:
        raise ReleaseError("UNREGISTERED_PACKAGE_FILE", f"发现未登记额外文件: {extra[:5]}")
    if missing:
        raise ReleaseError("PACKAGE_FILE_MISSING", f"包清单登记文件缺失: {missing[:5]}")
    for path, item in manifest_map.items():
        data = disk_files[path].read_bytes()
        if sha256_bytes(data) != item.get("digest") or len(data) != item.get("bytes"):
            raise ReleaseError("PACKAGE_FILE_DIGEST_MISMATCH", f"文件摘要与包清单不一致: {path}")
    checks.append("manifest-digests")

    lock_bytes = disk_files["release-lock.json"].read_bytes()
    try:
        lock = json.loads(lock_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError("LOCK_INVALID", f"发行锁解析失败: {exc}") from exc
    if manifest.get("lockDigest") != lock_digest(lock):
        raise ReleaseError("LOCK_DIGEST_MISMATCH", "包清单锁摘要与发行锁不一致")
    if manifest.get("lockKeyId") != (lock.get("signature") or {}).get("keyId"):
        raise ReleaseError("LOCK_DIGEST_MISMATCH", "包清单密钥标识与发行锁不一致")
    if manifest.get("batchId") != lock.get("batchId"):
        raise ReleaseError("BATCH_ID_MISMATCH", "包清单批次号与发行锁不一致")
    checks.append("lock-manifest-binding")

    core = copy.deepcopy(lock)
    core.pop("batchId", None)
    core.pop("parentDigest", None)
    core.pop("signature", None)
    recomputed_batch = lock_mod.BATCH_PREFIX + sha256_bytes(canonical_bytes(core)).split(":", 1)[1][:16]
    if lock.get("batchId") != recomputed_batch:
        raise ReleaseError("BATCH_ID_MISMATCH", "发行锁批次号与内容摘要不一致")
    if "signature" not in lock or not isinstance(lock.get("signature"), dict) or not lock["signature"].get("value"):
        raise ReleaseError("SIGNATURE_MISSING", "发行锁缺少签名，拒绝验证来源")
    checks.append("batch-content-addressed")

    declared_list = lock.get("package", {}).get("files")
    if not isinstance(declared_list, list):
        raise ReleaseError("PACKAGE_LAYOUT_INVALID", "发行锁缺少 package.files")
    declared: dict[str, dict] = {}
    for entry in declared_list:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ReleaseError("PACKAGE_LAYOUT_INVALID", "发行锁包清单条目无效")
        path = _check_relative_package_path(entry["path"])
        if path in declared:
            raise ReleaseError("PACKAGE_LAYOUT_INVALID", f"发行锁包路径重复: {path}")
        declared[path] = entry
    manifest_payload = set(manifest_map) - {"release-lock.json"}
    undeclared = sorted(manifest_payload - set(declared))
    if undeclared:
        raise ReleaseError("UNREGISTERED_PACKAGE_FILE", f"包内包含未在发行锁登记的制品: {undeclared[:5]}")
    missing_declared = sorted(set(declared) - manifest_payload)
    if missing_declared:
        raise ReleaseError("PACKAGE_FILE_MISSING", f"发行锁登记的制品缺失: {missing_declared[:5]}")
    for path, entry in declared.items():
        data = disk_files[path].read_bytes()
        if sha256_bytes(data) != entry.get("digest") or len(data) != entry.get("bytes"):
            raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", f"制品摘要与发行锁不一致: {path}")
        if _forbidden_package_path(path):
            raise ReleaseError("TEMP_CONFIG_IN_PACKAGE", f"发行锁登记了临时配置或凭据文件: {path}")
    checks.append("declared-artifacts")

    anchor = load_trust_anchor(Path(trust_anchor_path))
    signature_info = verify_signature(lock, anchor, now=now)
    checks.append("signature-and-validity")

    validate_pre_sign(lock)
    checks.append("plan-and-artifact-binding")

    # 独立重算关键引用摘要，不依赖 lock 内单一字段自证
    chart_entries = [{"path": e["path"], "digest": sha256_bytes(disk_files[e["packagePath"]].read_bytes()), "bytes": disk_files[e["packagePath"]].stat().st_size}
                     for e in lock["chart"]["files"]]
    if _tree_digest(chart_entries) != lock["chart"]["digest"]:
        raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", "Chart 聚合摘要不一致")
    migration_entries = [{"path": e["path"], "digest": sha256_bytes(disk_files[e["packagePath"]].read_bytes()), "bytes": disk_files[e["packagePath"]].stat().st_size}
                         for e in lock["migrations"]["files"]]
    if _tree_digest(migration_entries) != lock["migrations"]["digest"]:
        raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", "迁移脚本聚合摘要不一致")
    library_entries = [{"path": e["path"], "digest": sha256_bytes(disk_files[e["packagePath"]].read_bytes()), "bytes": disk_files[e["packagePath"]].stat().st_size}
                       for e in lock["versionCenter"]["library"]["files"]]
    if _tree_digest(library_entries) != lock["versionCenter"]["library"]["digest"]:
        raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", "版本治理库聚合摘要不一致")
    view_entries = [{"path": e["path"], "digest": sha256_bytes(disk_files[e["packagePath"]].read_bytes()), "bytes": disk_files[e["packagePath"]].stat().st_size}
                    for e in lock["staticPackage"]["files"]]
    if _tree_digest(view_entries) != lock["staticPackage"]["digest"]:
        raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", "只读视图聚合摘要不一致")
    for path_key, digest_key, label in (
        ("routes", "digest", "入口路由"),
        ("iamResources", "digest", "IAM 资源"),
        ("runbook", "digest", "运行手册"),
    ):
        item = lock[path_key]
        package_path = item.get("packagePath") or (path_key + ".md")
        if sha256_bytes(disk_files[package_path].read_bytes()) != item[digest_key]:
            raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", f"{label}摘要不一致")
    checks.append("references-recomputed")

    # 派生文件内容必须与锁重新计算完全一致
    derived = _derived_contents(lock)
    for path, data in derived.items():
        if disk_files[path].read_bytes() != data:
            raise ReleaseError("DERIVED_FILE_MISMATCH", f"派生文件内容与发行锁不一致: {path}")
    checks.append("derived-files")

    # 公开配置：包内实际 Schema 与样例逐字段校验
    schema_bytes = disk_files[lock["publicConfig"]["schemaPackagePath"]].read_bytes()
    sample_bytes = disk_files[lock["publicConfig"]["samplePackagePath"]].read_bytes()
    if sha256_bytes(schema_bytes) != lock["publicConfig"]["schemaDigest"]:
        raise ReleaseError("CONFIG_MISMATCH", "公开配置 Schema 摘要不一致")
    if sha256_bytes(sample_bytes) != lock["publicConfig"]["sampleDigest"]:
        raise ReleaseError("CONFIG_MISMATCH", "公开配置样例摘要不一致")
    if expected_config_sample_path is not None:
        expected_sample = Path(expected_config_sample_path).read_bytes()
        if sha256_bytes(expected_sample) != lock["publicConfig"]["sampleDigest"]:
            raise ReleaseError("CONFIG_MISMATCH", "目标配置样例与签署锁不一致")
    schema_obj = json.loads(schema_bytes.decode("utf-8"))
    sample_obj = parse_config_sample(sample_bytes.decode("utf-8"))
    sample_errors = lock_mod._validate_config_sample(schema_obj, sample_obj)
    if sample_errors:
        raise ReleaseError("CONFIG_INVALID", "; ".join(sample_errors))
    if canonical_bytes(sample_obj) != canonical_bytes(lock["publicConfig"]["sample"]):
        raise ReleaseError("CONFIG_MISMATCH", "发行锁公开配置样例与实际样例文件不一致")
    checks.append("public-config")

    # 目标环境绑定与验证计划
    target_files = {e["name"]: e for e in lock["targets"]["files"]}
    if target_files.get(DEFAULT_TARGET_NAME, {}).get("packagePath") is None:
        raise ReleaseError("TARGET_MISMATCH", "发行包缺少默认目标描述")
    default_target_bytes = disk_files[target_files[DEFAULT_TARGET_NAME]["packagePath"]].read_bytes()
    default_target = json.loads(default_target_bytes.decode("utf-8"))
    if sha256_bytes(default_target_bytes) != target_files[DEFAULT_TARGET_NAME]["digest"]:
        raise ReleaseError("TARGET_MISMATCH", "默认目标描述摘要不一致")
    if canonical_bytes(default_target) != canonical_bytes(lock["target"]):
        raise ReleaseError("TARGET_MISMATCH", "默认目标描述与签署目标不一致")
    for target_entry in lock["targets"]["files"]:
        data = disk_files[target_entry["packagePath"]].read_bytes()
        if sha256_bytes(data) != target_entry["digest"]:
            raise ReleaseError("TARGET_MISMATCH", f"目标描述摘要不一致: {target_entry['name']}")
    if expected_target is not None and canonical_bytes(expected_target) != canonical_bytes(lock["target"]):
        raise ReleaseError("TARGET_MISMATCH", "请求目标与签署目标不一致")
    if expected_target_path is not None:
        requested = json.loads(Path(expected_target_path).read_text(encoding="utf-8"))
        if canonical_bytes(requested) != canonical_bytes(lock["target"]):
            raise ReleaseError("TARGET_MISMATCH", "目标文件与签署目标不一致")
    if disk_files[lock["validationPlanFile"]["packagePath"]].read_bytes() != pretty_bytes(lock["validationPlan"]):
        raise ReleaseError("PLAN_MISMATCH", "验证计划文件与签署计划不一致")
    if sha256_bytes(disk_files[lock["runbook"]["packagePath"]].read_bytes()) != lock["runbook"]["digest"]:
        raise ReleaseError("ARTIFACT_DIGEST_MISMATCH", "运行手册摘要不一致")
    checks.append("target-and-plan")

    if check_credentials:
        findings = scan_credentials(package_dir)
        if findings:
            raise ReleaseError("REAL_CREDENTIAL_DETECTED", f"包内发现真实凭据或敏感文件: {findings[:3]}")
        checks.append("no-real-credentials")

    if root is not None:
        lock_mod.verify_lock_source(Path(root), lock=lock, trust_anchor_path=Path(trust_anchor_path), now=now)
        checks.append("source-match")

    target_fp = sha256_bytes(canonical_bytes(lock["target"]))
    return {
        "ok": True,
        "batchId": lock["batchId"],
        "parentDigest": lock.get("parentDigest"),
        "lockDigest": lock_digest(lock),
        "targetFingerprint": target_fp,
        "target": lock["target"],
        "keyId": signature_info["keyId"],
        "fileCount": len(manifest_map),
        "manifestFileCount": len(disk_files),
        "checks": checks,
    }


def verify_package_archive(archive_path: Path, trust_anchor_path: Path, *,
                           now: datetime | str | None = None,
                           expected_target_path: Path | None = None,
                           check_credentials: bool = True) -> dict:
    """将压缩包解到全新空目录后执行离线校验，返回结果并清理临时目录。"""
    temp_root = Path(tempfile.mkdtemp(prefix="hh-release-verify-"))
    try:
        clean_dir = temp_root / "clean"
        safe_extract_archive(Path(archive_path), clean_dir)
        result = verify_package(
            clean_dir, Path(trust_anchor_path), now=now,
            expected_target_path=expected_target_path, check_credentials=check_credentials,
        )
        result["archiveDigest"] = sha256_bytes(Path(archive_path).read_bytes())
        result["extractedFileCount"] = sum(1 for p in clean_dir.rglob("*") if p.is_file())
        return result
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


TARGET_DIFF_FIELDS = ("schemaVersion", "environment", "namespace", "clusterId", "replicas", "host", "tlsSecretName")


def diff_package(package_dir: Path, target_path: Path, trust_anchor_path: Path,
                 now: datetime | str | None = None) -> dict:
    """先校验发行包，再生成目标环境差异结果（不修改锁）。"""
    verification = verify_package(package_dir, Path(trust_anchor_path), now=now)
    lock = load_lock_file(Path(package_dir) / "release-lock.json")
    try:
        requested = json.loads(Path(target_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseError("TARGET_INVALID", f"目标描述读取失败: {exc}") from exc
    if not isinstance(requested, dict) or not isinstance(requested.get("environment"), str):
        raise ReleaseError("TARGET_INVALID", "目标描述结构无效")
    differences: list[dict] = []
    release_target = lock["target"]
    for field in sorted(set(release_target) | set(requested)):
        left = release_target.get(field)
        right = requested.get(field)
        if left != right:
            differences.append({"field": field, "release": left, "target": right, "action": "override"})
    compatible = requested.get("schemaVersion") == release_target.get("schemaVersion")
    result = {
        "schemaVersion": "1.0",
        "package": {
            "batchId": lock["batchId"],
            "lockDigest": lock_digest(lock),
            "sourceTarget": release_target,
        },
        "requestedTarget": requested,
        "compatible": compatible,
        "differenceCount": len(differences),
        "differences": differences,
        "verification": verification,
    }
    result["resultDigest"] = sha256_bytes(canonical_bytes({k: v for k, v in result.items() if k != "verification"}))
    return result


def assemble_version_center(package_dir: Path, trust_anchor_path: Path, *,
                            now: datetime | str | None = None,
                            output_path: Path | None = None) -> dict:
    """版本中心首次装配：只读取包内已签名锁与静态视图，独立于自身运行时接口。"""
    verification = verify_package(package_dir, trust_anchor_path, now=now)
    lock = load_lock_file(Path(package_dir) / "release-lock.json")
    assembly = lock["versionCenter"]["assembly"]
    if assembly.get("mode") != "signed-lock-files-only" or assembly.get("independentOfRuntimeApi") is not True:
        raise ReleaseError("ASSEMBLY_INVALID", "版本中心装配模式必须独立于运行时接口")
    if assembly.get("runtimeApiCalls"):
        raise ReleaseError("ASSEMBLY_INVALID", "首次装配不得依赖版本中心运行时接口")
    result = {
        "schemaVersion": "1.0",
        "kind": "HHVersionCenterFirstAssembly",
        "mode": assembly["mode"],
        "independentOfRuntimeApi": True,
        "runtimeApiCalls": [],
        "batchId": lock["batchId"],
        "lockDigest": lock_digest(lock),
        "targetFingerprint": lock["targetFingerprint"],
        "source": {
            "lock": "release-lock.json",
            "lockKeyId": lock["signature"]["keyId"],
            "trustAnchorExternal": True,
            "packageVerified": verification["ok"],
        },
        "units": [
            {"key": u["key"], "unitId": u["unitId"], "version": u["version"], "artifactDigest": u["artifactDigest"]}
            for u in lock["units"]
        ],
        "versionGovernanceLibrary": {
            "digest": lock["versionCenter"]["library"]["digest"],
            "fileCount": lock["versionCenter"]["library"]["fileCount"],
            "queryInterfaceDigest": lock["versionCenter"]["library"]["queryInterface"]["digest"],
        },
        "readonlyView": {
            "id": lock["staticPackage"]["id"],
            "version": lock["staticPackage"]["version"],
            "entry": lock["staticPackage"]["entry"],
            "entryDigest": lock["staticPackage"]["entryDigest"],
            "digest": lock["staticPackage"]["digest"],
        },
        "migrations": {"count": lock["migrations"]["count"], "digest": lock["migrations"]["digest"]},
        "chart": {"name": lock["chart"]["name"], "version": lock["chart"]["version"], "digest": lock["chart"]["digest"]},
        "routes": {"routeCount": lock["routes"]["routeCount"], "routesDigest": lock["routes"]["routesDigest"]},
        "iamResources": {"resourceDigest": lock["iamResources"]["resourceDigest"], "moduleCount": len(lock["iamResources"]["modules"])},
    }
    result["assemblyDigest"] = sha256_bytes(canonical_bytes(result))
    if output_path is not None:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(pretty_bytes(result))
    return result
