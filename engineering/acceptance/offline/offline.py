"""X02 离线导入与安装验收夹具：按 D01 发行锁生成离线清单与归档，
预检文件清单、路径、链接、大小、依赖、镜像摘要与签名，全部通过后才写目标。
仅使用 Python 标准库合成样本，不连接网络、不读取真实凭据。"""
from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

FORMAT = "hh-offline-import/v1"
DEFAULT_KEY = b"hh-x02-offline-synthetic-signing-key"
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_MEMBERS = 256


class BundleError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_manifest(manifest: dict, key: bytes = DEFAULT_KEY) -> str:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return sha256_hex(key + b"\n" + canonical(body))


def _looks_secret(text: str) -> bool:
    """拒绝明显凭据内容；只做静态脱敏扫描，不读取环境。"""
    if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text):
        return True
    if re.search(r"(?i)(password|passwd|token|secret|api[_-]?key|access[_-]?key)\s*[:=]\s*\S+", text):
        return True
    return False


def _check_no_credentials(files: Dict[str, bytes], manifest: dict) -> None:
    for key in ("credentials", "kubeconfig", "secret", "env"):
        if key in manifest:
            raise BundleError("CREDENTIALS_FORBIDDEN")
    for name, data in files.items():
        low = name.lower()
        if low.endswith((".env", ".pem", ".key")) or "kubeconfig" in low or "id_rsa" in low:
            raise BundleError("CREDENTIALS_FORBIDDEN")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if text and (_looks_secret(text) or low.endswith(".json") and _looks_secret(text)):
            raise BundleError("CREDENTIALS_FORBIDDEN")


