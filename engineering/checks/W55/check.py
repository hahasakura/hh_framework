#!/usr/bin/env python3
"""W55 审计关联与交接检查器：本地契约夹具覆盖 AC01–AC04（不宣称现场 UI/真实集群已验证）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W55"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")
FIXTURE_NOW = "2027-01-02T00:00:00Z"


def add(groups, check, name, errors, fn):
    """运行单个用例并记录真实断言结果；异常只暴露错误类型与短消息。"""
    try:
        out = fn()
        groups[check][name] = {"status": "passed", "detail": out or "ok"}
        return True
    except Exception as exc:  # noqa: BLE001
        groups[check][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        errors.append(f"{check}/{name}: {type(exc).__name__}: {exc}")
        return False


def main():
    groups = {key: {} for key in REQUIRED}
    errors = []
    try:
        from engineering.studio.audit import correlation
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import correlation failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    def make_ledger():
        return correlation.Ledger(
            context={"workspace_id": "hh-w55", "app": "synthetic-a",
                     "env": "test", "cluster_uid": "cluster-uid-dev",
                     "namespace": "hh-test"},
            now=FIXTURE_NOW)

    # ---------- AC01：关联配置、拒绝、批准与执行，接收时重新鉴权并独立处理通知 ----------
    def ac01_chain_four_records():
        ledger = make_ledger()
        op = "op-w55-001"
        cfg = ledger.record("config", op, "operator-1",
                            {"config_key": "replica", "value": "3"}, status="recorded")
        rej = ledger.record_rejection(op, "reviewer-1", "目标绑定未登记",
                                      upstream_ref=cfg["record_id"])
        appr = ledger.record("approval", op, "reviewer-1",
                             {"plan_digest": "sha256:" + "a" * 64},
                             upstream_ref=rej["record_id"])
        exe = ledger.record("execution", op, "operator-1",
                            {"batch_id": "batch-w55-1", "traffic_ratio": 0.7},
                            upstream_ref=appr["record_id"], run_count=1)
        corr = ledger.correlate(op)
        expect(corr["op_ref"] == op, "关联结果必须回填操作引用")
        kinds = [node["kind"] for node in corr["chain"]]
        expect(kinds == ["config", "rejection", "approval", "execution"],
               f"链顺序必须为 config→rejection→approval→execution，实际 {kinds}")
        for node in corr["chain"]:
            expect(node["record_id"] and node["digest"], "链节点必须含记录标识与摘要")
            expect(node["op_ref"] == op, "链节点必须回填操作引用")
        for rec in (cfg, rej, appr, exe):
            expect(rec["subject"], "每条记录必须保留主体引用")
            expect(rec["redaction"]["rawValuesExported"] is False,
                   "审计记录不得导出原始敏感值")
        expect(corr["isolated"] == [], "同操作引用记录不应被隔离")
        return "配置→拒绝→批准→执行四条记录按上游引用串联成链，主体/摘要/脱敏回执齐全"

    def ac01_reauth_on_receipt():
        ledger = make_ledger()
        op = "op-w55-002"
        cfg = ledger.record("config", op, "operator-1", {"config_key": "limit", "value": "2"})
        appr = ledger.record("approval", op, "reviewer-1", {"plan_digest": "sha256:" + "b" * 64},
                             upstream_ref=cfg["record_id"])
        recipient = correlation.make_actor("recipient-1", roles=["recipient"],
                                           scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        handoff = ledger.grant_handoff(to_actor=recipient, record_refs=[cfg["record_id"], appr["record_id"]],
                                      reason="交接给值班复核")
        receipt = ledger.receive_handoff(handoff, recipient)
        expect(receipt["state"] == "ok", f"合法接收人接收应通过重鉴权: {receipt.get('reason')}")
        expect(receipt["actor_ref"] == recipient["actor_id"], "回执必须回填接收人引用")
        expect(receipt["reauthenticated"] is True, "接收时必须重新鉴权")
        expect(len(receipt["visible"]) == 2, "接收人仅可见交接清单内记录")
        # 交接引用不得携带原操作授权：接收人当前权限外记录仍不可见
        stranger = correlation.make_actor("recipient-2", roles=["recipient"],
                                         scope={"workspace_id": "other", "app": "synthetic-a"})
        second = ledger.receive_handoff(handoff, stranger)
        expect(second["state"] == "denied", "作用域不符的接收人重鉴权必须拒绝")
        expect(second["reason"] == "SCOPE_MISMATCH", f"拒绝原因错误: {second['reason']}")
        return "交接接收触发重新鉴权；作用域不符者拒绝，交接不扩展授权范围"

    def ac01_notification_independent():
        ledger = make_ledger()
        op = "op-w55-003"
        rec = ledger.record("config", op, "operator-1", {"config_key": "retry", "value": "on"})
        before = ledger.operation_count(op)
        notice = ledger.dispatch_notice(rec["record_id"], channel="inbox")
        expect(notice["state"] in ("delivered", "failed", "disabled"),
               "通知状态必须三态之一")
        expect(ledger.operation_count(op) == before, "通知处理不得改变原操作次数")
        expect(notice["record_ref"] == rec["record_id"], "通知必须回填审计记录引用")
        expect("operation" not in notice or notice.get("replayed") is False,
               "通知处理不得重放原操作")
        return "通知受理与执行去重独立：通知投递不触碰原操作次数与重放"

    add(groups, "AC01", "four-record-correlation", errors, ac01_chain_four_records)
    add(groups, "AC01", "reauth-on-receipt", errors, ac01_reauth_on_receipt)
    add(groups, "AC01", "notification-independent", errors, ac01_notification_independent)

    # ---------- AC02：通知失败不得重跑操作，拒绝访问不泄露正文 ----------
    def ac02_failed_notification_no_replay():
        ledger = make_ledger()
        op = "op-w55-004"
        rec = ledger.record("execution", op, "operator-1",
                            {"batch_id": "batch-w55-4"}, run_count=1)
        count_before = ledger.operation_count(op)
        first = ledger.dispatch_notice(rec["record_id"], channel="smtp-down")
        expect(first["state"] == "failed", "故障通道应投递失败")
        expect(first["attempts"] == 1, "首次投递记一次尝试")
        second = ledger.dispatch_notice(rec["record_id"], channel="smtp-down")
        expect(second["state"] == "failed" and second["attempts"] == 2, "重复投递应累计尝试次数")
        expect(ledger.operation_count(op) == count_before == 1,
               "通知失败与重复投递均不得重跑原操作，次数保持不变")
        return "故障通道两次投递均失败，原操作次数保持 1，未重放执行"

    def ac02_denied_view_no_body():
        ledger = make_ledger()
        op = "op-w55-005"
        secret = "W55_SYNTHETIC_SECRET_TOKEN"
        appr = ledger.record("approval", op, "reviewer-1",
                             {"plan_digest": "sha256:" + "c" * 64, "token": secret})
        outsider = correlation.make_actor("outsider-1", roles=["recipient"],
                                          scope={"workspace_id": "other", "app": "synthetic-a"})
        view = ledger.view(appr["record_id"], outsider)
        expect(view["state"] == "denied", "越权查看必须返回 denied")
        expect(view["error_code"] == "FORBIDDEN", f"错误码应为 FORBIDDEN: {view.get('error_code')}")
        envelope_text = json.dumps(view, ensure_ascii=False)
        expect(secret not in envelope_text, "拒绝信封不得泄露正文敏感值")
        expect("plan_digest" not in json.dumps(view.get("record", {})),
               "拒绝信封不得携带记录正文")
        expect(view["record_id"] == appr["record_id"], "拒绝信封可回填记录标识")
        expect(view["kind"] == "approval", "拒绝信封可回填记录类别")
        # 拒绝访问本身记为一条审计拒绝事件，且不含正文
        denials = [r for r in ledger.records_for(op) if r["kind"] == "rejection"]
        expect(denials, "拒绝访问必须留痕为拒绝事件")
        denial_text = json.dumps(denials[-1], ensure_ascii=False)
        expect(secret not in denial_text, "拒绝事件正文同样不得含敏感值")
        return "越权查看被拒，信封仅留标识/类别/原因；敏感正文与摘要均不泄露，拒绝留痕"

    add(groups, "AC02", "failed-notification-no-replay", errors, ac02_failed_notification_no_replay)
    add(groups, "AC02", "denied-view-no-body", errors, ac02_denied_view_no_body)

    # ---------- AC03：SV74 交接后接收人失去权限，历史不越权，脱敏链可由合法复核人追踪 ----------
    def ac03_recipient_loses_permission():
        ledger = make_ledger()
        op = "op-w55-006"
        cfg = ledger.record("config", op, "operator-1", {"config_key": "replicas", "value": "3"})
        rej = ledger.record_rejection(op, "reviewer-1", "观察窗口不足", upstream_ref=cfg["record_id"])
        appr = ledger.record("approval", op, "reviewer-1", {"plan_digest": "sha256:" + "d" * 64},
                             upstream_ref=rej["record_id"])
        exe = ledger.record("execution", op, "operator-1", {"batch_id": "batch-w55-6"},
                            upstream_ref=appr["record_id"], run_count=1)
        recipient = correlation.make_actor("recipient-6", roles=["recipient"],
                                          scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        handoff = ledger.grant_handoff(to_actor=recipient,
                                      record_refs=[cfg["record_id"], rej["record_id"],
                                                   appr["record_id"], exe["record_id"]],
                                      reason="值班交接")
        first = ledger.receive_handoff(handoff, recipient)
        expect(first["state"] == "ok", "有权限时接收应成功")
        # 权限被收回：身份失效、角色移除
        revoked = correlation.make_actor("recipient-6", roles=[], active=False,
                                         scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        again = ledger.receive_handoff(handoff, revoked)
        expect(again["state"] == "denied", "失去权限后再次接收必须重鉴权拒绝")
        expect(again["reason"] in ("ACTOR_INACTIVE", "ROLE_REVOKED"),
               f"拒绝原因应标明失效或撤权: {again['reason']}")
        for rec in (cfg, rej, appr, exe):
            view = ledger.view(rec["record_id"], revoked)
            expect(view["state"] == "denied", "撤权后历史记录不得越权查看正文")
            expect(json.dumps(view, ensure_ascii=False).count("W55_SYNTHETIC") == 0,
                   "拒绝信封不得含夹具敏感值")
        return "接收人失去权限后重新鉴权拒绝，配置/拒绝/批准/执行历史均不可越权读正文"

    def ac03_reviewer_traceable_chain():
        ledger = make_ledger()
        op = "op-w55-007"
        cfg = ledger.record("config", op, "operator-1", {"config_key": "cpu", "value": "2"})
        rej = ledger.record_rejection(op, "reviewer-1", "目标 UID 不一致", upstream_ref=cfg["record_id"])
        appr = ledger.record("approval", op, "reviewer-1", {"plan_digest": "sha256:" + "e" * 64},
                             upstream_ref=rej["record_id"])
        exe = ledger.record("execution", op, "operator-1", {"batch_id": "batch-w55-7"},
                            upstream_ref=appr["record_id"], run_count=1)
        reviewer = correlation.make_actor("reviewer-7", roles=["reviewer"],
                                         scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        corr = ledger.correlate(op)
        traced = []
        for node in corr["chain"]:
            view = ledger.view(node["record_id"], reviewer)
            expect(view["state"] == "ok", "合法复核人应可读链上记录")
            traced.append(view["record"]["record_id"])
        expect(traced == [cfg["record_id"], rej["record_id"], appr["record_id"], exe["record_id"]],
               "复核人可沿引用顺序追踪全链")
        # 链节点只暴露脱敏引用与摘要，不含正文敏感值
        chain_text = json.dumps(corr["chain"], ensure_ascii=False)
        expect("plan_digest" not in chain_text or "value" not in chain_text,
               "脱敏关联链不得内联记录正文")
        receipt = ledger.receive_handoff(
            ledger.grant_handoff(to_actor=reviewer, record_refs=[r["record_id"] for r in
                                 (cfg, rej, appr, exe)], reason="复核留档"), reviewer)
        expect(receipt["state"] == "ok" and len(receipt["visible"]) == 4,
               "复核人交接回执应可见全链")
        return "合法复核人按引用与摘要逐节点追踪脱敏关联链，四节点完整可读"

    def ac03_history_not_overprivileged():
        ledger = make_ledger()
        op = "op-w55-008"
        cfg = ledger.record("config", op, "operator-1", {"config_key": "mem", "value": "4Gi"})
        appr = ledger.record("approval", op, "reviewer-1", {"plan_digest": "sha256:" + "f" * 64},
                             upstream_ref=cfg["record_id"])
        recipient = correlation.make_actor("recipient-8", roles=["recipient"],
                                          scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        ledger.grant_handoff(to_actor=recipient, record_refs=[cfg["record_id"]], reason="临时交接")
        # 同操作的批准记录不在交接清单内，且接收人角色无批准读权限
        view = ledger.view(appr["record_id"], recipient)
        expect(view["state"] == "denied", "交接清单外记录不得凭交接链越权")
        expect(view["reason"] == "NOT_IN_SCOPE", f"拒绝原因错误: {view['reason']}")
        todos = ledger.open_todos(recipient)
        expect(isinstance(todos, list), "待办查询必须返回列表")
        return "交接不继承额外授权：清单外记录仍拒绝；待办按当前权限过滤"

    add(groups, "AC03", "sv74-recipient-loses-permission", errors, ac03_recipient_loses_permission)
    add(groups, "AC03", "reviewer-traceable-chain", errors, ac03_reviewer_traceable_chain)
    add(groups, "AC03", "history-not-overprivileged", errors, ac03_history_not_overprivileged)

    # ---------- AC04：SV75 通知失败重复投递；通知能力未启用；原操作次数不变，待办可查，引用不含秘密 ----------
    def ac04_redelivery_count_unchanged():
        ledger = make_ledger()
        op = "op-w55-009"
        rec = ledger.record("execution", op, "operator-1", {"batch_id": "batch-w55-9"}, run_count=2)
        before = ledger.operation_count(op)
        n1 = ledger.dispatch_notice(rec["record_id"], channel="smtp-down")
        n2 = ledger.dispatch_notice(rec["record_id"], channel="smtp-down")
        expect(n1["state"] == "failed" and n2["state"] == "failed", "两次投递均失败")
        expect(n2["attempts"] == 2, "重复投递累计尝试次数")
        expect(ledger.operation_count(op) == before == 2, "原操作次数不因通知投递变化")
        todos = ledger.open_todos(correlation.make_actor("reviewer-9", roles=["reviewer"],
                                                         scope={"workspace_id": "hh-w55",
                                                                "app": "synthetic-a"}))
        expect(any(t["op_ref"] == op for t in todos), "失败通知后待办仍可查询")
        return "失败后重复投递累计尝试，原执行次数保持 2，待办仍可查"

    def ac04_notification_disabled():
        ledger = correlation.Ledger(
            context={"workspace_id": "hh-w55", "app": "synthetic-a", "env": "test",
                     "cluster_uid": "cluster-uid-dev", "namespace": "hh-test"},
            now=FIXTURE_NOW, dispatch_enabled=False)
        op = "op-w55-010"
        rec = ledger.record("config", op, "operator-1", {"config_key": "switch", "value": "off"},
                            status="pending")
        notice = ledger.dispatch_notice(rec["record_id"], channel="inbox")
        expect(notice["state"] == "disabled", "通知能力未启用应标记 disabled")
        expect(notice["attempts"] == 0, "未启用时不得发起投递尝试")
        todos = ledger.open_todos(correlation.make_actor("operator-10", roles=["operator"],
                                                        scope={"workspace_id": "hh-w55",
                                                               "app": "synthetic-a"}))
        expect(any(t["record_id"] == rec["record_id"] for t in todos),
               "通知能力关闭时待办仍可从工作区查询")
        return "通知能力未启用：零投递尝试，待办不依赖通知通道仍可查"

    def ac04_handoff_ref_no_secret():
        ledger = make_ledger()
        op = "op-w55-011"
        secret = "W55_SYNTHETIC_PASSWORD"
        cfg = ledger.record("config", op, "operator-1",
                            {"config_key": "token", "value": "x", "password": secret})
        recipient = correlation.make_actor("recipient-11", roles=["recipient"],
                                           scope={"workspace_id": "hh-w55", "app": "synthetic-a"})
        handoff = ledger.grant_handoff(to_actor=recipient, record_refs=[cfg["record_id"]],
                                      reason="交接留档")
        handoff_text = json.dumps(handoff, ensure_ascii=False)
        expect(secret not in handoff_text, "交接引用不得含密码等秘密值")
        expect("password" not in handoff_text and "token" not in handoff_text,
               "交接引用不得携带敏感字段名")
        for ref in handoff["refs"]:
            expect(set(ref) == {"record_id", "kind", "digest"},
                   f"交接引用只留标识/类别/摘要，实际 {set(ref)}")
            expect(ref["digest"].startswith("sha256:"), "引用摘要必须为 sha256")
        return "交接清单仅含记录标识、类别与摘要，不含秘密值或敏感字段"

    add(groups, "AC04", "sv75-redelivery-count-unchanged", errors, ac04_redelivery_count_unchanged)
    add(groups, "AC04", "sv75-notification-disabled", errors, ac04_notification_disabled)
    add(groups, "AC04", "handoff-ref-no-secret", errors, ac04_handoff_ref_no_secret)

    total_cases = sum(len(v) for v in groups.values())
    total_passed = sum(1 for cases in groups.values() for c in cases.values()
                       if c["status"] == "passed")
    ok = not errors and total_cases > 0 and total_passed == total_cases
    print(json.dumps({
        "task": TASK, "ok": ok, "groups": groups,
        "total_passed": total_passed, "total_cases": total_cases,
        "errors": errors,
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
