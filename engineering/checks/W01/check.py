#!/usr/bin/env python3
"""W01 核对来源清单检查器：本地契约夹具覆盖 AC01–AC04（不宣称现场 UI 已验证）。"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK = "W01"
REQUIRED = ("AC01", "AC02", "AC03", "AC04")
SNAPSHOT_NOW = "2027-01-02T00:00:00Z"
REPLAY_NOW = "2027-01-02T00:00:00Z"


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
        from engineering.studio.sources import catalog
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "task": TASK, "ok": False, "groups": groups,
            "total_passed": 0, "total_cases": 0,
            "errors": [f"import catalog failed: {type(exc).__name__}: {exc}"],
        }, ensure_ascii=False))
        return 1

    def expect(cond, message):
        if not cond:
            raise AssertionError(message)

    # ---------- AC01：来源清单、字段归属、脱敏与可重复合成包 ----------
    def ac01_metadata():
        entries = catalog.source_catalog_entries()
        expect([e["source_id"] for e in entries] == list(catalog.SOURCE_ORDER),
               "来源顺序必须为 workspace_lock/k08_diff/k09_verify/batch_receipts")
        need = ("format_version", "supported_majors", "stable_keys", "freshness",
                "redaction", "missing_fallback", "producer")
        for entry in entries:
            for key in need:
                expect(entry.get(key), f"{entry.get('source_id')} 缺少 {key}")
            expect(entry["stable_keys"], "稳定键不能为空")
            expect(entry["freshness"].get("rule"), "必须声明时效规则")
            expect(entry["redaction"].get("rawValuesExported") is False, "不得导出原始敏感值")
            expect(entry["missing_fallback"].get("message"), "必须声明缺失降级说明")
            producer = ROOT / entry["producer"]
            expect(producer.is_file(), f"来源实现路径不存在: {entry['producer']}")
            upstream = entry.get("upstream_path")
            if upstream:
                expect((ROOT / upstream).is_file(), f"上游样本不存在: {upstream}")
        return "4 个来源均声明版本、稳定键、时效、脱敏规则、缺失降级与真实来源路径"

    def ac01_ownership():
        rows = catalog.field_ownership_table()
        sources = {row["sourceId"] for row in rows}
        expect(sources == set(catalog.SOURCE_ORDER), "字段归属表必须覆盖四个来源")
        required_keys = ("sourceId", "field", "owner", "formatVersion", "stableKey",
                         "digestPurpose", "freshness", "redaction", "missingBehavior")
        for row in rows:
            for key in required_keys:
                expect(key in row, f"字段归属缺列 {key}: {row}")
            expect(row["owner"], "字段必须有归属")
            expect(row["redaction"], "字段必须有脱敏规则")
            expect(row["missingBehavior"], "字段必须有缺失降级")
        fields = {(r["sourceId"], r["field"]): r for r in rows}
        expect(fields[("workspace_lock", "workspaceId")]["stableKey"] is True, "workspaceId 应为稳定键")
        expect(fields[("k08_diff", "digest")]["digestPurpose"] == "difference", "K08 digest 用途必须是差异")
        expect(fields[("k09_verify", "digest")]["digestPurpose"] == "execution-plan",
               "K09 digest 用途必须是执行计划")
        expect(fields[("batch_receipts", "receipts.digest")]["digestPurpose"] == "artifact",
               "批次 digest 用途必须是制品")
        expect(fields[("batch_receipts", "receipts.config_digest")]["digestPurpose"] == "config",
               "批次 config_digest 用途必须是配置")
        return f"字段归属表 {len(rows)} 行，摘要用途按来源逐项区分"

    def ac01_repeatable():
        pkg1 = catalog.synthetic_package()
        pkg2 = catalog.synthetic_package()
        expect(catalog.canonical(pkg1) == catalog.canonical(pkg2), "合成资料包每次读取必须一致")
        b1 = catalog.build_synthetic_bundle()
        b2 = catalog.build_synthetic_bundle()
        expect(catalog.canonical(b1) == catalog.canonical(b2), "合成资料包解析结果必须可重复")
        expect(b1["bundleDigest"] == b2["bundleDigest"], "资料包摘要必须稳定")
        for key in ("catalog", "fieldOwnership", "correlation", "redactionReceipt",
                    "sources", "versionDiff", "boundaries"):
            expect(key in b1, f"资料包缺少 {key}")
        expect(b1["boundaries"]["testedBoundary"] == "local-contract-fixture",
               "边界必须标注本地契约夹具")
        expect(b1["boundaries"]["claimsLiveUiVerified"] is False,
               "本地夹具不得宣称现场 UI 已验证")
        expect(b1["boundaries"]["pendingJointChecks"], "必须列出待联调项")
        return "两次读取资料包与 bundleDigest 完全一致，边界标注为本地契约夹具"

    def ac01_real_samples():
        lock_path = ROOT / "engineering/fixtures/manifests/workspace.lock.json"
        receipt_path = ROOT / "engineering/k8s/receipts/deployment-receipts-sample.json"
        lock_doc = json.loads(lock_path.read_text("utf-8"))
        receipt_doc = json.loads(receipt_path.read_text("utf-8"))
        loaded_lock = catalog.load_source("workspace_lock", lock_doc, now=SNAPSHOT_NOW)
        loaded_receipts = catalog.load_source("batch_receipts", receipt_doc, now=SNAPSHOT_NOW)
        expect(loaded_lock["state"] == "ok", "真实工作区锁样本应可读取")
        expect(loaded_lock["records"]["workspaceId"] == lock_doc["workspaceId"], "workspaceId 应保留")
        expect(loaded_lock["trusted"] is False, "无宿主授权时不得信任自声明")
        expect(loaded_receipts["state"] == "ok", "真实批次样本应可读取")
        expect(len(loaded_receipts["records"]) == 2, "批次样本应有 2 条回执")
        first = loaded_receipts["records"][0]
        expect(first["traffic_measured"] is True and abs(first["traffic_ratio"] - 0.7) < 1e-9,
               "批次流量实测值必须保留")
        expect("source_trusted" not in first and "sanitized" not in first,
               "输入自声明不得进入归一化记录")
        expect(loaded_receipts["trusted"] is False, "自声明 source_trusted 不得作为信任依据")
        freshness = loaded_receipts["freshness"]
        expect(freshness["state"] == "expired_history", "过期样本应转为历史但保持可读")
        expect(freshness["readable"] is True and freshness["realtime"] is False,
               "过期历史可读且不自动变为实时")
        return "仓库真实工作区锁与批次样本读取成功；自声明被忽略，过期保持历史可读"

    def ac01_redaction_fallback():
        doc = json.loads((ROOT / "engineering/fixtures/manifests/workspace.lock.json").read_text("utf-8"))
        doc["token"] = "W01_SYNTHETIC_SECRET_TOKEN"
        doc["nested"] = {"password": "W01_SYNTHETIC_PASSWORD",
                         "url": "https://user:W01_SYNTHETIC_PASS@example.invalid/x"}
        doc["source_trusted"] = True
        doc["sanitized"] = True
        loaded = catalog.load_source("workspace_lock", doc, now=SNAPSHOT_NOW, host_trusted=False)
        text = json.dumps(loaded, ensure_ascii=False)
        expect("W01_SYNTHETIC_SECRET_TOKEN" not in text, "敏感 token 值不得出现在输出")
        expect("W01_SYNTHETIC_PASSWORD" not in text and "W01_SYNTHETIC_PASS" not in text,
               "密码与凭据 URL 值不得出现在输出")
        receipt = loaded["redaction"]
        expect(receipt["rawValuesExported"] is False, "脱敏回执不得导出原始值")
        expect(receipt["removedFields"], "应记录被移除的敏感字段路径")
        reasons = {item["reason"] for item in receipt["removedFields"]}
        expect("self-claim-ignored" in reasons, "自声明 source_trusted/sanitized 必须记为忽略")
        expect(loaded["trusted"] is False, "自声明不得提升信任级别")
        expect(all(set(item) == {"path", "reason"} for item in receipt["removedFields"]),
               "移除记录只能有路径与原因，不得含原值")
        missing = catalog.load_source("k09_verify", None, now=SNAPSHOT_NOW)
        expect(missing["state"] == "missing", "缺失 K09 必须显式为 missing")
        expect(missing["fallback"]["message"], "缺失时必须给出降级说明")
        expect(missing["records"] is None, "缺失时不得填充默认记录")
        return "敏感字段/值被移除且回执只留路径原因；缺失来源显式降级"

    add(groups, "AC01", "source-metadata", None, errors, ac01_metadata)
    add(groups, "AC01", "field-ownership-table", None, errors, ac01_ownership)
    add(groups, "AC01", "repeatable-synthetic-package", None, errors, ac01_repeatable)
    add(groups, "AC01", "real-upstream-samples", None, errors, ac01_real_samples)
    add(groups, "AC01", "redaction-and-missing-fallback", None, errors, ac01_redaction_fallback)

    # ---------- AC02：同名空间不同 UID 不连边，差异摘要不能当执行摘要 ----------
    def ac02_same_name_diff_uid():
        pkg = catalog.synthetic_package()
        counter = pkg["counterexample"]
        expect(counter["envAlias"] == "test" and counter["namespace"] == "hh-test",
               "反例必须与主样本环境别名/命名空间同名")
        expect(counter["clusterUid"] == "cluster-uid-other", "反例必须使用不同集群 UID")
        primary = catalog.build_synthetic_bundle()
        ctx = primary["context"]
        expect(ctx["cluster_uid"] == "cluster-uid-dev" and ctx["namespace"] == "hh-test",
               "主样本上下文应为获准目标")
        other = catalog.load_source(
            "k08_diff", counter["k08_diff"], host_trusted=True,
            binding=counter["binding"], now=catalog.DEFAULT_NOW)
        expect(other["state"] == "ok", "同名反例应可独立读取")
        left = primary["sources"]["k08_diff"]["binding"]
        right = other["binding"]
        joined = catalog.join_target(left, right)
        expect(joined["linked"] is False, "同名空间不同 UID 不得连边")
        expect(joined["reason"] == "SAME_NAME_DIFFERENT_TARGET_UID",
               f"拒绝原因应为 SAME_NAME_DIFFERENT_TARGET_UID，实际 {joined['reason']}")
        expect(joined["detail"]["sameNamespace"] is True and joined["detail"]["sameEnvAlias"] is True,
               "拒绝证据应记录同名但 UID 不同")
        other_loaded = {"k08_diff": other}
        corr = catalog.correlate_sources(other_loaded, context=ctx)
        expect(corr["edges"] == [], "反例不得与获准上下文形成边")
        expect(corr["rejected"] and corr["rejected"][0]["reason"] == "SAME_NAME_DIFFERENT_TARGET_UID",
               "上下文关联应记录同名不同 UID 拒绝")
        expect("env_alias" not in corr["keyPolicy"]["joinKeys"],
               "环境别名不得作为关联键")
        return "同名 envAlias=test / namespace=hh-test 但 cluster UID 不同，未连边并保留拒绝证据"

    def ac02_diff_not_execution():
        bundle = catalog.build_synthetic_bundle()
        k08 = bundle["sources"]["k08_diff"]["records"]
        k09 = bundle["sources"]["k09_verify"]["records"]
        expect(k08["digest"]["purpose"] == "difference", "K08 digest 必须是 difference")
        expect(k09["digest"]["purpose"] == "execution-plan", "K09 digest 必须是 execution-plan")
        same_value_k08 = copy.deepcopy(k08)
        same_value_k09 = copy.deepcopy(k09)
        same_value_k08["digest"]["value"] = "sha256:" + "1" * 64
        same_value_k09["digest"]["value"] = "sha256:" + "1" * 64
        cmp_same_text = catalog.compare_digests(same_value_k08["digest"], same_value_k09["digest"])
        expect(cmp_same_text["comparable"] is False, "即使字符串相同，不同用途也不得比较")
        expect(cmp_same_text["equal"] is None, "不可比较时不得给出相等结论")
        expect(cmp_same_text["reason"] == "DIGEST_PURPOSE_MISMATCH",
               f"应因用途不同拒绝，实际 {cmp_same_text['reason']}")
        plan_link = catalog.compare_plan_digests(same_value_k08, same_value_k09)
        expect(plan_link["linked"] is False and plan_link["asExecutionDigest"] is False,
               "差异摘要不得当作执行摘要")
        expect(plan_link["reason"] == "DIFFERENT_DIGEST_PURPOSE",
               f"计划关联拒绝原因错误: {plan_link['reason']}")
        relation = next(e for e in bundle["correlation"]["edges"] if e["from"] == "k08_diff"
                        and e["to"] == "k09_verify")
        expect(relation["planDigestRelation"]["linked"] is False,
               "目标上下文已连边时，差异摘要与执行摘要仍不得直接等同")
        expect(relation["planDigestRelation"]["reason"] == "DIFFERENT_DIGEST_PURPOSE",
               "目标关联边必须单列摘要用途不匹配")
        return "同字符串跨用途仍判不可比较；差异摘要与执行摘要未建立等同关系"

    def ac02_trusted_binding_only():
        pkg = catalog.synthetic_package()
        with_bindings = catalog.build_catalog_bundle(
            pkg["sources"], context=catalog.default_context(),
            bindings=catalog.default_bindings(), now=catalog.DEFAULT_NOW,
            host_trusted=True, collected_at=pkg["capturedAt"], expires_at=pkg["expiresAt"])
        expect(with_bindings["correlation"]["summary"]["linked"] >= 3,
               "获准绑定样本应形成可串联证据链")
        without = catalog.build_catalog_bundle(
            pkg["sources"], context=catalog.default_context(),
            bindings={}, now=catalog.DEFAULT_NOW, host_trusted=False,
            collected_at=pkg["capturedAt"], expires_at=pkg["expiresAt"])
        expect(without["correlation"]["edges"] == [], "无宿主绑定不得建立跨源边")
        expect(without["correlation"]["summary"]["linked"] == 0,
               "独立报告不得声称完成跨源追踪")
        expect(set(without["correlation"]["isolated"]) == set(catalog.SOURCE_ORDER),
               "无绑定时所有来源应隔离")
        for edge in with_bindings["correlation"]["edges"]:
            expect(edge["status"] == "linked", "获准绑定边应连通")
            expect("cluster_uid" in edge["keysMatched"] and "namespace" in edge["keysMatched"],
                   "连通边必须核对目标 UID 与命名空间")
        missing_join = catalog.join_target(None, {"cluster_uid": "x", "namespace": "y"})
        expect(missing_join["reason"] == "MISSING_TRUSTED_TARGET_BINDING",
               "缺少可信目标绑定时必须拒绝连边")
        return "获准绑定形成证据链；无绑定全部隔离，不以独立报告冒充跨源追踪"

    add(groups, "AC02", "same-name-space-different-uid-unlinked", None, errors, ac02_same_name_diff_uid)
    add(groups, "AC02", "difference-digest-not-execution-digest", None, errors, ac02_diff_not_execution)
    add(groups, "AC02", "trusted-target-binding-only", None, errors, ac02_trusted_binding_only)

    # ---------- AC03：SV01 离线快照、空状态、未知主版本与访问记录 ----------
    def ac03_snapshot_offline():
        session = catalog.SnapshotReplaySession(
            context=catalog.default_context(), now=REPLAY_NOW, service_running=False)
        snapshot = catalog.synthetic_snapshot()
        res = session.open(snapshot)
        expect(res["state"] == "ok", f"获准快照应可打开: {res.get('errorCode')}")
        expect(res["historyReadable"] is True, "关闭业务服务时历史仍可读")
        expect(res["serviceRunning"] is False, "必须保持业务服务关闭状态")
        expect(res["bundle"] is not None, "获准快照应给出只读资料包")
        expect(res["capturedAt"] == snapshot["capturedAt"], "离线回放必须固定显示采集时刻")
        freshness = res["freshness"]
        expect(freshness["state"] == "expired_history", "过期快照转历史")
        expect(freshness["readable"] is True and freshness["realtime"] is False,
               "历史可读且不自动变为实时")
        expect(res["accessLogEntry"]["action"] == "open_approved_snapshot", "访问动作应为打开获准快照")
        return "关闭服务后打开获准快照成功，固定采集时刻，过期历史可读且非实时"

    def ac03_empty_vs_format_error():
        session = catalog.SnapshotReplaySession(
            context=catalog.default_context(), now=REPLAY_NOW, service_running=False)
        empty = session.open(None)
        expect(empty["state"] == "empty", "无快照应返回空状态")
        expect(empty["emptyState"] is True and empty["formatError"] is False,
               "空态不得判为格式错误")
        expect(empty["message"] and "报告" in empty["message"], "空态应提示获取报告")
        expect(empty["historyReadable"] is False and empty["bundle"] is None,
               "空工作区不得伪造历史或资料包")
        bad = session.open({"schemaVersion": "1.0", "kind": "ApprovedSnapshot", "sources": "bad"})
        expect(bad["state"] == "invalid_format", "格式错误应显式返回 invalid_format")
        expect(bad["emptyState"] is False and bad["formatError"] is True,
               "格式错误不得与空态混淆")
        expect(bad["errorCode"] == "INVALID_FORMAT", "格式错误码应为 INVALID_FORMAT")
        expect(empty["state"] != bad["state"], "空态与格式错误必须可区分")
        malformed_doc = session.open({"schemaVersion": "1.0", "workspaceId": "hh-x"})
        expect(malformed_doc["state"] == "invalid_format",
               "缺少必要字段的快照不得被当作空态或成功")
        return "空工作区返回 empty 并提示获取报告；格式错误返回 invalid_format，两者可区分"

    def ac03_unknown_major_and_log():
        session = catalog.SnapshotReplaySession(
            context=catalog.default_context(), now=REPLAY_NOW, service_running=False)
        snapshot = catalog.synthetic_snapshot()
        r1 = session.open(snapshot)
        r2 = session.open(None)
        unknown_snapshot = copy.deepcopy(snapshot)
        unknown_snapshot["schemaVersion"] = "2.0"
        r3 = session.open(unknown_snapshot)
        unknown_doc = copy.deepcopy(snapshot)
        unknown_doc["schemaVersion"] = "1.0"
        unknown_doc["sources"]["workspace_lock"]["schemaVersion"] = "2.0"
        r4 = session.open(unknown_doc)
        for res in (r3, r4):
            expect(res["state"] == "unsupported_version", "未知主版本必须显式拒绝")
            expect(res["errorCode"] == "UNKNOWN_MAJOR_VERSION",
                   f"未知主版本错误码错误: {res.get('errorCode')}")
            expect(res["formatError"] is True and res["emptyState"] is False,
                   "未知主版本属于格式错误且非空态")
            expect(res["bundle"] is None, "未知主版本不得产出视图资料包")
            expect(res["message"] and "主版本" in res["message"], "应给出未知主版本说明")
        log = session.access_log
        expect(len(log) == 4, "四次打开应保存四条访问记录")
        expect([e["seq"] for e in log] == [1, 2, 3, 4], "访问序号必须有序")
        expect([e["action"] for e in log] == [
            "open_approved_snapshot", "open_empty_workspace",
            "open_unsupported_version", "open_unsupported_version"], "访问动作顺序不符")
        expect(log[0]["state"] == "ok" and log[1]["state"] == "empty",
               "访问记录应保存每次打开状态")
        expect(log[0]["serviceRunning"] is False, "访问记录应保存服务关闭事实")
        expect(all(e["boundary"] == "local-contract-fixture" for e in log),
               "访问记录边界必须为本地契约夹具")
        expect(r1["testedScope"]["claimsLiveUiVerified"] is False,
               "不得把契约验证记为现场 UI 已验证")
        log.append({"tamper": True})
        expect(len(session.access_log) == 4, "返回的访问日志副本不得改写会话记录")
        return "依次打开获准快照、空工作区与未知主版本报告，状态/错误码/访问记录完整"

    add(groups, "AC03", "sv01-approved-snapshot-offline", None, errors, ac03_snapshot_offline)
    add(groups, "AC03", "sv01-empty-vs-format-error", None, errors, ac03_empty_vs_format_error)
    add(groups, "AC03", "sv01-unknown-major-report", None, errors, ac03_unknown_major_and_log)

    # ---------- AC04：SV07 制品漂移定位、计划摘要用途不同与逐字段差异 ----------
    def ac04_same_tag_diff_digest():
        target, build, runtime = catalog.synthetic_version_inputs()
        diff = catalog.compare_version_drift(target, build, runtime)
        drift = diff["artifactDrift"]
        expect(drift["locatable"] is True, "制品漂移必须可定位")
        expect(drift["sameTagDifferentDigest"] is True, "必须识别同标签不同摘要")
        expect(drift["path"] == "image.digest" and drift["tag"] == target["image"]["tag"],
               "漂移定位路径必须是相同镜像标签的 image.digest")
        expect(target["image"]["tag"] == runtime["image"]["tag"], "夹具镜像标签必须相同")
        expect(target["image"]["digest"] != runtime["image"]["digest"], "夹具摘要必须不同")
        image_digest = next(f for f in diff["fields"] if f["field"] == "image.digest")
        expect(image_digest["status"] == "drift", "image.digest 应为 drift")
        expect(image_digest["reason"] == "SAME_IMAGE_TAG_DIFFERENT_DIGEST",
               f"漂移原因错误: {image_digest['reason']}")
        tag_field = next(f for f in diff["fields"] if f["field"] == "image.tag")
        expect(tag_field["status"] == "consistent", "相同镜像标签应判一致")
        return "相同镜像标签不同摘要判为漂移，定位到 image.digest 并保留完整摘要"

    def ac04_plan_digest_types():
        target, build, runtime = catalog.synthetic_version_inputs()
        diff = catalog.compare_version_drift(target, build, runtime)
        plans = diff["planDigests"]
        expect(plans["comparable"] is False, "不同用途计划摘要不可直接比较")
        expect(plans["reason"] == "DIGEST_PURPOSE_MISMATCH",
               f"计划摘要比较原因错误: {plans['reason']}")
        purposes = {item["purpose"] for item in plans["types"]}
        expect(purposes == {"difference", "execution-plan"}, "必须保存两种摘要用途")
        plan_field = next(f for f in diff["fields"] if f["field"] == "planDigest")
        expect(plan_field["status"] == "incomparable", "planDigest 字段应为 incomparable")
        expect(plan_field["reason"] == "DIGEST_PURPOSE_MISMATCH",
               "planDigest 不可比较原因应保留")
        same_text = catalog.compare_version_drift(
            copy.deepcopy(target), copy.deepcopy(build), copy.deepcopy(runtime))
        build_ref = copy.deepcopy(build)
        build_ref["plan"]["digest"] = target["plan"]["digest"]
        same_text = catalog.compare_version_drift(target, build_ref, runtime)
        plan_same = next(f for f in same_text["fields"] if f["field"] == "planDigest")
        expect(plan_same["status"] == "incomparable",
               "不同用途即使摘要字符串相同也不得判为一致")
        same_purpose = dict(build["plan"], purpose=target["plan"]["purpose"])
        algo_right = dict(same_purpose, algorithm="sha512")
        cmp_algo = catalog.compare_digests(target["plan"], algo_right)
        expect(cmp_algo["reason"] == "DIGEST_ALGORITHM_MISMATCH", "算法不同不可比较")
        canon_right = dict(same_purpose, canonicalVersion="2.0")
        cmp_canon = catalog.compare_digests(target["plan"], canon_right)
        expect(cmp_canon["reason"] == "DIGEST_CANONICAL_VERSION_MISMATCH",
               "规范版本不同不可比较")
        diff_ref = diff["diffDigestRef"]
        expect(diff_ref["purpose"] == "difference-summary", "差异摘要用途应单独标明")
        cmp_summary_exec = catalog.compare_digests(diff_ref, build["plan"])
        expect(cmp_summary_exec["comparable"] is False
               and cmp_summary_exec["reason"] == "DIGEST_PURPOSE_MISMATCH",
               "差异摘要也不得当作执行计划摘要")
        return "差异/执行计划摘要用途不同保持不可比较，算法与规范版本差异同样拒绝"

    def ac04_field_diff_saved():
        target, build, runtime = catalog.synthetic_version_inputs()
        diff = catalog.compare_version_drift(target, build, runtime)
        expect(diff["columns"] == ["target_declaration", "build_artifact", "runtime_observation"],
               "差异必须保留三列来源")
        statuses = {f["status"] for f in diff["fields"]}
        expect({"consistent", "drift", "missing", "incomparable"} <= statuses,
               f"逐字段差异应覆盖四类状态，实际 {statuses}")
        field_names = {f["field"] for f in diff["fields"]}
        expect({"version", "image.tag", "image.digest", "config.digest",
                "migration.digest", "planDigest"} <= field_names,
               f"逐字段差异缺字段: {field_names}")
        for item in diff["fieldDiffs"]:
            for key in ("field", "leftColumn", "rightColumn", "leftValue", "rightValue",
                        "status", "reason"):
                expect(key in item, f"逐字段差异缺 {key}")
            expect(item["status"] in ("drift", "missing", "incomparable"), "仅记录非一致差异")
        drift_items = [i for i in diff["fieldDiffs"] if i["field"] == "image.digest"]
        expect(drift_items, "必须保存制品摘要逐字段差异")
        expect(any(i["leftValue"] == target["image"]["digest"]
                   and i["rightValue"] == runtime["image"]["digest"] for i in drift_items),
               "逐字段差异必须保留完整摘要值")
        expect(all(len(str(v)) <= 80 for v in (target["image"]["digest"],
                                                runtime["image"]["digest"])),
               "夹具摘要长度正常")
        summary = diff["summary"]
        expect(summary["drift"] >= 2 and summary["missing"] >= 1
               and summary["incomparable"] >= 1 and summary["consistent"] >= 1,
               f"差异汇总计数异常: {summary}")
        bundle = catalog.build_synthetic_bundle()
        expect(bundle["versionDiff"]["diffDigest"] == diff["diffDigest"],
               "资料包应保存同一份逐字段差异与稳定差异摘要")
        return "逐字段差异保存三列值、四类状态与完整摘要，差异摘要可稳定复核"

    add(groups, "AC04", "sv07-same-tag-different-digest", None, errors, ac04_same_tag_diff_digest)
    add(groups, "AC04", "sv07-plan-digest-types", None, errors, ac04_plan_digest_types)
    add(groups, "AC04", "sv07-field-diff-saved", None, errors, ac04_field_diff_saved)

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
