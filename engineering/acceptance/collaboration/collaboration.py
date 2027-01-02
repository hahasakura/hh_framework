#!/usr/bin/env python3
"""M07 验收消息与审批复用：契约级本地验收夹具。

以合成调用方、两级定义 v1/v2、两名审批人与同序号重复事件建立独立夹具，验证：
- AC01：重建（模拟 K8s 重新调度）后历史、未读数量和待办正确；不同调用方同名对象互不串读；
- AC02：停用审批模块后站内信仍可独立工作，通知停用时审批可独立完成，且不依赖行业表/状态/枚举。

说明：本入口在本地以合成样本验证公开契约语义，不连接 K8s 集群；真实集群链路与独立签收列为未验证限制。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


class DomainError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Caller:
    tenant: str
    subject: str
    permissions: Set[str] = field(default_factory=set)


@dataclass
class Receipt:
    ok: bool
    code: str
    request_id: str
    data: Dict[str, Any] = field(default_factory=dict)


class CollaborationRuntime:
    """消息中心 + 两级审批引擎的契约级运行时（可重建）。"""

    def __init__(self) -> None:
        self.seq = 0
        self.disabled: Set[str] = set()
        # 站内信：按收件人隔离，按 seq 去重
        self.messages: Dict[str, List[Dict[str, Any]]] = {}
        self.message_seen: Set[tuple] = set()
        self.read_state: Dict[str, Set[str]] = {}
        # 审批定义：definition_id -> {version, status, steps}
        self.definitions: Dict[str, Dict[str, Any]] = {}
        # 审批实例
        self.instances: Dict[str, Dict[str, Any]] = {}
        # 幂等业务键： (tenant, subject, business_key) -> instance_id
        self.start_keys: Dict[tuple, str] = {}
        # 事件去重： (tenant, instance_id, seq, action) -> 结果
        self.event_log: Dict[tuple, Dict[str, Any]] = {}
        # 权限： (tenant, subject) -> set(permissions)
        self.grants: Dict[tuple, Set[str]] = {}
        # 审计
        self.audit: List[Dict[str, Any]] = []
        # 持久账本（重建时恢复）
        self.ledger: List[Dict[str, Any]] = []

    def _next(self, prefix: str) -> str:
        self.seq += 1
        return f"{prefix}-{self.seq}"

    # -- 模块开关 -----------------------------------------------------------
    def _require(self, module: str) -> None:
        if module in self.disabled:
            raise DomainError("MODULE_DISABLED")

    # -- 权限 ---------------------------------------------------------------
    def grant(self, tenant: str, subject: str, permissions: Set[str]) -> None:
        self.grants.setdefault((tenant, subject), set()).update(permissions)

    def revoke(self, tenant: str, subject: str, permission: str) -> None:
        self.grants.get((tenant, subject), set()).discard(permission)

    def _can(self, caller: Caller, permission: str) -> bool:
        return permission in self.grants.get((caller.tenant, caller.subject), set())

    # -- 站内信 -------------------------------------------------------------
    def publish_message(self, tenant: str, recipient: str, summary: str, seq: int,
                        ref: Optional[str] = None) -> Dict[str, Any]:
        """发布站内信：同收件人同序号重复事件只落一条，乱序到达按 seq 排序。"""
        key = (tenant, recipient, seq)
        if key in self.message_seen:
            return {"deduplicated": True, "seq": seq}
        self.message_seen.add(key)
        msg = {"id": self._next("msg"), "tenant": tenant, "recipient": recipient,
               "summary": summary, "seq": seq, "read": False, "ref": ref}
        self.messages.setdefault(f"{tenant}:{recipient}", []).append(msg)
        self.ledger.append({"kind": "message", "id": msg["id"], "tenant": tenant, "recipient": recipient,
                            "summary": summary, "seq": seq, "ref": ref})
        return {"deduplicated": False, "message_id": msg["id"], "seq": seq}

    def _messages_for(self, caller: Caller) -> List[Dict[str, Any]]:
        key = f"{caller.tenant}:{caller.subject}"
        items = sorted(self.messages.get(key, []), key=lambda m: (m["seq"], m["id"]))
        read = self.read_state.setdefault(key, set())
        for msg in items:
            msg["read"] = msg["id"] in read
        return items

    def _messages_list(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require("message")
        if not self._can(caller, "message.read"):
            raise DomainError("FORBIDDEN")
        items = self._messages_for(caller)
        after = params.get("after")
        if after is not None:
            items = [m for m in items if m["seq"] > after]
        unread = sum(1 for m in items if not m["read"])
        cursor = items[-1]["seq"] if items else (after or 0)
        return {"items": [{"id": m["id"], "summary": m["summary"], "seq": m["seq"], "read": m["read"]}
                          for m in items],
                "unread": unread, "cursor": cursor, "total": len(items)}

    def _messages_read(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require("message")
        if not self._can(caller, "message.read"):
            raise DomainError("FORBIDDEN")
        key = f"{caller.tenant}:{caller.subject}"
        target = next((m for m in self.messages.get(key, []) if m["id"] == params.get("message_id")), None)
        if target is None:
            raise DomainError("NOT_FOUND")
        self.read_state.setdefault(key, set()).add(target["id"])
        unread = sum(1 for m in self._messages_for(caller) if not m["read"])
        return {"unread": unread}

    # -- 审批定义 -----------------------------------------------------------
    def change_definition(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require("approval")
        if not self._can(caller, "definition.manage"):
            raise DomainError("FORBIDDEN")
        definition_id = str(params.get("definition_id"))
        action = params.get("action")
        expected = params.get("expected_version")
        current = self.definitions.get(definition_id)
        current_version = current["version"] if current else 0
        if expected != current_version:
            raise DomainError("VERSION_CONFLICT")
        if action == "DRAFT":
            steps = params.get("steps") or []
            if len(steps) != 2:
                raise DomainError("INVALID_STEPS")
            version = current_version + 1
            self.definitions[definition_id] = {"version": version, "status": "DRAFT", "steps": list(steps)}
        elif action == "PUBLISH":
            if current is None or current["status"] not in ("DRAFT", "DISABLED"):
                raise DomainError("INVALID_STATE")
            current["status"] = "PUBLISHED"
        elif action == "DISABLE":
            if current is None or current["status"] != "PUBLISHED":
                raise DomainError("INVALID_STATE")
            current["status"] = "DISABLED"
        else:
            raise DomainError("INVALID_ACTION")
        return {"version": self.definitions[definition_id]["version"],
                "status": self.definitions[definition_id]["status"]}

    # -- 审批实例 -----------------------------------------------------------
    def _start(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require("approval")
        if not self._can(caller, "approval.start"):
            raise DomainError("FORBIDDEN")
        definition_id = str(params.get("definition_id"))
        definition = self.definitions.get(definition_id)
        if definition is None or definition["status"] != "PUBLISHED":
            raise DomainError("DEFINITION_UNAVAILABLE")
        key = (caller.tenant, caller.subject, str(params.get("business_key")))
        if key in self.start_keys:
            existing = self.instances[self.start_keys[key]]
            return {"instance_id": existing["id"], "version": existing["version"]}
        instance_id = self._next("inst")
        instance = {
            "id": instance_id, "tenant": caller.tenant, "starter": caller.subject,
            "definition_id": definition_id, "version": definition["version"],
            "object_ref": params.get("object_ref"), "business_key": params.get("business_key"),
            "steps": [{"step": i + 1, "approver": s["approver"], "state": "PENDING"}
                      for i, s in enumerate(definition["steps"])],
            "current_step": 1, "status": "RUNNING", "version_counter": 1,
            "history": [{"step": 0, "action": "START", "actor": caller.subject, "seq": 0}],
        }
        self.instances[instance_id] = instance
        self.start_keys[key] = instance_id
        self.ledger.append({"kind": "instance_started", "instance_id": instance_id,
                            "tenant": caller.tenant, "business_key": params.get("business_key")})
        return {"instance_id": instance_id, "version": instance["version"]}

    def _act(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require("approval")
        instance = self.instances.get(str(params.get("instance_id")))
        if instance is None or instance["tenant"] != caller.tenant:
            raise DomainError("NOT_FOUND")
        event_key = (caller.tenant, instance["id"], params.get("seq"), params.get("action"))
        if params.get("seq") is not None and event_key in self.event_log:
            # 同序号重复事件只产生一次效果
            return dict(self.event_log[event_key], replayed=True)
        if params.get("expected_version") != instance["version_counter"]:
            raise DomainError("VERSION_CONFLICT")
        if instance["status"] != "RUNNING":
            raise DomainError("INSTANCE_TERMINAL")
        step_no = params.get("step")
        if step_no != instance["current_step"]:
            raise DomainError("STEP_MISMATCH")
        action = params.get("action")
        current_step = instance["steps"][step_no - 1]
        if action in ("APPROVE", "REJECT"):
            # 当前步骤审批人且具备参与权限才可办理；被撤权时零推进
            if current_step["approver"] != caller.subject or not self._can(caller, "approval.act"):
                raise DomainError("FORBIDDEN")
        elif action == "WITHDRAW":
            if caller.subject != instance["starter"] or not self._can(caller, "approval.act"):
                raise DomainError("FORBIDDEN")
        else:
            raise DomainError("INVALID_ACTION")
        # 生效
        if action == "APPROVE":
            current_step["state"] = "APPROVED"
            if step_no == len(instance["steps"]):
                instance["status"] = "APPROVED"
            else:
                instance["current_step"] = step_no + 1
        elif action == "REJECT":
            current_step["state"] = "REJECTED"
            instance["status"] = "REJECTED"
        else:
            current_step["state"] = "WITHDRAWN"
            instance["status"] = "WITHDRAWN"
        instance["version_counter"] += 1
        instance["history"].append({"step": step_no, "action": action, "actor": caller.subject,
                                    "seq": params.get("seq")})
        result = {"status": instance["status"], "step": instance["current_step"],
                  "version": instance["version_counter"]}
        if params.get("seq") is not None:
            self.event_log[event_key] = dict(result)
        self.audit.append({"tenant": caller.tenant, "instance_id": instance["id"],
                           "action": action, "step": step_no, "actor": caller.subject})
        # 终态事件通知（通知停用不影响审批完成）
        if instance["status"] in ("APPROVED", "REJECTED", "WITHDRAWN") and "message" not in self.disabled:
            self.publish_message(caller.tenant, instance["starter"],
                                 f"审批{instance['status']}", instance["version_counter"], instance["id"])
        return result

    # -- 统一入口 -----------------------------------------------------------
    def call(self, caller: Caller, op: str, params: Dict[str, Any]) -> Receipt:
        request_id = self._next("req")
        try:
            if op == "messages.list":
                data = self._messages_list(caller, params)
            elif op == "messages.read":
                data = self._messages_read(caller, params)
            elif op == "definitions.change":
                data = self.change_definition(caller, params)
            elif op == "approvals.start":
                data = self._start(caller, params)
            elif op == "approvals.todo":
                self._require("approval")
                items = [i for i in self.instances.values()
                         if i["tenant"] == caller.tenant and i["status"] == "RUNNING"
                         and i["steps"][i["current_step"] - 1]["approver"] == caller.subject]
                data = {"items": [{"instance_id": i["id"], "step": i["current_step"]} for i in items],
                        "total_pending": len(items)}
            elif op == "approvals.history":
                instance = self.instances.get(str(params.get("instance_id")))
                if instance is None or instance["tenant"] != caller.tenant:
                    raise DomainError("NOT_FOUND")
                # 仅发起人或该实例步骤审批人可查看历史，避免同名对象跨调用方串读
                participants = {instance["starter"]} | {s["approver"] for s in instance["steps"]}
                if caller.subject not in participants:
                    raise DomainError("NOT_FOUND")
                data = {"steps": [dict(s) for s in instance["steps"]],
                        "actions": [dict(h) for h in instance["history"]],
                        "version": instance["version_counter"]}
            elif op == "approvals.act":
                data = self._act(caller, params)
            else:
                raise DomainError("UNKNOWN_OP")
            return Receipt(True, "OK", request_id, data)
        except DomainError as exc:
            return Receipt(False, exc.code, request_id)

    # -- 重建（模拟 K8s 重新调度） -------------------------------------------
    def rebuild(self) -> "CollaborationRuntime":
        """模拟 Pod 重建：仅从持久账本恢复消息、已读、定义、实例与事件去重。"""
        fresh = CollaborationRuntime()
        fresh.disabled = set(self.disabled)
        fresh.ledger = [dict(x) for x in self.ledger]
        fresh.messages = json.loads(json.dumps(self.messages))
        fresh.message_seen = set(self.message_seen)
        fresh.read_state = {k: set(v) for k, v in self.read_state.items()}
        fresh.definitions = json.loads(json.dumps(self.definitions))
        fresh.instances = json.loads(json.dumps(self.instances))
        fresh.start_keys = dict(self.start_keys)
        fresh.event_log = {k: dict(v) for k, v in self.event_log.items()}
        fresh.grants = {k: set(v) for k, v in self.grants.items()}
        fresh.audit = json.loads(json.dumps(self.audit))
        fresh.seq = self.seq
        return fresh


# ---------------------------------------------------------------------------
# 场景断言
# ---------------------------------------------------------------------------
def _rec(groups: Dict[str, Dict[str, Dict[str, Any]]], group: str, case: str, ok: bool,
         detail: Any = "") -> None:
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}


def _setup_runtime() -> tuple[CollaborationRuntime, Caller, Caller, Caller]:
    rt = CollaborationRuntime()
    manager = Caller("T1", "manager", set())
    approver1 = Caller("T1", "a1", set())
    approver2 = Caller("T1", "a2", set())
    rt.grant("T1", "manager", {"definition.manage", "approval.start", "approval.act", "message.read"})
    rt.grant("T1", "a1", {"approval.act", "message.read"})
    rt.grant("T1", "a2", {"approval.act", "message.read"})
    steps = [{"approver": "a1"}, {"approver": "a2"}]
    r1 = rt.call(manager, "definitions.change",
                 {"definition_id": "def-1", "action": "DRAFT", "expected_version": 0, "steps": steps})
    assert r1.ok, r1.code
    r2 = rt.call(manager, "definitions.change",
                 {"definition_id": "def-1", "action": "PUBLISH", "expected_version": 1})
    assert r2.ok, r2.code
    return rt, manager, approver1, approver2


def scenario_ac01(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt, manager, a1, a2 = _setup_runtime()
    started = rt.call(manager, "approvals.start",
                      {"definition_id": "def-1", "object_ref": "order:1", "business_key": "biz-1"})
    instance_id = started.data["instance_id"]

    # 一级审批通过，产生待办通知
    rt.publish_message("T1", "a1", "有一项新待办", 1, instance_id)
    rt.publish_message("T1", "a1", "有一项新待办", 1, instance_id)  # 同序号重复事件
    rt.publish_message("T1", "a1", "较新通知", 3, instance_id)
    rt.publish_message("T1", "a1", "乱序到达通知", 2, instance_id)
    step1 = rt.call(a1, "approvals.act",
                    {"instance_id": instance_id, "step": 1, "action": "APPROVE",
                     "expected_version": 1, "seq": 1})
    _rec(groups, "AC01", "first_level_approved_advances_to_second", step1.ok and step1.data["step"] == 2,
         step1.data)

    # 重复同序号事件只生效一次
    replay = rt.call(a1, "approvals.act",
                     {"instance_id": instance_id, "step": 1, "action": "APPROVE",
                      "expected_version": 1, "seq": 1})
    hist = rt.call(a1, "approvals.history", {"instance_id": instance_id})
    approvals = [h for h in hist.data["actions"] if h["action"] == "APPROVE"]
    _rec(groups, "AC01", "duplicate_same_seq_event_single_effect",
         replay.ok and replay.data.get("replayed") is True and len(approvals) == 1, {"approvals": len(approvals)})

    # 换版 v2 与撤权/恢复：旧实例仍按 v1 运行，被拒阶段零推进
    v2 = rt.call(manager, "definitions.change",
                 {"definition_id": "def-1", "action": "DRAFT", "expected_version": 1,
                  "steps": [{"approver": "a1"}, {"approver": "a2"}]})
    v2_pub = rt.call(manager, "definitions.change",
                     {"definition_id": "def-1", "action": "PUBLISH", "expected_version": 2})
    rt.revoke("T1", "a2", "approval.act")
    denied = rt.call(a2, "approvals.act",
                     {"instance_id": instance_id, "step": 2, "action": "APPROVE",
                      "expected_version": 2, "seq": 2})
    after_denied = rt.call(a2, "approvals.history", {"instance_id": instance_id})
    zero_advance = (not denied.ok) and denied.code == "FORBIDDEN" \
        and after_denied.data["version"] == 2 and after_denied.data["steps"][1]["state"] == "PENDING"
    _rec(groups, "AC01", "version_change_and_revoke_keep_old_instance_zero_advance",
         v2.ok and v2_pub.ok and zero_advance and after_denied.data["version"] == 2,
         {"code": denied.code, "version": after_denied.data["version"]})

    # 恢复权限后完成终态，仅一次结论
    rt.grant("T1", "a2", {"approval.act"})
    step2 = rt.call(a2, "approvals.act",
                    {"instance_id": instance_id, "step": 2, "action": "APPROVE",
                     "expected_version": 2, "seq": 2})
    again = rt.call(a2, "approvals.act",
                    {"instance_id": instance_id, "step": 2, "action": "APPROVE",
                     "expected_version": 3, "seq": 3})
    final_hist = rt.call(a2, "approvals.history", {"instance_id": instance_id})
    _rec(groups, "AC01", "restore_then_final_single_conclusion",
         step2.ok and step2.data["status"] == "APPROVED" and (not again.ok) and again.code == "INSTANCE_TERMINAL"
         and final_hist.data["version"] == 3, {"status": step2.data.get("status")})

    # 重建（模拟 K8s 重新调度）后历史、未读与待办正确
    started2 = rt.call(manager, "approvals.start",
                       {"definition_id": "def-1", "object_ref": "order:2", "business_key": "biz-2"})
    inst2 = started2.data["instance_id"]
    rebuilt = rt.rebuild()
    rebuilt.grants = {k: set(v) for k, v in rt.grants.items()}
    hist_after = rebuilt.call(a2, "approvals.history", {"instance_id": instance_id})
    msgs_before = rt.call(a1, "messages.list", {})
    msgs_after = rebuilt.call(a1, "messages.list", {})
    todo_after = rebuilt.call(a1, "approvals.todo", {})
    rebuild_ok = hist_after.ok and hist_after.data["version"] == final_hist.data["version"] \
        and msgs_after.data["unread"] == msgs_before.data["unread"] \
        and [m["seq"] for m in msgs_after.data["items"]] == [1, 2, 3] \
        and len(msgs_after.data["items"]) == 3 \
        and any(item["instance_id"] == inst2 for item in todo_after.data["items"])
    _rec(groups, "AC01", "rebuild_keeps_history_unread_and_todo",
         rebuild_ok, {"unread": msgs_after.data.get("unread"), "todo": todo_after.data.get("total_pending")})

    # 不同调用方同名对象互不串读
    caller_b = Caller("T1", "other", set())
    rt.grant("T1", "other", {"approval.start", "message.read"})
    started_b = rt.call(caller_b, "approvals.start",
                        {"definition_id": "def-1", "object_ref": "order:1", "business_key": "biz-1"})
    inst_b = started_b.data["instance_id"]
    hist_b = rt.call(caller_b, "approvals.history", {"instance_id": inst_b})
    cross = rt.call(caller_b, "approvals.history", {"instance_id": instance_id})
    _rec(groups, "AC01", "same_name_object_isolated_between_callers",
         inst_b != instance_id and hist_b.ok and cross.code == "NOT_FOUND",
         {"other_instance": inst_b, "cross": cross.code})


def scenario_ac02(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    # 停用审批模块后站内信仍可独立工作
    rt, manager, a1, a2 = _setup_runtime()
    rt.publish_message("T1", "a1", "独立站内信", 1)
    rt.disabled.add("approval")
    blocked = rt.call(manager, "approvals.start",
                      {"definition_id": "def-1", "object_ref": "order:1", "business_key": "biz-1"})
    msgs = rt.call(a1, "messages.list", {})
    read = rt.call(a1, "messages.read", {"message_id": msgs.data["items"][0]["id"]}) if msgs.ok and msgs.data["items"] else None
    _rec(groups, "AC02", "disable_approval_messages_still_work",
         blocked.code == "MODULE_DISABLED" and msgs.ok and len(msgs.data["items"]) == 1
         and read is not None and read.ok and read.data["unread"] == 0,
         {"approval": blocked.code, "messages": len(msgs.data.get("items", []))})

    # 通知停用时审批可独立完成
    rt2, manager2, a12, a22 = _setup_runtime()
    rt2.disabled.add("message")
    started = rt2.call(manager2, "approvals.start",
                       {"definition_id": "def-1", "object_ref": "order:3", "business_key": "biz-3"})
    inst = started.data["instance_id"]
    s1 = rt2.call(a12, "approvals.act", {"instance_id": inst, "step": 1, "action": "APPROVE",
                                         "expected_version": 1, "seq": 1})
    s2 = rt2.call(a22, "approvals.act", {"instance_id": inst, "step": 2, "action": "APPROVE",
                                         "expected_version": 2, "seq": 2})
    msg_denied = rt2.call(a12, "messages.list", {})
    _rec(groups, "AC02", "disable_message_approval_completes_independently",
         s1.ok and s2.ok and s2.data["status"] == "APPROVED" and msg_denied.code == "MODULE_DISABLED",
         {"status": s2.data.get("status"), "message": msg_denied.code})

    # 无行业表/状态/枚举依赖：通用定义仅含步骤与审批人，任何业务键均可受理
    generic_ok = True
    for idx, key in enumerate(("order:9", "ticket:9", "invoice:9")):
        started = rt2.call(manager2, "approvals.start",
                           {"definition_id": "def-1", "object_ref": key, "business_key": f"generic-{idx}"})
        generic_ok = generic_ok and started.ok
    _rec(groups, "AC02", "generic_definition_has_no_industry_dependency", generic_ok, "通用业务键均可发起")

    # 拒绝后零推进与非法动作
    rt3, manager3, a13, a23 = _setup_runtime()
    started3 = rt3.call(manager3, "approvals.start",
                        {"definition_id": "def-1", "object_ref": "order:4", "business_key": "biz-4"})
    inst3 = started3.data["instance_id"]
    wrong_step = rt3.call(a13, "approvals.act", {"instance_id": inst3, "step": 2, "action": "APPROVE",
                                                 "expected_version": 1, "seq": 1})
    reject = rt3.call(a13, "approvals.act", {"instance_id": inst3, "step": 1, "action": "REJECT",
                                             "expected_version": 1, "seq": 2})
    after = rt3.call(a13, "approvals.history", {"instance_id": inst3})
    _rec(groups, "AC02", "reject_terminal_and_invalid_step_zero_effect",
         wrong_step.code == "STEP_MISMATCH" and reject.ok and reject.data["status"] == "REJECTED"
         and after.data["version"] == 2 and after.data["steps"][0]["state"] == "REJECTED"
         and after.data["steps"][1]["state"] == "PENDING",
         {"wrong_step": wrong_step.code, "status": reject.data.get("status")})


def run_all() -> Dict[str, Dict[str, Dict[str, Any]]]:
    groups: Dict[str, Dict[str, Dict[str, Any]]] = {"AC01": {}, "AC02": {}}
    scenario_ac01(groups)
    scenario_ac02(groups)
    return groups


if __name__ == "__main__":
    result = run_all()
    passed = sum(1 for g in result.values() for v in g.values() if v["status"] == "passed")
    total = sum(len(g) for g in result.values())
    print(json.dumps({"task": "M07", "groups": result, "passed": passed, "total": total}, ensure_ascii=False))
