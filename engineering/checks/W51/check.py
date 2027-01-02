#!/usr/bin/env python3
"""W51 目标接入资料检查器：本地契约夹具覆盖 AC01–AC04（不宣称现场 UI/真实集群已验证）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W51"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")
NOW = "2027-01-02T00:00:00Z"


def add(groups, check, name, detail, errors, fn):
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
        from engineering.studio.targets import profile
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import profile failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    # ---------- AC01：空间归属、能力预算、引导资格与清退证据 ----------
    def ac01_ownership_budget_bootstrap():
        inputs = profile.synthetic_inputs()
        result = profile.build_target_profile(
            inputs["approval"], inputs["cluster"], inputs["install"],
            now=NOW, context=inputs["context"])
        own = result["ownership"]
        expect(own["clusterUidMatch"] is True, "集群 UID 必须与批准登记/上下文一致")
        expect(own["namespaceMatch"] is True, "命名空间必须与批准登记/上下文一致")
        expect(own["partitionMatch"] is True, "授权分区必须与上下文一致")
        expect(own["verified"] is True, "归属核对通过时 verified 必须为 true")
        budget = result["budget"]
        expect(budget["sufficient"] is True, "标准容量样本预算必须充足")
        expect(budget["declared"] and budget["observed"], "预算须同时保留申报与观测值")
        boot = result["bootstrap"]
        expect(boot["boundAdmin"] == "admin@hh-sample", "已受管样本必须保留原管理员")
        expect(boot["tenant"] == "hh-sample", "已受管样本必须保留原租户")
        expect(boot["adminCleared"] is True, "健康样本引导权限必须已清退")
        expect(boot["clearanceReceipt"], "清退证据必须保留回执引用")
        expect(boot["restricted"] is False, "清退完成的已受管目标不应处于受限态")
        expect(result["status"] == "managed", "健康已受管样本状态应为 managed")
        return "归属/预算/引导资格/清退证据逐项核对通过，原管理员与租户保留"

    def ac01_field_ownership_table():
        rows = profile.field_ownership_table()
        sources = {row["sourceId"] for row in rows}
        expect(sources == set(profile.SOURCE_ORDER), "归属表必须覆盖批准登记/集群/安装记录")
        required_keys = ("sourceId", "field", "owner", "stableKey", "redaction", "missingBehavior")
        for row in rows:
            for key in required_keys:
                expect(key in row, f"归属表缺列 {key}: {row}")
            expect(row["owner"], "字段必须标注归属方")
            expect(row["redaction"], "字段必须有脱敏规则")
            expect(row["missingBehavior"], "字段必须有缺失降级说明")
        fields = {(r["sourceId"], r["field"]): r for r in rows}
        expect(fields[("approval", "clusterUid")]["stableKey"] is True, "集群 UID 应为稳定键")
        expect(fields[("approval", "namespace")]["stableKey"] is True, "命名空间应为稳定键")
        expect(fields[("install", "installId")]["stableKey"] is True, "安装标识应为稳定键")
        expect(fields[("install", "boundAdmin")]["redaction"], "管理员标识必须走脱敏投影")
        return f"字段归属表 {len(rows)} 行，稳定键、脱敏与缺失降级逐项标注"

    def ac01_repeatable_bundle():
        bundle1 = profile.synthetic_bundle()
        bundle2 = profile.synthetic_bundle()
        expect(profile.canonical(bundle1) == profile.canonical(bundle2), "合成资料包每次读取必须一致")
        expect(bundle1["profileDigest"] == bundle2["profileDigest"], "档案摘要必须稳定")
        for key in ("target", "ownership", "budget", "bootstrap", "status", "gaps",
                    "takeover", "redaction", "boundaries"):
            expect(key in bundle1["healthy"], f"档案缺少 {key}")
        boundaries = bundle1["healthy"]["boundaries"]
        expect(boundaries["testedBoundary"] == "local-contract-fixture", "边界必须标注本地契约夹具")
        expect(boundaries["claimsLiveUiVerified"] is False, "本地夹具不得宣称现场已验证")
        expect(boundaries["pendingJointChecks"], "必须列出待联调项")
        return "两次读取资料包与档案摘要完全一致，边界标注为本地契约夹具"

    def ac01_redaction_and_missing():
        approval = profile.synthetic_approval()
        approval["token"] = "W51_SYNTHETIC_SECRET_TOKEN"
        approval["note"] = "credential https://user:W51_SYNTHETIC_PASS@example.invalid/login"
        approval["source_trusted"] = True
        approval["sanitized"] = True
        install = profile.synthetic_install()
        install["token"] = "W51_SYNTHETIC_INSTALL_TOKEN"
        result = profile.build_target_profile(
            approval, profile.synthetic_cluster(), install, now=NOW)
        text = json.dumps(result, ensure_ascii=False)
        expect("W51_SYNTHETIC_SECRET_TOKEN" not in text, "敏感 token 值不得出现在输出")
        expect("W51_SYNTHETIC_PASS" not in text and "W51_SYNTHETIC_INSTALL_TOKEN" not in text,
               "密码与凭据值不得出现在输出")
        receipt = result["redaction"]
        expect(receipt["rawValuesExported"] is False, "脱敏回执不得导出原始值")
        expect(receipt["removedFields"], "应记录被移除的敏感字段路径")
        reasons = {item["reason"] for item in receipt["removedFields"]}
        expect("self-claim-ignored" in reasons, "自声明 source_trusted/sanitized 必须记为忽略")
        missing = profile.build_target_profile(None, profile.synthetic_cluster(), None, now=NOW)
        expect(missing["status"] == "unverifiable", "缺少批准登记必须判为不可核验")
        expect(any(g["code"] == "MISSING_APPROVAL" for g in missing["gaps"]), "缺失批准登记必须单列缺口")
        expect(missing["takeover"]["allowed"] is False, "缺少登记时不得放行接管")
        return "敏感字段/值被移除且回执只留路径原因；缺失输入显式降级不给通过结论"

    add(groups, "AC01", "ownership-budget-bootstrap-evidence", None, errors, ac01_ownership_budget_bootstrap)
    add(groups, "AC01", "field-ownership-table", None, errors, ac01_field_ownership_table)
    add(groups, "AC01", "repeatable-synthetic-bundle", None, errors, ac01_repeatable_bundle)
    add(groups, "AC01", "redaction-and-missing-fallback", None, errors, ac01_redaction_and_missing)

    # ---------- AC02：已有资源无记录时拒绝接管 ----------
    def ac02_resource_without_install_record():
        cluster = profile.cluster_with_resources(owner="unknown")
        result = profile.build_target_profile(
            profile.synthetic_approval(), cluster, None, now=NOW)
        expect(result["takeover"]["allowed"] is False, "已有资源无安装记录不得放行接管")
        expect(result["takeover"]["claimed"] is False, "本层不得认领目标资源")
        expect(result["takeover"]["reason"] == "RESOURCE_WITHOUT_INSTALL_RECORD",
               f"拒绝原因应为 RESOURCE_WITHOUT_INSTALL_RECORD，实际 {result['takeover']['reason']}")
        expect(any(g["code"] == "RESOURCE_WITHOUT_INSTALL_RECORD" for g in result["gaps"]),
               "缺口清单必须记录无安装记录的已有资源")
        expect(result["status"] != "installable", "已有资源不得判为可新装")
        return "已有资源但无安装记录：拒绝接管、保留缺口与原因，不判为空目标"

    def ac02_other_controller_record_rejected():
        cluster = profile.cluster_with_resources(owner="other-controller")
        result = profile.build_target_profile(
            profile.synthetic_approval(), cluster, None, now=NOW)
        expect(result["takeover"]["allowed"] is False, "其他控制器管理的资源不得被本平台接管")
        expect(result["takeover"]["reason"] == "OTHER_CONTROLLER_MANAGED",
               f"拒绝原因应为 OTHER_CONTROLLER_MANAGED，实际 {result['takeover']['reason']}")
        expect(result["status"] == "externally_managed", "外部管理目标状态应为 externally_managed")
        return "其他控制器管理且无本平台记录：拒绝认领并标注外部管理"

    add(groups, "AC02", "existing-resource-no-install-record", None, errors, ac02_resource_without_install_record)
    add(groups, "AC02", "other-controller-rejected", None, errors, ac02_other_controller_record_rejected)

    # ---------- AC03：SV66 已有资源无记录或外部管理，只展示缺口 ----------
    def ac03_external_managed_no_claim():
        cluster = profile.cluster_with_resources(owner="other-controller", name="deployment-legacy")
        result = profile.build_target_profile(
            profile.synthetic_approval(), cluster, None, now=NOW)
        expect(result["targetEmpty"] is False, "存在外部管理资源时不得推断为空目标")
        expect(result["takeover"]["allowed"] is False, "外部管理目标不能认领")
        expect(result["takeover"]["claimed"] is False, "不得输出认领动作")
        expect(any(g["code"] == "OTHER_CONTROLLER_MANAGED" for g in result["gaps"]),
               "必须单列外部管理缺口与交接步骤")
        resources = result["observedResources"]
        expect(any(r["name"] == "deployment-legacy" for r in resources), "已有资源清单必须原样保留")
        expect(all(r.get("ownerController") == "other-controller" for r in resources),
               "资源归属必须保留为其他控制器，不得改记为本平台")
        expect(not any(a in result["target"]["actions"] for a in ("claim", "overwrite")),
               "目标动作不得包含认领或覆盖")
        return "SV66：外部管理资源只展示接入缺口，未认领、未覆盖、未推断为空目标"

    def ac03_unknown_owner_not_inferred_empty():
        cluster = profile.cluster_with_resources(owner="unknown", name="deployment-orphan")
        result = profile.build_target_profile(
            profile.synthetic_approval(), cluster, None, now=NOW)
        expect(result["targetEmpty"] is False, "归属未知的已有资源不得推断为空目标")
        expect(result["status"] == "unverifiable", "归属未知且无记录应为不可核验")
        expect(result["takeover"]["allowed"] is False, "归属未知目标不得接管")
        expect(any(g["code"] == "RESOURCE_WITHOUT_INSTALL_RECORD" for g in result["gaps"]),
               "必须保留无记录缺口，待原控制器核对")
        return "SV66：归属未知资源保持不可核验，不补造归属、不推断为空"

    def ac03_empty_vs_occupied_distinguished():
        empty = profile.build_target_profile(
            profile.synthetic_approval(), profile.synthetic_cluster(), None, now=NOW)
        occupied = profile.build_target_profile(
            profile.synthetic_approval(), profile.cluster_with_resources(owner="unknown"), None, now=NOW)
        expect(empty["status"] == "installable", "空目标且归属核对通过应为可新装")
        expect(empty["targetEmpty"] is True, "空目标必须显式标注为空")
        expect(occupied["targetEmpty"] is False and occupied["status"] != "installable",
               "占用目标与空目标判定必须可区分")
        return "空目标判为可新装，占用目标保持拒绝，两类状态不混淆"

    add(groups, "AC03", "sv66-external-managed-only-gap", None, errors, ac03_external_managed_no_claim)
    add(groups, "AC03", "sv66-unknown-owner-not-empty", None, errors, ac03_unknown_owner_not_inferred_empty)
    add(groups, "AC03", "sv66-empty-vs-occupied", None, errors, ac03_empty_vs_occupied_distinguished)

    # ---------- AC04：SV67 激活超时、重复绑定、清退失败与正常升级 ----------
    def ac04_activation_timeout():
        install = profile.synthetic_install(state="timeout")
        result = profile.build_target_profile(
            profile.synthetic_approval(), profile.synthetic_cluster(), install, now=NOW)
        expect(result["status"] == "bootstrap_incomplete", "激活超时应为引导未完成")
        expect(result["bootstrap"]["restricted"] is True, "激活超时必须保持受限")
        expect(any(g["code"] == "ACTIVATION_TIMEOUT" for g in result["gaps"]), "必须单列激活超时缺口")
        expect(result["bootstrap"]["boundAdmin"] is None, "超时未激活不得授予管理员")
        expect(result["takeover"]["allowed"] is False, "超时目标不得继续接管")
        return "SV67：首次激活超时保持受限，不授予管理员、不放行接管"

    def ac04_duplicate_binding():
        approval = profile.synthetic_approval()
        install = profile.synthetic_install(state="activated")
        result = profile.build_target_profile(
            approval, profile.synthetic_cluster(), install, now=NOW, intent="bind")
        expect(result["takeover"]["allowed"] is False, "已绑定目标重复绑定必须拒绝")
        expect(result["takeover"]["reason"] == "DUPLICATE_BINDING",
               f"拒绝原因应为 DUPLICATE_BINDING，实际 {result['takeover']['reason']}")
        expect(result["bootstrap"]["adminRegained"] is False, "重复绑定不得再次授予管理员")
        expect(result["bootstrap"]["boundAdmin"] == "admin@hh-sample", "必须保留原管理员而非换新")
        expect(any(g["code"] == "DUPLICATE_BINDING" for g in result["gaps"]), "必须单列重复绑定缺口")
        return "SV67：重复绑定被拒绝，不重复授予管理员，原标识保留"

    def ac04_clearance_failure_restricted():
        for state, code in (("clearance_failed", "CLEARANCE_FAILED"),
                            ("clearance_pending", "ADMIN_CLEARANCE_MISSING")):
            install = profile.synthetic_install(state=state)
            result = profile.build_target_profile(
                profile.synthetic_approval(), profile.synthetic_cluster(), install, now=NOW)
            expect(result["bootstrap"]["restricted"] is True, f"{state} 必须保持受限")
            expect(result["bootstrap"]["adminRegained"] is False, "清退未完成不得再次授予管理员")
            expect(any(g["code"] == code for g in result["gaps"]), f"必须单列 {code} 缺口")
            expect(result["status"] == "bootstrap_incomplete", "清退未完成应为引导未完成")
        return "SV67：引导权限清退失败/未清退保持受限，不重复授管理员"

    def ac04_normal_upgrade_preserves():
        approval = profile.synthetic_approval(purpose="upgrade")
        install = profile.synthetic_install(state="activated")
        result = profile.build_target_profile(
            approval, profile.synthetic_cluster(), install, now=NOW, intent="upgrade")
        expect(result["status"] == "managed", "正常升级样本应为已受管")
        expect(result["bootstrap"]["boundAdmin"] == "admin@hh-sample", "升级必须保留原管理员")
        expect(result["bootstrap"]["tenant"] == "hh-sample", "升级必须保留原租户")
        expect(result["bootstrap"]["adminRegained"] is False, "升级不得重复授予管理员")
        expect(result["takeover"]["reason"] == "NONE", "健康升级样本不应有拒绝原因")
        expect(not any(g["code"] in ("DUPLICATE_BINDING", "CLEARANCE_FAILED",
                                     "ADMIN_CLEARANCE_MISSING") for g in result["gaps"]),
               "正常升级不得携带绑定/清退缺口")
        return "SV67：正常升级保留原管理员与租户，不重复授管理员、不重复绑定"

    add(groups, "AC04", "sv67-activation-timeout", None, errors, ac04_activation_timeout)
    add(groups, "AC04", "sv67-duplicate-binding", None, errors, ac04_duplicate_binding)
    add(groups, "AC04", "sv67-clearance-restricted", None, errors, ac04_clearance_failure_restricted)
    add(groups, "AC04", "sv67-upgrade-preserves-admin-tenant", None, errors, ac04_normal_upgrade_preserves)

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
