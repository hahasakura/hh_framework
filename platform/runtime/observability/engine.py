"""D03 观测与故障定位引擎：脱敏、跨实例追踪、指标、告警时间线与发行计划判定。

仅使用 Python 标准库，并复用 D01 既有发行工具（engineering.cli.release）完成锁定计划校验与观测制品重发；
不访问网络，不伪造实测数据，不修改已签发行锁。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[3]
SIGNALS_PATH = "platform/runtime/observability/signals.json"
DEFAULT_RUNBOOK = "docs/runbooks/observability.md"

SENSITIVE_FIELDS = {
    "authorization", "cookie", "set-cookie", "password", "passwd", "secret",
    "token", "access_token", "refresh_token", "id_token", "client_secret",
    "phone", "mobile", "telephone", "request_body", "body", "payload", "content",
}
PHONE_FIELDS = {"phone", "mobile", "telephone"}
BODY_FIELDS = {"request_body", "body", "payload", "content"}
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
BEARER_RE = re.compile(r"(?i)Bearer\s+[A-Za-z0-9._~+/=-]+")
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


class ObservabilityError(ValueError):
    """观测能力拒绝错误，携带稳定错误码与非零退出码。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


def _now_dt(now: datetime | str | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(now.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise ObservabilityError("TIME_INVALID", f"时间格式无效: {now}") from exc


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load_signals(path: Path | str | None = None) -> dict:
    target = Path(path) if path else ROOT / SIGNALS_PATH
    if not target.is_file():
        raise ObservabilityError("SIGNALS_MISSING", f"观测信令契约缺失: {target}")
    try:
        signals = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ObservabilityError("SIGNALS_INVALID", f"观测信令契约解析失败: {exc}") from exc
    validate_signals(signals)
    return signals


def validate_signals(signals: dict) -> None:
    required = (
        "schemaVersion", "kind", "task", "ruleVersion", "observabilityArtifact",
        "owner", "reviewer", "runbook", "planBinding", "logEnvelope", "redaction",
        "metrics", "alerts", "collection", "diagnosis", "releaseGuard",
    )
    for key in required:
        if key not in signals:
            raise ObservabilityError("SIGNALS_INVALID", f"观测信令契约缺少字段 {key}")
    if signals["schemaVersion"] != "1.0" or signals["kind"] != "HHObservabilitySignals" or signals["task"] != "D03":
        raise ObservabilityError("SIGNALS_INVALID", "观测信令契约标识无效")
    units = {source.get("unit") for source in signals["logEnvelope"].get("sources", [])}
    if not {"entry", "service", "file", "migration"} <= units:
        raise ObservabilityError("SIGNALS_INVALID", "结构化日志必须覆盖入口、服务、文件、迁移四个单元")
    envelope_required = set(signals["logEnvelope"].get("requiredFields", []))
    for field in ("timestamp", "request_id", "trace_id", "app", "module", "unit", "version", "operation", "result", "reason"):
        if field not in envelope_required:
            raise ObservabilityError("SIGNALS_INVALID", f"日志信封缺少必填字段 {field}")
    deny_fields = set(signals["redaction"].get("denyFields", []))
    for field in ("authorization", "token", "phone", "request_body"):
        if field not in deny_fields:
            raise ObservabilityError("SIGNALS_INVALID", f"脱敏规则未禁止字段 {field}")
    metrics = signals["metrics"]
    allowed_labels = set(metrics["conventions"].get("allowedLabelKeys", []))
    forbidden_labels = set(metrics["conventions"].get("forbiddenLabelKeys", []))
    if allowed_labels & forbidden_labels:
        raise ObservabilityError("SIGNALS_INVALID", "指标允许标签与禁止标签冲突")
    for bad in ("request_id", "trace_id", "user", "user_id", "tenant", "tenant_id"):
        if bad not in forbidden_labels:
            raise ObservabilityError("SIGNALS_INVALID", f"指标未禁止高基数标签 {bad}")
    metric_names = set()
    for defn in metrics.get("definitions", []):
        metric_names.add(defn.get("name"))
        labels = set(defn.get("labels", []))
        if labels - allowed_labels or labels & forbidden_labels:
            raise ObservabilityError("SIGNALS_INVALID", f"指标 {defn.get('name')} 标签不合规")
    views = metrics.get("views", [])
    if {v.get("id") for v in views} != {"latency", "errors", "readiness", "versions"}:
        raise ObservabilityError("SIGNALS_INVALID", "必须提供延迟、错误、就绪、版本四类视图")
    for view in views:
        if view.get("metric") not in metric_names:
            raise ObservabilityError("SIGNALS_INVALID", f"视图 {view.get('id')} 引用了未定义指标")
        labels = set(view.get("labels", []))
        if labels - allowed_labels or labels & forbidden_labels:
            raise ObservabilityError("SIGNALS_INVALID", f"视图 {view.get('id')} 标签不合规")
    alerts = {a.get("id"): a for a in signals.get("alerts", [])}
    if "hh.downstream.unavailable" not in alerts:
        raise ObservabilityError("SIGNALS_INVALID", "缺少下游不可用告警定义")
    for alert in alerts.values():
        if not str(alert.get("runbook", "")).strip():
            raise ObservabilityError("SIGNALS_INVALID", f"告警 {alert.get('id')} 缺少排障手册")
    collection = signals["collection"]
    for kind in ("readiness", "business_probe", "error_rate", "latency_p95_ms"):
        if kind not in collection.get("requiredMeasurements", []):
            raise ObservabilityError("SIGNALS_INVALID", f"采集计划缺少必采项 {kind}")
    if collection.get("verdicts", {}).get("unknownCannotPass") is not True:
        raise ObservabilityError("SIGNALS_INVALID", "无有效数据不得判为通过")
    guard = signals["releaseGuard"]
    if "independent_release_signer" not in guard.get("allowedSignerRoles", []):
        raise ObservabilityError("SIGNALS_INVALID", "发行守卫缺少独立签署方角色")
    if guard.get("independentSignerRequired") is not True or guard.get("denyUnauthorized") is not True:
        raise ObservabilityError("SIGNALS_INVALID", "发行守卫必须要求独立签署并拒绝无权限")


def _mask_phone(value: str) -> str:
    if PHONE_RE.search(value):
        return PHONE_RE.sub(r"\1****\2", value)
    digits = re.sub(r"\D", "", value)
    if len(digits) >= 11:
        return "[" + "*" * max(4, len(digits) - 4) + digits[-4:] + "]"
    return "[REDACTED]"


def _redact_text(text: str) -> str:
    text = BEARER_RE.sub("Bearer [REDACTED]", text)
    text = JWT_RE.sub("[REDACTED]", text)
    text = PHONE_RE.sub(r"\1****\2", text)
    return text


def sanitize_record(record: Any) -> Any:
    """递归脱敏：令牌、完整电话与请求正文不得出现在输出中。"""
    if isinstance(record, dict):
        cleaned: dict[str, Any] = {}
        for key, value in record.items():
            low = str(key).lower()
            if low in PHONE_FIELDS:
                cleaned[key] = _mask_phone(value) if isinstance(value, str) else "[REDACTED]"
            elif low in BODY_FIELDS:
                cleaned[key] = "[REDACTED]"
            elif low in SENSITIVE_FIELDS:
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = sanitize_record(value)
        return cleaned
    if isinstance(record, list):
        return [sanitize_record(item) for item in record]
    if isinstance(record, tuple):
        return [sanitize_record(item) for item in record]
    if isinstance(record, str):
        return _redact_text(record)
    return record


def find_sensitive_leaks(value: Any, extra_secrets: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """检测输出中是否残留令牌、完整手机号或调用方指定的假凭据。"""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True) if not isinstance(value, str) else value
    hits: list[str] = []
    if BEARER_RE.search(text) and "Bearer [REDACTED]" not in BEARER_RE.sub("Bearer [REDACTED]", text):
        # 所有 Bearer 都已替换后不应再出现 Bearer 原文
        for match in BEARER_RE.finditer(text):
            if match.group(0) != "Bearer [REDACTED]":
                hits.append("bearer-token")
                break
    if JWT_RE.search(text):
        hits.append("jwt")
    if PHONE_RE.search(text):
        hits.append("full-phone")
    for secret in extra_secrets or ():
        if secret and secret in text:
            hits.append(f"secret:{secret[:8]}")
    return sorted(set(hits))


def structured_log_line(event: dict, signals: dict | None = None) -> str:
    """输出单行结构化 JSON 日志，强制信封必填字段与脱敏。"""
    signals = signals or load_signals()
    required = signals["logEnvelope"]["requiredFields"]
    missing = [field for field in required if field not in event or event.get(field) in (None, "")]
    if missing:
        raise ObservabilityError("LOG_ENVELOPE_INVALID", f"日志缺少必填字段: {missing}")
    cleaned = sanitize_record(event)
    return json.dumps(cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def async_handoff(context: dict, work: Callable[[dict], Any]) -> Callable[[], Any]:
    """异步交接包装：延续 request_id/trace_id，不依赖线程局部状态的隐式丢弃。"""
    carried = {key: context.get(key) for key in ("request_id", "trace_id") if context.get(key) is not None}
    if "request_id" not in carried or "trace_id" not in carried:
        raise ObservabilityError("CONTEXT_INVALID", "异步交接必须携带 request_id 与 trace_id")

    def runner() -> Any:
        return work(dict(carried))

    return runner


def correlate_request(events: list[dict], request_id: str, service_version: str | None = None,
                      signals: dict | None = None) -> dict:
    """按 request_id 与服务版本跨实例定位失败应用、版本和原因。"""
    signals = signals or load_signals()
    cleaned = [sanitize_record(item) for item in events]
    matched = [
        item for item in cleaned
        if item.get("request_id") == request_id
        and (service_version is None or item.get("version") == service_version)
    ]
    matched.sort(key=lambda item: (str(item.get("timestamp", "")), str(item.get("event_id", ""))))
    failure_states = {"error", "failed", "failure", "timeout", "unavailable"}
    failed = [item for item in matched if str(item.get("result", "")).lower() in failure_states]
    last_failed = failed[-1] if failed else None
    if not matched:
        diagnosis = {
            "found": False,
            "application": None,
            "version": service_version,
            "reason": "REQUEST_NOT_FOUND",
            "failed_event": None,
            "path": [],
        }
    elif last_failed is not None:
        path = [f"{item.get('unit')}:{item.get('operation')}" for item in matched]
        diagnosis = {
            "found": True,
            "application": last_failed.get("app"),
            "version": last_failed.get("version", service_version),
            "reason": last_failed.get("reason") or "UNKNOWN_FAILURE",
            "failed_event": last_failed,
            "path": path,
            "file_ref": last_failed.get("file_ref"),
            "migration_ref": last_failed.get("migration_ref"),
        }
    else:
        diagnosis = {
            "found": True,
            "application": matched[-1].get("app"),
            "version": matched[-1].get("version", service_version),
            "reason": matched[-1].get("reason") or "OK",
            "failed_event": None,
            "path": [f"{item.get('unit')}:{item.get('operation')}" for item in matched],
        }
    result = {
        "schemaVersion": "1.0",
        "request_id": request_id,
        "service_version": service_version,
        "matchCount": len(matched),
        "instances": sorted({str(item.get("instance")) for item in matched if item.get("instance")}),
        "units": sorted({str(item.get("unit")) for item in matched if item.get("unit")}),
        "versions": sorted({str(item.get("version")) for item in matched if item.get("version")}),
        "events": matched,
        "diagnosis": diagnosis,
        "sanitized": True,
    }
    return sanitize_record(result)


def validate_metric_labels(signals: dict, labels: dict) -> None:
    convention = signals["metrics"]["conventions"]
    allowed = set(convention["allowedLabelKeys"])
    forbidden = set(convention["forbiddenLabelKeys"])
    for key in labels:
        if key in forbidden:
            raise ObservabilityError("HIGH_CARDINALITY_LABEL", f"禁止将高基数键用作指标标签: {key}")
        if key not in allowed:
            raise ObservabilityError("METRIC_LABEL_NOT_ALLOWED", f"指标标签未在批准清单中: {key}")


def record_metric(signals: dict, name: str, value: float | int, labels: dict) -> dict:
    definition = next((d for d in signals["metrics"]["definitions"] if d["name"] == name), None)
    if definition is None:
        raise ObservabilityError("UNKNOWN_METRIC", f"未登记指标: {name}")
    validate_metric_labels(signals, labels)
    extra = set(labels) - set(definition["labels"])
    if extra:
        raise ObservabilityError("METRIC_LABEL_NOT_ALLOWED", f"指标 {name} 不允许标签: {sorted(extra)}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ObservabilityError("METRIC_VALUE_INVALID", f"指标 {name} 值无效")
    return {"name": name, "value": value, "labels": {key: labels[key] for key in sorted(labels)}}


def metrics_from_events(signals: dict, events: list[dict]) -> dict:
    """从结构化事件派生低基数指标样本与四类视图。"""
    samples: list[dict] = []
    for raw in events:
        event = sanitize_record(raw)
        version = str(event.get("version") or "unknown")
        module = str(event.get("module") or "unknown")
        result = str(event.get("result") or "unknown")
        operation = str(event.get("operation") or "unknown")
        reason = str(event.get("reason") or "none")
        labels = {"module": module, "operation": operation, "result": result, "version": version}
        duration = event.get("duration_ms")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
            samples.append(record_metric(signals, "hh.requests", float(duration), labels))
        if result in {"error", "failed", "failure", "timeout", "unavailable"}:
            samples.append(record_metric(signals, "hh.errors", 1, {"module": module, "reason": reason, "version": version}))
        if event.get("unit") == "service" and event.get("operation") == "readiness.probe":
            samples.append(record_metric(signals, "hh.readiness", 1 if result == "success" else 0,
                                         {"module": module, "readiness": "ready" if result == "success" else "not_ready", "version": version}))
        samples.append(record_metric(signals, "hh.version_info", 1, {"version": version, "module": module}))
    return {"schemaVersion": "1.0", "samples": samples, "views": build_views(signals, samples)}


def build_views(signals: dict, samples: list[dict]) -> dict:
    for sample in samples:
        validate_metric_labels(signals, sample.get("labels", {}))
    latencies = [s for s in samples if s["name"] == "hh.requests"]
    errors = [s for s in samples if s["name"] == "hh.errors"]
    readiness = [s for s in samples if s["name"] == "hh.readiness"]
    versions = [s for s in samples if s["name"] == "hh.version_info"]
    latency_view = []
    grouped: dict[tuple, list[float]] = {}
    for sample in latencies:
        key = (sample["labels"].get("module"), sample["labels"].get("operation"), sample["labels"].get("version"))
        grouped.setdefault(key, []).append(float(sample["value"]))
    for key, values in sorted(grouped.items(), key=lambda pair: str(pair[0])):
        ordered = sorted(values)
        idx = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
        latency_view.append({"module": key[0], "operation": key[1], "version": key[2], "count": len(ordered), "p95_ms": ordered[idx], "max_ms": ordered[-1]})
    return {
        "latency": {"metric": "hh.requests", "unit": "ms", "series": latency_view},
        "errors": {"metric": "hh.errors", "unit": "count", "series": [{"labels": s["labels"], "value": s["value"]} for s in errors]},
        "readiness": {"metric": "hh.readiness", "unit": "count", "series": [{"labels": s["labels"], "value": s["value"]} for s in readiness]},
        "versions": {"metric": "hh.version_info", "unit": "count", "versions": sorted({s["labels"].get("version") for s in versions})},
    }


def build_alert_timeline(signals: dict, alert_events: list[dict]) -> dict:
    """构建脱敏告警时间线，并在恢复事件产生恢复通知。"""
    alert_defs = {item["id"]: item for item in signals.get("alerts", [])}
    cleaned_events = sorted(
        [sanitize_record(item) for item in alert_events],
        key=lambda item: str(item.get("timestamp", "")),
    )
    timeline: list[dict] = []
    open_alerts: dict[str, dict] = {}
    recovery_notifications: list[dict] = []
    for event in cleaned_events:
        alert_id = event.get("alert_id")
        if alert_id not in alert_defs:
            raise ObservabilityError("UNKNOWN_ALERT", f"未登记告警: {alert_id}")
        state = event.get("state")
        if state not in {"firing", "resolved"}:
            raise ObservabilityError("ALERT_STATE_INVALID", f"告警状态无效: {state}")
        definition = alert_defs[alert_id]
        entry = {
            "timestamp": event.get("timestamp"),
            "alert_id": alert_id,
            "name": definition.get("name"),
            "severity": definition.get("severity"),
            "state": state,
            "summary": definition.get("summary"),
            "request_id": event.get("request_id"),
            "app": event.get("app"),
            "version": event.get("version"),
            "reason": event.get("reason"),
            "collector": event.get("collector"),
            "windowEnd": event.get("windowEnd"),
        }
        if state == "firing":
            open_alerts[alert_id] = entry
            entry["recoveryNotified"] = False
            timeline.append(entry)
        else:
            started = open_alerts.pop(alert_id, None)
            duration = None
            if started and started.get("timestamp") and entry.get("timestamp"):
                try:
                    duration = int((_now_dt(entry["timestamp"]) - _now_dt(started["timestamp"])).total_seconds())
                except ObservabilityError:
                    duration = None
            entry["recovery"] = True
            entry["recoveryNotified"] = True
            entry["durationSeconds"] = duration
            timeline.append(entry)
            recovery_notifications.append({
                "alert_id": alert_id,
                "name": definition.get("name"),
                "summary": f"{definition.get('summary')}已恢复",
                "startedAt": started.get("timestamp") if started else None,
                "recoveredAt": entry.get("timestamp"),
                "durationSeconds": duration,
                "request_id": entry.get("request_id"),
                "app": entry.get("app"),
                "version": entry.get("version"),
                "reason": entry.get("reason"),
            })
    result = {
        "schemaVersion": "1.0",
        "timeline": timeline,
        "openAlerts": sorted(open_alerts),
        "closedAlerts": sorted({n["alert_id"] for n in recovery_notifications}),
        "recoveryNotifications": recovery_notifications,
        "sanitized": True,
    }
    return sanitize_record(result)


def load_locked_plan(root: Path | str | None = None, trust_anchor_path: Path | str | None = None,
                     now: datetime | str | None = None) -> dict:
    """加载并验签 D01 锁定的发行计划；不修改计划，不做 D01 源码快照比对。"""
    root = Path(root).resolve() if root else ROOT
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from engineering.cli.release import lock as release_lock

    lock_path = root / "build/distribution/release-lock.json"
    anchor_path = Path(trust_anchor_path) if trust_anchor_path else root / "build/distribution/trust-anchor.json"
    if not lock_path.is_file():
        raise ObservabilityError("LOCK_MISSING", f"发行锁缺失: {lock_path}")
    raw = lock_path.read_bytes()
    try:
        lock = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ObservabilityError("LOCK_INVALID", f"发行锁解析失败: {exc}") from exc
    anchor = release_lock.load_trust_anchor(Path(anchor_path))
    signature_info = release_lock.verify_signature(lock, anchor, now=now)
    plan = lock["validationPlan"]
    errors = release_lock.validate_plan_fields(plan)
    if errors:
        raise ObservabilityError("PLAN_INVALID", "; ".join(errors))
    return {
        "lock": lock,
        "lockPath": str(lock_path),
        "lockFileDigest": _sha256_bytes(raw),
        "lockDigest": release_lock.lock_digest(lock),
        "batchId": lock["batchId"],
        "plan": plan,
        "image": lock["image"],
        "target": lock["target"],
        "signature": signature_info,
        "trustAnchorPath": str(anchor_path),
    }


def _evaluate_plan_artifacts(context: dict, observations: dict) -> tuple[list[dict], list[dict]]:
    lock = context["lock"]
    plan = context["plan"]
    fails: list[dict] = []
    unknowns: list[dict] = []
    expected = {item["name"]: item["digest"] for item in plan["artifacts"]}
    actual = observations.get("artifactDigests")
    if actual is None:
        unknowns.append({"code": "MISSING_EVIDENCE", "detail": "缺少制品摘要证据"})
    elif not isinstance(actual, dict):
        fails.append({"code": "ARTIFACT_MISMATCH", "detail": "制品摘要证据格式无效"})
    else:
        for name, digest in expected.items():
            if name not in actual:
                unknowns.append({"code": "MISSING_EVIDENCE", "detail": f"缺少制品摘要 {name}"})
            elif actual[name] != digest:
                fails.append({"code": "ARTIFACT_MISMATCH", "detail": f"制品摘要失配: {name}"})
        if set(actual) - set(expected):
            fails.append({"code": "ARTIFACT_MISMATCH", "detail": "出现未登记制品摘要"})
    return fails, unknowns


def evaluate_collection(context: dict, observations: dict, signals: dict | None = None,
                        now: datetime | str | None = None) -> dict:
    """按锁定计划采集判定：PASS / FAIL / UNKNOWN，FAIL 优先，UNKNOWN 不得放行。"""
    signals = signals or load_signals()
    plan = context["plan"]
    lock = context["lock"]
    target = context["target"]
    now_dt = _now_dt(now)
    fails: list[dict] = []
    unknowns: list[dict] = []

    def fail(code: str, detail: str) -> None:
        fails.append({"code": code, "detail": detail})

    def unknown(code: str, detail: str) -> None:
        unknowns.append({"code": code, "detail": detail})

    if not isinstance(observations, dict):
        raise ObservabilityError("OBSERVATION_INVALID", "观测输入必须是对象")
    required_fields = signals["collection"].get("requiredFields", [])
    missing_fields = [f for f in required_fields if f not in observations]
    if missing_fields:
        unknown("OBSERVATION_INVALID", f"观测输入缺少字段: {missing_fields}")

    # 1. 来源、计划、目标、版本与制品摘要绑定：错源/错版本/失配摘要均为 FAIL
    source = observations.get("source") if isinstance(observations.get("source"), dict) else {}
    if source.get("id") != signals["collection"]["expectedSourceId"]:
        fail("WRONG_SOURCE", "采集来源未按锁定计划登记")
    if source.get("environment") != target.get("environment"):
        fail("WRONG_SOURCE", "采集来源环境与锁定目标不一致")
    if observations.get("planId") != plan.get("planId"):
        fail("PLAN_MISMATCH", "观测输入计划编号与锁定计划不一致")
    if observations.get("ruleDigest") != plan.get("ruleDigest"):
        fail("RULE_MISMATCH", "观测输入规则摘要与锁定计划不一致")
    if observations.get("targetFingerprint") != plan.get("environment", {}).get("targetFingerprint"):
        fail("TARGET_MISMATCH", "观测输入目标指纹与锁定计划不一致")
    locked_version = lock.get("image", {}).get("tag")
    if observations.get("targetVersion") != locked_version:
        fail("WRONG_VERSION", "观测目标版本与锁定镜像版本不一致")
    artifact_fails, artifact_unknowns = _evaluate_plan_artifacts(context, observations)
    fails.extend(artifact_fails)
    unknowns.extend(artifact_unknowns)

    # 2. 采集连接、窗口、样本数与新鲜度
    collector = observations.get("collector") if isinstance(observations.get("collector"), dict) else {}
    if collector.get("connected") is not True:
        unknown("COLLECTION_DISCONNECTED", "采集器未连接")
    if not isinstance(collector.get("missingIntervals"), int) or collector.get("missingIntervals") > 0:
        unknown("COLLECTION_DISCONNECTED", "存在采集中断区间")
    window = observations.get("window") if isinstance(observations.get("window"), dict) else {}
    window_start = window_end = None
    try:
        window_start = _now_dt(window.get("start"))
        window_end = _now_dt(window.get("end"))
    except ObservabilityError:
        unknown("INVALID_WINDOW", "观测窗口时间无效")
    freshness = plan["observation"]["dataFreshnessSeconds"]
    sampling = plan["observation"]["samplingIntervalSeconds"]
    min_samples = plan["observation"]["minimumSamples"]
    window_seconds = plan["observation"]["windowSeconds"]
    if window_start is not None and window_end is not None:
        duration = (window_end - window_start).total_seconds()
        if duration <= 0:
            unknown("EMPTY_WINDOW", "观测窗口为空")
        elif duration < window_seconds:
            unknown("WINDOW_TOO_SHORT", "观测窗口短于计划要求")
        if window_end > now_dt:
            unknown("INVALID_WINDOW", "观测窗口尚未结束")
        elif (now_dt - window_end).total_seconds() > freshness:
            unknown("STALE_EVIDENCE", "观测窗口已超过数据新鲜度")
    heartbeat_raw = collector.get("lastHeartbeatAt")
    if isinstance(heartbeat_raw, str) and heartbeat_raw:
        try:
            heartbeat = _now_dt(heartbeat_raw)
            if (now_dt - heartbeat).total_seconds() > sampling * 2:
                unknown("COLLECTION_DISCONNECTED", "采集心跳超过采样间隔")
        except ObservabilityError:
            unknown("COLLECTION_DISCONNECTED", "采集心跳时间无效")
    else:
        unknown("COLLECTION_DISCONNECTED", "缺少采集心跳")

    raw_samples = observations.get("samples")
    valid_samples: list[dict] = []
    measurements: dict[str, Any] = {
        "readiness": None, "business_probe_success_rate": None,
        "error_rate_max": None, "latency_p95_ms_max": None, "sample_count": 0,
    }
    last_sample_at = None
    firing_alerts: list[dict] = []
    resolved_alerts: list[dict] = []
    threshold_value = None
    if not isinstance(raw_samples, list):
        unknown("INVALID_SAMPLE", "样本列表格式无效")
    else:
        seen_kinds: dict[str, list[float]] = {}
        last_sample_dt: datetime | None = None
        for sample in raw_samples:
            if not isinstance(sample, dict) or "kind" not in sample or "value" not in sample or "timestamp" not in sample:
                unknown("INVALID_SAMPLE", "存在缺少时间、类别或值的样本")
                continue
            try:
                sample_dt = _now_dt(sample["timestamp"])
            except ObservabilityError:
                unknown("INVALID_SAMPLE", "样本时间无效")
                continue
            value = sample["value"]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                unknown("INVALID_SAMPLE", "样本值不是数值")
                continue
            if window_start is not None and window_end is not None and not (window_start <= sample_dt <= window_end):
                unknown("SAMPLE_OUTSIDE_WINDOW", "样本时间越过观测窗口")
                continue
            valid_samples.append(sample)
            seen_kinds.setdefault(str(sample["kind"]), []).append(float(value))
            if last_sample_dt is None or sample_dt > last_sample_dt:
                last_sample_dt = sample_dt
        if not raw_samples:
            unknown("ZERO_TRAFFIC", "零流量，无有效样本")
        elif len(valid_samples) < min_samples:
            unknown("INSUFFICIENT_SAMPLES", f"有效样本不足: {len(valid_samples)} < {min_samples}")
        if last_sample_dt is None:
            unknown("EMPTY_WINDOW", "没有窗口内有效样本")
        elif (now_dt - last_sample_dt).total_seconds() > freshness:
            unknown("STALE_EVIDENCE", "最后有效样本超过数据新鲜度")
        required_measurements = signals["collection"]["requiredMeasurements"]
        for kind in required_measurements:
            if not seen_kinds.get(kind):
                unknown("MISSING_MEASUREMENT", f"缺少必采项: {kind}")
        # 3. 阈值、就绪、错误率、延迟与阻断告警
        readiness_values = seen_kinds.get("readiness", [])
        if readiness_values and any(v < 1.0 for v in readiness_values):
            fail("READINESS_FAILED", "就绪探针存在未就绪样本")
        probe_values = seen_kinds.get("business_probe", [])
        success_rate = None
        threshold_value = None
        if probe_values:
            if any(v not in (0.0, 1.0) for v in probe_values):
                unknown("INVALID_SAMPLE", "业务探测样本值必须为 0 或 1")
            else:
                success_rate = sum(1 for v in probe_values if v >= 1.0) / len(probe_values)
                metric = next((m for m in plan["metrics"] if m.get("name") == "login_success_rate"), None)
                if metric is not None:
                    threshold = metric["threshold"]
                    threshold_value = float(threshold["value"])
                    operator = threshold["operator"]
                    passed = {
                        ">=": success_rate >= threshold_value,
                        "<=": success_rate <= threshold_value,
                        ">": success_rate > threshold_value,
                        "<": success_rate < threshold_value,
                        "==": success_rate == threshold_value,
                    }.get(operator, False)
                    if not passed:
                        fail("THRESHOLD_BREACH", f"业务探测成功率 {success_rate:.6f} 未满足计划阈值 {operator}{threshold_value}")
        error_values = seen_kinds.get("error_rate", [])
        if error_values and any(v < 0 or v > 1 for v in error_values):
            unknown("INVALID_SAMPLE", "错误率样本越界")
        latency_values = seen_kinds.get("latency_p95_ms", [])
        if latency_values and any(v < 0 for v in latency_values):
            unknown("INVALID_SAMPLE", "延迟样本为负")
        blocking = bool(plan.get("alertSource", {}).get("blocking"))
        alerts = observations.get("alerts")
        firing_alerts: list[dict] = []
        resolved_alerts: list[dict] = []
        if alerts is None:
            alerts = []
        if not isinstance(alerts, list):
            unknown("INVALID_ALERT", "告警证据格式无效")
        else:
            known_alerts = {a["id"] for a in signals.get("alerts", [])}
            for alert in alerts:
                if not isinstance(alert, dict) or alert.get("id") not in known_alerts:
                    unknown("INVALID_ALERT", "包含未登记或格式无效告警")
                    continue
                if alert.get("state") == "firing":
                    firing_alerts.append(alert)
                    if blocking:
                        fail("ALERT_FIRING", f"阻断告警触发: {alert.get('id')}")
                elif alert.get("state") == "resolved":
                    resolved_alerts.append(alert)
                else:
                    unknown("INVALID_ALERT", "告警状态无效")
        measurements = {
            "readiness": min(readiness_values) if readiness_values else None,
            "business_probe_success_rate": success_rate,
            "error_rate_max": max(error_values) if error_values else None,
            "latency_p95_ms_max": max(latency_values) if latency_values else None,
            "sample_count": len(valid_samples),
        }
        last_sample_at = last_sample_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if last_sample_dt else None

    if fails:
        verdict = "FAIL"
    elif unknowns:
        verdict = "UNKNOWN"
    else:
        verdict = "PASS"
    reasons = fails + unknowns
    result = {
        "schemaVersion": "1.0",
        "task": "D03",
        "verdict": verdict,
        "reasons": reasons,
        "failReasons": fails,
        "unknownReasons": unknowns,
        "plan": {
            "lockBatchId": context["batchId"],
            "lockDigest": context["lockDigest"],
            "lockFileDigest": context["lockFileDigest"],
            "planId": plan["planId"],
            "ruleDigest": plan["ruleDigest"],
            "targetFingerprint": plan["environment"]["targetFingerprint"],
            "targetVersion": locked_version,
            "artifacts": {item["name"]: item["digest"] for item in plan["artifacts"]},
            "threshold": threshold_value,
        },
        "evidence": {
            "observedAt": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "window": {"start": window.get("start"), "end": window.get("end")},
            "minimumSamples": min_samples,
            "sampleCount": len(valid_samples),
            "freshnessSeconds": freshness,
            "lastSampleAt": last_sample_at,
            "sourceId": source.get("id"),
        },
        "measurements": measurements,
        "alertSummary": {
            "firing": sorted(str(a.get("id")) for a in firing_alerts),
            "resolved": sorted(str(a.get("id")) for a in resolved_alerts),
            "blocking": blocking,
        },
        "owner": plan.get("owner"),
        "troubleshootingRunbook": signals.get("runbook"),
        "report": {
            "owner": plan.get("owner"),
            "runbook": plan.get("runbook"),
            "troubleshootingRunbook": signals.get("runbook"),
            "recoveryPath": plan.get("recoveryPath"),
            "compatibility": plan.get("compatibility"),
        },
    }
    result = sanitize_record(result)
    result["resultDigest"] = _sha256_bytes(_canonical_bytes(result))
    return result


def _load_d01_tool():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engineering.cli.release import lock as release_lock
    from engineering.cli.release import package as release_package
    return release_lock, release_package


def authorize_signer(signals: dict, *, signer_identity: str, signer_role: str,
                     submitter_identity: str, submitter_role: str, key_id: str,
                     trust_anchor_path: Path | str) -> dict:
    """发行守卫：只允许独立签署方使用受信任活跃密钥签署。"""
    guard = signals["releaseGuard"]
    if submitter_role not in guard.get("allowedSubmitterRoles", []):
        raise ObservabilityError("SUBMITTER_UNAUTHORIZED", f"提交方角色无权限: {submitter_role}")
    if signer_role not in guard.get("allowedSignerRoles", []):
        raise ObservabilityError("SIGNER_UNAUTHORIZED", f"签署方角色无权限: {signer_role}")
    if guard.get("denySignerEqualsSubmitter") and signer_identity == submitter_identity:
        raise ObservabilityError("SIGNER_NOT_INDEPENDENT", "签署方必须独立于提交方")
    release_lock, _ = _load_d01_tool()
    anchor = release_lock.load_trust_anchor(Path(trust_anchor_path))
    if key_id in set(anchor.get("revokedKeyIds", [])):
        raise ObservabilityError("SIGNER_KEY_UNTRUSTED", f"签署密钥已撤销: {key_id}")
    key = next((k for k in anchor.get("keys", []) if k.get("keyId") == key_id), None)
    if key is None or key.get("status") == "revoked":
        raise ObservabilityError("SIGNER_KEY_UNTRUSTED", f"签署密钥未在信任锚登记或已撤销: {key_id}")
    return {
        "signerIdentity": signer_identity,
        "signerRole": signer_role,
        "submitterIdentity": submitter_identity,
        "submitterRole": submitter_role,
        "keyId": key_id,
        "anchorId": anchor.get("anchorId"),
        "independent": signer_identity != submitter_identity,
    }


def reissue_observation_artifact(
    *, root: Path | str, signals_path: Path | str, changed_bytes: bytes,
    previous_lock_path: Path | str, output_lock_path: Path | str,
    sign_key: dict, signer_identity: str, signer_role: str,
    submitter_identity: str, submitter_role: str, trust_anchor_path: Path | str,
    package_output_dir: Path | str | None = None, signals: dict | None = None,
    now: datetime | str | None = None,
) -> dict:
    """观测制品变化时通过 D01 既有工具重发新批次，并由独立签署方签名。"""
    root = Path(root).resolve()
    signals = signals or load_signals()
    signals_path = Path(signals_path)
    rel_artifact = signals_path.resolve().relative_to(root).as_posix() if signals_path.is_absolute() else signals_path.as_posix()
    output_lock_path = Path(output_lock_path)
    previous_lock_path = Path(previous_lock_path)
    anchor_path = Path(trust_anchor_path)
    before_previous_bytes = previous_lock_path.read_bytes()
    before_previous_digest = _sha256_bytes(before_previous_bytes)
    auth = authorize_signer(
        signals, signer_identity=signer_identity, signer_role=signer_role,
        submitter_identity=submitter_identity, submitter_role=submitter_role,
        key_id=str(sign_key.get("keyId")), trust_anchor_path=anchor_path,
    )
    release_lock, release_package = _load_d01_tool()
    previous_lock = release_lock.load_lock_file(previous_lock_path)
    previous_digest = release_lock.lock_digest(previous_lock)
    previous_artifact_digest = _sha256_bytes(before_previous_bytes)
    result = release_lock.write_batch_lock(
        root, output_lock_path, previous_lock=previous_lock,
        overrides={rel_artifact: changed_bytes}, sign_key=sign_key,
        issued_at=previous_lock.get("issuedAt"), expires_at=previous_lock.get("expiresAt"),
    )
    new_lock = result["lock"]
    anchor = release_lock.load_trust_anchor(anchor_path)
    signature_info = release_lock.verify_signature(new_lock, anchor, now=now)
    after_previous_bytes = previous_lock_path.read_bytes()
    if after_previous_bytes != before_previous_bytes:
        raise ObservabilityError("OLD_LOCK_MODIFIED", "旧发行锁字节发生变化，必须阻断")
    if new_lock.get("parentDigest") != previous_digest:
        raise ObservabilityError("PARENT_DIGEST_MISMATCH", "新批次父摘要与旧锁不一致")
    if new_lock.get("batchId") == previous_lock.get("batchId"):
        raise ObservabilityError("BATCH_NOT_REISSUED", "观测制品变化后未生成独立批次")
    old_server = next((u for u in previous_lock["units"] if u["key"] == "server"), None)
    new_server = next((u for u in new_lock["units"] if u["key"] == "server"), None)
    if old_server is None or new_server is None or old_server["inputsDigest"] == new_server["inputsDigest"]:
        raise ObservabilityError("ARTIFACT_UNCHANGED", "观测制品变化未反映到服务单元摘要")
    package_summary = None
    if package_output_dir is not None:
        package_summary = release_package.create_package(
            root, Path(package_output_dir), lock=new_lock,
            overrides={rel_artifact: changed_bytes}, trust_anchor_path=anchor_path,
            verify_after=True, now=now,
        )
    return {
        "schemaVersion": "1.0",
        "task": "D03",
        "scenario": "EC332-D03-01",
        "exitCode": 0,
        "written": result["written"],
        "idempotent": result["idempotent"],
        "artifactPath": rel_artifact,
        "artifactDigestBefore": _sha256_bytes(previous_lock_path.read_bytes()),
        "changedArtifactDigest": _sha256_bytes(changed_bytes),
        "previousLockFileDigest": before_previous_digest,
        "oldLockUnchanged": True,
        "previousBatchId": previous_lock["batchId"],
        "previousLockDigest": previous_digest,
        "newBatchId": new_lock["batchId"],
        "newLockDigest": result["lockDigest"],
        "parentDigest": new_lock["parentDigest"],
        "oldServerInputsDigest": old_server["inputsDigest"],
        "newServerInputsDigest": new_server["inputsDigest"],
        "signer": auth,
        "signature": signature_info,
        "lockOutput": str(output_lock_path.resolve()),
        "package": package_summary,
        "previousLockFileDigestAfter": _sha256_bytes(after_previous_bytes),
        "previousArtifactDigest": previous_artifact_digest,
    }
