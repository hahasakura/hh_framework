#!/usr/bin/env python3
"""W04 核对发布受理检查器：本地契约夹具覆盖 AC01–AC07（不宣称现场 UI/真实集群已验证）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W04"
REQUIRED = ("AC01", "AC02", "AC03", "AC04", "AC05", "AC06", "AC07")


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
        from engineering.studio.delivery import acceptance
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import acceptance failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    # ---------- AC01：受理端口、可信绑定/重验入口、受控 CLI 委托与脱敏回执 ----------
    def ac01_port_boundary():
        port = acceptance.AcceptancePort()
        for method in ("admit", "dispatch", "query", "query_by_key", "reverify",
                       "resolve_timeout", "restore"):
            expect(hasattr(port, method), f"受理端口缺少方法 {method}")
        boundary = acceptance.boundary()
        expect(boundary["testedBoundary"] == "local-contract-fixture", "边界必须标注本地契约夹具")
        expect(boundary["claimsLiveUiVerified"] is False, "不得宣称现场 UI 已验证")
        expect(boundary["claimsLiveClusterVerified"] is False, "不得宣称真实集群已验证")
        expect(boundary["pendingJointChecks"], "必须列出待联调项")
        expect(acceptance.APPROVED_CLI == "hh-deploy", "唯一已登记部署 CLI 必须固定")
        return "受理端口方法齐全；边界标注本地契约夹具，未宣称现场 UI/集群已验证"

    def ac01_persistent_ledger():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                              request_key="req-ledger-1", intent="upgrade",
                              parameters={"replicas": 2})
        expect(admitted["state"] == "admitted", f"基线受理应成功: {admitted.get('reason')}")
        intake_id = admitted["receipt"]["intakeId"]
        record = port.query(intake_id)
        expect(record["intakeId"] == intake_id, "原操作查询应返回同一条受理记录")
        for key in ("actorSnapshot", "bindingDigest", "planDigest", "parametersDigest",
                    "intent", "state", "ledgerSeq", "issuedAt"):
            expect(record.get(key), f"受理记录缺少 {key}")
        expect(record["actorSnapshot"]["actorId"] == "demo-release-manager", "应留存受理身份快照")
        expect(record["planDigest"], "应留存执行计划摘要")
        expect(record["bindingDigest"], "应留存目标绑定摘要")
        again = port.query(intake_id)
        expect(again["ledgerSeq"] == record["ledgerSeq"], "重复查询必须返回同一条原记录")
        ledger = port.ledger_view()
        ledger.append({"tampered": True})
        expect(len(port.ledger_view()) == len(ledger) - 1, "返回台账副本不得改写内部记录")
        return "受理记录持久化进台账，原操作查询可复核身份/绑定/计划/参数摘要与时序"

    def ac01_binding_reverify_entry():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                              request_key="req-reverify-1", intent="upgrade",
                              parameters={"replicas": 2})
        receipt = admitted["receipt"]
        expect(receipt.get("binding") and receipt["binding"]["evidenceRef"], "受理凭证须含可信绑定引用")
        expect(receipt.get("reverifyEntry"), "受理凭证须给出重验入口引用")
        reverify = port.reverify(admitted["receipt"]["intakeId"],
                                 actor=acceptance.synthetic_actor())
        expect(reverify["state"] == "verified", f"重验应通过: {reverify.get('reason')}")
        expect(reverify["bindingLinked"] is True, "重验须重新核对目标绑定连通")
        expect(reverify["planDigestMatch"] is True, "重验须重新核对执行计划摘要")
        return "受理凭证留存绑定与重验入口；重验入口重新核对绑定连通与计划摘要"

    def ac01_cli_delegate_bounded():
        delegate = acceptance.ControlledCliDelegate()
        record = delegate.invoke("upgrade", plan_ref="plan-demo",
                                 target=acceptance.synthetic_target(),
                                 parameters={"replicas": 2}, exit_code=0)
        expect(record["cli"] == acceptance.APPROVED_CLI, "委托记录须固定唯一已登记 CLI")
        expect(record["exitCode"] == 0, "基线调用退出码应记录为 0")
        expect(record["preDiff"] is not None and record["postDiff"] is not None,
               "须保存受控前后差异引用")
        expect(delegate.count == 1, "委托计数应为 1")
        forbidden = delegate.invoke("install", plan_ref="plan-x",
                                    target=acceptance.synthetic_target(),
                                    parameters={}, command="kubectl apply -f /etc/passwd")
        expect(forbidden["state"] == "forbidden", "自由命令必须被拒绝")
        expect(forbidden["reason"] == "GENERIC_COMMAND_FORBIDDEN",
               f"拒绝原因应为 GENERIC_COMMAND_FORBIDDEN，实际 {forbidden['reason']}")
        expect(delegate.count == 1, "被拒绝的自由命令不得产生调用记录")
        return "委托边界固定唯一 CLI；自由命令被拒并留痕，前后差异与退出码可复核"

    def ac01_redaction_receipt():
        port = acceptance.AcceptancePort()
        secret = "W04_SYNTHETIC_SECRET_TOKEN"
        plan = acceptance.synthetic_plan(parameters={"replicas": 2, "password": secret})
        actor = acceptance.actor("demo-release-manager", permissions={"read", "write"},
                                  notes=f"token={secret}")
        admitted = port.admit(actor=actor, plan=plan, request_key="req-redact-1",
                              intent="upgrade", parameters={"replicas": 2, "password": secret})
        expect(admitted["state"] == "admitted", f"受理应成功: {admitted.get('reason')}")
        text = json.dumps(admitted, ensure_ascii=False)
        expect(secret not in text, "敏感值不得出现在受理凭证与台账输出中")
        persisted = port.query(admitted["receipt"]["intakeId"])
        expect(secret not in json.dumps(persisted, ensure_ascii=False),
               "台账持久化记录同样不得保留敏感值")
        receipt = admitted["receipt"]
        redaction = receipt["redaction"]
        expect(redaction["rawValuesExported"] is False, "脱敏回执不得导出原始值")
        expect(redaction["removedFields"], "应记录被移除的敏感字段路径与原因")
        expect(all(set(item) == {"path", "reason"} for item in redaction["removedFields"]),
               "移除记录只能留路径与原因，不得含原值")
        return "参数与备注中的敏感值被移除，脱敏回执只留路径/原因，不导出原始值"

    add(groups, "AC01", "port-boundary", errors, ac01_port_boundary)
    add(groups, "AC01", "persistent-ledger-replay", errors, ac01_persistent_ledger)
    add(groups, "AC01", "binding-reverify-entry", errors, ac01_binding_reverify_entry)
    add(groups, "AC01", "cli-delegate-bounded", errors, ac01_cli_delegate_bounded)
    add(groups, "AC01", "redaction-receipt", errors, ac01_redaction_receipt)

    # ---------- AC02：身份变更、无可靠回执、绑定不可证明时禁止派发 ----------
    def ac02_actor_changed():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-actor-1", intent="upgrade",
                              parameters={"replicas": 2})
        other = acceptance.actor("demo-release-manager", permissions={"read"},
                                 display_name="撤权后身份")
        result = port.dispatch(admitted["receipt"]["intakeId"], actor=other)
        expect(result["state"] == "rejected", "身份变更后必须拒绝派发")
        expect(result["reason"] == "ACTOR_IDENTITY_CHANGED",
               f"拒绝原因应为 ACTOR_IDENTITY_CHANGED，实际 {result['reason']}")
        expect(port.delegate.count == 0, "身份变更不得产生 CLI 写入")
        return "受理后身份权限被收窄，派发被拒并记 ACTOR_IDENTITY_CHANGED，零 CLI 写入"

    def ac02_no_reliable_receipt():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan(approval_receipt_trusted=False)
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                              request_key="req-receipt-1", intent="upgrade",
                              parameters={"replicas": 2})
        expect(admitted["state"] == "rejected", "无可信回执来源不应受理")
        expect(admitted["reason"] == "NO_RELIABLE_RECEIPT",
               f"拒绝原因应为 NO_RELIABLE_RECEIPT，实际 {admitted['reason']}")
        expect(port.delegate.count == 0, "无可信回执不得产生 CLI 写入")
        return "审批回执来源不可信时受理被拒，记 NO_RELIABLE_RECEIPT，零 CLI 写入"

    def ac02_unprovable_binding():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan(binding_evidence=None)
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                              request_key="req-binding-1", intent="upgrade",
                              parameters={"replicas": 2})
        expect(admitted["state"] == "rejected", "绑定不可证明不应受理")
        expect(admitted["reason"] == "UNPROVABLE_BINDING",
               f"拒绝原因应为 UNPROVABLE_BINDING，实际 {admitted['reason']}")
        drifted = acceptance.synthetic_plan(binding_evidence="handoff://k08-diff/gen7")
        drifted["binding"]["cluster_uid"] = "cluster-uid-other"
        other = port.admit(actor=acceptance.synthetic_actor(), plan=drifted,
                            request_key="req-binding-2", intent="upgrade",
                            parameters={"replicas": 2})
        expect(other["reason"] == "UNPROVABLE_BINDING", "绑定与获准目标不连通必须拒绝")
        expect(port.delegate.count == 0, "绑定不可证明不得产生 CLI 写入")
        return "缺绑定证据或绑定不连通时拒绝受理，记 UNPROVABLE_BINDING，零 CLI 写入"

    add(groups, "AC02", "actor-change-blocked", errors, ac02_actor_changed)
    add(groups, "AC02", "no-reliable-receipt-blocked", errors, ac02_no_reliable_receipt)
    add(groups, "AC02", "unprovable-binding-blocked", errors, ac02_unprovable_binding)

    # ---------- AC03 · SV16：仅差异摘要 / 审批过期 / 目标漂移 / 只读授权 ----------
    def ac03_diff_only():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan(no_plan_digest=True)
        res = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                         request_key="req-sv16-diff", intent="upgrade",
                         parameters={"replicas": 2})
        expect(res["state"] == "rejected", "只有差异摘要不得受理")
        expect(res["reason"] == "REJECT_DIFF_ONLY_NO_PLAN",
               f"拒绝原因应为 REJECT_DIFF_ONLY_NO_PLAN，实际 {res['reason']}")
        return "仅有差异摘要、缺执行计划摘要时拒绝受理，记 REJECT_DIFF_ONLY_NO_PLAN"

    def ac03_approval_expired():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan(expires_at="2026-12-30T00:00:00Z")
        res = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                         request_key="req-sv16-expired", intent="upgrade",
                         parameters={"replicas": 2})
        expect(res["state"] == "rejected", "审批过期不得受理")
        expect(res["reason"] == "REJECT_APPROVAL_EXPIRED",
               f"拒绝原因应为 REJECT_APPROVAL_EXPIRED，实际 {res['reason']}")
        return "审批截止时间早于受理时钟，拒绝受理并记 REJECT_APPROVAL_EXPIRED"

    def ac03_target_drift():
        port = acceptance.AcceptancePort()
        drifted = acceptance.synthetic_plan()
        drifted["targetFingerprint"]["observedDigest"] = "sha256:" + "9" * 64
        res = port.admit(actor=acceptance.synthetic_actor(), plan=drifted,
                         request_key="req-sv16-drift", intent="upgrade",
                         parameters={"replicas": 2})
        expect(res["state"] == "rejected", "目标指纹漂移不得受理")
        expect(res["reason"] == "REJECT_TARGET_DRIFT",
               f"拒绝原因应为 REJECT_TARGET_DRIFT，实际 {res['reason']}")
        return "目标指纹摘要漂移时拒绝受理，记 REJECT_TARGET_DRIFT"

    def ac03_read_only():
        port = acceptance.AcceptancePort()
        reader = acceptance.actor("demo-reader", permissions={"read"})
        res = port.admit(actor=reader, plan=acceptance.synthetic_plan(),
                         request_key="req-sv16-readonly", intent="upgrade",
                         parameters={"replicas": 2})
        expect(res["state"] == "rejected", "只读身份不得受理写入")
        expect(res["reason"] == "REJECT_READ_ONLY",
               f"拒绝原因应为 REJECT_READ_ONLY，实际 {res['reason']}")
        return "授权仅可读时拒绝受理，记 REJECT_READ_ONLY"

    def ac03_refusals_persisted():
        port = acceptance.AcceptancePort()
        cases = [
            ("req-sv16-r1", acceptance.synthetic_plan(no_plan_digest=True), "REJECT_DIFF_ONLY_NO_PLAN"),
            ("req-sv16-r2", acceptance.synthetic_plan(expires_at="2026-12-30T00:00:00Z"),
             "REJECT_APPROVAL_EXPIRED"),
            ("req-sv16-r3", acceptance.synthetic_plan(target_drift=True), "REJECT_TARGET_DRIFT"),
            ("req-sv16-r4", acceptance.synthetic_plan(), "REJECT_READ_ONLY"),
        ]
        for key, plan, reason in cases:
            actor = acceptance.actor("demo-reader", permissions={"read"}) if reason == "REJECT_READ_ONLY" \
                else acceptance.synthetic_actor()
            res = port.admit(actor=actor, plan=plan, request_key=key,
                             intent="upgrade", parameters={"replicas": 2})
            expect(res["state"] == "rejected", f"{key} 应被拒绝")
            expect(res["reason"] == reason, f"{key} 原因不符: {res['reason']}")
        refusals = [e for e in port.ledger_view() if e["state"] == "rejected"]
        expect(len(refusals) == 4, "四类拒绝结果均须保存进台账")
        expect(all(r["reason"] for r in refusals), "每条拒绝须带明确原因码")
        expect(port.delegate.count == 0, "SV16 四类拒绝均不得发起 CLI 写入")
        return "四条拒绝结果逐条留存原因码；全程 CLI 写入次数为 0"

    add(groups, "AC03", "sv16-diff-only-summary", errors, ac03_diff_only)
    add(groups, "AC03", "sv16-approval-expired", errors, ac03_approval_expired)
    add(groups, "AC03", "sv16-target-drift", errors, ac03_target_drift)
    add(groups, "AC03", "sv16-read-only", errors, ac03_read_only)
    add(groups, "AC03", "refusals-persisted-no-cli-write", errors, ac03_refusals_persisted)

    # ---------- AC04 · SV17：双击/刷新/并发重放幂等，异参冲突 ----------
    def ac04_double_click_same_key():
        port = acceptance.AcceptancePort()
        first = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                           request_key="req-idem-1", intent="upgrade",
                           parameters={"replicas": 2})
        second = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                            request_key="req-idem-1", intent="upgrade",
                            parameters={"replicas": 2})
        expect(second["state"] == "replayed", "同键同参第二次应为原操作重放")
        expect(second["receipt"]["intakeId"] == first["receipt"]["intakeId"],
               "同键同参必须关联原受理凭证")
        d1 = port.dispatch(first["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        d2 = port.dispatch(first["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        expect(d2["state"] == "replayed", "重复派发必须关联原操作")
        expect(port.delegate.count == 1, "同参操作最多一次实际执行")
        return "双击同键同参只受理一次、只执行一次，重复点击关联原操作"

    def ac04_concurrent_replay():
        port = acceptance.AcceptancePort()
        plan3 = acceptance.synthetic_plan(parameters={"replicas": 3})
        results = [port.admit(actor=acceptance.synthetic_actor(), plan=plan3,
                              request_key="req-idem-2", intent="upgrade",
                              parameters={"replicas": 3}) for _ in range(5)]
        admitted = [r for r in results if r["state"] == "admitted"]
        replayed = [r for r in results if r["state"] == "replayed"]
        expect(len(admitted) == 1 and len(replayed) == 4, "并发重放只应有一条新受理")
        for _ in range(3):
            port.dispatch(admitted[0]["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        expect(port.delegate.count == 1, "并发重放不得重复执行")
        return "五次并发同键同参重放收敛为一条受理、一次实际执行"

    def ac04_same_key_diff_params():
        port = acceptance.AcceptancePort()
        port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                   request_key="req-idem-3", intent="upgrade", parameters={"replicas": 2})
        conflict = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-idem-3", intent="upgrade",
                              parameters={"replicas": 5})
        expect(conflict["state"] == "rejected", "同键异参必须判冲突")
        expect(conflict["reason"] == "IDEMPOTENCY_PARAM_CONFLICT",
               f"原因应为 IDEMPOTENCY_PARAM_CONFLICT，实际 {conflict['reason']}")
        expect(port.delegate.count == 0, "异参冲突不得产生 CLI 写入")
        return "同键改参数判为幂等冲突并留痕，零 CLI 写入"

    def ac04_intake_vs_cli_count():
        port = acceptance.AcceptancePort()
        port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                   request_key="req-idem-4", intent="upgrade", parameters={"replicas": 2})
        for _ in range(4):
            port.dispatch(port.query_by_key("req-idem-4")["intakeId"],
                          actor=acceptance.synthetic_actor())
        admitted = [e for e in port.ledger_view() if e["state"] == "admitted"]
        expect(len(admitted) == 1, "受理记录只应有一条")
        expect(port.delegate.count == 1, "CLI 实际执行次数必须与受理次数一致")
        return "受理台账与 CLI 调用次数对照：1 条受理对应 1 次实际执行"

    add(groups, "AC04", "sv17-double-click-same-key", errors, ac04_double_click_same_key)
    add(groups, "AC04", "sv17-concurrent-replay", errors, ac04_concurrent_replay)
    add(groups, "AC04", "sv17-same-key-diff-params-conflict", errors, ac04_same_key_diff_params)
    add(groups, "AC04", "intake-vs-cli-count", errors, ac04_intake_vs_cli_count)

    # ---------- AC05 · SV18：取消 / 撤权 / 意图篡改，三种零部署 ----------
    def ac05_cancel_before_confirm():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv18-cancel", intent="upgrade",
                              parameters={"replicas": 2})
        cancelled = port.cancel(admitted["receipt"]["intakeId"])
        expect(cancelled["state"] == "cancelled", "确认前取消应记录为已取消")
        expect(port.delegate.count == 0, "取消不得产生部署/CLI 写入")
        after = port.query(admitted["receipt"]["intakeId"])
        expect(after["state"] == "cancelled", "台账须保存取消结果")
        return "确认前取消：零部署，台账保存取消状态，无 CLI 写入"

    def ac05_revoked_before_intake():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv18-revoke", intent="upgrade",
                              parameters={"replicas": 2})
        port.revoke(admitted["receipt"]["intakeId"])
        result = port.dispatch(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        expect(result["state"] == "rejected", "受理前撤权后必须拒绝派发")
        expect(result["reason"] == "AUTHORIZATION_REVOKED",
               f"原因应为 AUTHORIZATION_REVOKED，实际 {result['reason']}")
        reverify = port.reverify(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        expect(reverify["state"] == "rejected", "撤权后重验必须不通过")
        expect(port.delegate.count == 0, "撤权场景零 CLI 写入")
        return "确认后受理前撤权：重验不通过，零部署，记 AUTHORIZATION_REVOKED"

    def ac05_intent_tampered():
        port = acceptance.AcceptancePort()
        plan = acceptance.synthetic_plan()
        res = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                         request_key="req-sv18-tamper", intent="install",
                         parameters={"replicas": 2})
        expect(res["state"] == "rejected", "执行意图与计划不符必须拒绝")
        expect(res["reason"] == "REJECT_INTENT_TAMPERED",
               f"原因应为 REJECT_INTENT_TAMPERED，实际 {res['reason']}")
        tampered_params = port.admit(actor=acceptance.synthetic_actor(), plan=plan,
                                     request_key="req-sv18-tamper2", intent="upgrade",
                                     parameters={"replicas": 9, "image": "registry.local/evil:9"})
        expect(tampered_params["reason"] == "REJECT_INTENT_TAMPERED",
               "参数摘要被篡改必须拒绝")
        expect(port.delegate.count == 0, "意图篡改场景零 CLI 写入")
        return "意图/参数被篡改时受理端重新验证并拒绝，零部署"

    def ac05_no_generic_command_entry():
        port = acceptance.AcceptancePort()
        receipt = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                             request_key="req-sv18-nocli", intent="upgrade",
                             parameters={"replicas": 2})["receipt"]
        schema_keys = set(receipt.keys())
        for forbidden in ("command", "freeformCommand", "shell", "adminCredential", "kubeconfig"):
            expect(forbidden not in schema_keys, f"受理凭证不得含通用命令/凭据入口 {forbidden}")
        delegate = port.delegate
        alt = delegate.invoke("upgrade", plan_ref="plan-x", target=acceptance.synthetic_target(),
                              parameters={}, command="bash -c 'rm -rf /'")
        expect(alt["state"] == "forbidden", "通用命令入口必须被委托边界拒绝")
        expect(delegate.count == 0, "通用命令尝试不得产生调用")
        return "凭证无通用命令/管理员凭据入口；委托边界拒绝任意自由命令"

    add(groups, "AC05", "sv18-cancel-before-confirm", errors, ac05_cancel_before_confirm)
    add(groups, "AC05", "sv18-revoked-before-intake", errors, ac05_revoked_before_intake)
    add(groups, "AC05", "sv18-intent-tampered", errors, ac05_intent_tampered)
    add(groups, "AC05", "no-generic-command-entry", errors, ac05_no_generic_command_entry)

    # ---------- AC06 · SV19：超时后已完成 / 中断 / 未知，先查原记录 ----------
    def _dispatched_port():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv19-base", intent="upgrade",
                              parameters={"replicas": 2})
        port.dispatch(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        return port, admitted["receipt"]["intakeId"]

    def ac06_timeout_completed():
        port, intake_id = _dispatched_port()
        resolved = port.resolve_timeout(intake_id, outcome="completed")
        expect(resolved["state"] == "completed", "已完成应返回原结果")
        expect(resolved["returnedOriginal"] is True, "已完成必须返回原回执结果")
        expect(port.delegate.count == 1, "已完成不得重复派发")
        return "超时后上游已完成：先查原记录并返回原结果，不重发"

    def ac06_timeout_interrupted():
        port, intake_id = _dispatched_port()
        resolved = port.resolve_timeout(intake_id, outcome="interrupted")
        expect(resolved["state"] == "interrupted", "中断应标记为可恢复中断")
        expect(resolved["recoverable"] is True, "中断且绑定/授权仍有效时给出恢复预览")
        expect(port.delegate.count == 1, "中断不得自动重发")
        return "超时后中断：保留恢复点与原记录，不自动重发"

    def ac06_timeout_unknown():
        port, intake_id = _dispatched_port()
        resolved = port.resolve_timeout(intake_id, outcome="unknown")
        expect(resolved["state"] == "unknown", "未知结果必须保持未知")
        expect(resolved["queryOnly"] is True, "未知只允许重新查询")
        expect(resolved["resent"] is False, "未知不得重发")
        expect(port.delegate.count == 1, "未知结果不得增加 CLI 调用")
        requery = port.resolve_timeout(intake_id, outcome="unknown")
        expect(requery["queryOnly"] is True and requery["resent"] is False, "重复查询仍不得重发")
        return "受理未知：只允许重新查询，不重发，CLI 次数不变"

    def ac06_timeline_order():
        port, intake_id = _dispatched_port()
        port.resolve_timeout(intake_id, outcome="completed")
        seq = [e["ledgerSeq"] for e in port.ledger_view()]
        expect(seq == sorted(seq), "台账时序必须有序")
        actions = [e["action"] for e in port.ledger_view()]
        expect(actions == ["admit", "dispatch", "resolve_timeout"],
               f"时序动作不符: {actions}")
        times = [e["issuedAt"] for e in port.ledger_view()]
        expect(times == sorted(times), "记录时间戳必须非递减")
        return "受理→派发→超时结论时序与时间戳完整可核对"

    add(groups, "AC06", "sv19-timeout-completed", errors, ac06_timeout_completed)
    add(groups, "AC06", "sv19-timeout-interrupted", errors, ac06_timeout_interrupted)
    add(groups, "AC06", "sv19-timeout-unknown", errors, ac06_timeout_unknown)
    add(groups, "AC06", "timeline-order", errors, ac06_timeline_order)

    # ---------- AC07 · SV20：原绑定恢复，换计划/换目标/无恢复权均拒绝 ----------
    def ac07_restore_same_plan():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv20-base", intent="upgrade",
                              parameters={"replicas": 2})
        port.dispatch(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        restored = port.restore(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor(),
                                 plan=acceptance.synthetic_plan())
        expect(restored["state"] == "restored", f"原绑定且有恢复权应允许恢复: {restored.get('reason')}")
        flags = restored["delegate"]["restoreFlags"]
        expect(flags["initialize"] is False, "恢复不得重复初始化")
        expect(flags["downgrade"] is False, "恢复不得降级数据库")
        expect(restored["bindingMatch"] is True, "恢复必须核对原绑定")
        return "同计划原绑定且持恢复权：恢复成功，不重复初始化、不降级数据库"

    def ac07_restore_changed_plan():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv20-plan", intent="upgrade",
                              parameters={"replicas": 2})
        port.dispatch(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor())
        other = acceptance.synthetic_plan(plan_id="plan-other")
        res = port.restore(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor(),
                           plan=other)
        expect(res["state"] == "rejected", "换计划必须拒绝恢复")
        expect(res["reason"] == "REJECT_PLAN_MISMATCH",
               f"原因应为 REJECT_PLAN_MISMATCH，实际 {res['reason']}")
        expect(port.delegate.count == 1, "拒绝恢复不得新增 CLI 写入")
        return "换计划恢复被拒，记 REJECT_PLAN_MISMATCH"

    def ac07_restore_changed_target():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv20-target", intent="upgrade",
                              parameters={"replicas": 2})
        other = acceptance.synthetic_plan()
        other["binding"]["cluster_uid"] = "cluster-uid-other"
        res = port.restore(admitted["receipt"]["intakeId"], actor=acceptance.synthetic_actor(),
                           plan=other)
        expect(res["state"] == "rejected", "换目标必须拒绝恢复")
        expect(res["reason"] == "REJECT_TARGET_MISMATCH",
               f"原因应为 REJECT_TARGET_MISMATCH，实际 {res['reason']}")
        return "换目标恢复被拒，记 REJECT_TARGET_MISMATCH"

    def ac07_restore_no_right():
        port = acceptance.AcceptancePort()
        admitted = port.admit(actor=acceptance.synthetic_actor(), plan=acceptance.synthetic_plan(),
                              request_key="req-sv20-right", intent="upgrade",
                              parameters={"replicas": 2})
        reader = acceptance.actor("demo-reader", permissions={"read", "write"})
        res = port.restore(admitted["receipt"]["intakeId"], actor=reader,
                           plan=acceptance.synthetic_plan())
        expect(res["state"] == "rejected", "无恢复权必须拒绝")
        expect(res["reason"] == "REJECT_NO_RESTORE_RIGHT",
               f"原因应为 REJECT_NO_RESTORE_RIGHT，实际 {res['reason']}")
        expect(res.get("restoreFlags", {}).get("initialize") is not True, "无恢复权不得初始化")
        return "无恢复权恢复被拒，记 REJECT_NO_RESTORE_RIGHT，不初始化/不降级"

    add(groups, "AC07", "sv20-restore-same-plan-allowed", errors, ac07_restore_same_plan)
    add(groups, "AC07", "sv20-restore-changed-plan-rejected", errors, ac07_restore_changed_plan)
    add(groups, "AC07", "sv20-restore-changed-target-rejected", errors, ac07_restore_changed_target)
    add(groups, "AC07", "sv20-restore-no-right-rejected", errors, ac07_restore_no_right)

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
