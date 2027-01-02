"""HH Deploy Studio 恢复依据（W54）：升级保护判断与恢复/演练证据核对。

本模块只处理合成/脱敏离线契约夹具，不连接集群、不启动业务服务、不写业务表。
分别核实数据库与附件覆盖、隔离目标和核验摘要；恢复点、迁移策略和独立演练结果
汇入升级保护判断。缺必要恢复点阻断，数据库通过不能代表附件通过；隔离目标未授权、
源卷变化或摘要不符时不承认演练对象。Studio 只跟踪证据，不覆盖源卷、不自动回退数据库。
现场 UI、真实施演与集群读回由对应获准联调卡复验。
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re

TASK = "W54"
SCHEMA_VERSION = "1.0"
DEFAULT_NOW = "2027-01-02T00:00:00Z"
DATA_KINDS = ("database", "attachment")

# 拒绝/阻断原因码与中文说明；只携带安全错误码、对象类别与手册引用，不携带原始敏感值。
REJECTION_REASONS = {
    "MISSING_RECOVERY_POINT": "缺少必要恢复点，升级前阻断",
    "RECOVERY_POINT_EXPIRED": "恢复点记录已过期，升级前阻断",
    "POINT_DIGEST_MISMATCH": "恢复点摘要与登记不符，不能承认覆盖",
    "ATTACHMENT_COVERAGE_MISSING": "附件覆盖未核实，数据库通过不能代表附件通过",
    "MIGRATION_INCOMPATIBLE": "数据库迁移策略与目标版本不兼容，升级前阻断",
    "TARGET_NOT_ISOLATED": "演练目标未与源卷隔离或绑定不连通，不能承认演练结果",
    "SOURCE_VOLUME_DRIFT": "源卷演练前后摘要不一致，恢复结果不可采信",
    "DRILL_NOT_REPLAYED": "独立恢复演练未在隔离目标回放",
    "SUMMARY_DIGEST_MISMATCH": "恢复摘要与登记摘要不符，不能采信",
    "MISSING_DRILL_EVIDENCE": "缺少独立演练证据",
}

DEFAULT_DATA_MANUAL = "runbooks/local-data.md"
DEFAULT_MIGRATION_MANUAL = "runbooks/migration.md"

BOUNDARY = {
    "testedBoundary": "local-contract-fixture",
    "claimsLiveUiVerified": False,
    "claimsLiveClusterVerified": False,
    "claimsLiveDrillVerified": False,
    "pendingJointChecks": [
        "获准隔离恢复目标的现场回放与实际读回由联调卡复验",
        "真实集群恢复点、卷归属与迁移兼容记录由获准联调卡复验",
    ],
}

_CONTEXT_KEYS = ("authorized_partition", "workspace_id", "app", "env",
                 "cluster_uid", "namespace", "generation")

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
_VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
)


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def boundary() -> dict:
    """返回本卡边界标注（副本）。"""
    return copy.deepcopy(BOUNDARY)


def default_context() -> dict:
    """获准隔离目标上下文（合成夹具，与 W01 默认上下文一致）。"""
    return {
        "authorized_partition": "partition-dev",
        "workspace_id": "hh-sample",
        "app": "A",
        "env": "test",
        "cluster_uid": "cluster-uid-dev",
        "namespace": "hh-test",
        "generation": 7,
    }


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


def _normalize_context(context) -> dict:
    if not isinstance(context, dict):
        return {}
    return {key: context[key] for key in _CONTEXT_KEYS
            if key in context and context[key] not in (None, "")}


def _redact(value, path: str, removed: list, replaced: list):
    """递归脱敏：敏感键丢弃并留痕，凭据类字符串替换为占位，不回传原值。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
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
    body = {
        "rawValuesExported": False,
        "removedFields": [dict(item) for item in removed],
        "replacedValues": [dict(item) for item in replaced],
        "rulesApplied": sorted({item["reason"] for item in removed + replaced}),
    }
    body["receiptId"] = digest_of(body)
    return body


def _sha(token: str) -> str:
    return "sha256:" + token * 64


# ---------------------------------------------------------------------------
# 合成输入夹具
# ---------------------------------------------------------------------------

