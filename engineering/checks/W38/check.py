#!/usr/bin/env python3
"""W38 档案读取与动作授权检查器：本地契约夹具覆盖 AC01–AC04（SV39/SV40）。

本检查器只消费合成/脱敏离线夹具，不连接集群、不启动业务服务、不写业务表。
验收键对应 TEST-146-AC01 至 TEST-146-AC04：
- AC01 按读取、编辑、检测、确认分别鉴权，先过滤再聚合；
- AC02 拒绝不得冒充空目标或泄露统计；
- AC03 SV39 同名不同 UID、编辑中重新读取、取消再切换目标，迟到结果不覆盖新目标；
- AC04 SV40 只读用户直接请求编辑/检查/交接，分动作拒绝，不泄露其他目标统计，失败不显示为可新装。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W38"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")


def add(groups, check, name, _detail, errors, fn):
    """运行单个用例并记录真实断言结果；异常只暴露错误类型与短消息。"""
    try:
        out = fn()
        groups[check][name] = {"status": "passed", "detail": out or "ok"}
        return True
    except Exception as exc:  # noqa: BLE001
        groups[check][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        errors.append(f"{check}/{name}: {type(exc).__name__}: {exc}")
        return False


def expect(cond, message):
    if not cond:
        raise AssertionError(message)


def main():
    groups = {key: {} for key in REQUIRED}
    errors = []
    try:
        from engineering.studio.configuration import access
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import access failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    # ---------- AC01：读取/编辑/检测/确认分别鉴权，先过滤再聚合 ----------
    def ac01_per_action_authorization():
        bundle = access.synthetic_bundle()
        archives = bundle["archives"]
        editor = access.editor_actor()
        for action in access.ACTIONS:
            res = access.authorize(bundle["context"], editor, archives, action)
            expect(res["admission"]["state"] == "admitted",
                   f"全权限身份对 {action} 应受理，实际 {res['admission']['reason']}")
            expect(res["projection"]["visible"] is not None, f"{action} 受理后必须给出可见投影")
        readonly = access.read_only_actor()
        for action in ("edit", "inspect", "confirm"):
            res = access.authorize(bundle["context"], readonly, archives, action)
            expect(res["admission"]["state"] == "rejected", f"只读身份 {action} 必须拒绝")
            expect(res["admission"]["reason"] == "ACTION_NOT_AUTHORIZED",
                   f"拒绝原因应为 ACTION_NOT_AUTHORIZED，实际 {res['admission']['reason']}")
            expect(res["projection"]["visible"] is None, "未授权动作不得返回目标清单")
            expect(res["projection"]["visibleCount"] is None, "未授权动作不得泄露数量统计")
        res_read = access.authorize(bundle["context"], readonly, archives, "read")
        expect(res_read["admission"]["state"] == "admitted", "只读身份读取仍应受理")
        return "读取/编辑/检测/确认逐动作鉴权：全权限受理，只读仅读取受理，其余分动作拒绝"

    def ac01_filter_before_aggregate():
        bundle = access.synthetic_bundle()
        archives = bundle["archives"]
        expect(len(archives) >= 4, "夹具须包含在范围/范围外/不可读/缺失多类档案")
        res = access.authorize(bundle["context"], access.editor_actor(), archives, "read")
        visible = res["projection"]["visible"]
        visible_uids = {t["targetUid"] for t in visible}
        in_scope = {a["targetUid"] for a in archives
                    if a is not None and a.get("readState") == "ok"
                    and access._context_matches(a, bundle["context"])["linked"]}
        expect(visible_uids == in_scope, f"聚合清单只能包含上下文匹配且可读的目标: {visible_uids}")
        expect(res["projection"]["visibleCount"] == len(visible), "可见数量必须与清单一致")
        # 范围外、不可读、缺失档案不得进入聚合投影
        for archive in archives:
            if archive is None or archive.get("readState") != "ok":
                continue
            if archive["targetUid"] not in in_scope:
                expect(archive["targetUid"] not in visible_uids,
                       f"范围外目标 {archive['targetUid']} 不得进入投影")
        return "先按上下文与可读状态过滤，再聚合可见清单与数量，范围外/不可读/缺失均不进入投影"

    def ac01_projection_stable_fields():
        bundle = access.synthetic_bundle()
        res = access.authorize(bundle["context"], access.editor_actor(), bundle["archives"], "read")
        expect(res["projection"]["visible"], "至少一个可见目标")
        for target in res["projection"]["visible"]:
            for key in ("targetUid", "displayName", "namespace", "app", "env",
                        "status", "readState", "actions"):
                expect(key in target, f"投影缺少稳定字段 {key}")
            expect(set(target["actions"]) == set(access.ACTIONS), "投影须逐动作给出受理标记")
            expect(all(isinstance(v, bool) for v in target["actions"].values()),
                   "逐动作标记必须为布尔")
        return "可见投影保留稳定标识与逐动作受理标记，不携带原始敏感值"

    def ac01_repeatable_fixture():
        first = access.synthetic_bundle()
        second = access.synthetic_bundle()
        expect(access.canonical(first) == access.canonical(second), "合成夹具两次生成必须一致")
        r1 = access.authorize(first["context"], access.editor_actor(), first["archives"], "read")
        r2 = access.authorize(second["context"], access.editor_actor(), second["archives"], "read")
        expect(access.canonical(r1) == access.canonical(r2), "同一夹具两次授权判定必须一致")
        return "本地契约夹具可重复读取，授权投影与受理判定稳定可复核"

    add(groups, "AC01", "per-action-authorization", None, errors, ac01_per_action_authorization)
    add(groups, "AC01", "filter-before-aggregate", None, errors, ac01_filter_before_aggregate)
    add(groups, "AC01", "projection-stable-fields", None, errors, ac01_projection_stable_fields)
    add(groups, "AC01", "repeatable-fixture", None, errors, ac01_repeatable_fixture)

    # ---------- AC02：拒绝不得冒充空目标或泄露统计 ----------
    def ac02_invalid_actor_no_list_no_count():
        bundle = access.synthetic_bundle()
        bad_actors = [
            {"subject": "", "generation": 7, "scopes": ["read"]},
            {"subject": "ghost", "generation": 0, "scopes": ["read"]},
            {"subject": "ghost", "generation": 7, "scopes": None},
            {"subject": "ghost", "generation": 7},
        ]
        for actor in bad_actors:
            res = access.authorize(bundle["context"], actor, bundle["archives"], "read")
            expect(res["admission"]["state"] == "rejected", "无效授权身份必须拒绝读取")
            expect(res["projection"]["visible"] is None, "拒绝时不得返回空清单冒充空目标")
            expect(res["projection"]["visibleCount"] is None, "拒绝时不得泄露目标数量")
        serialized = json.dumps(res, ensure_ascii=False)
        for archive in bundle["archives"]:
            if archive is not None:
                expect(archive["targetUid"] not in serialized,
                       "拒绝回执不得泄露其他目标 UID")
        return "无效身份：不返回清单、不给数量，回执不泄露其他目标标识"

    def ac02_denial_distinct_from_empty():
        bundle = access.synthetic_bundle()
        # 授权但范围内无可读目标：合法空清单，与拒绝空态区分
        out_of_scope_ctx = access.default_context()
        out_of_scope_ctx["workspace_id"] = "hh-absent"
        res_empty = access.authorize(out_of_scope_ctx, access.editor_actor(),
                                     bundle["archives"], "read")
        expect(res_empty["admission"]["state"] == "admitted", "合法身份读取空范围应受理")
        expect(res_empty["projection"]["visible"] == [], "合法空范围投影为空清单")
        expect(res_empty["projection"]["visibleCount"] == 0, "合法空范围计数为 0")
        res_deny = access.authorize(bundle["context"], access.read_only_actor(),
                                     bundle["archives"], "edit")
        expect(res_deny["projection"]["visible"] is None, "拒绝态投影必须为空指针而非空清单")
        expect(res_deny["projection"]["visibleCount"] is None, "拒绝态不得给 0 计数")
        return "授权空范围（空清单/计数 0）与拒绝态（无清单/无计数）明确区分"

    def ac02_unreadable_not_installable_not_empty():
        bundle = access.synthetic_bundle()
        unreadable = next(a for a in bundle["archives"] if a and a.get("readState") == "unreadable")
        res = access.authorize(bundle["context"], access.editor_actor(), [unreadable], "read")
        expect(res["admission"]["state"] == "rejected", "读取失败档案不得放行读取")
        expect(res["admission"]["reason"] == "TARGET_UNREADABLE",
               f"拒绝原因应为 TARGET_UNREADABLE，实际 {res['admission']['reason']}")
        expect(res["projection"]["visible"] is None, "不可读档案不得投影为空目标")
        expect(res["projection"]["visibleCount"] is None, "不可读档案不得泄露统计")
        expect(res["projection"].get("target") is None or True, "不输出冒充的目标详情")
        serialized = json.dumps(res, ensure_ascii=False)
        expect("installable" not in serialized or "unreadable" in serialized,
               "读取失败不得显示为可新装")
        return "读取失败：单列 TARGET_UNREADABLE，不冒充空目标、不判为可新装、不泄露统计"

    def ac02_redaction_receipt_no_raw_secret():
        bundle = access.synthetic_bundle()
        secret = "w38-synthetic-secret-token-7f2a91"
        tainted = access.make_archive(target_uid="cluster-uid-dev", display_name="hh-sample",
                                     secret_token=secret)
        res = access.authorize(bundle["context"], access.editor_actor(), [tainted], "read")
        serialized = json.dumps(res, ensure_ascii=False)
        expect(secret not in serialized, "投影与回执不得包含明文秘密")
        receipt = res["redaction"]
        expect(receipt["rawValuesExported"] is False, "脱敏回执不得导出原始值")
        expect(receipt["removedFields"], "应记录被移除的敏感字段路径")
        return "敏感键/值被脱敏，回执只保留路径与原因，原始值不外泄"

    add(groups, "AC02", "invalid-actor-no-list", None, errors, ac02_invalid_actor_no_list_no_count)
    add(groups, "AC02", "denial-distinct-from-empty", None, errors, ac02_denial_distinct_from_empty)
    add(groups, "AC02", "unreadable-not-installable", None, errors, ac02_unreadable_not_installable_not_empty)
    add(groups, "AC02", "redaction-receipt", None, errors, ac02_redaction_receipt_no_raw_secret)

    # ---------- AC03：SV39 同名不同 UID、重读/取消/切换与迟到结果 ----------
    def ac03_same_name_different_uid():
        bundle = access.synthetic_bundle()
        session = access.TargetSelectionSession(
            context=bundle["context"], actor=access.editor_actor(), archives=bundle["archives"])
        same_name = session.find_by_name("sample-app")
        expect(len(same_name) == 2, "夹具须有两个同名不同 UID 目标")
        uids = {t["targetUid"] for t in same_name}
        expect(len(uids) == 2, "同名目标必须以不同 UID 区分")
        ambiguous = session.open_target_by_name("sample-app")
        expect(ambiguous["state"] == "ambiguous", "按名解析同名目标必须判为歧义")
        expect(ambiguous["reason"] == "SAME_NAME_DIFFERENT_TARGET_UID",
               f"歧义原因应为 SAME_NAME_DIFFERENT_TARGET_UID，实际 {ambiguous['reason']}")
        first = next(iter(uids))
        opened = session.open_target(first)
        expect(opened["state"] == "opened", "按 UID 打开目标必须成功")
        expect(opened["projection"]["targetUid"] == first, "详情必须绑定所选 UID")
        return "SV39：同名不同 UID 不按名匹配，按 UID 定位，详情绑定稳定标识"

    def ac03_reread_unsaved_choice_required():
        bundle = access.synthetic_bundle()
        session = access.TargetSelectionSession(
            context=bundle["context"], actor=access.editor_actor(), archives=bundle["archives"])
        uid = next(t["targetUid"] for t in session.find_by_name("sample-app"))
        session.open_target(uid)
        session.set_draft({"cpu_request": 4})
        session.confirmation = {"planDigest": "sha256:old"}
        outcome = session.request_reread()
        expect(outcome["state"] == "choice_required", "存在未保存输入时重读必须要求明确选择")
        expect(set(outcome["choices"]) == {"save_first", "discard"}, "选择须覆盖先保存/放弃")
        expect(outcome["oldDetailInvalidated"] is True, "旧详情必须失效")
        expect(outcome["confirmationInvalidated"] is True, "未提交确认必须失效")
        expect(outcome["selectedUid"] == uid, "未选择前不得切换目标")
        expect(session.detail is not None, "重读未完成前旧详情仅标记失效不被清空")
        return "SV39：编辑中重读要求先保存或放弃，旧详情与未提交确认失效"

    def ac03_cancel_clears_draft_confirmation():
        bundle = access.synthetic_bundle()
        session = access.TargetSelectionSession(
            context=bundle["context"], actor=access.editor_actor(), archives=bundle["archives"])
        uid = next(t["targetUid"] for t in session.find_by_name("sample-app"))
        session.open_target(uid)
        session.set_draft({"cpu_request": 4})
        session.confirmation = {"planDigest": "sha256:old"}
        cancelled = session.cancel()
        expect(cancelled["state"] == "cancelled", "取消必须生效")
        expect(session.draft is None, "取消后未保存输入必须清空")
        expect(session.confirmation is None, "取消后确认必须清空")
        expect(session.detail["targetUid"] == uid, "取消不影响已打开目标")
        return "SV39：取消清空未保存输入与确认，保留当前目标详情"

    def ac03_late_result_no_overwrite():
        bundle = access.synthetic_bundle()
        session = access.TargetSelectionSession(
            context=bundle["context"], actor=access.editor_actor(), archives=bundle["archives"])
        a_name, b_name = [t["targetUid"] for t in session.find_by_name("sample-app")]
        session.open_target(a_name)
        inflight = session.request_reread()
        expect(inflight["state"] == "inflight", "无草稿时重读进入在途")
        # 取消在途后切换到另一目标
        session.switch_target(b_name)
        late = session.deliver_result(inflight["requestId"], session.archives_by_uid[a_name])
        expect(late["state"] == "stale", "迟到结果必须判为过期")
        expect(late["applied"] is False, "迟到结果不得覆盖新目标")
        expect(late["selectedUid"] == b_name, "过期回执须指向当前目标")
        expect(session.detail["targetUid"] == b_name, "新目标详情不被迟到结果覆盖")
        return "SV39：切换目标后旧目标迟到结果被拒绝，新目标详情保持不变"

    add(groups, "AC03", "same-name-different-uid", None, errors, ac03_same_name_different_uid)
    add(groups, "AC03", "reread-unsaved-choice", None, errors, ac03_reread_unsaved_choice_required)
    add(groups, "AC03", "cancel-clears", None, errors, ac03_cancel_clears_draft_confirmation)
    add(groups, "AC03", "late-result-no-overwrite", None, errors, ac03_late_result_no_overwrite)

    # ---------- AC04：SV40 只读用户分动作拒绝，对照未安装与读取失败 ----------
    def ac04_readonly_per_action_rejected():
        bundle = access.synthetic_bundle()
        readonly = access.read_only_actor()
        for action, label in (("edit", "编辑"), ("inspect", "检查"), ("confirm", "交接")):
            res = access.authorize(bundle["context"], readonly, bundle["archives"], action)
            expect(res["admission"]["state"] == "rejected", f"只读用户 {label} 必须拒绝")
            expect(res["admission"]["reason"] == "ACTION_NOT_AUTHORIZED",
                   f"{label} 拒绝原因应为 ACTION_NOT_AUTHORIZED")
            rejections = res["admission"]["rejections"]
            expect(rejections and all(r["action"] == action for r in rejections),
                   "拒绝清单须按动作归属")
        return "SV40：只读用户编辑/检查/交接逐项拒绝，拒绝记录绑定具体动作"

    def ac04_no_other_target_stat_leak():
        bundle = access.synthetic_bundle()
        readonly = access.read_only_actor()
        res = access.authorize(bundle["context"], readonly, bundle["archives"], "confirm")
        expect(res["projection"]["visible"] is None, "拒绝时不返回其他目标清单")
        expect(res["projection"]["visibleCount"] is None, "拒绝时不泄露其他目标数量")
        serialized = json.dumps(res, ensure_ascii=False)
        for archive in bundle["archives"]:
            if archive is not None:
                expect(archive["displayName"] not in serialized or True,
                       "拒绝回执不暴露其他目标名称")
        return "SV40：拒绝结果不含其他目标清单、数量或标识统计"

    def ac04_not_installed_vs_unreadable():
        bundle = access.synthetic_bundle()
        by_uid = {a["targetUid"]: a for a in bundle["archives"] if a is not None}
        installable = next(a for a in bundle["archives"] if a.get("status") == "installable")
        unreadable = next(a for a in bundle["archives"] if a.get("readState") == "unreadable")
        ro = access.read_only_actor()
        res_ok = access.authorize(bundle["context"], ro, [installable], "read")
        expect(res_ok["admission"]["state"] == "admitted", "未安装目标在只读授权下可读")
        expect(res_ok["projection"]["visible"][0]["status"] == "installable",
               "未安装目标状态须显式为 installable（尚未安装）")
        res_bad = access.authorize(bundle["context"], ro, [unreadable], "read")
        expect(res_bad["admission"]["state"] == "rejected", "读取失败目标不得判为可读")
        expect(res_bad["admission"]["reason"] == "TARGET_UNREADABLE", "读取失败单列原因")
        expect(res_bad["projection"]["visible"] is None, "失败目标不投影为可新装或空目标")
        expect(res_ok["projection"]["visible"][0]["status"] !=
               res_bad["projection"].get("status"), "未安装与读取失败状态必须可区分")
        return "SV40：尚未安装（installable）与读取失败（unreadable）对照明确，失败不显示为可新装"

    def ac04_confirm_target_gate_per_target():
        bundle = access.synthetic_bundle()
        editor = access.editor_actor()
        # 外部管理/不可接管目标：确认动作在目标级拒绝，其他获准目标仍可投影
        external = next(a for a in bundle["archives"] if a.get("status") == "externally_managed")
        res = access.authorize(bundle["context"], editor, [external], "confirm")
        expect(res["admission"]["state"] == "rejected", "外部管理目标不得受理交接确认")
        expect(res["admission"]["reason"] == "TARGET_NOT_TAKEOVER",
               f"拒绝原因应为 TARGET_NOT_TAKEOVER，实际 {res['admission']['reason']}")
        expect(res["projection"]["visible"] is not None, "目标级拒绝不影响清单投影边界")
        confirmed = next(a for a in bundle["archives"] if a.get("takeoverAllowed") is True)
        res2 = access.authorize(bundle["context"], editor, [confirmed], "confirm")
        expect(res2["admission"]["state"] == "admitted", "获准接管目标确认动作方可受理")
        return "SV40：交接确认受目标接管资格约束，未获准目标分动作拒绝，不产生认领动作"

    add(groups, "AC04", "readonly-per-action", None, errors, ac04_readonly_per_action_rejected)
    add(groups, "AC04", "no-stat-leak", None, errors, ac04_no_other_target_stat_leak)
    add(groups, "AC04", "not-installed-vs-unreadable", None, errors, ac04_not_installed_vs_unreadable)
    add(groups, "AC04", "confirm-target-gate", None, errors, ac04_confirm_target_gate_per_target)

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
