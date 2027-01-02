"""HH Deploy Studio 发布受理（W04）：受理端口、受控 CLI 委托边界与对账台账。

本模块只处理合成/脱敏离线契约夹具，不连接集群、不启动业务服务、不写业务表。
受理身份、差异引用、执行计划与意图 → 受理凭证和原操作查询；身份变更、无可靠回执或
无法证明绑定时禁止派发。部署写入只经唯一已登记 CLI，拒绝自由命令与管理员凭据入口。
"""
from __future__ import annotations

import copy
import re
import threading

from engineering.studio.sources import catalog

TASK = "W04"
SCHEMA_VERSION = "1.0"
DEFAULT_NOW = "2027-01-02T00:00:00Z"
APPROVED_CLI = "hh-deploy"
INTENTS = ("install", "upgrade", "restore")

# 拒绝原因码与中文说明；只携带安全错误码与位置，不携带原始敏感值。
REJECTION_REASONS = {
    "MISSING_PLAN": "缺少已登记执行计划，不能受理",
    "NO_RELIABLE_RECEIPT": "审批回执来源不可信或缺少回执证据",
    "UNPROVABLE_BINDING": "无法证明目标绑定与获准上下文连通",
    "REJECT_DIFF_ONLY_NO_PLAN": "仅有差异摘要，缺少执行计划摘要",
    "REJECT_APPROVAL_EXPIRED": "审批授权已过期",
    "REJECT_TARGET_DRIFT": "目标指纹或目标上下文发生漂移",
    "REJECT_READ_ONLY": "当前授权仅可读，无写入权限",
    "REJECT_INTENT_TAMPERED": "执行意图或参数摘要与计划不符",
    "IDEMPOTENCY_PARAM_CONFLICT": "同一幂等键携带不同参数",
    "ACTOR_IDENTITY_CHANGED": "派发身份与受理身份快照不一致",
    "AUTHORIZATION_REVOKED": "受理前授权已被撤销",
    "REQUEST_CANCELLED": "操作已在确认前取消",
    "REJECT_PLAN_MISMATCH": "恢复计划与原绑定计划不一致",
    "REJECT_TARGET_MISMATCH": "恢复目标与原绑定目标不一致",
    "REJECT_NO_RESTORE_RIGHT": "当前身份无恢复权限",
    "GENERIC_COMMAND_FORBIDDEN": "委托边界拒绝自由命令入口",
    "MISSING_RECORD": "原操作记录不存在",
}

BOUNDARY = {
    "testedBoundary": "local-contract-fixture",
    "claimsLiveUiVerified": False,
    "claimsLiveClusterVerified": False,
    "pendingJointChecks": [
        "获准隔离目标的现场 UI 操作与实际读回由联调卡复验",
        "真实集群写入、回执来源与流量阈值由获准联调卡复验",
    ],
}

SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
)


def canonical(obj) -> str:
    return catalog.canonical(obj)


def digest_of(obj) -> str:
    return catalog.digest_of(obj)


def boundary() -> dict:
    """返回本卡边界标注（副本）。"""
    return copy.deepcopy(BOUNDARY)


def _sha(ch: str) -> str:
    return "sha256:" + ch * 64


def make_actor(actor_id: str, *, permissions, display_name: str | None = None,
               notes: str | None = None) -> dict:
    """构造受理身份快照；权限集合只保留 read/write/restore 三类规范位。"""
    perms = {p for p in permissions if p in ("read", "write", "restore")}
    return {
        "actorId": actor_id,
        "displayName": display_name or actor_id,
        "permissions": sorted(perms),
        "notes": notes,
    }


# 公共工厂别名；方法内部形参不得命名为 actor，以免遮蔽本工厂。
actor = make_actor


def synthetic_actor() -> dict:
    return actor("demo-release-manager", permissions={"read", "write", "restore"},
                 display_name="演示发布负责人")


def synthetic_target() -> dict:
    """获准目标上下文，与 W01 默认上下文一致。"""
    return catalog.default_context()


