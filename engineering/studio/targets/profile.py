"""HH Deploy Studio 目标接入资料（W51）：目标档案与接入缺口。

本模块只处理合成/脱敏离线资料，不连接集群、不启动业务服务、不写业务表。
核对空间归属、能力预算、引导资格与清退证据；已有资源但无合法安装记录时
拒绝接管，外部管理或归属未知的目标只展示接入缺口，不能认领、覆盖或推断为空目标。
本层不授予管理员、不产生写入动作；现场 UI 与真实集群由对应联调卡复验。
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re

TASK = "W51"
SCHEMA_VERSION = "1.0"
DEFAULT_NOW = "2027-01-02T00:00:00Z"
SOURCE_ORDER = ("approval", "cluster", "install")
TARGET_STATUSES = (
    "installable", "managed", "bootstrap_incomplete", "externally_managed", "unverifiable",
)

_CONTEXT_KEYS = ("authorized_partition", "workspace_id", "app", "env",
                 "cluster_uid", "namespace", "generation")
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
_VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
)
# 容量等级由小到大；申报预算对照集群观测容量等级
_CAPACITY_ORDER = {"insufficient": 0, "standard": 1, "large": 2}


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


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


def _redact(value, path: str, removed: list, replaced: list):
    """按 allowlist 思路递归脱敏：丢弃敏感键与自声明，替换凭据类字符串值。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            if key in ("source_trusted", "sanitized"):
                removed.append({"path": here, "reason": "self-claim-ignored"})
                continue
            if _SENSITIVE_KEY_RE.search(str(key)):
                removed.append({"path": here, "reason": "sensitive-key"})
                continue
            out[key] = _redact(item, here, removed, replaced)
        return out
    if isinstance(value, list):
        return [_redact(item, f"{path}[{i}]", removed, replaced)
                for i, item in enumerate(value)]
    if isinstance(value, str):
        for reason, pattern in _VALUE_PATTERNS:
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


def _normalize_context(context) -> dict:
    if not isinstance(context, dict):
        return {}
    return {key: context[key] for key in _CONTEXT_KEYS
            if key in context and context[key] not in (None, "")}


# ---------------------------------------------------------------------------
# 字段归属表
# ---------------------------------------------------------------------------

def _field(source_id, field, *, owner, stable_key=False,
           redaction="allowlist 投影；丢弃未登记扩展字段",
           missing="缺失时显式记录缺口，不用默认值覆盖") -> dict:
    return {
        "sourceId": source_id,
        "field": field,
        "owner": owner,
        "stableKey": bool(stable_key),
        "redaction": redaction,
        "missingBehavior": missing,
    }


_APPROVAL_OWNER = "approval-register（待联调）"
_CLUSTER_OWNER = "cluster-observation（同源 BFF，待联调）"
_INSTALL_OWNER = "install-receipt（获准部署 CLI 回执，待联调）"

_FIELD_ROWS = [
    _field("approval", "registrationId", owner=_APPROVAL_OWNER, stable_key=True),
    _field("approval", "clusterUid", owner=_APPROVAL_OWNER, stable_key=True),
    _field("approval", "namespace", owner=_APPROVAL_OWNER, stable_key=True),
    _field("approval", "authorizedPartition", owner=_APPROVAL_OWNER),
    _field("approval", "purpose", owner=_APPROVAL_OWNER),
    _field("approval", "actions", owner=_APPROVAL_OWNER),
    _field("approval", "budget", owner=_APPROVAL_OWNER),
    _field("approval", "approver", owner=_APPROVAL_OWNER),
    _field("approval", "expiresAt", owner=_APPROVAL_OWNER),
    _field("approval", "evidenceRef", owner=_APPROVAL_OWNER, stable_key=True),
    _field("cluster", "clusterUid", owner=_CLUSTER_OWNER, stable_key=True),
    _field("cluster", "namespace", owner=_CLUSTER_OWNER, stable_key=True),
    _field("cluster", "namespaceOwner", owner=_CLUSTER_OWNER),
    _field("cluster", "fingerprint", owner=_CLUSTER_OWNER),
    _field("cluster", "capacityClass", owner=_CLUSTER_OWNER),
    _field("cluster", "existingResources.ownerController", owner=_CLUSTER_OWNER),
    _field("install", "installId", owner=_INSTALL_OWNER, stable_key=True),
    _field("install", "managedBy", owner=_INSTALL_OWNER),
    _field("install", "status", owner=_INSTALL_OWNER),
    _field("install", "boundAdmin", owner=_INSTALL_OWNER,
           redaction="管理员标识按脱敏投影展示，不输出凭据"),
    _field("install", "tenant", owner=_INSTALL_OWNER),
    _field("install", "adminCleared", owner=_INSTALL_OWNER),
    _field("install", "clearanceReceipt", owner=_INSTALL_OWNER, stable_key=True),
    _field("install", "activatedAt", owner=_INSTALL_OWNER),
    _field("install", "generation", owner=_INSTALL_OWNER),
]


