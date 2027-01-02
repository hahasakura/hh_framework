"""HH Deploy Studio 实例明细投影（W02）：逐实例稳定标识、镜像归属与同名重建比较。

输入是脱敏后的工作负载观测及批次引用；仅投影已提供的实例明细。
只有就绪数量时返回显式缺口，不生成实例名，不依据副本数量推断镜像一致。
本模块为纯函数，无集群、文件或网络副作用，只供本地契约与视图消费。
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re

TASK = "W02"
SCHEMA_VERSION = "1.0"
SUPPORTED_MAJORS = ("1",)
DEFAULT_NOW = "2026-12-31T00:10:00Z"
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
FORMAT_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
EXPECTED_MODULES = ("iam", "basic", "file", "message", "workflow", "open", "ops", "release")
EXPECTED_MODULE_SET = set(EXPECTED_MODULES)
AUXILIARY_ROLES = ("staticEntry", "database", "migrationJob")
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("inline-credential", re.compile(r"(?i)(?:password|passwd|pwd|token|api[_-]?key)=[^&\s]{4,}")),
)
BLOCKING_GAPS = {
    "INVALID_FORMAT", "UNSUPPORTED_MAJOR_VERSION", "INSTANCE_DETAILS_MISSING",
    "MISSING_STABLE_INSTANCE_ID", "DUPLICATE_INSTANCE_ID", "READY_COUNT_MISMATCH",
    "INSTANCE_IMAGE_MISSING", "WORKLOAD_MISSING", "MULTIPLE_BACKEND_WORKLOADS",
    "MISSING_BACKEND_WORKLOAD", "ENTRY_MISSING",
}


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


def _freshness(observed_at, expires_at, now: str) -> dict:
    evaluated = _parse_ts(now) or _parse_ts(DEFAULT_NOW)
    base = {
        "observedAt": observed_at if isinstance(observed_at, str) else None,
        "expiresAt": expires_at if isinstance(expires_at, str) else None,
        "evaluatedAt": now if isinstance(now, str) else DEFAULT_NOW,
        "readable": True,
        "realtime": False,
    }
    if not observed_at and not expires_at:
        return dict(base, state="unknown", reason="MISSING_OBSERVED_TIME")
    if not observed_at or not expires_at:
        return dict(base, state="unknown", reason="INCOMPLETE_VALIDITY_WINDOW")
    observed = _parse_ts(observed_at)
    expires = _parse_ts(expires_at)
    if not observed or not expires:
        return dict(base, state="unknown", reason="INVALID_TIME_FORMAT")
    if expires < observed:
        return dict(base, state="unknown", reason="INVALID_TIME_ORDER")
    if evaluated >= expires:
        return dict(base, state="expired_history", reason="EXPIRED_AT_OR_BEFORE_EVALUATION",
                    historyReadable=True)
    return dict(base, state="current", reason="WITHIN_VALIDITY_WINDOW")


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


def _format_check(doc):
    version = doc.get("schemaVersion")
    if version is None:
        version = doc.get("formatVersion")
    if version is None:
        return None, ("INVALID_FORMAT", "missing format version")
    if not isinstance(version, str) or not FORMAT_RE.match(version):
        return version, ("INVALID_FORMAT", "invalid format version")
    if version.split(".")[0] not in SUPPORTED_MAJORS:
        return version, ("UNKNOWN_MAJOR_VERSION", "unsupported major version")
    return version, None


def _pick(doc, keys):
    if not isinstance(doc, dict):
        return {}
    return {key: copy.deepcopy(doc[key]) for key in keys if key in doc}


def _normalize_context(context, doc) -> dict:
    source = context if isinstance(context, dict) else {}
    target = doc.get("target") if isinstance(doc.get("target"), dict) else {}
    out = {}
    mapping = (
        ("workspace_id", source.get("workspace_id", doc.get("workspaceId"))),
        ("app", source.get("app", doc.get("appId"))),
        ("env", source.get("env", doc.get("env"))),
        ("cluster_uid", source.get("cluster_uid", target.get("clusterUid"))),
        ("namespace", source.get("namespace", target.get("namespace"))),
        ("authorized_partition", source.get("authorized_partition")),
    )
    for key, value in mapping:
        if value not in (None, ""):
            out[key] = value
    return out


def synthetic_expected_image() -> dict:
    return {
        "repository": "registry.local/hh/server",
        "tag": "0.1.0-local",
        "digest": "sha256:" + "a" * 64,
    }


def synthetic_observation(phase: str = "before") -> dict:
    """提供重建前/后两次可重复读取的合成实例观测（含脱敏测试字段）。"""
    if phase not in ("before", "after"):
        raise ValueError("phase must be before/after")
    expected = synthetic_expected_image()
    names = ["hh-server-6d8f9c-aaaaa", "hh-server-6d8f9c-bbbbb", "hh-server-6d8f9c-cccccc"]
    if phase == "before":
        observed_at, expires_at = "2026-12-31T00:00:10Z", "2026-12-31T01:00:10Z"
        uids = ["uid-hh-server-before-a", "uid-hh-server-before-b", "uid-hh-server-before-c"]
        batch_ids = [("batch-1", "receipt-batch-1"), ("batch-1", "receipt-batch-1"),
                     ("batch-2", "receipt-batch-2")]
        names_out = list(names)
    else:
        observed_at, expires_at = "2026-12-31T00:05:00Z", "2026-12-31T01:05:00Z"
        uids = ["uid-hh-server-after-a", "uid-hh-server-after-b", "uid-hh-server-after-c"]
        batch_ids = [("batch-2", "receipt-batch-2"), ("batch-2", "receipt-batch-2"),
                     ("batch-2", "receipt-batch-2")]
        names_out = [names[0], names[1], "hh-server-6d8f9c-dddddd"]
    instances = []
    for idx, uid in enumerate(uids):
        instances.append({
            "podUid": uid,
            "podName": names_out[idx],
            "ready": True,
            "image": {
                "repository": expected["repository"],
                "tag": expected["tag"],
                "digest": expected["digest"],
            },
            "batchRef": {"batchId": batch_ids[idx][0], "receiptRef": batch_ids[idx][1]},
            "remark": "https://synthetic:W02_SYNTHETIC_PASS@example.invalid/pod" if idx == 0
                      else "restricted",
        })
    return {
        "schemaVersion": "1.0",
        "workspaceId": "hh-sample",
        "appId": "A",
        "env": "test",
        "target": {"clusterUid": "cluster-uid-dev", "namespace": "hh-test"},
        "observedAt": observed_at,
        "expiresAt": expires_at,
        "token": "W02_SYNTHETIC_TOKEN_NEVER_EXPORT",
        "source_trusted": True,
        "workloads": [{
            "workloadId": "hh-server",
            "kind": "Deployment",
            "role": "backend",
            "displayName": "hh-server",
            "desiredReplicas": 3,
            "readyReplicas": 3,
            "modules": list(EXPECTED_MODULES),
            "entries": [
                {"host": "sandbox.hh.test", "path": "/", "bff": "same-origin",
                 "backendWorkload": "hh-server"},
                {"host": "sandbox.hh.test", "path": "/v1", "bff": "same-origin",
                 "backendWorkload": "hh-server"},
            ],
            "instances": instances,
        }],
        "auxiliary": [
            {"role": "staticEntry", "name": "sandbox-web", "entry": "https://sandbox.hh.test/"},
            {"role": "database", "name": "postgres", "service": "hh-postgres"},
            {"role": "migrationJob", "name": "hh-migrate"},
        ],
    }


def count_only_observation(ready: int = 3, desired: int = 3) -> dict:
    """模拟只有就绪/期望数量的上游观测，不提供逐实例列表。"""
    return {
        "schemaVersion": "1.0",
        "workspaceId": "hh-sample",
        "appId": "A",
        "env": "test",
        "target": {"clusterUid": "cluster-uid-dev", "namespace": "hh-test"},
        "observedAt": "2026-12-31T00:00:10Z",
        "expiresAt": "2026-12-31T01:00:10Z",
        "workloads": [{
            "workloadId": "hh-server",
            "kind": "Deployment",
            "role": "backend",
            "displayName": "hh-server",
            "desiredReplicas": desired,
            "readyReplicas": ready,
            "instanceDetailsAvailable": False,
            "declaredImage": copy.deepcopy(synthetic_expected_image()),
            "modules": list(EXPECTED_MODULES),
            "entries": [
                {"host": "sandbox.hh.test", "path": "/", "bff": "same-origin",
                 "backendWorkload": "hh-server"},
            ],
        }],
        "auxiliary": [
            {"role": "staticEntry", "name": "sandbox-web", "entry": "https://sandbox.hh.test/"},
            {"role": "database", "name": "postgres", "service": "hh-postgres"},
            {"role": "migrationJob", "name": "hh-migrate"},
        ],
    }


def _normalize_modules(raw_modules, workload_id: str, gaps: list) -> list[dict]:
    if not isinstance(raw_modules, list):
        gaps.append({"code": "MODULES_MISSING", "workloadId": workload_id,
                     "message": "缺少已启用模块清单；不虚构模块"})
        return []
    out = []
    seen = set()
    for index, item in enumerate(raw_modules):
        module_id = item.get("id") if isinstance(item, dict) else item
        if not isinstance(module_id, str) or not module_id.strip():
            gaps.append({"code": "INVALID_MODULE", "workloadId": workload_id,
                         "path": f"modules[{index}]"})
            continue
        module_id = module_id.strip()
        if module_id in seen:
            continue
        seen.add(module_id)
        if module_id not in EXPECTED_MODULE_SET:
            gaps.append({"code": "UNKNOWN_MODULE", "workloadId": workload_id,
                         "module": module_id,
                         "message": "未知模块不进入现行八模块展示"})
            continue
        out.append({"id": module_id, "isService": False, "source": "assembly"})
    return out


def _normalize_entries(raw_entries, workload_id: str, known_workloads: set, gaps: list) -> list[dict]:
    if not isinstance(raw_entries, list):
        return []
    out = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            gaps.append({"code": "INVALID_ENTRY", "workloadId": workload_id,
                         "path": f"entries[{index}]"})
            continue
        host = item.get("host")
        path = item.get("path")
        bff = item.get("bff")
        backend = item.get("backendWorkload")
        if not all(isinstance(v, str) and v for v in (host, path, bff, backend)):
            gaps.append({"code": "INVALID_ENTRY", "workloadId": workload_id,
                         "path": f"entries[{index}]"})
            continue
        if backend not in known_workloads:
            gaps.append({"code": "ENTRY_BACKEND_MISMATCH", "workloadId": workload_id,
                         "path": f"entries[{index}]", "backendWorkload": backend})
            continue
        out.append({"host": host, "path": path, "bff": bff, "backendWorkload": backend})
    return out


def _normalize_expected_image(expected_image):
    if isinstance(expected_image, str):
        return {"digest": expected_image, "repository": None, "tag": None}
    if not isinstance(expected_image, dict):
        return None
    out = {
        "digest": expected_image.get("digest"),
        "repository": expected_image.get("repository"),
        "tag": expected_image.get("tag"),
    }
    if not isinstance(out["digest"], str) or not SHA256_RE.match(out["digest"]):
        return None
    return out


def _image_projection(raw_image, expected_image, path: str, gaps: list) -> dict:
    expected = _normalize_expected_image(expected_image)
    invalid = {"repository": None, "tag": None, "digest": None,
               "digestPurpose": "artifact", "algorithm": "sha256",
               "expectedDigest": expected["digest"] if expected else None,
               "status": "missing", "reason": "INSTANCE_IMAGE_MISSING"}
    if not isinstance(raw_image, dict):
        gaps.append({"code": "INSTANCE_IMAGE_MISSING", "path": path})
        return invalid
    repository = raw_image.get("repository")
    tag = raw_image.get("tag")
    digest = raw_image.get("digest")
    if not isinstance(digest, str) or not SHA256_RE.match(digest):
        gaps.append({"code": "INSTANCE_IMAGE_MISSING", "path": path})
        return invalid
    out = {
        "repository": repository if isinstance(repository, str) and repository else None,
        "tag": tag if isinstance(tag, str) and tag else None,
        "digest": digest,
        "algorithm": "sha256",
        "digestPurpose": "artifact",
        "expectedDigest": expected["digest"] if expected else None,
        "status": "unverified",
        "reason": "NO_EXPECTED_IMAGE",
    }
    if not expected:
        return out
    if digest != expected["digest"]:
        same_tag = bool(out["tag"] and expected["tag"] and out["tag"] == expected["tag"])
        out.update(status="drift",
                   reason="SAME_TAG_DIFFERENT_DIGEST" if same_tag else "IMAGE_DIGEST_MISMATCH")
        return out
    if expected["repository"] and out["repository"] and out["repository"] != expected["repository"]:
        out.update(status="drift", reason="IMAGE_REPOSITORY_MISMATCH")
        return out
    if expected["tag"] and out["tag"] and out["tag"] != expected["tag"]:
        out.update(status="drift", reason="IMAGE_TAG_MISMATCH")
        return out
    out.update(status="match", reason="IMAGE_MATCH")
    return out


def _normalize_batch_ref(raw, fallback, path: str, gaps: list):
    candidate = raw if isinstance(raw, dict) else (fallback if isinstance(fallback, dict) else None)
    if not candidate:
        gaps.append({"code": "INSTANCE_BATCH_REF_MISSING", "path": path})
        return None
    batch_id = candidate.get("batchId", candidate.get("batch_id"))
    receipt_ref = candidate.get("receiptRef", candidate.get("receipt_ref"))
    if not isinstance(batch_id, str) or not batch_id or not isinstance(receipt_ref, str) or not receipt_ref:
        gaps.append({"code": "INSTANCE_BATCH_REF_MISSING", "path": path})
        return None
    return {"batchId": batch_id, "receiptRef": receipt_ref}


def _empty_result(state: str, *, error_code=None, message="", version=None, redaction=None) -> dict:
    body = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "InstanceImageProjection",
        "task": TASK,
        "state": state,
        "errorCode": error_code,
        "message": message,
        "formatVersion": version,
        "detailStatus": "gap" if state not in ("ok",) else "complete",
        "context": {},
        "observedAt": None,
        "workloads": [],
        "auxiliary": [],
        "application": {
            "backendWorkloads": [], "singleBackend": False, "moduleCount": 0,
            "modules": [], "entries": [],
        },
        "gaps": [{"code": error_code or state.upper(), "location": "root"}],
        "detailGap": {"code": error_code or state.upper(), "message": message or state},
        "freshness": {"state": "unavailable", "readable": False, "realtime": False,
                      "reason": state.upper()},
        "redaction": redaction or _redaction_receipt([], []),
        "verdict": state,
        "canReplaceSv05": False,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "claimsLiveUiVerified": False,
            "pendingJointChecks": [
                "现场界面展开实例与入口跳转待联调",
                "真实目标逐实例读回与授权批次绑定待获准联调卡复验",
            ],
        },
    }
    body["projectionDigest"] = digest_of(body)
    return body


def project_instances(observation, *, expected_image=None, context=None,
                      now: str | None = None) -> dict:
    """把脱敏工作负载观测投影为逐实例与镜像视图；缺失明细只报缺口。"""
    evaluated_now = now or DEFAULT_NOW
    if observation is None or observation == {}:
        return _empty_result("empty", message="未提供工作负载观测，保留空态不生成实例")
    if not isinstance(observation, dict):
        return _empty_result("invalid_format", error_code="INVALID_FORMAT",
                             message="观测根节点必须为对象")
    version, version_error = _format_check(observation)
    if version_error:
        code, _ = version_error
        state = "unsupported_version" if code == "UNKNOWN_MAJOR_VERSION" else "invalid_format"
        message = (f"未知主版本 {version}，拒绝解析；支持主版本 1"
                   if state == "unsupported_version" else "报告格式错误：格式版本缺失或非法")
        return _empty_result(state, error_code=code, message=message, version=version)
    removed, replaced = [], []
    doc = _scan_redact(observation, "observation", removed, replaced)
    redaction = _redaction_receipt(removed, replaced)
    ctx = _normalize_context(context, doc)
    raw_workloads = doc.get("workloads")
    if not isinstance(raw_workloads, list):
        return _empty_result("invalid_format", error_code="INVALID_FORMAT",
                             message="报告格式错误：workloads 必须为列表",
                             version=version, redaction=redaction)
    app_id = doc.get("appId") or ctx.get("app")
    if not isinstance(app_id, str) or not app_id.strip():
        return _empty_result("invalid_format", error_code="INVALID_FORMAT",
                             message="报告格式错误：缺少 appId",
                             version=version, redaction=redaction)
    if not raw_workloads:
        result = _empty_result("empty", message="观测未包含工作负载",
                               version=version, redaction=redaction)
        result["context"] = ctx
        result["application"]["appId"] = app_id
        result.pop("projectionDigest", None)
        result["projectionDigest"] = digest_of(result)
        return result

    gaps: list[dict] = []
    known_workloads = set()
    for index, raw in enumerate(raw_workloads):
        if not isinstance(raw, dict):
            return _empty_result("invalid_format", error_code="INVALID_FORMAT",
                                 message=f"workloads[{index}] 必须为对象",
                                 version=version, redaction=redaction)
        wid = raw.get("workloadId")
        if not isinstance(wid, str) or not wid.strip():
            gaps.append({"code": "WORKLOAD_MISSING", "path": f"workloads[{index}].workloadId"})
            continue
        known_workloads.add(wid)
    doc_observed = doc.get("observedAt")
    doc_expires = doc.get("expiresAt")
    freshness = _freshness(doc_observed, doc_expires, evaluated_now)
    workloads_out = []
    all_modules = []
    all_entries = []
    detail_statuses = []
    conflict = False
    for index, raw in enumerate(raw_workloads):
        if not isinstance(raw, dict):
            continue
        wid = raw.get("workloadId")
        if not isinstance(wid, str) or not wid.strip():
            continue
        role = raw.get("role") if isinstance(raw.get("role"), str) else None
        workload_gaps: list[dict] = []
        desired = raw.get("desiredReplicas", raw.get("desired_replicas"))
        ready_declared = raw.get("readyReplicas", raw.get("ready_replicas"))
        if not isinstance(desired, int) or desired < 0:
            desired = None
        if not isinstance(ready_declared, int) or ready_declared < 0:
            ready_declared = None
        raw_instances = raw.get("instances")
        raw_instance_list = raw_instances if isinstance(raw_instances, list) else None
        if raw_instances is not None and not isinstance(raw_instances, list):
            workload_gaps.append({"code": "INVALID_FORMAT", "workloadId": wid,
                                  "path": f"workloads[{index}].instances"})
        explicit_gap = raw.get("instanceDetailsAvailable") is False
        missing_details = (raw_instance_list is None or len(raw_instance_list) == 0) and (
            explicit_gap or (ready_declared is not None and ready_declared > 0)
            or (desired is not None and desired > 0))
        instances_out = []
        computed_ready = None
        image_status = {
            "status": "not_inferable_from_count",
            "consistent": None, "matched": None, "drift": None, "missing": None,
            "reason": "NOT_INFERABLE_FROM_COUNT", "perInstanceCounted": False,
        }
        detail_status = "gap" if missing_details else "complete"
        if missing_details:
            ready_text = ready_declared if ready_declared is not None else 0
            gap = {
                "code": "INSTANCE_DETAILS_MISSING",
                "workloadId": wid,
                "message": f"已知 {ready_text} 个就绪副本，缺少实例明细",
                "knownReadyReplicas": ready_text,
                "fabricatedInstanceCount": 0,
            }
            workload_gaps.append(gap)
        elif raw_instance_list is not None and len(raw_instance_list) > 0:
            seen_ids = set()
            valid_count = 0
            ready_values = []
            for item_index, item in enumerate(raw_instance_list):
                item_path = f"workloads[{index}].instances[{item_index}]"
                if not isinstance(item, dict):
                    workload_gaps.append({"code": "INVALID_FORMAT", "workloadId": wid,
                                          "path": item_path})
                    detail_status = "gap"
                    continue
                stable_id = None
                identity_source = None
                for key in ("podUid", "instanceId", "stableId"):
                    candidate = item.get(key)
                    if isinstance(candidate, str) and candidate.strip():
                        stable_id = candidate.strip()
                        identity_source = key
                        break
                if not stable_id:
                    workload_gaps.append({
                        "code": "MISSING_STABLE_INSTANCE_ID", "workloadId": wid,
                        "path": item_path,
                        "message": "缺少上游稳定标识，不根据展示名称或序号生成实例名",
                    })
                    detail_status = "gap"
                    continue
                if stable_id in seen_ids:
                    conflict = True
                    detail_status = "gap"
                    workload_gaps.append({"code": "DUPLICATE_INSTANCE_ID",
                                          "workloadId": wid, "path": item_path,
                                          "instanceId": stable_id})
                    continue
                seen_ids.add(stable_id)
                ready = item.get("ready")
                if not isinstance(ready, bool):
                    workload_gaps.append({"code": "INSTANCE_READY_MISSING",
                                          "workloadId": wid, "path": item_path})
                    ready = None
                display_name = item.get("displayName", item.get("podName", item.get("name")))
                if not isinstance(display_name, str) or not display_name:
                    display_name = None
                image = _image_projection(
                    item.get("image"), expected_image,
                    f"{item_path}.image", workload_gaps)
                batch_ref = _normalize_batch_ref(
                    item.get("batchRef", item.get("batch_ref")),
                    raw.get("batchRef", raw.get("batch_ref")),
                    f"{item_path}.batchRef", workload_gaps)
                observed_at = item.get("observedAt") if isinstance(item.get("observedAt"), str) \
                    else (raw.get("observedAt") if isinstance(raw.get("observedAt"), str) else doc_observed)
                item_fresh = _freshness(observed_at, doc_expires, evaluated_now)
                entry = None
                # 入口在归一化后再挂载；先在下面 workload 级补齐
                instances_out.append({
                    "workloadId": wid,
                    "instanceId": stable_id,
                    "identitySource": identity_source,
                    "displayName": display_name,
                    "displayNameIsIdentity": False,
                    "ready": ready,
                    "image": image,
                    "batchRef": batch_ref,
                    "entry": entry,
                    "observedAt": observed_at,
                    "freshness": item_fresh,
                    "redaction": {"rawValuesExported": False},
                })
                valid_count += 1
                if isinstance(ready, bool):
                    ready_values.append(ready)
            computed_ready = sum(1 for r in ready_values if r is True) \
                if len(ready_values) == len(raw_instance_list) else None
            if ready_declared is not None and computed_ready is not None \
                    and ready_declared != computed_ready:
                detail_status = "gap"
                workload_gaps.append({"code": "READY_COUNT_MISMATCH", "workloadId": wid,
                                      "declared": ready_declared, "fromInstances": computed_ready})
            if any(g["code"] in ("INSTANCE_IMAGE_MISSING",) for g in workload_gaps):
                detail_status = "gap"
            if ready_values and len(ready_values) != valid_count:
                detail_status = "gap"
            if valid_count == 0 and not missing_details:
                detail_status = "gap"
            statuses = [i["image"]["status"] for i in instances_out]
            matched = statuses.count("match")
            drift = statuses.count("drift")
            missing = statuses.count("missing") + statuses.count("unverified")
            if detail_status == "complete":
                if missing:
                    image_status = {"status": "incomplete", "consistent": None,
                                    "matched": matched, "drift": drift, "missing": missing,
                                    "reason": "IMAGE_EVIDENCE_INCOMPLETE", "perInstanceCounted": True}
                elif drift:
                    image_status = {"status": "drift", "consistent": False,
                                    "matched": matched, "drift": drift, "missing": 0,
                                    "reason": "ONE_OR_MORE_INSTANCE_DIGEST_MISMATCH",
                                    "perInstanceCounted": True}
                elif matched == len(instances_out) and matched > 0:
                    image_status = {"status": "consistent", "consistent": True,
                                    "matched": matched, "drift": 0, "missing": 0,
                                    "reason": "ALL_INSTANCES_MATCH_EXPECTED",
                                    "perInstanceCounted": True}
                else:
                    image_status = {"status": "unverified", "consistent": None,
                                    "matched": matched, "drift": drift, "missing": missing,
                                    "reason": "NO_MATCH_EVIDENCE", "perInstanceCounted": True}
        elif raw_instance_list is not None and len(raw_instance_list) == 0:
            computed_ready = 0
            detail_status = "complete"

        modules = _normalize_modules(raw.get("modules"), wid, workload_gaps)
        entries = _normalize_entries(raw.get("entries"), wid, known_workloads, workload_gaps)
        if role == "backend" and not entries:
            workload_gaps.append({"code": "ENTRY_MISSING", "workloadId": wid,
                                  "message": "后端工作负载缺少应用入口"})
            detail_status = "gap"
        if instances_out and entries:
            for inst in instances_out:
                inst["entry"] = copy.deepcopy(entries[0])
        if detail_status == "gap":
            # 缺明细或部分缺失统一记录为明细缺口，不给出替代 SV05 的通过结论
            if not any(g["code"] == "INSTANCE_DETAILS_MISSING" for g in workload_gaps) \
                    and not missing_details:
                first_blocking = next((g for g in workload_gaps if g["code"] in BLOCKING_GAPS), None)
                if first_blocking:
                    workload_gaps.insert(0, {
                        "code": "INSTANCE_DETAILS_MISSING",
                        "workloadId": wid,
                        "message": "实例明细不完整，不能生成完整逐实例投影",
                        "knownReadyReplicas": ready_declared,
                        "fabricatedInstanceCount": 0,
                    })
            image_status = {
                "status": "not_inferable_from_count",
                "consistent": None, "matched": None, "drift": None, "missing": None,
                "reason": "NOT_INFERABLE_FROM_COUNT", "perInstanceCounted": False,
            }
        detail_statuses.append(detail_status)
        gaps.extend(workload_gaps)
        all_modules.extend(modules)
        all_entries.extend(entries)
        workloads_out.append({
            "workloadId": wid,
            "kind": raw.get("kind") if isinstance(raw.get("kind"), str) else None,
            "role": role,
            "displayName": raw.get("displayName") if isinstance(raw.get("displayName"), str)
                           else wid,
            "serviceCount": 1,
            "modules": modules,
            "moduleCount": len(modules),
            "modulesAsServices": False,
            "entries": entries,
            "entryCount": len(entries),
            "instances": instances_out,
            "instanceCount": len(instances_out),
            "counts": {
                "desired": desired if desired is not None else len(instances_out),
                "ready": ready_declared if ready_declared is not None else computed_ready,
                "readyFromInstances": computed_ready,
                "details": len(instances_out),
            },
            "detailStatus": detail_status,
            "fabricatedInstanceCount": 0,
            "imageStatus": image_status,
            "gaps": copy.deepcopy(workload_gaps),
        })

    backend_workloads = [w["workloadId"] for w in workloads_out if w["role"] == "backend"]
    single_backend = len(backend_workloads) == 1
    if len(backend_workloads) > 1:
        gaps.append({"code": "MULTIPLE_BACKEND_WORKLOADS", "workloads": backend_workloads})
    elif not backend_workloads:
        gaps.append({"code": "MISSING_BACKEND_WORKLOAD"})
    unique_modules = []
    seen_modules = set()
    for module in all_modules:
        if module["id"] not in seen_modules:
            seen_modules.add(module["id"])
            unique_modules.append(module)
    auxiliary_out = []
    raw_aux = doc.get("auxiliary")
    if isinstance(raw_aux, list):
        for item in raw_aux:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            if role in AUXILIARY_ROLES:
                auxiliary_out.append(_pick(item, ("role", "name", "entry", "service")))
    if len(workloads_out) == 0:
        gaps.append({"code": "WORKLOAD_MISSING"})
    blocking = any(g.get("code") in BLOCKING_GAPS for g in gaps)
    if conflict:
        state = "conflict"
    elif detail_statuses and all(s == "complete" for s in detail_statuses) \
            and single_backend and not blocking:
        state = "ok"
    else:
        state = "detail_gap"
    overall_detail = "complete" if state == "ok" and all(
        s == "complete" for s in detail_statuses) else "gap"
    detail_gap = None
    if overall_detail != "complete":
        detail_gap = next((copy.deepcopy(g) for g in gaps
                           if g.get("code") in BLOCKING_GAPS), None)
        if detail_gap is None:
            detail_gap = {"code": "INSTANCE_DETAILS_MISSING",
                          "message": "实例明细不完整，不能生成完整逐实例投影"}
    if state == "ok":
        if freshness["state"] == "current" and not gaps:
            verdict = "pass"
        elif freshness["state"] in ("expired_history", "unknown"):
            verdict = "history_only"
        else:
            verdict = "non_pass"
    elif state == "detail_gap":
        verdict = "detail_gap"
    elif state == "conflict":
        verdict = "non_pass"
    else:
        verdict = state
    can_replace = (state == "ok" and overall_detail == "complete"
                   and freshness["state"] == "current" and single_backend
                   and not gaps and bool(workloads_out)
                   and all(w["instanceCount"] > 0 for w in workloads_out))
    body = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "InstanceImageProjection",
        "task": TASK,
        "state": state,
        "errorCode": None,
        "message": "ok" if state == "ok" else "实例明细存在缺口或冲突",
        "formatVersion": version,
        "context": ctx,
        "observedAt": doc_observed,
        "detailStatus": overall_detail,
        "workloads": workloads_out,
        "auxiliary": auxiliary_out,
        "application": {
            "appId": app_id,
            "env": doc.get("env"),
            "workspaceId": doc.get("workspaceId"),
            "backendWorkloads": backend_workloads,
            "singleBackend": single_backend,
            "moduleCount": len(unique_modules),
            "modules": unique_modules,
            "entries": all_entries,
        },
        "gaps": gaps,
        "detailGap": detail_gap,
        "freshness": freshness,
        "redaction": redaction,
        "verdict": verdict,
        "canReplaceSv05": can_replace,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "claimsLiveUiVerified": False,
            "pendingJointChecks": [
                "现场界面展开实例与入口跳转待联调",
                "真实目标逐实例读回与授权批次绑定待获准联调卡复验",
            ],
        },
    }
    body["projectionDigest"] = digest_of(body)
    return body


def entry_for_instance(projection: dict, instance_id: str):
    """从实例返回其入口；不从展示名或推断值返回入口。"""
    if not isinstance(projection, dict) or not isinstance(instance_id, str):
        return None
    for workload in projection.get("workloads") or []:
        for inst in workload.get("instances") or []:
            if inst.get("instanceId") == instance_id:
                return copy.deepcopy(inst.get("entry"))
    return None


def project_rebuild(before_observation, after_observation, *, expected_image=None,
                    context=None, now: str | None = None) -> dict:
    """比较重建前后两次观测，只按稳定标识关联；同名不同 UID 不合并。"""
    evaluated_now = now or DEFAULT_NOW
    before = project_instances(before_observation, expected_image=expected_image,
                               context=context, now=evaluated_now)
    after = project_instances(after_observation, expected_image=expected_image,
                              context=context, now=evaluated_now)
    comparable = (before["state"] == "ok" and after["state"] == "ok"
                  and before["detailStatus"] == "complete"
                  and after["detailStatus"] == "complete")
    added, removed, retained, same_name = [], [], [], []
    if comparable:
        before_items = [i for w in before["workloads"] for i in w["instances"]]
        after_items = [i for w in after["workloads"] for i in w["instances"]]
        before_map = {(i["workloadId"], i["instanceId"]): i for i in before_items}
        after_map = {(i["workloadId"], i["instanceId"]): i for i in after_items}
        before_keys, after_keys = set(before_map), set(after_map)
        retained_raw = sorted({k[1] for k in before_keys & after_keys})
        removed_keys = sorted(before_keys - after_keys)
        added_keys = sorted(after_keys - before_keys)
        retained = retained_raw
        removed = [k[1] for k in removed_keys]
        added = [k[1] for k in added_keys]
        for left_key in removed_keys:
            left = before_map[left_key]
            if not left.get("displayName"):
                continue
            for right_key in added_keys:
                right = after_map[right_key]
                if right["workloadId"] != left["workloadId"]:
                    continue
                if right.get("displayName") != left.get("displayName"):
                    continue
                same_name.append({
                    "workloadId": left["workloadId"],
                    "displayName": left["displayName"],
                    "beforeInstanceId": left["instanceId"],
                    "afterInstanceId": right["instanceId"],
                    "beforeObservedAt": left.get("observedAt"),
                    "afterObservedAt": right.get("observedAt"),
                    "merged": False,
                    "reason": "SAME_NAME_DIFFERENT_STABLE_ID",
                })
    comparison = {
        "comparable": comparable,
        "status": "compared" if comparable else (
            "detail_gap" if before["detailStatus"] != "complete"
            or after["detailStatus"] != "complete" else "not_comparable"),
        "addedInstanceIds": added,
        "removedInstanceIds": removed,
        "retainedInstanceIds": retained,
        "addedRefs": [f"{k[0]}:{k[1]}" for k in added_keys] if comparable else [],
        "removedRefs": [f"{k[0]}:{k[1]}" for k in removed_keys] if comparable else [],
        "sameNameRebuilt": same_name,
        "mergedByDisplayName": False,
        "countOnlyCanReplaceSv05": bool(
            after["detailStatus"] == "complete" and after.get("canReplaceSv05") is True),
        "reason": "STABLE_ID_COMPARISON" if comparable else "INSTANCE_DETAILS_INCOMPLETE",
    }
    body = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "InstanceRebuildComparison",
        "task": TASK,
        "before": before,
        "after": after,
        "comparison": comparison,
        "boundaries": {
            "testedBoundary": "local-contract-fixture",
            "claimsLiveUiVerified": False,
            "pendingJointChecks": [
                "现场界面重建前后实例展示待联调",
                "真实目标先读回再写入的隔离联调待授权",
            ],
        },
    }
    body["rebuildDigest"] = digest_of(body)
    return body


def project_from_k09_verify(k09_doc, *, context=None, expected_image=None,
                            now: str | None = None) -> dict:
    """将 K09 核验报告适配为观测；只有就绪数量时保留明细缺口。"""
    if k09_doc is None or k09_doc == {}:
        return project_instances(None, context=context, expected_image=expected_image, now=now)
    if not isinstance(k09_doc, dict):
        return project_instances(k09_doc, context=context, expected_image=expected_image, now=now)
    ctx = context if isinstance(context, dict) else {}
    verify = k09_doc.get("verify") if isinstance(k09_doc.get("verify"), dict) else {}
    modules = verify.get("modules") if isinstance(verify.get("modules"), list) else []
    observed_value = verify.get("instances")
    workload = {
        "workloadId": "hh-server",
        "kind": "Deployment",
        "role": "backend",
        "displayName": "hh-server",
        "modules": copy.deepcopy(modules),
        "entries": [],
    }
    if isinstance(observed_value, int) and observed_value >= 0:
        workload["readyReplicas"] = observed_value
        workload["desiredReplicas"] = observed_value
        workload["instanceDetailsAvailable"] = False
    elif isinstance(observed_value, list):
        workload["instances"] = copy.deepcopy(observed_value)
        workload["readyReplicas"] = len(observed_value)
        workload["desiredReplicas"] = len(observed_value)
    else:
        workload["instanceDetailsAvailable"] = False
        workload["readyReplicas"] = 0
        workload["desiredReplicas"] = 0
    target = k09_doc.get("target") if isinstance(k09_doc.get("target"), dict) else {}
    observation = {
        "schemaVersion": k09_doc.get("schemaVersion", SCHEMA_VERSION),
        "workspaceId": ctx.get("workspace_id"),
        "appId": ctx.get("app"),
        "env": ctx.get("env"),
        "target": {
            "clusterUid": k09_doc.get("uid", ctx.get("cluster_uid")),
            "namespace": target.get("namespace", ctx.get("namespace")),
        },
        "observedAt": k09_doc.get("observedAt"),
        "expiresAt": k09_doc.get("expiresAt"),
        "workloads": [workload],
    }
    result = project_instances(observation, expected_image=expected_image,
                               context=ctx, now=now)
    if result.get("state") == "detail_gap":
        result["adapter"] = {"sourceKind": "K09Verify", "detailNote": "K09 就绪数不提供逐实例明细"}
        result.pop("projectionDigest", None)
        result["projectionDigest"] = digest_of(result)
    return result