def synthetic_recovery_point(*, kind: str = "database", expired: bool = False,
                             digest_match: bool = True,
                             verified_objects: list[dict] | None = None,
                             captured_at: str = "2027-01-01T00:10:00Z",
                             expires_at: str | None = None,
                             source_volume: str = "vol-app-a-data",
                             notes: dict | None = None,
                             manual_ref: str = DEFAULT_DATA_MANUAL) -> dict:
    """构造可重复的合成恢复点夹具；过期/摘要不符等反例由参数切换。

    verifiedObjects 为恢复点内已验证对象清单（对象引用、类别、对象摘要）。
    """
    if kind not in DATA_KINDS:
        raise ValueError(f"unknown recovery point kind: {kind}")
    if expires_at is None:
        expires_at = "2026-12-30T00:00:00Z" if expired else "2027-01-09T00:00:00Z"
    recorded = _sha("1")
    observed = recorded if digest_match else _sha("2")
    if verified_objects is None:
        object_ref = "obj-database-1" if kind == "database" else "obj-attachment-1"
        verified_objects = [{
            "objectRef": object_ref,
            "kind": kind,
            "digest": _sha("a") if kind == "database" else _sha("c"),
        }]
    return {
        "pointId": f"rp-{kind}-sample-1",
        "kind": kind,
        "capturedAt": captured_at,
        "expiresAt": expires_at,
        "sourceVolume": source_volume,
        "sourceVolumeDigest": _sha("b"),
        "recordedDigest": recorded,
        "observedDigest": observed,
        "verifiedObjects": copy.deepcopy(verified_objects),
        "manualRef": manual_ref,
        "notes": copy.deepcopy(notes),
    }


def synthetic_migration(*, compatible: bool = True,
                        manual_ref: str = DEFAULT_MIGRATION_MANUAL,
                        notes: dict | None = None) -> dict:
    """构造合成迁移策略夹具；compatible=False 表示与目标版本不兼容。"""
    return {
        "strategyId": "mig-sample-1",
        "fromVersion": "7.0",
        "targetVersion": "7.1",
        "compatible": compatible,
        "manualRef": manual_ref,
        "notes": copy.deepcopy(notes),
    }


def synthetic_drill(*, attachment_evidence: bool = True, isolated: bool = True,
                    replayed: bool = True, source_unchanged: bool = True,
                    summary_match: bool = True,
                    expected_objects: list[dict] | None = None,
                    restored_objects: list[dict] | None = None,
                    manual_ref: str = DEFAULT_DATA_MANUAL) -> dict:
    """构造合成独立恢复演练夹具。

    attachment_evidence=False 时去掉附件类别证据对象；source_unchanged=False
    模拟源卷演练前后摘要漂移；summary_match=False 模拟恢复摘要不符。
    """
    db_obj = {"objectRef": "obj-database-1", "kind": "database", "digest": _sha("a")}
    att_obj = {"objectRef": "obj-attachment-1", "kind": "attachment", "digest": _sha("c")}
    if expected_objects is None:
        expected_objects = [db_obj] + ([att_obj] if attachment_evidence else [])
    if restored_objects is None:
        restored_objects = copy.deepcopy(expected_objects)
    source_digest = _sha("b")
    observed_source = source_digest if source_unchanged else _sha("d")
    recorded_summary = _sha("3")
    observed_summary = recorded_summary if summary_match else _sha("4")
    return {
        "drillId": "drill-sample-1",
        "target": default_context(),
        "isolated": isolated,
        "replayed": replayed,
        "sourceVolume": "vol-app-a-data",
        "sourceVolumeDigest": source_digest,
        "observedSourceVolumeDigest": observed_source,
        "sourceVolumeUnchanged": source_unchanged,
        "recordedSummaryDigest": recorded_summary,
        "observedSummaryDigest": observed_summary,
        "expectedObjects": copy.deepcopy(expected_objects),
        "restoredObjects": copy.deepcopy(restored_objects),
        "manualRef": manual_ref,
        "exitCode": 0,
    }


def synthetic_inputs() -> dict:
    """可重复读取的合成输入包：数据库/附件恢复点、兼容迁移策略与健康演练。"""
    points = {
        "database": synthetic_recovery_point(kind="database"),
        "attachment": synthetic_recovery_point(kind="attachment"),
    }
    return {
        "points": points,
        "migration": synthetic_migration(compatible=True),
        "drill": synthetic_drill(),
        "context": default_context(),
    }


# ---------------------------------------------------------------------------
# 升级保护判断
# ---------------------------------------------------------------------------

def _reason(code: str, kind: str | None, manual_ref: str | None) -> dict:
    return {"code": code, "message": REJECTION_REASONS[code],
            "manualRef": manual_ref, "kind": kind}