def field_ownership_table() -> list[dict]:
    """目标接入字段归属、脱敏规则与缺失降级表，逐字段可核对。"""
    return copy.deepcopy(_FIELD_ROWS)


# ---------------------------------------------------------------------------
# 合成输入夹具
# ---------------------------------------------------------------------------

def synthetic_approval(*, purpose: str = "install", status: str = "approved") -> dict:
    return {
        "registrationId": "reg-sample-1",
        "clusterUid": "cluster-uid-dev",
        "namespace": "hh-test",
        "authorizedPartition": "partition-dev",
        "workspaceId": "hh-sample",
        "app": "A",
        "env": "test",
        "purpose": purpose,
        "actions": ["inspect", "prepare", purpose],
        "approver": "platform-owner",
        "ownerParty": "hh-framework",
        "status": status,
        "approvedAt": "2026-12-31T00:00:00Z",
        "expiresAt": "2026-12-31T01:00:00Z",
        "evidenceRef": "handoff://approval/reg-sample-1",
        "budget": {"cpu": "2", "memory": "4Gi", "capacityClass": "standard"},
        "dataLocation": "local",
    }


def synthetic_cluster(*, resources: list[dict] | None = None,
                      capacity_class: str = "standard") -> dict:
    return {
        "clusterUid": "cluster-uid-dev",
        "namespace": "hh-test",
        "namespaceOwner": "partition-dev",
        "fingerprint": {"targetUid": "cluster-uid-dev", "match": True},
        "capacityClass": capacity_class,
        "existingResources": list(resources or []),
        "observedAt": "2026-12-31T00:02:00Z",
    }


def cluster_with_resources(*, owner: str = "unknown", name: str = "deployment-sample") -> dict:
    """构造已存在资源样本：owner 为 this-platform / other-controller / unknown。"""
    return synthetic_cluster(resources=[
        {"kind": "Deployment", "name": name, "ownerController": owner},
    ])


def synthetic_install(*, state: str = "activated") -> dict:
    base = {
        "installId": "inst-sample-1",
        "clusterUid": "cluster-uid-dev",
        "namespace": "hh-test",
        "app": "A",
        "managedBy": "this-platform",
        "status": "activated",
        "boundAdmin": "admin@hh-sample",
        "tenant": "hh-sample",
        "adminCleared": True,
        "clearanceReceipt": "handoff://clearance/inst-sample-1",
        "activatedAt": "2026-12-31T00:05:00Z",
        "activationDeadline": "2026-12-31T00:30:00Z",
        "cleanupFailed": False,
        "generation": 7,
        "lastVerifiedAt": "2026-12-31T00:08:00Z",
    }
    if state == "activated":
        return base
    if state == "timeout":
        base.update({
            "status": "activating",
            "boundAdmin": None,
            "adminCleared": False,
            "clearanceReceipt": None,
            "activatedAt": None,
            "cleanupFailed": False,
        })
        return base
    if state == "clearance_failed":
        base.update({"adminCleared": False, "cleanupFailed": True,
                     "clearanceReceipt": None})
        return base
    if state == "clearance_pending":
        base.update({"adminCleared": False, "cleanupFailed": False,
                     "clearanceReceipt": None})
        return base
    raise ValueError(f"unknown install state: {state}")


