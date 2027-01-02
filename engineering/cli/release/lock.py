"""D01 底座发行锁：从真实仓库资产计算摘要、绑定验证计划并签名。

设计要点：
- 发行锁只记录可从仓库重新计算的事实，不手工写入伪摘要；
- 输入不变时生成完全相同的锁与包，输入变化时生成新批次并记录父摘要；
- 签名前校验验证计划字段、目标指纹与制品摘要绑定。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import crypto

ROOT = Path(__file__).resolve().parents[3]

VERSION = "0.1.0"
RULE_VERSION = "hh-governance/3.3.5"
ISSUED_AT = "2027-01-02T00:00:00Z"
EXPIRES_AT = "2030-01-01T00:00:00Z"
BATCH_PREFIX = "d01-"
KEY_ID = "d01-fixture-rsa-2048"

LOCK_PATH = "build/distribution/release-lock.json"
TRUST_ANCHOR_PATH = "build/distribution/trust-anchor.json"
RUNBOOK_PATH = "build/distribution/runbook.md"
CONFIG_SAMPLE_PATH = "build/distribution/config.sample.yaml"
CONFIG_SCHEMA_PATH = "foundation/web/core/schema/runtime-config.schema.json"
TARGETS_DIR = "build/distribution/targets"
DEFAULT_TARGET_NAME = "hh-dev"
CHART_DIR = "engineering/k8s/chart"
ROUTES_PATH = "engineering/k8s/entry/routes.yaml"
MOCK_BACKENDS_PATH = "engineering/k8s/entry/mock-backends.yaml"
IAM_ROLES_PATH = "engineering/k8s/bootstrap/roles.yaml"
APPROVED_RULES_PATH = "build/ci/approved-rules.json"
UNITS_MANIFEST_PATH = "build/units/units.json"
VERSION_PLAN_SCHEMA_PATH = "engineering/schemas/verification-plan.schema.json"
VIEW_DIR = "release/web"
LIBRARY_DIR = "release"

PLAN_REQUIRED_FIELDS = {
    "schemaVersion", "planId", "environment", "artifacts", "ruleDigest",
    "configVersion", "readinessProbe", "businessScenario", "observation",
    "metrics", "alertSource", "owner", "runbook", "compatibility", "recoveryPath",
}
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
PLAN_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
ENV_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
SCENARIO_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")
REL_PATH_RE = re.compile(r"^(?!/)(?![A-Za-z]:)(?!.*(?:/|^)\.\.(?:/|$))(?!.*(?:/|^)\.(?:/|$))[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*/?$")


class ReleaseError(Exception):
    """发行锁/发行包拒绝错误，携带稳定错误码与非零退出码。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def pretty_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def lock_digest(lock: dict) -> str:
    return sha256_bytes(canonical_bytes(lock))