def build_bundle(path: str | Path, files: Dict[str, bytes], *, release: str = "v0.1.0",
                 server_name: str = "hh-server", server_image: Optional[bytes] = None,
                 static_entry: str = "static/index.html",
                 dependencies: Optional[Iterable[str]] = None,
                 key: bytes = DEFAULT_KEY) -> dict:
    """构造可离线导入的合成归档：唯一 hh-server 镜像、静态入口、依赖与文件摘要。"""
    normalized: Dict[str, bytes] = {str(k).replace("\\", "/"): v for k, v in files.items()}
    server_image = server_image if server_image is not None else b"HH-SERVER-SYNTHETIC-IMAGE"
    normalized[f"images/{server_name}.tar"] = server_image
    deps = sorted(set(dependencies or ["postgres"]))
    for dep in deps:
        normalized.setdefault(f"deps/{dep}.json", canonical({"name": dep, "version": "16"}))
    manifest = {
        "format": FORMAT,
        "product": "hh-framework",
        "release": release,
        "singleServer": server_name,
        "staticEntry": static_entry,
        "dependencies": deps,
        "images": [{"name": server_name, "path": f"images/{server_name}.tar",
                    "digest": "sha256:" + sha256_hex(server_image)}],
        "files": [{"path": name, "sha256": sha256_hex(data), "size": len(data)}
                  for name, data in sorted(normalized.items())],
    }
    _check_no_credentials(normalized, manifest)
    if static_entry not in normalized:
        raise BundleError("MISSING_STATIC_ENTRY")
    manifest["signature"] = sign_manifest(manifest, key)
    manifest_bytes = canonical(manifest)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest_bytes)
        info.mtime = 0
        tar.addfile(info, io.BytesIO(manifest_bytes))
        for name in sorted(normalized):
            data = normalized[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    return manifest


def preflight(bundle_path: str | Path, *, expected_release: str,
              expected_images: Optional[Dict[str, str]] = None,
              key: bytes = DEFAULT_KEY, max_total_bytes: int = MAX_TOTAL_BYTES) -> Tuple[dict, Dict[str, bytes]]:
    """只读预检归档；所有拒绝均发生在写目标之前。"""
    try:
        tar = tarfile.open(bundle_path, "r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise BundleError("ARCHIVE_CORRUPTED") from exc
    contents: Dict[str, bytes] = {}
    seen = set()
    total = 0
    try:
        with tar:
            members = tar.getmembers()
            if len(members) > MAX_MEMBERS:
                raise BundleError("MEMBER_LIMIT")
            for member in members:
                name = member.name
                if name in seen:
                    raise BundleError("DUPLICATE_MEMBER")
                seen.add(name)
                if (name.startswith("/") or name.startswith("\\") or "\\" in name
                        or any(part in ("", ".", "..") for part in name.split("/"))):
                    raise BundleError("PATH_TRAVERSAL")
                if member.issym() or member.islnk() or not member.isfile():
                    raise BundleError("LINK_OR_SPECIAL_FORBIDDEN")
                if member.size < 0 or member.size > max_total_bytes:
                    raise BundleError("SIZE_LIMIT")
                total += member.size
                if total > max_total_bytes:
                    raise BundleError("SIZE_LIMIT")
                stream = tar.extractfile(member)
                if stream is None:
                    raise BundleError("ARCHIVE_CORRUPTED")
                contents[name] = stream.read()
    except BundleError:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib_error()) as exc:
        raise BundleError("ARCHIVE_CORRUPTED") from exc
    if "manifest.json" not in contents:
        raise BundleError("MISSING_MANIFEST")
    try:
        manifest = json.loads(contents["manifest.json"].decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise BundleError("MANIFEST_INVALID") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BundleError("FORMAT_UNSUPPORTED")
    if manifest.get("release") != expected_release:
        raise BundleError("VERSION_MISMATCH")
    signature = manifest.get("signature")
    if not isinstance(signature, str) or sign_manifest(manifest, key) != signature:
        raise BundleError("SIGNATURE_INVALID")
    _check_no_credentials({k: v for k, v in contents.items() if k != "manifest.json"}, manifest)
    payload = {k: v for k, v in contents.items() if k != "manifest.json"}
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise BundleError("MANIFEST_INVALID")
    declared = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise BundleError("MANIFEST_INVALID")
        p = entry.get("path")
        if not isinstance(p, str) or p in declared or p == "manifest.json":
            raise BundleError("MANIFEST_INVALID")
        declared[p] = entry
    if set(declared) != set(payload):
        raise BundleError("FILE_LIST_MISMATCH")
    for p, entry in declared.items():
        data = payload[p]
        if entry.get("size") != len(data) or entry.get("sha256") != sha256_hex(data):
            raise BundleError("DIGEST_MISMATCH")
    images = manifest.get("images")
    if not isinstance(images, list) or not images:
        raise BundleError("MISSING_IMAGE")
    image_names = []
    for image in images:
        if not isinstance(image, dict) or not isinstance(image.get("name"), str):
            raise BundleError("MANIFEST_INVALID")
        name = image["name"]
        image_names.append(name)
        p = image.get("path") or f"images/{name}.tar"
        if p not in payload:
            raise BundleError("MISSING_IMAGE")
        digest = image.get("digest")
        if not isinstance(digest, str) or digest != "sha256:" + sha256_hex(payload[p]):
            raise BundleError("IMAGE_DIGEST_MISMATCH")
        if expected_images is not None and expected_images.get(name) != digest:
            raise BundleError("IMAGE_DIGEST_MISMATCH")
    if len(image_names) != 1 or manifest.get("singleServer") != image_names[0] or image_names[0] != "hh-server":
        raise BundleError("SINGLE_SERVER_REQUIRED")
    if manifest.get("staticEntry") not in payload:
        raise BundleError("MISSING_STATIC_ENTRY")
    deps = manifest.get("dependencies")
    if not isinstance(deps, list):
        raise BundleError("MISSING_DEPENDENCY")
    for dep in deps:
        if f"deps/{dep}.json" not in payload:
            raise BundleError("MISSING_DEPENDENCY")
    return manifest, payload


def install(bundle_path: str | Path, target_dir: str | Path, *, expected_release: str,
            expected_images: Optional[Dict[str, str]] = None,
            key: bytes = DEFAULT_KEY) -> dict:
    """预检全部通过后才写目标；重装只更新程序文件，保留既有 data/ 数据。"""
    manifest, payload = preflight(bundle_path, expected_release=expected_release,
                                  expected_images=expected_images, key=key)
    target = Path(target_dir)
    # 预检已全部完成，以下才开始写目标
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for name, data in sorted(payload.items()):
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        written.append(name)
    meta = {"release": manifest["release"], "images": manifest["images"],
            "staticEntry": manifest["staticEntry"], "files": written}
    (target / "install.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def describe_runtime(target_dir: str | Path) -> dict:
    """离线运行入口的契约读回：恰好一个 hh-server 镜像和静态入口，数据目录独立。"""
    target = Path(target_dir)
    meta = json.loads((target / "install.json").read_text(encoding="utf-8"))
    images = [i["name"] for i in meta["images"]]
    entry = target / meta["staticEntry"]
    return {"server_workloads": len(images), "singleServer": images[0] if len(images) == 1 else None,
            "static_entry_readable": entry.is_file() and len(entry.read_bytes()) > 0,
            "data_preserved": (target / "data").is_dir() or not (target / "data").exists()}


def zlib_error():
    # 延迟导入避免无关开销；tarfile 读取损坏 gzip 时可能抛出 zlib.error
    import zlib
    return zlib.error
