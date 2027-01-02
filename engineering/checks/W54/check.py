#!/usr/bin/env python3
"""W54 恢复依据检查器：本地契约夹具覆盖 AC01–AC04（SV72/SV73）。

不连接集群、不启动业务服务、不写业务表；只核对合成/脱敏离线夹具上的
升级保护判断、覆盖独立性、隔离目标与核验摘要、已验证对象承认规则。
不宣称现场 UI、真实施演或集群验证已通过。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W54"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")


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
        from engineering.studio.recovery import evidence
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import evidence failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    # ---------- AC01：分别核实数据库与附件覆盖、隔离目标和核验摘要 ----------
    def ac01_coverage_separated():
        bundle = evidence.synthetic_inputs()
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "proceed",
               f"基线健康夹具应判可升级: {result['judgment']['reasons']}")
        db = result["coverage"]["database"]
        att = result["coverage"]["attachment"]
        expect(db["covered"] is True, "数据库覆盖应独立核实为已覆盖")
        expect(att["covered"] is True, "附件覆盖应独立核实为已覆盖")
        expect(db["present"] and db["fresh"] and db["digestMatch"],
               "数据库覆盖须同时满足存在、有效、摘要相符")
        expect(att["present"] and att["fresh"] and att["digestMatch"],
               "附件覆盖须同时满足存在、有效、摘要相符")
        expect(result["target"]["bindingLinked"] is True, "隔离目标绑定须连通获准上下文")
        expect(result["target"]["isolated"] is True, "演练目标须为隔离恢复目标")
        expect(result["summary"]["digestMatch"] is True, "恢复摘要须与记录摘要相符")
        expect(result["summary"]["drillReplayed"] is True, "独立演练须已回放")
        expect(result["summary"]["sourceVolumeUnchanged"] is True, "源卷对照须未变化")
        return "数据库/附件覆盖分别核实；隔离目标连通；恢复摘要、回放与源卷对照一致"

    def ac01_command_and_diff_trace():
        bundle = evidence.synthetic_inputs()
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        commands = result["commands"]
        expect(len(commands) >= 3, "须分别留存数据库、附件与演练核对命令")
        for cmd in commands:
            expect(cmd["exitCode"] == 0, f"基线命令退出码应为 0: {cmd}")
            expect(cmd["preDiff"] and cmd["postDiff"], "须留存受控前后差异引用")
            expect(cmd["action"] and cmd["kind"], "命令记录须带动作与对象类别")
        kinds = {cmd["kind"] for cmd in commands}
        expect({"database", "attachment"} <= kinds, "数据库与附件命令须分别留痕")
        return "逐项命令与退出码、受控前后差异引用均可复核"

    def ac01_boundary_local_fixture():
        boundary = evidence.boundary()
        expect(boundary["testedBoundary"] == "local-contract-fixture", "边界必须标注本地契约夹具")
        expect(boundary["claimsLiveUiVerified"] is False, "不得宣称现场 UI 已验证")
        expect(boundary["claimsLiveClusterVerified"] is False, "不得宣称真实集群/真实施演已验证")
        expect(boundary["pendingJointChecks"], "必须列出待联调项")
        return "边界标注本地契约夹具；未宣称现场 UI、真实施演或集群已验证"

    def ac01_redaction_receipt():
        bundle = evidence.synthetic_inputs()
        secret = "W54_SYNTHETIC_SECRET_TOKEN"
        bundle["points"]["database"] = evidence.synthetic_recovery_point(
            kind="database", notes={"token": secret, "password": "db-secret"})
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        text = json.dumps(result, ensure_ascii=False)
        expect(secret not in text, "敏感值不得出现在判断结果与台账输出中")
        expect("db-secret" not in text, "口令类敏感值不得回传")
        receipt = result["redaction"]
        expect(receipt["rawValuesExported"] is False, "脱敏回执不得导出原始值")
        expect(receipt["removedFields"], "应记录被移除的敏感字段路径与原因")
        expect(all(set(item) == {"path", "reason"} for item in receipt["removedFields"]),
               "移除记录只能留路径与原因，不得含原值")
        return "备注中的敏感键被移除，脱敏回执只留路径/原因，不导出原始值"

    add(groups, "AC01", "coverage-separated-verified", errors, ac01_coverage_separated)
    add(groups, "AC01", "command-exit-code-and-diff", errors, ac01_command_and_diff_trace)
    add(groups, "AC01", "boundary-local-fixture", errors, ac01_boundary_local_fixture)
    add(groups, "AC01", "redaction-receipt", errors, ac01_redaction_receipt)

    # ---------- AC02：缺必要恢复点阻断，数据库通过不能代表附件通过 ----------
    def ac02_attachment_missing_blocked():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["attachment"] = None
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "blocked", "缺附件恢复点必须阻断升级")
        expect(result["coverage"]["database"]["covered"] is True,
               "数据库通过须独立成立，不被附件缺口改写")
        expect(result["coverage"]["attachment"]["covered"] is False,
               "附件缺恢复点不得判为已覆盖")
        codes = [r["code"] for r in result["judgment"]["reasons"]]
        expect("MISSING_RECOVERY_POINT" in codes, "附件缺恢复点须记 MISSING_RECOVERY_POINT")
        expect("ATTACHMENT_COVERAGE_MISSING" in codes,
               "须显式记录数据库通过不能代表附件通过")
        att_reason = next(r for r in result["judgment"]["reasons"]
                          if r["code"] == "ATTACHMENT_COVERAGE_MISSING")
        expect(att_reason["kind"] == "attachment", "附件缺口原因须标注对象类别")
        return "数据库已通过而附件缺恢复点：阻断并单列附件缺口，数据库结论不代表附件"

    def ac02_database_missing_blocked():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["database"] = None
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "blocked", "缺数据库恢复点必须阻断升级")
        expect(result["coverage"]["database"]["covered"] is False, "数据库缺恢复点不得判已覆盖")
        expect(result["coverage"]["attachment"]["covered"] is True,
               "附件通过不能补救数据库缺口，两者结论独立")
        codes = [r["code"] for r in result["judgment"]["reasons"]]
        expect("MISSING_RECOVERY_POINT" in codes, "数据库缺恢复点须记 MISSING_RECOVERY_POINT")
        return "附件已通过而数据库缺恢复点：阻断并单列数据库缺口，结论互不替代"

    def ac02_coverage_independence():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["attachment"] = None
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        db = result["coverage"]["database"]
        att = result["coverage"]["attachment"]
        expect(db["covered"] != att["covered"], "两类覆盖结论必须相互独立")
        expect(not att["covered"] or db["covered"], "不存在附件通过而数据库被连带通过")
        admitted = result["drill"]["admittedObjects"]
        expect(all(obj["kind"] == "database" for obj in admitted),
               "缺附件证据时不得承认任何附件对象")
        return "覆盖矩阵：数据库与附件各自独立判定，缺证据一侧不被另一侧连带通过"

    add(groups, "AC02", "attachment-missing-blocked", errors, ac02_attachment_missing_blocked)
    add(groups, "AC02", "database-missing-blocked", errors, ac02_database_missing_blocked)
    add(groups, "AC02", "coverage-independence", errors, ac02_coverage_independence)

    # ---------- AC03 · SV72：记录过期 / 迁移不兼容，执行前阻断，禁止自动降级 ----------
    def ac03_sv72_expired_point_blocked():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["database"] = evidence.synthetic_recovery_point(
            kind="database", expired=True)
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "blocked", "恢复点记录过期必须执行前阻断")
        codes = [r["code"] for r in result["judgment"]["reasons"]]
        expect("RECOVERY_POINT_EXPIRED" in codes, "过期记录须记 RECOVERY_POINT_EXPIRED")
        expired = next(r for r in result["judgment"]["reasons"]
                       if r["code"] == "RECOVERY_POINT_EXPIRED")
        expect(expired["manualRef"], "阻断原因须指向负责手册")
        expect(result["judgment"]["downgradeProhibited"] is True, "禁止自动降级")
        expect(result["judgment"]["autoDowngrade"] is False, "不得给出自动降级动作")
        expect(result["judgment"]["executedBeforeGuard"] is False, "阻断发生在执行之前")
        return "SV72 恢复点过期：执行前阻断，显示原因与负责手册，不自动降级"

    def ac03_sv72_migration_incompatible_blocked():
        bundle = evidence.synthetic_inputs()
        bundle["migration"] = evidence.synthetic_migration(compatible=False)
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "blocked", "数据库迁移不兼容必须执行前阻断")
        codes = [r["code"] for r in result["judgment"]["reasons"]]
        expect("MIGRATION_INCOMPATIBLE" in codes, "迁移不兼容须记 MIGRATION_INCOMPATIBLE")
        incompat = next(r for r in result["judgment"]["reasons"]
                        if r["code"] == "MIGRATION_INCOMPATIBLE")
        expect(incompat["manualRef"], "阻断原因须指向负责迁移手册")
        expect(result["judgment"]["downgradeProhibited"] is True, "禁止自动降级数据库")
        expect(result["judgment"]["autoDowngrade"] is False, "不得回退/降级数据库")
        return "SV72 迁移策略不兼容：执行前阻断，显示原因与负责手册，不自动回退"

    def ac03_sv72_no_downgrade_action():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["attachment"] = evidence.synthetic_recovery_point(
            kind="attachment", expired=True)
        blocked = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(blocked["judgment"]["verdict"] == "blocked", "过期附件恢复点须阻断")
        actions = [cmd["action"] for cmd in blocked["commands"]]
        expect(not any("downgrade" in a.lower() or "rollback" in a.lower() for a in actions),
               "阻断场景不得产出降级/回退动作")
        for cmd in blocked["commands"]:
            expect(cmd["exitCode"] in (0, 1), "夹具命令退出码只记录核对结果，不触发执行")
        expect(blocked["judgment"]["downgradeProhibited"] is True, "降级禁令须随判断保留")
        return "阻断判断不含降级/回退动作；降级禁令随原因一并留存"

    add(groups, "AC03", "sv72-expired-point-blocked", errors, ac03_sv72_expired_point_blocked)
    add(groups, "AC03", "sv72-migration-incompatible-blocked", errors, ac03_sv72_migration_incompatible_blocked)
    add(groups, "AC03", "sv72-no-automatic-downgrade", errors, ac03_sv72_no_downgrade_action)

    # ---------- AC04 · SV73：隔离目标回放，仅承认已验证对象，未覆盖项单列 ----------
    def ac04_sv73_isolated_replay_healthy():
        bundle = evidence.synthetic_inputs()
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["target"]["isolated"] is True, "演练须在隔离恢复目标回放")
        expect(result["summary"]["sourceVolumeUnchanged"] is True, "源卷对照须未变化")
        expect(result["summary"]["digestMatch"] is True, "恢复摘要须可核对")
        expected = [obj["objectRef"] for obj in bundle["drill"]["expectedObjects"]]
        admitted = [obj["objectRef"] for obj in result["drill"]["admittedObjects"]]
        expect(sorted(admitted) == sorted(expected), "已验证对象应全部被承认")
        expect(result["drill"]["uncoveredObjects"] == [], "健康夹具未覆盖项应为空")
        return "SV73 隔离目标回放：源卷未变、摘要相符，已验证对象全部承认，未覆盖项为空"

    def ac04_sv73_db_evidence_only_missing_attachment():
        bundle = evidence.synthetic_inputs()
        bundle["points"]["attachment"] = None
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        admitted = result["drill"]["admittedObjects"]
        expect(all(obj["kind"] == "database" for obj in admitted),
               "缺附件证据时只承认数据库对象")
        admitted_refs = {obj["objectRef"] for obj in admitted}
        uncovered = {obj["objectRef"] for obj in result["drill"]["uncoveredObjects"]}
        expected_att = [obj["objectRef"] for obj in bundle["drill"]["expectedObjects"]
                        if obj["kind"] == "attachment"]
        for ref in expected_att:
            expect(ref not in admitted_refs, f"附件对象 {ref} 不得被承认")
            expect(ref in uncovered, f"未覆盖附件对象 {ref} 须单列")
        expect(result["judgment"]["verdict"] == "blocked", "缺附件证据不得判演练通过")
        return "SV73 仅数据库证据：附件对象不承认并单列未覆盖项，判断保持阻断"

    def ac04_sv73_source_volume_drift_rejected():
        bundle = evidence.synthetic_inputs()
        bundle["drill"] = evidence.synthetic_drill(source_unchanged=False)
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        expect(result["judgment"]["verdict"] == "blocked", "源卷变化时演练结果不得采信")
        codes = [r["code"] for r in result["judgment"]["reasons"]]
        expect("SOURCE_VOLUME_DRIFT" in codes, "源卷前后不一致须记 SOURCE_VOLUME_DRIFT")
        expect(result["summary"]["sourceVolumeUnchanged"] is False, "源卷对照须标记未通过")
        return "SV73 源卷对照发生漂移：阻断采信，不承认本次演练对象"

    def ac04_sv73_only_verified_objects_admitted():
        bundle = evidence.synthetic_inputs()
        # 演练回放中夹带一个恢复点未登记的对象
        rogue = {"objectRef": "obj-attachment-rogue", "kind": "attachment",
                 "digest": "sha256:rogue"}
        bundle["drill"]["restoredObjects"] = list(bundle["drill"]["restoredObjects"]) + [rogue]
        result = evidence.evaluate_upgrade_guard(
            points=bundle["points"], migration=bundle["migration"],
            drill=bundle["drill"], context=bundle["context"])
        admitted_refs = {obj["objectRef"] for obj in result["drill"]["admittedObjects"]}
        expect("obj-attachment-rogue" not in admitted_refs, "未在恢复点登记的对象不得承认")
        uncovered_refs = {obj["objectRef"] for obj in result["drill"]["uncoveredObjects"]}
        expect("obj-attachment-rogue" in uncovered_refs, "未验证对象须列入未覆盖项")
        return "SV73 只承认恢复点已验证且摘要相符的对象；夹带对象剔除并单列"

    add(groups, "AC04", "sv73-isolated-replay-healthy", errors, ac04_sv73_isolated_replay_healthy)
    add(groups, "AC04", "sv73-db-evidence-only", errors, ac04_sv73_db_evidence_only_missing_attachment)
    add(groups, "AC04", "sv73-source-volume-drift", errors, ac04_sv73_source_volume_drift_rejected)
    add(groups, "AC04", "sv73-only-verified-admitted", errors, ac04_sv73_only_verified_objects_admitted)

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
