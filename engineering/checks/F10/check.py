#!/usr/bin/env python3
"""F10 验收最小框架与客户工作区本地复核入口。

覆盖：六单元最小制品与独立入口真实构建、单单元修改隔离、缺少已发布依赖显式失败、
空目录按同一锁重建、篡改摘要/移除能力/缺迁移记录拒绝装配、V3-G01 未声明清单与锁漂移零覆盖。
所有负例在临时副本上执行，断言拒绝后目录字节完全不变。
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from engineering.acceptance.foundation import rebuild as rb  # noqa: E402

REQUIRED = ("AC01", "AC02", "AC03", "AC04", "V3-G01")
# 每个单元用于“内部修改隔离”模拟的真实源文件（必须位于该单元登记路径内）
MUTATION_TARGETS = {
    "contracts": "contracts/src/main/java/hh/contracts/Probe.java",
    "framework": "foundation/java/core/src/main/java/hh/core/Budgets.java",
    "governance": "engineering/local_ready.py",
    "release": "build/images/Dockerfile.server",
    "server": "platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java",
    "ui": "applications/sandbox-web/src/pages/Home.tsx",
}
FRAMEWORK_SNAPSHOT_FILES = (
    rb.PACKAGE_PATH,
    "foundation/web/core/schema/runtime-config.schema.json",
    "engineering/templates/app/app-contract.json.tmpl",
    "engineering/templates/app/src_index.ts.tmpl",
    "engineering/templates/app/empty.test.ts.tmpl",
)

groups: dict[str, dict[str, dict]] = {name: {} for name in REQUIRED}
errors: list[str] = []


def record(group: str, case: str, ok: bool, detail=None) -> None:
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:300]}")


def check(group: str, case: str, fn) -> None:
    try:
        detail = fn()
        record(group, case, True, detail)
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # pragma: no cover - 诊断字段
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"[:300]})
    else:
        return


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def dist_snapshot() -> dict[str, str]:
    """build/distribution 目录的字节快照，用于验证拒绝路径零写入。"""
    folder = ROOT / "build/distribution"
    if not folder.is_dir():
        return {}
    return {p.relative_to(folder).as_posix(): rb.sha256_file(p)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def framework_snapshot() -> dict[str, str]:
    return {str(rel): rb.sha256_file(ROOT / rel) for rel in FRAMEWORK_SNAPSHOT_FILES if (ROOT / rel).is_file()}


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="f10-check-"))
    try:
        # ---------- 基线：框架包版本锁与源码一致性 ----------
        baseline = rb.build_package(ROOT)
        lock_path = ROOT / rb.PACKAGE_PATH
        lock_text = lock_path.read_text("utf-8") if lock_path.is_file() else ""
        dist_before = dist_snapshot()
        framework_before = framework_snapshot()
        receipt = rb.migration_receipt()

        # ---------- 真实执行六个构建入口 ----------
        receipts: dict[str, dict] = {}
        receipt_errors: dict[str, str] = {}
        for key in rb.UNIT_ORDER:
            try:
                receipts[key] = rb.run_entry(ROOT, key)
            except Exception as exc:  # noqa: BLE001
                receipt_errors[key] = f"{type(exc).__name__}: {exc}"[:300]

        def entry_ok(key: str) -> dict:
            expect(key not in receipt_errors, f"入口执行异常: {receipt_errors.get(key)}")
            item = receipts[key]
            expect(item.get("exitCode") == 0, f"{key} 入口退出码={item.get('exitCode')} tail={item.get('tail')}")
            expect(item.get("artifacts"), f"{key} 未产出最小制品")
            return item

        check("AC01", "entry_contracts_packages_jar", lambda: {k: entry_ok("contracts")[k] for k in ("command", "exitCode", "artifacts")})
        check("AC01", "entry_framework_packages_artifacts", lambda: {k: entry_ok("framework")[k] for k in ("command", "exitCode", "artifacts")})
        check("AC01", "entry_server_packages_jar", lambda: {k: entry_ok("server")[k] for k in ("command", "exitCode", "artifacts")})
        check("AC01", "entry_ui_builds_static_artifacts", lambda: {k: entry_ok("ui")[k] for k in ("command", "exitCode", "artifacts")})
        check("AC01", "entry_governance_tools_executable", lambda: {k: entry_ok("governance")[k] for k in ("command", "exitCode", "artifacts")})

        def release_sample():
            expect("release" not in receipt_errors, f"release 回执异常: {receipt_errors.get('release')}")
            item = receipts["release"]
            expect(item.get("entryAvailable") is False and item.get("mode") == "minimal-contract-sample", "release 应为最小契约样例模式")
            sample = item.get("sample") or {}
            expect(sample.get("products") == ["hh-release-lib", "release-web"], f"样例产物不符: {sample}")
            expect(item.get("artifacts") and item["artifacts"][0]["digest"].startswith("sha256:"), "样例制品缺少摘要")
            return {"entry": item["entry"], "products": sample["products"], "digest": item["artifacts"][0]["digest"][:24]}
        check("AC01", "entry_release_minimal_contract_sample", release_sample)

        def single_unit_isolated():
            baseline_digests = {u["key"]: u["artifactDigest"] for u in baseline["units"]}
            baseline_versions = {u["key"]: u["version"] for u in baseline["units"]}
            detail = {}
            for key, rel in MUTATION_TARGETS.items():
                target = ROOT / rel
                expect(target.is_file(), f"变异目标不存在: {rel}")
                mutated = rb.build_package(ROOT, overlay={rel: target.read_bytes() + b"\n/* f10-single-unit-change */\n"},
                                           overlay_unit=key)
                digests = {u["key"]: u["artifactDigest"] for u in mutated["units"]}
                versions = {u["key"]: u["version"] for u in mutated["units"]}
                changed = sorted(k for k in digests if digests[k] != baseline_digests[k])
                expect(changed == [key], f"{key} 修改后受影响单元={changed}，应只有自身")
                expect(versions == baseline_versions, f"{key} 修改不应改变版本号")
                expect(mutated["frameworkDigest"] != baseline["frameworkDigest"], "框架摘要应随单单元变化")
                detail[key] = {"changed": changed, "othersUnchanged": 5, "versionsStable": True}
            return detail
        check("AC01", "single_unit_change_republishes_only_that_unit", single_unit_isolated)

        def missing_dependency():
            all_published = rb.published_products(baseline)
            blocked = rb.check_build_dependencies("server", set())
            expect(blocked and blocked[0]["code"] == "MISSING_PUBLISHED_DEPENDENCY", f"缺依赖未显式失败: {blocked}")
            expect(set(blocked[0]["missing"]) == {"hh-contracts", "hh-framework", "hh-release-lib"},
                   f"缺失依赖列表不符: {blocked[0]['missing']}")
            expect(rb.check_build_dependencies("server", all_published) == [], "已发布依赖齐备时应通过")
            return {"blocked": blocked[0], "publishedCount": len(all_published)}
        check("AC01", "missing_published_dependency_fails_explicitly", missing_dependency)

        def builds_keep_source_stable():
            after = rb.build_package(ROOT)
            expect(after == baseline, "真实构建后单元输入摘要发生变化，说明构建污染了源码或生成物未纳入排除")
            return {"frameworkDigest": baseline["frameworkDigest"]}
        check("AC01", "builds_keep_source_digests_stable", builds_keep_source_stable)

        # ---------- AC02：客户工作区按同一锁重复重建 ----------
        ws_a = work / "ws-a"
        res_a = rb.create_customer_workspace(ws_a, "sample-app")

        ws_b = work / "ws-b"
        ws_b.mkdir(parents=True, exist_ok=True)
        code_b_init, _ = rb.run_cli("init-app", "--root", str(ws_b), "--app-id", "sample-app", "--delivery", "ui")
        expect(code_b_init == 0, "B 工作区 init-app 失败")
        # 第二次在空工作区直接沿用 A 的锁文件重建
        shutil.copy2(ws_a / "workspace.lock.json", ws_b / "workspace.lock.json")
        lock_b_before = rb.sha256_file(ws_b / "workspace.lock.json")
        code_b_compose, out_b_compose = rb.run_cli("compose", "--root", str(ws_b))
        expect(code_b_compose == 0 and out_b_compose.get("ok") is True, f"B compose 失败: {out_b_compose}")
        code_b_check, out_b_check = rb.run_cli("check", "--root", str(ws_b))
        expect(code_b_check == 0 and out_b_check.get("ok") is True, f"B check 失败: {out_b_check}")
        files_b = rb.workspace_digest(ws_b)

        def second_rebuild():
            expect(rb.sha256_file(ws_b / "workspace.lock.json") == lock_b_before, "重建后锁文件被改写")
            expect(files_b == res_a["files"], "B 与 A 工作区字节内容不一致")
            return {"lockDigest": res_a["lockDigest"], "files": len(res_a["files"]), "reusedLock": True}
        check("AC02", "second_empty_workspace_rebuild_matches_same_lock", second_rebuild)

        def public_dependency_only():
            platform_text = (ws_a / "apps/sample-app/platform.yaml").read_text("utf-8")
            expect("foundation/web/core/schema/runtime-config.schema.json" in platform_text, "应用未引用 F05 公开运行配置 Schema")
            schema_framework = rb.sha256_file(ROOT / "foundation/web/core/schema/runtime-config.schema.json")
            schema_customer = rb.sha256_file(ws_a / "foundation/web/core/schema/runtime-config.schema.json")
            expect(schema_framework == schema_customer, "客户工作区运行配置 Schema 与框架公开包字节不一致")
            lock = json.loads((ws_a / "workspace.lock.json").read_text("utf-8"))
            expect(lock["template"] == {"id": "ant-design-pro", "version": "6.0.3", "digest": lock["template"]["digest"]},
                   f"模板版本记录不符: {lock['template']}")
            expect(lock["framework"]["name"] == "hh-framework" and lock["framework"]["version"] == "0.1.0", "框架版本记录不符")
            ws_text = (ws_a / "workspace.yaml").read_text("utf-8")
            inputs_block = ws_text.split("inputs:\n", 1)[1].split("\nallowedWritePaths:", 1)[0]
            inputs = [line.strip()[2:].strip() for line in inputs_block.splitlines() if line.strip().startswith("- ")]
            expect(inputs, "workspace.yaml 缺少显式输入")
            expect(all(rel.startswith("apps/") for rel in inputs), f"显式输入应全部位于客户应用目录: {inputs}")
            for rel in inputs:
                expect((ws_a / rel).is_file(), f"显式输入不在客户工作区内: {rel}")
            return {"schemaDigest": schema_framework, "template": lock["template"], "inputs": inputs}
        check("AC02", "app_depends_only_on_public_package_and_template", public_dependency_only)

        def framework_unchanged():
            after = framework_snapshot()
            expect(after == framework_before, "客户工作区重建改变了框架锁/模板/Schema 摘要")
            return {"files": sorted(framework_before)}
        check("AC02", "framework_files_unchanged_after_customer_build", framework_unchanged)

        # ---------- AC03：篡改摘要 / 移除能力 / 缺迁移记录 ----------
        def tampered_digest():
            doc = copy.deepcopy(baseline)
            doc["units"][0]["artifactDigest"] = "sha256:" + "0" * 64
            expected_digests = {u["unitId"]: u["artifactDigest"] for u in baseline["units"]}
            before = dist_snapshot()
            errors_list = rb.acceptance_gate(ROOT, doc, expected_digests=expected_digests, migration=receipt)
            expect(dist_snapshot() == before, "门禁拒绝不得写入 build/distribution")
            hits = [e for e in errors_list
                    if e.get("code") == "ARTIFACT_DIGEST_MISMATCH" and e.get("unit") == "platform-contracts"
                    and e.get("source") == "contracts/pom.xml"]
            expect(hits, f"未定位篡改来源到 contracts/pom.xml: {[e for e in errors_list if e.get('code') == 'ARTIFACT_DIGEST_MISMATCH'][:2]}")
            expect(any(e.get("code") == "FRAMEWORK_DIGEST_MISMATCH" for e in errors_list), "整体框架摘要未校验")
            return {"codes": sorted({e["code"] for e in errors_list}), "source": hits[0]["source"]}
        check("AC03", "tampered_package_digest_rejected_with_source", tampered_digest)

        def removed_capability():
            doc = copy.deepcopy(baseline)
            doc["units"] = [u for u in doc["units"] if u["key"] != "release"]
            errors_list = rb.assemble(doc, required_products=rb.declared_products(ROOT))
            hits = [e for e in errors_list if e.get("code") == "CAPABILITY_MISSING"]
            expect(hits, "移除 release 单元后未检出能力缺失")
            products = {e.get("product") for e in hits}
            expect({"hh-release-lib", "release-web"} <= products, f"缺失产物报告不全: {products}")
            consumer = [e for e in hits if e.get("product") == "hh-release-lib" and e.get("consumer") == "platform-server"]
            expect(consumer and consumer[0]["source"] == "platform/runtime/boot/pom.xml", f"未报告消费方来源: {hits}")
            return {"missing": sorted(products), "consumer": "platform-server", "source": consumer[0]["source"]}
        check("AC03", "removed_capability_rejected_with_consumer", removed_capability)

        def no_migration_receipt():
            expected_digests = {u["unitId"]: u["artifactDigest"] for u in baseline["units"]}
            blocked = rb.acceptance_gate(ROOT, baseline, expected_digests=expected_digests, migration=None)
            expect(any(e.get("code") == "MIGRATION_RECEIPT_MISSING" for e in blocked), f"缺迁移记录未拒绝: {blocked}")
            passed = rb.acceptance_gate(ROOT, baseline, expected_digests=expected_digests, migration=receipt)
            expect(passed == [], f"齐备时门禁不应失败: {passed}")
            return {"blockedCodes": [e["code"] for e in blocked]}
        check("AC03", "missing_migration_receipt_rejected", no_migration_receipt)

        def real_receipt():
            expect(receipt is not None, "缺少 H01 真实数据库迁移证据")
            expect(receipt["task"] == "H01" and len(receipt["revision"]) == 64 and receipt["runId"], f"迁移回执不完整: {receipt}")
            expect(receipt["passedCases"] >= 2, f"迁移用例不足: {receipt}")
            return receipt
        check("AC03", "real_database_migration_receipt_present", real_receipt)

        # ---------- AC04 / V3-G01：两次独立生成、非法清单与锁漂移零覆盖 ----------
        ws_c = work / "ws-c"
        res_c = rb.create_customer_workspace(ws_c, "sample-app")

        def two_generations():
            expect(res_a["lockDigest"] == res_b_compose_lock() == res_c["lockDigest"], "三次独立生成锁摘要不一致")
            for rel in ("generated/resource-manifest.json", "generated/source-index.json", "workspace.lock.json"):
                expect(res_a["files"][rel] == res_c["files"][rel] == files_b[rel], f"{rel} 独立生成不一致")
            expect(res_a["compose"]["routes"] >= 1 and res_a["compose"]["entries"] >= 1, "资源清单为空")
            return {"lockDigest": res_a["lockDigest"], "routes": res_a["compose"]["routes"],
                    "entries": res_a["compose"]["entries"], "dependencies": res_a["compose"]["dependencies"]}

        def res_b_compose_lock():
            return rb.sha256_file(ws_b / "workspace.lock.json")
        check("AC04", "two_independent_generations_match_resources_and_dependency_lock", two_generations)

        def evidence_index_complete():
            index = rb.evidence_index(ROOT)
            expect(len(index) == 9 and all(item.get("present") for item in index), "F01–F09 证据索引不完整")
            expect(all(len(item.get("revision", "")) == 64 and item.get("checks") for item in index), "索引缺少修订或检查摘要")
            return {"tasks": {item["task"]: item["revision"][:16] for item in index}}
        check("AC04", "evidence_index_f01_to_f09_complete", evidence_index_complete)

        def lock_matches_committed():
            expect(lock_text == rb.canonical_json(baseline), "build/distribution/foundation-package.json 与当前源码不一致，需重新生成")
            expect(rb.verify_package(ROOT) == [], "版本锁校验失败")
            expect(rb.acceptance_gate(ROOT, migration=receipt) == [], "装配门禁失败")
            return {"frameworkDigest": baseline["frameworkDigest"], "packageVersion": baseline["packageVersion"]}
        check("AC04", "lock_matches_committed_package", lock_matches_committed)

        # V3-G01：切换外层工作区（不同目录）→ 未声明清单 / 锁漂移 / 篡改框架锁，写入前拒绝
        def undeclared_manifest():
            bad = work / "ws-bad"
            shutil.copytree(ws_a, bad)
            shutil.copy2(bad / "apps/sample-app/hh-module.json", bad / "apps/sample-app/ghost-module.json")
            ws_text = (bad / "workspace.yaml").read_text("utf-8")
            needle = "  manifest: apps/sample-app/hh-module.json\ninputs:"
            expect(needle in ws_text, "workspace.yaml 结构不符预期")
            ws_text = ws_text.replace(needle, "  manifest: apps/sample-app/hh-module.json\n"
                                               "- moduleId: sample.ghost.app\n  manifest: apps/sample-app/ghost-module.json\ninputs:")
            (bad / "workspace.yaml").write_text(ws_text, encoding="utf-8")
            before = rb.workspace_digest(bad)
            code, out = rb.run_cli("compose", "--root", str(bad))
            expect(code != 0 and out.get("ok") is False, f"未声明清单未被拒绝: rc={code} out={out}")
            codes = [e.get("code") for e in out.get("errors", [])]
            expect("UNDECLARED_INPUT" in codes, f"拒绝码不符: {codes}")
            expect(rb.workspace_digest(bad) == before, "拒绝后工作区发生写入")
            return {"exitCode": code, "cliCode": out.get("code"), "errorCodes": codes[:3], "zeroWrite": True}
        check("V3-G01", "undeclared_manifest_rejected_before_write", undeclared_manifest)

        def lock_drift():
            drift = work / "ws-drift"
            shutil.copytree(ws_a, drift)
            lock = json.loads((drift / "workspace.lock.json").read_text("utf-8"))
            digest_value = lock["framework"]["digest"]
            lock["framework"]["digest"] = digest_value[:-1] + ("0" if digest_value[-1] != "0" else "1")
            (drift / "workspace.lock.json").write_text(rb.canonical_json(lock), encoding="utf-8")
            before = rb.workspace_digest(drift)
            code_c, out_c = rb.run_cli("compose", "--root", str(drift))
            expect(code_c != 0 and out_c.get("code") == "STALE_LOCK", f"compose 未拒绝锁漂移: rc={code_c} {out_c.get('code')}")
            expect(rb.workspace_digest(drift) == before, "compose 拒绝后发生写入")
            code_k, out_k = rb.run_cli("check", "--root", str(drift))
            expect(code_k != 0 and out_k.get("ok") is False, "check 未报告锁漂移")
            error_codes = [e.get("code") for e in out_k.get("errors", [])]
            expect("GENERATED_FILE_MISMATCH" in error_codes, f"check 拒绝码不符: {error_codes}")
            expect(rb.workspace_digest(drift) == before, "check 后发生写入")
            return {"composeCode": out_c.get("code"), "checkErrorCodes": error_codes[:3], "zeroWrite": True}
        check("V3-G01", "lock_drift_rejected_zero_overwrite", lock_drift)

        def tampered_framework_lock():
            doc = copy.deepcopy(baseline)
            doc["units"][1]["inputsDigest"] = "sha256:" + "1" * 64
            doc["frameworkDigest"] = "sha256:" + "2" * 64
            before = dist_snapshot()
            errors_list = rb.verify_package(ROOT, doc)
            expect(errors_list, "篡改框架锁后被接受")
            codes = {e.get("code") for e in errors_list}
            expect({"FRAMEWORK_LOCK_MISMATCH", "FRAMEWORK_DIGEST_MISMATCH"} <= codes, f"篡改框架锁拒绝码不全: {codes}")
            expect(any(e.get("unit") == "platform-framework" for e in errors_list), "未报告被篡改单元来源")
            expect(dist_snapshot() == before, "校验篡改锁时写入了 build/distribution")
            return {"codes": sorted(codes), "zeroWrite": True}
        check("V3-G01", "tampered_framework_lock_rejected_before_write", tampered_framework_lock)

        def outer_workspace_switch():
            expect(ws_a != ws_c and ws_a.parent == ws_c.parent, "外层目录应为不同临时工作区")
            expect(res_a["lockDigest"] == res_c["lockDigest"], "切换外层工作区后依赖锁不一致")
            expect(res_a["files"] == res_c["files"], "切换外层工作区后资源/文件摘要不一致")
            return {"outerA": ws_a.name, "outerC": ws_c.name, "lockDigest": res_c["lockDigest"], "identicalFiles": len(res_c["files"])}
        check("V3-G01", "outer_workspace_switch_reproducible_lock", outer_workspace_switch)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for item in g.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "F10", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total, "errors": errors}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