def synthetic_inputs() -> dict:
    return {
        "approval": synthetic_approval(),
        "cluster": synthetic_cluster(),
        "install": synthetic_install(state="activated"),
        "context": default_context(),
    }


# ---------------------------------------------------------------------------
# 目标档案评估
# ---------------------------------------------------------------------------

def _gap(gaps, code: str, field: str, severity: str, message: str, owner: str):
    gaps.append({"code": code, "field": field, "severity": severity,
                 "message": message, "owner": owner})


def build_target_profile(approval, cluster, install, *, now: str | None = None,
                        context=None, intent: str | None = None) -> dict:
    """由批准登记、集群记录与安装记录生成只读目标档案与接入缺口。

    纯函数：不读取现场、不发起写入；intent 仅用于判定重复绑定/升级意图。
    """
    now = now or DEFAULT_NOW
    ctx = {**default_context(), **_normalize_context(context)}

    removed, replaced = [], []
    approval_r = _redact(approval, "approval", removed, replaced) if approval is not None else None
    cluster_r = _redact(cluster, "cluster", removed, replaced) if cluster is not None else None
    install_r = _redact(install, "install", removed, replaced) if install is not None else None
    receipt = _redaction_receipt(removed, replaced)

    gaps: list[dict] = []
    reasons: list[str] = []

    # ---- 批准登记核对 ----
    approval_ok = False
    if approval_r is None:
        _gap(gaps, "MISSING_APPROVAL", "approval", "blocking",
             "缺少批准登记，无法确认目标授权与用途", _APPROVAL_OWNER)
        reasons.append("NO_APPROVAL")
    elif approval_r.get("status") == "expired":
        _gap(gaps, "APPROVAL_EXPIRED", "approval.expiresAt", "blocking",
             "批准登记已过期，资格交原通道处理", _APPROVAL_OWNER)
        reasons.append("APPROVAL_EXPIRED")
    elif approval_r.get("status") == "revoked":
        _gap(gaps, "APPROVAL_REVOKED", "approval.status", "blocking",
             "批准登记已撤销，不得据此接入", _APPROVAL_OWNER)
        reasons.append("APPROVAL_REVOKED")
    else:
        approval_ok = True

    # ---- 集群记录核对 ----
    if cluster_r is None:
        _gap(gaps, "MISSING_CLUSTER", "cluster", "blocking",
             "缺少集群与空间观测记录，目标状态不可核验", _CLUSTER_OWNER)
        reasons.append("CLUSTER_MISSING")

    # ---- 空间归属核对 ----
    cluster_uid_match = bool(approval_r and cluster_r and
                             approval_r.get("clusterUid") == cluster_r.get("clusterUid") == ctx["cluster_uid"])
    namespace_match = bool(approval_r and cluster_r and
                           approval_r.get("namespace") == cluster_r.get("namespace") == ctx["namespace"])
    partition_match = bool(approval_r and
                           approval_r.get("authorizedPartition") == ctx["authorized_partition"])
    ownership_verified = approval_ok and cluster_r is not None and cluster_uid_match \
        and namespace_match and partition_match
    if approval_r is not None and cluster_r is not None and not ownership_verified:
        reasons.append("OWNERSHIP_MISMATCH")
        _gap(gaps, "OWNERSHIP_MISMATCH", "cluster.namespace", "blocking",
             "集群指纹、命名空间或授权分区与批准登记不一致，停止接入", _CLUSTER_OWNER)

    ownership = {
        "clusterUidMatch": cluster_uid_match,
        "namespaceMatch": namespace_match,
        "partitionMatch": partition_match,
        "verified": ownership_verified,
        "summary": "归属核对通过" if ownership_verified else "归属核对未通过，按缺口处理",
    }

    # ---- 能力预算核对 ----
    declared_budget = approval_r.get("budget") if approval_r else None
    observed_capacity = cluster_r.get("capacityClass") if cluster_r else None
    budget_sufficient = bool(observed_capacity and
                             _CAPACITY_ORDER.get(observed_capacity, 0)
                             >= _CAPACITY_ORDER.get((declared_budget or {}).get("capacityClass"), 1))
    if cluster_r is not None and not budget_sufficient:
        _gap(gaps, "BUDGET_INSUFFICIENT", "cluster.capacityClass", "warning",
             "集群观测容量低于申报预算，需原通道扩容后再接入", _CLUSTER_OWNER)
    budget = {
        "declared": declared_budget,
        "observed": {"capacityClass": observed_capacity},
        "sufficient": budget_sufficient,
    }

    # ---- 已有资源归一化 ----
    resources = []
    if cluster_r is not None:
        for item in cluster_r.get("existingResources") or []:
            if isinstance(item, dict):
                resources.append({
                    "kind": item.get("kind"),
                    "name": item.get("name"),
                    "ownerController": item.get("ownerController", "unknown"),
                })
    target_empty = len(resources) == 0
    owners = {r["ownerController"] for r in resources}

    # ---- 安装记录与引导资格核对 ----
    boot = {
        "eligible": False,
        "boundAdmin": None,
        "tenant": None,
        "adminCleared": None,
        "clearanceReceipt": None,
        "activation": "none",
        "restricted": False,
        "adminRegained": False,
    }
    status = "unverifiable"

    if install_r is not None:
        boot["boundAdmin"] = install_r.get("boundAdmin")
        boot["tenant"] = install_r.get("tenant")
        boot["adminCleared"] = install_r.get("adminCleared")
        boot["clearanceReceipt"] = install_r.get("clearanceReceipt")
        managed_by = install_r.get("managedBy", "this-platform")
        install_status = install_r.get("status")
        deadline = _parse_ts(install_r.get("activationDeadline"))
        now_ts = _parse_ts(now)

        if managed_by == "other-controller":
            status = "externally_managed"
            reasons.append("OTHER_CONTROLLER_MANAGED")
            _gap(gaps, "OTHER_CONTROLLER_MANAGED", "install.managedBy", "blocking",
                 "目标由其他控制器管理，本平台只展示缺口，不能认领或覆盖", _INSTALL_OWNER)
        elif install_status == "activating":
            timed_out = bool(deadline and now_ts and now_ts > deadline)
            if timed_out:
                boot["activation"] = "timeout"
                boot["restricted"] = True
                status = "bootstrap_incomplete"
                reasons.append("ACTIVATION_TIMEOUT")
                _gap(gaps, "ACTIVATION_TIMEOUT", "install.activationDeadline", "blocking",
                     "首次激活已超时，引导未完成；保持受限，不授予管理员", _INSTALL_OWNER)
            else:
                boot["activation"] = "activating"
                status = "bootstrap_incomplete"
        elif install_status == "activated":
            boot["activation"] = "activated"
            if install_r.get("cleanupFailed"):
                boot["restricted"] = True
                status = "bootstrap_incomplete"
                reasons.append("CLEARANCE_BLOCKED")
                _gap(gaps, "CLEARANCE_FAILED", "install.clearanceReceipt", "blocking",
                     "引导权限清退失败，目标保持受限；不得再次授予管理员", _INSTALL_OWNER)
            elif not install_r.get("adminCleared"):
                boot["restricted"] = True
                status = "bootstrap_incomplete"
                reasons.append("CLEARANCE_BLOCKED")
                _gap(gaps, "ADMIN_CLEARANCE_MISSING", "install.adminCleared", "blocking",
                     "引导权限尚未清退且无清退回执，目标保持受限", _INSTALL_OWNER)
            else:
                status = "managed"
        else:
            status = "bootstrap_incomplete"
    else:
        # 无安装记录：按已有资源归属区分，绝不推断为空目标
        if "other-controller" in owners:
            status = "externally_managed"
            reasons.append("OTHER_CONTROLLER_MANAGED")
            _gap(gaps, "OTHER_CONTROLLER_MANAGED", "cluster.existingResources", "blocking",
                 "已有资源由其他控制器管理且无本平台安装记录，只展示交接缺口", _CLUSTER_OWNER)
        elif owners - {"this-platform"}:
            status = "unverifiable"
            reasons.append("RESOURCE_WITHOUT_INSTALL_RECORD")
            _gap(gaps, "RESOURCE_WITHOUT_INSTALL_RECORD", "cluster.existingResources", "blocking",
                 "已有资源缺少合法安装记录且归属未知，停止接管并保留差异待核", _CLUSTER_OWNER)
        elif approval_ok and cluster_r is not None and ownership_verified and budget_sufficient:
            status = "installable"
            boot["eligible"] = True

    # ---- 重复绑定判定：已激活目标再次发起绑定必须拒绝，不重复授管理员 ----
    if install_r is not None and intent == "bind" and install_r.get("status") == "activated":
        reasons.append("DUPLICATE_BINDING")
        _gap(gaps, "DUPLICATE_BINDING", "install.installId", "blocking",
             "目标已绑定，重复绑定被拒绝；保留原管理员与租户，不重复授予", _INSTALL_OWNER)

    # ---- 接管判定：本层只给判定，不产出认领/覆盖动作 ----
    takeover_reason = reasons[0] if reasons else "NONE"
    takeover_allowed = takeover_reason == "NONE" and ownership_verified and not boot["restricted"]
    takeover = {"allowed": takeover_allowed, "claimed": False,
                "reason": takeover_reason, "detail": {"rejectedReasons": reasons}}

    target = {
        "registrationId": (approval_r or {}).get("registrationId"),
        "clusterUid": (approval_r or cluster_r or {}).get("clusterUid", ctx["cluster_uid"]),
        "namespace": (approval_r or cluster_r or {}).get("namespace", ctx["namespace"]),
        "workspaceId": (approval_r or {}).get("workspaceId", ctx["workspace_id"]),
        "app": (approval_r or {}).get("app", ctx["app"]),
        "env": (approval_r or {}).get("env", ctx["env"]),
        "partition": (approval_r or {}).get("authorizedPartition", ctx["authorized_partition"]),
        "purpose": (approval_r or {}).get("purpose"),
        "actions": list((approval_r or {}).get("actions") or []),
        "ownerParty": (approval_r or {}).get("ownerParty"),
        "evidenceRef": (approval_r or {}).get("evidenceRef"),
    }

    profile_body = {
        "task": TASK,
        "schemaVersion": SCHEMA_VERSION,
        "target": target,
        "ownership": ownership,
        "budget": budget,
        "bootstrap": boot,
        "status": status,
        "targetEmpty": target_empty,
        "observedResources": resources,
        "gaps": gaps,
        "takeover": takeover,
        "redaction": receipt,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "claimsLiveUiVerified": False,
            "pendingJointChecks": [
                "真实集群只读核对（同源 BFF 获准端口）",
                "获准隔离目标的安装与首次激活核验",
                "引导权限清退回执联调",
            ],
        },
    }
    profile_body["profileDigest"] = digest_of({k: v for k, v in profile_body.items()
                                               if k != "profileDigest"})
    return profile_body


def synthetic_bundle() -> dict:
    """可重复读取的合成资料包：健康目标档案 + 固定边界标注。"""
    inputs = synthetic_inputs()
    healthy = build_target_profile(
        inputs["approval"], inputs["cluster"], inputs["install"],
        now=DEFAULT_NOW, context=inputs["context"])
    bundle = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "SyntheticTargetProfilePackage",
        "capturedAt": "2026-12-31T00:00:00Z",
        "inputs": inputs,
        "healthy": healthy,
    }
    bundle["profileDigest"] = healthy["profileDigest"]
    return bundle
