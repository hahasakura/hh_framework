"""F06 manifest validation helpers.

Pure read-only validation for platform.yaml, hh-module.json, workspace.yaml,
workspace.lock.json and verification plans. JSON Schema enforces the versioned
shape; semantic layers add cross-field, path, graph, secret and digest checks.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

SCHEMA_DIR = Path(__file__).resolve().parent
SCHEMA_FILES = {
    "module": "hh-module.schema.json",
    "platform": "platform.schema.json",
    "workspace": "workspace.schema.json",
    "workspace-lock": "workspace-lock.schema.json",
    "verification-plan": "verification-plan.schema.json",
}
RUNTIME_CONFIG_SCHEMA = "foundation/web/core/schema/runtime-config.schema.json"
RUNTIME_CONFIG_ID = "urn:hh:web:runtime-config:1.0"
SKIP_SCAN_DIRS = {
    "node_modules", ".git", ".hh-tmp", "dist", ".umi", ".umi-production",
    "coverage", ".hh-evidence", "__pycache__",
}
SECRET_KEY_RE = re.compile(
    r"(?i)(password|passwd|secret|token|apikey|api_key|private_key|credential)"
)
SECRET_VALUE_RES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pous]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\bpassword\s*[:=]\s*\S+"),
    re.compile(r"\b(?:postgres(?:ql)?|mysql|redis|amqp)://[^/\s:@]+:[^/\s@]+@"),
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def load_structured(path: Path) -> Any:
    text = path.read_text("utf8")
    if path.suffix in (".yaml", ".yml"):
        return yaml.safe_load(text)
    return json.loads(text)


def json_path(parts) -> str:
    out = "$"
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        elif isinstance(part, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
            out += f".{part}"
        else:
            out += "[" + json.dumps(str(part), ensure_ascii=False) + "]"
    return out


def _error(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def schema_errors(kind: str, data: Any) -> list[dict]:
    schema = json.loads((SCHEMA_DIR / SCHEMA_FILES[kind]).read_text("utf8"))
    validator = Draft202012Validator(schema)
    errors = []
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        parts = list(error.absolute_path)
        code = "SCHEMA_INVALID"
        if error.validator == "required":
            match = re.search(r"'([^']+)' is a required property", error.message)
            if match:
                parts = parts + [match.group(1)]
            code = "SCHEMA_REQUIRED"
        elif error.validator == "additionalProperties":
            code = "SCHEMA_ADDITIONAL_PROPERTY"
        elif error.validator in ("type", "enum", "const", "pattern", "minItems", "uniqueItems", "minimum", "maximum"):
            code = "SCHEMA_" + error.validator.upper()
        errors.append(_error(code, json_path(parts), error.message))
    return errors


def scan_secrets(value: Any, path: str = "$") -> list[dict]:
    errors = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(key)) else f"{path}[{json.dumps(str(key))}]"
            if SECRET_KEY_RE.search(str(key)):
                errors.append(_error("PLAINTEXT_CREDENTIAL", child_path,
                                     f"字段名疑似凭据，禁止明文凭据：{key}"))
            elif isinstance(child, str) and any(pattern.search(child) for pattern in SECRET_VALUE_RES):
                errors.append(_error("PLAINTEXT_CREDENTIAL", child_path,
                                     "值疑似明文凭据，禁止写入清单"))
            else:
                errors.extend(scan_secrets(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            errors.extend(scan_secrets(child, f"{path}[{index}]"))
    return errors


def _is_absolute(value: str) -> bool:
    return value.startswith("/") or value.startswith("\\\\") or bool(re.match(r"^[A-Za-z]:", value)) or "\\" in value


def _has_traversal(value: str) -> bool:
    parts = value.replace("\\", "/").split("/")
    return ".." in parts or value.startswith("~") or "://" in value


def check_rel_path(value: Any, path: str, errors: list[dict], *, allow_empty: bool = False) -> bool:
    if not isinstance(value, str) or (not value and not allow_empty):
        errors.append(_error("INVALID_PATH", path, "路径必须是非空相对路径"))
        return False
    if _is_absolute(value):
        errors.append(_error("ABSOLUTE_PATH", path, f"不允许绝对路径或反斜杠路径：{value}"))
        return False
    if _has_traversal(value):
        errors.append(_error("OUT_OF_BOUNDS_REFERENCE", path, f"路径越界或含遍历段：{value}"))
        return False
    if not re.fullmatch(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*/?", value):
        errors.append(_error("INVALID_PATH", path, f"路径格式非法：{value}"))
        return False
    return True


def _norm(value: str) -> str:
    value = value.rstrip("/")
    return value or "."


def within(child: str, parents: list[str]) -> bool:
    child_n = _norm(child) + "/"
    for parent in parents:
        parent_n = _norm(parent).rstrip("/") + "/"
        if parent.strip() == "" or child_n.startswith(parent_n) or _norm(child) == _norm(parent):
            return True
    return False


def path_overlap(a: str, b: str) -> bool:
    a_n = _norm(a).rstrip("/") + "/"
    b_n = _norm(b).rstrip("/") + "/"
    return a_n.startswith(b_n) or b_n.startswith(a_n)


def _file_under_root(root: Path, rel: str) -> tuple[bool, str]:
    candidate = (root / rel).resolve()
    root_resolved = root.resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        return False, "OUT_OF_BOUNDS_REFERENCE"
    if not candidate.is_file():
        return False, "MISSING_RESOURCE"
    return True, ""


def _check_existing_file(root: Path, rel: str, path: str, errors: list[dict]) -> None:
    if not isinstance(rel, str) or _is_absolute(rel) or _has_traversal(rel):
        return
    exists, code = _file_under_root(root, rel)
    if not exists:
        errors.append(_error(code, path, f"引用文件不存在或越界：{rel}"))


def validate_runtime_config_reference(ref: Any, path: str, root: Path,
                                      errors: list[dict], *, scan_definitions: bool = True) -> None:
    if not isinstance(ref, dict):
        errors.append(_error("RUNTIME_CONFIG_REFERENCE_INVALID", path, "缺少运行配置引用"))
        return
    schema_ref = ref.get("schemaRef")
    if schema_ref != RUNTIME_CONFIG_SCHEMA:
        errors.append(_error("RUNTIME_CONFIG_REFERENCE_INVALID", f"{path}.schemaRef",
                             f"运行配置 Schema 必须唯一定位到 {RUNTIME_CONFIG_SCHEMA}"))
    if ref.get("schemaId") != RUNTIME_CONFIG_ID:
        errors.append(_error("RUNTIME_CONFIG_REFERENCE_INVALID", f"{path}.schemaId",
                             f"运行配置 Schema 标识必须为 {RUNTIME_CONFIG_ID}"))
    expected = root / RUNTIME_CONFIG_SCHEMA
    if not expected.is_file():
        errors.append(_error("MISSING_RESOURCE", f"{path}.schemaRef",
                             f"缺少公开运行配置 Schema：{RUNTIME_CONFIG_SCHEMA}"))
        return
    if scan_definitions:
        definitions = []
        for current, dirs, names in __import__("os").walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_SCAN_DIRS and not d.startswith(".hh-")]
            for name in names:
                if not name.endswith(".json"):
                    continue
                file = Path(current) / name
                try:
                    content = json.loads(file.read_text("utf8"))
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(content, dict) and content.get("$id") == RUNTIME_CONFIG_ID:
                    definitions.append(file.relative_to(root).as_posix())
        unexpected = sorted(p for p in definitions if p != RUNTIME_CONFIG_SCHEMA)
        if len(definitions) != 1 or unexpected:
            errors.append(_error("DUPLICATE_RUNTIME_CONFIG_SCHEMA",
                                 f"{path}.schemaRef",
                                 f"拒绝第二份运行配置定义：{unexpected or definitions}"))
    try:
        schema = json.loads(expected.read_text("utf8"))
    except Exception as exc:  # noqa: BLE001
        errors.append(_error("RUNTIME_CONFIG_REFERENCE_INVALID", f"{path}.schemaRef", str(exc)))
        return
    actual_id = schema.get("$id")
    actual_version = schema.get("properties", {}).get("schemaVersion", {}).get("const")
    if actual_id != RUNTIME_CONFIG_ID or ref.get("schemaVersion") != actual_version:
        errors.append(_error("RUNTIME_CONFIG_REFERENCE_INVALID", f"{path}.schemaVersion",
                             "运行配置 Schema 标识或版本与 F05 唯一维护定义不一致"))
    actual_digest = sha256_file(expected)
    if ref.get("digest") != actual_digest:
        errors.append(_error("RUNTIME_CONFIG_DIGEST_MISMATCH", f"{path}.digest",
                             f"运行配置摘要应为 {actual_digest}"))


def _validate_migrations(data: Any, path: str, errors: list[dict], *, module_paths: list[str] | None = None) -> None:
    if data is None:
        return
    if not isinstance(data, dict):
        errors.append(_error("SCHEMA_TYPE", path, "migrations 必须是对象"))
        return
    if not isinstance(data.get("owner"), str) or not data.get("owner", "").strip():
        errors.append(_error("MIGRATION_OWNER_MISSING", f"{path}.owner", "迁移归属责任人必填"))
    directory = data.get("directory")
    if isinstance(directory, str):
        check_rel_path(directory, f"{path}.directory", errors)
        if module_paths is not None and not within(directory, module_paths):
            errors.append(_error("UNDECLARED_PATH", f"{path}.directory", "迁移目录不在模块声明 paths 内"))
    dialect = data.get("requiredDialect")
    if not isinstance(dialect, dict) or not dialect.get("product") or not dialect.get("minVersion"):
        errors.append(_error("DIALECT_REQUIRED_MISSING", f"{path}.requiredDialect", "方言需求缺少产品版本"))
    history = data.get("historyTable")
    if not isinstance(history, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", history):
        errors.append(_error("MIGRATION_HISTORY_TABLE_INVALID", f"{path}.historyTable", "历史表名非法"))
    scripts = data.get("scripts")
    if isinstance(scripts, list):
        seen_versions = set()
        for index, script in enumerate(scripts):
            if not isinstance(script, dict):
                continue
            version = script.get("version")
            if version in seen_versions:
                errors.append(_error("DUPLICATE_MIGRATION_VERSION", f"{path}.scripts[{index}].version",
                                     "同一迁移归属内版本重复"))
            seen_versions.add(version)


def _validate_runtime_ref_optional(data: Any, key: str, path: str, root: Path, errors: list[dict]) -> None:
    if isinstance(data, dict) and key in data:
        validate_runtime_config_reference(data.get(key), f"{path}.{key}", root, errors, scan_definitions=False)


def validate_module(data: Any, root: Path) -> dict:
    errors: list[dict] = []
    errors.extend(scan_secrets(data))
    errors.extend(schema_errors("module", data))
    if not isinstance(data, dict):
        return {"errors": errors}
    if "schemaVersion" in data and data.get("schemaVersion") != "1.0":
        errors.append(_error("UNSUPPORTED_SCHEMA_VERSION", "$.schemaVersion",
                             f"未知清单版本：{data.get('schemaVersion')}"))
    if not isinstance(data.get("owner"), str) or not str(data.get("owner", "")).strip():
        errors.append(_error("OWNER_MISSING", "$.owner", "模块责任人必填"))

    module_paths = data.get("paths") if isinstance(data.get("paths"), list) else []
    seen_paths = set()
    for index, path_value in enumerate(module_paths):
        path = f"$.paths[{index}]"
        if check_rel_path(path_value, path, errors):
            if path_value in seen_paths:
                errors.append(_error("DUPLICATE_PATH", path, f"重复路径：{path_value}"))
            seen_paths.add(path_value)

    sources = data.get("sources")
    if not isinstance(sources, list) or not sources:
        errors.append(_error("MISSING_SOURCE", "$.sources", "模块必须声明非空 sources 来源清单"))
        source_set: set[str] = set()
    else:
        source_set = set(sources for sources in sources if isinstance(sources, str))
        for index, source in enumerate(sources):
            path = f"$.sources[{index}]"
            if check_rel_path(source, path, errors):
                if module_paths and not within(source, module_paths):
                    errors.append(_error("UNDECLARED_PATH", path, f"来源不在模块 paths 内：{source}"))
                _check_existing_file(root, source, path, errors)

    capabilities = data.get("capabilities")
    cap_index: dict[str, int] = {}
    if not isinstance(capabilities, list) or not capabilities:
        errors.append(_error("CAPABILITY_MISSING", "$.capabilities", "模块必须声明能力"))
        capabilities = []
    for index, cap in enumerate(capabilities):
        path = f"$.capabilities[{index}]"
        if not isinstance(cap, dict):
            continue
        cid = cap.get("id")
        if isinstance(cid, str):
            if cid in cap_index:
                errors.append(_error("DUPLICATE_CAPABILITY", f"{path}.id", f"重复能力：{cid}"))
            cap_index[cid] = index
        if not isinstance(cap.get("owner"), str) or not str(cap.get("owner", "")).strip():
            errors.append(_error("OWNER_MISSING", f"{path}.owner", "能力责任人必填"))
        delivery = cap.get("delivery")
        if isinstance(delivery, dict) and not any(delivery.get(k) is True for k in ("API", "SDK", "STARTER", "UI", "SERVER")):
            errors.append(_error("DELIVERY_EMPTY", f"{path}.delivery", "至少声明一个交付适用面"))
        contract = cap.get("contract")
        if isinstance(contract, dict):
            ref = contract.get("ref")
            ref_path = f"{path}.contract.ref"
            if check_rel_path(ref, ref_path, errors):
                if module_paths and not within(ref, module_paths):
                    errors.append(_error("OUT_OF_BOUNDS_REFERENCE", ref_path,
                                         f"契约引用越出模块 paths：{ref}"))
                _check_existing_file(root, ref, ref_path, errors)
                if (root / ref).is_file() and contract.get("digest") != sha256_file(root / ref):
                    errors.append(_error("CONTRACT_DIGEST_MISMATCH", f"{path}.contract.digest",
                                         f"契约摘要应为 {sha256_file(root / ref)}"))
        idem = cap.get("idempotency")
        if isinstance(idem, dict):
            mode = idem.get("mode")
            if not isinstance(mode, str) or mode not in ("READ_ONLY", "IDEMPOTENT", "NATURAL_KEY", "NOT_IDEMPOTENT"):
                errors.append(_error("IDEMPOTENCY_MODE_INVALID", f"{path}.idempotency.mode", "幂等模式非法"))
        deps = cap.get("optionalDependencies")
        if isinstance(deps, list):
            for dep_index, dep in enumerate(deps):
                if isinstance(dep, dict):
                    if not isinstance(dep.get("id"), str):
                        errors.append(_error("SCHEMA_REQUIRED", f"{path}.optionalDependencies[{dep_index}].id",
                                             "可选依赖缺少能力标识"))
        tests = cap.get("compatibilitySamples")
        if isinstance(tests, list) and not tests:
            errors.append(_error("COMPATIBILITY_SAMPLE_MISSING", f"{path}.compatibilitySamples",
                                 "至少提供一个兼容样例"))

    resources = data.get("resources") if isinstance(data.get("resources"), list) else []
    resource_ids = []
    for index, resource in enumerate(resources):
        if not isinstance(resource, dict):
            continue
        rid = resource.get("resourceId")
        if isinstance(rid, str):
            if rid in resource_ids:
                errors.append(_error("DUPLICATE_RESOURCE", f"$.resources[{index}].resourceId", f"重复资源：{rid}"))
            resource_ids.append(rid)
    resource_set = set(resource_ids)
    parent_map: dict[str, str | None] = {}
    for index, resource in enumerate(resources):
        if not isinstance(resource, dict):
            continue
        rid = resource.get("resourceId")
        parent = resource.get("parentId")
        if isinstance(parent, str):
            if parent not in resource_set:
                errors.append(_error("UNDECLARED_RESOURCE_PARENT", f"$.resources[{index}].parentId",
                                     f"未声明父资源：{parent}"))
            if isinstance(rid, str):
                parent_map[rid] = parent
        elif parent is None and isinstance(rid, str):
            parent_map[rid] = None
    # Directory/resource tree cycles.
    colors: dict[str, int] = {}
    cycle_reported = False
    for start in resource_ids:
        if colors.get(start, 0):
            continue
        stack = [(start, [start])]
        while stack:
            node, trail = stack.pop()
            colors[node] = 1
            parent = parent_map.get(node)
            if isinstance(parent, str) and parent in resource_set:
                if parent in trail:
                    if not cycle_reported:
                        idx = resource_ids.index(node)
                        errors.append(_error("RESOURCE_CYCLE", f"$.resources[{idx}].parentId",
                                             "资源树存在目录环：" + " -> ".join(trail + [parent])))
                        cycle_reported = True
                elif colors.get(parent, 0) == 0:
                    stack.append((parent, trail + [parent]))
            colors[node] = 2

    interfaces = data.get("interfaces") if isinstance(data.get("interfaces"), list) else []
    interface_ids = {}
    seen_http: dict[tuple[str, str], int] = {}
    for index, interface in enumerate(interfaces):
        if not isinstance(interface, dict):
            continue
        iid = interface.get("interfaceId")
        path = f"$.interfaces[{index}]"
        if isinstance(iid, str):
            if iid in interface_ids:
                errors.append(_error("DUPLICATE_INTERFACE", f"{path}.interfaceId", f"重复接口：{iid}"))
            interface_ids[iid] = interface
        cap_id = interface.get("capabilityId")
        if cap_id not in cap_index:
            errors.append(_error("UNKNOWN_CAPABILITY", f"{path}.capabilityId", f"未声明能力：{cap_id}"))
        source = interface.get("source")
        if not isinstance(source, str) or not source.strip():
            errors.append(_error("MISSING_SOURCE", f"{path}.source", "接口缺少来源"))
        elif check_rel_path(source, f"{path}.source", errors):
            if source_set and source not in source_set:
                errors.append(_error("UNDECLARED_SOURCE", f"{path}.source", f"来源未在 sources 声明：{source}"))
            _check_existing_file(root, source, f"{path}.source", errors)
        protocol = interface.get("protocol")
        if protocol == "HTTP":
            method = interface.get("method")
            route = interface.get("path")
            if isinstance(method, str) and isinstance(route, str):
                normalized = re.sub(r"/{2,}", "/", route)
                if normalized != "/" and normalized.endswith("/"):
                    normalized = normalized.rstrip("/")
                key = (method.upper(), normalized)
                if key in seen_http:
                    errors.append(_error("DUPLICATE_METHOD_PATH", f"{path}.path",
                                         f"方法路径重复：{key[0]} {key[1]}（与接口索引 {seen_http[key]} 冲突）"))
                else:
                    seen_http[key] = index
        if protocol == "INTERNAL_PORT":
            # Internal ports stay separate from menu resources; no menu linkage is allowed.
            pass

    actions = data.get("actions") if isinstance(data.get("actions"), list) else []
    action_ids = {}
    primary_actions = []
    side_effect_caps = set()
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            continue
        path = f"$.actions[{index}]"
        aid = action.get("actionId")
        if isinstance(aid, str):
            if aid in action_ids:
                errors.append(_error("DUPLICATE_ACTION", f"{path}.actionId", f"重复动作：{aid}"))
            action_ids[aid] = action
        cid = action.get("capabilityId")
        if cid not in cap_index:
            errors.append(_error("UNKNOWN_CAPABILITY", f"{path}.capabilityId", f"未声明能力：{cid}"))
        if action.get("primary") is True:
            primary_actions.append(aid)
        source = action.get("source")
        if not isinstance(source, str) or not source.strip():
            errors.append(_error("MISSING_SOURCE", f"{path}.source", "动作缺少来源"))
        elif check_rel_path(source, f"{path}.source", errors):
            if source_set and source not in source_set:
                errors.append(_error("UNDECLARED_SOURCE", f"{path}.source", f"来源未在 sources 声明：{source}"))
            _check_existing_file(root, source, f"{path}.source", errors)
        if "interfaceId" in action and action.get("interfaceId") not in interface_ids:
            errors.append(_error("UNDECLARED_INTERFACE", f"{path}.interfaceId",
                                 f"未声明接口：{action.get('interfaceId')}"))
        if "internalInterfaceId" in action:
            target = interface_ids.get(action.get("internalInterfaceId"))
            if target is None or target.get("protocol") != "INTERNAL_PORT":
                errors.append(_error("UNDECLARED_INTERNAL_INTERFACE", f"{path}.internalInterfaceId",
                                     f"未声明内部端口接口：{action.get('internalInterfaceId')}"))
        if "resourceId" in action and action.get("resourceId") not in resource_set:
            errors.append(_error("UNDECLARED_RESOURCE", f"{path}.resourceId",
                                 f"未声明资源：{action.get('resourceId')}"))
        if action.get("kind") == "SIDE_EFFECT":
            if isinstance(cid, str):
                side_effect_caps.add(cid)
            audit = action.get("audit")
            if not isinstance(audit, dict):
                errors.append(_error("WRITE_AUDIT_POLICY_MISSING", f"{path}.audit",
                                     "写操作必须声明审计策略"))
            else:
                mode = audit.get("mode")
                if mode not in ("NONE", "METADATA_ONLY", "ALLOWLIST", "CHANGE_DIFF"):
                    errors.append(_error("WRITE_AUDIT_POLICY_MISSING", f"{path}.audit.mode",
                                         "写操作审计模式必须是 NONE/METADATA_ONLY/ALLOWLIST/CHANGE_DIFF"))
                if not isinstance(audit.get("owner"), str) or not audit.get("owner", "").strip():
                    errors.append(_error("AUDIT_OWNER_MISSING", f"{path}.audit.owner", "审计责任人必填"))
                if not isinstance(audit.get("resource"), str) or not audit.get("resource", "").strip():
                    errors.append(_error("AUDIT_RESOURCE_MISSING", f"{path}.audit.resource", "审计资源必填"))
                fields = audit.get("fields")
                if mode in ("ALLOWLIST", "CHANGE_DIFF") and (not isinstance(fields, list) or not fields):
                    errors.append(_error("AUDIT_FIELDS_MISSING", f"{path}.audit.fields",
                                         f"{mode} 必须声明允许字段"))
    for cid in side_effect_caps:
        cap = capabilities[cap_index[cid]]
        idem = cap.get("idempotency") if isinstance(cap, dict) else None
        cap_path = f"$.capabilities[{cap_index[cid]}]"
        if not isinstance(idem, dict):
            errors.append(_error("WRITE_IDEMPOTENCY_MISSING", f"{cap_path}.idempotency",
                                 "带副作用能力缺少幂等语义"))
            continue
        semantics = idem.get("semantics")
        if not isinstance(semantics, str) or not semantics.strip():
            errors.append(_error("WRITE_IDEMPOTENCY_MISSING", f"{cap_path}.idempotency.semantics",
                                 "带副作用能力缺少幂等语义"))
        if idem.get("mode") == "READ_ONLY":
            errors.append(_error("WRITE_IDEMPOTENCY_INVALID", f"{cap_path}.idempotency.mode",
                                 "带副作用能力不能标注 READ_ONLY"))
    requires_primary = bool(resources) or any(
        isinstance(cap, dict) and isinstance(cap.get("delivery"), dict) and cap["delivery"].get("UI") is True
        for cap in capabilities
    )
    if requires_primary and not primary_actions:
        errors.append(_error("PRIMARY_ACTION_MISSING", "$.actions", "存在 UI 资源/交付时至少一个主动作"))

    writable = data.get("writableDirs") if isinstance(data.get("writableDirs"), list) else []
    seen_writable = set()
    for index, item in enumerate(writable):
        path = f"$.writableDirs[{index}]"
        if check_rel_path(item, path, errors):
            if item in seen_writable:
                errors.append(_error("DUPLICATE_WRITABLE_PATH", path, f"重复可写目录：{item}"))
            seen_writable.add(item)
            if module_paths and not within(item, module_paths):
                errors.append(_error("UNDECLARED_PATH", path, f"可写目录不在模块 paths 内：{item}"))

    artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), list) else []
    seen_artifacts = set()
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            continue
        name = artifact.get("name")
        if name in seen_artifacts:
            errors.append(_error("DUPLICATE_ARTIFACT", f"$.artifacts[{index}].name", f"重复制品：{name}"))
        seen_artifacts.add(name)

    if "migrations" in data:
        _validate_migrations(data.get("migrations"), "$.migrations", errors, module_paths=module_paths or None)
    _validate_runtime_ref_optional(data, "runtimeConfig", "$", root, errors)
    return {"errors": _dedupe(errors)}


def _dedupe(errors: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for item in errors:
        key = (item.get("code"), item.get("path"), item.get("message"))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return sorted(result, key=lambda e: (e.get("path", ""), e.get("code", ""), e.get("message", "")))


def validate_platform(data: Any, root: Path) -> dict:
    errors: list[dict] = []
    errors.extend(scan_secrets(data))
    errors.extend(schema_errors("platform", data))
    if not isinstance(data, dict):
        return {"errors": errors}
    if data.get("schemaVersion") != "1.0":
        errors.append(_error("UNSUPPORTED_SCHEMA_VERSION", "$.schemaVersion",
                             f"未知清单版本：{data.get('schemaVersion')}"))
    if not isinstance(data.get("owner"), str) or not str(data.get("owner", "")).strip():
        errors.append(_error("OWNER_MISSING", "$.owner", "接入声明责任人必填"))

    products = data.get("products") if isinstance(data.get("products"), list) else []
    seen_products = set()
    for index, product in enumerate(products):
        if isinstance(product, dict):
            pid = product.get("id")
            if pid in seen_products:
                errors.append(_error("DUPLICATE_PRODUCT", f"$.products[{index}].id", f"重复产品：{pid}"))
            seen_products.add(pid)

    entries = data.get("entries") if isinstance(data.get("entries"), list) else []
    seen_entry_ids = set()
    seen_entry_paths = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        eid = entry.get("entryId")
        path = f"$.entries[{index}]"
        if eid in seen_entry_ids:
            errors.append(_error("DUPLICATE_ENTRY", f"{path}.entryId", f"重复入口标识：{eid}"))
        seen_entry_ids.add(eid)
        key = (entry.get("type"), entry.get("path"))
        if any(isinstance(x, str) for x in key) and key in seen_entry_paths:
            errors.append(_error("DUPLICATE_ENTRY", f"{path}.path", f"重复入口类型与路径：{key}"))
        else:
            seen_entry_paths.add(key)

    refs = data.get("capabilities") if isinstance(data.get("capabilities"), list) else []
    seen_refs = set()
    for index, ref in enumerate(refs):
        if isinstance(ref, dict):
            rid = ref.get("id")
            if rid in seen_refs:
                errors.append(_error("DUPLICATE_CAPABILITY", f"$.capabilities[{index}].id",
                                     f"接入声明重复能力引用：{rid}"))
            seen_refs.add(rid)

    contracts = data.get("contracts") if isinstance(data.get("contracts"), list) else []
    seen_contracts = set()
    for index, contract in enumerate(contracts):
        if not isinstance(contract, dict):
            continue
        cid = contract.get("id")
        if cid in seen_contracts:
            errors.append(_error("DUPLICATE_CONTRACT", f"$.contracts[{index}].id", f"重复契约：{cid}"))
        seen_contracts.add(cid)
        ref = contract.get("ref")
        ref_path = f"$.contracts[{index}].ref"
        if check_rel_path(ref, ref_path, errors):
            _check_existing_file(root, ref, ref_path, errors)
            if (root / ref).is_file() and contract.get("digest") != sha256_file(root / ref):
                errors.append(_error("CONTRACT_DIGEST_MISMATCH", f"$.contracts[{index}].digest",
                                     f"契约摘要应为 {sha256_file(root / ref)}"))

    config = data.get("config")
    if isinstance(config, dict):
        validate_runtime_config_reference(config.get("runtimeConfig"), "$.config.runtimeConfig",
                                          root, errors, scan_definitions=False)
    writable = data.get("writableDirs") if isinstance(data.get("writableDirs"), list) else []
    seen_writable = set()
    for index, item in enumerate(writable):
        if check_rel_path(item, f"$.writableDirs[{index}]", errors):
            if item in seen_writable:
                errors.append(_error("DUPLICATE_WRITABLE_PATH", f"$.writableDirs[{index}]", f"重复可写目录：{item}"))
            seen_writable.add(item)
    artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), list) else []
    seen_artifacts = set()
    for index, artifact in enumerate(artifacts):
        if isinstance(artifact, dict):
            name = artifact.get("name")
            if name in seen_artifacts:
                errors.append(_error("DUPLICATE_ARTIFACT", f"$.artifacts[{index}].name", f"重复制品：{name}"))
            seen_artifacts.add(name)
    if "migrations" in data:
        _validate_migrations(data.get("migrations"), "$.migrations", errors)
    return {"errors": _dedupe(errors)}


def validate_workspace(data: Any, root: Path) -> dict:
    errors: list[dict] = []
    errors.extend(scan_secrets(data))
    errors.extend(schema_errors("workspace", data))
    if not isinstance(data, dict):
        return {"errors": errors}
    if data.get("schemaVersion") != "1.0":
        errors.append(_error("UNSUPPORTED_SCHEMA_VERSION", "$.schemaVersion",
                             f"未知清单版本：{data.get('schemaVersion')}"))
    inputs = data.get("inputs") if isinstance(data.get("inputs"), list) else []
    seen_inputs = set()
    for index, item in enumerate(inputs):
        path = f"$.inputs[{index}]"
        if check_rel_path(item, path, errors):
            if item in seen_inputs:
                errors.append(_error("DUPLICATE_INPUT", path, f"重复输入清单：{item}"))
            seen_inputs.add(item)
            _check_existing_file(root, item, path, errors)
    input_set = set(inputs) if isinstance(inputs, list) else set()
    for index, app in enumerate(data.get("apps") or []):
        if isinstance(app, dict) and isinstance(app.get("manifest"), str):
            if app["manifest"] not in input_set:
                errors.append(_error("UNDECLARED_INPUT", f"$.apps[{index}].manifest",
                                     f"应用清单未列入 inputs：{app['manifest']}"))
    for index, mod in enumerate(data.get("modules") or []):
        if isinstance(mod, dict) and isinstance(mod.get("manifest"), str):
            if mod["manifest"] not in input_set:
                errors.append(_error("UNDECLARED_INPUT", f"$.modules[{index}].manifest",
                                     f"模块清单未列入 inputs：{mod['manifest']}"))
    allowed = data.get("allowedWritePaths") if isinstance(data.get("allowedWritePaths"), list) else []
    for index, item in enumerate(allowed):
        check_rel_path(item, f"$.allowedWritePaths[{index}]", errors)
    return {"errors": _dedupe(errors)}


def validate_lock(lock: Any, root: Path) -> dict:
    errors: list[dict] = []
    errors.extend(scan_secrets(lock))
    errors.extend(schema_errors("workspace-lock", lock))
    if not isinstance(lock, dict):
        return {"errors": errors}
    inputs = lock.get("inputs") if isinstance(lock.get("inputs"), list) else []
    seen = set()
    for index, item in enumerate(inputs):
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        path_str = f"$.inputs[{index}].path"
        if not check_rel_path(path, path_str, errors):
            continue
        if path in seen:
            errors.append(_error("DUPLICATE_INPUT", path_str, f"锁内重复输入：{path}"))
        seen.add(path)
        ok, code = _file_under_root(root, path)
        if not ok:
            errors.append(_error(code, path_str, f"输入清单不存在或越界：{path}"))
        elif item.get("digest") != sha256_file(root / path):
            errors.append(_error("LOCK_DIGEST_MISMATCH", f"$.inputs[{index}].digest",
                                 f"输入摘要不符：{path}"))
    for index, mod in enumerate(lock.get("modules") or []):
        if not isinstance(mod, dict):
            continue
        manifest = mod.get("manifest")
        if not isinstance(manifest, str):
            continue
        ok, code = _file_under_root(root, manifest)
        if not ok:
            errors.append(_error(code, f"$.modules[{index}].manifest", f"模块清单不存在或越界：{manifest}"))
        elif mod.get("digest") != sha256_file(root / manifest):
            errors.append(_error("LOCK_DIGEST_MISMATCH", f"$.modules[{index}].digest",
                                 f"模块清单摘要不符：{manifest}"))
    if isinstance(lock.get("runtimeConfig"), dict) or "runtimeConfig" in lock:
        validate_runtime_config_reference(lock.get("runtimeConfig"), "$.runtimeConfig", root, errors,
                                          scan_definitions=False)
    if isinstance(lock.get("verificationPlan"), dict):
        ref = lock["verificationPlan"].get("schemaRef")
        if isinstance(ref, str):
            _check_existing_file(root, ref, "$.verificationPlan.schemaRef", errors)
    return {"errors": _dedupe(errors)}


def _load_for_workspace(manifest: str, root: Path) -> Any:
    path = root / manifest
    if not path.is_file():
        return None
    try:
        return load_structured(path)
    except Exception:  # noqa: BLE001
        return None


def validate_workspace_bundle(workspace: Any, lock: Any, root: Path) -> dict:
    """Validate workspace + referenced manifests + optional lock; build dependency graph."""
    errors: list[dict] = []
    errors.extend(validate_workspace(workspace, root)["errors"])
    if not isinstance(workspace, dict):
        return {"errors": _dedupe(errors), "graph": {"nodes": [], "edges": []}, "registry": {}}
    capability_registry: dict[str, dict] = {}
    module_paths: list[tuple[str, str]] = []
    module_ids: list[str] = []
    app_ids: list[str] = []
    platform_runtime_refs: list[Any] = []
    module_docs: dict[str, tuple[str, Any, int]] = {}
    modules = workspace.get("modules") if isinstance(workspace.get("modules"), list) else []

    for index, item in enumerate(modules):
        if not isinstance(item, dict):
            continue
        manifest = item.get("manifest")
        declared_id = item.get("moduleId")
        if not isinstance(manifest, str):
            continue
        data = _load_for_workspace(manifest, root)
        if data is None:
            errors.append(_error("MISSING_RESOURCE", f"$.modules[{index}].manifest",
                                 f"模块清单无法读取：{manifest}"))
            continue
        if declared_id in module_ids:
            errors.append(_error("DUPLICATE_MODULE", f"$.modules[{index}].moduleId",
                                 f"重复模块：{declared_id}"))
        module_ids.append(declared_id)
        if isinstance(data, dict) and data.get("moduleId") != declared_id:
            errors.append(_error("MODULE_ID_MISMATCH", f"$.modules[{index}].moduleId",
                                 f"workspace 声明 {declared_id} 与清单 {data.get('moduleId')} 不一致"))
        mod_result = validate_module(data, root)
        for error in mod_result["errors"]:
            errors.append(dict(error, path=f"modules[{declared_id}]{error['path'][1:] if error['path'].startswith('$') else error['path']}"))
        if not isinstance(data, dict):
            continue
        module_docs[str(declared_id)] = (manifest, data, index)
        for path_value in data.get("paths") or []:
            if isinstance(path_value, str):
                for other_id, other_path in module_paths:
                    if path_overlap(path_value, other_path):
                        errors.append(_error("PATH_OVERLAP", f"$.modules[{index}].manifest",
                                             f"模块 {declared_id} 与 {other_id} 维护路径重叠：{path_value} / {other_path}"))
                module_paths.append((str(declared_id), path_value))
        allowed_ws = workspace.get("allowedWritePaths") if isinstance(workspace.get("allowedWritePaths"), list) else []
        for w_index, w_path in enumerate(data.get("writableDirs") or []):
            if isinstance(w_path, str) and allowed_ws and not within(w_path, allowed_ws):
                errors.append(_error("WRITABLE_PATH_NOT_ALLOWED",
                                     f"modules[{declared_id}].writableDirs[{w_index}]",
                                     f"模块可写目录未在 workspace 允许范围：{w_path}"))
        for c_index, cap in enumerate(data.get("capabilities") or []):
            if not isinstance(cap, dict) or not isinstance(cap.get("id"), str):
                continue
            cid = cap["id"]
            if cid in capability_registry:
                errors.append(_error("DUPLICATE_CAPABILITY", f"modules[{declared_id}].capabilities[{c_index}].id",
                                     f"工作区内重复能力：{cid}"))
                continue
            capability_registry[cid] = {"id": cid, "version": cap.get("version"), "owner": cap.get("owner"),
                                        "moduleId": declared_id, "capability": cap,
                                        "path": f"modules[{declared_id}].capabilities[{c_index}]"}

    for index, app in enumerate(workspace.get("apps") or []):
        if not isinstance(app, dict):
            continue
        manifest = app.get("manifest")
        declared_app = app.get("appId")
        if not isinstance(manifest, str):
            continue
        data = _load_for_workspace(manifest, root)
        if data is None:
            errors.append(_error("MISSING_RESOURCE", f"$.apps[{index}].manifest", f"应用清单无法读取：{manifest}"))
            continue
        if isinstance(data, dict) and data.get("appId") != declared_app:
            errors.append(_error("APP_ID_MISMATCH", f"$.apps[{index}].appId",
                                 f"workspace 声明 {declared_app} 与接入声明 {data.get('appId')} 不一致"))
        if declared_app in app_ids:
            errors.append(_error("DUPLICATE_APP", f"$.apps[{index}].appId", f"重复应用：{declared_app}"))
        app_ids.append(declared_app)
        platform_result = validate_platform(data, root)
        for error in platform_result["errors"]:
            errors.append(dict(error, path=f"apps[{declared_app}]{error['path'][1:] if error['path'].startswith('$') else error['path']}"))
        if isinstance(data, dict):
            platform_runtime_refs.append(data.get("config", {}).get("runtimeConfig"))
            for c_index, ref in enumerate(data.get("capabilities") or []):
                if not isinstance(ref, dict):
                    continue
                cap = capability_registry.get(ref.get("id"))
                if cap is None:
                    errors.append(_error("UNKNOWN_CAPABILITY", f"apps[{declared_app}].capabilities[{c_index}].id",
                                         f"接入声明引用未登记能力：{ref.get('id')}"))
                elif ref.get("version") != cap["version"]:
                    errors.append(_error("CAPABILITY_VERSION_MISMATCH",
                                         f"apps[{declared_app}].capabilities[{c_index}].version",
                                         f"能力 {ref.get('id')} 声明 {ref.get('version')}，登记 {cap['version']}"))

    # Dependency graph from capability optionalDependencies.
    edges = []
    for cid, entry in capability_registry.items():
        cap = entry["capability"]
        deps = cap.get("optionalDependencies") if isinstance(cap, dict) else []
        for d_index, dep in enumerate(deps if isinstance(deps, list) else []):
            if not isinstance(dep, dict):
                continue
            dep_id = dep.get("id")
            target = capability_registry.get(dep_id)
            if target is None:
                errors.append(_error("UNKNOWN_CAPABILITY",
                                     f"{entry['path']}.optionalDependencies[{d_index}].id",
                                     f"可选依赖能力未登记：{dep_id}"))
                continue
            if dep.get("version") != target["version"]:
                errors.append(_error("CAPABILITY_VERSION_MISMATCH",
                                     f"{entry['path']}.optionalDependencies[{d_index}].version",
                                     f"可选依赖版本不匹配：{dep_id}"))
            if target["moduleId"] != entry["moduleId"]:
                edges.append({"from": entry["moduleId"], "to": target["moduleId"],
                              "capability": dep_id, "version": dep.get("version"), "optional": True})
    nodes = sorted(set(module_ids))
    edges = sorted(edges, key=lambda e: (e["from"], e["to"], e["capability"] or ""))
    # Cycle detection over module graph.
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in edges:
        adjacency.setdefault(edge["from"], []).append(edge["to"])
    visiting: set[str] = set()
    visited: set[str] = set()
    cycle_reported = False
    def dfs(node: str, trail: list[str]) -> None:
        nonlocal cycle_reported
        visiting.add(node)
        for nxt in sorted(set(adjacency.get(node, []))):
            if nxt in visiting:
                if not cycle_reported:
                    idx = nodes.index(node)
                    errors.append(_error("DEPENDENCY_CYCLE", f"$.modules[{idx}].manifest",
                                         "模块依赖环：" + " -> ".join(trail + [nxt])))
                    cycle_reported = True
            elif nxt not in visited:
                dfs(nxt, trail + [nxt])
        visiting.remove(node)
        visited.add(node)
    for node in nodes:
        if node not in visited:
            dfs(node, [node])

    if lock is not None:
        lock_result = validate_lock(lock, root)
        errors.extend(lock_result["errors"])
        if isinstance(lock, dict):
            if lock.get("workspaceId") != workspace.get("workspaceId"):
                errors.append(_error("LOCK_WORKSPACE_MISMATCH", "$.workspaceId", "锁与工作区标识不一致"))
            lock_inputs = {item.get("path"): item.get("digest") for item in lock.get("inputs") or []
                           if isinstance(item, dict)}
            for input_path in workspace.get("inputs") or []:
                if input_path not in lock_inputs:
                    errors.append(_error("LOCK_INPUT_MISSING", "$.inputs",
                                         f"锁缺少显式输入：{input_path}"))
            lock_modules = {m.get("moduleId"): m for m in lock.get("modules") or [] if isinstance(m, dict)}
            for module_id, (manifest, data, _) in module_docs.items():
                item = lock_modules.get(module_id)
                if item is None:
                    errors.append(_error("LOCK_MODULE_MISSING", "$.modules", f"锁缺少模块：{module_id}"))
                else:
                    if item.get("manifest") != manifest or item.get("semver") != data.get("semver") or \
                            item.get("digest") != sha256_file(root / manifest):
                        errors.append(_error("LOCK_MODULE_MISMATCH", "$.modules", f"锁中模块不符：{module_id}"))
                    caps_in_module = sorted(c.get("id") for c in data.get("capabilities") or [] if isinstance(c, dict))
                    if sorted(item.get("capabilities") or []) != caps_in_module:
                        errors.append(_error("LOCK_CAPABILITY_MISMATCH", "$.modules", f"锁中模块能力清单不符：{module_id}"))
            lock_caps = {c.get("id"): c for c in lock.get("capabilities") or [] if isinstance(c, dict)}
            for cid, entry in capability_registry.items():
                lc = lock_caps.get(cid)
                if lc is None or lc.get("version") != entry["version"] or lc.get("owner") != entry["owner"] \
                        or lc.get("moduleId") != entry["moduleId"]:
                    errors.append(_error("LOCK_CAPABILITY_MISMATCH", "$.capabilities", f"锁中能力不符：{cid}"))
            if lock_caps and set(lock_caps) != set(capability_registry):
                errors.append(_error("LOCK_CAPABILITY_MISMATCH", "$.capabilities", "锁中能力集合与工作区不一致"))
            if isinstance(lock.get("runtimeConfig"), dict):
                for ref in platform_runtime_refs:
                    if ref != lock.get("runtimeConfig"):
                        errors.append(_error("RUNTIME_CONFIG_REF_MISMATCH", "$.runtimeConfig",
                                             "接入声明与工作区锁的运行配置引用不一致"))
                        break
    return {"errors": _dedupe(errors), "graph": {"nodes": nodes, "edges": edges},
            "registry": {k: {kk: vv for kk, vv in v.items() if kk != "capability"} for k, v in capability_registry.items()}}


def validate_verification_plan(plan: Any, root: Path) -> dict:
    errors: list[dict] = []
    errors.extend(scan_secrets(plan))
    errors.extend(schema_errors("verification-plan", plan))
    if not isinstance(plan, dict):
        return {"errors": errors}
    observation = plan.get("observation")
    if not isinstance(observation, dict) or not isinstance(observation.get("windowSeconds"), int) \
            or observation.get("windowSeconds", 0) <= 0:
        errors.append(_error("PLAN_WINDOW_MISSING", "$.observation.windowSeconds", "缺少有效观察窗口"))
    elif isinstance(observation.get("samplingIntervalSeconds"), int):
        if observation["samplingIntervalSeconds"] <= 0:
            errors.append(_error("PLAN_SAMPLING_INTERVAL_INVALID", "$.observation.samplingIntervalSeconds",
                                 "采样间隔必须为正整数秒"))
        if observation["samplingIntervalSeconds"] * (observation.get("minimumSamples") or 0) > observation["windowSeconds"]:
            errors.append(_error("PLAN_SAMPLE_WINDOW_INCONSISTENT", "$.observation.minimumSamples",
                                 "最少样本数在观察窗口内无法采满"))
    def require_source(obj: Any, path: str) -> None:
        if not isinstance(obj, dict) or not isinstance(obj.get("source"), str) or not obj.get("source", "").strip():
            errors.append(_error("PLAN_SOURCE_MISSING", path, "缺少指标/探针/告警来源"))
    require_source(plan.get("readinessProbe"), "$.readinessProbe.source")
    require_source(plan.get("businessScenario"), "$.businessScenario.source")
    require_source(plan.get("alertSource"), "$.alertSource.source")
    metrics = plan.get("metrics")
    if isinstance(metrics, list):
        for index, metric in enumerate(metrics):
            if not isinstance(metric, dict):
                continue
            if not isinstance(metric.get("unit"), str) or not metric.get("unit", "").strip():
                errors.append(_error("PLAN_UNIT_MISSING", f"$.metrics[{index}].unit", "指标缺少单位"))
            if not isinstance(metric.get("source"), str) or not metric.get("source", "").strip():
                errors.append(_error("PLAN_SOURCE_MISSING", f"$.metrics[{index}].source", "指标缺少来源"))
    recovery = plan.get("recoveryPath")
    if not isinstance(recovery, dict) or not recovery.get("strategy") or not recovery.get("steps") \
            or not isinstance(recovery.get("steps"), list) or not recovery.get("owner"):
        errors.append(_error("PLAN_RECOVERY_MISSING", "$.recoveryPath", "缺少恢复路径或负责人"))
    runbook = plan.get("runbook")
    if isinstance(runbook, dict) and isinstance(runbook.get("ref"), str):
        check_rel_path(runbook["ref"], "$.runbook.ref", errors)
        _check_existing_file(root, runbook["ref"], "$.runbook.ref", errors)
    return {"errors": _dedupe(errors)}