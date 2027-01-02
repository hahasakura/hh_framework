"""HH Deploy Studio 来源清单（W01）：来源元数据、字段归属、脱敏、关联与离线回放契约。

本模块只处理合成/脱敏离线资料，不连接集群、不启动业务服务、不写业务表。
同名空间但目标 UID 不同不得连边；差异摘要（K08 digest）、执行计划摘要（K09 digest）
与制品/配置摘要必须按用途区分，不能以字符串相等替代用途核对。
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

TASK = "W01"
SCHEMA_VERSION = "1.0"
BUNDLE_SCHEMA = "hh-studio-source-bundle/1.0"
SOURCE_ORDER = ("workspace_lock", "k08_diff", "k09_verify", "batch_receipts")
SUPPORTED_MAJORS = ("1",)
DEFAULT_NOW = "2026-12-31T00:10:00Z"
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
FORMAT_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("inline-credential", re.compile(r"(?i)(?:password|passwd|pwd|token|api[_-]?key)=[^&\s]{4,}")),
)
ROOT = Path(__file__).resolve().parents[3]

CONTEXT_KEYS = ("authorized_partition", "workspace_id", "app", "env",
                "cluster_uid", "namespace", "generation")
BINDING_KEYS = CONTEXT_KEYS + ("evidence_ref",)


class CatalogError(Exception):
    """来源清单契约错误；只携带安全错误码与位置，不携带原始敏感值。"""

    def __init__(self, code: str, location: str = "root", detail=None):
        super().__init__(code)
        self.code = code
        self.location = location
        self.detail = detail


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def _utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_ts(text):
    if not isinstance(text, str) or not text.strip():
        return None
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# 来源清单与字段归属
# ---------------------------------------------------------------------------

def _field(source_id, field, *, owner, stable_key=False, digest_purpose=None,
           freshness="采集时/有效期字段缺失时标未知，不推断实时",
           redaction="allowlist 投影；丢弃未登记扩展字段",
           missing="缺失时显式记录缺口，不用默认值覆盖") -> dict:
    return {
        "sourceId": source_id,
        "field": field,
        "owner": owner,
        "formatVersion": "1.0",
        "stableKey": bool(stable_key),
        "digestPurpose": digest_purpose,
        "freshness": freshness,
        "redaction": redaction,
        "missingBehavior": missing,
    }


_OWNERS = {
    "workspace_lock": "engineering/cli/workspace/compose.py",
    "k08_diff": "engineering/k8s/planner/core.py",
    "k09_verify": "engineering/cli/deploy/apply.py",
    "batch_receipts": "engineering/k8s/receipts/deployment-receipts-sample.json",
}

_FIELD_ROWS = [
    _field("workspace_lock", "workspaceId", owner=_OWNERS["workspace_lock"], stable_key=True),
    _field("workspace_lock", "schemaVersion", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "framework.version", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "framework.digest", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "template.id", owner=_OWNERS["workspace_lock"], stable_key=True),
    _field("workspace_lock", "template.version", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "template.digest", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "contracts.version", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "contracts.digest", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "runtimeConfig.schemaVersion", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "runtimeConfig.digest", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "modules[].moduleId", owner=_OWNERS["workspace_lock"], stable_key=True),
    _field("workspace_lock", "modules[].semver", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "modules[].digest", owner=_OWNERS["workspace_lock"]),
    _field("workspace_lock", "artifacts[].name", owner=_OWNERS["workspace_lock"], stable_key=True),
    _field("workspace_lock", "artifacts[].digest", owner=_OWNERS["workspace_lock"]),
    _field("k08_diff", "schemaVersion", owner=_OWNERS["k08_diff"]),
    _field("k08_diff", "task", owner=_OWNERS["k08_diff"]),
    _field("k08_diff", "mode", owner=_OWNERS["k08_diff"]),
    _field("k08_diff", "targetUid", owner=_OWNERS["k08_diff"], stable_key=True),
    _field("k08_diff", "namespace", owner=_OWNERS["k08_diff"], stable_key=True),
    _field("k08_diff", "digest", owner=_OWNERS["k08_diff"], stable_key=True,
           digest_purpose="difference",
           freshness="离线计划无执行授权时效；不得据此声称目标当前未变化"),
    _field("k08_diff", "affectedResources", owner=_OWNERS["k08_diff"]),
    _field("k08_diff", "unverified", owner=_OWNERS["k08_diff"]),
    _field("k08_diff", "diff", owner=_OWNERS["k08_diff"],
           redaction="按已登记字段投影，配置仅保留键名/摘要/变更类型；敏感值扫描移除"),
    _field("k09_verify", "schemaVersion", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "intent", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "uid", owner=_OWNERS["k09_verify"], stable_key=True),
    _field("k09_verify", "digest", owner=_OWNERS["k09_verify"], stable_key=True,
           digest_purpose="execution-plan",
           freshness="核验报告无有效期字段时标未知；过期/缺失不判为当前成功"),
    _field("k09_verify", "verified", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "steps", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "receipt", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "verify.instances", owner=_OWNERS["k09_verify"],
           freshness="观测时刻未提供时标未知，不推断当前副本状态"),
    _field("k09_verify", "verify.modules", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "verify.runtimeDigest", owner=_OWNERS["k09_verify"],
           digest_purpose="artifact",
           freshness="运行观测时刻未提供时标未知"),
    _field("k09_verify", "verify.configDigest", owner=_OWNERS["k09_verify"], digest_purpose="config"),
    _field("k09_verify", "verify.migrationDigest", owner=_OWNERS["k09_verify"], digest_purpose="migration"),
    _field("k09_verify", "verify.routeChecked", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "verify.image", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "verify.version", owner=_OWNERS["k09_verify"]),
    _field("k09_verify", "verify.configVersion", owner=_OWNERS["k09_verify"]),
    _field("batch_receipts", "receipts.app_id", owner=_OWNERS["batch_receipts"], stable_key=True),
    _field("batch_receipts", "receipts.env", owner=_OWNERS["batch_receipts"], stable_key=True),
    _field("batch_receipts", "receipts.batch_id", owner=_OWNERS["batch_receipts"], stable_key=True),
    _field("batch_receipts", "receipts.digest", owner=_OWNERS["batch_receipts"], digest_purpose="artifact"),
    _field("batch_receipts", "receipts.config_digest", owner=_OWNERS["batch_receipts"], digest_purpose="config"),
    _field("batch_receipts", "receipts.ready_replicas", owner=_OWNERS["batch_receipts"]),
    _field("batch_receipts", "receipts.desired_replicas", owner=_OWNERS["batch_receipts"]),
    _field("batch_receipts", "receipts.traffic_measured", owner=_OWNERS["batch_receipts"]),
    _field("batch_receipts", "receipts.traffic_ratio", owner=_OWNERS["batch_receipts"]),
    _field("batch_receipts", "receipts.traffic_source", owner=_OWNERS["batch_receipts"]),
    _field("batch_receipts", "receipts.receipt_ref", owner=_OWNERS["batch_receipts"], stable_key=True),
    _field("batch_receipts", "receipts.observed_at", owner=_OWNERS["batch_receipts"],
           freshness="按 UTC 与有效截止比较；过期转历史仍可读"),
    _field("batch_receipts", "receipts.expires_at", owner=_OWNERS["batch_receipts"],
           freshness="到期时立即转历史；无有效截止标未知"),
    _field("batch_receipts", "receipts.source_trusted", owner=_OWNERS["batch_receipts"],
           redaction="输入自声明忽略，不作为信任依据"),
]


def field_ownership_table() -> list[dict]:
    """字段归属与脱敏/缺失降级表，逐字段可核对。"""
    return copy.deepcopy(_FIELD_ROWS)


_SOURCE_META = {
    "workspace_lock": {
        "title": "工作区锁",
        "producer": _OWNERS["workspace_lock"],
        "upstream_path": "engineering/fixtures/manifests/workspace.lock.json",
        "format_version": "1.0",
        "supported_majors": ["1"],
        "stable_keys": ["workspaceId", "framework.name", "template.id", "modules.moduleId", "artifacts.name"],
        "correlation_keys": ["workspaceId"],
        "freshness": {
            "fields": ["capturedAt", "expiresAt"],
            "rule": "固定采集时刻；到期立即转历史但保持可读；缺失时间标未知，不推断实时",
            "expiredReadable": True,
            "realtime": False,
        },
        "redaction": {
            "strategy": "allowlist+drop-sensitive",
            "rules": ["allowlist-projection", "sensitive-key-removed", "credential-value-redacted",
                      "self-claim-ignored"],
            "rawValuesExported": False,
            "selfClaimsIgnored": True,
        },
        "missing_fallback": {
            "status": "missing",
            "label": "缺少版本锁",
            "message": "缺少版本锁，无法确认目标版本；仅显示可验证声明",
        },
    },
    "k08_diff": {
        "title": "K08 差异",
        "producer": _OWNERS["k08_diff"],
        "upstream_path": None,
        "format_version": "1.0",
        "supported_majors": ["1"],
        "stable_keys": ["targetUid", "namespace", "digest"],
        "correlation_keys": ["targetUid", "namespace"],
        "freshness": {
            "fields": ["mode", "unverified"],
            "rule": "离线差异无执行时效；只读回放不声称目标此刻未变化",
            "expiredReadable": True,
            "realtime": False,
        },
        "redaction": {
            "strategy": "allowlist+drop-sensitive",
            "rules": ["allowlist-projection", "sensitive-key-removed", "credential-value-redacted",
                      "config-key-name-only"],
            "rawValuesExported": False,
            "selfClaimsIgnored": True,
        },
        "missing_fallback": {
            "status": "missing",
            "label": "缺少 K08 差异",
            "message": "未提供 K08 差异，无法核对声明与观测变化；保留缺口不补造差异",
        },
    },
    "k09_verify": {
        "title": "K09 核验",
        "producer": _OWNERS["k09_verify"],
        "upstream_path": None,
        "format_version": "1.0",
        "supported_majors": ["1"],
        "stable_keys": ["uid", "digest"],
        "correlation_keys": ["uid"],
        "freshness": {
            "fields": ["verified", "steps", "verify"],
            "rule": "核验无有效期字段时标未知；过期或缺失不判为当前通过",
            "expiredReadable": True,
            "realtime": False,
        },
        "redaction": {
            "strategy": "allowlist+drop-sensitive",
            "rules": ["allowlist-projection", "sensitive-key-removed", "credential-value-redacted"],
            "rawValuesExported": False,
            "selfClaimsIgnored": True,
        },
        "missing_fallback": {
            "status": "missing",
            "label": "缺少 K09 核验",
            "message": "未提供 K09 核验，实例与业务观察证据不可用；不推断已部署成功",
        },
    },
    "batch_receipts": {
        "title": "批次回执样本",
        "producer": _OWNERS["batch_receipts"],
        "upstream_path": "engineering/k8s/receipts/deployment-receipts-sample.json",
        "format_version": "sample-1.0",
        "supported_majors": ["1"],
        "stable_keys": ["receipts.receipt_ref", "receipts.app_id", "receipts.env", "receipts.batch_id"],
        "correlation_keys": ["app_id", "env"],
        "freshness": {
            "fields": ["receipts.observed_at", "receipts.expires_at"],
            "rule": "按 UTC 比较；到期立即转历史但保持可读；无实测窗口标未知",
            "expiredReadable": True,
            "realtime": False,
        },
        "redaction": {
            "strategy": "allowlist+drop-sensitive",
            "rules": ["allowlist-projection", "sensitive-key-removed", "credential-value-redacted",
                      "self-claim-ignored"],
            "rawValuesExported": False,
            "selfClaimsIgnored": True,
        },
        "missing_fallback": {
            "status": "missing",
            "label": "缺少批次回执",
            "message": "未提供批次回执样本；流量显示未测量，不补造比例或集群唯一身份",
        },
    },
}


def source_catalog_entries() -> list[dict]:
    """按固定顺序返回来源清单，每个来源标明版本、稳定键、时效、脱敏规则与缺失降级。"""
    out = []
    for source_id in SOURCE_ORDER:
        entry = copy.deepcopy(_SOURCE_META[source_id])
        entry["source_id"] = source_id
        entry["fields"] = [copy.deepcopy(row) for row in _FIELD_ROWS if row["sourceId"] == source_id]
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# 值清洗、上下文与时效
# ---------------------------------------------------------------------------

def _scan_redact(value, path: str, removed: list, replaced: list):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            if key in ("source_trusted", "sanitized"):
                removed.append({"path": here, "reason": "self-claim-ignored"})
                continue
            if SENSITIVE_KEY_RE.search(str(key)):
                removed.append({"path": here, "reason": "sensitive-key"})
                continue
            out[key] = _scan_redact(item, here, removed, replaced)
        return out
    if isinstance(value, list):
        return [_scan_redact(item, f"{path}[{i}]", removed, replaced)
                for i, item in enumerate(value)]
    if isinstance(value, str):
        for reason, pattern in VALUE_PATTERNS:
            if pattern.search(value):
                replaced.append({"path": path, "reason": reason})
                return "[REDACTED]"
        return value
    return value


def _redaction_receipt(removed: list, replaced: list) -> dict:
    rules = sorted({item["reason"] for item in removed + replaced})
    body = {
        "removedFields": [dict(item) for item in removed],
        "replacedValues": [dict(item) for item in replaced],
        "rulesApplied": rules,
        "rawValuesExported": False,
    }
    body["receiptId"] = digest_of(body)
    return body


def normalize_context(context) -> dict:
    """只保留获准上下文键；环境别名仅作展示，不进入关联键。"""
    if not isinstance(context, dict):
        return {}
    out = {}
    for key in CONTEXT_KEYS:
        if key in context and context[key] not in (None, ""):
            out[key] = context[key]
    if "generation" in out and isinstance(out["generation"], str) and out["generation"].isdigit():
        out["generation"] = int(out["generation"])
    return out


def _normalize_binding(binding) -> dict | None:
    if not isinstance(binding, dict):
        return None
    aliases = {
        "target_uid": "cluster_uid",
        "clusterUid": "cluster_uid",
        "workspaceId": "workspace_id",
        "appId": "app",
        "app_id": "app",
        "envAlias": "env_alias",
    }
    source = {}
    for key, value in binding.items():
        source[aliases.get(key, key)] = value
    out = {}
    for key in BINDING_KEYS:
        if key in source and source[key] not in (None, ""):
            out[key] = source[key]
    if "env_alias" in source and source["env_alias"] not in (None, ""):
        out["env_alias"] = source["env_alias"]
    return out or None


def join_target(left, right) -> dict:
    """按可信目标绑定连接两个来源；同名空间不同 UID 必须拒绝。"""
    left_b = _normalize_binding(left)
    right_b = _normalize_binding(right)
    if not left_b or not right_b:
        return {"linked": False, "reason": "MISSING_TRUSTED_TARGET_BINDING",
                "keysMatched": [], "detail": {"leftPresent": bool(left_b), "rightPresent": bool(right_b)}}
    required = ("cluster_uid", "namespace", "workspace_id", "app", "env")
    missing = [key for key in required if key not in left_b or key not in right_b]
    if missing:
        return {"linked": False, "reason": "MISSING_TRUSTED_TARGET_BINDING",
                "keysMatched": [], "detail": {"missingKeys": missing}}
    same_namespace = left_b["namespace"] == right_b["namespace"]
    same_env = left_b["env"] == right_b["env"]
    if left_b["cluster_uid"] != right_b["cluster_uid"]:
        return {
            "linked": False,
            "reason": "SAME_NAME_DIFFERENT_TARGET_UID",
            "keysMatched": [],
            "detail": {
                "sameNamespace": same_namespace,
                "sameEnvAlias": same_env,
                "leftTargetUid": left_b["cluster_uid"],
                "rightTargetUid": right_b["cluster_uid"],
                "leftNamespace": left_b["namespace"],
                "rightNamespace": right_b["namespace"],
            },
        }
    checks = (
        ("namespace", "NAMESPACE_MISMATCH"),
        ("workspace_id", "WORKSPACE_MISMATCH"),
        ("app", "APP_MISMATCH"),
        ("env", "ENV_MISMATCH"),
    )
    matched = ["cluster_uid"]
    for key, reason in checks:
        if left_b[key] != right_b[key]:
            return {"linked": False, "reason": reason, "keysMatched": matched,
                    "detail": {"key": key, "left": left_b[key], "right": right_b[key]}}
        matched.append(key)
    for key, reason in (("authorized_partition", "PARTITION_MISMATCH"),
                        ("generation", "GENERATION_MISMATCH")):
        if key in left_b and key in right_b:
            if left_b[key] != right_b[key]:
                return {"linked": False, "reason": reason, "keysMatched": matched,
                        "detail": {"key": key, "left": left_b[key], "right": right_b[key]}}
            matched.append(key)
    return {
        "linked": True,
        "reason": "TARGET_CONTEXT_MATCH",
        "keysMatched": matched,
        "detail": {"sameNamespace": True, "sameEnvAlias": True},
        "evidenceRefs": [v for v in (left_b.get("evidence_ref"), right_b.get("evidence_ref")) if v],
    }


def _freshness(collected_at, expires_at, now: str) -> dict:
    evaluated_at = now if isinstance(now, str) and _parse_ts(now) else _utcnow()
    base = {
        "collectedAt": collected_at if isinstance(collected_at, str) else None,
        "expiresAt": expires_at if isinstance(expires_at, str) else None,
        "evaluatedAt": evaluated_at,
        "readable": True,
        "realtime": False,
    }
    if not collected_at and not expires_at:
        return dict(base, state="unknown", reason="MISSING_TRUSTED_TIME")
    if not collected_at or not expires_at:
        return dict(base, state="unknown", reason="INCOMPLETE_TIME_WINDOW")
    collected = _parse_ts(collected_at)
    expires = _parse_ts(expires_at)
    evaluated = _parse_ts(evaluated_at)
    if not collected or not expires or not evaluated:
        return dict(base, state="unknown", reason="INVALID_TIME_FORMAT")
    if expires < collected:
        return dict(base, state="unknown", reason="INVALID_TIME_ORDER")
    if evaluated >= expires:
        return dict(base, state="expired_history", reason="EXPIRED_AT_OR_BEFORE_EVALUATION",
                    historyReadable=True)
    return dict(base, state="current", reason="WITHIN_VALIDITY_WINDOW")


def _combine_freshness(items: list[dict]) -> dict:
    if not items:
        return {"state": "unknown", "reason": "NO_RECORDS", "readable": True, "realtime": False,
                "collectedAt": None, "expiresAt": None, "evaluatedAt": None, "records": []}
    states = {item["state"] for item in items}
    if len(states) == 1:
        state = next(iter(states))
    elif "unknown" in states:
        state = "unknown"
    elif states == {"current", "expired_history"}:
        state = "mixed"
    else:
        state = "unknown"
    return {
        "state": state,
        "reason": "AGGREGATED_FROM_RECORDS",
        "readable": all(item.get("readable") for item in items),
        "realtime": False,
        "collectedAt": items[0].get("collectedAt"),
        "expiresAt": items[-1].get("expiresAt"),
        "evaluatedAt": items[0].get("evaluatedAt"),
        "records": items,
    }


def _format_state(payload, source_id):
    if not isinstance(payload, dict):
        return None, ("INVALID_FORMAT", "missing payload")
    version = payload.get("schemaVersion")
    if version is None:
        version = payload.get("formatVersion")
    if version is None and source_id == "batch_receipts" and payload.get("operation") == "API-073" \
            and isinstance(payload.get("receipts"), list):
        return "sample-1.0", None
    if version is None:
        return None, ("INVALID_FORMAT", "missing format version")
    if not isinstance(version, str) or not FORMAT_RE.match(version):
        return version, ("INVALID_FORMAT", "invalid format version")
    if version.split(".")[0] not in SUPPORTED_MAJORS:
        return version, ("UNKNOWN_MAJOR_VERSION", "unsupported major version")
    return version, None


def _invalid(location: str):
    raise CatalogError("INVALID_FORMAT", location)


def _require_str(doc, key, location=None, *, sha=False):
    value = doc.get(key) if isinstance(doc, dict) else None
    if not isinstance(value, str) or not value.strip():
        _invalid(location or key)
    if sha and not SHA256_RE.match(value):
        _invalid(location or key)
    return value


def _sha_ref(value: str, purpose: str, field: str, canonical_version: str = "1.0") -> dict:
    return {
        "value": value,
        "algorithm": "sha256",
        "purpose": purpose,
        "canonicalVersion": canonical_version,
        "field": field,
    }


def _pick(doc, keys):
    if not isinstance(doc, dict):
        return {}
    return {key: copy.deepcopy(doc[key]) for key in keys if key in doc}


# ---------------------------------------------------------------------------
# 四个来源的归一化投影
# ---------------------------------------------------------------------------

def _normalize_workspace(doc: dict):
    workspace_id = _require_str(doc, "workspaceId")
    required = ("framework", "template", "contracts", "inputs", "modules",
                "capabilities", "runtimeConfig", "artifacts")
    for key in required:
        if key not in doc:
            _invalid(key)
    for key in ("framework", "template", "contracts", "runtimeConfig"):
        if not isinstance(doc[key], dict):
            _invalid(key)
    modules = doc.get("modules")
    artifacts = doc.get("artifacts")
    inputs = doc.get("inputs")
    capabilities = doc.get("capabilities")
    if not isinstance(modules, list) or not modules or any(not isinstance(m, dict) for m in modules):
        _invalid("modules")
    if not isinstance(artifacts, list) or not artifacts or any(not isinstance(a, dict) for a in artifacts):
        _invalid("artifacts")
    if not isinstance(inputs, list) or not inputs or any(not isinstance(i, dict) for i in inputs):
        _invalid("inputs")
    if not isinstance(capabilities, list) or any(not isinstance(c, dict) for c in capabilities):
        _invalid("capabilities")
    framework = doc["framework"]
    if not all(isinstance(framework.get(k), str) and framework.get(k) for k in ("name", "version", "digest")):
        _invalid("framework")
    template = doc["template"]
    if not all(isinstance(template.get(k), str) and template.get(k) for k in ("id", "version", "digest")):
        _invalid("template")
    record = {
        "workspaceId": workspace_id,
        "lockState": "locked",
        "framework": _pick(framework, ("name", "version", "digest")),
        "template": _pick(template, ("id", "version", "digest")),
        "contracts": _pick(doc.get("contracts"), ("version", "digest")),
        "runtimeConfig": _pick(doc.get("runtimeConfig"),
                               ("schemaRef", "schemaId", "schemaVersion", "digest")),
        "inputs": [_pick(i, ("path", "digest")) for i in inputs],
        "modules": [_pick(m, ("moduleId", "semver", "digest")) for m in modules],
        "capabilities": [_pick(c, ("id", "version", "owner", "moduleId")) for c in capabilities],
        "artifacts": [_pick(a, ("name", "digest")) for a in artifacts],
        "declarationsOnly": False,
    }
    return record


def _normalize_k08(doc: dict):
    target_uid = _require_str(doc, "targetUid")
    namespace = _require_str(doc, "namespace")
    digest = _require_str(doc, "digest", sha=True)
    if "mode" in doc and not isinstance(doc["mode"], str):
        _invalid("mode")
    if not isinstance(doc.get("diff"), dict):
        _invalid("diff")
    if not isinstance(doc.get("unverified"), list):
        _invalid("unverified")
    if not isinstance(doc.get("affectedResources"), list):
        _invalid("affectedResources")
    affected = []
    for item in doc["affectedResources"]:
        if not isinstance(item, dict) or not item.get("kind") or not item.get("name"):
            _invalid("affectedResources")
        affected.append(_pick(item, ("kind", "name", "operation")))
    diff = copy.deepcopy(doc["diff"])
    return {
        "mode": doc.get("mode", "offline"),
        "target": {"clusterUid": target_uid, "namespace": namespace},
        "digest": _sha_ref(digest, "difference", "k08.diff.digest"),
        "readOnlyPlan": True,
        "writeAuthorized": False,
        "affectedResources": affected,
        "unverified": [str(item) for item in doc["unverified"]],
        "diff": diff,
    }


def _normalize_k09(doc: dict, binding):
    uid = _require_str(doc, "uid")
    digest = _require_str(doc, "digest", sha=True)
    verified = doc.get("verified")
    if not isinstance(verified, bool):
        _invalid("verified")
    if "steps" in doc and not isinstance(doc["steps"], list):
        _invalid("steps")
    verify = doc.get("verify")
    if verified and not isinstance(verify, dict):
        _invalid("verify")
    if verify is not None and not isinstance(verify, dict):
        _invalid("verify")
    steps = []
    for step in doc.get("steps") or []:
        if not isinstance(step, dict):
            _invalid("steps")
        steps.append(_pick(step, ("name", "status", "receipt")))
    receipt = _pick(doc.get("receipt"), (
        "verified", "instances", "version", "runtimeDigest", "image", "configDigest",
        "migrationDigest", "routeChecked", "modules", "configVersion", "pageStatus",
        "readyStatus", "liveStatus", "migrationManifest"))
    verify_out = _pick(verify, (
        "verified", "instances", "version", "runtimeDigest", "image", "pageStatus",
        "readyStatus", "liveStatus", "modules", "configVersion", "migrationManifest",
        "migrationDigest", "configDigest", "routeChecked"))
    namespace = binding.get("namespace") if isinstance(binding, dict) else None
    record = {
        "intent": doc.get("intent", "verify"),
        "target": {"clusterUid": uid, "namespace": namespace},
        "uid": uid,
        "digest": _sha_ref(digest, "execution-plan", "k09.planDigest"),
        "verified": verified,
        "steps": steps,
        "receipt": receipt,
        "verify": verify_out,
    }
    refs = {}
    if isinstance(verify_out.get("runtimeDigest"), str):
        refs["runtimeDigest"] = _sha_ref(verify_out["runtimeDigest"], "artifact",
                                         "k09.verify.runtimeDigest")
    if isinstance(verify_out.get("configDigest"), str):
        refs["configDigest"] = _sha_ref(verify_out["configDigest"], "config",
                                        "k09.verify.configDigest")
    if isinstance(verify_out.get("migrationDigest"), str):
        refs["migrationDigest"] = _sha_ref(verify_out["migrationDigest"], "migration",
                                           "k09.verify.migrationDigest")
    if refs:
        record["digestRefs"] = refs
    return record


def _normalize_receipts(doc: dict):
    receipts = doc.get("receipts")
    if not isinstance(receipts, list):
        _invalid("receipts")
    allow = ("app_id", "env", "batch_id", "digest", "config_digest", "ready_replicas",
             "desired_replicas", "traffic_measured", "traffic_ratio", "traffic_source",
             "receipt_ref", "observed_at", "expires_at")
    out = []
    for index, item in enumerate(receipts):
        if not isinstance(item, dict):
            _invalid(f"receipts[{index}]")
        for key in ("app_id", "env", "batch_id", "digest", "config_digest", "receipt_ref",
                    "observed_at", "expires_at"):
            _require_str(item, key, f"receipts[{index}].{key}")
        if not isinstance(item.get("traffic_measured"), bool):
            _invalid(f"receipts[{index}].traffic_measured")
        replicas = item.get("ready_replicas")
        desired = item.get("desired_replicas")
        if not isinstance(replicas, int) or not isinstance(desired, int) or replicas < 0 \
                or desired < 0 or replicas > desired:
            _invalid(f"receipts[{index}].replicas")
        ratio = item.get("traffic_ratio")
        if item["traffic_measured"]:
            if not isinstance(ratio, (int, float)) or not 0 <= ratio <= 1:
                _invalid(f"receipts[{index}].traffic_ratio")
        elif ratio is not None:
            _invalid(f"receipts[{index}].traffic_ratio")
        record = _pick(item, allow)
        record["digestRef"] = _sha_ref(item["digest"], "artifact",
                                       f"receipts[{index}].digest") \
            if SHA256_RE.match(item["digest"]) else {
                "value": item["digest"], "algorithm": None, "purpose": "artifact",
                "canonicalVersion": "1.0", "field": f"receipts[{index}].digest"}
        record["configDigestRef"] = {
            "value": item["config_digest"], "algorithm": None, "purpose": "config",
            "canonicalVersion": "1.0", "field": f"receipts[{index}].config_digest"}
        out.append(record)
    return out


def _binding_conflict(source_id: str, records, binding):
    if not binding:
        return None
    if source_id == "workspace_lock":
        if binding.get("workspace_id") and binding["workspace_id"] != records.get("workspaceId"):
            return "WORKSPACE_MISMATCH"
    elif source_id == "k08_diff":
        target = records.get("target") or {}
        if binding.get("cluster_uid") and binding["cluster_uid"] != target.get("clusterUid"):
            return "TARGET_UID_MISMATCH"
        if binding.get("namespace") and binding["namespace"] != target.get("namespace"):
            return "NAMESPACE_MISMATCH"
    elif source_id == "k09_verify":
        target = records.get("target") or {}
        if binding.get("cluster_uid") and binding["cluster_uid"] != target.get("clusterUid"):
            return "TARGET_UID_MISMATCH"
    elif source_id == "batch_receipts":
        if binding.get("app") and any(r.get("app_id") != binding["app"] for r in records):
            return "APP_MISMATCH"
        if binding.get("env") and any(r.get("env") != binding["env"] for r in records):
            return "ENV_MISMATCH"
    return None


# ---------------------------------------------------------------------------
# 读取来源
# ---------------------------------------------------------------------------

def load_source(source_id: str, payload, *, host_trusted: bool = False, binding=None,
                now: str | None = None, collected_at: str | None = None,
                expires_at: str | None = None) -> dict:
    """读取并归一化一个来源；未知主版本、格式错误、空态、缺失降级均可区分。"""
    if source_id not in SOURCE_ORDER:
        raise CatalogError("UNKNOWN_SOURCE", "source_id")
    evaluated_now = now or _utcnow()
    meta = _SOURCE_META[source_id]
    norm_binding = _normalize_binding(binding)
    base = {
        "sourceId": source_id,
        "title": meta["title"],
        "formatVersion": None,
        "supportedMajors": list(meta["supported_majors"]),
        "trusted": bool(host_trusted),
        "trustBasis": "host-approved" if host_trusted else "unverified-self-report",
        "binding": None,
        "records": None,
        "redaction": _redaction_receipt([], []),
        "freshness": _freshness(None, None, evaluated_now),
        "fallback": None,
        "gaps": [],
    }
    if payload is None:
        base.update(state="missing", gaps=[{"code": "SOURCE_MISSING", "location": source_id}],
                    fallback=copy.deepcopy(meta["missing_fallback"]),
                    freshness=dict(base["freshness"], state="unavailable", readable=False,
                                   reason="SOURCE_MISSING"))
        return base
    if payload == {}:
        base.update(state="empty", gaps=[{"code": "SOURCE_EMPTY", "location": source_id}],
                    fallback={"status": "empty", "label": meta["title"] + "为空",
                              "message": meta["missing_fallback"]["message"]},
                    freshness=dict(base["freshness"], state="unavailable", readable=False,
                                   reason="SOURCE_EMPTY"))
        return base
    if not isinstance(payload, dict):
        base.update(state="invalid_format", formatVersion=None,
                    errorCode="INVALID_FORMAT",
                    gaps=[{"code": "INVALID_FORMAT", "location": "root"}],
                    message="报告格式错误：根节点必须为对象",
                    freshness=dict(base["freshness"], state="unavailable", readable=False,
                                   reason="INVALID_FORMAT"))
        return base
    version, version_error = _format_state(payload, source_id)
    base["formatVersion"] = version
    if version_error:
        code, detail = version_error
        if code == "UNKNOWN_MAJOR_VERSION":
            base.update(state="unsupported_version", errorCode=code,
                        message=f"未知主版本 {version}，拒绝解析；支持主版本 1",
                        gaps=[{"code": code, "location": "schemaVersion", "detail": detail}],
                        freshness=dict(base["freshness"], state="unavailable", readable=False,
                                       reason=code))
        else:
            base.update(state="invalid_format", errorCode=code,
                        message="报告格式错误：格式版本缺失或非法",
                        gaps=[{"code": code, "location": "schemaVersion", "detail": detail}],
                        freshness=dict(base["freshness"], state="unavailable", readable=False,
                                       reason=code))
        return base
    removed, replaced = [], []
    sanitized = _scan_redact(payload, source_id, removed, replaced)
    base["redaction"] = _redaction_receipt(removed, replaced)
    try:
        if source_id == "workspace_lock":
            records = _normalize_workspace(sanitized)
            fresh = _freshness(collected_at, expires_at, evaluated_now)
        elif source_id == "k08_diff":
            records = _normalize_k08(sanitized)
            fresh = _freshness(collected_at or doc_time(payload, "observedAt"),
                               expires_at or doc_time(payload, "expiresAt"), evaluated_now)
            records["freshness"] = fresh
        elif source_id == "k09_verify":
            records = _normalize_k09(sanitized, norm_binding)
            fresh = _freshness(collected_at or doc_time(payload, "observedAt"),
                               expires_at or doc_time(payload, "expiresAt"), evaluated_now)
            records["freshness"] = fresh
        else:
            records = _normalize_receipts(sanitized)
            if not records:
                base.update(state="empty", records=None,
                            gaps=[{"code": "SOURCE_EMPTY", "location": "receipts"}],
                            fallback={"status": "empty", "label": "批次回执为空",
                                      "message": meta["missing_fallback"]["message"]},
                            freshness=dict(base["freshness"], state="unavailable", readable=False,
                                           reason="SOURCE_EMPTY"))
                return base
            fresh_items = [_freshness(r.get("observed_at"), r.get("expires_at"), evaluated_now)
                           for r in records]
            fresh = _combine_freshness(fresh_items)
    except CatalogError as exc:
        base.update(state="invalid_format", errorCode=exc.code,
                    message=f"报告格式错误：{exc.location}",
                    gaps=[{"code": exc.code, "location": exc.location}],
                    freshness=dict(base["freshness"], state="unavailable", readable=False,
                                   reason="INVALID_FORMAT"))
        return base
    conflict = _binding_conflict(source_id, records, norm_binding)
    if conflict:
        base["bindingRejection"] = {"reason": conflict,
                                    "evidenceRef": (norm_binding or {}).get("evidence_ref")}
        base["binding"] = None
    else:
        base["binding"] = norm_binding
        if norm_binding and norm_binding.get("namespace"):
            if source_id == "k08_diff":
                records["target"]["namespace"] = norm_binding["namespace"]
            elif source_id == "k09_verify":
                records["target"]["namespace"] = norm_binding["namespace"]
    base.update(state="ok", records=records, freshness=fresh)
    return base


def doc_time(doc: dict, key: str):
    value = doc.get(key)
    return value if isinstance(value, str) and value else None


# ---------------------------------------------------------------------------
# 脱敏摘要、关联表、摘要语义
# ---------------------------------------------------------------------------

def _digest_ref(value: str | dict, purpose: str, algorithm: str = "sha256",
                canonical_version: str = "1.0", field: str | None = None) -> dict:
    if isinstance(value, dict):
        raw = value.get("digest", value.get("value"))
        purpose = value.get("purpose", purpose)
        algorithm = value.get("algorithm") or algorithm
        canonical_version = value.get("canonicalVersion") or canonical_version
        field = value.get("field", field)
        value = raw
    return {
        "digest": value,
        "purpose": purpose,
        "algorithm": algorithm,
        "canonicalVersion": canonical_version,
        "field": field,
    }


def _coerce_ref(ref) -> dict:
    if not isinstance(ref, dict):
        raise CatalogError("INVALID_DIGEST_REF", "digest")
    value = ref.get("digest", ref.get("value"))
    algorithm = ref.get("algorithm")
    if not algorithm and isinstance(value, str) and ":" in value:
        algorithm = value.split(":", 1)[0]
    return {
        "digest": value,
        "purpose": ref.get("purpose"),
        "algorithm": algorithm,
        "canonicalVersion": ref.get("canonicalVersion", ref.get("canonical_version", "1.0")),
        "field": ref.get("field"),
    }


def digest_ref(digest: str, *, purpose: str, algorithm: str | None = None,
               canonical_version: str = "1.0", field: str | None = None) -> dict:
    """构造带用途/算法/规范版本的摘要引用，判定时始终使用完整值。"""
    if not isinstance(digest, str) or not digest:
        raise CatalogError("INVALID_DIGEST", field or "digest")
    if algorithm is None and ":" in digest:
        algorithm = digest.split(":", 1)[0]
    return _digest_ref(digest, purpose, algorithm or "sha256", canonical_version, field)


def compare_digests(left, right) -> dict:
    """按用途、算法、规范版本与完整值比较摘要；任一语义不同即不可比较。"""
    lref, rref = _coerce_ref(left), _coerce_ref(right)
    base = {"left": lref, "right": rref}
    if lref["purpose"] != rref["purpose"]:
        return dict(base, comparable=False, equal=None, status="incomparable",
                    reason="DIGEST_PURPOSE_MISMATCH")
    if lref["algorithm"] != rref["algorithm"]:
        return dict(base, comparable=False, equal=None, status="incomparable",
                    reason="DIGEST_ALGORITHM_MISMATCH")
    if lref["canonicalVersion"] != rref["canonicalVersion"]:
        return dict(base, comparable=False, equal=None, status="incomparable",
                    reason="DIGEST_CANONICAL_VERSION_MISMATCH")
    equal = lref["digest"] == rref["digest"]
    return dict(base, comparable=True, equal=equal,
                status="consistent" if equal else "drift",
                reason="DIGEST_EQUAL" if equal else "DIGEST_VALUE_MISMATCH")


def _extract_record(doc, source_id=None):
    if isinstance(doc, dict) and "records" in doc:
        records = doc["records"]
        if isinstance(records, list):
            return records[0] if records else None
        return records
    return doc


def compare_plan_digests(diff_doc, verify_doc, *, explicit_binding=None) -> dict:
    """核对差异摘要与执行计划摘要；缺少可信生产方绑定时不得视为同一计划。"""
    left = _extract_record(diff_doc, "k08_diff")
    right = _extract_record(verify_doc, "k09_verify")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return {"linked": False, "asExecutionDigest": False,
                "reason": "MISSING_DIGEST_DOCUMENT", "comparison": None,
                "requiredBinding": "trusted-producer-plan-binding"}
    lref = _digest_ref(left.get("digest"), "difference", field="k08.diff.digest")
    rref = _digest_ref(right.get("digest"), "execution-plan", field="k09.planDigest")
    comparison = compare_digests(lref, rref)
    if explicit_binding and explicit_binding.get("trusted") is True \
            and explicit_binding.get("evidenceRef"):
        return {
            "linked": True,
            "asExecutionDigest": False,
            "reason": "TRUSTED_PRODUCER_BINDING",
            "comparison": comparison,
            "bindingEvidenceRef": explicit_binding["evidenceRef"],
            "requiredBinding": "trusted-producer-plan-binding",
        }
    reason = "DIFFERENT_DIGEST_PURPOSE" if lref["purpose"] != rref["purpose"] \
        else "MISSING_TRUSTED_PLAN_BINDING"
    return {
        "linked": False,
        "asExecutionDigest": False,
        "reason": reason,
        "comparison": comparison,
        "requiredBinding": "trusted-producer-plan-binding",
    }


def _records_of(result):
    records = result.get("records") if isinstance(result, dict) else None
    return records


def correlate_sources(loaded_sources, *, context=None, bindings=None) -> dict:
    """建立来源关联证据表；无宿主绑定或同名不同 UID 时拒绝连边。"""
    if isinstance(loaded_sources, list):
        loaded = {item.get("sourceId"): item for item in loaded_sources if isinstance(item, dict)}
    else:
        loaded = dict(loaded_sources or {})
    key_policy = {
        "joinKeys": ["workspace_id", "app", "env", "cluster_uid", "namespace",
                     "authorized_partition", "generation"],
        "displayOnly": ["env_alias"],
        "forbiddenAsJoinKey": ["env_alias", "namespace_alone"],
        "trustBasis": "宿主提供获准绑定并以目标 UID/命名空间核对；输入自声明不采信",
    }
    norm_ctx = normalize_context(context)
    ctx_binding = dict(norm_ctx)
    ctx_binding.setdefault("evidence_ref", "host://authorized-context")
    eligible = {}
    rejected = []
    isolated_candidates = []
    for source_id, result in loaded.items():
        if not isinstance(result, dict):
            rejected.append({"source": source_id, "reason": "INVALID_SOURCE_RESULT"})
            continue
        if result.get("state") != "ok":
            rejected.append({"source": source_id, "reason": "SOURCE_NOT_READY",
                             "detail": result.get("state")})
            continue
        binding_for = None
        if isinstance(bindings, dict) and bindings.get(source_id) is not None:
            binding_for = _normalize_binding(bindings[source_id])
        if binding_for is None:
            binding_for = result.get("binding")
        if binding_for is None:
            reason = (result.get("bindingRejection") or {}).get("reason",
                                                                 "MISSING_TRUSTED_TARGET_BINDING")
            rejected.append({"source": source_id, "reason": reason, "detail": "binding missing"})
            continue
        if not norm_ctx or any(key not in norm_ctx for key in
                               ("cluster_uid", "namespace", "workspace_id", "app", "env")):
            rejected.append({"source": source_id, "reason": "MISSING_TRUSTED_CONTEXT"})
            continue
        ctx_join = join_target(binding_for, ctx_binding)
        if not ctx_join["linked"]:
            rejected.append({
                "source": source_id,
                "reason": ctx_join["reason"],
                "detail": ctx_join.get("detail", {}),
            })
            continue
        eligible[source_id] = dict(result, binding=binding_for)
        isolated_candidates.append(source_id)
    edge_pairs = (("workspace_lock", "k08_diff"), ("k08_diff", "k09_verify"),
                  ("k09_verify", "batch_receipts"), ("workspace_lock", "k09_verify"))
    edges = []
    for left_id, right_id in edge_pairs:
        if left_id not in eligible or right_id not in eligible:
            continue
        joined = join_target(eligible[left_id]["binding"], eligible[right_id]["binding"])
        if not joined["linked"]:
            rejected.append({"source": f"{left_id}->{right_id}", "reason": joined["reason"],
                             "detail": joined.get("detail", {})})
            continue
        edge = {
            "from": left_id,
            "to": right_id,
            "status": "linked",
            "reason": "TARGET_CONTEXT_MATCH",
            "keysMatched": joined["keysMatched"],
            "evidenceRefs": joined["evidenceRefs"],
            "linkLevel": "target-context",
            "scopeNote": "仅证明目标上下文一致，不证明执行授权或摘要等价",
        }
        if (left_id, right_id) == ("k08_diff", "k09_verify"):
            edge["planDigestRelation"] = compare_plan_digests(
                eligible[left_id].get("records"), eligible[right_id].get("records"))
        edges.append(edge)
    isolated = [sid for sid in isolated_candidates
                if not any(edge["from"] == sid or edge["to"] == sid for edge in edges)]
    for source_id in loaded:
        if source_id not in eligible and source_id not in isolated:
            isolated.append(source_id)
    return {
        "keyPolicy": key_policy,
        "context": norm_ctx,
        "edges": edges,
        "isolated": sorted(set(isolated)),
        "rejected": rejected,
        "summary": {"linked": len(edges), "rejected": len(rejected),
                    "isolated": len(set(isolated))},
    }


# ---------------------------------------------------------------------------
# 版本漂移逐字段差异（SV07）
# ---------------------------------------------------------------------------

def _get_path(doc, path):
    node = doc
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def compare_version_drift(target_declaration, build_artifact, runtime_observation) -> dict:
    """按目标声明/构建产物/运行观测三列输出逐字段差异，区分摘要用途。"""
    columns = ("target_declaration", "build_artifact", "runtime_observation")
    docs = {
        "target_declaration": target_declaration or {},
        "build_artifact": build_artifact or {},
        "runtime_observation": runtime_observation or {},
    }
    simple_fields = (
        ("version", ("version",)),
        ("image.tag", ("image", "tag")),
        ("image.digest", ("image", "digest")),
        ("config.version", ("config", "version")),
        ("config.digest", ("config", "digest")),
        ("migration.digest", ("migration", "digest")),
    )
    fields_out = []
    field_diffs = []

    def pair_reason(field, values, left_col, right_col, left, right, docs_pair):
        if field == "image.digest":
            tag_l = _get_path(docs_pair[left_col], ("image", "tag"))
            tag_r = _get_path(docs_pair[right_col], ("image", "tag"))
            if tag_l is not None and tag_l == tag_r:
                return "SAME_IMAGE_TAG_DIFFERENT_DIGEST"
            return "IMAGE_DIGEST_MISMATCH"
        return {
            "version": "VERSION_MISMATCH",
            "image.tag": "IMAGE_TAG_MISMATCH",
            "config.version": "CONFIG_VERSION_MISMATCH",
            "config.digest": "CONFIG_DIGEST_MISMATCH",
            "migration.digest": "MIGRATION_DIGEST_MISMATCH",
        }[field]

    for field, path in simple_fields:
        values = {col: _get_path(docs[col], path) for col in columns}
        pair_diffs = []
        for i in range(len(columns)):
            for j in range(i + 1, len(columns)):
                lc, rc = columns[i], columns[j]
                lv, rv = values[lc], values[rc]
                if lv is None and rv is None:
                    continue
                if lv is None or rv is None:
                    pair_diffs.append({
                        "field": field, "leftColumn": lc, "rightColumn": rc,
                        "leftValue": lv, "rightValue": rv,
                        "status": "missing", "reason": "FIELD_MISSING",
                    })
                elif lv != rv:
                    pair_diffs.append({
                        "field": field, "leftColumn": lc, "rightColumn": rc,
                        "leftValue": lv, "rightValue": rv,
                        "status": "drift",
                        "reason": pair_reason(field, values, lc, rc, lv, rv, docs),
                    })
        if any(item["status"] == "missing" for item in pair_diffs):
            status = "missing"
            reason = "FIELD_MISSING"
        elif any(item["status"] == "drift" for item in pair_diffs):
            status = "drift"
            reason = pair_diffs[0]["reason"]
        elif all(v is None for v in values.values()):
            status = "missing"
            reason = "FIELD_MISSING"
        else:
            status = "consistent"
            reason = "FIELDS_EQUAL"
        fields_out.append({"field": field, "path": ".".join(path), "values": values,
                           "status": status, "reason": reason,
                           "differences": pair_diffs})
        field_diffs.extend(pair_diffs)

    plan_left = docs["target_declaration"].get("plan")
    plan_right = docs["build_artifact"].get("plan")
    plan_cmp = None
    plan_differences = []
    if isinstance(plan_left, dict) and isinstance(plan_right, dict):
        lref = _digest_ref(plan_left, plan_left.get("purpose", "difference"),
                           field=plan_left.get("field", "target.plan"))
        rref = _digest_ref(plan_right, plan_right.get("purpose", "execution-plan"),
                           field=plan_right.get("field", "build.plan"))
        plan_cmp = compare_digests(lref, rref)
        plan_status = plan_cmp["status"]
        plan_reason = plan_cmp["reason"]
        if plan_status != "consistent":
            plan_differences.append({
                "field": "planDigest",
                "leftColumn": "target_declaration",
                "rightColumn": "build_artifact",
                "leftValue": lref["digest"],
                "rightValue": rref["digest"],
                "leftDigestPurpose": lref["purpose"],
                "rightDigestPurpose": rref["purpose"],
                "leftAlgorithm": lref["algorithm"],
                "rightAlgorithm": rref["algorithm"],
                "leftCanonicalVersion": lref["canonicalVersion"],
                "rightCanonicalVersion": rref["canonicalVersion"],
                "status": plan_status,
                "reason": plan_reason,
            })
        plan_values = {
            "target_declaration": lref["digest"],
            "build_artifact": rref["digest"],
            "runtime_observation": None,
        }
    else:
        lref = _digest_ref(plan_left, "unknown", field="target.plan") if plan_left else None
        rref = _digest_ref(plan_right, "unknown", field="build.plan") if plan_right else None
        plan_status = "missing"
        plan_reason = "FIELD_MISSING"
        plan_values = {
            "target_declaration": lref["digest"] if lref else None,
            "build_artifact": rref["digest"] if rref else None,
            "runtime_observation": None,
        }
    plan_field = {
        "field": "planDigest",
        "path": "plan.digest",
        "values": plan_values,
        "status": plan_status,
        "reason": plan_reason,
        "leftRef": lref,
        "rightRef": rref,
        "comparison": plan_cmp,
        "differences": plan_differences,
    }
    fields_out.append(plan_field)
    field_diffs.extend(plan_differences)

    image_field = next(f for f in fields_out if f["field"] == "image.digest")
    tag_field = next(f for f in fields_out if f["field"] == "image.tag")
    target_img_tag = _get_path(docs["target_declaration"], ("image", "tag"))
    runtime_img_tag = _get_path(docs["runtime_observation"], ("image", "tag"))
    target_digest = _get_path(docs["target_declaration"], ("image", "digest"))
    runtime_digest = _get_path(docs["runtime_observation"], ("image", "digest"))
    same_tag_diff_digest = (target_img_tag is not None and target_img_tag == runtime_img_tag
                            and target_digest is not None and runtime_digest is not None
                            and target_digest != runtime_digest)
    artifact_drift = {
        "locatable": image_field["status"] in ("drift", "missing"),
        "sameTagDifferentDigest": same_tag_diff_digest,
        "path": "image.digest",
        "tag": target_img_tag,
        "targetDigest": target_digest,
        "buildDigest": _get_path(docs["build_artifact"], ("image", "digest")),
        "runtimeDigest": runtime_digest,
        "status": image_field["status"],
        "reason": image_field["reason"],
    }
    plan_types = []
    for col, ref in (("target_declaration", lref), ("build_artifact", rref)):
        if ref:
            plan_types.append({
                "column": col,
                "purpose": ref["purpose"],
                "algorithm": ref["algorithm"],
                "canonicalVersion": ref["canonicalVersion"],
                "digest": ref["digest"],
            })
    plan_digests = {
        "comparable": bool(plan_cmp and plan_cmp["comparable"]),
        "status": plan_status,
        "reason": plan_reason,
        "types": plan_types,
        "comparison": plan_cmp,
    }
    summary = {status: sum(1 for f in fields_out if f["status"] == status)
               for status in ("consistent", "drift", "missing", "incomparable")}
    body = {
        "schemaVersion": "1.0",
        "kind": "VersionDriftDiff",
        "columns": list(columns),
        "fields": fields_out,
        "fieldDiffs": field_diffs,
        "artifactDrift": artifact_drift,
        "planDigests": plan_digests,
        "sameTag": {
            "field": "image.tag",
            "status": tag_field["status"],
            "values": tag_field["values"],
        },
        "summary": summary,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "pendingJointChecks": ["现场界面显示与真实授权访问记录待联调"],
        },
    }
    diff_digest = digest_of(body)
    body["diffDigest"] = diff_digest
    body["diffDigestRef"] = {
        "digest": diff_digest,
        "purpose": "difference-summary",
        "algorithm": "sha256",
        "canonicalVersion": "1.0",
        "field": "versionDiff.diffDigest",
    }
    return body


# ---------------------------------------------------------------------------
# 合成资料包与离线回放会话
# ---------------------------------------------------------------------------

def default_context() -> dict:
    return {
        "authorized_partition": "partition-dev",
        "workspace_id": "hh-sample",
        "app": "A",
        "env": "test",
        "cluster_uid": "cluster-uid-dev",
        "namespace": "hh-test",
        "generation": 7,
    }


def default_bindings() -> dict:
    def bind(evidence):
        out = default_context()
        out["evidence_ref"] = evidence
        return out
    return {
        "workspace_lock": bind("handoff://workspace-lock/gen7"),
        "k08_diff": bind("handoff://k08-diff/gen7"),
        "k09_verify": bind("handoff://k09-verify/gen7"),
        "batch_receipts": bind("handoff://receipts/gen7"),
    }


def synthetic_package() -> dict:
    """可重复读取的合成资料包：主链样本 + 同名空间不同 UID 反例。"""
    sha = lambda ch: "sha256:" + ch * 64
    workspace_lock = {
        "schemaVersion": "1.0",
        "workspaceId": "hh-sample",
        "framework": {"name": "hh-framework", "version": "0.1.0", "digest": sha("f")},
        "template": {"id": "ant-design-pro", "version": "6.0.3", "digest": sha("e")},
        "contracts": {"version": "1.0.0", "digest": sha("d")},
        "runtimeConfig": {
            "schemaRef": "foundation/web/core/schema/runtime-config.schema.json",
            "schemaId": "urn:hh:web:runtime-config:1.0",
            "schemaVersion": "1.0",
            "digest": sha("c"),
        },
        "modules": [
            {"moduleId": "hh.sandbox.ui", "semver": "1.0.0", "digest": sha("9")},
            {"moduleId": "hh.probe.api", "semver": "1.0.0", "digest": sha("8")},
        ],
        "inputs": [
            {"path": "engineering/fixtures/manifests/platform-valid.yaml", "digest": sha("5")}
        ],
        "capabilities": [
            {"id": "hh.sandbox.home", "version": "1.0.0", "owner": "前端维护人",
             "moduleId": "hh.sandbox.ui"},
            {"id": "hh.probe.read", "version": "1.0.0", "owner": "宿主维护人",
             "moduleId": "hh.probe.api"},
        ],
        "artifacts": [
            {"name": "hh-server", "digest": sha("a")},
            {"name": "sandbox-web", "digest": sha("7")},
        ],
        "token": "W01_SYNTHETIC_TOKEN_NEVER_EXPORT",
        "note": "credential https://synthetic:W01_SYNTHETIC_PASS@example.invalid/login",
        "source_trusted": True,
        "sanitized": True,
    }
    k08_diff = {
        "schemaVersion": "1.0",
        "task": "K08",
        "ok": True,
        "mode": "offline",
        "targetUid": "cluster-uid-dev",
        "namespace": "hh-test",
        "clusterFingerprint": {"targetUid": "cluster-uid-dev", "match": True},
        "affectedResources": [
            {"kind": "Deployment", "name": "hh-sandbox-server", "operation": "change"}
        ],
        "diff": {
            "clusterFingerprint": {"targetUid": "cluster-uid-dev", "match": True},
            "namespace": {"target": "hh-test", "match": True},
            "resources": [
                {"op": "change", "resource": "Deployment/hh-sandbox-server",
                 "changes": [{"path": "spec.template.spec.containers[0].image",
                              "change": "changed"}]}
            ],
            "images": [
                {"op": "change", "resource": "Deployment/hh-sandbox-server",
                 "desiredImage": "registry.local/hh/server:0.1.0-local",
                 "desiredDigest": sha("a"),
                 "observedImage": "registry.local/hh/server:0.1.0-local",
                 "observedDigest": sha("b")}
            ],
            "config": {
                "version": {"change": "modified", "desiredDigest": sha("c"),
                            "observedDigest": sha("d")}
            },
            "migrations": {}, "permissions": {}, "routes": {},
        },
        "unverified": [
            "liveClusterState:not-queried",
            "imageDigests:not-verified-in-registry",
            "writeAuthorization:not-verified",
        ],
        "digest": sha("1"),
        "writeOperations": 0,
    }
    k09_verify = {
        "schemaVersion": "1.0",
        "task": "K09",
        "ok": True,
        "intent": "verify",
        "uid": "cluster-uid-dev",
        "digest": sha("2"),
        "verified": True,
        "steps": [
            {"name": "verify", "status": "done",
             "receipt": {"verified": True, "instances": 2}}
        ],
        "lock": {"acquired": False, "released": False},
        "receipt": {
            "verified": True, "instances": 2, "runtimeDigest": sha("b"),
            "configDigest": sha("d"), "migrationDigest": sha("6"),
        },
        "verify": {
            "verified": True,
            "instances": 2,
            "version": "0.1.0",
            "runtimeDigest": sha("b"),
            "image": "registry.local/hh/server:0.1.0-local",
            "pageStatus": 200,
            "readyStatus": "READY",
            "liveStatus": "UP",
            "modules": ["hh.probe.api", "hh.sandbox.ui"],
            "configVersion": "1.0",
            "migrationManifest": "1.0.0:abc",
            "migrationDigest": sha("6"),
            "configDigest": sha("d"),
            "routeChecked": True,
        },
    }
    batch_receipts = {
        "schemaVersion": "1.0",
        "operation": "API-073",
        "method": "POST",
        "path": "/v1/receipts",
        "sanitized": True,
        "receipts": [
            {
                "app_id": "A", "env": "test", "batch_id": "batch-1",
                "digest": sha("a"), "config_digest": "cfg-aaa",
                "ready_replicas": 3, "desired_replicas": 3,
                "traffic_measured": True, "traffic_ratio": 0.7,
                "traffic_source": "gateway-access-log",
                "receipt_ref": "receipt-batch-1",
                "source_trusted": True,
                "token": "W01_SYNTHETIC_RECEIPT_TOKEN",
                "observed_at": "2026-12-31T00:00:10Z",
                "expires_at": "2026-12-31T01:00:10Z",
            },
            {
                "app_id": "A", "env": "test", "batch_id": "batch-2",
                "digest": sha("b"), "config_digest": "cfg-bbb",
                "ready_replicas": 3, "desired_replicas": 3,
                "traffic_measured": True, "traffic_ratio": 0.3,
                "traffic_source": "gateway-access-log",
                "receipt_ref": "receipt-batch-2",
                "source_trusted": True,
                "observed_at": "2026-12-31T00:00:11Z",
                "expires_at": "2026-12-31T01:00:11Z",
            },
        ],
    }
    counter_k08 = copy.deepcopy(k08_diff)
    counter_k08["targetUid"] = "cluster-uid-other"
    counter_k08["digest"] = sha("3")
    counter_k08["clusterFingerprint"] = {"targetUid": "cluster-uid-other", "match": True}
    counter_k08["diff"]["clusterFingerprint"] = {"targetUid": "cluster-uid-other", "match": True}
    return {
        "schemaVersion": "1.0",
        "kind": "SyntheticStudioSourcePackage",
        "capturedAt": "2026-12-31T00:00:00Z",
        "expiresAt": "2026-12-31T01:00:10Z",
        "sources": {
            "workspace_lock": workspace_lock,
            "k08_diff": k08_diff,
            "k09_verify": k09_verify,
            "batch_receipts": batch_receipts,
        },
        "counterexample": {
            "envAlias": "test",
            "namespace": "hh-test",
            "clusterUid": "cluster-uid-other",
            "k08_diff": counter_k08,
            "binding": {
                "workspace_id": "hh-sample",
                "app": "A",
                "env": "test",
                "env_alias": "test",
                "cluster_uid": "cluster-uid-other",
                "namespace": "hh-test",
                "generation": 7,
                "evidence_ref": "handoff://other-cluster/k08",
            },
        },
    }


def synthetic_snapshot() -> dict:
    pkg = synthetic_package()
    return {
        "schemaVersion": "1.0",
        "kind": "ApprovedSnapshot",
        "capturedAt": pkg["capturedAt"],
        "expiresAt": pkg["expiresAt"],
        "sources": copy.deepcopy(pkg["sources"]),
        "bindings": default_bindings(),
    }


def synthetic_version_inputs():
    sha = lambda ch: "sha256:" + ch * 64
    target = {
        "version": "0.1.0",
        "image": {"repository": "registry.local/hh/server", "tag": "0.1.0-local",
                  "digest": sha("a")},
        "config": {"version": "1.0", "digest": sha("c")},
        "migration": {"version": "1.0.0", "digest": sha("e")},
        "plan": {"digest": sha("1"), "purpose": "difference", "algorithm": "sha256",
                 "canonicalVersion": "1.0", "field": "k08.diff.digest"},
    }
    build = {
        "version": "0.1.0",
        "image": {"repository": "registry.local/hh/server", "tag": "0.1.0-local",
                  "digest": sha("b")},
        "config": {"version": "1.0", "digest": sha("d")},
        "migration": {"version": "1.0.0", "digest": sha("e")},
        "plan": {"digest": sha("2"), "purpose": "execution-plan", "algorithm": "sha256",
                 "canonicalVersion": "1.0", "field": "k09.planDigest"},
    }
    runtime = {
        "version": "0.1.0",
        "image": {"repository": "registry.local/hh/server", "tag": "0.1.0-local",
                  "digest": sha("b")},
        "config": {"version": "1.0", "digest": sha("d")},
        "migration": None,
        "observedAt": "2026-12-31T00:00:12Z",
    }
    return copy.deepcopy(target), copy.deepcopy(build), copy.deepcopy(runtime)


def build_catalog_bundle(source_payloads: dict, *, context=None, bindings=None,
                         now: str | None = None, host_trusted: bool = False,
                         collected_at: str | None = None,
                         expires_at: str | None = None) -> dict:
    """构建可重复读取的只读资料包，包含清单、字段归属、关联表与脱敏回执。"""
    if not isinstance(source_payloads, dict):
        raise CatalogError("INVALID_SOURCE_PAYLOADS", "source_payloads")
    evaluated_now = now or _utcnow()
    norm_bindings = bindings if isinstance(bindings, dict) else {}
    loaded = {}
    for source_id in SOURCE_ORDER:
        payload = source_payloads.get(source_id) if source_id in source_payloads else None
        kwargs = {"host_trusted": host_trusted,
                  "binding": norm_bindings.get(source_id),
                  "now": evaluated_now}
        if source_id == "workspace_lock":
            kwargs["collected_at"] = collected_at
            kwargs["expires_at"] = expires_at
        loaded[source_id] = load_source(source_id, payload, **kwargs)
    norm_ctx = normalize_context(context)
    correlation = correlate_sources(loaded, context=norm_ctx)
    source_receipts = {sid: copy.deepcopy(loaded[sid]["redaction"]) for sid in SOURCE_ORDER}
    redaction_receipt = {
        "rawValuesExported": False,
        "totalRemovedFields": sum(len(r["removedFields"]) for r in source_receipts.values()),
        "totalReplacedValues": sum(len(r["replacedValues"]) for r in source_receipts.values()),
        "sources": source_receipts,
    }
    redaction_receipt["receiptId"] = digest_of(redaction_receipt)
    body = {
        "schemaVersion": BUNDLE_SCHEMA,
        "kind": "SourceCatalogBundle",
        "task": TASK,
        "format": {
            "bundleVersion": "1.0",
            "supportedSourceMajors": list(SUPPORTED_MAJORS),
            "sourceVersions": {sid: loaded[sid]["formatVersion"] for sid in SOURCE_ORDER},
        },
        "context": norm_ctx,
        "evaluatedAt": evaluated_now,
        "capturedAt": collected_at,
        "expiresAt": expires_at,
        "catalog": source_catalog_entries(),
        "fieldOwnership": field_ownership_table(),
        "sources": loaded,
        "freshness": {sid: copy.deepcopy(loaded[sid]["freshness"]) for sid in SOURCE_ORDER},
        "correlation": correlation,
        "redactionReceipt": redaction_receipt,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "claimsLiveUiVerified": False,
            "pendingJointChecks": [
                "现场界面显示、截图与真实授权访问记录待联调",
                "真实集群写入/读回与业务观察窗口待获准联调卡复验",
            ],
        },
    }
    body["bundleDigest"] = digest_of(body)
    return body


def build_synthetic_bundle(now: str | None = None) -> dict:
    pkg = synthetic_package()
    bundle = build_catalog_bundle(
        pkg["sources"], context=default_context(), bindings=default_bindings(),
        now=now or DEFAULT_NOW, host_trusted=True,
        collected_at=pkg["capturedAt"], expires_at=pkg["expiresAt"])
    bundle["versionDiff"] = compare_version_drift(*synthetic_version_inputs())
    bundle.pop("bundleDigest", None)
    bundle["bundleDigest"] = digest_of(bundle)
    return bundle


class SnapshotReplaySession:
    """关闭业务服务时的只读快照回放会话，保存可核对的访问记录。"""

    def __init__(self, *, context=None, now: str | None = None,
                 service_running: bool = False,
                 boundary: str = "local-contract-fixture"):
        self.context = normalize_context(context)
        self.now = now or _utcnow()
        self.service_running = bool(service_running)
        self.boundary = boundary
        self._log: list[dict] = []

    @property
    def access_log(self) -> list[dict]:
        return copy.deepcopy(self._log)

    def _result(self, *, state, error_code, message, action, captured_at, expires_at,
                format_version, freshness, bundle):
        entry = {
            "seq": len(self._log) + 1,
            "action": action,
            "state": state,
            "formatVersion": format_version,
            "capturedAt": captured_at,
            "boundary": self.boundary,
            "serviceRunning": self.service_running,
        }
        self._log.append(entry)
        return {
            "schemaVersion": "1.0",
            "mode": "offline-replay",
            "serviceRunning": self.service_running,
            "state": state,
            "errorCode": error_code,
            "message": message,
            "capturedAt": captured_at,
            "expiresAt": expires_at,
            "freshness": freshness or {
                "state": "unavailable", "readable": False, "realtime": False,
                "evaluatedAt": self.now, "reason": state.upper(),
            },
            "historyReadable": state == "ok",
            "emptyState": state == "empty",
            "formatError": state in ("invalid_format", "unsupported_version"),
            "unsupportedVersion": state == "unsupported_version",
            "bundle": bundle,
            "accessLogEntry": copy.deepcopy(entry),
            "accessLog": copy.deepcopy(self._log),
            "testedScope": {
                "boundary": self.boundary,
                "claimsLiveUiVerified": False,
                "pendingJointChecks": [
                    "现场界面显示与真实授权访问记录待联调",
                    "关闭业务服务后的真实宿主导航待联调",
                ],
            },
        }

    def open(self, snapshot) -> dict:
        if snapshot is None or snapshot == {}:
            return self._result(
                state="empty", error_code=None, action="open_empty_workspace",
                message="无快照：空工作区，请先获取获准报告后再查看",
                captured_at=None, expires_at=None, format_version=None,
                freshness={"state": "unavailable", "readable": False,
                           "realtime": False, "evaluatedAt": self.now,
                           "reason": "EMPTY_WORKSPACE"},
                bundle=None)
        if not isinstance(snapshot, dict):
            return self._result(
                state="invalid_format", error_code="INVALID_FORMAT",
                action="open_invalid_format",
                message="报告格式错误：快照根节点必须为对象，与空工作区不同",
                captured_at=None, expires_at=None, format_version=None,
                freshness=None, bundle=None)
        is_wrapper = snapshot.get("kind") == "ApprovedSnapshot" or "sources" in snapshot
        if is_wrapper:
            version, version_error = _format_state(snapshot, "workspace_lock")
            if version_error:
                code, _ = version_error
                if code == "UNKNOWN_MAJOR_VERSION":
                    return self._result(
                        state="unsupported_version", error_code=code,
                        action="open_unsupported_version",
                        message=f"未知主版本 {version}，拒绝解析；支持主版本 1",
                        captured_at=snapshot.get("capturedAt"),
                        expires_at=snapshot.get("expiresAt"),
                        format_version=version, freshness=None, bundle=None)
                return self._result(
                    state="invalid_format", error_code=code,
                    action="open_invalid_format",
                    message="报告格式错误：快照格式版本缺失或非法",
                    captured_at=snapshot.get("capturedAt"),
                    expires_at=snapshot.get("expiresAt"),
                    format_version=version, freshness=None, bundle=None)
            sources = snapshot.get("sources")
            bindings = snapshot.get("bindings") or {}
            if not isinstance(sources, dict) or not isinstance(bindings, dict):
                return self._result(
                    state="invalid_format", error_code="INVALID_FORMAT",
                    action="open_invalid_format",
                    message="报告格式错误：快照 sources/bindings 必须为对象",
                    captured_at=snapshot.get("capturedAt"),
                    expires_at=snapshot.get("expiresAt"),
                    format_version=version, freshness=None, bundle=None)
            captured = snapshot.get("capturedAt")
            expires = snapshot.get("expiresAt")
            workspace = load_source(
                "workspace_lock", sources.get("workspace_lock"),
                host_trusted=True, binding=bindings.get("workspace_lock"),
                now=self.now, collected_at=captured, expires_at=expires)
            if workspace["state"] in ("invalid_format", "unsupported_version"):
                state = workspace["state"]
                code = workspace.get("errorCode") or ("UNKNOWN_MAJOR_VERSION"
                                                      if state == "unsupported_version"
                                                      else "INVALID_FORMAT")
                action = ("open_unsupported_version" if state == "unsupported_version"
                          else "open_invalid_format")
                return self._result(
                    state=state, error_code=code, action=action,
                    message=workspace.get("message", "报告格式错误"),
                    captured_at=captured, expires_at=expires,
                    format_version=workspace.get("formatVersion"),
                    freshness=None, bundle=None)
            if workspace["state"] in ("missing", "empty"):
                return self._result(
                    state="empty", error_code=None, action="open_empty_workspace",
                    message="无快照：空工作区，请先获取获准报告后再查看",
                    captured_at=captured, expires_at=expires,
                    format_version=version, freshness=None, bundle=None)
            bundle = build_catalog_bundle(
                sources, context=self.context, bindings=bindings, now=self.now,
                host_trusted=True, collected_at=captured, expires_at=expires)
            return self._result(
                state="ok", error_code=None, action="open_approved_snapshot",
                message=None, captured_at=captured, expires_at=expires,
                format_version=version, freshness=workspace["freshness"],
                bundle=bundle)
        workspace = load_source("workspace_lock", snapshot, host_trusted=False, now=self.now)
        if workspace["state"] in ("invalid_format", "unsupported_version"):
            state = workspace["state"]
            code = workspace.get("errorCode") or "INVALID_FORMAT"
            action = ("open_unsupported_version" if state == "unsupported_version"
                      else "open_invalid_format")
            return self._result(
                state=state, error_code=code, action=action,
                message=workspace.get("message", "报告格式错误"),
                captured_at=None, expires_at=None,
                format_version=workspace.get("formatVersion"), freshness=None, bundle=None)
        if workspace["state"] in ("missing", "empty"):
            return self._result(
                state="empty", error_code=None, action="open_empty_workspace",
                message="无快照：空工作区，请先获取获准报告后再查看",
                captured_at=None, expires_at=None, format_version=None,
                freshness=None, bundle=None)
        bundle = build_catalog_bundle(
            {"workspace_lock": snapshot}, context=self.context, bindings={},
            now=self.now, host_trusted=False)
        return self._result(
            state="ok", error_code=None, action="open_approved_snapshot",
            message=None, captured_at=None, expires_at=None,
            format_version=workspace.get("formatVersion"),
            freshness=workspace["freshness"], bundle=bundle)


def replay_workspace_snapshot(snapshot, *, context=None, now: str | None = None,
                              service_running: bool = False) -> dict:
    session = SnapshotReplaySession(context=context, now=now,
                                    service_running=service_running)
    return session.open(snapshot)
