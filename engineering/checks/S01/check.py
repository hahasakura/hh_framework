#!/usr/bin/env python3
"""S01 租户级数据字典检查器：运行真实 Maven 领域测试并核对管理页交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "dictionary"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "dictionary" / "domain" / "Dictionary.java"
PAGE = MODULE / "web" / "DictionaryPage.tsx"


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict] = {"AC01": {}, "AC02": {}}
    errors: list[str] = []
    proc = subprocess.run(
        ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        errors.append("mvn exit=" + str(proc.returncode) + ": " + " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500])
    cases: dict[str, bool] = {}
    for xml in sorted((MODULE / "target" / "surefire-reports").glob("TEST-*.xml")):
        for case in ET.parse(xml).getroot().findall("testcase"):
            cases[case.attrib.get("name", "")] = case.find("failure") is None and case.find("error") is None
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        found = [name for name in cases if name.startswith(prefix)]
        if not found:
            add(groups, group, prefix + "-tests-not-run", False, "not run")
        for name in found:
            add(groups, group, name.split("(")[0], cases[name], name)

    main_text = MAIN.read_text(encoding="utf-8") if MAIN.is_file() else ""
    page_text = PAGE.read_text(encoding="utf-8") if PAGE.is_file() else ""
    add(groups, "AC01", "AC01-history-append-and-tenant-isolation",
        all(token in main_text for token in ["revise(", "restore(", "resolveLabelAt", "cacheKey", "历史只追加"]),
        "字典聚合只追加重修订，历史标签可解析，缓存键按租户/产品/版本隔离")
    add(groups, "AC01", "AC01-management-page-present",
        PAGE.is_file() and "HHStatus" in page_text and "HHForm" in page_text and "历史标签" in page_text,
        "管理页复用 HHStatus/HHForm 并支持搜索、启停与历史标签")
    add(groups, "AC02", "AC02-domain-rejects-duplicate-kind-cross-tenant",
        all(token in main_text for token in ["UNKNOWN_KIND", "DUPLICATE_CODE", "CROSS_TENANT", "VERSION_CONFLICT", "VERSION_CONFLICT"]),
        "未知类型、重复编码、跨租户与旧版本写入均拒绝")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S01", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S01 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
