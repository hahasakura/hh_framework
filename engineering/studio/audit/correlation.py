"""HH Deploy Studio 审计关联与交接（W55）：记录关联、重鉴权、独立通知与脱敏交接链。

本模块只处理合成/脱敏离线资料：不连接集群、不启动业务服务、不写业务表。
按操作引用关联配置、拒绝、批准与执行记录；交接接收时重新鉴权，通知投递与
执行去重相互独立；拒绝访问不泄露正文，交接引用只留标识、类别与摘要。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

TASK = "W55"
SCHEMA_VERSION = "1.0"
DEFAULT_NOW = "2027-01-02T00:00:00Z"

RECORD_KINDS = ("config", "rejection", "approval", "execution")
# 角色可读的记录类别；reviewer/owner 可全量审计读取
ROLE_KINDS = {
    "reviewer": set(RECORD_KINDS),
    "owner": set(RECORD_KINDS),
    "operator": {"config", "execution"},
    "recipient": set(),
}
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
# 本地契约夹具边界：未在获准隔离目标现场验证，不得宣称现场 UI/真实集群已通过
BOUNDARY = {
    "testedBoundary": "local-contract-fixture",
    "claimsLiveUiVerified": False,
    "pendingJointChecks": [
        "同源 BFF 在线身份解析与公开查询端口联调",
        "获准隔离目标上的真实审计记录读回与回执核对",
    ],
}


class CorrelationError(Exception):
    """审计关联契约错误；只携带安全错误码与位置，不携带原始敏感值。"""

    def __init__(self, code: str, location: str = "root", detail=None):
        super().__init__(code)
        self.code = code
        self.location = location
        self.detail = detail


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def make_actor(actor_id: str, roles, scope=None, active: bool = True,
              expires_at: str | None = None) -> dict:
    """构造合成主体引用；角色与作用域显式声明，交接不沿用历史授权。"""
    if not actor_id or not isinstance(actor_id, str):
        raise CorrelationError("INVALID_ACTOR", "actor")
    return {
        "actor_id": actor_id,
        "roles": list(roles or []),
        "scope": dict(scope or {}),
        "active": bool(active),
        "expires_at": expires_at,
    }


def _redact_payload(payload) -> tuple[dict, dict]:
    """移除敏感字段，回执只保留路径与原因，不保留原始值。"""
    clean: dict = {}
    removed: list[dict] = []
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise CorrelationError("INVALID_PAYLOAD", "payload")
    for key, value in payload.items():
        if SENSITIVE_KEY_RE.search(str(key)):
            removed.append({"path": str(key), "reason": "sensitive-removed"})
            continue
        clean[str(key)] = copy.deepcopy(value)
    receipt = {"rawValuesExported": False, "removedFields": removed}
    return clean, receipt


class Ledger:
    """审计台账：内存索引，按操作引用串联配置/拒绝/批准/执行记录。

    所有读取都经过重新鉴权；通知投递不回写原操作次数；交接清单只持有引用。
    """

    def __init__(self, *, context: dict, now: str = DEFAULT_NOW,
                 dispatch_enabled: bool = True):
        self.context = dict(context or {})
        self.now = now
        self.dispatch_enabled = bool(dispatch_enabled)
        self._records: list[dict] = []
        self._shares: dict[str, set[str]] = {}
        self._attempts: dict[str, list[dict]] = {}
        self._seq = 0
        self._handoff_seq = 0

    # ---------- 记录写入 ----------
    def record(self, kind: str, op_ref: str, subject: str, payload: dict, *,
               upstream_ref: str | None = None, status: str = "recorded",
               run_count: int = 0) -> dict:
        if kind not in RECORD_KINDS:
            raise CorrelationError("UNKNOWN_RECORD_KIND", "kind", kind)
        if not op_ref or not subject:
            raise CorrelationError("MISSING_OPERATION_REF", "op_ref/subject")
        clean, receipt = _redact_payload(payload)
        self._seq += 1
        record_id = f"rec-w55-{self._seq:04d}"
        body = {
            "kind": kind, "op_ref": op_ref, "subject": subject,
            "upstream_ref": upstream_ref, "status": status,
            "payload": clean, "run_count": int(run_count),
        }
        record = {
            "record_id": record_id,
            "schemaVersion": SCHEMA_VERSION,
            "kind": kind,
            "op_ref": op_ref,
            "subject": subject,
            "upstream_ref": upstream_ref,
            "status": status,
            "run_count": int(run_count),
            "digest": digest_of(body),
            "created_at": self.now,
            "scope": dict(self.context),
            "redaction": receipt,
            "boundary": dict(BOUNDARY),
        }
        self._records.append(record)
        return record

    def record_rejection(self, op_ref: str, subject: str, reason: str, *,
                         upstream_ref: str | None = None,
                         payload: dict | None = None) -> dict:
        """拒绝事件：固定记录原因引用，正文经脱敏后入库。"""
        body = {"reason": reason}
        if payload:
            body.update(payload)
        return self.record("rejection", op_ref, subject, body,
                           upstream_ref=upstream_ref, status="rejected")

    def records_for(self, op_ref: str) -> list[dict]:
        return [r for r in self._records if r["op_ref"] == op_ref]

    def operation_count(self, op_ref: str) -> int:
        """原操作次数：只取执行记录登记值，通知投递不得回写。"""
        counts = [r["run_count"] for r in self.records_for(op_ref) if r["kind"] == "execution"]
        return max(counts) if counts else 0

    # ---------- 关联链 ----------
    def correlate(self, op_ref: str) -> dict:
        """按上游引用串联同一操作引用的记录；跨引用断链记入 isolated/rejected。"""
        records = self.records_for(op_ref)
        by_upstream: dict[str, dict] = {}
        for rec in records:
            if rec["upstream_ref"]:
                by_upstream[rec["upstream_ref"]] = rec
        chain: list[dict] = []
        rejected: list[dict] = []
        heads = [r for r in records if not r["upstream_ref"]]
        current = heads[0] if heads else (records[0] if records else None)
        visited = set()
        while current and current["record_id"] not in visited:
            visited.add(current["record_id"])
            chain.append({
                "record_id": current["record_id"],
                "kind": current["kind"],
                "op_ref": current["op_ref"],
                "subject_ref": current["subject"],
                "upstream_ref": current["upstream_ref"],
                "digest": current["digest"],
            })
            nxt = by_upstream.get(current["record_id"])
            if nxt is None and current["upstream_ref"] is None:
                break
            current = nxt
        linked = {node["record_id"] for node in chain}
        isolated = [r["record_id"] for r in records if r["record_id"] not in linked]
        for rec in records:
            if rec["upstream_ref"] and not any(
                    r["record_id"] == rec["upstream_ref"] for r in records):
                rejected.append({"record_id": rec["record_id"],
                                 "reason": "UPSTREAM_REF_NOT_IN_OPERATION"})
        return {"op_ref": op_ref, "chain": chain, "isolated": isolated,
                "rejected": rejected}

    # ---------- 鉴权 ----------
    def _authenticate(self, actor: dict) -> tuple[bool, str | None]:
        """重新鉴权：身份有效、角色未撤、作用域与台账上下文一致。"""
        if not actor.get("active", True):
            return False, "ACTOR_INACTIVE"
        if actor.get("expires_at") and self.now >= actor["expires_at"]:
            return False, "ACTOR_EXPIRED"
        if not actor.get("roles"):
            return False, "ROLE_REVOKED"
        actor_scope = actor.get("scope") or {}
        for key in ("workspace_id", "app"):
            if actor_scope.get(key) != self.context.get(key):
                return False, "SCOPE_MISMATCH"
        return True, None

    def _permits(self, actor: dict, record: dict) -> tuple[bool, str]:
        roles = set(actor.get("roles") or [])
        share = self._shares.get(actor["actor_id"], set())
        if "recipient" in roles:
            # 接收人只可读交接清单内记录，角色本身不携带类别读权限
            return (record["record_id"] in share, "NOT_IN_SCOPE")
        allowed = set()
        for role in roles:
            allowed |= ROLE_KINDS.get(role, set())
        if record["kind"] not in allowed:
            return False, "NOT_IN_SCOPE"
        return True, "OK"

    def _public_view(self, record: dict) -> dict:
        """公开脱敏视图：只留引用、类别、状态、摘要与上游引用，不带正文。"""
        return {
            "record_id": record["record_id"],
            "kind": record["kind"],
            "op_ref": record["op_ref"],
            "subject": record["subject"],
            "status": record["status"],
            "upstream_ref": record["upstream_ref"],
            "digest": record["digest"],
            "created_at": record["created_at"],
            "redaction": record["redaction"],
            "boundary": dict(BOUNDARY),
        }

    def view(self, record_id: str, actor: dict) -> dict:
        """读取单条记录；每次读取重新鉴权，拒绝信封不携带正文。"""
        record = next((r for r in self._records if r["record_id"] == record_id), None)
        if record is None:
            raise CorrelationError("RECORD_NOT_FOUND", "record_id", record_id)
        ok, reason = self._authenticate(actor)
        if not ok:
            self._denial_event(record, actor, reason)
            return self._denied_envelope(record, reason)
        permitted, perm_reason = self._permits(actor, record)
        if not permitted:
            self._denial_event(record, actor, perm_reason)
            return self._denied_envelope(record, perm_reason)
        return {"state": "ok", "record": self._public_view(record)}

    def _denied_envelope(self, record: dict, reason: str) -> dict:
        return {
            "state": "denied",
            "error_code": "FORBIDDEN",
            "reason": reason,
            "record_id": record["record_id"],
            "kind": record["kind"],
            "op_ref": record["op_ref"],
        }

    def _denial_event(self, record: dict, actor: dict, reason: str) -> None:
        """拒绝访问留痕：只记主体引用、原因与被拒记录引用，不含正文。"""
        self.record_rejection(
            record["op_ref"], actor.get("actor_id", "anonymous"),
            f"access-denied:{reason}", upstream_ref=record["record_id"],
            payload={"denied_record": record["record_id"]})

    # ---------- 交接 ----------
    def grant_handoff(self, *, to_actor: dict, record_refs: list[str],
                      reason: str, channel: str = "inbox") -> dict:
        """生成交接清单：只含记录标识、类别与摘要，不携带正文或秘密。"""
        refs = []
        for ref in record_refs:
            record = next((r for r in self._records if r["record_id"] == ref), None)
            if record is None:
                raise CorrelationError("UNKNOWN_HANDOFF_REF", "record_refs", ref)
            refs.append({"record_id": record["record_id"], "kind": record["kind"],
                         "digest": record["digest"]})
        self._handoff_seq += 1
        handoff_id = f"ho-w55-{self._handoff_seq:04d}"
        self._shares.setdefault(to_actor["actor_id"], set()).update(record_refs)
        return {
            "handoff_id": handoff_id,
            "schemaVersion": SCHEMA_VERSION,
            "kind": "audit-handoff",
            "to": to_actor["actor_id"],
            "reason": reason,
            "channel": channel,
            "refs": refs,
            "created_at": self.now,
            "expires_at": None,
            "boundary": dict(BOUNDARY),
        }

    def receive_handoff(self, handoff: dict, actor: dict) -> dict:
        """接收交接：重新鉴权后按当前权限投影可见记录，交接不扩展授权。"""
        ok, reason = self._authenticate(actor)
        if not ok:
            return {"state": "denied", "reason": reason, "handoff_id": handoff["handoff_id"],
                    "actor_ref": actor.get("actor_id"), "reauthenticated": True,
                    "visible": [], "denied": list(handoff["refs"])}
        if actor["actor_id"] != handoff["to"]:
            return {"state": "denied", "reason": "ACTOR_NOT_MATCH",
                    "handoff_id": handoff["handoff_id"],
                    "actor_ref": actor.get("actor_id"), "reauthenticated": True,
                    "visible": [], "denied": list(handoff["refs"])}
        visible, denied = [], []
        op_ref = None
        for ref in handoff["refs"]:
            view = self.view(ref["record_id"], actor)
            if view["state"] == "ok":
                visible.append(view["record"])
                op_ref = op_ref or view["record"]["op_ref"]
            else:
                denied.append({"record_id": ref["record_id"], "reason": view["reason"]})
        if op_ref is None:
            first = next((r for r in self._records if r["record_id"] == handoff["refs"][0]["record_id"]), None)
            op_ref = first["op_ref"] if first else None
        return {"state": "ok", "handoff_id": handoff["handoff_id"],
                "actor_ref": actor["actor_id"], "reauthenticated": True,
                "visible": visible, "denied": denied,
                "chain": self.correlate(op_ref) if op_ref else {"op_ref": None, "chain": [], "isolated": [], "rejected": []}}

    # ---------- 通知（与执行去重独立） ----------
    def dispatch_notice(self, record_id: str, channel: str = "inbox") -> dict:
        """投递审计通知；失败可重复投递，不重放原操作、不回写操作次数。"""
        record = next((r for r in self._records if r["record_id"] == record_id), None)
        if record is None:
            raise CorrelationError("UNKNOWN_NOTICE_REF", "record_id", record_id)
        if not self.dispatch_enabled:
            return {"state": "disabled", "attempts": 0, "record_ref": record_id,
                    "channel": channel, "replayed": False}
        attempts = self._attempts.setdefault(record_id, [])
        # 夹具内 smtp-down 模拟故障通道；其余通道视为可达
        state = "failed" if channel == "smtp-down" else "delivered"
        attempts.append({"channel": channel, "state": state, "at": self.now})
        return {"state": state, "attempts": len(attempts), "record_ref": record_id,
                "channel": channel, "replayed": False}

    def open_todos(self, actor: dict) -> list[dict]:
        """待办查询：重新鉴权并按当前权限过滤，不依赖通知通道。

        已登记（recorded）与待处理（pending）视为开放待办；拒绝（rejected）为终态。
        """
        ok, reason = self._authenticate(actor)
        if not ok:
            return []
        todos = []
        for record in self._records:
            if record["status"] == "rejected":
                continue
            permitted, _ = self._permits(actor, record)
            if permitted:
                todos.append(self._public_view(record))
        return todos
