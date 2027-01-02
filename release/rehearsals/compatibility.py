"""V06 兼容发布顺序与回退限制演练引擎。

仅使用 Python 标准库，只读复用 D01 发行锁、D02 升级 CLI 与 D03 观测引擎；
所有演练输入为合成样本，不访问网络、不隐式发布、不修改已签发行锁或进度登记。
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOCK_REL = "build/distribution/release-lock.json"
DEFAULT_ANCHOR_REL = "build/distribution/trust-anchor.json"
DEFAULT_SIGNALS_REL = "platform/runtime/observability/signals.json"
D03_FIXTURE_DIR = ROOT / "engineering" / "checks" / "D03" / "fixtures"
NEW_FIELD = "new_field"
MIGRATION_PHASES = ["expand", "backfill", "verify", "switch_reads", "delayed_shrink"]
RELEASE_ORDER_CHECKPOINTS = ["service_compatible", "consumer_dual_read", "producer_switch", "backfill", "verify", "switch_reads", "delayed_shrink"]

_ENGINE_CACHE: Any = None
_UPGRADE_CACHE: Any = None


class RehearsalError(ValueError):
    """兼容演练拒绝或输入错误，携带稳定错误码与非零退出码。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RehearsalError("MODULE_MISSING", f"无法加载模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _d03_engine():
    global _ENGINE_CACHE
    if _ENGINE_CACHE is None:
        _ENGINE_CACHE = _load_module("hh_v06_d03_engine", ROOT / "platform" / "runtime" / "observability" / "engine.py")
    return _ENGINE_CACHE


def _d01_lock():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engineering.cli.release import lock as release_lock
    return release_lock


def _d02_upgrade():
    global _UPGRADE_CACHE
    if _UPGRADE_CACHE is None:
        _UPGRADE_CACHE = _load_module("hh_v06_d02_upgrade", ROOT / "engineering" / "cli" / "upgrade" / "upgrade.py")
    return _UPGRADE_CACHE


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest_of(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(obj)).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _parse_time(value: str | datetime | None) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value:
        raise RehearsalError("TIME_INVALID", "时间缺失或格式无效")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise RehearsalError("TIME_INVALID", f"时间格式无效: {value}") from exc


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reason(code: str, detail: str = "") -> dict:
    return {"code": code, "detail": detail}


def _reason_codes(reasons: list[dict]) -> list[str]:
    codes: list[str] = []
    for item in reasons:
        code = str(item.get("code", ""))
        if code and code not in codes:
            codes.append(code)
    return codes


def _finalize_receipt(receipt: dict) -> dict:
    """统一脱敏并生成内容摘要，避免证据中出现凭据或请求正文。"""
    receipt.pop("receiptDigest", None)
    engine = _d03_engine()
    cleaned = engine.sanitize_record(receipt)
    cleaned["receiptDigest"] = digest_of(cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# 已签署发行计划绑定与重发（只读上游 D01/D03）
# ---------------------------------------------------------------------------
def plan_binding_from_lock(lock: dict, *, root: Path | str | None = None, trust_anchor_path: Path | str | None = None,
                           lock_path: Path | str | None = None, now: datetime | str | None = None) -> dict:
    root = Path(root).resolve() if root else ROOT
    release_lock = _d01_lock()
    anchor_path = Path(trust_anchor_path) if trust_anchor_path else root / DEFAULT_ANCHOR_REL
    anchor = release_lock.load_trust_anchor(anchor_path)
    signature = release_lock.verify_signature(lock, anchor, now=now)
    plan = lock.get("validationPlan")
    if not isinstance(plan, dict):
        raise RehearsalError("PLAN_INVALID", "发行锁缺少 validationPlan")
    errors = release_lock.validate_plan_fields(plan)
    if errors:
        raise RehearsalError("PLAN_INVALID", "; ".join(errors))
    engine = _d03_engine()
    signals = engine.load_signals(root / DEFAULT_SIGNALS_REL)
    lock_file_digest = lock.get("_lock_file_digest")
    if lock_path is not None and Path(lock_path).is_file():
        lock_file_digest = _sha256_bytes(Path(lock_path).read_bytes())
    if not lock_file_digest:
        lock_file_digest = digest_of(lock)
    return {
        "schemaVersion": "1.0",
        "task": "V06",
        "kind": "HHSignedRehearsalPlanBinding",
        "planId": plan["planId"],
        "ruleDigest": plan["ruleDigest"],
        "lockBatchId": lock["batchId"],
        "lockDigest": release_lock.lock_digest(lock),
        "lockFileDigest": lock_file_digest,
        "baselineVersion": lock["image"]["tag"],
        "baselineDigest": lock["image"]["digest"],
        "targetFingerprint": plan["environment"]["targetFingerprint"],
        "artifacts": {item["name"]: item["digest"] for item in sorted(plan["artifacts"], key=lambda item: item["name"])},
        "observation": copy.deepcopy(plan["observation"]),
        "metrics": copy.deepcopy(plan["metrics"]),
        "alertSource": copy.deepcopy(plan["alertSource"]),
        "alertIds": sorted(str(alert["id"]) for alert in signals.get("alerts", [])),
        "owner": plan["owner"],
        "runbook": copy.deepcopy(plan["runbook"]),
        "recoveryPath": copy.deepcopy(plan["recoveryPath"]),
        "compatibility": copy.deepcopy(plan.get("compatibility", {})),
        "signatureKeyId": signature.get("keyId"),
        "trustAnchorId": anchor.get("anchorId"),
        "lockPath": str(Path(lock_path).resolve()) if lock_path is not None else None,
    }


def load_plan_binding(*, root: Path | str | None = None, lock_path: Path | str | None = None,
                      trust_anchor_path: Path | str | None = None, now: datetime | str | None = None) -> dict:
    root = Path(root).resolve() if root else ROOT
    release_lock = _d01_lock()
    path = Path(lock_path) if lock_path else root / DEFAULT_LOCK_REL
    lock = release_lock.load_lock_file(path)
    return plan_binding_from_lock(lock, root=root, trust_anchor_path=trust_anchor_path, lock_path=path, now=now)


def reissue_plan_lock(*, root: Path | str | None = None, output_dir: Path | str, now: datetime | str | None = None,
                      changed_bytes: bytes | None = None, sign_key_path: Path | str | None = None,
                      trust_anchor_path: Path | str | None = None, package: bool = False) -> dict:
    """观测制品变化时通过 D03 既有重发工具生成新签署锁，旧锁字节保持不变。"""
    root = Path(root).resolve() if root else ROOT
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    engine = _d03_engine()
    signals = engine.load_signals(root / DEFAULT_SIGNALS_REL)
    if changed_bytes is None:
        changed = copy.deepcopy(signals)
        current_version = str(changed.get("observabilityArtifact", {}).get("version", "0.1.0"))
        changed["observabilityArtifact"]["version"] = current_version + "-v06-reissue"
        changed["observabilityArtifact"]["description"] = (
            str(changed["observabilityArtifact"].get("description", "")) + "（V06 EC332 合成重发夹具）"
        )
        changed_bytes = (json.dumps(changed, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    key_path = Path(sign_key_path) if sign_key_path else D03_FIXTURE_DIR / "independent-signer.json"
    anchor_path = Path(trust_anchor_path) if trust_anchor_path else D03_FIXTURE_DIR / "trust-anchor-independent.json"
    sign_key = json.loads(key_path.read_text(encoding="utf-8"))
    old_lock_path = root / DEFAULT_LOCK_REL
    old_lock_bytes = old_lock_path.read_bytes()
    output_lock = output_dir / "release-lock.json"
    try:
        result = engine.reissue_observation_artifact(
            root=root,
            signals_path=root / DEFAULT_SIGNALS_REL,
            changed_bytes=changed_bytes,
            previous_lock_path=old_lock_path,
            output_lock_path=output_lock,
            sign_key=sign_key,
            signer_identity="independent-signer@v06.fixture",
            signer_role="independent_release_signer",
            submitter_identity="release-engineer@v06.fixture",
            submitter_role="release_engineer",
            trust_anchor_path=anchor_path,
            package_output_dir=(output_dir / "package" if package else None),
            signals=signals,
            now=now,
        )
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", "REISSUE_FAILED")
        message = getattr(exc, "message", str(exc))
        raise RehearsalError(code, message) from exc
    release_lock = _d01_lock()
    new_lock = release_lock.load_lock_file(output_lock)
    binding = plan_binding_from_lock(new_lock, root=root, trust_anchor_path=anchor_path, lock_path=output_lock, now=now)
    old_bytes_after = old_lock_path.read_bytes()
    if old_bytes_after != old_lock_bytes:
        raise RehearsalError("OLD_LOCK_MODIFIED", "重发期间旧发行锁字节发生变化")
    return {
        "kind": "HHPlanReissueResult",
        "task": "V06",
        "result": result,
        "lockPath": str(output_lock.resolve()),
        "planBinding": binding,
        "oldLockFileDigestBefore": _sha256_bytes(old_lock_bytes),
        "oldLockFileDigestAfter": _sha256_bytes(old_bytes_after),
        "oldLockUnchanged": True,
        "parentDigestMatchesOld": result.get("parentDigest") == result.get("previousLockDigest"),
        "changedArtifactDigest": _sha256_bytes(changed_bytes),
    }


# ---------------------------------------------------------------------------
# 消息契约服务、双读与可选字段回填/收缩
# ---------------------------------------------------------------------------
class MessageContractService:
    """合成消息/资源契约服务：兼容 v1 旧请求与 v2 新请求；旧端省略新字段不覆盖新值。"""

    def __init__(self, service_contract: str = "v2_compatible", records: dict | None = None):
        if service_contract not in {"v1", "v2_compatible", "v2_only"}:
            raise RehearsalError("CONTRACT_INVALID", f"未知服务契约: {service_contract}")
        self.service_contract = service_contract
        self.records: dict[str, dict] = copy.deepcopy(records or {})
        self.call_log: list[dict] = []

    def _supported_client_contracts(self) -> set[str]:
        if self.service_contract == "v1":
            return {"v1"}
        if self.service_contract == "v2_compatible":
            return {"v1", "v2"}
        return {"v2"}

    def _response(self, record: dict, client_contract: str) -> dict:
        response = copy.deepcopy(record)
        if client_contract == "v1":
            response.pop(NEW_FIELD, None)
        return response

    def handle(self, client: dict, request: dict, *, at: str | None = None) -> dict:
        client_id = str(client.get("clientId", client.get("client_id", "unknown")))
        client_contract = str(client.get("contract", "v1"))
        request_contract = str(request.get("contract", client_contract))
        operation = str(request.get("op", "update"))
        record_id = str(request.get("id", ""))
        fields = copy.deepcopy(request.get("fields") or {})
        base_log = {
            "clientId": client_id,
            "sdk": client.get("sdk"),
            "mode": client.get("mode", "single"),
            "clientContract": client_contract,
            "requestContract": request_contract,
            "op": operation,
            "id": record_id,
            "at": at,
        }
        if client_contract not in self._supported_client_contracts() or request_contract not in self._supported_client_contracts():
            result = {"ok": False, "code": "SERVICE_NOT_COMPATIBLE", "reason": "SERVICE_NOT_COMPATIBLE",
                      "clientContract": client_contract, "serviceContract": self.service_contract}
            self.call_log.append({**base_log, "result": "rejected", "reason": "SERVICE_NOT_COMPATIBLE"})
            return result
        if client_contract == "v1" and NEW_FIELD in fields:
            result = {"ok": False, "code": "OLD_CLIENT_NEW_FIELD_FORBIDDEN",
                      "reason": "OLD_CLIENT_NEW_FIELD_FORBIDDEN"}
            self.call_log.append({**base_log, "result": "rejected", "reason": "OLD_CLIENT_NEW_FIELD_FORBIDDEN"})
            return result
        if operation == "read":
            if record_id not in self.records:
                result = {"ok": False, "code": "NOT_FOUND", "reason": "NOT_FOUND"}
                self.call_log.append({**base_log, "result": "rejected", "reason": "NOT_FOUND"})
                return result
            result = {"ok": True, "record": self._response(self.records[record_id], client_contract),
                      "contract": client_contract, "serviceContract": self.service_contract}
            self.call_log.append({**base_log, "result": "ok", "reason": "OK"})
            return result
        if operation not in {"create", "update"}:
            result = {"ok": False, "code": "OPERATION_INVALID", "reason": "OPERATION_INVALID"}
            self.call_log.append({**base_log, "result": "rejected", "reason": "OPERATION_INVALID"})
            return result
        if operation == "update" and record_id not in self.records:
            result = {"ok": False, "code": "NOT_FOUND", "reason": "NOT_FOUND"}
            self.call_log.append({**base_log, "result": "rejected", "reason": "NOT_FOUND"})
            return result
        existing = copy.deepcopy(self.records.get(record_id, {}))
        for key, value in fields.items():
            if key == NEW_FIELD:
                continue
            existing[key] = value
        # 关键兼容语义：只有 v2 客户端显式提交 new_field 才改变新值；旧端省略或 v1 请求保持原值。
        if client_contract == "v2" and NEW_FIELD in fields:
            existing[NEW_FIELD] = fields[NEW_FIELD]
        self.records[record_id] = existing
        result = {"ok": True, "record": self._response(existing, client_contract),
                  "contract": client_contract, "serviceContract": self.service_contract}
        self.call_log.append({**base_log, "result": "ok", "reason": "OK"})
        return result

    def snapshot(self) -> dict:
        return {"serviceContract": self.service_contract, "records": copy.deepcopy(self.records),
                "callCount": len(self.call_log), "stateDigest": digest_of(self.records)}


def dual_read_messages(messages: list[dict], *, dual_read_enabled: bool) -> dict:
    """消费者双读：开启后同时解析旧/新消息格式，未开启前拒绝新格式。"""
    if not dual_read_enabled:
        return {"ok": False, "code": "CONSUMER_NOT_DUAL_READ", "parsed": {"v1": 0, "v2": 0},
                "rejected": [m.get("messageId") for m in messages]}
    parsed = {"v1": 0, "v2": 0}
    results: list[dict] = []
    for message in messages:
        fmt = message.get("format")
        if fmt not in parsed:
            return {"ok": False, "code": "MESSAGE_FORMAT_UNKNOWN", "parsed": parsed, "rejected": [message.get("messageId")]}
        parsed[fmt] += 1
        payload = message.get("payload") or {}
        results.append({"messageId": message.get("messageId"), "format": fmt, "parsedFields": sorted(payload)})
    return {"ok": True, "parsed": parsed, "results": results, "dualReadEnabled": True}


class OptionalFieldBackfill:
    """可选字段扩展、回填（可追溯位置/断点续跑）、核对、切读与延后收缩限制。"""

    def __init__(self, records: dict, *, batch_size: int = 2, source_field: str = "legacy_value",
                 target_field: str = NEW_FIELD):
        if batch_size <= 0:
            raise RehearsalError("BATCH_SIZE_INVALID", "batch_size 必须为正整数")
        self.ids = sorted(records)
        self.records = copy.deepcopy(records)
        self.batch_size = int(batch_size)
        self.source_field = source_field
        self.target_field = target_field
        self.checkpoint = 0
        self.receipts: list[dict] = []
        self.phase = "INITIAL"
        self.verify_receipt: dict | None = None
        self.reads_switched = False
        self.shrunk = False
        self.shrink_attempts: list[dict] = []

    def expand(self) -> dict:
        self.phase = "EXPAND"
        receipt = {
            "kind": "HHSchemaExpandReceipt",
            "phase": "EXPAND",
            "optional": True,
            "targetField": self.target_field,
            "total": len(self.ids),
            "checkpoint": self.checkpoint,
            "migrationRef": "expand:new_field",
        }
        receipt["receiptDigest"] = digest_of(receipt)
        return receipt

    def run_next_batch(self) -> dict:
        if self.phase not in {"EXPAND", "BACKFILL"}:
            raise RehearsalError("PHASE_INVALID", f"当前阶段 {self.phase} 不允许回填")
        if self.checkpoint >= len(self.ids):
            receipt = {
                "kind": "HHBackfillBatchReceipt",
                "batchId": len(self.receipts) + 1,
                "phase": "BACKFILL",
                "fromPosition": self.checkpoint,
                "toPosition": self.checkpoint,
                "processedIds": [],
                "skippedIds": [],
                "total": len(self.ids),
                "checkpoint": self.checkpoint,
                "remaining": 0,
                "idempotent": True,
                "migrationRef": f"backfill:{self.checkpoint}-{self.checkpoint}",
            }
            receipt["receiptDigest"] = digest_of(receipt)
            return receipt
        start_index = self.checkpoint
        end_index = min(len(self.ids), start_index + self.batch_size)
        processed: list[str] = []
        skipped: list[str] = []
        for idx in range(start_index, end_index):
            rid = self.ids[idx]
            record = self.records[rid]
            if record.get(self.target_field) is not None:
                # 已有新值（新客户端写入）不得被回填覆盖。
                skipped.append(rid)
                continue
            if self.source_field in record:
                record[self.target_field] = record[self.source_field]
                processed.append(rid)
            else:
                skipped.append(rid)
        self.checkpoint = end_index
        self.phase = "BACKFILL"
        receipt = {
            "kind": "HHBackfillBatchReceipt",
            "batchId": len(self.receipts) + 1,
            "phase": "BACKFILL",
            "fromPosition": start_index + 1,
            "toPosition": end_index,
            "processedIds": processed,
            "skippedIds": skipped,
            "total": len(self.ids),
            "checkpoint": self.checkpoint,
            "remaining": len(self.ids) - self.checkpoint,
            "cursor": f"position:{self.checkpoint}",
            "migrationRef": f"backfill:{start_index + 1}-{end_index}",
            "idempotent": False,
        }
        receipt["receiptDigest"] = digest_of(receipt)
        self.receipts.append(receipt)
        return receipt

    def run_all_batches(self, *, max_batches: int = 1000) -> list[dict]:
        batches: list[dict] = []
        while self.checkpoint < len(self.ids) and len(batches) < max_batches:
            batches.append(self.run_next_batch())
        return batches

    def verify(self) -> dict:
        if self.checkpoint < len(self.ids):
            raise RehearsalError("BACKFILL_INCOMPLETE", f"回填未完成，checkpoint={self.checkpoint}/{len(self.ids)}")
        mismatches: list[dict] = []
        for rid in self.ids:
            record = self.records[rid]
            if self.target_field not in record or record.get(self.target_field) is None:
                mismatches.append({"id": rid, "reason": "TARGET_FIELD_MISSING"})
                continue
            source = record.get(self.source_field)
            if source is not None and record[self.target_field] != source:
                mismatches.append({"id": rid, "reason": "TARGET_SOURCE_MISMATCH"})
        passed = not mismatches
        receipt = {
            "kind": "HHBackfillVerifyReceipt",
            "phase": "VERIFY",
            "passed": passed,
            "checked": len(self.ids),
            "mismatches": mismatches,
            "recordsDigest": digest_of(self.records),
            "checkpoint": self.checkpoint,
        }
        receipt["receiptDigest"] = digest_of(receipt)
        self.verify_receipt = receipt
        if passed:
            self.phase = "VERIFY"
        return receipt

    def switch_reads(self) -> dict:
        if not self.verify_receipt or not self.verify_receipt.get("passed"):
            raise RehearsalError("VERIFY_NOT_PASSED", "回填核对未通过前禁止切读")
        self.reads_switched = True
        self.phase = "SWITCH_READS"
        receipt = {
            "kind": "HHSwitchReadsReceipt",
            "phase": "SWITCH_READS",
            "readsSwitched": True,
            "targetField": self.target_field,
            "checkpoint": self.checkpoint,
        }
        receipt["receiptDigest"] = digest_of(receipt)
        return receipt

    def attempt_shrink(self, state: dict) -> dict:
        """回退窗口未关、旧客户端/旧作业/未重放消息仍存在时拒绝删列；拒绝不改状态。"""
        blockers: list[dict] = []
        if self.checkpoint < len(self.ids):
            blockers.append(_reason("BACKFILL_INCOMPLETE", "回填尚未到达最终迁移位置"))
        if not self.verify_receipt or not self.verify_receipt.get("passed"):
            blockers.append(_reason("VERIFY_NOT_PASSED", "回填核对未通过"))
        if not self.reads_switched:
            blockers.append(_reason("READS_NOT_SWITCHED", "尚未切换读取新字段"))
        if state.get("consumer_dual_read") is not True:
            blockers.append(_reason("CONSUMER_NOT_DUAL_READ", "消费者尚未双读旧新契约"))
        if int(state.get("active_old_clients", 0)) > 0:
            blockers.append(_reason("OLD_CLIENTS_ACTIVE", "仍有活跃旧客户端"))
        if int(state.get("active_old_jobs", 0)) > 0:
            blockers.append(_reason("OLD_JOBS_ACTIVE", "仍有旧作业未排空"))
        if int(state.get("unreplayed_messages", 0)) > 0:
            blockers.append(_reason("UNREPLAYED_MESSAGES", "仍有未重放消息"))
        rollback_open = bool(state.get("rollback_window_open"))
        rollback_end = state.get("rollback_window_end")
        now = state.get("now")
        if rollback_end is None or now is None:
            rollback_open = True
            blockers.append(_reason("ROLLBACK_WINDOW_OPEN", "缺少回退窗口或当前时间，按未关闭处理"))
        else:
            try:
                closed = _parse_time(now) >= _parse_time(rollback_end)
            except RehearsalError:
                closed = False
            if rollback_open or not closed:
                if not any(item["code"] == "ROLLBACK_WINDOW_OPEN" for item in blockers):
                    blockers.append(_reason("ROLLBACK_WINDOW_OPEN", "回退窗口尚未关闭"))
        allowed = not blockers
        decision = "ALLOWED" if allowed else "BLOCKED"
        receipt = {
            "kind": "HHShrinkDecisionReceipt",
            "task": "V06",
            "decision": decision,
            "allowed": allowed,
            "reasons": blockers,
            "reasonCodes": _reason_codes(blockers),
            "stateUnchanged": not allowed,
            "shrunk": bool(allowed),
            "checkedAt": now,
            "migrationPosition": {"checkpoint": self.checkpoint, "total": len(self.ids)},
            "recoveryPaths": [
                {"option": "WAIT_AND_DRAIN", "action": "wait_rollback_window_and_drain",
                 "steps": ["排空旧客户端与旧作业", "重放全部消息", "关闭回退窗口后重新评估收缩"]},
                {"option": "KEEP_COMPATIBLE_SCHEMA", "action": "keep_previous_contract",
                 "steps": ["保持可选列与双读兼容", "延后收缩", "继续观察"]},
            ],
        }
        receipt = _finalize_receipt(receipt)
        self.shrink_attempts.append(receipt)
        return receipt

    def shrink(self, state: dict) -> dict:
        decision = self.attempt_shrink(state)
        if decision["allowed"]:
            self.shrunk = True
            self.phase = "SHRUNK"
        return decision


def evaluate_contract_order(checkpoint: str, state: dict) -> dict:
    """发布顺序检查点：服务先兼容 → 消费者双读 → 生产者切换 → 回填/核对/切读/延后收缩。"""
    if checkpoint not in RELEASE_ORDER_CHECKPOINTS:
        raise RehearsalError("CHECKPOINT_INVALID", f"未知检查点: {checkpoint}")
    reasons: list[dict] = []
    service_ok = state.get("service_contract") == "v2_compatible" or state.get("service_supports_old_and_new") is True
    dual_read = state.get("consumer_dual_read") is True
    dual_observed = state.get("dual_read_observed") is True or (
        isinstance(state.get("dual_read_observation"), dict) and state["dual_read_observation"].get("passed") is True
    )
    if checkpoint in {"service_compatible", "consumer_dual_read", "producer_switch"}:
        if not service_ok:
            reasons.append(_reason("SERVICE_NOT_COMPATIBLE", "服务尚未兼容旧新请求"))
        if checkpoint == "consumer_dual_read" and not dual_read:
            reasons.append(_reason("CONSUMER_DUAL_READ_MISSING", "消费者尚未部署双读"))
        if checkpoint == "producer_switch":
            if not dual_read:
                reasons.append(_reason("CONSUMER_NOT_DUAL_READ", "消费者未双读前禁止生产者切换新格式"))
            if not dual_observed:
                reasons.append(_reason("DUAL_READ_NOT_OBSERVED", "缺少双读观察通过证据"))
    elif checkpoint == "backfill":
        if not service_ok:
            reasons.append(_reason("SERVICE_NOT_COMPATIBLE", "服务尚未兼容旧新请求"))
        if not dual_read:
            reasons.append(_reason("CONSUMER_NOT_DUAL_READ", "消费者尚未双读"))
        if "backfill_complete" in state and state.get("backfill_complete") is not True:
            reasons.append(_reason("BACKFILL_INCOMPLETE", "回填未完成"))
    elif checkpoint == "verify":
        if state.get("verify_passed") is not True:
            reasons.append(_reason("VERIFY_NOT_PASSED", "回填核对未通过"))
    elif checkpoint == "switch_reads":
        if state.get("verify_passed") is not True:
            reasons.append(_reason("VERIFY_NOT_PASSED", "回填核对未通过前禁止切读"))
    elif checkpoint == "delayed_shrink":
        if state.get("consumer_dual_read") is not True:
            reasons.append(_reason("CONSUMER_NOT_DUAL_READ", "消费者尚未双读"))
        if state.get("reads_switched") is not True:
            reasons.append(_reason("READS_NOT_SWITCHED", "尚未切换读取"))
        if state.get("verify_passed") is not True:
            reasons.append(_reason("VERIFY_NOT_PASSED", "核对未通过"))
        if int(state.get("active_old_clients", 0)) > 0:
            reasons.append(_reason("OLD_CLIENTS_ACTIVE", "仍有活跃旧客户端"))
        if int(state.get("active_old_jobs", 0)) > 0:
            reasons.append(_reason("OLD_JOBS_ACTIVE", "仍有旧作业"))
        if int(state.get("unreplayed_messages", 0)) > 0:
            reasons.append(_reason("UNREPLAYED_MESSAGES", "仍有未重放消息"))
        rollback_end = state.get("rollback_window_end")
        now = state.get("now")
        try:
            rollback_closed = (not state.get("rollback_window_open")) and rollback_end is not None and now is not None and _parse_time(now) >= _parse_time(rollback_end)
        except RehearsalError:
            rollback_closed = False
        if not rollback_closed:
            reasons.append(_reason("ROLLBACK_WINDOW_OPEN", "回退窗口未关闭"))
    allowed = not reasons
    order = RELEASE_ORDER_CHECKPOINTS.index(checkpoint)
    next_checkpoint = RELEASE_ORDER_CHECKPOINTS[order + 1] if order + 1 < len(RELEASE_ORDER_CHECKPOINTS) else None
    result = {
        "kind": "HHReleaseOrderDecision",
        "task": "V06",
        "checkpoint": checkpoint,
        "decision": "ALLOWED" if allowed else "BLOCKED",
        "allowed": allowed,
        "reasons": reasons,
        "reasonCodes": _reason_codes(reasons),
        "nextCheckpoint": next_checkpoint if allowed else checkpoint,
        "stateUnchanged": True,
        "recoveryPaths": [
            {"option": "KEEP_COMPATIBLE_ORDER", "steps": ["保持服务兼容旧请求", "消费者双读并观察", "再切换生产者"]},
            {"option": "ROLLBACK_TO_COMPATIBLE_PROVIDER", "steps": ["保留旧实例", "关闭新特性", "重新按顺序推进"]},
        ] if not allowed else [],
    }
    return _finalize_receipt(result)


# ---------------------------------------------------------------------------
# V3-D03：不兼容降级阻断、调用方清单与替代恢复路径
# ---------------------------------------------------------------------------
def evaluate_downgrade(state: dict) -> dict:
    """新客户端仍使用新契约时阻止提供方降级，列出调用方与替代恢复路径。"""
    provider = str(state.get("provider_contract", "v2"))
    target = str(state.get("target_provider_contract", "v1"))
    new_contract = str(state.get("new_contract", "v2"))
    callers = state.get("callers") or []
    active_new = []
    for caller in callers:
        if not isinstance(caller, dict):
            continue
        if str(caller.get("contract")) == new_contract and caller.get("active") is True and int(caller.get("calls", 0)) > 0:
            active_new.append({
                "callerId": caller.get("callerId", caller.get("caller_id")),
                "app": caller.get("app"),
                "contract": caller.get("contract"),
                "activeCalls": int(caller.get("calls", 0)),
                "lastSeen": caller.get("lastSeen", caller.get("last_seen")),
            })
    blocked = target != provider and bool(active_new)
    reasons: list[dict] = []
    if blocked:
        reasons.append(_reason("NEW_CONTRACT_CALLERS_ACTIVE", "仍有新客户端使用新契约，禁止不兼容降级"))
    recovery_paths = [
        {"option": "DISABLE_NEW_FEATURE", "action": "disable_new_feature",
         "steps": ["关闭新契约功能开关", "确认新契约调用方无活跃调用", "重新评估降级"]},
        {"option": "FORWARD_FIX", "action": "forward_fix",
         "steps": ["保留新契约提供方", "使用向前修复补丁替代降级", "重新观察完整窗口并记录"]},
    ] if blocked else []
    result = {
        "kind": "HHDowngradeDecision",
        "task": "V06",
        "scenario": "V3-D03",
        "providerContract": provider,
        "targetProviderContract": target,
        "newContract": new_contract,
        "decision": "BLOCKED" if blocked else "ALLOWED",
        "allowed": not blocked,
        "reason": "NEW_CONTRACT_CALLERS_ACTIVE" if blocked else "NO_ACTIVE_NEW_CONTRACT_CALLERS",
        "reasons": reasons,
        "reasonCodes": _reason_codes(reasons),
        "callEvidence": active_new,
        "callerCount": len(active_new),
        "recoveryPaths": recovery_paths,
        "stateUnchanged": True,
        "blocking": blocked,
    }
    return _finalize_receipt(result)


def build_downgrade_recovery(block_result: dict, *, resolution: str, state_after: dict, recovered_at: str) -> dict:
    """根据阻断回执与恢复动作生成恢复记录；关闭新特性后重新评估，向前修复仅记录路径。"""
    if block_result.get("kind") != "HHDowngradeDecision" or block_result.get("decision") != "BLOCKED":
        raise RehearsalError("DOWNGRADE_BLOCK_REQUIRED", "需要已阻断的降级回执")
    if resolution not in {"disable_new_feature", "forward_fix"}:
        raise RehearsalError("RECOVERY_RESOLUTION_INVALID", f"未知恢复方式: {resolution}")
    retry = None
    if resolution == "disable_new_feature":
        retry = evaluate_downgrade(state_after)
        recovered = bool(retry.get("allowed"))
        if not recovered:
            recovered = False
    else:
        recovered = True
    record = {
        "kind": "HHDowngradeRecoveryRecord",
        "task": "V06",
        "scenario": "V3-D03",
        "blockReceiptDigest": block_result.get("receiptDigest"),
        "rejectionReason": block_result.get("reason"),
        "callerCountAtBlock": block_result.get("callerCount"),
        "resolution": resolution,
        "recovered": recovered,
        "recordedAt": recovered_at,
        "retryDecision": retry,
        "recoveryPath": next((p for p in block_result.get("recoveryPaths", []) if p.get("action") == resolution), None),
    }
    return _finalize_receipt(record)


# ---------------------------------------------------------------------------
# 已签署计划的观测评估、分批暂停/恢复与规则观察
# ---------------------------------------------------------------------------
def _threshold_from_plan(plan_binding: dict) -> tuple[str, float] | None:
    metric = next((m for m in plan_binding.get("metrics", []) if m.get("name") == "login_success_rate"), None)
    if not metric or not isinstance(metric.get("threshold"), dict):
        return None
    return str(metric["threshold"].get("operator")), float(metric["threshold"].get("value"))


def evaluate_observation(plan_binding: dict, *, batch_id: str, candidate_version: str, candidate_digest: str,
                         observation: dict, now: str | datetime) -> dict:
    """按已签署计划评估一个候选批次完整窗口：FAIL > UNKNOWN > PASS，保留版本/窗口/样本与回执。"""
    if not isinstance(observation, dict):
        raise RehearsalError("OBSERVATION_INVALID", "观测输入必须是对象")
    engine = _d03_engine()
    policy = plan_binding.get("observation") or {}
    window_seconds = float(policy.get("windowSeconds", 300))
    sampling = float(policy.get("samplingIntervalSeconds", 15))
    min_samples = int(policy.get("minimumSamples", 10))
    freshness = float(policy.get("dataFreshnessSeconds", 30))
    now_dt = _parse_time(now)
    fails: list[dict] = []
    unknowns: list[dict] = []

    def fail(code: str, detail: str) -> None:
        fails.append(_reason(code, detail))

    def unknown(code: str, detail: str) -> None:
        unknowns.append(_reason(code, detail))

    window = observation.get("window") if isinstance(observation.get("window"), dict) else {}
    window_start = window_end = None
    try:
        window_start = _parse_time(window.get("start"))
        window_end = _parse_time(window.get("end"))
    except RehearsalError:
        unknown("INVALID_WINDOW", "观测窗口缺失或时间无效")
    observed_version = observation.get("version", observation.get("candidateVersion"))
    if observed_version is None or str(observed_version) == "":
        unknown("MISSING_VERSION_EVIDENCE", "观测输入缺少目标版本")
    elif str(observed_version) != str(candidate_version):
        unknown("CANDIDATE_VERSION_CHANGED_OBSERVATION_INVALID", "候选版本变化后旧观察失效")
    observed_digest = observation.get("candidateDigest", observation.get("candidate_digest"))
    if observed_digest is not None and str(observed_digest) != str(candidate_digest):
        unknown("CANDIDATE_DIGEST_CHANGED_OBSERVATION_INVALID", "候选制品摘要变化的旧观察失效")
    observed_plan = observation.get("planDigest", observation.get("planBindingDigest"))
    if observed_plan is not None and str(observed_plan) != str(plan_binding.get("lockDigest")):
        unknown("STALE_PLAN_BINDING", "观察绑定的发行计划与当前新锁不一致")

    if window_start is not None and window_end is not None:
        duration = (window_end - window_start).total_seconds()
        if duration <= 0:
            unknown("EMPTY_WINDOW", "观测窗口为空")
        elif duration < window_seconds:
            unknown("WINDOW_TOO_SHORT", "观测窗口短于计划要求")
        if window_end > now_dt:
            unknown("INVALID_WINDOW", "观测窗口尚未结束")
        elif (now_dt - window_end).total_seconds() > freshness:
            unknown("STALE_EVIDENCE", "观测窗口超过数据新鲜度")
    else:
        duration = 0.0

    sample_count_raw = observation.get("sample_count", observation.get("sampleCount"))
    if sample_count_raw is None:
        if isinstance(observation.get("samples"), int) and not isinstance(observation.get("samples"), bool):
            sample_count_raw = observation.get("samples")
        elif isinstance(observation.get("samples"), list):
            sample_count_raw = len(observation.get("samples"))
    sample_count: int | None = None
    if sample_count_raw is None:
        unknown("MISSING_SAMPLE_EVIDENCE", "缺少样本数证据")
    elif isinstance(sample_count_raw, bool) or not isinstance(sample_count_raw, int) or sample_count_raw < 0:
        unknown("INVALID_SAMPLE", "样本数无效")
    else:
        sample_count = sample_count_raw
        if sample_count == 0:
            unknown("ZERO_TRAFFIC", "零流量无有效样本")
        elif sample_count < min_samples:
            unknown("INSUFFICIENT_SAMPLES", f"样本不足: {sample_count} < {min_samples}")

    ready_value = observation.get("ready")
    readiness_values = observation.get("readiness")
    if ready_value is None:
        if isinstance(readiness_values, bool):
            ready_value = readiness_values
        elif isinstance(readiness_values, list) and readiness_values:
            ready_value = all(bool(v) for v in readiness_values)
    if ready_value is None:
        unknown("MISSING_READINESS", "缺少就绪证据")
    elif ready_value is not True:
        fail("READINESS_FAILED", "候选实例未就绪")
    if isinstance(readiness_values, list) and any(not bool(v) for v in readiness_values):
        fail("READINESS_FAILED", "就绪样本存在失败")

    success_rate: float | None = None
    probe = observation.get("business_probe")
    if isinstance(probe, list):
        if not probe:
            unknown("MISSING_BUSINESS_PROBE", "业务探测样本为空")
        else:
            valid_probe: list[float] = []
            invalid_probe = False
            for value in probe:
                if isinstance(value, bool):
                    valid_probe.append(1.0 if value else 0.0)
                elif isinstance(value, (int, float)) and value in (0, 1, 0.0, 1.0):
                    valid_probe.append(float(value))
                else:
                    invalid_probe = True
            if invalid_probe:
                unknown("INVALID_SAMPLE", "业务探测样本必须为 0/1")
            else:
                success_rate = sum(1 for value in valid_probe if value >= 1.0) / len(valid_probe)
                if len(valid_probe) < min_samples:
                    unknown("INSUFFICIENT_SAMPLES", f"业务探测样本不足: {len(valid_probe)} < {min_samples}")
    elif "business_success_rate" in observation and observation["business_success_rate"] is not None:
        raw_rate = observation["business_success_rate"]
        if isinstance(raw_rate, bool) or not isinstance(raw_rate, (int, float)) or not (0 <= raw_rate <= 1):
            unknown("INVALID_MEASUREMENT", "业务成功率无效")
        else:
            success_rate = float(raw_rate)
    else:
        unknown("MISSING_BUSINESS_PROBE", "缺少业务探测成功率证据")

    threshold = _threshold_from_plan(plan_binding)
    if success_rate is not None and threshold is not None:
        operator, threshold_value = threshold
        passed = {
            ">=": success_rate >= threshold_value,
            "<=": success_rate <= threshold_value,
            ">": success_rate > threshold_value,
            "<": success_rate < threshold_value,
            "==": success_rate == threshold_value,
        }.get(operator, False)
        if not passed:
            fail("BUSINESS_PROBE_FAILED", f"业务探测成功率 {success_rate:.6f} 低于计划阈值 {operator}{threshold_value}")
            fail("THRESHOLD_BREACH", f"阈值未满足: {operator}{threshold_value}")

    collector = observation.get("collector")
    if not isinstance(collector, dict):
        unknown("MISSING_COLLECTOR_EVIDENCE", "缺少采集器连接证据")
    else:
        heartbeat_ok = False
        if collector.get("connected") is not True:
            unknown("OBSERVATION_INTERRUPTED", "观测采集中断：采集器未连接")
            unknown("COLLECTION_DISCONNECTED", "采集器未连接")
        missing_intervals = collector.get("missingIntervals")
        if isinstance(missing_intervals, bool) or not isinstance(missing_intervals, int) or missing_intervals != 0:
            unknown("OBSERVATION_INTERRUPTED", "观测采集中断：存在缺失区间")
            unknown("COLLECTION_DISCONNECTED", "采集区间缺失")
        heartbeat = collector.get("lastHeartbeatAt")
        if isinstance(heartbeat, str) and heartbeat:
            try:
                heartbeat_ok = (now_dt - _parse_time(heartbeat)).total_seconds() <= sampling * 2
            except RehearsalError:
                heartbeat_ok = False
        if not heartbeat_ok:
            unknown("OBSERVATION_INTERRUPTED", "观测采集中断：心跳缺失或过期")
            unknown("COLLECTION_DISCONNECTED", "采集心跳异常")

    alerts = observation.get("alerts")
    firing_alerts: list[str] = []
    resolved_alerts: list[str] = []
    if not isinstance(alerts, list):
        unknown("MISSING_ALERT_EVIDENCE", "缺少告警证据")
    else:
        known_alerts = set(plan_binding.get("alertIds", []))
        blocking = bool((plan_binding.get("alertSource") or {}).get("blocking"))
        for alert in alerts:
            if not isinstance(alert, dict) or not alert.get("id") or (known_alerts and alert.get("id") not in known_alerts):
                unknown("INVALID_ALERT", "告警证据格式无效或未登记")
                continue
            if alert.get("state") == "firing":
                firing_alerts.append(str(alert.get("id")))
                if blocking:
                    fail("ALERT_FIRING", f"阻断告警触发: {alert.get('id')}")
            elif alert.get("state") == "resolved":
                resolved_alerts.append(str(alert.get("id")))
            else:
                unknown("INVALID_ALERT", "告警状态无效")

    error_rate = observation.get("error_rate")
    if error_rate is not None and (isinstance(error_rate, bool) or not isinstance(error_rate, (int, float)) or not (0 <= error_rate <= 1)):
        unknown("INVALID_MEASUREMENT", "错误率越界或格式无效")
    latency = observation.get("latency_ms")
    if latency is not None and (isinstance(latency, bool) or not isinstance(latency, (int, float)) or latency < 0):
        unknown("INVALID_MEASUREMENT", "延迟样本无效")

    if fails:
        verdict = "FAIL"
        reasons = fails + unknowns
    elif unknowns:
        verdict = "UNKNOWN"
        reasons = unknowns
    else:
        verdict = "PASS"
        reasons = []
    decision = "EXPAND_ALLOWED" if verdict == "PASS" else "PAUSE"
    receipt = {
        "schemaVersion": "1.0",
        "task": "V06",
        "kind": "HHCompatibilityBatchReceipt",
        "batchId": batch_id,
        "planBinding": {
            "planId": plan_binding.get("planId"),
            "ruleDigest": plan_binding.get("ruleDigest"),
            "lockBatchId": plan_binding.get("lockBatchId"),
            "lockDigest": plan_binding.get("lockDigest"),
            "targetFingerprint": plan_binding.get("targetFingerprint"),
        },
        "baseline": {"version": plan_binding.get("baselineVersion"), "digest": plan_binding.get("baselineDigest")},
        "candidate": {"version": candidate_version, "digest": candidate_digest},
        "window": {
            "start": _iso(window_start) if window_start is not None else None,
            "end": _iso(window_end) if window_end is not None else None,
            "seconds": duration,
        },
        "sampleCount": sample_count,
        "minimumSamples": min_samples,
        "measurements": {
            "readiness": ready_value,
            "business_success_rate": success_rate,
            "threshold": {"operator": threshold[0], "value": threshold[1]} if threshold else None,
            "error_rate": error_rate,
            "latency_ms": latency,
        },
        "alerts": {"firing": sorted(set(firing_alerts)), "resolved": sorted(set(resolved_alerts))},
        "verdict": verdict,
        "decision": decision,
        "reasons": reasons,
        "reasonCodes": _reason_codes(reasons),
        "versionReceipt": {
            "baselineVersion": plan_binding.get("baselineVersion"),
            "candidateVersion": candidate_version,
            "candidateDigest": candidate_digest,
            "observedVersion": observed_version,
            "observedDigest": observed_digest,
        },
        "evidence": {
            "observedAt": _iso(now_dt),
            "freshnessSeconds": freshness,
            "owner": plan_binding.get("owner"),
            "runbook": plan_binding.get("runbook"),
            "recoveryPath": plan_binding.get("recoveryPath"),
        },
        "sanitized": True,
    }
    return _finalize_receipt(receipt)


class RehearsalBatchController:
    """绑定同一已签署计划与候选版本，保留每批判定与原因，失败/未知暂停扩批，恢复需新窗口。"""

    def __init__(self, plan_binding: dict, *, candidate_version: str, candidate_digest: str):
        self.plan_binding = plan_binding
        self.candidate_version = candidate_version
        self.candidate_digest = candidate_digest
        self.records: list[dict] = []
        self.history: list[dict] = []
        self.paused = False
        self.recovery_required = False
        self.pause_reasons: list[str] = []
        self.last_failure_window_end: str | None = None
        self.expansion_decisions: list[dict] = []

    def plan_reference(self) -> dict:
        return {
            "planId": self.plan_binding.get("planId"),
            "lockBatchId": self.plan_binding.get("lockBatchId"),
            "lockDigest": self.plan_binding.get("lockDigest"),
            "ruleDigest": self.plan_binding.get("ruleDigest"),
            "targetFingerprint": self.plan_binding.get("targetFingerprint"),
        }

    def _validate_record(self, record: dict) -> tuple[bool, list[dict]]:
        if not isinstance(record, dict) or record.get("kind") != "HHCompatibilityBatchReceipt":
            return False, [_reason("INVALID_BATCH_RECORD", "批次记录格式无效")]
        reasons: list[dict] = []
        pb = record.get("planBinding") if isinstance(record.get("planBinding"), dict) else {}
        if pb.get("lockDigest") != self.plan_binding.get("lockDigest") or pb.get("lockBatchId") != self.plan_binding.get("lockBatchId"):
            reasons.append(_reason("OLD_BATCH_RECORD", "旧批次记录绑定旧发行锁或旧批次，不得放行"))
        if pb.get("planId") != self.plan_binding.get("planId") or pb.get("ruleDigest") != self.plan_binding.get("ruleDigest"):
            reasons.append(_reason("OLD_BATCH_RECORD", "旧批次记录计划或规则摘要不匹配"))
        candidate = record.get("candidate") if isinstance(record.get("candidate"), dict) else {}
        if candidate.get("version") != self.candidate_version:
            if not any(r["code"] == "OLD_BATCH_RECORD" for r in reasons):
                reasons.append(_reason("OLD_BATCH_RECORD", "旧批次记录候选版本不匹配"))
            reasons.append(_reason("CANDIDATE_VERSION_CHANGED_OBSERVATION_INVALID", "候选版本变化后旧记录失效"))
        if candidate.get("digest") != self.candidate_digest:
            reasons.append(_reason("OLD_BATCH_RECORD", "旧批次记录候选摘要不匹配"))
        digest_expected = record.get("receiptDigest")
        clone = copy.deepcopy(record)
        clone.pop("receiptDigest", None)
        if not isinstance(digest_expected, str) or digest_of(clone) != digest_expected:
            reasons.append(_reason("RECEIPT_DIGEST_MISMATCH", "批次记录摘要被篡改或缺失"))
        return not reasons, reasons

    def accept_prior_record(self, record: dict) -> dict:
        accepted, reasons = self._validate_record(record)
        if not accepted:
            result = {
                "kind": "HHBatchExpansionDecision",
                "task": "V06",
                "planBinding": self.plan_reference(),
                "decision": "BLOCKED",
                "allowed": False,
                "accepted": False,
                "reasons": reasons,
                "reasonCodes": _reason_codes(reasons),
                "priorRecordAccepted": False,
                "stateUnchanged": True,
                "recordsCount": len(self.records),
            }
            return _finalize_receipt(result)
        allowed = record.get("verdict") == "PASS" and not self.paused
        reasons_out = [] if allowed else [_reason("BATCH_PAUSED" if self.paused else str(record.get("decision", "PAUSE")), "当前记录不允许扩批")]
        result = {
            "kind": "HHBatchExpansionDecision",
            "task": "V06",
            "planBinding": self.plan_reference(),
            "decision": "EXPAND_ALLOWED" if allowed else "PAUSE",
            "allowed": allowed,
            "accepted": True,
            "reasons": reasons_out,
            "reasonCodes": _reason_codes(reasons_out),
            "priorRecordAccepted": True,
            "recordReceiptDigest": record.get("receiptDigest"),
            "stateUnchanged": True,
            "recordsCount": len(self.records),
        }
        return _finalize_receipt(result)

    def observe_batch(self, batch_id: str, observation: dict, now: str | datetime) -> dict:
        was_paused = self.paused
        receipt = evaluate_observation(
            self.plan_binding, batch_id=batch_id,
            candidate_version=self.candidate_version, candidate_digest=self.candidate_digest,
            observation=observation, now=now,
        )
        # 恢复后必须使用新的完整窗口，旧窗口或与失败窗口重叠的窗口不得解除暂停。
        if was_paused and receipt["verdict"] == "PASS":
            try:
                start_dt = _parse_time(receipt["window"].get("start"))
                fresh = self.last_failure_window_end is not None and start_dt >= _parse_time(self.last_failure_window_end)
            except RehearsalError:
                fresh = False
            if not fresh:
                receipt = copy.deepcopy(receipt)
                receipt["reasons"].append(_reason("RECOVERY_WINDOW_NOT_FRESH", "恢复后必须从新完整窗口重新验证"))
                receipt["reasonCodes"] = _reason_codes(receipt["reasons"])
                receipt["verdict"] = "UNKNOWN"
                receipt["decision"] = "PAUSE"
                receipt = _finalize_receipt(receipt)
            else:
                receipt = copy.deepcopy(receipt)
                receipt["recoveredFromPause"] = True
                receipt = _finalize_receipt(receipt)
        self.records.append(receipt)
        if receipt["verdict"] != "PASS":
            self.paused = True
            self.recovery_required = True
            self.pause_reasons = list(receipt["reasonCodes"])
            self.last_failure_window_end = receipt["window"].get("end") or self.last_failure_window_end
        elif was_paused:
            self.paused = False
            self.recovery_required = False
            self.pause_reasons = []
            self.last_failure_window_end = None
        self.history.append({
            "sequence": len(self.history) + 1,
            "batchId": batch_id,
            "verdict": receipt["verdict"],
            "decision": receipt["decision"],
            "reasonCodes": receipt["reasonCodes"],
            "window": receipt["window"],
            "sampleCount": receipt["sampleCount"],
            "versionReceipt": receipt["versionReceipt"],
            "receiptDigest": receipt["receiptDigest"],
            "recoveredFromPause": bool(receipt.get("recoveredFromPause")),
        })
        return receipt

    def attempt_expand(self, next_batch_id: str, *, prior_record: dict | None = None) -> dict:
        if prior_record is not None:
            prior = self.accept_prior_record(prior_record)
            prior["nextBatchId"] = next_batch_id
            return _finalize_receipt({k: v for k, v in prior.items() if k != "receiptDigest"})
        reasons: list[dict] = []
        allowed = False
        if not self.records:
            reasons.append(_reason("MISSING_OBSERVATION_EVIDENCE", "缺少当前批次观察证据，禁止扩批"))
        elif self.paused:
            reasons.extend(_reason(code, "批次处于暂停状态") for code in self.pause_reasons or ["BATCH_PAUSED"])
        else:
            last = self.records[-1]
            if last.get("verdict") != "PASS":
                reasons.extend(last.get("reasons") or [_reason("BATCH_NOT_PASSED", "上一批次未通过")])
            else:
                allowed = True
        result = {
            "kind": "HHBatchExpansionDecision",
            "task": "V06",
            "planBinding": self.plan_reference(),
            "nextBatchId": next_batch_id,
            "decision": "EXPAND_ALLOWED" if allowed else "PAUSE",
            "allowed": allowed,
            "reasons": reasons,
            "reasonCodes": _reason_codes(reasons),
            "priorRecordAccepted": None,
            "stateUnchanged": not allowed,
            "recordsCount": len(self.records),
            "lastReceiptDigest": self.records[-1].get("receiptDigest") if self.records else None,
            "history": copy.deepcopy(self.history),
        }
        decision = _finalize_receipt(result)
        self.expansion_decisions.append(decision)
        return decision

    def summary(self) -> dict:
        return {
            "planBinding": self.plan_reference(),
            "candidate": {"version": self.candidate_version, "digest": self.candidate_digest},
            "baseline": {"version": self.plan_binding.get("baselineVersion"), "digest": self.plan_binding.get("baselineDigest")},
            "paused": self.paused,
            "recoveryRequired": self.recovery_required,
            "pauseReasons": list(self.pause_reasons),
            "batchCount": len(self.records),
            "verdicts": [record.get("verdict") for record in self.records],
            "history": copy.deepcopy(self.history),
        }


def evaluate_rule_observation(plan_binding: dict, *, rule_id: str, rule_version: str, candidate_version: str,
                              candidate_digest: str, observation: dict, now: str | datetime) -> dict:
    """规则先观察：完整窗口证据通过前不得进入强制执行。"""
    receipt = evaluate_observation(
        plan_binding, batch_id=f"rule-observe:{rule_id}", candidate_version=candidate_version,
        candidate_digest=candidate_digest, observation=observation, now=now,
    )
    allowed = receipt["verdict"] == "PASS"
    result = {
        "kind": "HHRuleObservationReceipt",
        "task": "V06",
        "ruleId": rule_id,
        "ruleVersion": rule_version,
        "mode": "observe_only",
        "decision": "ENFORCE_ALLOWED" if allowed else "PAUSE",
        "canEnforce": allowed,
        "verdict": receipt["verdict"],
        "reasons": receipt["reasons"],
        "reasonCodes": receipt["reasonCodes"],
        "observationReceipt": receipt,
        "observationReceiptDigest": receipt["receiptDigest"],
        "window": receipt["window"],
        "sampleCount": receipt["sampleCount"],
        "candidate": receipt["candidate"],
        "planBinding": receipt["planBinding"],
        "sanitized": True,
    }
    return _finalize_receipt(result)


def plan_auth_batches(pools: list[dict], *, batch_size: int = 1, observation_seconds: int = 300,
                      minimum_samples: int = 10, stop_conditions: list[dict] | None = None,
                      rule_id: str = "auth-rule-v2") -> list[dict]:
    """认证按池与客户端分批：每批包含对照组、观察期与停止条件，规则先观察。"""
    if not pools or batch_size <= 0:
        raise RehearsalError("AUTH_POOLS_INVALID", "认证池列表或批次大小无效")
    normalized: list[dict] = []
    for pool in pools:
        pool_id = pool.get("poolId", pool.get("pool_id"))
        clients = list(pool.get("clients") or [])
        if not pool_id or not clients:
            raise RehearsalError("AUTH_POOLS_INVALID", "认证池缺少标识或客户端")
        normalized.append({
            "poolId": str(pool_id),
            "clients": sorted(str(c) for c in clients),
            "control": bool(pool.get("control")),
        })
    conditions = copy.deepcopy(stop_conditions or [
        {"id": "business", "metric": "business_success_rate", "operator": ">=", "value": 0.99},
        {"id": "alerts", "metric": "blocking_alerts", "operator": "==", "value": 0},
        {"id": "samples", "metric": "sample_count", "operator": ">=", "value": minimum_samples},
    ])
    batches: list[dict] = []
    for index in range(0, len(normalized), batch_size):
        chunk = normalized[index:index + batch_size]
        control_pools = [p for p in chunk if p["control"]]
        treatment_pools = [p for p in chunk if not p["control"]]
        control_assignment = "declared"
        if not control_pools:
            control_pools = [chunk[0]]
            treatment_pools = chunk[1:]
            control_assignment = "auto_first_pool"
        control_clients = sorted({c for p in control_pools for c in p["clients"]})
        treatment_clients = sorted({c for p in treatment_pools for c in p["clients"]})
        batch = {
            "batchId": f"auth-batch-{len(batches) + 1}",
            "pools": [p["poolId"] for p in chunk],
            "clients": sorted({c for p in chunk for c in p["clients"]}),
            "control": {"pools": [p["poolId"] for p in control_pools], "clients": control_clients,
                        "assignment": control_assignment},
            "treatment": {"pools": [p["poolId"] for p in treatment_pools], "clients": treatment_clients},
            "observationSeconds": int(observation_seconds),
            "minimumSamples": int(minimum_samples),
            "stopConditions": copy.deepcopy(conditions),
            "ruleId": rule_id,
            "ruleMode": "observe_only",
        }
        batch["batchDigest"] = digest_of(batch)
        batches.append(batch)
    return batches


# ---------------------------------------------------------------------------
# 跨版本矩阵、升级重跑与恢复路径汇总
# ---------------------------------------------------------------------------
def rehearse_framework_upgrade(candidate_dir: Path | str, workspace_dir: Path | str,
                               expected_api: dict[str, str], *, plan_binding: dict | None = None) -> dict:
    """复用 D02 升级 CLI 在临时工作区演练新锁下的兼容升级，保留手写文件与接口检查。"""
    up = _d02_upgrade()
    candidate = Path(candidate_dir)
    workspace = Path(workspace_dir)
    before = up.tree_digest(workspace)
    try:
        manifest = up.verify_candidate(candidate, expected_api)
        changes = sorted(up.apply_upgrade(candidate, workspace, expected_api))
        lock = json.loads((workspace / "release-lock.json").read_text(encoding="utf-8"))
        after = up.tree_digest(workspace)
        receipt = {
            "kind": "HHUpgradeRehearsalReceipt",
            "task": "V06",
            "ok": True,
            "frameworkVersion": lock.get("framework_version"),
            "manifestVersion": manifest.get("version"),
            "changes": changes,
            "workspaceDigestBefore": before,
            "workspaceDigestAfter": after,
            "handwrittenPreserved": True,
            "stateDigestChanged": before != after,
            "planBinding": None,
        }
        if plan_binding is not None:
            receipt["planBinding"] = {
                "lockBatchId": plan_binding.get("lockBatchId"),
                "lockDigest": plan_binding.get("lockDigest"),
                "planId": plan_binding.get("planId"),
            }
    except up.UpgradeBlocked as exc:
        after = up.tree_digest(workspace)
        receipt = {
            "kind": "HHUpgradeRehearsalReceipt",
            "task": "V06",
            "ok": False,
            "reason": exc.reason,
            "changes": [],
            "workspaceDigestBefore": before,
            "workspaceDigestAfter": after,
            "stateUnchanged": before == after,
            "planBinding": None,
        }
        if plan_binding is not None:
            receipt["planBinding"] = {
                "lockBatchId": plan_binding.get("lockBatchId"),
                "lockDigest": plan_binding.get("lockDigest"),
                "planId": plan_binding.get("planId"),
            }
    return _finalize_receipt(receipt)


def build_cross_version_matrix(plan_binding: dict, *, candidate_version: str, candidate_digest: str,
                               decisions: list[dict] | None = None) -> dict:
    """汇总跨版本矩阵、阻断原因和替代恢复路径，输出已脱敏矩阵。"""
    decisions = list(decisions or [])
    blocking_reasons: list[str] = []
    recovery_paths: list[dict] = []
    for decision in decisions:
        for code in decision.get("reasonCodes") or []:
            if code not in blocking_reasons and code not in {"OK", "NO_ACTIVE_NEW_CONTRACT_CALLERS"}:
                blocking_reasons.append(str(code))
        if decision.get("reason") and decision.get("decision") in {"BLOCKED", "PAUSE", "FAIL", "UNKNOWN"}:
            reason = str(decision["reason"])
            if reason not in blocking_reasons:
                blocking_reasons.append(reason)
        for path in decision.get("recoveryPaths") or []:
            if path not in recovery_paths:
                recovery_paths.append(copy.deepcopy(path))
        report = decision.get("evidence", {}).get("recoveryPath") if isinstance(decision.get("evidence"), dict) else None
        if report and isinstance(report, dict) and report.get("steps"):
            path = {"option": "LOCKED_RECOVERY_PATH", "strategy": report.get("strategy"),
                    "owner": report.get("owner"), "steps": copy.deepcopy(report.get("steps"))}
            if path not in recovery_paths:
                recovery_paths.append(path)
    if not any(p.get("option") == "LOCKED_RECOVERY_PATH" for p in recovery_paths):
        recovery = plan_binding.get("recoveryPath") or {}
        recovery_paths.append({"option": "LOCKED_RECOVERY_PATH", "strategy": recovery.get("strategy"),
                               "owner": recovery.get("owner"), "steps": copy.deepcopy(recovery.get("steps", []))})
    matrix = {
        "schemaVersion": "1.0",
        "task": "V06",
        "kind": "HHCrossVersionMatrix",
        "planBinding": {
            "planId": plan_binding.get("planId"),
            "lockBatchId": plan_binding.get("lockBatchId"),
            "lockDigest": plan_binding.get("lockDigest"),
            "ruleDigest": plan_binding.get("ruleDigest"),
            "targetFingerprint": plan_binding.get("targetFingerprint"),
        },
        "baseline": {"version": plan_binding.get("baselineVersion"), "digest": plan_binding.get("baselineDigest"), "contract": "v1"},
        "candidate": {"version": candidate_version, "digest": candidate_digest, "contract": "v2"},
        "contracts": {
            "old": "v1",
            "new": "v2",
            "newOptionalField": NEW_FIELD,
            "serviceCompat": "v2_compatible",
            "dualReadFirst": True,
        },
        "versions": [
            {"client": "old", "sdk": "hh-old-sdk-v1", "contract": "v1", "baseline": "SUPPORTED",
             "candidate": "SUPPORTED_COMPATIBLE", "omittedNewFieldPreservesValue": True},
            {"client": "new", "sdk": "hh-new-sdk-v2", "contract": "v2", "baseline": "BLOCKED_UNTIL_SERVICE_COMPATIBLE",
             "candidate": "SUPPORTED"},
            {"client": "old-batch", "sdk": "hh-old-sdk-v1", "contract": "v1", "baseline": "SUPPORTED",
             "candidate": "SUPPORTED_COMPATIBLE", "batchMode": True},
        ],
        "checkpoints": [
            {"checkpoint": "service_compatible", "order": 1},
            {"checkpoint": "consumer_dual_read", "order": 2},
            {"checkpoint": "producer_switch", "order": 3},
            {"checkpoint": "expand", "order": 4},
            {"checkpoint": "backfill", "order": 5},
            {"checkpoint": "verify", "order": 6},
            {"checkpoint": "switch_reads", "order": 7},
            {"checkpoint": "delayed_shrink", "order": 8},
        ],
        "decisions": copy.deepcopy(decisions),
        "blockingReasons": blocking_reasons,
        "alternativeRecoveryPaths": recovery_paths,
        "owner": plan_binding.get("owner"),
        "runbook": plan_binding.get("runbook"),
        "sanitized": True,
    }
    matrix = _d03_engine().sanitize_record(matrix)
    matrix["matrixDigest"] = digest_of(matrix)
    return matrix