def _binding_linked(target: dict, ctx: dict) -> bool:
    left = _normalize_context(target)
    if not left:
        return False
    return all(left.get(key) == ctx.get(key) for key in
               ("cluster_uid", "namespace", "workspace_id", "app", "env"))


def evaluate_upgrade_guard(*, points: dict, migration: dict | None,
                           drill: dict | None, context: dict | None = None,
                           now: str | None = None) -> dict:
    """由恢复点、迁移策略和独立演练结果生成升级保护判断（纯函数，不发起写入）。

    分别核实数据库与附件覆盖、隔离目标和核验摘要；任一强制条件不满足即
    执行前阻断，并给出原因码、对象类别与负责手册。判断始终禁止自动降级。
    """
    now = now or DEFAULT_NOW
    now_ts = _parse_ts(now)
    ctx = {**default_context(), **_normalize_context(context)}

    removed, replaced = [], []
    points_r = _redact(points, "points", removed, replaced) if isinstance(points, dict) else {}
    migration_r = _redact(migration, "migration", removed, replaced) if migration else None
    drill_r = _redact(drill, "drill", removed, replaced) if drill else None
    receipt = _redaction_receipt(removed, replaced)

    reasons: list[dict] = []
    commands: list[dict] = []

    # ---- 迁移策略兼容性核对（SV72：不兼容执行前阻断，禁止自动降级） ----
    migration_ok = bool(migration_r and migration_r.get("compatible"))
    if migration_r is None:
        reasons.append(_reason("MISSING_DRILL_EVIDENCE", None, None))
    elif not migration_ok:
        reasons.append(_reason("MIGRATION_INCOMPATIBLE", "database",
                               migration_r.get("manualRef")))
    commands.append({
        "seq": 1, "action": "verify-migration-strategy", "kind": "database",
        "exitCode": 0 if migration_ok else 1,
        "preDiff": "handoff://recovery/migration/pre",
        "postDiff": "handoff://recovery/migration/post",
    })

    # ---- 恢复点覆盖核对：数据库与附件分别核实，互不可替代 ----
    coverage: dict[str, dict] = {}
    verified_by_kind: dict[str, dict[str, dict]] = {}
    seq = 2
    for kind in DATA_KINDS:
        point = points_r.get(kind) if isinstance(points_r, dict) else None
        present = point is not None
        fresh = False
        digest_match = False
        verified: list[dict] = []
        if present:
            captured_ts = _parse_ts(point.get("capturedAt"))
            expires_ts = _parse_ts(point.get("expiresAt"))
            fresh = bool(captured_ts and expires_ts and now_ts and captured_ts <= now_ts
                         and expires_ts >= now_ts)
            digest_match = point.get("recordedDigest") == point.get("observedDigest")
            verified = list(point.get("verifiedObjects") or [])
        covered = present and fresh and digest_match
        coverage[kind] = {
            "present": present,
            "fresh": fresh,
            "digestMatch": digest_match,
            "covered": covered,
            "pointRef": point.get("pointId") if present else None,
            "expiresAt": point.get("expiresAt") if present else None,
            "verifiedObjects": verified,
        }
        verified_by_kind[kind] = {obj.get("objectRef"): obj for obj in verified
                                  if isinstance(obj, dict) and obj.get("objectRef")}
        commands.append({
            "seq": seq, "action": "verify-recovery-point", "kind": kind,
            "exitCode": 0 if covered else 1,
            "preDiff": f"handoff://recovery/{kind}/pre",
            "postDiff": f"handoff://recovery/{kind}/post",
        })
        seq += 1
        if not present:
            reasons.append(_reason("MISSING_RECOVERY_POINT", kind, None))
        elif not fresh:
            reasons.append(_reason("RECOVERY_POINT_EXPIRED", kind,
                                   point.get("manualRef")))
        elif not digest_match:
            reasons.append(_reason("POINT_DIGEST_MISMATCH", kind,
                                   point.get("manualRef")))

    # 数据库通过不能代表附件通过：附件缺口必须单列
    if coverage["database"]["covered"] and not coverage["attachment"]["covered"]:
        reasons.append(_reason("ATTACHMENT_COVERAGE_MISSING", "attachment",
                               DEFAULT_DATA_MANUAL))

    # ---- 隔离目标核对 ----
    target = {"isolated": False, "bindingLinked": False, "context": ctx,
              "evidenceRef": (drill_r or {}).get("drillId")}
    target_ok = False
    if drill_r is None:
        reasons.append(_reason("MISSING_DRILL_EVIDENCE", None, None))
    else:
        target_ctx = drill_r.get("target") or {}
        target["isolated"] = bool(drill_r.get("isolated"))
        target["bindingLinked"] = _binding_linked(target_ctx, ctx)
        target["context"] = {**ctx, **_normalize_context(target_ctx)}
        target_ok = target["isolated"] and target["bindingLinked"]
        if not target_ok:
            reasons.append(_reason("TARGET_NOT_ISOLATED", "drill",
                                   drill_r.get("manualRef")))

    # ---- 源卷对照与恢复摘要核对（SV73） ----
    source_unchanged = bool(drill_r and drill_r.get("sourceVolumeUnchanged")
                            and drill_r.get("sourceVolumeDigest")
                            == drill_r.get("observedSourceVolumeDigest"))
    summary_match = bool(drill_r and drill_r.get("recordedSummaryDigest")
                         == drill_r.get("observedSummaryDigest"))
    replayed = bool(drill_r and drill_r.get("replayed"))
    if drill_r is not None:
        if not source_unchanged:
            reasons.append(_reason("SOURCE_VOLUME_DRIFT", "drill",
                                   drill_r.get("manualRef")))
        if not summary_match:
            reasons.append(_reason("SUMMARY_DIGEST_MISMATCH", "drill",
                                   drill_r.get("manualRef")))
        if not replayed:
            reasons.append(_reason("DRILL_NOT_REPLAYED", "drill",
                                   drill_r.get("manualRef")))

    drill_ok = target_ok and source_unchanged and summary_match and replayed
    commands.append({
        "seq": seq, "action": "replay-independent-drill", "kind": "drill",
        "exitCode": 0 if drill_ok else 1,
        "preDiff": "handoff://recovery/drill/pre",
        "postDiff": "handoff://recovery/drill/post",
    })

    # ---- 只承认已验证对象：恢复点登记、回放摘要一致才纳入；未覆盖项单列 ----
    expected = list((drill_r or {}).get("expectedObjects") or [])
    restored = list((drill_r or {}).get("restoredObjects") or [])
    admitted: list[dict] = []
    for obj in restored:
        if not isinstance(obj, dict):
            continue
        kind = obj.get("kind")
        point_objects = verified_by_kind.get(kind, {})
        registered = point_objects.get(obj.get("objectRef"))
        if registered and obj.get("digest") == registered.get("digest"):
            admitted.append(copy.deepcopy(obj))
    admitted_refs = {obj["objectRef"] for obj in admitted}
    uncovered: list[dict] = []
    seen_uncovered: set[str] = set()
    for obj in restored + expected:
        if not isinstance(obj, dict):
            continue
        ref = obj.get("objectRef")
        if ref and ref not in admitted_refs and ref not in seen_uncovered:
            uncovered.append(copy.deepcopy(obj))
            seen_uncovered.add(ref)

    summary = {
        "drillReplayed": replayed,
        "sourceVolumeUnchanged": source_unchanged,
        "digestMatch": summary_match,
        "summaryDigest": (drill_r or {}).get("observedSummaryDigest"),
    }

    blocking = bool(reasons)
    judgment = {
        "verdict": "blocked" if blocking else "proceed",
        "blocking": blocking,
        "reasons": reasons,
        "downgradeProhibited": True,
        "autoDowngrade": False,
        "executedBeforeGuard": False,
    }

    body = {
        "task": TASK,
        "schemaVersion": SCHEMA_VERSION,
        "judgment": judgment,
        "coverage": coverage,
        "target": target,
        "summary": summary,
        "drill": {"admittedObjects": admitted, "uncoveredObjects": uncovered},
        "commands": commands,
        "redaction": receipt,
        "boundaries": boundary(),
    }
    body["evidenceDigest"] = digest_of({k: v for k, v in body.items()
                                        if k != "evidenceDigest"})
    return body


def synthetic_bundle() -> dict:
    """可重复读取的合成证据包：健康升级保护判断 + 固定边界标注。"""
    inputs = synthetic_inputs()
    healthy = evaluate_upgrade_guard(
        points=inputs["points"], migration=inputs["migration"],
        drill=inputs["drill"], context=inputs["context"])
    bundle = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "SyntheticRecoveryEvidencePackage",
        "capturedAt": DEFAULT_NOW,
        "inputs": inputs,
        "healthy": healthy,
    }
    bundle["evidenceDigest"] = healthy["evidenceDigest"]
    return bundle