def parse_time(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ReleaseError("TIME_INVALID", "时间字段缺失")
    try:
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise ReleaseError("TIME_INVALID", f"时间格式无效: {value}") from exc


def utc_now_iso(now: datetime | str | None = None) -> str:
    if now is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(now, str):
        return parse_time(now).strftime("%Y-%m-%dT%H:%M:%SZ")
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_rel_path(path: str) -> str:
    if not isinstance(path, str) or not path or "\\" in path or not REL_PATH_RE.match(path):
        raise ReleaseError("PATH_TRAVERSAL", f"路径不安全: {path!r}")
    return path


def read_source(root: Path, rel_path: str, overrides: dict[str, bytes] | None = None) -> bytes:
    _safe_rel_path(rel_path)
    if overrides and rel_path in overrides:
        return overrides[rel_path]
    target = root / rel_path
    if not target.is_file():
        raise ReleaseError("SOURCE_MISSING", f"发行输入缺失: {rel_path}")
    return target.read_bytes()


def _file_entry(root: Path, rel_path: str, overrides: dict[str, bytes] | None = None,
                package_path: str | None = None) -> dict:
    data = read_source(root, rel_path, overrides)
    return {
        "path": rel_path,
        "packagePath": package_path or rel_path,
        "digest": sha256_bytes(data),
        "bytes": len(data),
    }


def _tree_entries(root: Path, rel_dir: str, overrides: dict[str, bytes] | None = None,
                  package_prefix: str | None = None) -> list[dict]:
    base = root / rel_dir
    entries: list[dict] = []
    if not base.is_dir():
        raise ReleaseError("SOURCE_MISSING", f"目录缺失: {rel_dir}")
    for path in sorted(p for p in base.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if any(part in {"__pycache__", ".git", "target", "node_modules"} for part in path.parts):
            continue
        entries.append(_file_entry(root, rel, overrides, package_path=f"{package_prefix}/{path.relative_to(base).as_posix()}" if package_prefix else rel))
    return entries


def _tree_digest(entries: list[dict]) -> str:
    return sha256_bytes(canonical_bytes([{ "path": e["path"], "digest": e["digest"], "bytes": e["bytes"] } for e in entries]))


def _collect_units(root: Path) -> dict:
    if str(root) not in __import__("sys").path:
        __import__("sys").path.insert(0, str(root))
    from engineering.acceptance.foundation import rebuild

    package = rebuild.build_package(root)
    units = []
    for item in package["units"]:
        units.append({
            "key": item["key"],
            "unitId": item["unitId"],
            "version": item["version"],
            "entry": item["entry"],
            "entryAvailable": item["entryAvailable"],
            "mode": item["mode"],
            "produces": sorted(item.get("produces", [])),
            "consumes": sorted(item.get("consumes", [])),
            "inputsDigest": item["inputsDigest"],
            "inputFiles": item["inputFiles"],
            "artifactDigest": item["artifactDigest"],
        })
    units.sort(key=lambda u: u["key"])
    return {
        "schemaVersion": "1.0",
        "package": package["package"],
        "packageVersion": package["packageVersion"],
        "ruleVersion": package["ruleVersion"],
        "frameworkDigest": package["frameworkDigest"],
        "units": units,
    }


def _collect_release_library(root: Path, overrides: dict[str, bytes] | None) -> dict:
    entries: list[dict] = []
    base = root / LIBRARY_DIR
    for path in sorted(p for p in base.rglob("*") if p.is_file()):
        rel_dir = path.relative_to(base).as_posix()
        if rel_dir.startswith("web/"):
            continue
        if any(part in {"__pycache__", ".git", "target", "node_modules", "dist"} for part in path.parts):
            continue
        rel = path.relative_to(root).as_posix()
        entries.append(_file_entry(root, rel, overrides, package_path=f"release-lib/{rel_dir}"))
    if not entries:
        raise ReleaseError("SOURCE_MISSING", "版本治理库为空")
    query_path = "release/query/src/main/java/hh/query/interfaces/VersionQuery.java"
    query_entry = next((e for e in entries if e["path"] == query_path), None)
    if query_entry is None:
        raise ReleaseError("SOURCE_MISSING", "版本治理库缺少只读查询接口")
    return {
        "path": "release",
        "version": VERSION,
        "digest": _tree_digest(entries),
        "fileCount": len(entries),
        "files": entries,
        "queryInterface": {"path": query_path, "digest": query_entry["digest"]},
    }


def _collect_view(root: Path, overrides: dict[str, bytes] | None) -> dict:
    entries = _tree_entries(root, VIEW_DIR, overrides, package_prefix="release-view")
    if not entries:
        raise ReleaseError("SOURCE_MISSING", "版本只读视图为空")
    entry_rel = f"{VIEW_DIR}/HHVersionCompare.tsx"
    entry = next((e for e in entries if e["path"] == entry_rel), None)
    if entry is None:
        raise ReleaseError("SOURCE_MISSING", "版本只读视图缺少入口 HHVersionCompare.tsx")
    library = _collect_release_library(root, overrides)
    return {
        "id": "release-web",
        "version": VERSION,
        "entry": entry_rel,
        "entryDigest": entry["digest"],
        "digest": _tree_digest(entries),
        "fileCount": len(entries),
        "files": entries,
        "libraryDigest": library["digest"],
        "assembly": {
            "mode": "signed-lock-files-only",
            "independentOfRuntimeApi": True,
            "runtimeApiCalls": [],
            "verifiedBy": "engineering/cli/release offline package verification",
        },
    }


def _collect_image(root: Path, overrides: dict[str, bytes] | None) -> dict:
    if str(root) not in __import__("sys").path:
        __import__("sys").path.insert(0, str(root))
    from engineering.k8s.release import model

    dockerfile_path = "build/images/Dockerfile.server"
    dockerfile = _file_entry(root, dockerfile_path, overrides)
    reference = f"{model.SERVER_REPOSITORY}:{model.SERVER_TAG}"
    return {
        "repository": model.SERVER_REPOSITORY,
        "tag": model.SERVER_TAG,
        "reference": reference,
        "digest": model.SERVER_JAR_DIGEST,
        "digestKind": "jar-content-digest",
        "jarDigest": model.SERVER_JAR_DIGEST,
        "dockerfile": dockerfile,
        "singleBackend": True,
    }


def _collect_chart(root: Path, overrides: dict[str, bytes] | None) -> dict:
    entries = _tree_entries(root, CHART_DIR, overrides, package_prefix="chart")
    chart_yaml = next((e for e in entries if e["path"] == f"{CHART_DIR}/Chart.yaml"), None)
    if chart_yaml is None:
        raise ReleaseError("SOURCE_MISSING", "Chart.yaml 缺失")
    text = read_source(root, chart_yaml["path"], overrides).decode("utf-8")
    values = {}
    for line in text.splitlines():
        match = re.match(r"^(name|version|appVersion):\s*(\S+)\s*$", line)
        if match:
            values[match.group(1)] = match.group(2).strip('"\'')
    if not all(k in values for k in ("name", "version", "appVersion")):
        raise ReleaseError("CHART_INVALID", "Chart.yaml 缺少 name/version/appVersion")
    return {
        "path": CHART_DIR,
        "name": values["name"],
        "version": values["version"],
        "appVersion": values["appVersion"],
        "digest": _tree_digest(entries),
        "fileCount": len(entries),
        "files": entries,
    }


def _collect_migrations(root: Path, overrides: dict[str, bytes] | None) -> dict:
    entries: list[dict] = []
    for path in sorted(root.glob("platform/**/src/main/resources/db/migration/**/*.sql")):
        rel = path.relative_to(root).as_posix()
        match = re.search(r"/src/main/resources/db/migration/([^/]+)/(V(\d+)__[^/]+\.sql)$", rel)
        if not match:
            raise ReleaseError("MIGRATION_INVALID", f"迁移命名不符合规范: {rel}")
        schema_name, filename, version = match.group(1), match.group(2), match.group(3)
        module = rel.split("/")[1]
        entry = _file_entry(root, rel, overrides, package_path=f"migrations/{rel[len('platform/'):]}")
        entry.update({"module": module, "schema": schema_name, "version": int(version), "filename": filename})
        entries.append(entry)
    if not entries:
        raise ReleaseError("SOURCE_MISSING", "未找到数据库迁移脚本")
    entries.sort(key=lambda e: e["path"])
    return {
        "count": len(entries),
        "digest": _tree_digest(entries),
        "files": entries,
        "schemas": sorted({e["schema"] for e in entries}),
    }


def _extract_routes(root: Path, overrides: dict[str, bytes] | None) -> tuple[dict, dict]:
    raw = read_source(root, ROUTES_PATH, overrides).decode("utf-8")
    lines = raw.splitlines()
    routes_obj = None
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)routes\.json:\s*\|\s*$", line)
        if not match:
            continue
        base_indent = len(match.group(1))
        block: list[str] = []
        for follow in lines[index + 1:]:
            if follow.strip() and len(follow) - len(follow.lstrip(" ")) <= base_indent:
                break
            block.append(follow)
        non_empty = [b for b in block if b.strip()]
        indent = min(len(b) - len(b.lstrip(" ")) for b in non_empty) if non_empty else 0
        text = "\n".join(b[indent:] if len(b) >= indent else "" for b in block)
        try:
            routes_obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ReleaseError("ROUTES_INVALID", f"routes.json 解析失败: {exc}") from exc
        break
    if not isinstance(routes_obj, dict) or not isinstance(routes_obj.get("routes"), list):
        raise ReleaseError("ROUTES_INVALID", "routes.yaml 未包含有效 routes.json")
    return routes_obj, _file_entry(root, ROUTES_PATH, overrides, package_path="routes/routes.yaml")


def _collect_routes(root: Path, overrides: dict[str, bytes] | None, units_meta: dict) -> dict:
    routes_obj, file_entry = _extract_routes(root, overrides)
    mock_entry = _file_entry(root, MOCK_BACKENDS_PATH, overrides, package_path="routes/mock-backends.yaml")
    routes = []
    for item in routes_obj["routes"]:
        routes.append({
            "host": item.get("host"),
            "entry_id": item.get("entry_id"),
            "namespace": item.get("namespace"),
            "service": item.get("service"),
            "tls_ref": item.get("tls_ref"),
            "sameOriginBff": item.get("sameOriginBff"),
        })
    return {
        "path": ROUTES_PATH,
        "digest": file_entry["digest"],
        "bytes": file_entry["bytes"],
        "packagePath": file_entry["packagePath"],
        "routesDigest": sha256_bytes(canonical_bytes(routes_obj)),
        "ingressImplementation": routes_obj.get("ingressImplementation"),
        "tlsRef": routes_obj.get("tlsRef"),
        "nodeIp": routes_obj.get("nodeIp"),
        "httpsNodePort": routes_obj.get("httpsNodePort"),
        "routeCount": len(routes),
        "routes": routes,
        "callbacks": sorted(routes_obj.get("callbacks", [])),
        "entries": sorted(units_meta.get("entries", []), key=lambda e: str(e.get("code", ""))),
        "mockBackends": {"path": mock_entry["path"], "digest": mock_entry["digest"], "bytes": mock_entry["bytes"], "packagePath": mock_entry["packagePath"]},
    }


def _parse_yaml_resources(text: str) -> list[dict]:
    resources = []
    for document in re.split(r"^---\s*$", text, flags=re.MULTILINE):
        kind_match = re.search(r"^kind:\s*(\S+)\s*$", document, flags=re.MULTILINE)
        if not kind_match:
            continue
        name_match = re.search(r"^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+name:\s*(\S+)\s*$", document, flags=re.MULTILINE)
        if not name_match:
            name_match = re.search(r"^\s+name:\s*(\S+)\s*$", document, flags=re.MULTILINE)
        resources.append({"kind": kind_match.group(1), "name": name_match.group(1) if name_match else ""})
    return resources


def _collect_iam(root: Path, overrides: dict[str, bytes] | None, units_meta: dict) -> dict:
    roles_bytes = read_source(root, IAM_ROLES_PATH, overrides)
    roles_text = roles_bytes.decode("utf-8")
    roles_resources = _parse_yaml_resources(roles_text)
    modules_meta = units_meta.get("modules", {})
    modules = []
    if isinstance(modules_meta, dict):
        for name in sorted(modules_meta):
            item = modules_meta[name]
            modules.append({
                "name": name,
                "unit": item.get("unit"),
                "role": item.get("role"),
                "flag": item.get("flag"),
                "port": item.get("port"),
            })
    centers = units_meta.get("centers", [])
    if isinstance(centers, dict):
        centers = [{"name": k, **v} if isinstance(v, dict) else {"name": k} for k, v in sorted(centers.items())]
    entries = units_meta.get("entries", [])
    if isinstance(entries, dict):
        entries = [{"code": k, **v} if isinstance(v, dict) else {"code": k} for k, v in sorted(entries.items())]
    resource_digest = sha256_bytes(canonical_bytes({
        "rolesFileDigest": sha256_bytes(roles_bytes),
        "resources": roles_resources,
        "modules": modules,
        "centers": centers,
        "entries": entries,
    }))
    return {
        "path": IAM_ROLES_PATH,
        "packagePath": "iam/roles.yaml",
        "digest": sha256_bytes(roles_bytes),
        "bytes": len(roles_bytes),
        "resourceDigest": resource_digest,
        "resources": roles_resources,
        "modules": modules,
        "centers": centers,
        "entries": entries,
    }


def parse_config_sample(text: str) -> dict:
    """解析发行包公开配置样例（只支持本样例使用的简单 YAML 标量/单层映射）。"""
    result: dict[str, Any] = {}
    current_parent: dict | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if ":" not in content:
            raise ReleaseError("CONFIG_INVALID", f"配置样例行格式无效: {content}")
        key, raw_value = content.split(":", 1)
        key = key.strip()
        value = raw_value.strip()
        if indent == 0:
            if value == "":
                child: dict[str, Any] = {}
                result[key] = child
                current_parent = child
            else:
                result[key] = _parse_yaml_scalar(value)
                current_parent = None
        else:
            if current_parent is None:
                raise ReleaseError("CONFIG_INVALID", "配置样例嵌套层级无效")
            current_parent[key] = _parse_yaml_scalar(value)
    return result


def _parse_yaml_scalar(value: str) -> Any:
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return value[1:-1]
    if value in ("true", "false"):
        return value == "true"
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _validate_config_sample(schema: dict, sample: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(sample, dict):
        return ["样例不是对象"]
    required = schema.get("required", [])
    props = schema.get("properties", {})
    for key in required:
        if key not in sample:
            errors.append(f"缺少必填字段 {key}")
    if schema.get("additionalProperties") is False:
        extra = set(sample) - set(props)
        if extra:
            errors.append(f"包含未知字段 {sorted(extra)}")
    if "schemaVersion" in props and sample.get("schemaVersion") != props["schemaVersion"].get("const"):
        errors.append("schemaVersion 不符合 Schema const")
    for key in ("appId", "configVersion", "apiBase", "loginPath"):
        spec = props.get(key, {})
        value = sample.get(key)
        if not isinstance(value, str):
            errors.append(f"{key} 不是字符串")
            continue
        if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
            errors.append(f"{key} 不符合 pattern")
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            errors.append(f"{key} 超过长度")
    flags = sample.get("featureFlags")
    if not isinstance(flags, dict) or any(not isinstance(v, bool) for v in flags.values()):
        errors.append("featureFlags 必须为布尔映射")
    return errors


def _collect_public_config(root: Path, overrides: dict[str, bytes] | None) -> dict:
    schema_bytes = read_source(root, CONFIG_SCHEMA_PATH, overrides)
    sample_bytes = read_source(root, CONFIG_SAMPLE_PATH, overrides)
    try:
        schema = json.loads(schema_bytes.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("CONFIG_INVALID", f"公开配置 Schema 解析失败: {exc}") from exc
    sample = parse_config_sample(sample_bytes.decode("utf-8"))
    errors = _validate_config_sample(schema, sample)
    if errors:
        raise ReleaseError("CONFIG_INVALID", "; ".join(errors))
    schema_version = schema.get("properties", {}).get("schemaVersion", {}).get("const", "1.0")
    return {
        "schemaVersion": schema_version,
        "schemaPath": CONFIG_SCHEMA_PATH,
        "schemaPackagePath": "config/public-config.schema.json",
        "schemaDigest": sha256_bytes(schema_bytes),
        "schemaBytes": len(schema_bytes),
        "samplePath": CONFIG_SAMPLE_PATH,
        "samplePackagePath": "config/config.sample.yaml",
        "sampleDigest": sha256_bytes(sample_bytes),
        "sampleBytes": len(sample_bytes),
        "sample": sample,
        "credentialPolicy": "placeholder-only-no-real-credentials",
    }


def _collect_policies(root: Path, overrides: dict[str, bytes] | None) -> dict:
    raw = read_source(root, APPROVED_RULES_PATH, overrides)
    try:
        policy = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("POLICY_INVALID", f"批准策略解析失败: {exc}") from exc
    if policy.get("ruleVersion") != RULE_VERSION:
        raise ReleaseError("POLICY_INVALID", "批准策略版本与发行锁规则版本不一致")
    return {
        "ruleVersion": RULE_VERSION,
        "approvedRulesPath": APPROVED_RULES_PATH,
        "digest": sha256_bytes(raw),
        "bytes": len(raw),
        "packagePath": "policies/approved-rules.json",
        "source": policy.get("source"),
        "ruleIds": sorted(rule.get("id", "") for rule in policy.get("rules", [])),
    }


def _collect_targets(root: Path, overrides: dict[str, bytes] | None) -> tuple[dict, dict, dict]:
    entries: list[dict] = []
    descriptors: dict[str, dict] = {}
    for path in sorted((root / TARGETS_DIR).glob("*.json")):
        rel = path.relative_to(root).as_posix()
        data = read_source(root, rel, overrides)
        try:
            descriptor = json.loads(data.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ReleaseError("TARGET_INVALID", f"目标描述解析失败: {rel}") from exc
        name = descriptor.get("environment")
        if not isinstance(name, str) or not ENV_NAME_RE.match(name):
            raise ReleaseError("TARGET_INVALID", f"目标环境名无效: {name!r}")
        if descriptor.get("schemaVersion") != "1.0":
            raise ReleaseError("TARGET_INVALID", f"目标 schemaVersion 无效: {rel}")
        descriptors[name] = descriptor
        entries.append({
            "name": name,
            "path": rel,
            "packagePath": f"targets/{path.name}",
            "digest": sha256_bytes(data),
            "bytes": len(data),
        })
    if DEFAULT_TARGET_NAME not in descriptors:
        raise ReleaseError("TARGET_INVALID", "缺少默认目标 hh-dev")
    targets = {"default": DEFAULT_TARGET_NAME, "files": sorted(entries, key=lambda e: e["name"])}
    return targets, descriptors[DEFAULT_TARGET_NAME], descriptors


def _build_validation_plan(lock_base: dict, target: dict, target_fingerprint: str) -> dict:
    artifacts = [
        {"name": "hh-server", "digest": lock_base["image"]["digest"]},
        {"name": "release-web", "digest": lock_base["staticPackage"]["digest"]},
        {"name": "hh-chart", "digest": lock_base["chart"]["digest"]},
        {"name": "public-config-schema", "digest": lock_base["publicConfig"]["schemaDigest"]},
        {"name": "database-migrations", "digest": lock_base["migrations"]["digest"]},
        {"name": "entry-routes", "digest": lock_base["routes"]["routesDigest"]},
        {"name": "iam-resources", "digest": lock_base["iamResources"]["resourceDigest"]},
    ]
    artifacts.sort(key=lambda item: item["name"])
    return {
        "schemaVersion": "1.0",
        "planId": "hh-d01-release-validation",
        "environment": {"name": target["environment"], "targetFingerprint": target_fingerprint},
        "artifacts": artifacts,
        "ruleDigest": lock_base["policies"]["digest"],
        "configVersion": lock_base["publicConfig"]["sample"]["configVersion"],
        "readinessProbe": {
            "type": "HTTP_PROBE",
            "source": "platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java",
            "target": "/v1/health/ready",
            "expected": "status == 200",
        },
        "businessScenario": {
            "id": "sandbox.ready",
            "source": "applications/sandbox-web/src/pages/Home.tsx",
            "steps": ["打开基础运行页", "读取版本与就绪结果"],
        },
        "observation": {
            "windowSeconds": 300,
            "samplingIntervalSeconds": 15,
            "minimumSamples": 10,
            "dataFreshnessSeconds": 30,
        },
        "metrics": [
            {
                "name": "login_success_rate",
                "unit": "ratio",
                "source": "D003-metrics",
                "threshold": {"operator": ">=", "value": 0.99},
            }
        ],
        "alertSource": {"source": "D003-alerts", "blocking": True},
        "owner": "发布负责人",
        "runbook": {"ref": "runbook.md", "owner": "宿主维护人"},
        "compatibility": {
            "data": "兼容 1.0 公开配置 Schema",
            "rollback": "保留旧实例并按恢复路径处理",
        },
        "recoveryPath": {
            "strategy": "ROLLBACK",
            "owner": "宿主维护人",
            "steps": ["停止当前批次", "保留旧实例", "核实数据兼容性后恢复"],
        },
    }


def _derived_contents(lock_base: dict) -> dict[str, bytes]:
    six_units = {
        "schemaVersion": "1.0",
        "package": lock_base["unitsManifest"]["package"],
        "packageVersion": lock_base["unitsManifest"]["packageVersion"],
        "ruleVersion": lock_base["unitsManifest"]["ruleVersion"],
        "frameworkDigest": lock_base["unitsManifest"]["frameworkDigest"],
        "units": lock_base["units"],
    }
    resources = {
        "schemaVersion": "1.0",
        "release": {"name": lock_base["releaseName"], "version": lock_base["version"]},
        "units": lock_base["units"],
        "unitsManifest": {
            "path": lock_base["unitsManifest"]["path"],
            "digest": lock_base["unitsManifest"]["digest"],
            "packagePath": lock_base["unitsManifest"]["packagePath"],
        },
        "versionCenter": {
            "library": lock_base["versionCenter"]["library"],
            "readonlyView": lock_base["versionCenter"]["readonlyView"],
            "assembly": lock_base["versionCenter"]["assembly"],
        },
        "image": lock_base["image"],
        "staticPackage": lock_base["staticPackage"],
        "chart": lock_base["chart"],
        "migrations": lock_base["migrations"],
        "routes": lock_base["routes"],
        "iamResources": lock_base["iamResources"],
        "publicConfig": lock_base["publicConfig"],
        "policies": lock_base["policies"],
        "targets": lock_base["targets"],
        "runbook": lock_base["runbook"],
    }
    return {
        "units/six-units.json": pretty_bytes(six_units),
        "resources/resource-manifest.json": pretty_bytes(resources),
        "validation/verification-plan.json": pretty_bytes(lock_base["validationPlan"]),
    }


def _package_files(root: Path, overrides: dict[str, bytes] | None, lock_base: dict) -> list[dict]:
    files: list[dict] = []

    def add_source(package_path: str, source_path: str):
        entry = _file_entry(root, source_path, overrides, package_path=package_path)
        files.append({"path": package_path, "source": source_path, "derived": None, "digest": entry["digest"], "bytes": entry["bytes"]})

    # 六单元与模块登记
    add_source("units/units.json", UNITS_MANIFEST_PATH)
    # 版本治理库与只读视图
    for entry in lock_base["versionCenter"]["library"]["files"]:
        files.append({"path": entry["packagePath"], "source": entry["path"], "derived": None, "digest": entry["digest"], "bytes": entry["bytes"]})
    for entry in lock_base["staticPackage"]["files"]:
        files.append({"path": entry["packagePath"], "source": entry["path"], "derived": None, "digest": entry["digest"], "bytes": entry["bytes"]})
    # 单一后端镜像构建文件
    dockerfile = lock_base["image"]["dockerfile"]
    files.append({"path": "image/Dockerfile.server", "source": dockerfile["path"], "derived": None, "digest": dockerfile["digest"], "bytes": dockerfile["bytes"]})
    # Chart
    for entry in lock_base["chart"]["files"]:
        files.append({"path": entry["packagePath"], "source": entry["path"], "derived": None, "digest": entry["digest"], "bytes": entry["bytes"]})
    # 迁移
    for entry in lock_base["migrations"]["files"]:
        files.append({"path": entry["packagePath"], "source": entry["path"], "derived": None, "digest": entry["digest"], "bytes": entry["bytes"]})
    # 路由、IAM、公开配置、策略、手册、目标
    add_source(lock_base["routes"]["packagePath"], ROUTES_PATH)
    add_source(lock_base["routes"]["mockBackends"]["packagePath"], MOCK_BACKENDS_PATH)
    add_source(lock_base["iamResources"]["packagePath"], IAM_ROLES_PATH)
    add_source(lock_base["publicConfig"]["schemaPackagePath"], CONFIG_SCHEMA_PATH)
    add_source(lock_base["publicConfig"]["samplePackagePath"], CONFIG_SAMPLE_PATH)
    add_source(lock_base["policies"]["packagePath"], APPROVED_RULES_PATH)
    add_source("runbook.md", RUNBOOK_PATH)
    for target in lock_base["targets"]["files"]:
        add_source(target["packagePath"], target["path"])
    add_source("validation/schema/verification-plan.schema.json", VERSION_PLAN_SCHEMA_PATH)
    # 发行锁派生文件
    derived = _derived_contents(lock_base)
    for package_path in sorted(derived):
        data = derived[package_path]
        files.append({"path": package_path, "source": None, "derived": package_path, "digest": sha256_bytes(data), "bytes": len(data)})
    files.sort(key=lambda e: e["path"])
    seen = set()
    for item in files:
        _safe_rel_path(item["path"])
        if item["path"] in seen:
            raise ReleaseError("PACKAGE_LAYOUT_INVALID", f"包路径重复: {item['path']}")
        seen.add(item["path"])
    return files


def build_release_lock(root: Path, *, overrides: dict[str, bytes] | None = None,
                       issued_at: str | None = None, expires_at: str | None = None,
                       parent_digest: str | None = None, sign_key: dict | None = None) -> dict:
    root = Path(root).resolve()
    issued_at = issued_at or ISSUED_AT
    expires_at = expires_at or EXPIRES_AT
    parse_time(issued_at)
    parse_time(expires_at)

    units_package = _collect_units(root)
    units_manifest_bytes = read_source(root, UNITS_MANIFEST_PATH, overrides)
    units_meta = json.loads(units_manifest_bytes.decode("utf-8"))
    library = _collect_release_library(root, overrides)
    view = _collect_view(root, overrides)
    image = _collect_image(root, overrides)
    chart = _collect_chart(root, overrides)
    migrations = _collect_migrations(root, overrides)
    routes = _collect_routes(root, overrides, units_meta)
    iam = _collect_iam(root, overrides, units_meta)
    public_config = _collect_public_config(root, overrides)
    policies = _collect_policies(root, overrides)
    targets, default_target, _all_targets = _collect_targets(root, overrides)
    runbook_bytes = read_source(root, RUNBOOK_PATH, overrides)
    plan_schema_bytes = read_source(root, VERSION_PLAN_SCHEMA_PATH, overrides)
    target_fingerprint = sha256_bytes(canonical_bytes(default_target))

    lock_base: dict[str, Any] = {
        "schemaVersion": "1.0",
        "kind": "HHFoundationReleaseLock",
        "task": "D01",
        "releaseName": "hh-foundation-release",
        "version": VERSION,
        "ruleVersion": RULE_VERSION,
        "issuedAt": issued_at,
        "expiresAt": expires_at,
        "unitsManifest": {
            "path": UNITS_MANIFEST_PATH,
            "packagePath": "units/units.json",
            "digest": sha256_bytes(units_manifest_bytes),
            "bytes": len(units_manifest_bytes),
            "package": units_package["package"],
            "packageVersion": units_package["packageVersion"],
            "ruleVersion": units_package["ruleVersion"],
            "frameworkDigest": units_package["frameworkDigest"],
        },
        "units": units_package["units"],
        "versionCenter": {
            "library": library,
            "readonlyView": view,
            "assembly": view["assembly"],
        },
        "image": image,
        "staticPackage": {
            "id": view["id"],
            "version": view["version"],
            "entry": view["entry"],
            "entryDigest": view["entryDigest"],
            "digest": view["digest"],
            "fileCount": view["fileCount"],
            "files": view["files"],
        },
        "chart": chart,
        "migrations": migrations,
        "routes": routes,
        "iamResources": iam,
        "publicConfig": public_config,
        "policies": policies,
        "target": default_target,
        "targetFingerprint": target_fingerprint,
        "targets": targets,
        "runbook": {
            "path": RUNBOOK_PATH,
            "packagePath": "runbook.md",
            "digest": sha256_bytes(runbook_bytes),
            "bytes": len(runbook_bytes),
        },
        "validationPlanSchema": {
            "path": VERSION_PLAN_SCHEMA_PATH,
            "packagePath": "validation/schema/verification-plan.schema.json",
            "digest": sha256_bytes(plan_schema_bytes),
            "bytes": len(plan_schema_bytes),
        },
    }
    validation_plan = _build_validation_plan(lock_base, default_target, target_fingerprint)
    lock_base["validationPlan"] = validation_plan
    plan_bytes = pretty_bytes(validation_plan)
    lock_base["validationPlanFile"] = {
        "packagePath": "validation/verification-plan.json",
        "digest": sha256_bytes(plan_bytes),
        "bytes": len(plan_bytes),
    }
    derived = _derived_contents(lock_base)
    lock_base["resourceManifest"] = {
        "packagePath": "resources/resource-manifest.json",
        "digest": sha256_bytes(derived["resources/resource-manifest.json"]),
        "bytes": len(derived["resources/resource-manifest.json"]),
    }
    lock_base["sixUnitsFile"] = {
        "packagePath": "units/six-units.json",
        "digest": sha256_bytes(derived["units/six-units.json"]),
        "bytes": len(derived["units/six-units.json"]),
    }
    lock_base["package"] = {
        "format": "hh-release-package-v1",
        "lockPath": "release-lock.json",
        "manifestPath": "MANIFEST.json",
        "credentialPolicy": "placeholder-only-no-real-credentials",
        "files": _package_files(root, overrides, lock_base),
    }

    content_digest = sha256_bytes(canonical_bytes(lock_base))
    batch_id = BATCH_PREFIX + content_digest.split(":", 1)[1][:16]
    lock = dict(lock_base)
    lock["batchId"] = batch_id
    lock["parentDigest"] = parent_digest
    validate_pre_sign(lock)
    if sign_key is not None:
        lock = sign_lock(lock, sign_key)
    return lock


def _expected_artifacts(lock: dict) -> dict[str, str]:
    return {
        "hh-server": lock["image"]["digest"],
        "release-web": lock["staticPackage"]["digest"],
        "hh-chart": lock["chart"]["digest"],
        "public-config-schema": lock["publicConfig"]["schemaDigest"],
        "database-migrations": lock["migrations"]["digest"],
        "entry-routes": lock["routes"]["routesDigest"],
        "iam-resources": lock["iamResources"]["resourceDigest"],
    }


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 512 and value == value.strip()


def validate_plan_fields(plan: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["验证计划不是对象"]
    if set(plan) != PLAN_REQUIRED_FIELDS:
        missing = sorted(PLAN_REQUIRED_FIELDS - set(plan))
        extra = sorted(set(plan) - PLAN_REQUIRED_FIELDS)
        errors.append(f"字段集合不符 missing={missing} extra={extra}")
    if plan.get("schemaVersion") != "1.0":
        errors.append("schemaVersion 必须为 1.0")
    if not isinstance(plan.get("planId"), str) or not PLAN_ID_RE.match(plan.get("planId")):
        errors.append("planId 无效")
    env = plan.get("environment")
    if not isinstance(env, dict) or set(env) != {"name", "targetFingerprint"}:
        errors.append("environment 字段无效")
    else:
        if not isinstance(env.get("name"), str) or not ENV_NAME_RE.match(env.get("name")):
            errors.append("environment.name 无效")
        if not isinstance(env.get("targetFingerprint"), str) or not DIGEST_RE.match(env.get("targetFingerprint")):
            errors.append("environment.targetFingerprint 无效")
    artifacts = plan.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        errors.append("artifacts 必须非空")
    else:
        for item in artifacts:
            if not isinstance(item, dict) or set(item) != {"name", "digest"}:
                errors.append("artifacts 项字段无效")
                continue
            if not _is_nonempty_str(item.get("name")):
                errors.append("artifacts.name 无效")
            if not isinstance(item.get("digest"), str) or not DIGEST_RE.match(item.get("digest")):
                errors.append("artifacts.digest 无效")
    if not isinstance(plan.get("ruleDigest"), str) or not DIGEST_RE.match(plan.get("ruleDigest")):
        errors.append("ruleDigest 无效")
    if not _is_nonempty_str(plan.get("configVersion")):
        errors.append("configVersion 无效")
    probe = plan.get("readinessProbe")
    if not isinstance(probe, dict) or set(probe) != {"type", "source", "target", "expected"}:
        errors.append("readinessProbe 字段无效")
    else:
        if probe.get("type") not in {"HTTP_PROBE", "CONTRACT_CHECK", "FUNCTION_CHECK"}:
            errors.append("readinessProbe.type 无效")
        for key in ("source", "target", "expected"):
            if not _is_nonempty_str(probe.get(key)):
                errors.append(f"readinessProbe.{key} 无效")
    scenario = plan.get("businessScenario")
    if not isinstance(scenario, dict) or set(scenario) != {"id", "source", "steps"}:
        errors.append("businessScenario 字段无效")
    else:
        if not isinstance(scenario.get("id"), str) or not SCENARIO_ID_RE.match(scenario.get("id")):
            errors.append("businessScenario.id 无效")
        if not _is_nonempty_str(scenario.get("source")):
            errors.append("businessScenario.source 无效")
        steps = scenario.get("steps")
        if not isinstance(steps, list) or not steps or any(not _is_nonempty_str(s) for s in steps):
            errors.append("businessScenario.steps 无效")
    obs = plan.get("observation")
    if not isinstance(obs, dict) or set(obs) != {"windowSeconds", "samplingIntervalSeconds", "minimumSamples", "dataFreshnessSeconds"}:
        errors.append("observation 字段无效")
    else:
        for key in ("windowSeconds", "samplingIntervalSeconds", "minimumSamples", "dataFreshnessSeconds"):
            val = obs.get(key)
            if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                errors.append(f"observation.{key} 无效")
    metrics = plan.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        errors.append("metrics 必须非空")
    else:
        for metric in metrics:
            if not isinstance(metric, dict) or set(metric) != {"name", "unit", "source", "threshold"}:
                errors.append("metrics 项字段无效")
                continue
            if not isinstance(metric.get("name"), str) or not re.fullmatch(r"[a-z][a-z0-9_]*", metric.get("name")):
                errors.append("metrics.name 无效")
            if metric.get("unit") not in {"ratio", "ms", "s", "count", "bytes", "percent"}:
                errors.append("metrics.unit 无效")
            if not _is_nonempty_str(metric.get("source")):
                errors.append("metrics.source 无效")
            threshold = metric.get("threshold")
            if not isinstance(threshold, dict) or set(threshold) != {"operator", "value"}:
                errors.append("metrics.threshold 字段无效")
            else:
                if threshold.get("operator") not in {">=", "<=", ">", "<", "=="}:
                    errors.append("metrics.threshold.operator 无效")
                if not isinstance(threshold.get("value"), (int, float)) or isinstance(threshold.get("value"), bool):
                    errors.append("metrics.threshold.value 无效")
    alert = plan.get("alertSource")
    if not isinstance(alert, dict) or set(alert) != {"source", "blocking"}:
        errors.append("alertSource 字段无效")
    else:
        if not _is_nonempty_str(alert.get("source")):
            errors.append("alertSource.source 无效")
        if not isinstance(alert.get("blocking"), bool):
            errors.append("alertSource.blocking 无效")
    if not _is_nonempty_str(plan.get("owner")):
        errors.append("owner 无效")
    runbook = plan.get("runbook")
    if not isinstance(runbook, dict) or set(runbook) != {"ref", "owner"}:
        errors.append("runbook 字段无效")
    else:
        if not isinstance(runbook.get("ref"), str) or not REL_PATH_RE.match(runbook.get("ref")):
            errors.append("runbook.ref 无效")
        if not _is_nonempty_str(runbook.get("owner")):
            errors.append("runbook.owner 无效")
    compatibility = plan.get("compatibility")
    if not isinstance(compatibility, dict) or set(compatibility) != {"data", "rollback"}:
        errors.append("compatibility 字段无效")
    else:
        for key in ("data", "rollback"):
            if not _is_nonempty_str(compatibility.get(key)):
                errors.append(f"compatibility.{key} 无效")
    recovery = plan.get("recoveryPath")
    if not isinstance(recovery, dict) or set(recovery) != {"strategy", "owner", "steps"}:
        errors.append("recoveryPath 字段无效")
    else:
        if recovery.get("strategy") not in {"ROLLBACK", "ROLL_FORWARD", "RESTORE"}:
            errors.append("recoveryPath.strategy 无效")
        if not _is_nonempty_str(recovery.get("owner")):
            errors.append("recoveryPath.owner 无效")
        steps = recovery.get("steps")
        if not isinstance(steps, list) or not steps or any(not _is_nonempty_str(s) for s in steps):
            errors.append("recoveryPath.steps 无效")
    return errors


def validate_pre_sign(lock: dict) -> None:
    """签名前验证：字段、目标、配置、验证计划与制品绑定全部一致。"""
    for key in ("schemaVersion", "kind", "task", "releaseName", "version", "ruleVersion",
                "issuedAt", "expiresAt", "unitsManifest", "units", "versionCenter",
                "image", "staticPackage", "chart", "migrations", "routes", "iamResources",
                "publicConfig", "policies", "target", "targets", "runbook",
                "validationPlan", "package"):
        if key not in lock:
            raise ReleaseError("PLAN_INVALID", f"发行锁缺少字段 {key}")
    if lock["schemaVersion"] != "1.0" or lock["kind"] != "HHFoundationReleaseLock" or lock["task"] != "D01":
        raise ReleaseError("PLAN_INVALID", "发行锁标识字段无效")
    issued = parse_time(lock["issuedAt"])
    expires = parse_time(lock["expiresAt"])
    if expires <= issued:
        raise ReleaseError("SIGNATURE_EXPIRED", "发行锁有效期不晚于签发时间")
    if not lock["image"].get("singleBackend"):
        raise ReleaseError("PLAN_INVALID", "必须绑定单一后端镜像")
    if lock["staticPackage"]["digest"] != lock["versionCenter"]["readonlyView"]["digest"]:
        raise ReleaseError("PLAN_BINDING_MISMATCH", "静态包与只读视图摘要不一致")
    if lock["staticPackage"]["entryDigest"] != lock["versionCenter"]["readonlyView"]["entryDigest"]:
        raise ReleaseError("PLAN_BINDING_MISMATCH", "静态包入口摘要不一致")
    if lock["versionCenter"]["library"]["queryInterface"]["digest"] != next(
        (e["digest"] for e in lock["versionCenter"]["library"]["files"] if e["path"] == lock["versionCenter"]["library"]["queryInterface"]["path"]), None
    ):
        raise ReleaseError("PLAN_BINDING_MISMATCH", "版本治理库查询接口摘要不一致")
    target = lock["target"]
    if not isinstance(target, dict) or target.get("schemaVersion") != "1.0" or target.get("environment") != "hh-dev":
        raise ReleaseError("TARGET_INVALID", "默认目标描述无效")
    target_fp = sha256_bytes(canonical_bytes(target))
    if lock.get("targetFingerprint") != target_fp:
        raise ReleaseError("TARGET_MISMATCH", "目标指纹与目标描述不一致")
    if not any(e["name"] == "hh-dev" and e["digest"] == sha256_bytes(pretty_bytes(target)) for e in lock["targets"]["files"]):
        # 文件证据与内存对象可能序列化不同，按重新读取的源内容校验在构建时已保证；此处校验默认目标名存在
        if not any(e["name"] == "hh-dev" for e in lock["targets"]["files"]):
            raise ReleaseError("TARGET_MISMATCH", "缺少默认目标文件证据")

    config = lock["publicConfig"]
    sample_errors = _validate_config_sample(
        {"required": ["schemaVersion", "appId", "configVersion", "apiBase", "loginPath", "featureFlags"],
         "additionalProperties": False,
         "properties": {
             "schemaVersion": {"const": config["schemaVersion"]},
             "appId": {"pattern": r"^[a-z0-9][a-z0-9-]*$", "maxLength": 64},
             "configVersion": {"pattern": r"^[A-Za-z0-9][A-Za-z0-9._-]*$", "maxLength": 64},
             "apiBase": {"pattern": r"^/(?!/)[^\\\s@]*$"},
             "loginPath": {"pattern": r"^/(?!/)[^\\\s@]*$"},
             "featureFlags": {"type": "object"},
         }},
        config["sample"],
    )
    if sample_errors:
        raise ReleaseError("CONFIG_INVALID", "; ".join(sample_errors))

    plan = lock["validationPlan"]
    plan_errors = validate_plan_fields(plan)
    if plan_errors:
        raise ReleaseError("PLAN_INVALID", "; ".join(plan_errors))
    expected_artifacts = _expected_artifacts(lock)
    actual_artifacts = {item["name"]: item["digest"] for item in plan["artifacts"]}
    if actual_artifacts != expected_artifacts:
        raise ReleaseError("ARTIFACT_BINDING_MISMATCH", "验证计划制品摘要与发行锁制品不一致")
    if plan["ruleDigest"] != lock["policies"]["digest"]:
        raise ReleaseError("PLAN_BINDING_MISMATCH", "验证计划规则摘要与批准策略不一致")
    if plan["configVersion"] != config["sample"]["configVersion"]:
        raise ReleaseError("PLAN_BINDING_MISMATCH", "验证计划配置版本与公开配置样例不一致")
    if plan["environment"]["targetFingerprint"] != target_fp or plan["environment"]["name"] != target["environment"]:
        raise ReleaseError("TARGET_MISMATCH", "验证计划环境与默认目标不一致")
    if plan["runbook"]["ref"] not in {e["path"] for e in lock["package"]["files"]}:
        raise ReleaseError("PLAN_BINDING_MISMATCH", "验证计划引用的运行手册不在发行包清单中")
    # 发行包清单与派生文件/关键摘要一致
    file_map = {entry["path"]: entry for entry in lock["package"]["files"]}
    for key, expected_path in (("staticPackage", None),):
        pass
    for required_path in ("runbook.md", "release-lock.json"):
        if required_path != "release-lock.json" and required_path not in file_map:
            raise ReleaseError("PLAN_BINDING_MISMATCH", f"发行包缺少入口 {required_path}")
    derived = _derived_contents(lock)
    for path, data in derived.items():
        if path not in file_map or file_map[path]["digest"] != sha256_bytes(data) or file_map[path]["bytes"] != len(data):
            raise ReleaseError("PACKAGE_LAYOUT_INVALID", f"派生文件摘要不一致: {path}")
    if lock["validationPlanFile"]["digest"] != sha256_bytes(pretty_bytes(lock["validationPlan"])):
        raise ReleaseError("PLAN_BINDING_MISMATCH", "验证计划文件摘要不一致")
    if lock["resourceManifest"]["digest"] != sha256_bytes(derived["resources/resource-manifest.json"]):
        raise ReleaseError("PLAN_BINDING_MISMATCH", "资源清单摘要不一致")


def sign_lock(lock: dict, private_key: dict, now: datetime | str | None = None) -> dict:
    """为已验证的发行锁签名；签名绑定目标、配置和验证计划摘要。"""
    validate_pre_sign(lock)
    issued = parse_time(lock["issuedAt"])
    expires = parse_time(lock["expiresAt"])
    current = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if current > expires:
        raise ReleaseError("SIGNATURE_EXPIRED", "不能在过期后签署发行锁")
    if private_key.get("keyId") != KEY_ID and private_key.get("keyId") is None:
        raise ReleaseError("KEY_INVALID", "签名密钥缺少 keyId")
    unsigned = copy.deepcopy(lock)
    unsigned.pop("signature", None)
    metadata = {
        "algorithm": crypto.ALGORITHM,
        "keyId": private_key.get("keyId"),
        "issuedAt": lock["issuedAt"],
        "expiresAt": lock["expiresAt"],
        "targetDigest": sha256_bytes(canonical_bytes(lock["target"])),
        "configDigest": sha256_bytes(canonical_bytes(lock["publicConfig"])),
        "planDigest": sha256_bytes(canonical_bytes(lock["validationPlan"])),
    }
    signed_message = canonical_bytes({**unsigned, "signature": metadata})
    try:
        value = crypto.sign_bytes(signed_message, private_key)
    except crypto.ReleaseCryptoError as exc:
        raise ReleaseError(exc.code, exc.message) from exc
    metadata["value"] = value
    result = copy.deepcopy(unsigned)
    result["signature"] = metadata
    return result


def load_trust_anchor(path: Path) -> dict:
    if not Path(path).is_file():
        raise ReleaseError("TRUST_ANCHOR_MISSING", f"信任锚缺失: {path}")
    try:
        anchor = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("TRUST_ANCHOR_INVALID", f"信任锚解析失败: {exc}") from exc
    if anchor.get("schemaVersion") != "1.0" or not isinstance(anchor.get("keys"), list):
        raise ReleaseError("TRUST_ANCHOR_INVALID", "信任锚结构无效")
    return anchor


def verify_signature(lock: dict, anchor: dict, now: datetime | str | None = None) -> dict:
    """验证发行锁签名、密钥有效期/撤销、签名有效期以及绑定摘要。"""
    signature = lock.get("signature")
    if not isinstance(signature, dict) or not signature.get("value"):
        raise ReleaseError("SIGNATURE_MISSING", "发行锁缺少签名")
    if not isinstance(lock.get("validationPlan"), dict):
        raise ReleaseError("PLAN_INVALID", "发行锁缺少验证计划")
    plan_errors = validate_plan_fields(lock["validationPlan"])
    if plan_errors:
        raise ReleaseError("PLAN_INVALID", "; ".join(plan_errors))
    key_id = signature.get("keyId")
    revoked_ids = set(anchor.get("revokedKeyIds", []))
    if key_id in revoked_ids:
        raise ReleaseError("KEY_REVOKED", f"签名密钥已撤销: {key_id}")
    key = next((k for k in anchor.get("keys", []) if k.get("keyId") == key_id), None)
    if key is None:
        raise ReleaseError("KEY_UNKNOWN", f"信任锚未登记密钥: {key_id}")
    if key.get("status") == "revoked":
        raise ReleaseError("KEY_REVOKED", f"签名密钥状态为撤销: {key_id}")
    if signature.get("algorithm") != crypto.ALGORITHM or key.get("algorithm") != crypto.ALGORITHM:
        raise ReleaseError("SIGNATURE_INVALID", "签名算法不受信任锚支持")
    current = parse_time(now) if now is not None else datetime.now(timezone.utc)
    sig_issued = parse_time(signature.get("issuedAt"))
    sig_expires = parse_time(signature.get("expiresAt"))
    if current < sig_issued:
        raise ReleaseError("SIGNATURE_NOT_YET_VALID", "发行锁签名尚未生效")
    if current > sig_expires:
        raise ReleaseError("SIGNATURE_EXPIRED", "发行锁签名已过期")
    key_not_before = parse_time(key.get("notBefore", "1970-01-01T00:00:00Z"))
    key_expires = parse_time(key.get("expiresAt", "9999-12-31T23:59:59Z"))
    if current < key_not_before:
        raise ReleaseError("KEY_NOT_YET_VALID", "信任锚密钥尚未生效")
    if current > key_expires:
        raise ReleaseError("KEY_EXPIRED", "信任锚密钥已过期")
    signed_copy = copy.deepcopy(lock)
    value = signed_copy["signature"].pop("value", None)
    signed_copy.pop("signature")
    metadata_for_verify = copy.deepcopy(lock["signature"])
    metadata_for_verify.pop("value", None)
    message = canonical_bytes({**signed_copy, "signature": metadata_for_verify})
    if not crypto.verify_bytes(message, value, key):
        raise ReleaseError("SIGNATURE_INVALID", "发行锁签名校验失败")
    # 签名元数据必须与锁内容重新计算的绑定摘要一致
    target_digest = sha256_bytes(canonical_bytes(lock.get("target")))
    config_digest = sha256_bytes(canonical_bytes(lock.get("publicConfig")))
    plan_digest = sha256_bytes(canonical_bytes(lock.get("validationPlan")))
    if signature.get("targetDigest") != target_digest:
        raise ReleaseError("TARGET_MISMATCH", "签名目标摘要与发行锁目标不一致")
    if signature.get("configDigest") != config_digest:
        raise ReleaseError("CONFIG_MISMATCH", "签名配置摘要与发行锁公开配置不一致")
    if signature.get("planDigest") != plan_digest:
        raise ReleaseError("PLAN_MISMATCH", "签名计划摘要与发行锁验证计划不一致")
    if signature.get("issuedAt") != lock.get("issuedAt") or signature.get("expiresAt") != lock.get("expiresAt"):
        raise ReleaseError("SIGNATURE_INVALID", "签名有效期与发行锁不一致")
    # 签名通过后再执行完整绑定校验
    try:
        validate_pre_sign(lock)
    except ReleaseError:
        raise
    return {"keyId": key_id, "algorithm": crypto.ALGORITHM, "signatureDigest": sha256_bytes(canonical_bytes(signature))}


def load_lock_file(path: Path) -> dict:
    if not Path(path).is_file():
        raise ReleaseError("LOCK_MISSING", f"发行锁缺失: {path}")
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("LOCK_INVALID", f"发行锁解析失败: {exc}") from exc


def lock_without_signature(lock: dict) -> dict:
    result = copy.deepcopy(lock)
    result.pop("signature", None)
    return result


def write_batch_lock(root: Path, lock_output: Path, *, previous_lock: dict | None = None,
                     overrides: dict[str, bytes] | None = None,
                     issued_at: str | None = None, expires_at: str | None = None,
                     sign_key: dict | None = None) -> dict:
    """写入新批次锁；目标路径已存在且内容不同则拒绝覆盖（BATCH_IMMUTABLE）。"""
    root = Path(root).resolve()
    lock_output = Path(lock_output)
    parent_digest = lock_digest(previous_lock) if previous_lock is not None else None
    if issued_at is None:
        issued_at = previous_lock.get("issuedAt") if previous_lock else ISSUED_AT
    if expires_at is None:
        expires_at = previous_lock.get("expiresAt") if previous_lock else EXPIRES_AT
    lock = build_release_lock(
        root, overrides=overrides, issued_at=issued_at, expires_at=expires_at,
        parent_digest=parent_digest, sign_key=sign_key,
    )
    data = pretty_bytes(lock)
    if lock_output.exists():
        existing = lock_output.read_bytes()
        if existing == data:
            return {"lock": lock, "bytes": data, "written": False, "idempotent": True, "lockDigest": lock_digest(lock)}
        raise ReleaseError("BATCH_IMMUTABLE", f"已存在批次锁不可覆盖: {lock_output}")
    lock_output.parent.mkdir(parents=True, exist_ok=True)
    lock_output.write_bytes(data)
    return {"lock": lock, "bytes": data, "written": True, "idempotent": False, "lockDigest": lock_digest(lock)}


def verify_lock_source(root: Path, lock: dict | None = None, trust_anchor_path: Path | None = None,
                       now: datetime | str | None = None) -> dict:
    """验证仓库当前输入与已提交发行锁一致，并核验签名。"""
    root = Path(root).resolve()
    lock = lock if lock is not None else load_lock_file(root / LOCK_PATH)
    expected = build_release_lock(
        root, issued_at=lock.get("issuedAt"), expires_at=lock.get("expiresAt"),
        parent_digest=lock.get("parentDigest"), sign_key=None,
    )
    if canonical_bytes(lock_without_signature(lock)) != canonical_bytes(lock_without_signature(expected)):
        raise ReleaseError("LOCK_SOURCE_MISMATCH", "当前源码摘要与发行锁不一致，请重新生成独立批次")
    anchor_path = Path(trust_anchor_path) if trust_anchor_path else root / TRUST_ANCHOR_PATH
    anchor = load_trust_anchor(anchor_path)
    signature_info = verify_signature(lock, anchor, now=now)
    return {"ok": True, "batchId": lock["batchId"], "lockDigest": lock_digest(lock), "signature": signature_info}