def synthetic_plan(*, plan_id: str = "plan-demo", intent: str = "upgrade",
                   expires_at: str = "2027-01-10T00:00:00Z",
                   approval_receipt_trusted: bool = True,
                   plan_digest: str | None = None, no_plan_digest: bool = False,
                   binding_evidence: str | None = "handoff://k09-verify/gen7",
                   target_drift: bool = False, parameters: dict | None = None) -> dict:
    """构造可重复的合成执行计划夹具；漂移/过期/只读等反例由参数切换。"""
    binding = {
        "authorized_partition": "partition-dev",
        "workspace_id": "hh-sample",
        "app": "A",
        "env": "test",
        "cluster_uid": "cluster-uid-dev",
        "namespace": "hh-test",
        "generation": 7,
        "evidence_ref": binding_evidence,
    }
    observed = _sha("9") if target_drift else _sha("a")
    return {
        "planId": plan_id,
        "intent": intent,
        "binding": binding,
        "diffDigest": catalog.digest_ref(_sha("1"), purpose="difference-summary",
                                         field="k08.diff.digest"),
        "planDigest": (None if no_plan_digest else
                       catalog.digest_ref(plan_digest or _sha("2"),
                                          purpose="execution-plan", field="k09.planDigest")),
        "approval": {
            "approvedBy": "demo-approver",
            "approvedAt": "2026-12-31T00:00:00Z",
            "expiresAt": expires_at,
            "status": "approved",
            "receiptSource": {
                "trusted": approval_receipt_trusted,
                "evidenceRef": "handoff://approval/gen7",
            },
        },
        "parameters": copy.deepcopy(parameters or {"replicas": 2}),
        "targetFingerprint": {
            "desiredDigest": _sha("a"),
            "observedDigest": observed,
        },
        "restore": {"originalPlanId": plan_id, "originalBinding": binding},
    }


