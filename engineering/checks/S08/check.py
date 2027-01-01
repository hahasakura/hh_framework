#!/usr/bin/env python3
"""S08 受控异步导出检查器：运行真实 Maven 领域测试并核对页面与授权/重验实现。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "data-transfer" / "export"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "export" / "domain" / "ExportRequest.java"
PAGE = MODULE / "web" / "ExportRequestPage.tsx"


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict[str, dict]] = {
        "AC01": {}, "AC02": {}, "AC03": {}, "AC04": {},
        "V3-A12": {}, "EC332-S08-01": {}, "EC332": {},
    }
    errors: list[str] = []
    proc = subprocess.run(
        ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "clean", "verify"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-8:])[:600]
        errors.append(f"mvn exit={proc.returncode}: {tail}")

    cases: dict[str, bool] = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        for case in ET.parse(xml).getroot().findall("testcase"):
            if "ExportRequestTest" not in case.attrib.get("classname", ""):
                continue
            name = case.attrib.get("name", "").split("(")[0]
            cases[name] = case.find("failure") is None and case.find("error") is None

    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03"), ("AC04", "ac04")):
        found = [name for name in cases if name.startswith(prefix)]
        if not found:
            add(groups, group, prefix + "-tests-not-run", False, "not run")
        for name in sorted(found):
            add(groups, group, name, cases[name], name)

    text = MAIN.read_text(encoding="utf-8") if MAIN.is_file() else ""
    page = PAGE.read_text(encoding="utf-8") if PAGE.is_file() else ""
    add(groups, "AC01", "AC01-registered-source-field-whitelist-mask-and-audit",
        all(token in text for token in [
            "registerSource(", "registerFilter(", "FIELD_NOT_ALLOWED", "INVALID_FIELD",
            "INVALID_FILTER", "UNKNOWN_FILTER", "mask(", "export.download.success",
        ]), "注册数据源/筛选引用与字段白名单，电话脱敏并记录导出审计")
    add(groups, "AC01", "AC01-export-page-fields-and-stale-rebuild",
        PAGE.is_file() and all(token in page for token in [
            "HHForm", "HHStatus", "导出记录", "三次授权", "范围收窄即废止旧件", "按当前范围重建", "审计摘要",
        ]), "导出记录页复用 HHForm/HHStatus，提示范围收窄废止与重建")
    add(groups, "AC02", "AC02-three-authorizations-and-invalid-inputs",
        all(token in text for token in [
            "export.create", "export.execute", "export.download",
            "UNAUTHORIZED_CREATE", "UNAUTHORIZED_EXECUTE", "UNAUTHORIZED_DOWNLOAD",
            "export.download.denied",
        ]), "创建/执行/下载分别授权，拒绝路径不交付并审计")
    add(groups, "AC03", "AC03-scope-narrowing-and-field-policy-revalidation",
        all(token in text for token in [
            "revalidate(", "SCOPE_NARROWED", "POLICY_CHANGED", "downloadByRef(", "artifact.revoked",
        ]), "下载前整件重验，范围收窄/字段策略变化废止旧文件与历史直链")
    add(groups, "AC04", "AC04-stable-composite-cursor-binding",
        all(token in text for token in [
            "Comparator.comparing(Row::updatedAt).thenComparing(Row::id)",
            "CURSOR_SUBJECT_MISMATCH", "CURSOR_FILTER_MISMATCH", "CURSOR_SCOPE_CHANGED", "executePage(",
        ]), "稳定复合键排序分页，游标绑定主体/筛选/范围指纹与权限")
    add(groups, "V3-A12", "V3-A12-remaining-export-permission-but-narrowed-scope-rebuilds",
        all(cases.get(name, False) for name in cases if name.startswith("ac03"))
        and any(name.startswith("ac03") for name in cases), "V3-A12 真实用例通过")

    scenario_cases = {
        "during-generation": "ec332DuringGenerationPolicyChangeRebuildUsesNewVersionAndOldFileRejected",
        "before-download": "ec332BeforeDownloadPolicyChangeRevokesOldArtifact",
        "direct-link": "ec332DirectLinkRejectedAfterPolicyChange",
    }
    for scenario, method in scenario_cases.items():
        add(groups, "EC332-S08-01", scenario, cases.get(method, False), method)
    ec332_names = sorted(name for name in cases if name.startswith("ec332"))
    if not ec332_names:
        add(groups, "EC332", "ec332-tests-not-run", False, "not run")
    for name in ec332_names:
        add(groups, "EC332", name, cases[name], name)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for group in groups.values() for row in group.values() if row["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and passed == total
    print(json.dumps({
        "task": "S08", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S08 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
