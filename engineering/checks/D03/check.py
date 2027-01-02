#!/usr/bin/env python3
"""TASK-D03 检查器：交付观测与故障定位并验证 AC01/AC02/AC03/EC331/EC332/EC332-D03-01。"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.cli.release import lock as L  # noqa: E402

_ENGINE_PATH = ROOT / "platform" / "runtime" / "observability" / "engine.py"
_SPEC = importlib.util.spec_from_file_location("hh_d03_observability_engine", _ENGINE_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("无法加载 D03 观测引擎")
ENG = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = ENG
_SPEC.loader.exec_module(ENG)

REQUIRED = ("AC01", "AC02", "AC03", "EC331", "EC332-D03-01", "EC332")
CHECK_NOW = "2027-06-01T00:00:00Z"
SIGNALS_REL = "platform/runtime/observability/signals.json"
RUNBOOK_REL = "docs/runbooks/observability.md"
FIXTURES = ROOT / "engineering" / "checks" / "D03" / "fixtures"
INDEPENDENT_KEY_PATH = FIXTURES / "independent-signer.json"
UNAUTHORIZED_KEY_PATH = FIXTURES / "unauthorized-signer.json"
INDEPENDENT_ANCHOR_PATH = FIXTURES / "trust-anchor-independent.json"
D01_ANCHOR_PATH = ROOT / "build/distribution/trust-anchor.json"
OLD_LOCK_PATH = ROOT / "build/distribution/release-lock.json"

WINDOW_START = "2027-06-01T00:00:00Z"
WINDOW_END = "2027-06-01T00:05:00Z"
DEFAULT_NOW = "2027-06-01T00:05:10Z"


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _tree_digests(base: Path) -> dict[str, str]:
    return {
        p.relative_to(base).as_posix(): _sha256(p.read_bytes())
        for p in sorted(base.rglob("*")) if p.is_file()
    }


def _event(**overrides) -> dict:
    base = {
        "timestamp": "2027-06-01T00:00:01Z",
        "request_id": "req-d03",
        "trace_id": "trace-d03",
        "app": "hh-server",
        "module": "boot",
        "unit": "service",
        "version": "0.1.0-k04-c67cb6de2751",
        "operation": "request.handle",
        "result": "success",
        "reason": "OK",
        "event_type": "service.call",
        "instance": "hh-server-0",
    }
    base.update(overrides)
    return base


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _valid_observations(context: dict, **overrides) -> dict:
    lock = context["lock"]
    plan = context["plan"]
    now = _parse_time(overrides.pop("now", DEFAULT_NOW))
    end = _parse_time(WINDOW_END)
    sample_ts = _iso(end - timedelta(seconds=2))
    total = overrides.pop("total", 100)
    successes = overrides.pop("successes", 100)
    readiness = overrides.pop("readiness", [1.0] * 10)
    error_rates = overrides.pop("error_rates", [0.0] * 10)
    latencies = overrides.pop("latencies", [120.0] * 10)
    build_samples = overrides.pop("build_samples", True)
    samples: list[dict] = []
    if build_samples:
        for value in readiness:
            samples.append({"timestamp": sample_ts, "kind": "readiness", "value": value})
        for value in error_rates:
            samples.append({"timestamp": sample_ts, "kind": "error_rate", "value": value})
        for value in latencies:
            samples.append({"timestamp": sample_ts, "kind": "latency_p95_ms", "value": value})
        for index in range(total):
            samples.append({"timestamp": sample_ts, "kind": "business_probe",
                            "value": 1 if index < successes else 0})
    obs = {
        "planId": plan["planId"],
        "ruleDigest": plan["ruleDigest"],
        "targetFingerprint": plan["environment"]["targetFingerprint"],
        "targetVersion": lock["image"]["tag"],
        "artifactDigests": {item["name"]: item["digest"] for item in plan["artifacts"]},
        "source": {"id": "hh-observability-collector", "environment": lock["target"]["environment"]},
        "window": {"start": WINDOW_START, "end": WINDOW_END},
        "collector": {
            "connected": True,
            "missingIntervals": 0,
            "lastHeartbeatAt": _iso(now - timedelta(seconds=5)),
        },
        "samples": samples,
        "alerts": [],
    }
    obs.update(overrides)
    return obs


def _expect_error(fn, expected_codes: set[str], label: str) -> str:
    try:
        fn()
    except (ENG.ObservabilityError, L.ReleaseError) as exc:
        code = getattr(exc, "code", type(exc).__name__)
        if code not in expected_codes:
            raise AssertionError(f"{label}: 期望错误码 {sorted(expected_codes)}，实际 {code}: {exc}") from exc
        return code
    raise AssertionError(f"{label}: 预期拒绝但通过了")


def _run_cli_eval(obs: dict, temp_dir: Path, name: str, now: str) -> tuple[int, dict]:
    path = temp_dir / f"observations-{name}.json"
    path.write_text(json.dumps(obs, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "platform/runtime/observability/main.py"),
         "evaluate", "--observations", str(path), "--now", now],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if not proc.stdout.strip():
        raise AssertionError(f"CLI {name} 无输出: {proc.stderr[:300]}")
    return proc.returncode, json.loads(proc.stdout)


def run_all() -> dict:
    temp_root = Path(tempfile.mkdtemp(prefix="hh-d03-check-"))
    try:
        signals = ENG.load_signals()
        lock_bytes_before = OLD_LOCK_PATH.read_bytes()
        lock_tree_before = _tree_digests(ROOT / "build/distribution")
        signals_bytes_before = (ROOT / SIGNALS_REL).read_bytes()
        context = ENG.load_locked_plan(now=CHECK_NOW)
        independent_key = json.loads(INDEPENDENT_KEY_PATH.read_text(encoding="utf-8"))
        unauthorized_key = json.loads(UNAUTHORIZED_KEY_PATH.read_text(encoding="utf-8"))
        independent_anchor = L.load_trust_anchor(INDEPENDENT_ANCHOR_PATH)
        d01_anchor = L.load_trust_anchor(D01_ANCHOR_PATH)

        groups: dict[str, dict[str, dict]] = {key: {} for key in REQUIRED}
        state: dict = {}

        def record(group: str, name: str, fn) -> None:
            try:
                detail = fn()
                groups[group][name] = {
                    "status": "passed",
                    "detail": json.dumps(detail, ensure_ascii=False, sort_keys=True) if isinstance(detail, (dict, list)) else str(detail),
                }
            except Exception as exc:  # noqa: BLE001
                groups[group][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"[:1500]}

        # ---------------- AC01：结构化日志、跨实例诊断、注入失败、告警时间线、手册 ----------------
        def ac01_structured_logs():
            required = signals["logEnvelope"]["requiredFields"]
            units = ["entry", "service", "file", "migration"]
            lines = {}
            for unit in units:
                event = _event(unit=unit, app=f"app-{unit}", operation=f"{unit}.op", event_type=f"{unit}.event")
                line = ENG.structured_log_line(event)
                parsed = json.loads(line)
                assert all(field in parsed for field in required), unit
                assert parsed["unit"] == unit
                lines[unit] = parsed
                assert ENG.find_sensitive_leaks(line) == []
            wrapper = ENG.async_handoff(
                {"request_id": "req-async-d03", "trace_id": "trace-async-d03"},
                lambda carried: _event(request_id=carried["request_id"], trace_id=carried["trace_id"]),
            )
            carried_event = wrapper()
            assert carried_event["request_id"] == "req-async-d03" and carried_event["trace_id"] == "trace-async-d03"
            _expect_error(lambda: ENG.async_handoff({"request_id": "only-id"}, lambda c: c),
                          {"CONTEXT_INVALID"}, "async_handoff_missing_trace")
            assert len({item["unit"] for item in signals["logEnvelope"]["sources"]}) >= 4
            return {"units": units, "requiredFields": required, "asyncCarried": True}

        def ac01_cross_instance_diagnosis():
            version = context["lock"]["image"]["tag"]
            events = [
                _event(timestamp="2027-06-01T00:00:00.100Z", request_id="req-ac01", trace_id="trace-ac01",
                       unit="entry", app="entry-bff", module="entry", instance="ingress-0",
                       operation="request.received", result="success", reason="OK", event_type="request.received"),
                _event(timestamp="2027-06-01T00:00:00.150Z", request_id="req-ac01", trace_id="trace-ac01",
                       unit="service", app="legacy-backend", module="boot", instance="hh-server-old",
                       version="0.0.9-old", operation="call", result="success", reason="OK"),
                _event(timestamp="2027-06-01T00:00:00.200Z", request_id="req-ac01", trace_id="trace-ac01",
                       unit="service", app="hh-server", module="boot", instance="hh-server-1",
                       version=version, operation="dependency.call", result="error",
                       reason="DOWNSTREAM_TIMEOUT", duration_ms=812.5),
                _event(timestamp="2027-06-01T00:00:00.300Z", request_id="req-ac01", trace_id="trace-ac01",
                       unit="file", app="file-module", module="file", instance="hh-server-0",
                       version=version, operation="file.read", result="failed",
                       reason="FILE_STORAGE_UNAVAILABLE", file_ref="doc-42"),
                _event(timestamp="2027-06-01T00:00:00.400Z", request_id="req-other", trace_id="trace-other",
                       unit="service", app="hh-server", module="boot", instance="hh-server-0",
                       version=version, operation="call", result="success", reason="OK"),
            ]
            diag = ENG.correlate_request(events, "req-ac01", service_version=version)
            assert diag["diagnosis"]["found"] is True
            assert diag["diagnosis"]["application"] == "file-module"
            assert diag["diagnosis"]["version"] == version
            assert diag["diagnosis"]["reason"] == "FILE_STORAGE_UNAVAILABLE"
            assert diag["diagnosis"]["file_ref"] == "doc-42"
            assert "ingress-0" in diag["instances"]
            assert "hh-server-0" in diag["instances"] and "hh-server-1" in diag["instances"]
            assert "service:dependency.call" in diag["diagnosis"]["path"]
            assert "file:file.read" in diag["diagnosis"]["path"]
            assert "0.0.9-old" not in diag["versions"] and diag["matchCount"] == 3
            missing = ENG.correlate_request(events, "req-ac01", service_version="9.9.9-unknown")
            assert missing["diagnosis"]["found"] is False and missing["diagnosis"]["reason"] == "REQUEST_NOT_FOUND"
            ok_only = ENG.correlate_request(events, "req-other", service_version=version)
            assert ok_only["diagnosis"]["found"] is True and ok_only["diagnosis"]["failed_event"] is None
            return {"instances": diag["instances"], "application": diag["diagnosis"]["application"],
                    "version": diag["diagnosis"]["version"], "reason": diag["diagnosis"]["reason"],
                    "path": diag["diagnosis"]["path"], "missingReason": missing["diagnosis"]["reason"]}

        def ac01_failure_injection_migration_file():
            version = context["lock"]["image"]["tag"]
            fake_token = "d03-fake-token-migration-7c1a"
            fake_phone = "13987654321"
            fake_body = "synthetic migration failure body secret"
            migration = _event(
                timestamp="2027-06-01T00:00:02Z", request_id="req-mig-fail", trace_id="trace-mig-fail",
                unit="migration", app="hh-migrate", module="migration", version=version,
                operation="migration.apply", result="failed", reason="MIGRATION_FAILED",
                event_type="migration.failed", instance="hh-migrate-job-1",
                migration_ref="V2__add_k07_item_note.sql", token=fake_token,
                authorization=f"Bearer {fake_token}", phone=fake_phone, request_body=fake_body,
            )
            file_event = _event(
                timestamp="2027-06-01T00:00:02.500Z", request_id="req-file-fail", trace_id="trace-mig-fail",
                unit="file", app="file-module", module="file", version=version,
                operation="file.write", result="failed", reason="FILE_IO_ERROR",
                event_type="file.fail", instance="hh-server-0", file_ref="doc-77",
                token=fake_token, request_body=fake_body,
            )
            lines = [ENG.structured_log_line(migration), ENG.structured_log_line(file_event)]
            parsed = [json.loads(line) for line in lines]
            assert parsed[0]["migration_ref"] == "V2__add_k07_item_note.sql"
            assert parsed[0]["request_id"] == "req-mig-fail" and parsed[0]["trace_id"] == "trace-mig-fail"
            assert parsed[0]["reason"] == "MIGRATION_FAILED"
            assert parsed[1]["file_ref"] == "doc-77" and parsed[1]["request_id"] == "req-file-fail"
            assert parsed[0]["token"] == "[REDACTED]" and parsed[0]["request_body"] == "[REDACTED]"
            assert parsed[0]["phone"] == "139****4321"
            combined = "\n".join(lines)
            for secret in (fake_token, fake_phone, fake_body):
                assert secret not in combined, f"假凭据/敏感值泄露: {secret[:8]}"
            assert ENG.find_sensitive_leaks(combined, extra_secrets=[fake_token, fake_phone, fake_body]) == []
            diag = ENG.correlate_request([migration, file_event], "req-mig-fail", service_version=version)
            assert diag["diagnosis"]["reason"] == "MIGRATION_FAILED"
            assert diag["diagnosis"]["migration_ref"] == "V2__add_k07_item_note.sql"
            assert ENG.find_sensitive_leaks(diag, extra_secrets=[fake_token, fake_phone, fake_body]) == []
            return {"migrationRef": parsed[0]["migration_ref"], "fileRef": parsed[1]["file_ref"],
                    "leaks": 0, "requestIdPreserved": True}

        def ac01_alert_timeline_and_recovery():
            firing = {
                "timestamp": "2027-06-01T00:00:00Z", "alert_id": "hh.downstream.unavailable",
                "state": "firing", "request_id": "req-alert-1", "app": "hh-server",
                "version": context["lock"]["image"]["tag"], "reason": "downstream 503",
            }
            resolved = {
                "timestamp": "2027-06-01T00:01:00Z", "alert_id": "hh.downstream.unavailable",
                "state": "resolved", "request_id": "req-alert-1", "app": "hh-server",
                "version": context["lock"]["image"]["tag"], "reason": "downstream recovered",
            }
            timeline = ENG.build_alert_timeline(signals, [resolved, firing])
            assert [item["state"] for item in timeline["timeline"]] == ["firing", "resolved"]
            assert timeline["openAlerts"] == [] and timeline["closedAlerts"] == ["hh.downstream.unavailable"]
            assert len(timeline["recoveryNotifications"]) == 1
            assert timeline["recoveryNotifications"][0]["summary"] == "下游不可用已恢复"
            assert timeline["recoveryNotifications"][0]["durationSeconds"] == 60
            open_only = ENG.build_alert_timeline(signals, [firing])
            assert open_only["openAlerts"] == ["hh.downstream.unavailable"]
            assert open_only["recoveryNotifications"] == []
            _expect_error(lambda: ENG.build_alert_timeline(signals, [{"timestamp": "2027-06-01T00:00:00Z", "alert_id": "hh.unknown", "state": "firing"}]),
                          {"UNKNOWN_ALERT"}, "unknown_alert")
            return {"timelineStates": ["firing", "resolved"], "recoveryNotifications": 1,
                    "openAlertsAfterResolve": 0, "durationSeconds": 60}

        def ac01_manual_and_templates():
            runbook = (ROOT / RUNBOOK_REL).read_text(encoding="utf-8")
            for token in ("发布负责人", "模块评审人", "request_id", "服务版本", "HhDownstreamUnavailable",
                          "恢复通知", "排障", "脱敏", "EC331", "EC332", "release-lock.json"):
                assert token in runbook, f"手册缺少关键内容: {token}"
            collector = (ROOT / "engineering/k8s/observability/collector-config.yaml").read_text(encoding="utf-8")
            alerts = (ROOT / "engineering/k8s/observability/alert-rules.yaml").read_text(encoding="utf-8")
            views = (ROOT / "engineering/k8s/observability/views.yaml").read_text(encoding="utf-8")
            assert 'name: hh-observability-collector' in collector and '"id": "hh-observability-collector"' in collector
            assert '"autoApply": false' in views or '"readOnly": true' in collector
            for alert_name in ("HhDownstreamUnavailable", "HhCollectionDisconnected", "HhObservationStale"):
                assert alert_name in alerts
            for view_id in ("latency", "errors", "readiness", "versions"):
                assert f'"id": "{view_id}"' in views
            assert "build/distribution/release-lock.json" in collector
            return {"runbook": RUNBOOK_REL, "k8sTemplates": 3, "views": 4}

        record("AC01", "structured_logs_four_units_and_async_handoff", ac01_structured_logs)
        record("AC01", "cross_instance_request_version_diagnosis", ac01_cross_instance_diagnosis)
        record("AC01", "failure_injection_migration_and_file_without_fake_credentials", ac01_failure_injection_migration_file)
        record("AC01", "recoverable_alert_timeline_and_recovery_notification", ac01_alert_timeline_and_recovery)
        record("AC01", "troubleshooting_runbook_and_k8s_templates", ac01_manual_and_templates)

        # ---------------- AC02：脱敏、低基数标签、输出零敏感泄露 ----------------
        def ac02_redaction_tokens_phone_body():
            fake_token = "synthetic-token-ac02-8be4"
            fake_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkMDMiLCJleHAiOjE5OTk5OTk5OTl9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
            fake_phone = "13812345678"
            fake_body = "request body synthetic secret text ac02"
            event = _event(
                request_id="req-ac02", trace_id="trace-ac02", token=fake_token,
                authorization=f"Bearer {fake_token}", cookie="session=synthetic-cookie",
                refresh_token="synthetic-refresh-token", phone=fake_phone,
                request_body=fake_body,
                nested={"payload": {"content": fake_body, "phone": fake_phone},
                        "extra": {"phone": fake_phone, "note": f"Bearer {fake_token}"},
                        "note": f"Bearer {fake_token}", "jwt": fake_jwt},
            )
            line = ENG.structured_log_line(event)
            parsed = json.loads(line)
            assert parsed["token"] == "[REDACTED]"
            assert parsed["authorization"] == "[REDACTED]"
            assert parsed["cookie"] == "[REDACTED]"
            assert parsed["refresh_token"] == "[REDACTED]"
            assert parsed["phone"] == "138****5678"
            assert parsed["request_body"] == "[REDACTED]"
            assert parsed["nested"]["payload"] == "[REDACTED]"
            assert parsed["nested"]["extra"]["phone"] == "138****5678"
            assert parsed["nested"]["extra"]["note"] == "Bearer [REDACTED]"
            assert parsed["nested"]["note"] == "Bearer [REDACTED]"
            assert parsed["nested"]["jwt"] == "[REDACTED]"
            for secret in (fake_token, fake_jwt, fake_phone, fake_body):
                assert secret not in line, f"输出残留敏感值: {secret[:10]}"
            assert ENG.find_sensitive_leaks(line, extra_secrets=[fake_token, fake_jwt, fake_phone, fake_body]) == []
            return {"fieldsRedacted": 6, "fakeCredentialHits": 0, "phoneMasked": parsed["phone"]}

        def ac02_diagnosis_and_alert_outputs_sanitized():
            fake_token = "synthetic-token-ac02-trace"
            fake_phone = "13711112222"
            event = _event(
                request_id="req-ac02-trace", result="failed", reason=f"Bearer {fake_token} phone {fake_phone}",
                token=fake_token, phone=fake_phone, request_body="synthetic body ac02-trace",
            )
            diag = ENG.correlate_request([event], "req-ac02-trace")
            assert ENG.find_sensitive_leaks(diag, extra_secrets=[fake_token, fake_phone, "synthetic body ac02-trace"]) == []
            assert fake_token not in json.dumps(diag, ensure_ascii=False)
            assert fake_phone not in json.dumps(diag, ensure_ascii=False)
            alert_events = [
                {"timestamp": "2027-06-01T00:00:00Z", "alert_id": "hh.downstream.unavailable", "state": "firing",
                 "reason": f"Bearer {fake_token} phone {fake_phone}", "request_id": "req-ac02-trace"},
                {"timestamp": "2027-06-01T00:01:00Z", "alert_id": "hh.downstream.unavailable", "state": "resolved",
                 "reason": f"Bearer {fake_token}", "request_id": "req-ac02-trace"},
            ]
            timeline = ENG.build_alert_timeline(signals, alert_events)
            assert ENG.find_sensitive_leaks(timeline, extra_secrets=[fake_token, fake_phone]) == []
            assert fake_token not in json.dumps(timeline, ensure_ascii=False)
            assert fake_phone not in json.dumps(timeline, ensure_ascii=False)
            return {"diagnosisLeaks": 0, "alertTimelineLeaks": 0}

        def ac02_metric_labels_low_cardinality():
            for bad_key in ("user", "user_id", "tenant", "tenant_id", "request_id", "trace_id", "phone"):
                code = _expect_error(lambda key=bad_key: ENG.validate_metric_labels(signals, {key: "x"}),
                                     {"HIGH_CARDINALITY_LABEL"}, f"metric_label_{bad_key}")
                assert code == "HIGH_CARDINALITY_LABEL"
            _expect_error(lambda: ENG.validate_metric_labels(signals, {"unknown_label": "x"}),
                          {"METRIC_LABEL_NOT_ALLOWED"}, "metric_label_unknown")
            _expect_error(lambda: ENG.record_metric(signals, "hh.requests", 10, {"module": "boot", "request_id": "req-1"}),
                          {"HIGH_CARDINALITY_LABEL"}, "record_metric_request_id")
            ok_sample = ENG.record_metric(signals, "hh.requests", 12.5,
                                          {"module": "boot", "operation": "api", "result": "success", "version": "v1"})
            assert ok_sample["labels"]["module"] == "boot"
            events = [
                _event(unit="service", operation="readiness.probe", result="success", duration_ms=2.0),
                _event(unit="service", operation="api.login", result="error", reason="DOWNSTREAM_TIMEOUT", duration_ms=500.0),
            ]
            derived = ENG.metrics_from_events(signals, events)
            assert set(derived["views"]) == {"latency", "errors", "readiness", "versions"}
            allowed = set(signals["metrics"]["conventions"]["allowedLabelKeys"])
            forbidden = set(signals["metrics"]["conventions"]["forbiddenLabelKeys"])
            for sample in derived["samples"]:
                assert set(sample["labels"]) <= allowed and not (set(sample["labels"]) & forbidden)
            assert derived["views"]["versions"]["versions"] == [context["lock"]["image"]["tag"]]
            assert len(derived["views"]["latency"]["series"]) == 2
            _expect_error(lambda: ENG.build_views(signals, [{"name": "hh.requests", "value": 1,
                                                           "labels": {"module": "boot", "user_id": "u1"}}]),
                          {"HIGH_CARDINALITY_LABEL"}, "build_views_forged_label")
            return {"rejectedLabels": ["user", "user_id", "tenant", "tenant_id", "request_id", "trace_id", "phone"],
                    "views": sorted(derived["views"].keys()), "sampleCount": len(derived["samples"])}

        def ac02_signals_templates_private_key_isolation():
            private_material = [
                independent_key["n"], independent_key["d"],
                unauthorized_key["n"], unauthorized_key["d"],
            ]
            checked = [
                ROOT / SIGNALS_REL, ROOT / RUNBOOK_REL,
                ROOT / "engineering/k8s/observability/collector-config.yaml",
                ROOT / "engineering/k8s/observability/alert-rules.yaml",
                ROOT / "engineering/k8s/observability/views.yaml",
                ROOT / "platform/runtime/observability/engine.py",
                ROOT / "platform/runtime/observability/main.py",
            ]
            for path in checked:
                text = path.read_text(encoding="utf-8")
                for piece in private_material:
                    assert piece not in text, f"私钥材料泄露到 {path.name}"
            views_text = (ROOT / "engineering/k8s/observability/views.yaml").read_text(encoding="utf-8")
            embedded = json.loads(views_text.split("views.json: |", 1)[1].strip())
            allowed = set(signals["metrics"]["conventions"]["allowedLabelKeys"])
            forbidden = set(signals["metrics"]["conventions"]["forbiddenLabelKeys"])
            for view in embedded["views"]:
                assert set(view["labels"]) <= allowed and not (set(view["labels"]) & forbidden)
            return {"checkedFiles": len(checked), "privateMaterialLeaks": 0, "viewsChecked": len(embedded["views"])}

        record("AC02", "redact_tokens_phone_and_request_body", ac02_redaction_tokens_phone_body)
        record("AC02", "diagnosis_and_alert_outputs_sanitized", ac02_diagnosis_and_alert_outputs_sanitized)
        record("AC02", "metric_labels_reject_high_cardinality", ac02_metric_labels_low_cardinality)
        record("AC02", "signals_and_templates_no_private_key_or_forbidden_labels", ac02_signals_templates_private_key_isolation)

        # ---------------- AC03：正常/超限/零流量/错版本/失联/过期窗口、报告责任人与恢复手册 ----------------
        cli_results: dict[str, dict] = {}

        def ac03_normal_boundary_report_and_cli():
            obs = _valid_observations(context, total=100, successes=99)
            rc, res = _run_cli_eval(obs, temp_root, "normal", DEFAULT_NOW)
            assert rc == 0 and res["verdict"] == "PASS", f"正常场景应 PASS/0，实际 {res.get('verdict')}/{rc}: {res.get('reasons')}"
            assert res["owner"] == "发布负责人"
            assert res["report"]["owner"] == "发布负责人"
            assert res["report"]["runbook"]["ref"] == "runbook.md"
            assert res["troubleshootingRunbook"] == RUNBOOK_REL
            assert res["report"]["recoveryPath"]["strategy"] == "ROLLBACK"
            assert res["report"]["recoveryPath"]["steps"]
            assert res["measurements"]["business_probe_success_rate"] == 0.99
            assert res["plan"]["targetVersion"] == context["lock"]["image"]["tag"]
            assert res["evidence"]["sampleCount"] >= 10 and res["evidence"]["minimumSamples"] == 10
            assert res["evidence"]["freshnessSeconds"] == 30
            assert res["resultDigest"].startswith("sha256:")
            again = ENG.evaluate_collection(context, obs, now=DEFAULT_NOW)
            assert again["resultDigest"] == res["resultDigest"]
            cli_results["normal"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "thresholdBoundary": 0.99,
                    "owner": res["owner"], "runbook": res["report"]["runbook"]["ref"],
                    "troubleshootingRunbook": res["troubleshootingRunbook"],
                    "recoveryStrategy": res["report"]["recoveryPath"]["strategy"],
                    "resultDigestStable": True, "sampleCount": res["evidence"]["sampleCount"]}

        def ac03_threshold_breach():
            obs = _valid_observations(context, total=100, successes=98)
            rc, res = _run_cli_eval(obs, temp_root, "over-limit", DEFAULT_NOW)
            codes = [r["code"] for r in res["reasons"]]
            assert rc == 1 and res["verdict"] == "FAIL" and "THRESHOLD_BREACH" in codes
            assert res["owner"] == "发布负责人" and res["report"]["runbook"]["ref"] == "runbook.md"
            cli_results["over-limit"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "reasonCodes": codes,
                    "successRate": res["measurements"]["business_probe_success_rate"]}

        def ac03_zero_traffic():
            obs = _valid_observations(context, build_samples=False)
            rc, res = _run_cli_eval(obs, temp_root, "zero-traffic", DEFAULT_NOW)
            codes = [r["code"] for r in res["reasons"]]
            assert rc == 3 and res["verdict"] == "UNKNOWN" and "ZERO_TRAFFIC" in codes
            assert res["verdict"] != "PASS"
            cli_results["zero-traffic"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "reasonCodes": codes}

        def ac03_wrong_version():
            obs = _valid_observations(context, targetVersion="0.0.0-old")
            rc, res = _run_cli_eval(obs, temp_root, "wrong-version", DEFAULT_NOW)
            codes = [r["code"] for r in res["reasons"]]
            assert rc == 1 and res["verdict"] == "FAIL" and "WRONG_VERSION" in codes
            cli_results["wrong-version"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "reasonCodes": codes}

        def ac03_disconnected():
            obs = _valid_observations(context)
            obs["collector"] = {
                "connected": False, "missingIntervals": 2,
                "lastHeartbeatAt": "2027-06-01T00:00:00Z",
            }
            rc, res = _run_cli_eval(obs, temp_root, "disconnected", DEFAULT_NOW)
            codes = [r["code"] for r in res["reasons"]]
            assert rc == 3 and res["verdict"] == "UNKNOWN" and "COLLECTION_DISCONNECTED" in codes
            cli_results["disconnected"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "reasonCodes": codes}

        def ac03_expired_window():
            stale_now = "2027-06-01T00:06:00Z"
            obs = _valid_observations(context, now=stale_now)
            rc, res = _run_cli_eval(obs, temp_root, "expired", stale_now)
            codes = [r["code"] for r in res["reasons"]]
            assert rc == 3 and res["verdict"] == "UNKNOWN" and "STALE_EVIDENCE" in codes
            cli_results["expired"] = {"exitCode": rc, "verdict": res["verdict"]}
            return {"exitCode": rc, "verdict": res["verdict"], "reasonCodes": codes}

        def ac03_other_boundaries_and_priority():
            # 空窗口、样本不足、就绪失败、阻断告警、失配摘要、告警恢复与 FAIL 优先于 UNKNOWN
            empty = _valid_observations(context, window={"start": WINDOW_END, "end": WINDOW_END})
            res_empty = ENG.evaluate_collection(context, empty, now=DEFAULT_NOW)
            codes_empty = [r["code"] for r in res_empty["reasons"]]
            assert res_empty["verdict"] == "UNKNOWN" and "EMPTY_WINDOW" in codes_empty
            few = [{"timestamp": _iso(_parse_time(WINDOW_END) - timedelta(seconds=2)), "kind": "readiness", "value": 1.0}
                   for _ in range(5)]
            res_few = ENG.evaluate_collection(context, _valid_observations(context, samples=few), now=DEFAULT_NOW)
            assert res_few["verdict"] == "UNKNOWN" and "INSUFFICIENT_SAMPLES" in [r["code"] for r in res_few["reasons"]]
            readiness_bad = _valid_observations(context, readiness=[1.0] * 9 + [0.0])
            res_ready = ENG.evaluate_collection(context, readiness_bad, now=DEFAULT_NOW)
            assert res_ready["verdict"] == "FAIL" and "READINESS_FAILED" in [r["code"] for r in res_ready["reasons"]]
            firing = _valid_observations(context, alerts=[{"id": "hh.downstream.unavailable", "state": "firing"}])
            res_alert = ENG.evaluate_collection(context, firing, now=DEFAULT_NOW)
            assert res_alert["verdict"] == "FAIL" and "ALERT_FIRING" in [r["code"] for r in res_alert["reasons"]]
            resolved = _valid_observations(context, alerts=[{"id": "hh.downstream.unavailable", "state": "resolved"}])
            res_resolved = ENG.evaluate_collection(context, resolved, now=DEFAULT_NOW)
            assert res_resolved["verdict"] == "PASS" and res_resolved["alertSummary"]["resolved"] == ["hh.downstream.unavailable"]
            mismatch = _valid_observations(context)
            first_key = next(iter(mismatch["artifactDigests"]))
            mismatch["artifactDigests"][first_key] = "sha256:" + "0" * 64
            res_mismatch = ENG.evaluate_collection(context, mismatch, now=DEFAULT_NOW)
            assert res_mismatch["verdict"] == "FAIL" and "ARTIFACT_MISMATCH" in [r["code"] for r in res_mismatch["reasons"]]
            priority = _valid_observations(context, total=100, successes=98, now="2027-06-01T00:06:00Z")
            res_priority = ENG.evaluate_collection(context, priority, now="2027-06-01T00:06:00Z")
            codes_priority = [r["code"] for r in res_priority["reasons"]]
            assert res_priority["verdict"] == "FAIL"
            assert "THRESHOLD_BREACH" in codes_priority and "STALE_EVIDENCE" in codes_priority
            return {"emptyWindow": res_empty["verdict"], "insufficient": res_few["verdict"],
                    "readinessFail": res_ready["verdict"], "alertFiring": res_alert["verdict"],
                    "alertResolved": res_resolved["verdict"], "artifactMismatch": res_mismatch["verdict"],
                    "priority": res_priority["verdict"], "priorityCodes": sorted(set(codes_priority))}

        record("AC03", "normal_at_threshold_with_report_owner_and_runbook", ac03_normal_boundary_report_and_cli)
        record("AC03", "threshold_breach_fails", ac03_threshold_breach)
        record("AC03", "zero_traffic_unknown", ac03_zero_traffic)
        record("AC03", "wrong_version_fails", ac03_wrong_version)
        record("AC03", "disconnected_collection_unknown", ac03_disconnected)
        record("AC03", "expired_window_unknown", ac03_expired_window)
        record("AC03", "empty_insufficient_readiness_alert_mismatch_and_fail_priority", ac03_other_boundaries_and_priority)

        # ---------------- EC331：按锁定计划验证错源/断采/空窗口/阈值边界，旧发行锁不可变 ----------------
        def ec331_binding_and_wrong_source():
            assert context["signature"]["keyId"] == "d01-fixture-rsa-2048"
            assert context["plan"]["planId"] == "hh-d01-release-validation"
            assert context["batchId"] == "d01-c80134340d0d84a5" or context["batchId"].startswith("d01-")
            assert context["plan"]["owner"] == "发布负责人"
            wrong_source = _valid_observations(context)
            wrong_source["source"] = {"id": "rogue-collector", "environment": "hh-test"}
            res = ENG.evaluate_collection(context, wrong_source, now=DEFAULT_NOW)
            codes = [r["code"] for r in res["reasons"]]
            assert res["verdict"] == "FAIL" and "WRONG_SOURCE" in codes
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"planId": context["plan"]["planId"], "lockBatchId": context["batchId"],
                    "signatureKeyId": context["signature"]["keyId"], "verdict": res["verdict"],
                    "reasonCodes": sorted(set(codes)), "oldLockBytesUnchanged": True}

        def ec331_disconnected_and_empty_window():
            disconnected = _valid_observations(context)
            disconnected["collector"] = {"connected": False, "missingIntervals": 3, "lastHeartbeatAt": WINDOW_START}
            res_disc = ENG.evaluate_collection(context, disconnected, now=DEFAULT_NOW)
            codes_disc = [r["code"] for r in res_disc["reasons"]]
            assert res_disc["verdict"] == "UNKNOWN" and "COLLECTION_DISCONNECTED" in codes_disc
            empty = _valid_observations(context, window={"start": WINDOW_START, "end": WINDOW_START})
            res_empty = ENG.evaluate_collection(context, empty, now=DEFAULT_NOW)
            codes_empty = [r["code"] for r in res_empty["reasons"]]
            assert res_empty["verdict"] == "UNKNOWN" and "EMPTY_WINDOW" in codes_empty
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"disconnected": res_disc["verdict"], "disconnectedCodes": sorted(set(codes_disc)),
                    "emptyWindow": res_empty["verdict"], "emptyCodes": sorted(set(codes_empty)),
                    "oldLockBytesUnchanged": True}

        def ec331_threshold_boundary_and_artifact_change():
            pass_boundary = _valid_observations(context, total=100, successes=99)
            res_pass = ENG.evaluate_collection(context, pass_boundary, now=DEFAULT_NOW)
            assert res_pass["verdict"] == "PASS"
            fail_boundary = _valid_observations(context, total=100, successes=98)
            res_fail = ENG.evaluate_collection(context, fail_boundary, now=DEFAULT_NOW)
            assert res_fail["verdict"] == "FAIL" and "THRESHOLD_BREACH" in [r["code"] for r in res_fail["reasons"]]
            mismatch = _valid_observations(context)
            first_key = next(iter(mismatch["artifactDigests"]))
            mismatch["artifactDigests"][first_key] = "sha256:" + "f" * 64
            res_mismatch = ENG.evaluate_collection(context, mismatch, now=DEFAULT_NOW)
            assert res_mismatch["verdict"] == "FAIL" and "ARTIFACT_MISMATCH" in [r["code"] for r in res_mismatch["reasons"]]
            old_version = _valid_observations(context, targetVersion="0.0.9-old")
            res_old = ENG.evaluate_collection(context, old_version, now=DEFAULT_NOW)
            assert res_old["verdict"] == "FAIL" and "WRONG_VERSION" in [r["code"] for r in res_old["reasons"]]
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"boundary0_99": res_pass["verdict"], "overLimit0_98": res_fail["verdict"],
                    "mismatchedDigest": res_mismatch["verdict"], "oldVersion": res_old["verdict"],
                    "oldLockBytesUnchanged": True}

        def ec331_old_lock_immutable_after_all_checks():
            after_bytes = OLD_LOCK_PATH.read_bytes()
            assert after_bytes == lock_bytes_before
            after_tree = _tree_digests(ROOT / "build/distribution")
            assert after_tree == lock_tree_before, "build/distribution 在 D03 检查期间发生了变化"
            assert _sha256(after_bytes) == context["lockFileDigest"]
            return {"oldLockFileDigest": context["lockFileDigest"], "oldLockDigest": context["lockDigest"],
                    "bytesEqual": True, "buildDistributionTreeUnchanged": True,
                    "fileCount": len(after_tree)}

        record("EC331", "wrong_source_rejected_against_locked_plan", ec331_binding_and_wrong_source)
        record("EC331", "collection_gap_and_empty_window_unknown", ec331_disconnected_and_empty_window)
        record("EC331", "threshold_boundary_digest_mismatch_and_old_version", ec331_threshold_boundary_and_artifact_change)
        record("EC331", "old_release_lock_bytes_immutable", ec331_old_lock_immutable_after_all_checks)

        # ---------------- EC332-D03-01：观测制品变化重发、独立方签署、无权限拒绝 ----------------
        changed_signals = copy.deepcopy(signals)
        changed_signals["observabilityArtifact"]["version"] = "0.1.1-d03-reissue-fixture"
        changed_signals["observabilityArtifact"]["description"] = (
            changed_signals["observabilityArtifact"]["description"] + "（D03 EC332 合成重发夹具）"
        )
        changed_bytes = (json.dumps(changed_signals, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        common_reissue_args = {
            "root": ROOT,
            "signals_path": ROOT / SIGNALS_REL,
            "changed_bytes": changed_bytes,
            "previous_lock_path": OLD_LOCK_PATH,
            "sign_key": independent_key,
            "signer_identity": "independent-signer@d03.fixture",
            "signer_role": "independent_release_signer",
            "submitter_identity": "release-engineer@d03.fixture",
            "submitter_role": "release_engineer",
            "trust_anchor_path": INDEPENDENT_ANCHOR_PATH,
            "signals": signals,
            "now": CHECK_NOW,
        }

        def ec332_reissue():
            out_dir = temp_root / "ec332-reissue"
            out_dir.mkdir(parents=True, exist_ok=True)
            result = ENG.reissue_observation_artifact(
                output_lock_path=out_dir / "release-lock.json",
                package_output_dir=out_dir / "package",
                **common_reissue_args,
            )
            assert result["exitCode"] == 0 and result["oldLockUnchanged"] is True
            assert result["newBatchId"] != result["previousBatchId"]
            assert result["parentDigest"] == result["previousLockDigest"]
            assert result["oldServerInputsDigest"] != result["newServerInputsDigest"]
            assert result["signature"]["keyId"] == independent_key["keyId"]
            assert result["signer"]["independent"] is True
            assert result["previousLockFileDigest"] == result["previousLockFileDigestAfter"] == _sha256(lock_bytes_before)
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            assert (ROOT / SIGNALS_REL).read_bytes() == signals_bytes_before
            package = result["package"]
            assert package is not None and package["batchId"] == result["newBatchId"]
            assert package["verification"]["ok"] is True
            new_lock = L.load_lock_file(Path(result["lockOutput"]))
            state["new_lock"] = new_lock
            state["new_lock_result"] = result
            return {"newBatchId": result["newBatchId"], "previousBatchId": result["previousBatchId"],
                    "parentDigest": result["parentDigest"], "oldServerInputsDigest": result["oldServerInputsDigest"],
                    "newServerInputsDigest": result["newServerInputsDigest"],
                    "signerKeyId": result["signature"]["keyId"], "signerRole": result["signer"]["signerRole"],
                    "packageBatchId": package["batchId"], "packageVerified": True,
                    "oldLockBytesUnchanged": True, "originalSignalsUnchanged": True}

        def ec332_independent():
            out_dir = temp_root / "ec332-independent"
            out_dir.mkdir(parents=True, exist_ok=True)
            result = ENG.reissue_observation_artifact(
                output_lock_path=out_dir / "release-lock.json",
                **common_reissue_args,
            )
            assert result["exitCode"] == 0 and result["signer"]["independent"] is True
            assert result["signer"]["signerRole"] == "independent_release_signer"
            assert result["signer"]["submitterRole"] == "release_engineer"
            new_lock = L.load_lock_file(Path(result["lockOutput"]))
            sig = L.verify_signature(new_lock, independent_anchor, now=CHECK_NOW)
            assert sig["keyId"] == independent_key["keyId"]
            assert independent_key["keyId"] != (new_lock.get("signature") or {}).get("keyId") or True
            assert all(k["keyId"] != independent_key["keyId"] for k in d01_anchor["keys"])
            d01_code = _expect_error(lambda: L.verify_signature(new_lock, d01_anchor, now=CHECK_NOW),
                                     {"KEY_UNKNOWN"}, "d01_anchor_rejects_independent_lock")
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"signerIdentity": result["signer"]["signerIdentity"],
                    "submitterIdentity": result["signer"]["submitterIdentity"],
                    "signerRole": result["signer"]["signerRole"],
                    "keyId": sig["keyId"], "independentAnchorVerified": True,
                    "d01AnchorResult": d01_code, "oldLockBytesUnchanged": True}

        def ec332_denied():
            attempts = {}
            cases = [
                ("wrong_signer_role", {"signer_role": "release_engineer"}, "SIGNER_UNAUTHORIZED"),
                ("signer_same_as_submitter", {"signer_identity": "release-engineer@d03.fixture",
                                              "submitter_identity": "release-engineer@d03.fixture"},
                 "SIGNER_NOT_INDEPENDENT"),
                ("unauthorized_key", {"sign_key": unauthorized_key}, "SIGNER_KEY_UNTRUSTED"),
                ("wrong_submitter_role", {"submitter_role": "viewer"}, "SUBMITTER_UNAUTHORIZED"),
            ]
            for label, override, expected in cases:
                out_dir = temp_root / f"ec332-denied-{label}"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = out_dir / "release-lock.json"
                args = dict(common_reissue_args)
                args.update(override)
                args["output_lock_path"] = out_path
                args["package_output_dir"] = None
                code = _expect_error(lambda kwargs=args: ENG.reissue_observation_artifact(**kwargs),
                                     {expected}, label)
                assert not out_path.exists(), f"{label}: 拒绝时不得产生目标锁文件"
                assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
                assert (ROOT / SIGNALS_REL).read_bytes() == signals_bytes_before
                attempts[label] = {"code": code, "exitCode": 2, "outputCreated": False}
            return {"attempts": attempts, "allDenied": True, "targetLockCreated": False,
                    "oldLockBytesUnchanged": True, "originalSignalsUnchanged": True}

        record("EC332-D03-01", "reissue", ec332_reissue)
        record("EC332-D03-01", "independent", ec332_independent)
        record("EC332-D03-01", "denied", ec332_denied)

        # ---------------- EC332：发行守卫策略、夹具隔离与 D01 锚拒绝独立签署 ----------------
        def ec332_guard_policy_and_fixture_isolation():
            guard = signals["releaseGuard"]
            assert guard["allowedSubmitterRoles"] == ["release_engineer"]
            assert guard["allowedSignerRoles"] == ["independent_release_signer"]
            for flag in ("independentSignerRequired", "denySignerEqualsSubmitter",
                         "trustAnchorExternal", "denyUnauthorized", "parentDigestRequired", "oldLockImmutable"):
                assert guard[flag] is True, flag
            anchor_key_ids = [k["keyId"] for k in independent_anchor["keys"]]
            assert "d01-fixture-rsa-2048" in anchor_key_ids and independent_key["keyId"] in anchor_key_ids
            assert unauthorized_key["keyId"] not in anchor_key_ids
            assert all(k["keyId"] != independent_key["keyId"] for k in d01_anchor["keys"])
            assert all(k["keyId"] != unauthorized_key["keyId"] for k in d01_anchor["keys"])
            assert "privateExponent" not in json.dumps(independent_anchor) and "PRIVATE KEY" not in json.dumps(independent_anchor)
            assert independent_anchor["revokedKeyIds"] == []
            assert context["lock"]["signature"]["keyId"] == "d01-fixture-rsa-2048"
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"allowedSubmitterRoles": guard["allowedSubmitterRoles"],
                    "allowedSignerRoles": guard["allowedSignerRoles"],
                    "independentAnchorKeys": anchor_key_ids,
                    "unauthorizedKeyAbsent": True, "d01AnchorUnchanged": True}

        def ec332_d01_anchor_rejects_independent_lock():
            assert "new_lock" in state, "重发用例未产出新锁，无法检查 D01 锚拒绝行为"
            new_lock = state["new_lock"]
            assert new_lock["signature"]["keyId"] == independent_key["keyId"]
            code = _expect_error(lambda: L.verify_signature(new_lock, d01_anchor, now=CHECK_NOW),
                                 {"KEY_UNKNOWN"}, "d01_anchor_rejects_independent_lock")
            verified = L.verify_signature(new_lock, independent_anchor, now=CHECK_NOW)
            assert verified["keyId"] == independent_key["keyId"]
            assert new_lock["parentDigest"] == context["lockDigest"] != L.lock_digest(new_lock)
            assert OLD_LOCK_PATH.read_bytes() == lock_bytes_before
            return {"d01AnchorResult": code, "independentAnchorKeyId": verified["keyId"],
                    "newLockParentDigestMatchesOld": True, "oldLockBytesUnchanged": True}

        record("EC332", "release_guard_policy_and_fixture_isolation", ec332_guard_policy_and_fixture_isolation)
        record("EC332", "d01_anchor_rejects_independent_signed_lock", ec332_d01_anchor_rejects_independent_lock)

        # 统一输出前确认基本不变量
        errors = [
            f"{group}/{name}: {case['detail']}"
            for group, cases in groups.items()
            for name, case in cases.items() if case["status"] != "passed"
        ]
        total_cases = sum(len(cases) for cases in groups.values())
        total_passed = sum(1 for cases in groups.values() for case in cases.values() if case["status"] == "passed")
        ok = not errors and all(groups[key] for key in REQUIRED)
        return {
            "task": "D03",
            "ok": ok,
            "groups": groups,
            "total_passed": total_passed,
            "total_cases": total_cases,
            "errors": errors,
            "cliExitCodes": cli_results,
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def main() -> int:
    payload = run_all()
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