def _redact_value(value, path: str, removed: list) -> object:
    """递归脱敏：敏感键与凭据模式的值只记录路径与原因，不回传原值。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            child = f"{path}.{key}" if path else key
            if SENSITIVE_KEY_RE.search(str(key)):
                removed.append({"path": child, "reason": "sensitive-key"})
                continue
            out[key] = _redact_value(item, child, removed)
        return out
    if isinstance(value, list):
        return [_redact_value(item, f"{path}[{index}]", removed)
                for index, item in enumerate(value)]
    if isinstance(value, str):
        for reason, pattern in VALUE_PATTERNS:
            if pattern.search(value):
                removed.append({"path": path, "reason": reason})
                return None
    return value


def _redaction_receipt(removed: list) -> dict:
    return {"rawValuesExported": False, "removedFields": copy.deepcopy(removed)}


class ControlledCliDelegate:
    """受控 CLI 委托边界：唯一已登记 CLI，拒绝自由命令；记录调用与前后差异。

    夹具不真实拉起进程，只记录委托动作、参数摘要、退出码与恢复标志，供对账核对。
    """

    def __init__(self, approved_cli: str = APPROVED_CLI):
        self.approved_cli = approved_cli
        self._invocations: list[dict] = []
        self._lock = threading.Lock()

    @property
    def count(self) -> int:
        return len(self._invocations)

    def invoke(self, action: str, *, plan_ref: str, target: dict, parameters: dict,
               command: str | None = None, exit_code: int = 0,
               restore_flags: dict | None = None) -> dict:
        # 通用命令/非登记 CLI 一律拒绝；不产生调用记录。
        if command and command != self.approved_cli:
            return {"state": "forbidden", "reason": "GENERIC_COMMAND_FORBIDDEN",
                    "cli": self.approved_cli, "command": command}
        if action not in ("install", "upgrade", "restore"):
            return {"state": "forbidden", "reason": "UNKNOWN_ACTION", "cli": self.approved_cli}
        with self._lock:
            seq = len(self._invocations) + 1
            flags = {"initialize": False, "downgrade": False}
            if restore_flags:
                flags.update(restore_flags)
            record = {
                "seq": seq,
                "cli": self.approved_cli,
                "action": action,
                "planRef": plan_ref,
                "target": catalog.normalize_context(target),
                "parametersDigest": digest_of(parameters),
                "exitCode": exit_code,
                "preDiff": f"handoff://diff/{plan_ref}",
                "postDiff": f"handoff://receipt/{plan_ref}",
                "restoreFlags": flags,
            }
            self._invocations.append(record)
        return {"state": "invoked", **copy.deepcopy(record)}

    def view(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._invocations)


class AcceptancePort:
    """可持久对账的发布受理端口：受理、派发、原操作查询、重验、超时结论与恢复。"""

    def __init__(self, *, now: str = DEFAULT_NOW, delegate: ControlledCliDelegate | None = None,
                 workspace_binding: dict | None = None):
        self.now = now
        self.delegate = delegate or ControlledCliDelegate()
        self._workspace_binding = workspace_binding or catalog.default_bindings()["k09_verify"]
        self._ledger: list[dict] = []
        self._receipts: dict[str, dict] = {}
        self._by_key: dict[str, str] = {}
        self._seq = 0
        self._lock = threading.Lock()

    # ---------- 内部工具 ----------
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _bind_view(self, binding: dict) -> dict:
        return {k: binding.get(k) for k in (
            "authorized_partition", "workspace_id", "app", "env",
            "cluster_uid", "namespace", "generation", "evidence_ref")}

    def _check_binding(self, plan: dict) -> dict:
        """核对计划绑定与获准工作区上下文连通；返回 join 结果。"""
        binding = plan.get("binding") or {}
        if not binding.get("evidence_ref"):
            return {"linked": False, "reason": "MISSING_TRUSTED_TARGET_BINDING",
                    "keysMatched": [], "detail": {"missingEvidenceRef": True}}
        return catalog.join_target(binding, self._workspace_binding)

    def _check_target_drift(self, plan: dict, target: dict | None) -> dict:
        fingerprint = plan.get("targetFingerprint") or {}
        left = catalog.digest_ref(fingerprint.get("desiredDigest"), purpose="target-fingerprint")
        right = catalog.digest_ref(fingerprint.get("observedDigest"), purpose="target-fingerprint")
        cmp = catalog.compare_digests(left, right)
        target_join = catalog.join_target(plan.get("binding"), target or synthetic_target())
        return {"fingerprint": cmp, "targetJoin": target_join}

    def _approval_valid(self, plan: dict) -> tuple[bool, str | None]:
        approval = plan.get("approval") or {}
        source = approval.get("receiptSource") or {}
        if approval.get("status") != "approved" or not source.get("trusted") \
                or not source.get("evidenceRef"):
            return False, "NO_RELIABLE_RECEIPT"
        expires_at = approval.get("expiresAt")
        if isinstance(expires_at, str) and expires_at < self.now:
            return False, "REJECT_APPROVAL_EXPIRED"
        return True, None

    def _evaluate(self, plan: dict, actor_snapshot: dict, intent: str,
                  parameters: dict, target: dict | None) -> str | None:
        """按固定优先级返回首个拒绝原因码；全部通过返回 None。"""
        if not isinstance(plan, dict) or not plan.get("planId"):
            return "MISSING_PLAN"
        valid, reason = self._approval_valid(plan)
        if not valid:
            return reason
        binding_join = self._check_binding(plan)
        if not binding_join["linked"]:
            return "UNPROVABLE_BINDING"
        if not plan.get("planDigest"):
            return "REJECT_DIFF_ONLY_NO_PLAN"
        drift = self._check_target_drift(plan, target)
        if drift["fingerprint"]["status"] == "drift" or not drift["targetJoin"]["linked"]:
            return "REJECT_TARGET_DRIFT"
        if "write" not in actor_snapshot["permissions"]:
            return "REJECT_READ_ONLY"
        if intent != plan.get("intent"):
            return "REJECT_INTENT_TAMPERED"
        plan_params = plan.get("parameters") or {}
        if digest_of(parameters) != digest_of(plan_params):
            return "REJECT_INTENT_TAMPERED"
        return None

    def _record(self, *, action: str, state: str, actor_snapshot: dict, plan: dict,
                intent: str, parameters: dict, reason: str | None,
                request_key: str, intake_id: str, redaction: dict,
                extra: dict | None = None) -> dict:
        binding = self._bind_view(plan.get("binding") or {})
        record = {
            "ledgerSeq": self._next_seq(),
            "action": action,
            "intakeId": intake_id,
            "requestKey": request_key,
            "state": state,
            "planId": (plan or {}).get("planId"),
            "actorSnapshot": {
                "actorId": actor_snapshot["actorId"],
                "displayName": actor_snapshot.get("displayName"),
                "permissions": list(actor_snapshot["permissions"]),
            },
            "binding": binding,
            "bindingDigest": digest_of(binding),
            "planDigest": (plan.get("planDigest") or {}).get("digest"),
            "parameters": copy.deepcopy(parameters),
            "parametersDigest": digest_of(parameters),
            "intent": intent,
            "reason": reason,
            "reasonDetail": REJECTION_REASONS.get(reason),
            "issuedAt": self.now,
            "redaction": redaction,
            "delegateRef": None,
        }
        if extra:
            record.update(extra)
        self._ledger.append(record)
        self._receipts[intake_id] = record
        return record

    @staticmethod
    def _receipt(record: dict) -> dict:
        binding = dict(record["binding"])
        binding["evidenceRef"] = binding.pop("evidence_ref", None)
        return {
            "intakeId": record["intakeId"],
            "requestKey": record["requestKey"],
            "intent": record["intent"],
            "binding": binding,
            "bindingDigest": record["bindingDigest"],
            "planDigest": record["planDigest"],
            "parametersDigest": record["parametersDigest"],
            "actor": record["actorSnapshot"],
            "reverifyEntry": f"hh-studio://intake/{record['intakeId']}/reverify",
            "redaction": record["redaction"],
            "issuedAt": record["issuedAt"],
            "state": record["state"],
        }

    # ---------- 受理 ----------
    def admit(self, *, actor: dict, plan: dict, request_key: str, intent: str,
              parameters: dict, target: dict | None = None) -> dict:
        removed: list[dict] = []
        safe_params = _redact_value(parameters, "parameters", removed)
        safe_notes = _redact_value(actor.get("notes"), "actor.notes", removed)
        redaction = _redaction_receipt(removed)
        actor_snapshot = make_actor(actor["actorId"], permissions=actor["permissions"],
                                    display_name=actor.get("displayName"), notes=safe_notes)

        with self._lock:
            existing = self._by_key.get(request_key)
            if existing:
                prior = self._receipts[existing]
                same = (prior["parametersDigest"] == digest_of(parameters)
                        and prior["intent"] == intent)
                if same:
                    return {"state": "replayed", "receipt": self._receipt(prior),
                            "reason": None}
                conflict = self._record(
                    action="admit", state="rejected", actor_snapshot=actor_snapshot,
                    plan=plan, intent=intent, parameters=safe_params,
                    reason="IDEMPOTENCY_PARAM_CONFLICT", request_key=request_key,
                    intake_id=f"intake-{self._seq + 1:04d}", redaction=redaction)
                return {"state": "rejected", "receipt": self._receipt(conflict),
                        "reason": conflict["reason"]}

            reason = self._evaluate(plan, actor_snapshot, intent, parameters, target)
            intake_id = f"intake-{self._seq + 1:04d}"
            if reason:
                record = self._record(
                    action="admit", state="rejected", actor_snapshot=actor_snapshot,
                    plan=plan, intent=intent, parameters=safe_params, reason=reason,
                    request_key=request_key, intake_id=intake_id, redaction=redaction)
                return {"state": "rejected", "receipt": self._receipt(record),
                        "reason": reason}

            record = self._record(
                action="admit", state="admitted", actor_snapshot=actor_snapshot,
                plan=plan, intent=intent, parameters=safe_params, reason=None,
                request_key=request_key, intake_id=intake_id, redaction=redaction)
            self._by_key[request_key] = intake_id
            return {"state": "admitted", "receipt": self._receipt(record), "reason": None}

    # ---------- 重验 ----------
    def reverify(self, intake_id: str, *, actor: dict) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD", "bindingLinked": False,
                    "planDigestMatch": False}
        binding_join = catalog.join_target(record["binding"], self._workspace_binding)
        plan_digest_match = bool(record["planDigest"])
        identity_ok = record["actorSnapshot"]["actorId"] == actor["actorId"] \
            and set(record["actorSnapshot"]["permissions"]) == set(actor["permissions"])
        if record["state"] == "cancelled":
            return {"state": "rejected", "reason": "REQUEST_CANCELLED",
                    "bindingLinked": binding_join["linked"], "planDigestMatch": plan_digest_match}
        if record.get("revoked"):
            return {"state": "rejected", "reason": "AUTHORIZATION_REVOKED",
                    "bindingLinked": binding_join["linked"], "planDigestMatch": plan_digest_match}
        if not identity_ok:
            return {"state": "rejected", "reason": "ACTOR_IDENTITY_CHANGED",
                    "bindingLinked": binding_join["linked"], "planDigestMatch": plan_digest_match}
        if not binding_join["linked"] or not plan_digest_match:
            return {"state": "rejected", "reason": "UNPROVABLE_BINDING",
                    "bindingLinked": binding_join["linked"], "planDigestMatch": plan_digest_match}
        return {"state": "verified", "reason": None, "bindingLinked": True,
                "planDigestMatch": True}

    # ---------- 派发（受控 CLI 委托） ----------
    def dispatch(self, intake_id: str, *, actor: dict) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD", "cli": None}
        if record["state"] == "cancelled":
            return {"state": "rejected", "reason": "REQUEST_CANCELLED", "cli": None}
        if record.get("revoked"):
            return {"state": "rejected", "reason": "AUTHORIZATION_REVOKED", "cli": None}
        if record.get("delegateRef"):
            prior = self.delegate.view()[record["delegateRef"] - 1]
            return {"state": "replayed", "reason": None, "cli": copy.deepcopy(prior)}

        reverify = self.reverify(intake_id, actor=actor)
        if reverify["state"] != "verified":
            self._record(
                action="dispatch", state="rejected",
                actor_snapshot={"actorId": actor["actorId"], "permissions": actor["permissions"]},
                plan=synthetic_plan(), intent=record["intent"], parameters={},
                reason=reverify["reason"], request_key=record["requestKey"],
                intake_id=intake_id, redaction=record["redaction"])
            return {"state": "rejected", "reason": reverify["reason"], "cli": None}

        cli = self.delegate.invoke(record["intent"], plan_ref=record["planDigest"] or record["intakeId"],
                                   target=record["binding"], parameters=record["parameters"],
                                   exit_code=0)
        self._record(
            action="dispatch", state="dispatched",
            actor_snapshot={"actorId": actor["actorId"], "permissions": actor["permissions"]},
            plan=synthetic_plan(), intent=record["intent"], parameters={},
            reason=None, request_key=record["requestKey"], intake_id=intake_id,
            redaction=record["redaction"], extra={"delegateRef": cli["seq"]})
        return {"state": "dispatched", "reason": None, "cli": copy.deepcopy(cli)}

    def cancel(self, intake_id: str) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD"}
        self._record(
            action="cancel", state="cancelled",
            actor_snapshot=record["actorSnapshot"], plan=synthetic_plan(),
            intent=record["intent"], parameters={}, reason="REQUEST_CANCELLED",
            request_key=record["requestKey"], intake_id=intake_id,
            redaction=record["redaction"])
        return {"state": "cancelled", "reason": None}

    def revoke(self, intake_id: str) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD"}
        self._record(
            action="revoke", state="revoked",
            actor_snapshot=record["actorSnapshot"], plan=synthetic_plan(),
            intent=record["intent"], parameters={}, reason="AUTHORIZATION_REVOKED",
            request_key=record["requestKey"], intake_id=intake_id,
            redaction=record["redaction"], extra={"revoked": True})
        return {"state": "revoked", "reason": None}

    # ---------- 原操作查询 ----------
    def query(self, intake_id: str) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            raise KeyError(intake_id)
        return copy.deepcopy(record)

    def query_by_key(self, request_key: str) -> dict:
        intake_id = self._by_key.get(request_key)
        if not intake_id:
            raise KeyError(request_key)
        return self.query(intake_id)

    def ledger_view(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._ledger)

    # ---------- 超时结论 ----------
    def resolve_timeout(self, intake_id: str, *, outcome: str) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD", "queryOnly": False,
                    "resent": False, "returnedOriginal": False}
        if outcome == "completed":
            self._record(
                action="resolve_timeout", state="completed",
                actor_snapshot=record["actorSnapshot"], plan=synthetic_plan(),
                intent=record["intent"], parameters={}, reason=None,
                request_key=record["requestKey"], intake_id=intake_id,
                redaction=record["redaction"],
                extra={"returnedOriginal": True, "recoverable": False})
            return {"state": "completed", "returnedOriginal": True, "recoverable": False,
                    "queryOnly": False, "resent": False}
        if outcome == "interrupted":
            binding_join = catalog.join_target(record["binding"], self._workspace_binding)
            recoverable = binding_join["linked"] and "restore" in record["actorSnapshot"]["permissions"]
            self._record(
                action="resolve_timeout", state="interrupted",
                actor_snapshot=record["actorSnapshot"], plan=synthetic_plan(),
                intent=record["intent"], parameters={}, reason=None,
                request_key=record["requestKey"], intake_id=intake_id,
                redaction=record["redaction"],
                extra={"recoverable": recoverable, "returnedOriginal": False})
            return {"state": "interrupted", "recoverable": recoverable,
                    "returnedOriginal": False, "queryOnly": False, "resent": False}
        # 未知：只允许重新查询，不重发。
        self._record(
            action="resolve_timeout", state="unknown",
            actor_snapshot=record["actorSnapshot"], plan=synthetic_plan(),
            intent=record["intent"], parameters={}, reason=None,
            request_key=record["requestKey"], intake_id=intake_id,
            redaction=record["redaction"],
            extra={"recoverable": False, "returnedOriginal": False, "queryOnly": True})
        return {"state": "unknown", "queryOnly": True, "resent": False,
                "returnedOriginal": False, "recoverable": False}

    # ---------- 恢复 ----------
    def restore(self, intake_id: str, *, actor: dict, plan: dict) -> dict:
        record = self._receipts.get(intake_id)
        if not record:
            return {"state": "rejected", "reason": "MISSING_RECORD", "bindingMatch": False}
        if "restore" not in actor["permissions"]:
            self._record(
                action="restore", state="rejected", actor_snapshot=actor, plan=plan,
                intent="restore", parameters={}, reason="REJECT_NO_RESTORE_RIGHT",
                request_key=record["requestKey"], intake_id=intake_id,
                redaction={"rawValuesExported": False, "removedFields": []})
            return {"state": "rejected", "reason": "REJECT_NO_RESTORE_RIGHT",
                    "bindingMatch": False,
                    "restoreFlags": {"initialize": False, "downgrade": False}}
        if plan.get("planId") != record.get("planId"):
            self._record(
                action="restore", state="rejected", actor_snapshot=actor, plan=plan,
                intent="restore", parameters={}, reason="REJECT_PLAN_MISMATCH",
                request_key=record["requestKey"], intake_id=intake_id,
                redaction={"rawValuesExported": False, "removedFields": []})
            return {"state": "rejected", "reason": "REJECT_PLAN_MISMATCH", "bindingMatch": False}
        target_join = catalog.join_target(plan.get("binding"), record["binding"])
        if not target_join["linked"]:
            self._record(
                action="restore", state="rejected", actor_snapshot=actor, plan=plan,
                intent="restore", parameters={}, reason="REJECT_TARGET_MISMATCH",
                request_key=record["requestKey"], intake_id=intake_id,
                redaction={"rawValuesExported": False, "removedFields": []})
            return {"state": "rejected", "reason": "REJECT_TARGET_MISMATCH", "bindingMatch": False}
        cli = self.delegate.invoke("restore", plan_ref=plan.get("planId", "plan-demo"),
                                   target=plan.get("binding"), parameters={},
                                   exit_code=0,
                                   restore_flags={"initialize": False, "downgrade": False})
        self._record(
            action="restore", state="restored", actor_snapshot=actor, plan=plan,
            intent="restore", parameters={}, reason=None,
            request_key=record["requestKey"], intake_id=intake_id,
            redaction={"rawValuesExported": False, "removedFields": []},
            extra={"delegateRef": cli["seq"], "bindingMatch": True})
        return {"state": "restored", "reason": None, "bindingMatch": True,
                "delegate": copy.deepcopy(cli)}
