#!/usr/bin/env python3
"""M04 版本化审批定义检查器：运行真实 Maven 领域测试并核对管理页交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "approval" / "definition"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "definition" / "domain" / "Definition.java"
PAGE = MODULE / "web" / "DefinitionPage.tsx"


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
            if "DefinitionTest" not in case.attrib.get("classname", ""):
                continue
            name = case.attrib.get("name", "")
            cases[name] = case.find("failure") is None and case.find("error") is None
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        found = [name for name in cases if name.startswith(prefix)]
        if not found:
            add(groups, group, prefix + "-tests-not-run", False, "not run")
        for name in found:
            add(groups, group, name.split("(")[0], cases[name], name)

    main_text = MAIN.read_text(encoding="utf-8") if MAIN.is_file() else ""
    page_text = PAGE.read_text(encoding="utf-8") if PAGE.is_file() else ""
    add(groups, "AC01", "AC01-draft-publish-disable-version-query-and-effective",
        all(token in main_text for token in [
            "DRAFT", "PUBLISH", "DISABLE", "findById(", "byRevision(", "effective(", "list(",
            "IMMUTABLE_PUBLISHED", "activeIdByCode", "存量引用",
        ]),
        "领域层实现草稿可改、发布冻结不可原地改写、旧版本按编号查询、新申请使用有效版本与停用不影响存量引用")
    add(groups, "AC01", "AC01-definition-page-presents-effective-and-impact",
        PAGE.is_file() and all(token in page_text for token in [
            "HHStatus", "HHForm", "草稿", "发布定义", "停用定义", "生效", "修改影响",
            "顺序节点", "指定成员", "指定岗位",
        ]),
        "管理页复用 HHStatus/HHForm，展示生效定义、顺序节点与修改影响，并提供草稿、发布与停用操作")
    add(groups, "AC02", "AC02-domain-rejects-empty-cycle-inactive-cross-tenant-and-stale",
        all(token in main_text for token in [
            "EMPTY_STEPS", "CYCLE", "INVALID_ACTOR_RULE", "NO_ELIGIBLE_APPROVER",
            "CROSS_TENANT_ACTOR", "VERSION_CONFLICT", "FORBIDDEN", "CROSS_TENANT",
        ]),
        "空节点、循环节点、无有效审批人、跨租户岗位、无权限与旧版本覆盖均被拒绝")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "M04", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"M04 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
