#!/usr/bin/env python3
"""W02 核对实例明细检查器：本地契约夹具覆盖 AC01–AC04/SV05/SV06。"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W02"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")
DEFAULT_NOW = "2026-12-31T00:10:00Z"
EXPECTED_MODULES = ("iam", "basic", "file", "message", "workflow", "open", "ops", "release")


def add(groups, check, name, errors, fn):
    try:
        out = fn()
        groups[check][name] = {"status": "passed", "detail": out or "ok"}
    except Exception as exc:  # noqa: BLE001
        groups[check][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        errors.append(f"{check}/{name}: {type(exc).__name__}: {exc}")


def main():
    groups = {key: {} for key in REQUIRED}
    errors = []
    try:
        from engineering.studio.sources import instances
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import instances failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    # ---------- AC01：逐实例稳定标识、镜像归属、重建前后观测 ----------
    def ac01_stable_identity_and_image():
        obs = instances.synthetic_observation("before")
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        expect(projection["state"] == "ok", "完整观测应可投影")
        expect(projection["detailStatus"] == "complete", "完整观测 detailStatus 应为 complete")
        workload = projection["workloads"][0]
        expect(len(workload["instances"]) == 3, "应有 3 个逐实例条目")
        ids = [item["instanceId"] for item in workload["instances"]]
        input_uids = [item["podUid"] for item in obs["workloads"][0]["instances"]]
        expect(ids == input_uids, "稳定标识必须来自输入 podUid，不得另行生成")
        expect(len(set(ids)) == 3, "实例稳定标识不得重复")
        for inst in workload["instances"]:
            expect(inst["identitySource"] == "podUid", "应标明稳定标识来源")
            expect(inst["displayNameIsIdentity"] is False, "展示名称不得充当身份")
            expect(inst["image"]["digest"] == instances.synthetic_expected_image()["digest"],
                   "镜像摘要应逐实例归属")
            expect(inst["image"]["status"] == "match", "逐实例镜像应可核对为一致")
            expect(inst["batchRef"] and inst["batchRef"]["receiptRef"], "批次引用应保留")
            expect(inst["observedAt"] == obs["observedAt"], "应保留观测时间")
        repeat = instances.project_instances(
            copy.deepcopy(obs), expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        expect(projection["projectionDigest"] == repeat["projectionDigest"],
               "同输入同判定时刻投影必须可重复")
        expect(projection["redaction"]["rawValuesExported"] is False,
               "脱敏回执不得导出原始值")
        return "3 个实例稳定标识来自上游 podUid，逐实例镜像与批次归属、观测时间完整可重复"

    def ac01_redaction_and_format_states():
        obs = instances.synthetic_observation("before")
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        text = json.dumps(projection, ensure_ascii=False)
        expect("W02_SYNTHETIC_TOKEN" not in text, "敏感 token 值不得进入投影")
        expect("W02_SYNTHETIC_PASS" not in text, "凭据 URL 值不得进入投影")
        receipt = projection["redaction"]
        expect(receipt["removedFields"] and receipt["replacedValues"],
               "应记录移除字段与替换值路径")
        expect(all(set(item) == {"path", "reason"}
                   for item in receipt["removedFields"] + receipt["replacedValues"]),
               "脱敏回执不能携带原始值")
        expect(receipt["rawValuesExported"] is False, "脱敏回执标记不得导出原始值")
        unknown = copy.deepcopy(obs)
        unknown["schemaVersion"] = "2.0"
        r_unknown = instances.project_instances(unknown, now=DEFAULT_NOW)
        expect(r_unknown["state"] == "unsupported_version", "未知主版本必须拒绝")
        expect(r_unknown["errorCode"] == "UNKNOWN_MAJOR_VERSION", "未知主版本错误码错误")
        malformed = copy.deepcopy(obs)
        malformed["workloads"] = "bad"
        r_bad = instances.project_instances(malformed, now=DEFAULT_NOW)
        expect(r_bad["state"] == "invalid_format", "格式错误应显式返回 invalid_format")
        r_empty = instances.project_instances(None, now=DEFAULT_NOW)
        expect(r_empty["state"] == "empty", "无输入应返回空态")
        expect(r_bad["state"] != r_empty["state"], "格式错误与空态必须可区分")
        return "敏感值已移除且回执仅留路径原因；未知主版本/格式错误/空态可区分"

    def ac01_rebuild_two_observations():
        before_obs = instances.synthetic_observation("before")
        after_obs = instances.synthetic_observation("after")
        rebuilt = instances.project_rebuild(
            before_obs, after_obs,
            expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        comparison = rebuilt["comparison"]
        expect(comparison["comparable"] is True, "两次完整观测应可比较")
        expect(rebuilt["before"]["detailStatus"] == "complete", "重建前明细应完整")
        expect(rebuilt["after"]["detailStatus"] == "complete", "重建后明细应完整")
        before_ids = {i["instanceId"] for i in rebuilt["before"]["workloads"][0]["instances"]}
        after_ids = {i["instanceId"] for i in rebuilt["after"]["workloads"][0]["instances"]}
        expect(not (before_ids & after_ids), "重建后新 UID 不得与旧实例合并")
        expect(set(comparison["addedInstanceIds"]) == after_ids, "新增实例应来自重建后 UID")
        expect(set(comparison["removedInstanceIds"]) == before_ids, "消失实例应来自重建前 UID")
        expect(comparison["retainedInstanceIds"] == [], "不同稳定标识不得判为同一实例")
        expect(len(comparison["sameNameRebuilt"]) == 2, "应识别 2 个同名重建实例")
        for pair in comparison["sameNameRebuilt"]:
            expect(pair["merged"] is False, "同名重建实例不得合并")
            expect(pair["beforeInstanceId"] != pair["afterInstanceId"],
                   "同名重建前后稳定标识必须不同")
        return "重建前/后两次观测均保留，3 个新 UID 独立；2 个同名重建仅配对不合并"

    add(groups, "AC01", "stable-id-and-image-projection", errors, ac01_stable_identity_and_image)
    add(groups, "AC01", "redaction-and-format-states", errors, ac01_redaction_and_format_states)
    add(groups, "AC01", "rebuild-two-observations", errors, ac01_rebuild_two_observations)

    # ---------- AC02：只有就绪数量时明细缺口，不虚构实例名 ----------
    def ac02_count_only_gap():
        obs = instances.count_only_observation(ready=3, desired=3)
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        expect(projection["state"] == "detail_gap", "只有就绪数应返回 detail_gap")
        expect(projection["detailStatus"] == "gap", "detailStatus 应为 gap")
        gap = projection["detailGap"]
        expect(gap["code"] == "INSTANCE_DETAILS_MISSING", "缺口码应为 INSTANCE_DETAILS_MISSING")
        expect(gap["message"] == "已知 3 个就绪副本，缺少实例明细",
               f"缺口文案不符: {gap['message']}")
        workload = projection["workloads"][0]
        expect(workload["instances"] == [], "缺明细时不得生成实例记录")
        expect(workload["counts"]["ready"] == 3, "就绪数量必须可读")
        expect(workload["counts"]["details"] == 0, "明细数量应为 0")
        expect(workload["imageStatus"]["status"] == "not_inferable_from_count",
               "不得由数量推断镜像一致")
        expect(workload["imageStatus"]["consistent"] is None,
               "缺明细时镜像一致性结论必须为空")
        expect(projection["canReplaceSv05"] is False, "缺明细结果不能替代 SV05")
        return "已知 3 个就绪副本时返回明细缺口；数量可读、0 个虚构实例、不推断镜像一致"

    def ac02_no_fabricated_identity():
        obs = instances.count_only_observation(ready=2, desired=2)
        projection = instances.project_instances(obs, now=DEFAULT_NOW)
        workload = projection["workloads"][0]
        expect(workload["instances"] == [], "不得按数量生成实例名")
        expect(workload["fabricatedInstanceCount"] == 0, "虚构实例数必须为 0")
        canonical = json.dumps(projection, ensure_ascii=False)
        expect("podName" not in canonical, "缺明细输出不得包含编造的 podName")
        expect("\"instanceId\"" not in canonical, "缺明细输出不得包含实例标识字段值")
        expect(workload["entryCount"] >= 1 and workload["counts"]["ready"] == 2,
               "数量与入口信息仍可读，但实例明细为空")
        expect(workload["imageStatus"]["reason"] == "NOT_INFERABLE_FROM_COUNT",
               "镜像状态原因必须说明不能由数量推断")
        expect(workload["imageStatus"]["matched"] is None
               and workload["imageStatus"]["drift"] is None,
               "缺明细时不得给出镜像核对数量")
        unknown = copy.deepcopy(obs)
        unknown["schemaVersion"] = "9.0"
        r_unknown = instances.project_instances(unknown, now=DEFAULT_NOW)
        expect(r_unknown["state"] == "unsupported_version", "数量观测同样拒绝未知主版本")
        return "数量路径不生成实例名或镜像结论，未知主版本仍被拒绝"

    def ac02_partial_missing_stable_id():
        obs = instances.synthetic_observation("before")
        work = obs["workloads"][0]
        del work["instances"][1]["podUid"]
        work["instances"][1]["podName"] = "hh-server-only-display-name"
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        expect(projection["state"] in ("detail_gap", "ok"), "缺稳定标识不得静默成功伪造")
        expect(projection["detailStatus"] == "gap", "缺稳定标识应记为明细缺口")
        workload = projection["workloads"][0]
        expect(len(workload["instances"]) == 2, "无稳定标识的条目不得进入实例列表")
        expect(all(i["instanceId"] != "hh-server-only-display-name"
                   for i in workload["instances"]), "不得用展示名充当实例标识")
        codes = {g["code"] for g in projection["gaps"]}
        expect("MISSING_STABLE_INSTANCE_ID" in codes, "应记录 MISSING_STABLE_INSTANCE_ID")
        expect(projection["canReplaceSv05"] is False, "缺稳定标识不能替代 SV05")
        return "缺少稳定标识的实例只记录缺口，不用展示名/id 序号补造身份"

    def ac02_k09_count_adapter():
        k09 = {
            "schemaVersion": "1.0", "task": "K09", "ok": True, "intent": "verify",
            "uid": "cluster-uid-dev", "digest": "sha256:" + "2" * 64, "verified": True,
            "steps": [], "verify": {
                "verified": True, "instances": 2, "version": "0.1.0",
                "runtimeDigest": "sha256:" + "a" * 64,
                "image": "registry.local/hh/server:0.1.0-local",
                "modules": list(EXPECTED_MODULES),
                "configVersion": "1.0", "routeChecked": True,
            },
        }
        projection = instances.project_from_k09_verify(
            k09, context={"workspace_id": "hh-sample", "app": "A", "env": "test",
                          "cluster_uid": "cluster-uid-dev", "namespace": "hh-test"},
            expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        expect(projection["state"] == "detail_gap", "K09 只有就绪数时应转明细缺口")
        expect(projection["detailGap"]["message"] == "已知 2 个就绪副本，缺少实例明细",
               "K09 数量不足以证明逐实例镜像")
        expect(projection["workloads"][0]["instances"] == [], "K09 数量路径不得生成实例")
        expect(projection["canReplaceSv05"] is False, "K09 数量结果不得替代 SV05")
        return "K09 仅给就绪数 2 时显式转明细缺口，不生成逐实例条目"

    add(groups, "AC02", "count-only-returns-gap", errors, ac02_count_only_gap)
    add(groups, "AC02", "count-only-no-fabricated-identity", errors, ac02_no_fabricated_identity)
    add(groups, "AC02", "partial-missing-stable-id", errors, ac02_partial_missing_stable_id)
    add(groups, "AC02", "k09-count-adapter-gap", errors, ac02_k09_count_adapter)

    # ---------- AC03：SV05 一个后端、八个模块、多个副本、逐实例核对与入口 ----------
    def ac03_one_backend_eight_modules():
        obs = instances.synthetic_observation("before")
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        app = projection["application"]
        expect(app["backendWorkloads"] == ["hh-server"], "应只有一个后端工作负载 hh-server")
        expect(app["singleBackend"] is True, "singleBackend 应为 True")
        workload = projection["workloads"][0]
        expect(workload["serviceCount"] == 1, "模块不得重复成服务")
        expect(workload["modulesAsServices"] is False, "模块不得被投影成服务")
        module_ids = [m["id"] for m in workload["modules"]]
        expect(len(module_ids) == 8, "应展示八个模块")
        expect(set(module_ids) == set(EXPECTED_MODULES), "模块清单必须为现行八个模块")
        expect(len(set(module_ids)) == 8, "模块不得重复")
        expect(all(m["isService"] is False for m in workload["modules"]),
               "每个模块均不得标为服务")
        expect(app["moduleCount"] == 8, "应用汇总模块数应为 8")
        aux_roles = {a["role"] for a in projection["auxiliary"]}
        expect({"staticEntry", "database", "migrationJob"} <= aux_roles,
               "前端入口/数据库/迁移 Job 应单独标识")
        expect("postgres" not in app["backendWorkloads"], "数据库不得计入后端工作负载")
        expect(projection["state"] == "ok" and projection["verdict"] == "pass",
               "完整、未过期观测应可给出本地 pass 结论")
        return "1 个 hh-server 后端、8 个去重模块且不成服务；辅助资源单列并保持 1 个后端"

    def ac03_expand_instances_and_entry():
        obs = instances.synthetic_observation("before")
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        workload = projection["workloads"][0]
        expect(workload["entryCount"] >= 1, "应用入口必须存在")
        expect(len(workload["instances"]) == 3, "应可展开 3 个副本")
        for inst in workload["instances"]:
            entry = instances.entry_for_instance(projection, inst["instanceId"])
            expect(entry is not None, "每个实例必须能返回入口")
            expect(entry["host"] == "sandbox.hh.test" and entry["path"] == "/",
                   "入口域名/路径应匹配")
            expect(entry["bff"] == "same-origin", "入口应指向同源 BFF")
            expect(entry["backendWorkload"] == "hh-server", "入口应返回后端工作负载")
            expect(inst["entry"] == entry, "实例记录应携带同一入口引用")
        expect(instances.entry_for_instance(projection, "not-exist") is None,
               "未知实例不得返回入口")
        expect(projection["canReplaceSv05"] is True, "完整证据可支撑 SV05")
        return "3 个副本可逐实例展开并逐一返回同源 BFF 入口与 hh-server 后端"

    def ac03_per_instance_image_check():
        obs = instances.synthetic_observation("before")
        bad_digest = "sha256:" + "b" * 64
        obs["workloads"][0]["instances"][2]["image"]["digest"] = bad_digest
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        workload = projection["workloads"][0]
        statuses = [i["image"]["status"] for i in workload["instances"]]
        expect(statuses.count("match") == 2 and statuses.count("drift") == 1,
               f"应逐实例判定 2 一致/1 漂移，实际 {statuses}")
        drifted = workload["instances"][2]["image"]
        expect(drifted["digest"] == bad_digest, "漂移实例保留完整实际摘要")
        expect(drifted["expectedDigest"] == instances.synthetic_expected_image()["digest"],
               "漂移实例保留期望摘要")
        expect(drifted["reason"] in ("SAME_TAG_DIFFERENT_DIGEST", "IMAGE_DIGEST_MISMATCH"),
               f"漂移原因未标明: {drifted['reason']}")
        expect(workload["imageStatus"]["status"] == "drift", "工作负载镜像汇总应为 drift")
        expect(workload["imageStatus"]["matched"] == 2
               and workload["imageStatus"]["drift"] == 1,
               "汇总应保留逐实例计数，不由数量推断")
        expect(projection["state"] == "ok" and projection["canReplaceSv05"] is True,
               "有明细且未过期时仍可支撑 SV05，同时保留漂移")
        return "逐实例核对出 2 个匹配、1 个漂移，保留完整摘要与逐实例计数，未按数量合并"

    def ac03_module_dedup():
        obs = instances.synthetic_observation("before")
        obs["workloads"][0]["modules"] = list(EXPECTED_MODULES) + ["iam", "unknown-module"]
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        workload = projection["workloads"][0]
        module_ids = [m["id"] for m in workload["modules"]]
        expect(len(module_ids) == 8 and len(set(module_ids)) == 8,
               "重复模块必须去重且最多展示现行八个模块")
        expect("unknown-module" not in module_ids, "未知模块不得进入展示模块清单")
        expect(any(g["code"] == "UNKNOWN_MODULE" for g in projection["gaps"]),
               "未知模块应记录缺口")
        expect(len(projection["workloads"]) == 1,
               "模块不得生成额外工作负载或服务")
        return "重复模块去重为八个、未知模块只记缺口，未产生额外后端服务"

    add(groups, "AC03", "sv05-one-backend-eight-modules", errors, ac03_one_backend_eight_modules)
    add(groups, "AC03", "sv05-expand-instances-and-entry", errors, ac03_expand_instances_and_entry)
    add(groups, "AC03", "sv05-per-instance-image-check", errors, ac03_per_instance_image_check)
    add(groups, "AC03", "sv05-module-dedup", errors, ac03_module_dedup)

    # ---------- AC04：SV06 只给就绪数 + 同名重建 ----------
    def ac04_same_name_rebuild_unmerged():
        before = instances.synthetic_observation("before")
        after = instances.synthetic_observation("after")
        rebuilt = instances.project_rebuild(
            before, after, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        cmp_result = rebuilt["comparison"]
        expect(cmp_result["status"] == "compared", "完整前后观测应完成 rebuild 比较")
        expect(len(cmp_result["sameNameRebuilt"]) == 2, "应有 2 对同名重建")
        for pair in cmp_result["sameNameRebuilt"]:
            expect(pair["merged"] is False, "同名重建不得合并")
            expect(pair["beforeInstanceId"] != pair["afterInstanceId"], "前后稳定标识必须不同")
        all_ids = [i["instanceId"] for i in rebuilt["before"]["workloads"][0]["instances"]] + [
            i["instanceId"] for i in rebuilt["after"]["workloads"][0]["instances"]]
        expect(len(all_ids) == len(set(all_ids)) == 6, "重建前后 6 个实例身份应全部独立")
        expect(rebuilt["boundaries"]["claimsLiveUiVerified"] is False,
               "本地契约不得宣称现场 UI 已验证")
        return "同名重建 2 对仅记录前后稳定标识关联，从不按名称合并"

    def ac04_count_only_cannot_replace_sv05():
        before = instances.synthetic_observation("before")
        count_after = instances.count_only_observation(ready=3, desired=3)
        rebuilt = instances.project_rebuild(
            before, count_after, expected_image=instances.synthetic_expected_image(),
            now=DEFAULT_NOW)
        after = rebuilt["after"]
        expect(after["state"] == "detail_gap", "只给就绪数的重建后观测应为明细缺口")
        expect(after["workloads"][0]["counts"]["ready"] == 3, "数量必须仍可读")
        expect(after["workloads"][0]["instances"] == [], "不得生成虚构实例")
        expect(after["canReplaceSv05"] is False, "缺明细结果不能替代 SV05")
        cmp_result = rebuilt["comparison"]
        expect(cmp_result["comparable"] is False, "明细不完整时不可声称完成同名比较")
        expect(cmp_result["sameNameRebuilt"] == [], "缺明细时不得编造同名重建配对")
        expect(cmp_result["countOnlyCanReplaceSv05"] is False,
               "比较结果必须明确缺明细不能替代 SV05")
        expect(rebuilt["before"]["detailStatus"] == "complete",
               "重建前完整证据应保持完整（缺明细不反向污染）")
        return "重建后仅有 3 副本数量时保留可读计数与缺口，不虚构 ID、不替代 SV05"

    def ac04_same_name_within_observation_not_merged():
        obs = instances.synthetic_observation("before")
        work = obs["workloads"][0]
        work["instances"][1]["podName"] = work["instances"][0]["podName"]
        work["instances"][1]["podUid"] = "uid-hh-server-distinct-same-name"
        projection = instances.project_instances(
            obs, expected_image=instances.synthetic_expected_image(), now=DEFAULT_NOW)
        instances_out = projection["workloads"][0]["instances"]
        expect(len(instances_out) == 3, "同名不同 UID 仍应保留两个实例")
        names = [i["displayName"] for i in instances_out]
        expect(names.count(work["instances"][0]["podName"]) == 2,
               "同名实例展示名允许重复")
        ids = [i["instanceId"] for i in instances_out]
        expect(len(set(ids)) == 3, "相同展示名不同 UID 不得合并")
        return "同一观测内同名不同 UID 的两个实例并存，身份未合并"

    add(groups, "AC04", "sv06-same-name-rebuild-unmerged", errors, ac04_same_name_rebuild_unmerged)
    add(groups, "AC04", "sv06-count-only-cannot-replace-sv05", errors,
        ac04_count_only_cannot_replace_sv05)
    add(groups, "AC04", "sv06-same-name-within-observation", errors,
        ac04_same_name_within_observation_not_merged)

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
