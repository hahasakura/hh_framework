#!/usr/bin/env python3
"""S02 分层参数与功能开关检查器：运行真实 Maven 领域测试并核对管理页交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "settings"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "settings" / "domain" / "SettingHistory.java"
PAGE = MODULE / "web" / "SettingHistoryPage.tsx"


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
    add(groups, "AC01", "AC01-layer-precedence-history-and-snapshot",
        all(token in main_text for token in [
            "APP", "TENANT", "DEFAULT", "历史只追加", "removeOverride(", "restore(",
            "resolveAt(", "publish(", "newReader(", "auditTrail(",
        ]),
        "领域层实现产品覆盖 > 租户覆盖 > 默认值、追加式历史、覆盖删除回退、版本恢复、发布快照与审计")
    add(groups, "AC01", "AC01-management-page-presents-value-source-history",
        PAGE.is_file() and all(token in page_text for token in [
            "HHStatus", "HHForm", "实际值", "来源", "历史", "删除覆盖", "预览", "回退",
        ]),
        "管理页复用 HHStatus/HHForm，展示实际值、来源与历史，并支持预览差异、删除覆盖、回退与恢复")
    add(groups, "AC02", "AC02-domain-rejects-stale-cross-tenant-secret-type-and-client",
        all(token in main_text for token in [
            "VERSION_CONFLICT", "CROSS_TENANT", "SECRET_FORBIDDEN", "TYPE_MISMATCH",
            "FORBIDDEN", "INVALID_VALUE", "DEFAULT_REQUIRED", "普通客户端",
        ]),
        "旧版本覆盖、跨租户编辑、明文凭据、类型错误与普通客户端越权写入均被拒绝")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S02", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S02 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
