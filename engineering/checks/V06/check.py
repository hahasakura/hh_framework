#!/usr/bin/env python3
"""TASK-V06 检查器：演练兼容发布顺序、回退限制、降级阻断、分批观察与旧批次失效。"""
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

from engineering.cli.release import lock as D01_LOCK  # noqa: E402

_COMPAT_PATH = ROOT / "release" / "rehearsals" / "compatibility.py"
_SPEC = importlib.util.spec_from_file_location("hh_v06_compatibility", _COMPAT_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("无法加载 V06 兼容演练引擎")
COMPAT = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = COMPAT
_SPEC.loader.exec_module(COMPAT)
ENG = COMPAT._d03_engine()

REQUIRED = ("AC01", "AC02", "AC03", "V3-D03", "V3-G08", "EC331", "EC332-V06-01", "EC332")
PLAN_NOW = "2027-06-01T12:00:10Z"
FIXTURE_PATH = ROOT / "engineering/acceptance/compatibility/fixtures/release-order-sample.json"
OLD_LOCK_PATH = ROOT / "build/distribution/release-lock.json"
D01_ANCHOR_PATH = ROOT / "build/distribution/trust-anchor.json"
D03_FIXTURE_DIR = ROOT / "engineering/checks/D03/fixtures"
FAKE_SECRET = "v06-fake-token-should-not-leak-73c1"
FAKE_PHONE = "13812345678"


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _heartbeat(now: str) -> str:
    return _iso(_parse_time(now) - timedelta(seconds=5))


def _window_now(window: dict) -> str:
    return _iso(_parse_time(window["end"]) + timedelta(seconds=10))


def _make_obs(plan: dict, fixture: dict, window_key: str | dict, *, candidate_version: str,
              candidate_digest: str, now: str | None = None, **overrides) -> dict:
    window = copy.deepcopy(fixture["time"][window_key]) if isinstance(window_key, str) else copy.deepcopy(window_key)
    eval_now = now if now is not None else _window_now(window)
    probe = overrides.pop("business_probe", [1] * 100)
    obs = {
        "version": candidate_version,
        "candidateVersion": candidate_version,
        "candidateDigest": candidate_digest,
        "planDigest": plan["lockDigest"],
        "window": window,
        "ready": True,
        "business_probe": probe,
        "sample_count": len(probe),
        "error_rate": 0.0,
        "latency_ms": 120.0,
        "collector": {"connected": True, "missingIntervals": 0, "lastHeartbeatAt": _heartbeat(eval_now)},
        "alerts": [],
    }
    if "collector" in overrides:
        obs["collector"] = overrides.pop("collector")
    obs.update(overrides)
    return obs


def _expect_error(fn, expected_codes: set[str], label: str) -> str:
    try:
        fn()
    except (COMPAT.RehearsalError, D01_LOCK.ReleaseError) as exc:
        code = getattr(exc, "code", type(exc).__name__)
        if code not in expected_codes:
            raise AssertionError(f"{label}: 期望错误码 {sorted(expected_codes)}，实际 {code}: {exc}") from exc
        return code
    raise AssertionError(f"{label}: 预期拒绝但通过了")


def _completed_backfill(fixture: dict):
    bf = COMPAT.OptionalFieldBackfill(fixture["records"], batch_size=2)
    bf.expand()
    bf.run_all_batches()
    bf.verify()
    bf.switch_reads()
    return bf


def _make_upgrade_fixture(base: Path) -> tuple[Path, Path, dict, dict]:
    workspace = base / "upgrade-workspace"
    candidate = base / "upgrade-candidate"
    (workspace / "generated").mkdir(parents=True, exist_ok=True)
    (candidate / "generated").mkdir(parents=True, exist_ok=True)
    (workspace / "generated" / "client_api.py").write_text(
        "API_SIGNATURE = 'v1-compatible'\ndef call(x):\n    return 'old:' + str(x)\n", encoding="utf-8")
    (workspace / "release-lock.json").write_text('{"framework_version":"0.9.0"}\n', encoding="utf-8")
    (workspace / "client_a.py").write_text(
        "from generated.client_api import call\nprint(call('A'))\n", encoding="utf-8")
    (workspace / "client_b.py").write_text(
        "from generated.client_api import call\nprint(call('B'))\n", encoding="utf-8")
    (candidate / "generated" / "client_api.py").write_text(
        "API_SIGNATURE = 'v2-compatible'\ndef call(x):\n    return 'new:' + str(x)\n", encoding="utf-8")
    (candidate / "manifest.json").write_text(json.dumps({
        "version": "0.9.1",
        "api": {"client_api.call": "v2-compatible"},
        "generated": ["client_api.py"],
    }), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in workspace.glob("client_*.py")}
    expected_api = {"client_api.call": "v2-compatible"}
    return workspace, candidate, expected_api, before


def run_all() -> dict:
    temp_root = Path(tempfile.mkdtemp(prefix="hh-v06-check-"))
    try:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        plan = COMPAT.load_plan_binding(root=ROOT, now=PLAN_NOW)
        old_lock_bytes_before = OLD_LOCK_PATH.read_bytes()
        d01_anchor = D01_LOCK.load_trust_anchor(D01_ANCHOR_PATH)
        independent_anchor = D01_LOCK.load_trust_anchor(D03_FIXTURE_DIR / "trust-anchor-independent.json")
        independent_key = json.loads((D03_FIXTURE_DIR / "independent-signer.json").read_text(encoding="utf-8"))
        groups: dict[str, dict[str, dict]] = {key: {} for key in REQUIRED}
        state: dict = {"decisions": []}

        def record(group: str, name: str, fn) -> None:
            try:
                detail = fn()
                groups[group][name] = {
                    "status": "passed",
                    "detail": json.dumps(detail, ensure_ascii=False, sort_keys=True) if isinstance(detail, (dict, list)) else str(detail),
                }
            except Exception as exc:  # noqa: BLE001
                groups[group][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"[:1500]}

        # ------------------------------ AC01 ------------------------------
        def ac01_clients_schema_compat():
            clients = fixture["clients"]
            assert clients["A"]["sdk"] == clients["B"]["sdk"] == "hh-old-sdk-v1"
            assert clients["A"]["mode"] == "single" and clients["B"]["mode"] == "batch"
            assert clients["C"]["contract"] == "v2"
            service = COMPAT.MessageContractService("v2_compatible", fixture["records"])
            r_new = service.handle(clients["C"], {
                "op": "update", "id": "doc-1",
                "fields": {"title": "doc one v2", "new_field": "new-value-1"},
            }, at="2027-06-01T00:20:00Z")
            assert r_new["ok"] and r_new["record"]["new_field"] == "new-value-1"
            r_old = service.handle(clients["A"], {
                "op": "update", "id": "doc-1", "fields": {"title": "doc one old edit", "status": "open"},
            }, at="2027-06-01T00:20:01Z")
            assert r_old["ok"] and "new_field" not in r_old["record"]
            assert service.records["doc-1"]["title"] == "doc one old edit"
            assert service.records["doc-1"]["new_field"] == "new-value-1"
            r_old_read = service.handle(clients["A"], {"op": "read", "id": "doc-1"})
            r_new_read = service.handle(clients["C"], {"op": "read", "id": "doc-1"})
            assert r_old_read["ok"] and "new_field" not in r_old_read["record"]
            assert r_new_read["ok"] and r_new_read["record"]["new_field"] == "new-value-1"
            # B 批量为旧版 SDK 客户端，省略新字段不得覆盖新值。
            for rid, val in (("doc-2", "new-value-2"), ("doc-3", "new-value-3")):
                service.handle(clients["C"], {"op": "update", "id": rid, "fields": {"new_field": val}})
            batch_results = [
                service.handle(clients["B"], {"op": "update", "id": rid, "fields": {"title": rid + " batch edit"}})
                for rid in ("doc-2", "doc-3")
            ]
            assert all(item["ok"] for item in batch_results)
            assert service.records["doc-2"]["new_field"] == "new-value-2"
            assert service.records["doc-3"]["new_field"] == "new-value-3"
            assert all(clients["B"]["mode"] == "batch" for _ in [0])
            # 旧客户端显式携带新字段必须拒绝且不改状态。
            digest_before = COMPAT.digest_of(service.records)
            forbidden = service.handle(clients["A"], {"op": "update", "id": "doc-1", "fields": {"new_field": "overwrite"}})
            assert forbidden["ok"] is False and forbidden["code"] == "OLD_CLIENT_NEW_FIELD_FORBIDDEN"
            assert COMPAT.digest_of(service.records) == digest_before
            # 旧服务拒绝新契约请求且状态不变。
            v1_service = COMPAT.MessageContractService("v1", fixture["records"])
            v1_before = COMPAT.digest_of(v1_service.records)
            rejected = v1_service.handle(clients["C"], {"op": "update", "id": "doc-1", "fields": {"new_field": "x"}})
            assert rejected["ok"] is False and rejected["code"] == "SERVICE_NOT_COMPATIBLE"
            assert COMPAT.digest_of(v1_service.records) == v1_before
            assert len(service.call_log) >= 8
            return {"newFieldPreserved": service.records["doc-1"]["new_field"],
                    "oldClientResponseOmitsNewField": True,
                    "batchOldClients": ["client-b"],
                    "forbiddenCode": forbidden["code"], "oldServiceRejected": rejected["code"],
                    "callCount": len(service.call_log)}

        def ac01_dual_read_and_release_order():
            blocked = COMPAT.evaluate_contract_order("service_compatible", {"service_contract": "v1"})
            assert blocked["allowed"] is False and "SERVICE_NOT_COMPATIBLE" in blocked["reasonCodes"]
            allowed_service = COMPAT.evaluate_contract_order("service_compatible", {"service_contract": "v2_compatible"})
            assert allowed_service["allowed"] is True and allowed_service["nextCheckpoint"] == "consumer_dual_read"
            no_dual = COMPAT.evaluate_contract_order("producer_switch", {
                "service_contract": "v2_compatible", "consumer_dual_read": False, "dual_read_observed": False,
            })
            assert no_dual["allowed"] is False and "CONSUMER_NOT_DUAL_READ" in no_dual["reasonCodes"]
            extra_no_dual = COMPAT.evaluate_contract_order("producer_switch", {
                "service_contract": "v2_compatible", "consumer_dual_read": False, "dual_read_observed": True,
            })
            assert extra_no_dual["allowed"] is False and "CONSUMER_NOT_DUAL_READ" in extra_no_dual["reasonCodes"]
            no_observe = COMPAT.evaluate_contract_order("producer_switch", {
                "service_contract": "v2_compatible", "consumer_dual_read": True, "dual_read_observed": False,
            })
            assert no_observe["allowed"] is False and "DUAL_READ_NOT_OBSERVED" in no_observe["reasonCodes"]
            ready = COMPAT.evaluate_contract_order("producer_switch", {
                "service_contract": "v2_compatible", "consumer_dual_read": True, "dual_read_observed": True,
            })
            assert ready["allowed"] is True and ready["nextCheckpoint"] == "backfill"
            read_disabled = COMPAT.dual_read_messages([
                {"messageId": "m1", "format": "v1", "payload": {"id": "1"}},
                {"messageId": "m2", "format": "v2", "payload": {"id": "2", "new_field": "v"}},
            ], dual_read_enabled=False)
            assert read_disabled["ok"] is False and read_disabled["code"] == "CONSUMER_NOT_DUAL_READ"
            read_enabled = COMPAT.dual_read_messages([
                {"messageId": "m1", "format": "v1", "payload": {"id": "1"}},
                {"messageId": "m2", "format": "v2", "payload": {"id": "2", "new_field": "v"}},
            ], dual_read_enabled=True)
            assert read_enabled["ok"] is True and read_enabled["parsed"] == {"v1": 1, "v2": 1}
            state["decisions"].append(no_dual)
            return {"serviceCompatBlocked": blocked["reasonCodes"],
                    "producerSwitchBlocked": no_dual["reasonCodes"],
                    "dualReadDisabled": read_disabled["code"],
                    "dualReadEnabledParsed": read_enabled["parsed"],
                    "orderNext": ready["nextCheckpoint"]}

        def ac01_backfill_positions_verify_switch():
            bf = COMPAT.OptionalFieldBackfill(fixture["records"], batch_size=2)
            expand = bf.expand()
            assert expand["optional"] is True and expand["phase"] == "EXPAND"
            batches = []
            batches.append(bf.run_next_batch())
            b2 = bf.run_next_batch()
            batches.append(b2)
            batches.append(bf.run_next_batch())
            # 幂等续跑不重复处理，位置单调且可追溯。
            idem = bf.run_next_batch()
            assert idem["idempotent"] is True and idem["checkpoint"] == bf.checkpoint == len(fixture["records"])
            assert [b["fromPosition"] for b in batches] == [1, 3, 5]
            assert [b["toPosition"] for b in batches] == [2, 4, 5]
            assert all(b["migrationRef"].startswith("backfill:") for b in batches)
            assert all(bf.records[rid]["new_field"] == bf.records[rid]["legacy_value"] for rid in bf.ids)
            verify = bf.verify()
            assert verify["passed"] is True and verify["checked"] == 5 and verify["mismatches"] == []
            reads = bf.switch_reads()
            assert reads["readsSwitched"] is True and bf.phase == "SWITCH_READS"
            # 回填前核对必须拒绝。
            partial = COMPAT.OptionalFieldBackfill(fixture["records"], batch_size=2)
            partial.expand()
            partial.run_next_batch()
            _expect_error(lambda: partial.verify(), {"BACKFILL_INCOMPLETE"}, "partial_verify")
            _expect_error(lambda: partial.switch_reads(), {"VERIFY_NOT_PASSED"}, "partial_switch_reads")
            # 新客户端已写入的新值不得被回填覆盖。
            records2 = copy.deepcopy(fixture["records"])
            records2["doc-1"]["new_field"] = "new-client-written"
            bf2 = COMPAT.OptionalFieldBackfill(records2, batch_size=2)
            bf2.expand()
            first2 = bf2.run_next_batch()
            assert bf2.records["doc-1"]["new_field"] == "new-client-written"
            assert "doc-1" in first2["skippedIds"] and "doc-1" not in first2["processedIds"]
            return {"batches": [{"from": b["fromPosition"], "to": b["toPosition"], "ref": b["migrationRef"]}
                                for b in batches],
                    "idempotent": idem["idempotent"], "checkpoint": bf.checkpoint,
                    "verifyPassed": verify["passed"], "readsSwitched": reads["readsSwitched"],
                    "preservedNewValue": bf2.records["doc-1"]["new_field"]}

        def ac01_auth_pools_and_rule_observe():
            batches = COMPAT.plan_auth_batches(
                fixture["authPools"], batch_size=2, observation_seconds=300, minimum_samples=10,
                stop_conditions=fixture["releaseBatches"][0]["stopConditions"], rule_id="auth-rule-v2",
            )
            assert len(batches) == 2
            seen_clients: set[str] = set()
            for batch in batches:
                assert batch["control"]["clients"] and batch["control"]["pools"]
                assert batch["treatment"]["clients"] and batch["treatment"]["pools"]
                assert batch["observationSeconds"] == 300 and batch["minimumSamples"] == 10
                assert batch["stopConditions"] and all({"metric", "operator", "value"} <= set(c) for c in batch["stopConditions"])
                assert batch["ruleMode"] == "observe_only" and batch["ruleId"] == "auth-rule-v2"
                assert not (set(batch["clients"]) & seen_clients)
                seen_clients.update(batch["clients"])
            rule = fixture["authRule"]
            valid_rule_obs = _make_obs(plan, fixture, "batch1Window", candidate_version="candidate-v06-rule",
                                       candidate_digest="sha256:" + "b" * 64)
            enforced = COMPAT.evaluate_rule_observation(
                plan, rule_id=rule["ruleId"], rule_version=rule["ruleVersion"],
                candidate_version="candidate-v06-rule", candidate_digest="sha256:" + "b" * 64,
                observation=valid_rule_obs, now=_window_now(fixture["time"]["batch1Window"]),
            )
            assert enforced["verdict"] == "PASS" and enforced["canEnforce"] is True
            assert enforced["decision"] == "ENFORCE_ALLOWED" and enforced["mode"] == "observe_only"
            thin_obs = _make_obs(plan, fixture, "batch1Window", candidate_version="candidate-v06-rule",
                                 candidate_digest="sha256:" + "b" * 64, business_probe=[1] * 5)
            paused = COMPAT.evaluate_rule_observation(
                plan, rule_id=rule["ruleId"], rule_version=rule["ruleVersion"],
                candidate_version="candidate-v06-rule", candidate_digest="sha256:" + "b" * 64,
                observation=thin_obs, now=_window_now(fixture["time"]["batch1Window"]),
            )
            assert paused["verdict"] == "UNKNOWN" and paused["canEnforce"] is False
            assert paused["decision"] == "PAUSE" and "INSUFFICIENT_SAMPLES" in paused["reasonCodes"]
            return {"authBatches": len(batches), "controlPools": [b["control"]["pools"] for b in batches],
                    "ruleEnforced": enforced["decision"], "thinRule": paused["reasonCodes"]}

        def ac01_fixture_and_matrix():
            assert fixture["task"] == "V06" and fixture["scenarioId"] == "TEST-085"
            assert len(fixture["releaseBatches"]) == 2
            for batch in fixture["releaseBatches"]:
                assert batch["controlCohort"] and batch["observationSeconds"] == 300 and batch["stopConditions"]
            times = fixture["time"]
            assert _parse_time(times["batch1Window"]["start"]) < _parse_time(times["batch1Window"]["end"]) == _parse_time(times["batch2Window"]["start"])
            assert fixture["contract"]["newOptionalField"] == "new_field"
            matrix = COMPAT.build_cross_version_matrix(
                plan, candidate_version="candidate-v06-a", candidate_digest="sha256:" + "a" * 64,
                decisions=state["decisions"],
            )
            assert matrix["kind"] == "HHCrossVersionMatrix"
            assert matrix["baseline"]["version"] == plan["baselineVersion"]
            assert matrix["candidate"]["contract"] == "v2"
            assert [c["client"] for c in matrix["versions"]] == ["old", "new", "old-batch"]
            assert matrix["checkpoints"][-1]["checkpoint"] == "delayed_shrink"
            assert matrix["matrixDigest"].startswith("sha256:")
            assert ENG.find_sensitive_leaks(matrix, extra_secrets=[FAKE_SECRET, FAKE_PHONE]) == []
            return {"fixture": FIXTURE_PATH.name, "batches": 2, "clients": ["A-single", "B-batch", "C-new"],
                    "matrixDigest": matrix["matrixDigest"], "checkpoints": len(matrix["checkpoints"])}

        record("AC01", "schema_clients_old_new_single_batch_preserve_new_value", ac01_clients_schema_compat)
        record("AC01", "dual_read_before_producer_switch_release_order", ac01_dual_read_and_release_order)
        record("AC01", "optional_field_backfill_positions_verify_and_switch_reads", ac01_backfill_positions_verify_switch)
        record("AC01", "auth_pools_clients_batches_and_rule_observe", ac01_auth_pools_and_rule_observe)
        record("AC01", "synthetic_fixture_and_cross_version_matrix", ac01_fixture_and_matrix)

        # ------------------------------ AC02 ------------------------------
        def ac02_shrink_blockers_and_close():
            bf = _completed_backfill(fixture)
            t = fixture["time"]
            state_blocked = {
                "consumer_dual_read": True,
                "active_old_clients": 1,
                "active_old_jobs": 1,
                "unreplayed_messages": 2,
                "rollback_window_end": t["rollbackWindowEnd"],
                "now": "2027-06-01T10:00:00Z",
                "rollback_window_open": False,
            }
            blocked = bf.attempt_shrink(state_blocked)
            codes = blocked["reasonCodes"]
            for code in ("OLD_CLIENTS_ACTIVE", "OLD_JOBS_ACTIVE", "UNREPLAYED_MESSAGES", "ROLLBACK_WINDOW_OPEN"):
                assert code in codes, f"缺少收缩阻断原因 {code}: {codes}"
            assert blocked["allowed"] is False and blocked["decision"] == "BLOCKED"
            assert blocked["stateUnchanged"] is True and bf.shrunk is False
            assert {p["option"] for p in blocked["recoveryPaths"]} >= {"WAIT_AND_DRAIN", "KEEP_COMPATIBLE_SCHEMA"}
            # 仅回退窗口未关闭仍然拒绝删列。
            only_window = copy.deepcopy(state_blocked)
            only_window.update(active_old_clients=0, active_old_jobs=0, unreplayed_messages=0)
            window_blocked = bf.attempt_shrink(only_window)
            assert window_blocked["reasonCodes"] == ["ROLLBACK_WINDOW_OPEN"] and bf.shrunk is False
            # 即使到达关闭时间，但窗口仍标记开启同样拒绝。
            open_flag = copy.deepcopy(only_window)
            open_flag.update(now=t["rollbackClosedNow"], rollback_window_open=True)
            open_blocked = bf.shrink(open_flag)
            assert open_blocked["reasonCodes"] == ["ROLLBACK_WINDOW_OPEN"] and bf.shrunk is False
            # 全部条件关闭后才允许删列。
            closed_state = copy.deepcopy(only_window)
            closed_state.update(now=t["rollbackClosedNow"], rollback_window_open=False)
            closed = bf.shrink(closed_state)
            assert closed["allowed"] is True and closed["decision"] == "ALLOWED" and bf.shrunk is True
            assert bf.phase == "SHRUNK"
            state["decisions"].append(blocked)
            return {"blockedCodes": codes, "windowOnlyBlocked": window_blocked["reasonCodes"],
                    "closedAllowed": closed["allowed"], "shrunk": bf.shrunk}

        def ac02_missing_evidence_and_downgrade_reference():
            no_evidence = COMPAT.RehearsalBatchController(
                plan, candidate_version="candidate-v06-a", candidate_digest="sha256:" + "a" * 64)
            decision = no_evidence.attempt_expand("batch-2")
            assert decision["allowed"] is False and "MISSING_OBSERVATION_EVIDENCE" in decision["reasonCodes"]
            assert decision["stateUnchanged"] is True
            obs = _make_obs(plan, fixture, "batch1Window", candidate_version="candidate-v06-a",
                            candidate_digest="sha256:" + "a" * 64)
            obs.pop("collector")
            receipt = no_evidence.observe_batch("batch-1", obs, _window_now(fixture["time"]["batch1Window"]))
            assert receipt["verdict"] == "UNKNOWN" and "MISSING_COLLECTOR_EVIDENCE" in receipt["reasonCodes"]
            after = no_evidence.attempt_expand("batch-2")
            assert after["allowed"] is False and after["decision"] == "PAUSE"
            dg_state = copy.deepcopy(fixture["downgrade"])
            dg_state.update(provider_contract="v2", target_provider_contract="v1", new_contract="v2")
            dg = COMPAT.evaluate_downgrade(dg_state)
            assert dg["allowed"] is False and "NEW_CONTRACT_CALLERS_ACTIVE" in dg["reasonCodes"]
            state["decisions"].append(decision)
            state["decisions"].append(receipt)
            state["decisions"].append(dg)
            return {"missingEvidence": decision["reasonCodes"],
                    "missingCollector": receipt["reasonCodes"], "downgradeBlocked": dg["reason"]}

        record("AC02", "shrink_blocked_until_clients_jobs_messages_and_rollback_closed", ac02_shrink_blockers_and_close)
        record("AC02", "missing_evidence_pauses_expand_and_downgrade_guard", ac02_missing_evidence_and_downgrade_reference)

        # ------------------------------ AC03 ------------------------------
        def ac03_ready_business_failure_recovery():
            candidate_version = "candidate-v06-a"
            candidate_digest = "sha256:" + "a" * 64
            controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            t = fixture["time"]
            fail_obs = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                 candidate_digest=candidate_digest, ready=True,
                                 business_probe=[1] * 98 + [0] * 2)
            failed = controller.observe_batch("batch-1", fail_obs, _window_now(t["batch1Window"]))
            assert failed["verdict"] == "FAIL" and failed["decision"] == "PAUSE"
            assert {"BUSINESS_PROBE_FAILED", "THRESHOLD_BREACH"} <= set(failed["reasonCodes"])
            assert controller.paused is True and controller.recovery_required is True
            assert failed["baseline"]["version"] == plan["baselineVersion"]
            assert failed["versionReceipt"]["candidateVersion"] == candidate_version
            assert failed["window"]["seconds"] == 300 and failed["sampleCount"] == 100
            denied = controller.attempt_expand("batch-2")
            assert denied["allowed"] is False and denied["decision"] == "PAUSE"
            # 重放失败同一窗口即使样本通过也不得解除暂停。
            old_window_pass = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                        candidate_digest=candidate_digest)
            stale = controller.observe_batch("batch-1", old_window_pass, _window_now(t["batch1Window"]))
            assert stale["verdict"] == "UNKNOWN" and stale["decision"] == "PAUSE"
            assert "RECOVERY_WINDOW_NOT_FRESH" in stale["reasonCodes"]
            assert controller.attempt_expand("batch-2")["allowed"] is False
            # 恢复后从新的完整窗口重新验证，通过后才允许扩批。
            fresh = _make_obs(plan, fixture, "recoveryWindow", candidate_version=candidate_version,
                              candidate_digest=candidate_digest, business_probe=[1] * 99 + [0] * 1)
            recovered = controller.observe_batch("batch-2", fresh, _window_now(t["recoveryWindow"]))
            assert recovered["verdict"] == "PASS" and recovered["decision"] == "EXPAND_ALLOWED"
            assert recovered.get("recoveredFromPause") is True and controller.paused is False
            allowed = controller.attempt_expand("batch-3")
            assert allowed["allowed"] is True and allowed["decision"] == "EXPAND_ALLOWED"
            assert len(controller.records) == 3 and [r["verdict"] for r in controller.records] == ["FAIL", "UNKNOWN", "PASS"]
            assert all(r["baseline"]["version"] == plan["baselineVersion"] for r in controller.records)
            state["decisions"].append(failed)
            state["decisions"].append(stale)
            return {"failure": failed["reasonCodes"], "stale": stale["reasonCodes"],
                    "recovered": recovered["verdict"], "allowed": allowed["allowed"],
                    "historyVerdicts": [r["verdict"] for r in controller.records],
                    "windowSeconds": recovered["window"]["seconds"], "sampleCount": recovered["sampleCount"]}

        def ac03_alert_hit_blocks_expansion():
            candidate_version = "candidate-v06-alert"
            candidate_digest = "sha256:" + "d" * 64
            controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            t = fixture["time"]
            alert_obs = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                  candidate_digest=candidate_digest,
                                  alerts=[{"id": "hh.downstream.unavailable", "state": "firing"}])
            receipt = controller.observe_batch("batch-1", alert_obs, _window_now(t["batch1Window"]))
            assert receipt["verdict"] == "FAIL" and "ALERT_FIRING" in receipt["reasonCodes"]
            assert receipt["decision"] == "PAUSE" and controller.attempt_expand("batch-2")["allowed"] is False
            assert receipt["versionReceipt"]["candidateVersion"] == candidate_version
            state["decisions"].append(receipt)
            resolved_obs = _make_obs(plan, fixture, "recoveryWindow", candidate_version=candidate_version,
                                     candidate_digest=candidate_digest,
                                     alerts=[{"id": "hh.downstream.unavailable", "state": "resolved"}])
            recovered = controller.observe_batch("batch-2", resolved_obs, _window_now(t["recoveryWindow"]))
            assert recovered["verdict"] == "PASS" and controller.attempt_expand("batch-3")["allowed"] is True
            return {"alertFail": receipt["reasonCodes"], "recovered": recovered["verdict"],
                    "resolvedAlerts": recovered["alerts"]["resolved"]}

        def ac03_empty_insufficient_interrupted_unknown():
            candidate_version = "candidate-v06-unknown"
            candidate_digest = "sha256:" + "e" * 64
            t = fixture["time"]
            bf_check = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            zero_obs = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                 candidate_digest=candidate_digest, business_probe=[], sample_count=0)
            zero = bf_check.observe_batch("batch-1", zero_obs, _window_now(t["batch1Window"]))
            assert zero["verdict"] == "UNKNOWN" and "ZERO_TRAFFIC" in zero["reasonCodes"]
            assert zero["decision"] == "PAUSE" and bf_check.attempt_expand("batch-2")["allowed"] is False
            insufficient = COMPAT.evaluate_observation(
                plan, batch_id="batch-1", candidate_version=candidate_version, candidate_digest=candidate_digest,
                observation=_make_obs(plan, fixture, "batch2Window", candidate_version=candidate_version,
                                      candidate_digest=candidate_digest, business_probe=[1] * 5),
                now=_window_now(t["batch2Window"]),
            )
            assert insufficient["verdict"] == "UNKNOWN" and "INSUFFICIENT_SAMPLES" in insufficient["reasonCodes"]
            interrupted_obs = _make_obs(
                plan, fixture, "batch2Window", candidate_version=candidate_version, candidate_digest=candidate_digest,
                collector={"connected": False, "missingIntervals": 2, "lastHeartbeatAt": "2027-06-01T00:00:00Z"},
            )
            interrupted = bf_check.observe_batch("batch-2", interrupted_obs, _window_now(t["batch2Window"]))
            assert interrupted["verdict"] == "UNKNOWN"
            assert {"OBSERVATION_INTERRUPTED", "COLLECTION_DISCONNECTED"} <= set(interrupted["reasonCodes"])
            assert bf_check.attempt_expand("batch-3")["allowed"] is False
            fresh = _make_obs(plan, fixture, "recoveryWindow", candidate_version=candidate_version,
                              candidate_digest=candidate_digest)
            recovered = bf_check.observe_batch("batch-3", fresh, _window_now(t["recoveryWindow"]))
            assert recovered["verdict"] == "PASS" and bf_check.attempt_expand("batch-4")["allowed"] is True
            state["decisions"].append(zero)
            state["decisions"].append(interrupted)
            return {"zero": zero["reasonCodes"], "insufficient": insufficient["reasonCodes"],
                    "interrupted": interrupted["reasonCodes"], "recovered": recovered["verdict"]}

        def ac03_cross_version_matrix_reasons_and_recovery_paths():
            decisions = list(state["decisions"])
            decisions.append({
                "decision": "BLOCKED", "reason": f"Bearer {FAKE_SECRET}",
                "reasonCodes": ["UNSAFE_INPUT_MARKER"], "recoveryPaths": [],
                "evidence": {"note": f"Bearer {FAKE_SECRET} phone {FAKE_PHONE}"},
            })
            matrix = COMPAT.build_cross_version_matrix(
                plan, candidate_version="candidate-v06-a", candidate_digest="sha256:" + "a" * 64,
                decisions=decisions,
            )
            reasons = set(matrix["blockingReasons"])
            assert "BUSINESS_PROBE_FAILED" in reasons and "NEW_CONTRACT_CALLERS_ACTIVE" in reasons
            assert "OLD_JOBS_ACTIVE" in reasons and "ROLLBACK_WINDOW_OPEN" in reasons
            assert "ALERT_FIRING" in reasons
            options = {p.get("option") for p in matrix["alternativeRecoveryPaths"]}
            assert {"DISABLE_NEW_FEATURE", "FORWARD_FIX", "WAIT_AND_DRAIN", "LOCKED_RECOVERY_PATH"} <= options
            assert ENG.find_sensitive_leaks(matrix, extra_secrets=[FAKE_SECRET, FAKE_PHONE]) == []
            assert FAKE_SECRET not in json.dumps(matrix, ensure_ascii=False)
            assert FAKE_PHONE not in json.dumps(matrix, ensure_ascii=False)
            return {"blockingReasonCount": len(matrix["blockingReasons"]),
                    "recoveryOptions": sorted(o for o in options if o),
                    "sanitizedLeaks": 0, "matrixDigest": matrix["matrixDigest"]}

        record("AC03", "ready_but_business_failure_pauses_then_fresh_window_recovers", ac03_ready_business_failure_recovery)
        record("AC03", "alert_hit_blocks_batch_expansion", ac03_alert_hit_blocks_expansion)
        record("AC03", "zero_insufficient_and_interrupted_unknown_no_expand", ac03_empty_insufficient_interrupted_unknown)
        record("AC03", "cross_version_matrix_blocking_reasons_and_recovery_paths", ac03_cross_version_matrix_reasons_and_recovery_paths)

        # ------------------------------ V3-D03 ------------------------------
        def v3d03_downgrade_blocked_callers_recovery():
            dg_state = copy.deepcopy(fixture["downgrade"])
            dg_state.update(provider_contract="v2", target_provider_contract="v1", new_contract="v2")
            for caller in dg_state["callers"]:
                caller["raw_token"] = f"Bearer {FAKE_SECRET}"
                caller["phone"] = FAKE_PHONE
            snapshot = copy.deepcopy(dg_state)
            result = COMPAT.evaluate_downgrade(dg_state)
            assert result["decision"] == "BLOCKED" and result["allowed"] is False
            assert result["reason"] == "NEW_CONTRACT_CALLERS_ACTIVE"
            assert result["blocking"] is True and result["stateUnchanged"] is True
            assert result["callerCount"] == 1
            assert result["callEvidence"] == [{
                "callerId": "client-c", "app": "checkout-web", "contract": "v2",
                "activeCalls": 3, "lastSeen": "2027-06-01T00:15:05Z",
            }]
            assert dg_state == snapshot
            options = {p["option"]: p for p in result["recoveryPaths"]}
            assert set(options) == {"DISABLE_NEW_FEATURE", "FORWARD_FIX"}
            assert options["DISABLE_NEW_FEATURE"]["steps"] and options["FORWARD_FIX"]["steps"]
            assert ENG.find_sensitive_leaks(result, extra_secrets=[FAKE_SECRET, FAKE_PHONE]) == []
            # 关闭新特性后重试降级成功，并保留恢复记录。
            state_after_disable = copy.deepcopy(dg_state)
            for caller in state_after_disable["callers"]:
                if caller["contract"] == "v2":
                    caller["active"] = False
                    caller["calls"] = 0
            recovery_disable = COMPAT.build_downgrade_recovery(
                result, resolution="disable_new_feature", state_after=state_after_disable, recovered_at=PLAN_NOW)
            assert recovery_disable["recovered"] is True
            assert recovery_disable["blockReceiptDigest"] == result["receiptDigest"]
            assert recovery_disable["retryDecision"]["allowed"] is True
            # 向前修复替代路径同样保留恢复记录。
            recovery_forward = COMPAT.build_downgrade_recovery(
                result, resolution="forward_fix", state_after=dg_state, recovered_at=PLAN_NOW)
            assert recovery_forward["recovered"] is True
            assert recovery_forward["recoveryPath"]["option"] == "FORWARD_FIX"
            state["decisions"].append(result)
            return {"blockedReason": result["reason"], "callers": result["callEvidence"],
                    "recoveryOptions": sorted(options), "disableRetryAllowed": recovery_disable["retryDecision"]["allowed"],
                    "forwardFixRecorded": recovery_forward["recovered"], "leaks": 0}

        def v3d03_drained_callers_allow_forward_fix_and_no_mutation():
            dg_state = copy.deepcopy(fixture["downgrade"])
            dg_state.update(provider_contract="v2", target_provider_contract="v1", new_contract="v2")
            for caller in dg_state["callers"]:
                if caller["contract"] == "v2":
                    caller["active"] = False
                    caller["calls"] = 0
            snapshot = copy.deepcopy(dg_state)
            allowed = COMPAT.evaluate_downgrade(dg_state)
            assert allowed["allowed"] is True and allowed["decision"] == "ALLOWED"
            assert allowed["reason"] == "NO_ACTIVE_NEW_CONTRACT_CALLERS"
            assert allowed["callEvidence"] == [] and allowed["recoveryPaths"] == []
            assert dg_state == snapshot
            return {"decision": allowed["decision"], "reason": allowed["reason"],
                    "stateUnchanged": dg_state == snapshot}

        record("V3-D03", "new_contract_callers_block_downgrade_with_callers_and_recovery_records",
               v3d03_downgrade_blocked_callers_recovery)
        record("V3-D03", "callers_drained_allows_compatible_downgrade_without_mutation",
               v3d03_drained_callers_allow_forward_fix_and_no_mutation)

        # ------------------------------ V3-G08 ------------------------------
        def v3g08_ready_business_failure_evidence():
            candidate_version = "candidate-v06-g08"
            candidate_digest = "sha256:" + "f" * 64
            controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            t = fixture["time"]
            obs = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                            candidate_digest=candidate_digest, ready=True,
                            business_probe=[1] * 98 + [0] * 2)
            receipt = controller.observe_batch("batch-1", obs, _window_now(t["batch1Window"]))
            assert receipt["verdict"] == "FAIL" and "BUSINESS_PROBE_FAILED" in receipt["reasonCodes"]
            assert receipt["decision"] == "PAUSE" and controller.attempt_expand("batch-2")["allowed"] is False
            for field in ("baseline", "candidate", "window", "sampleCount", "verdict", "versionReceipt"):
                assert field in receipt and receipt[field] is not None
            assert receipt["baseline"]["version"] == plan["baselineVersion"]
            assert receipt["candidate"]["version"] == candidate_version
            assert receipt["versionReceipt"]["candidateDigest"] == candidate_digest
            assert receipt["measurements"]["business_success_rate"] == 0.98
            state["decisions"].append(receipt)
            return {"verdict": receipt["verdict"], "reasons": receipt["reasonCodes"],
                    "baseline": receipt["baseline"], "window": receipt["window"],
                    "sampleCount": receipt["sampleCount"], "versionReceipt": receipt["versionReceipt"]}

        def v3g08_empty_alert_and_interrupted_hold():
            candidate_version = "candidate-v06-g08-hold"
            candidate_digest = "sha256:" + "1" * 64
            t = fixture["time"]
            results = {}
            cases = {
                "empty": _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                   candidate_digest=candidate_digest, business_probe=[], sample_count=0),
                "alert": _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                   candidate_digest=candidate_digest,
                                   alerts=[{"id": "hh.downstream.unavailable", "state": "firing"}]),
                "interrupted": _make_obs(
                    plan, fixture, "batch1Window", candidate_version=candidate_version,
                    candidate_digest=candidate_digest,
                    collector={"connected": False, "missingIntervals": 1,
                               "lastHeartbeatAt": "2027-06-01T00:00:00Z"}),
            }
            for name, obs in cases.items():
                controller = COMPAT.RehearsalBatchController(
                    plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
                receipt = controller.observe_batch("batch-1", obs, _window_now(t["batch1Window"]))
                expected_verdict = "FAIL" if name == "alert" else "UNKNOWN"
                expected_code = {"empty": "ZERO_TRAFFIC", "alert": "ALERT_FIRING", "interrupted": "OBSERVATION_INTERRUPTED"}[name]
                assert receipt["verdict"] == expected_verdict and expected_code in receipt["reasonCodes"]
                assert receipt["decision"] == "PAUSE"
                assert controller.attempt_expand("batch-2")["allowed"] is False
                assert receipt["versionReceipt"]["candidateVersion"] == candidate_version
                results[name] = {"verdict": receipt["verdict"], "reasonCodes": receipt["reasonCodes"]}
            return results

        def v3g08_recovery_fresh_full_window():
            candidate_version = "candidate-v06-g08"
            candidate_digest = "sha256:" + "f" * 64
            controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            t = fixture["time"]
            first = controller.observe_batch(
                "batch-1", _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                     candidate_digest=candidate_digest, business_probe=[1] * 98 + [0] * 2),
                _window_now(t["batch1Window"]))
            assert first["verdict"] == "FAIL" and controller.attempt_expand("batch-2")["allowed"] is False
            same_window = controller.observe_batch(
                "batch-1", _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                     candidate_digest=candidate_digest),
                _window_now(t["batch1Window"]))
            assert same_window["verdict"] == "UNKNOWN" and "RECOVERY_WINDOW_NOT_FRESH" in same_window["reasonCodes"]
            assert controller.attempt_expand("batch-2")["allowed"] is False
            fresh = controller.observe_batch(
                "batch-2", _make_obs(plan, fixture, "recoveryWindow", candidate_version=candidate_version,
                                     candidate_digest=candidate_digest, business_probe=[1] * 99 + [0] * 1),
                _window_now(t["recoveryWindow"]))
            assert fresh["verdict"] == "PASS" and fresh["decision"] == "EXPAND_ALLOWED"
            assert fresh.get("recoveredFromPause") is True
            assert fresh["window"]["start"] == t["recoveryWindow"]["start"]
            assert fresh["window"]["seconds"] == 300 and fresh["sampleCount"] >= 10
            assert controller.attempt_expand("batch-3")["allowed"] is True
            for receipt in controller.records:
                for field in ("baseline", "window", "sampleCount", "verdict", "versionReceipt"):
                    assert field in receipt and receipt[field] is not None
            assert ENG.find_sensitive_leaks(controller.summary(), extra_secrets=[FAKE_SECRET, FAKE_PHONE]) == []
            return {"failed": first["reasonCodes"], "stale": same_window["reasonCodes"],
                    "recoveredVerdict": fresh["verdict"], "window": fresh["window"],
                    "sampleCount": fresh["sampleCount"], "expanded": True}

        record("V3-G08", "ready_but_business_failure_blocks_expansion_with_baseline_window_and_version_receipt",
               v3g08_ready_business_failure_evidence)
        record("V3-G08", "empty_samples_alert_and_observation_interruption_hold_batch",
               v3g08_empty_alert_and_interrupted_hold)
        record("V3-G08", "recovery_requires_fresh_complete_window_before_expansion",
               v3g08_recovery_fresh_full_window)

        # ------------------------------ EC331 ------------------------------
        def ec331_candidate_version_change_invalidates_old_observation():
            t = fixture["time"]
            old_version, old_digest = "v2.0.1", "sha256:" + "2" * 64
            new_version, new_digest = "v2.0.2", "sha256:" + "3" * 64
            old_controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=old_version, candidate_digest=old_digest)
            old_obs = _make_obs(plan, fixture, "batch1Window", candidate_version=old_version,
                                candidate_digest=old_digest)
            old_receipt = old_controller.observe_batch("batch-1", old_obs, _window_now(t["batch1Window"]))
            assert old_receipt["verdict"] == "PASS"
            new_controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=new_version, candidate_digest=new_digest)
            stale = new_controller.observe_batch("batch-1", old_obs, _window_now(t["batch1Window"]))
            assert stale["verdict"] == "UNKNOWN" and stale["decision"] == "PAUSE"
            assert "CANDIDATE_VERSION_CHANGED_OBSERVATION_INVALID" in stale["reasonCodes"]
            assert "CANDIDATE_DIGEST_CHANGED_OBSERVATION_INVALID" in stale["reasonCodes"]
            count_before = len(new_controller.records)
            denied = new_controller.attempt_expand("batch-2", prior_record=old_receipt)
            assert denied["allowed"] is False and denied["decision"] == "BLOCKED"
            assert "OLD_BATCH_RECORD" in denied["reasonCodes"]
            assert denied["priorRecordAccepted"] is False and denied["stateUnchanged"] is True
            assert len(new_controller.records) == count_before
            # 版本相同但摘要变化同样使旧观察失效。
            digest_controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=new_version, candidate_digest=new_digest)
            same_version_old_digest = _make_obs(plan, fixture, "batch1Window", candidate_version=new_version,
                                                candidate_digest=old_digest)
            digest_stale = digest_controller.observe_batch(
                "batch-1", same_version_old_digest, _window_now(t["batch1Window"]))
            assert digest_stale["verdict"] == "UNKNOWN"
            assert "CANDIDATE_DIGEST_CHANGED_OBSERVATION_INVALID" in digest_stale["reasonCodes"]
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            return {"oldVerdict": old_receipt["verdict"], "staleCodes": stale["reasonCodes"],
                    "oldBatchRecordRejected": denied["reasonCodes"], "digestChangeCodes": digest_stale["reasonCodes"]}

        def ec331_failure_plus_unknown_fail_wins():
            t = fixture["time"]
            candidate_version, candidate_digest = "candidate-v06-ec331", "sha256:" + "4" * 64
            mixed_obs = _make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                  candidate_digest=candidate_digest, business_probe=[1] * 98 + [0] * 2)
            mixed_obs["collector"] = {"connected": False, "missingIntervals": 2, "lastHeartbeatAt": "2027-06-01T00:00:00Z"}
            mixed = COMPAT.evaluate_observation(
                plan, batch_id="batch-1", candidate_version=candidate_version, candidate_digest=candidate_digest,
                observation=mixed_obs, now=_window_now(t["batch1Window"]),
            )
            assert mixed["verdict"] == "FAIL" and mixed["decision"] == "PAUSE"
            assert "BUSINESS_PROBE_FAILED" in mixed["reasonCodes"]
            assert "OBSERVATION_INTERRUPTED" in mixed["reasonCodes"]
            unknown_only = COMPAT.evaluate_observation(
                plan, batch_id="batch-1", candidate_version=candidate_version, candidate_digest=candidate_digest,
                observation=_make_obs(plan, fixture, "batch1Window", candidate_version=candidate_version,
                                      candidate_digest=candidate_digest,
                                      collector={"connected": False, "missingIntervals": 1,
                                                 "lastHeartbeatAt": "2027-06-01T00:00:00Z"}),
                now=_window_now(t["batch1Window"]),
            )
            assert unknown_only["verdict"] == "UNKNOWN"
            version_mixed = _make_obs(plan, fixture, "batch1Window", candidate_version="v1.0.0-old",
                                      candidate_digest=candidate_digest, business_probe=[1] * 98 + [0] * 2)
            version_fail = COMPAT.evaluate_observation(
                plan, batch_id="batch-1", candidate_version=candidate_version, candidate_digest=candidate_digest,
                observation=version_mixed, now=_window_now(t["batch1Window"]),
            )
            assert version_fail["verdict"] == "FAIL"
            assert "CANDIDATE_VERSION_CHANGED_OBSERVATION_INVALID" in version_fail["reasonCodes"]
            assert "BUSINESS_PROBE_FAILED" in version_fail["reasonCodes"]
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            return {"mixedVerdict": mixed["verdict"], "mixedCodes": mixed["reasonCodes"],
                    "unknownOnly": unknown_only["verdict"], "versionMixedVerdict": version_fail["verdict"],
                    "priority": "FAIL > UNKNOWN > PASS"}

        record("EC331", "candidate_version_change_invalidates_old_observation_and_record",
               ec331_candidate_version_change_invalidates_old_observation)
        record("EC331", "failure_and_unknown_together_priority_fail_wins", ec331_failure_plus_unknown_fail_wins)

        # ------------------------------ EC332-V06-01 ------------------------------
        def _ensure_reissue():
            if "reissue" not in state:
                state["reissue"] = COMPAT.reissue_plan_lock(
                    root=ROOT, output_dir=temp_root / "ec332-v06-reissue", now=PLAN_NOW, package=False)
            return state["reissue"]

        def ec332_v06_upgrade():
            reissue = _ensure_reissue()
            new_plan = reissue["planBinding"]
            assert reissue["oldLockUnchanged"] is True
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            assert reissue["parentDigestMatchesOld"] is True
            assert reissue["result"]["parentDigest"] == plan["lockDigest"]
            assert new_plan["lockDigest"] != plan["lockDigest"]
            assert new_plan["lockBatchId"] != plan["lockBatchId"]
            assert new_plan["signatureKeyId"] == independent_key["keyId"]
            assert new_plan["signatureKeyId"] != plan["signatureKeyId"]
            workspace, candidate, expected_api, handwritten_before = _make_upgrade_fixture(temp_root / "ec332-upgrade")
            receipt = COMPAT.rehearse_framework_upgrade(
                candidate, workspace, expected_api, plan_binding=new_plan)
            assert receipt["ok"] is True
            assert receipt["frameworkVersion"] == "0.9.1"
            assert set(receipt["changes"]) == {"generated/client_api.py", "release-lock.json"}
            assert receipt["planBinding"]["lockDigest"] == new_plan["lockDigest"]
            assert receipt["planBinding"]["lockBatchId"] == new_plan["lockBatchId"]
            assert receipt["stateDigestChanged"] is True
            handwritten_after = {p.name: p.read_bytes() for p in workspace.glob("client_*.py")}
            assert handwritten_after == handwritten_before
            assert "new:" in (workspace / "generated" / "client_api.py").read_text(encoding="utf-8")
            assert json.loads((workspace / "release-lock.json").read_text(encoding="utf-8"))["framework_version"] == "0.9.1"
            # 两个测试客户端仍可运行。
            for name in ("client_a.py", "client_b.py"):
                proc = subprocess.run([sys.executable, str(workspace / name)], cwd=str(workspace),
                                      capture_output=True, text=True, timeout=20)
                assert proc.returncode == 0
            state["upgrade_receipt"] = receipt
            return {"oldLockUnchanged": True, "newBatchId": new_plan["lockBatchId"],
                    "parentMatchesOld": True, "signerKeyId": new_plan["signatureKeyId"],
                    "frameworkVersion": receipt["frameworkVersion"], "changes": receipt["changes"],
                    "handwrittenPreserved": True, "clientsRun": 2}

        def ec332_v06_observe():
            reissue = _ensure_reissue()
            new_plan = reissue["planBinding"]
            candidate_version, candidate_digest = "0.1.0-v06-candidate", "sha256:" + "5" * 64
            controller = COMPAT.RehearsalBatchController(
                new_plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            t = fixture["time"]
            obs = _make_obs(new_plan, fixture, "batch2Window", candidate_version=candidate_version,
                            candidate_digest=candidate_digest, now=t["now"],
                            planDigest=new_plan["lockDigest"], business_probe=[1] * 99 + [0] * 1)
            receipt = controller.observe_batch("batch-1", obs, t["now"])
            assert receipt["verdict"] == "PASS" and receipt["decision"] == "EXPAND_ALLOWED"
            assert receipt["planBinding"]["lockDigest"] == new_plan["lockDigest"]
            assert receipt["planBinding"]["lockBatchId"] == new_plan["lockBatchId"]
            assert receipt["planBinding"]["lockDigest"] != plan["lockDigest"]
            assert receipt["candidate"]["version"] == candidate_version
            assert receipt["window"]["seconds"] == 300 and receipt["sampleCount"] == 100
            assert receipt["versionReceipt"]["candidateVersion"] == candidate_version
            expand = controller.attempt_expand("batch-2")
            assert expand["allowed"] is True and expand["decision"] == "EXPAND_ALLOWED"
            state["new_observe_receipt"] = receipt
            return {"newLockDigest": new_plan["lockDigest"], "newBatchId": new_plan["lockBatchId"],
                    "verdict": receipt["verdict"], "windowSeconds": receipt["window"]["seconds"],
                    "sampleCount": receipt["sampleCount"], "expanded": expand["allowed"],
                    "candidateVersion": candidate_version}

        def ec332_v06_old_batch_rejected():
            reissue = _ensure_reissue()
            new_plan = reissue["planBinding"]
            candidate_version, candidate_digest = "0.1.0-v06-candidate", "sha256:" + "5" * 64
            t = fixture["time"]
            old_controller = COMPAT.RehearsalBatchController(
                plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            old_obs = _make_obs(plan, fixture, "batch2Window", candidate_version=candidate_version,
                                candidate_digest=candidate_digest, now=t["now"],
                                planDigest=plan["lockDigest"])
            old_record = old_controller.observe_batch("batch-1", old_obs, t["now"])
            assert old_record["verdict"] == "PASS"
            new_controller = COMPAT.RehearsalBatchController(
                new_plan, candidate_version=candidate_version, candidate_digest=candidate_digest)
            denied = new_controller.attempt_expand("batch-2", prior_record=old_record)
            assert denied["allowed"] is False and denied["decision"] == "BLOCKED"
            assert denied["accepted"] is False and denied["priorRecordAccepted"] is False
            assert "OLD_BATCH_RECORD" in denied["reasonCodes"]
            assert denied["stateUnchanged"] is True and len(new_controller.records) == 0
            # 旧计划绑定的观测输入同样不能在新锁下放行。
            stale_obs = COMPAT.evaluate_observation(
                new_plan, batch_id="batch-1", candidate_version=candidate_version, candidate_digest=candidate_digest,
                observation=old_obs, now=t["now"],
            )
            assert stale_obs["verdict"] == "UNKNOWN" and stale_obs["decision"] == "PAUSE"
            assert "STALE_PLAN_BINDING" in stale_obs["reasonCodes"]
            assert "OLD_BATCH_RECORD" in denied["reasonCodes"]
            # 新锁必须重新观察完整窗口，旧批次记录无法替代。
            fresh_obs = _make_obs(new_plan, fixture, "recoveryWindow", candidate_version=candidate_version,
                                  candidate_digest=candidate_digest, now=t["recoveryNow"],
                                  planDigest=new_plan["lockDigest"])
            fresh = new_controller.observe_batch("batch-1", fresh_obs, t["recoveryNow"])
            assert fresh["verdict"] == "PASS"
            allowed = new_controller.attempt_expand("batch-2")
            assert allowed["allowed"] is True
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            return {"oldBatchRecordRejected": denied["reasonCodes"],
                    "oldPlanObservation": stale_obs["reasonCodes"],
                    "newFreshWindowVerdict": fresh["verdict"], "newFreshWindowAllowed": allowed["allowed"],
                    "recordsCount": len(new_controller.records)}

        record("EC332-V06-01", "upgrade", ec332_v06_upgrade)
        record("EC332-V06-01", "observe", ec332_v06_observe)
        record("EC332-V06-01", "old-batch", ec332_v06_old_batch_rejected)

        # ------------------------------ EC332 ------------------------------
        def ec332_old_lock_immutable_and_signature_binding():
            reissue = _ensure_reissue()
            new_plan = reissue["planBinding"]
            new_lock = D01_LOCK.load_lock_file(Path(reissue["lockPath"]))
            verified = D01_LOCK.verify_signature(new_lock, independent_anchor, now=PLAN_NOW)
            assert verified["keyId"] == independent_key["keyId"]
            code = _expect_error(lambda: D01_LOCK.verify_signature(new_lock, d01_anchor, now=PLAN_NOW),
                                 {"KEY_UNKNOWN"}, "d01_anchor_rejects_v06_new_lock")
            assert new_lock["parentDigest"] == plan["lockDigest"]
            assert new_plan["lockDigest"] == D01_LOCK.lock_digest(new_lock)
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            assert reissue["oldLockFileDigestBefore"] == reissue["oldLockFileDigestAfter"]
            return {"newBatchId": new_plan["lockBatchId"], "parentDigest": new_lock["parentDigest"],
                    "signerKeyId": verified["keyId"], "d01AnchorResult": code,
                    "independentAnchorVerified": True, "oldLockUnchanged": True}

        def ec332_fixture_isolation_and_matrix_guard():
            private_values = [
                json.loads((D03_FIXTURE_DIR / "independent-signer.json").read_text(encoding="utf-8"))["d"],
                json.loads((D03_FIXTURE_DIR / "unauthorized-signer.json").read_text(encoding="utf-8"))["d"],
            ]
            checked = [ROOT / "release/rehearsals/compatibility.py", FIXTURE_PATH,
                       ROOT / "engineering/acceptance/compatibility/README.md"]
            for path in checked:
                text = path.read_text(encoding="utf-8")
                assert "PRIVATE KEY" not in text
                for piece in private_values:
                    assert piece not in text, f"私钥材料泄露到 {path.name}"
            # 夹具中 A/B 同旧版 SDK 与可选新字段保持固定；输出证据已脱敏。
            clients = fixture["clients"]
            assert clients["A"]["sdk"] == clients["B"]["sdk"]
            assert fixture["contract"]["newOptionalField"] == "new_field"
            matrix = COMPAT.build_cross_version_matrix(
                plan, candidate_version="0.1.0-v06-candidate", candidate_digest="sha256:" + "5" * 64,
                decisions=state["decisions"],
            )
            assert matrix["baseline"]["version"] == plan["baselineVersion"]
            assert matrix["candidate"]["contract"] == "v2"
            assert matrix["alternativeRecoveryPaths"]
            assert ENG.find_sensitive_leaks(matrix, extra_secrets=[FAKE_SECRET, FAKE_PHONE]) == []
            assert OLD_LOCK_PATH.read_bytes() == old_lock_bytes_before
            return {"checkedFiles": len(checked), "privateMaterialLeaks": 0,
                    "matrixSanitized": True, "oldLockBytesUnchanged": True}

        record("EC332", "old_lock_immutable_and_independent_signed_new_lock", ec332_old_lock_immutable_and_signature_binding)
        record("EC332", "fixture_isolation_and_sanitized_matrix", ec332_fixture_isolation_and_matrix_guard)

        errors = [
            f"{group}/{name}: {case['detail']}"
            for group, cases in groups.items()
            for name, case in cases.items() if case["status"] != "passed"
        ]
        total_cases = sum(len(cases) for cases in groups.values())
        total_passed = sum(1 for cases in groups.values() for case in cases.values() if case["status"] == "passed")
        ok = not errors and all(groups[key] for key in REQUIRED)
        return {
            "task": "V06",
            "ok": ok,
            "groups": groups,
            "total_passed": total_passed,
            "total_cases": total_cases,
            "errors": errors,
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def main() -> int:
    payload = run_all()
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
