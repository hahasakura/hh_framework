#!/usr/bin/env python3
"""R08 调用方重试与幂等夹具：同键幂等复用、超时待核对、键冲突、旧版本乱序保护。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class Context:
    tenant: str
    audience: str
    scopes: Tuple[str, ...] = ("*",)
    expired: bool = False


@dataclass
class Decision:
    allowed: bool
    status: str
    reason: str
    result: Any = None
    sent: int = 0
    business_effect: bool = False
    reused: bool = False


@dataclass
class _Record:
    params: Tuple[Tuple[str, Any], ...]
    status: str
    result: Any = None
    reason: str = ""


class RetryCaller:
    def __init__(self) -> None:
        self.ledger: Dict[Tuple[str, str], _Record] = {}
        self.pending_by_params: Dict[Tuple[str, Tuple[Tuple[str, Any], ...]], str] = {}
        self.send_count: Dict[Tuple[str, str], int] = {}
        self.effect_count: Dict[Tuple[str, str], int] = {}
        self.seen_events = set()
        self.resource_versions: Dict[str, Tuple[int, Any]] = {}
        self.events_applied = 0

    @staticmethod
    def _norm(params: Dict[str, Any]) -> Tuple[Tuple[str, Any], ...]:
        return tuple(sorted((params or {}).items()))

    def _validate(self, scope: str, context: Optional[Context], target_audience: str) -> Optional[Decision]:
        if context is None or context.expired:
            return Decision(False, "REJECTED", "CONTEXT_EXPIRED")
        if context.audience != target_audience:
            return Decision(False, "REJECTED", "AUDIENCE_MISMATCH")
        if "*" not in context.scopes and scope not in context.scopes:
            return Decision(False, "REJECTED", "OUT_OF_SCOPE")
        return None

    def call(self, scope: str, key: str, params: Dict[str, Any], context: Optional[Context],
             target_audience: str, transport: Callable[[str, str, Dict[str, Any]], Any]) -> Decision:
        invalid = self._validate(scope, context, target_audience)
        if invalid is not None:
            return invalid
        norm = self._norm(params)
        ledger_key = (scope, key)
        existing = self.ledger.get(ledger_key)
        if existing is not None:
            if existing.params != norm:
                return Decision(False, "REJECTED", "KEY_CONFLICT")
            if existing.status == "AUTHORIZED":
                return Decision(True, "AUTHORIZED", "REUSED_RESULT", result=existing.result, reused=True)
            return Decision(False, "NEEDS_VERIFY", "RESULT_UNKNOWN_OR_NEEDS_VERIFY")
        pending_key = self.pending_by_params.get((scope, norm))
        if pending_key is not None and pending_key != key:
            return Decision(False, "NEEDS_VERIFY", "ORIGINAL_RESULT_UNKNOWN_USE_SAME_KEY")
        self.send_count[ledger_key] = self.send_count.get(ledger_key, 0) + 1
        try:
            result = transport(scope, key, params or {})
        except TimeoutError:
            self.ledger[ledger_key] = _Record(norm, "NEEDS_VERIFY", None, "RESULT_UNKNOWN")
            self.pending_by_params[(scope, norm)] = key
            return Decision(False, "NEEDS_VERIFY", "RESULT_UNKNOWN", sent=1)
        self.ledger[ledger_key] = _Record(norm, "AUTHORIZED", result, "")
        self.effect_count[ledger_key] = self.effect_count.get(ledger_key, 0) + 1
        self.pending_by_params.pop((scope, norm), None)
        return Decision(True, "AUTHORIZED", "OK", result=result, sent=1, business_effect=True)

    def query(self, scope: str, key: str, query_func: Callable[[str, str], Optional[Any]]) -> Decision:
        ledger_key = (scope, key)
        record = self.ledger.get(ledger_key)
        if record is None:
            return Decision(False, "REJECTED", "KEY_NOT_FOUND")
        if record.status == "AUTHORIZED":
            return Decision(True, "AUTHORIZED", "ALREADY_CONFIRMED", result=record.result, reused=True)
        found = query_func(scope, key)
        if found is None:
            return Decision(False, "NEEDS_VERIFY", "NOT_FOUND_NO_AUTO_RESEND")
        record.status = "AUTHORIZED"
        record.result = found
        record.reason = "QUERY_CONFIRMED"
        self.effect_count[ledger_key] = self.effect_count.get(ledger_key, 0) + 1
        self.pending_by_params.pop((scope, record.params), None)
        return Decision(True, "AUTHORIZED", "QUERY_CONFIRMED", result=found, business_effect=True)

    def replay_event(self, event_id: str, apply_func: Callable[[], None]) -> bool:
        if event_id in self.seen_events:
            return False
        self.seen_events.add(event_id)
        apply_func()
        self.events_applied += 1
        return True

    def apply_state(self, resource_id: str, version: int, value: Any) -> bool:
        current = self.resource_versions.get(resource_id)
        if current is not None and version <= current[0]:
            return False
        self.resource_versions[resource_id] = (version, value)
        return True


def self_test() -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    caller = RetryCaller()
    ctx = Context("t1", "orders")
    sends = []
    def ok_transport(scope, key, params):
        sends.append((scope, key, params))
        return {"order": "O-1", "scope": scope}
    first = caller.call("orders.read", "k1", {"page": 1}, ctx, "orders", ok_transport)
    second = caller.call("orders.read", "k1", {"page": 1}, ctx, "orders", ok_transport)
    ok_ac01 = (first.allowed and first.business_effect and second.allowed and second.reused
               and second.result == first.result and len(sends) == 1
               and caller.effect_count[("orders.read", "k1")] == 1)
    def timeout_transport(scope, key, params):
        sends.append((scope, key, params))
        raise TimeoutError("timeout")
    timeout = caller.call("orders.write", "k2", {"id": 2}, ctx, "orders", timeout_transport)
    queried = caller.query("orders.write", "k2", lambda s, k: {"saved": True})
    queried_again = caller.query("orders.write", "k2", lambda s, k: {"saved": True})
    ok_ac01 = ok_ac01 and (timeout.status == "NEEDS_VERIFY" and timeout.reason == "RESULT_UNKNOWN"
                           and queried.allowed and queried.reason == "QUERY_CONFIRMED"
                           and queried_again.reused
                           and caller.send_count[("orders.write", "k2")] == 1)
    applied = []
    replay1 = caller.replay_event("evt-1", lambda: applied.append("x"))
    replay2 = caller.replay_event("evt-1", lambda: applied.append("x"))
    ok_ac01 = ok_ac01 and replay1 and not replay2 and applied == ["x"]
    ok_ac01 = ok_ac01 and caller.apply_state("order:1", 2, "new") and not caller.apply_state("order:1", 1, "old") \
        and caller.resource_versions["order:1"][1] == "new"
    cases.append({"name": "TEST-074-AC01 same-key reuse/unknown-query/replay-once/out-of-order", "passed": bool(ok_ac01)})

    c2 = RetryCaller()
    sent2 = []
    def t2(scope, key, params):
        sent2.append((key, params))
        if key == "lost":
            raise TimeoutError("lost response")
        return {"ok": True}
    lost = c2.call("orders.write", "lost", {"amount": 10}, ctx, "orders", t2)
    other_key = c2.call("orders.write", "other", {"amount": 10}, ctx, "orders", t2)
    conflict = c2.call("orders.write", "lost", {"amount": 11}, ctx, "orders", t2)
    unchanged = c2.query("orders.write", "lost", lambda s, k: None)
    ok_ac02 = (lost.reason == "RESULT_UNKNOWN" and other_key.reason == "ORIGINAL_RESULT_UNKNOWN_USE_SAME_KEY"
               and conflict.reason == "KEY_CONFLICT" and unchanged.status == "NEEDS_VERIFY"
               and unchanged.reason == "NOT_FOUND_NO_AUTO_RESEND" and len(sent2) == 1)
    cases.append({"name": "TEST-074-AC02 key-conflict/no-key-switch/needs-verify-no-auto-resend", "passed": bool(ok_ac02)})

    c3 = RetryCaller()
    valid = c3.call("orders.read", "a1", {"x": 1}, ctx, "orders", lambda s, k, p: {"value": 1})
    def boom(*_):
        raise AssertionError("must not send")
    wrong_aud = c3.call("orders.read", "a2", {"x": 1}, ctx, "billing", boom)
    expired_ctx = Context("t1", "orders", expired=True)
    expired = c3.call("orders.read", "a3", {"x": 1}, expired_ctx, "orders", boom)
    expired_action2 = c3.call("orders.delete", "a4", {"x": 1}, expired_ctx, "orders", boom)
    same_error_class = expired.reason == expired_action2.reason == "CONTEXT_EXPIRED"
    ok_ac03 = (valid.allowed and valid.business_effect and wrong_aud.reason == "AUDIENCE_MISMATCH"
               and not wrong_aud.business_effect and not expired.business_effect and same_error_class
               and sum(c3.send_count.values()) == 1)
    timeout_c = RetryCaller()
    def timeout_once(scope, key, params):
        raise TimeoutError("network timeout")
    to = timeout_c.call("orders.write", "w1", {"x": 1}, ctx, "orders", timeout_once)
    q1 = timeout_c.query("orders.write", "w1", lambda s, k: {"written": True})
    q2 = timeout_c.query("orders.write", "w1", lambda s, k: {"written": True})
    ok_ac03 = ok_ac03 and (to.status == "NEEDS_VERIFY" and q1.allowed and q2.reused
                           and timeout_c.send_count[("orders.write", "w1")] == 1
                           and timeout_c.effect_count[("orders.write", "w1")] == 1)
    cases.append({"name": "TEST-074-AC03 same-error-class/no-effect-for-invalid-context/verify-no-duplicate-write", "passed": bool(ok_ac03)})
    return cases


if __name__ == "__main__":
    for case in self_test():
        print(("PASS" if case["passed"] else "FAIL"), case["name"])
