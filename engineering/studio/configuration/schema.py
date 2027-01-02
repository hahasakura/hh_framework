"""HH Deploy Studio 参数定义与来源约束（W37）。

本模块定义 Studio 配置表单的参数声明：必填条件、敏感级别、单位、来源、适配器、
覆盖语义与依赖影响图；并对提交草稿做受理前校验。只处理合成/脱敏离线资料，
不连接集群、不启动业务服务、不写业务表。

边界：
- 只消费已登记来源，不因本卡引用扩展上游授权；
- 重复键、未知键、无效类型、越界值、循环定义与明文秘密一律拒绝；
- 错误与回执只携带安全错误码、字段定位与原因，不回显原始敏感值；
- 本地契约夹具验证，不宣称现场 UI 或真实集群已验证。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

TASK = "W37"
SCHEMA_VERSION = "1.0"
MASK = "••••"

# 已登记的参数分组（对应 HDS-24 配置表单分组）
GROUPS = (
    "app_module",          # 应用和模块
    "database_migration",  # 数据库及迁移
    "entry_identity",     # 入口与身份
    "storage_artifact",    # 存储与制品
    "extension_dependency", # 项目扩展依赖
)

# 已登记值类型
FIELD_TYPES = (
    "string", "integer", "number", "boolean", "enum",
    "duration", "size", "reference",
)

# 敏感级别：public 明文可见；masked 仅展示掩码与摘要；secret 完全隐藏、不进入检索
SENSITIVE_LEVELS = ("public", "masked", "secret")

# 已登记来源：前四类为 W01 已登记上游，其余为工程侧来源，不新增上游授权
SOURCES = (
    "workspace_lock", "k08_diff", "k09_verify", "batch_receipts",
    "default", "target", "draft",
)

# 已登记适配器
ADAPTERS = ("none", "workspace", "preflight", "planner", "release", "receipt", "target-read")

# 覆盖语义：未指定 / 显式清空 / 恢复默认 / 删除覆盖（继承默认）
OVERRIDE_MODES = ("unspecified", "explicit_clear", "restore_default", "delete_override")

# 声明规格允许出现的键
_SPEC_KEYS = (
    "key", "group", "label", "type", "required", "sensitive", "unit", "source",
    "adapter", "default", "minimum", "maximum", "options", "override",
    "depends_on", "impact", "description",
)

_SCALAR_UNIT_TYPES = ("integer", "number", "duration", "size")

_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?(?:ms|s|m|h)$")
_SIZE_RE = re.compile(r"^\d+(?:\.\d+)?(?:Ki|Mi|Gi|Ti|k|M|G)?B?$")
_REFERENCE_RE = re.compile(r"^ref:[A-Za-z0-9._/-]+$")

# 明文秘密模式：内联凭据 URL、私钥、Bearer 令牌、键值对内联凭据、裸秘密令牌
_SECRET_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("inline-credential", re.compile(r"(?i)(?:password|passwd|pwd|token|api[_-]?key)=[^&\s]{4,}")),
    ("bare-secret", re.compile(r"(?i)(secret|token|password|passwd|credential|private.key)[A-Za-z0-9._\-]{6,}")),
)


class SchemaError(Exception):
    """参数契约错误；只携带错误码、字段定位与安全原因，不携带原始敏感值。"""

    def __init__(self, code: str, location: str = "root", reason: str = ""):
        super().__init__(code)
        self.code = code
        self.location = location
        self.reason = reason or code

    def __str__(self) -> str:
        return f"{self.code}@{self.location}"


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def _short_digest(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()[:12]


def _looks_like_secret(value: str) -> bool:
    return any(pattern.search(value) for _, pattern in _SECRET_PATTERNS)


def validate_definition(spec: dict, known_keys=None) -> dict:
    """校验单条参数声明；返回归一化定义，非法声明抛 SchemaError。"""
    if not isinstance(spec, dict):
        raise SchemaError("INVALID_SPEC", "root", "声明必须为对象")
    unknown = [k for k in spec if k not in _SPEC_KEYS]
    if unknown:
        raise SchemaError("UNKNOWN_KEY", str(spec.get("key", "root")),
                          f"未登记规格键: {','.join(unknown)}")

    key = spec.get("key")
    if not isinstance(key, str) or not key:
        raise SchemaError("UNKNOWN_KEY", "root", "缺少参数键")
    if known_keys is not None and key not in known_keys:
        raise SchemaError("UNKNOWN_KEY", key, "参数键未登记")

    defn = {
        "key": key,
        "group": spec.get("group"),
        "label": spec.get("label") or key,
        "type": spec.get("type"),
        "required": spec.get("required", False),
        "sensitive": spec.get("sensitive"),
        "unit": spec.get("unit"),
        "source": spec.get("source"),
        "adapter": spec.get("adapter"),
        "default": copy.deepcopy(spec.get("default")),
        "minimum": spec.get("minimum"),
        "maximum": spec.get("maximum"),
        "options": copy.deepcopy(spec.get("options") or []),
        "override": spec.get("override"),
        "depends_on": list(spec.get("depends_on") or []),
        "impact": spec.get("impact"),
        "description": spec.get("description") or "",
    }

    if defn["group"] not in GROUPS:
        raise SchemaError("UNKNOWN_GROUP", key, f"分组未登记: {defn['group']}")
    if defn["type"] not in FIELD_TYPES:
        raise SchemaError("UNKNOWN_TYPE", key, f"类型未登记: {defn['type']}")
    if defn["sensitive"] not in SENSITIVE_LEVELS:
        raise SchemaError("UNKNOWN_SENSITIVE", key, f"敏感级别未登记: {defn['sensitive']}")
    if defn["source"] not in SOURCES:
        raise SchemaError("UNKNOWN_SOURCE", key, f"来源未登记: {defn['source']}")
    if defn["adapter"] not in ADAPTERS:
        raise SchemaError("UNKNOWN_ADAPTER", key, f"适配器未登记: {defn['adapter']}")
    if defn["override"] not in OVERRIDE_MODES:
        raise SchemaError("UNKNOWN_OVERRIDE", key, f"覆盖语义未登记: {defn['override']}")
    if not isinstance(defn["required"], bool):
        raise SchemaError("INVALID_SPEC", key, "必填条件必须为布尔")
    if not defn["impact"]:
        raise SchemaError("INVALID_SPEC", key, "必须声明影响范围")
    if not isinstance(defn["depends_on"], list) or not all(isinstance(d, str) for d in defn["depends_on"]):
        raise SchemaError("INVALID_SPEC", key, "依赖必须为字符串列表")

    if defn["type"] == "enum":
        if not defn["options"] or not all(isinstance(o, str) for o in defn["options"]):
            raise SchemaError("INVALID_SPEC", key, "枚举类型必须声明非空选项列表")
    if defn["type"] in _SCALAR_UNIT_TYPES and not defn["unit"]:
        raise SchemaError("INVALID_SPEC", key, "标量计量类型必须声明单位")
    if defn["minimum"] is not None and defn["maximum"] is not None:
        if defn["minimum"] > defn["maximum"]:
            raise SchemaError("INVALID_SPEC", key, "下界不得大于上界")
    return defn


def _detect_cycle(depends: dict) -> list:
    """返回参与循环的键列表；无循环返回空列表。"""
    state = {k: 0 for k in depends}  # 0 未访问 1 访问中 2 完成
    stack: list[str] = []

    def visit(node: str):
        state[node] = 1
        stack.append(node)
        for dep in depends.get(node, []):
            if dep not in state:
                continue
            if state[dep] == 1:
                cycle = stack[stack.index(dep):] + [dep]
                return cycle
            if state[dep] == 0:
                found = visit(dep)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in depends:
        if state[node] == 0:
            found = visit(node)
            if found:
                return found
    return []


def build_registry(specs: list[dict]) -> dict:
    """由声明列表构造参数集；拒绝重复键、未知依赖与循环定义。"""
    if not isinstance(specs, list):
        raise SchemaError("INVALID_SPEC", "root", "声明集合必须为列表")
    seen: dict[str, int] = {}
    registry: dict[str, dict] = {}
    for spec in specs:
        key = spec.get("key") if isinstance(spec, dict) else None
        if key in seen:
            raise SchemaError("DUPLICATE_KEY", str(key), "参数键重复声明")
        seen[key] = 1
    known_keys = set(seen)
    for spec in specs:
        defn = validate_definition(spec, known_keys=known_keys)
        registry[defn["key"]] = defn

    for defn in registry.values():
        for dep in defn["depends_on"]:
            if dep not in registry:
                raise SchemaError("UNKNOWN_KEY", defn["key"], f"依赖未登记: {dep}")

    cycle = _detect_cycle({k: d["depends_on"] for k, d in registry.items()})
    if cycle:
        raise SchemaError("CIRCULAR_DEPENDENCY", "->".join(cycle), "存在循环依赖定义")

    return {"version": SCHEMA_VERSION, "fields": registry, "order": list(registry)}


def impact_graph(registry: dict) -> dict:
    """构造参数依赖影响图；registry 为 key -> 定义 的映射。"""
    fields = registry.get("fields", registry)
    nodes = list(fields)
    edges = []
    for key, defn in fields.items():
        for dep in defn["depends_on"]:
            edges.append({"from": key, "to": dep})
    cycle = _detect_cycle({k: d["depends_on"] for k, d in fields.items()})
    return {"nodes": nodes, "edges": edges, "cyclic": bool(cycle), "cycle": cycle}


def validate_value(defn: dict, value):
    """按定义校验提交值；返回归一化值，非法值抛 SchemaError。"""
    if value is None:
        if defn["required"]:
            raise SchemaError("REQUIRED_MISSING", defn["key"], "必填项不得为空")
        return None

    # 敏感字段先扫描明文秘密，避免被类型规则掩盖为普通格式错误
    if defn["sensitive"] in ("masked", "secret") and isinstance(value, str) and _looks_like_secret(value):
        raise SchemaError("INLINE_SECRET", defn["key"], "敏感字段不得包含明文秘密")

    t = defn["type"]
    if t == "boolean":
        if not isinstance(value, bool):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "应为布尔值")
    elif t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "应为整数")
    elif t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "应为数值")
    elif t == "string":
        if not isinstance(value, str):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "应为字符串")
    elif t == "enum":
        if not isinstance(value, str) or value not in defn["options"]:
            raise SchemaError("TYPE_MISMATCH", defn["key"], "取值不在枚举范围")
    elif t == "duration":
        if not isinstance(value, str) or not _DURATION_RE.match(value):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "时长格式非法")
    elif t == "size":
        if not isinstance(value, str) or not _SIZE_RE.match(value):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "容量格式非法")
    elif t == "reference":
        if not isinstance(value, str) or not _REFERENCE_RE.match(value):
            raise SchemaError("TYPE_MISMATCH", defn["key"], "应为已登记授权引用")

    if t in ("integer", "number"):
        if defn["minimum"] is not None and value < defn["minimum"]:
            raise SchemaError("OUT_OF_RANGE", defn["key"], "低于允许下界")
        if defn["maximum"] is not None and value > defn["maximum"]:
            raise SchemaError("OUT_OF_RANGE", defn["key"], "高于允许上界")
    return value


def apply_override(defn: dict, current: dict | None, mode: str, value):
    """按覆盖语义解析生效值；必填项不可显式清空。"""
    if mode not in OVERRIDE_MODES:
        raise SchemaError("UNKNOWN_OVERRIDE", defn["key"], f"覆盖语义未登记: {mode}")
    if mode == "explicit_clear":
        if defn["required"]:
            raise SchemaError("REQUIRED_CLEAR_DENIED", defn["key"], "必填项不允许清空")
        return {"value": None}
    if mode == "restore_default":
        return {"value": copy.deepcopy(defn.get("default"))}
    if mode == "delete_override":
        # 删除覆盖后继承声明默认值
        return {"value": copy.deepcopy(defn.get("default"))}
    # unspecified：保留当前值
    return {"value": (current or {}).get("value")}


def accept_submission(registry: dict, entries: list[dict]) -> dict:
    """受理端校验草稿提交；拒绝时回执只含错误码、定位与原因，不含原值。"""
    fields = registry.get("fields", registry)
    rejections: list[dict] = []

    def reject(code: str, location: str, reason: str):
        rejections.append({"code": code, "location": location, "reason": reason})

    if not isinstance(entries, list):
        raise SchemaError("INVALID_SPEC", "root", "提交项必须为列表")

    seen: set[str] = set()
    accepted: dict[str, object] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            reject("INVALID_SPEC", "root", "提交项必须为对象")
            continue
        key = entry.get("key")
        value = entry.get("value")
        mode = entry.get("mode", "unspecified")
        if not isinstance(key, str):
            reject("UNKNOWN_KEY", "root", "缺少提交键")
            continue
        if key in seen:
            reject("DUPLICATE_KEY", key, "同一提交内重复键")
            continue
        seen.add(key)
        if key not in fields:
            reject("UNKNOWN_KEY", key, "参数键未登记")
            continue
        defn = fields[key]
        if mode not in OVERRIDE_MODES:
            reject("UNKNOWN_OVERRIDE", key, f"覆盖语义未登记: {mode}")
            continue
        if isinstance(value, str) and (value == MASK or value.startswith(MASK)):
            reject("MASK_NOT_WRITABLE", key, "掩码为展示值，不能作为保存值")
            continue
        try:
            accepted[key] = validate_value(defn, value)
        except SchemaError as exc:
            reject(exc.code, exc.location, exc.reason)

    state = "accepted" if not rejections else "rejected"
    return {"state": state, "fields": accepted, "rejections": rejections}


def _redact(defn: dict, value):
    """按敏感级别生成视图投影；secret 隐藏，masked 展示掩码与摘要。"""
    if defn["sensitive"] == "secret":
        return None, "hidden"
    if defn["sensitive"] == "masked":
        summary = _short_digest({"key": defn["key"], "ref": value})
        return {"masked": MASK, "summary": summary, "value": None}, "masked"
    return value, "visible"


def build_revision_views(registry: dict, values: dict) -> dict:
    """由同一份草稿生成表单视图与文本视图；两视图可见字段与可见值保持一致。"""
    fields = registry.get("fields", registry)
    form_visible: dict[str, object] = {}
    text_visible: dict[str, object] = {}
    hidden: list[str] = []
    masked: list[str] = []
    search_index: list[str] = []

    for key, defn in fields.items():
        raw = values.get(key)
        projected, level = _redact(defn, raw)
        if level == "hidden":
            hidden.append(key)
            continue
        if level == "masked":
            masked.append(key)
            form_visible[key] = projected
            text_visible[key] = projected
            continue
        form_visible[key] = projected
        text_visible[key] = projected
        search_index.append(key)
        if isinstance(projected, str):
            search_index.append(projected)

    return {
        "form": {"visible": form_visible, "hidden": hidden, "masked": masked},
        "text": {"visible": text_visible, "hidden": hidden, "search_index": search_index},
    }


def search_revision(revision: dict, query: str) -> list[str]:
    """仅在文本视图可见索引内检索；隐藏键与掩码字段不参与命中。"""
    if not isinstance(query, str) or not query:
        return []
    needle = query.lower()
    index = revision.get("text", {}).get("search_index", [])
    return [item for item in index if needle in str(item).lower()]


# ---------- 内置参数定义（合成夹具，对应 HDS-24 分组） ----------
_BUILTIN_SPECS = [
    # 应用和模块
    {"key": "framework_lock", "group": "app_module", "label": "框架锁", "type": "string",
     "required": True, "sensitive": "public", "unit": None, "source": "workspace_lock",
     "adapter": "workspace", "default": None, "override": "delete_override",
     "depends_on": [], "impact": "应用装配", "description": "已锁定框架版本"},
    {"key": "module_combo", "group": "app_module", "label": "模块组合", "type": "enum",
     "required": True, "sensitive": "public", "unit": None, "source": "default",
     "adapter": "none", "default": "core", "options": ["core", "full"],
     "override": "unspecified", "depends_on": ["framework_lock"], "impact": "模块装配"},
    {"key": "runtime_params", "group": "app_module", "label": "运行参数", "type": "string",
     "required": False, "sensitive": "public", "unit": None, "source": "target",
     "adapter": "target-read", "default": None, "override": "unspecified",
     "depends_on": [], "impact": "运行配置"},
    {"key": "cpu_request", "group": "app_module", "label": "CPU 建议", "type": "number",
     "required": False, "sensitive": "public", "unit": "core", "source": "target",
     "adapter": "target-read", "default": 1.0, "minimum": 0.1, "maximum": 16,
     "override": "unspecified", "depends_on": ["runtime_params"], "impact": "资源配额"},
    # 数据库及迁移
    {"key": "data_location_ref", "group": "database_migration", "label": "数据位置引用",
     "type": "reference", "required": True, "sensitive": "masked", "unit": None,
     "source": "target", "adapter": "target-read", "default": None,
     "override": "delete_override", "depends_on": [], "impact": "数据归属"},
    {"key": "database_ref", "group": "database_migration", "label": "数据库引用",
     "type": "reference", "required": True, "sensitive": "masked", "unit": None,
     "source": "target", "adapter": "target-read", "default": None,
     "override": "unspecified", "depends_on": ["data_location_ref"], "impact": "数据库绑定"},
    {"key": "runtime_identity_ref", "group": "database_migration", "label": "运行身份引用",
     "type": "reference", "required": True, "sensitive": "secret", "unit": None,
     "source": "target", "adapter": "target-read", "default": None,
     "override": "unspecified", "depends_on": ["database_ref"], "impact": "运行身份"},
    {"key": "migration_owner_ref", "group": "database_migration", "label": "迁移所有者引用",
     "type": "reference", "required": False, "sensitive": "masked", "unit": None,
     "source": "default", "adapter": "none", "default": None,
     "override": "unspecified", "depends_on": ["database_ref"], "impact": "迁移职责"},
    # 入口与身份
    {"key": "domain", "group": "entry_identity", "label": "域名", "type": "string",
     "required": True, "sensitive": "public", "unit": None, "source": "target",
     "adapter": "target-read", "default": None, "override": "unspecified",
     "depends_on": [], "impact": "入口暴露面"},
    {"key": "origin_path", "group": "entry_identity", "label": "同源路径", "type": "string",
     "required": False, "sensitive": "public", "unit": None, "source": "default",
     "adapter": "none", "default": "/", "override": "unspecified",
     "depends_on": ["domain"], "impact": "同源入口"},
    {"key": "callback", "group": "entry_identity", "label": "回调地址", "type": "string",
     "required": False, "sensitive": "public", "unit": None, "source": "target",
     "adapter": "target-read", "default": None, "override": "unspecified",
     "depends_on": ["domain"], "impact": "回调登记"},
    {"key": "cert_ref", "group": "entry_identity", "label": "证书引用", "type": "reference",
     "required": False, "sensitive": "masked", "unit": None, "source": "target",
     "adapter": "target-read", "default": None, "override": "unspecified",
     "depends_on": [], "impact": "TLS 证书"},
    {"key": "identity_service_ref", "group": "entry_identity", "label": "身份服务引用",
     "type": "reference", "required": False, "sensitive": "masked", "unit": None,
     "source": "default", "adapter": "none", "default": None,
     "override": "unspecified", "depends_on": [], "impact": "身份提供方"},
    # 存储与制品
    {"key": "storage_decl", "group": "storage_artifact", "label": "存储声明", "type": "enum",
     "required": True, "sensitive": "public", "unit": None, "source": "default",
     "adapter": "none", "default": "registry", "options": ["registry", "embedded"],
     "override": "unspecified", "depends_on": [], "impact": "制品来源"},
    {"key": "repository", "group": "storage_artifact", "label": "仓库地址", "type": "string",
     "required": True, "sensitive": "public", "unit": None, "source": "target",
     "adapter": "target-read", "default": None, "override": "unspecified",
     "depends_on": ["storage_decl"], "impact": "制品仓库"},
    {"key": "pull_identity_ref", "group": "storage_artifact", "label": "拉取身份引用",
     "type": "reference", "required": False, "sensitive": "secret", "unit": None,
     "source": "target", "adapter": "target-read", "default": None,
     "override": "unspecified", "depends_on": ["repository"], "impact": "制品拉取身份"},
    # 项目扩展依赖
    {"key": "component_type", "group": "extension_dependency", "label": "组件类型",
     "type": "enum", "required": True, "sensitive": "public", "unit": None,
     "source": "draft", "adapter": "none", "default": None,
     "options": ["postgres", "redis", "kafka"], "override": "unspecified",
     "depends_on": [], "impact": "扩展依赖分类"},
    {"key": "version_constraint", "group": "extension_dependency", "label": "版本约束",
     "type": "string", "required": False, "sensitive": "public", "unit": None,
     "source": "draft", "adapter": "none", "default": None, "override": "unspecified",
     "depends_on": ["component_type"], "impact": "版本兼容"},
    {"key": "connection_ref", "group": "extension_dependency", "label": "连接引用",
     "type": "reference", "required": False, "sensitive": "masked", "unit": None,
     "source": "target", "adapter": "target-read", "default": None,
     "override": "unspecified", "depends_on": ["component_type"], "impact": "连接绑定"},
    {"key": "purpose", "group": "extension_dependency", "label": "用途", "type": "string",
     "required": False, "sensitive": "public", "unit": None, "source": "draft",
     "adapter": "none", "default": None, "override": "unspecified",
     "depends_on": [], "impact": "用途说明"},
]


def default_registry() -> dict:
    """返回内置参数定义的独立副本（key -> 定义）。"""
    bundle = build_registry(copy.deepcopy(_BUILTIN_SPECS))
    return bundle["fields"]
