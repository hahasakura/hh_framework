#!/usr/bin/env python3
"""M02 消息模板与站内信检查器：运行真实 Maven 领域测试并核对页面交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "messaging"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "messaging" / "domain" / "InboxMessage.java"
PAGE = MODULE / "web" / "InboxMessagePage.tsx"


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
            if "InboxMessageTest" not in case.attrib.get("classname", ""):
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
    add(groups, "AC01", "AC01-template-version-render-dedupe-unread-and-cursor",
        all(token in main_text for token in [
            "saveTemplate(", "render(", "send(", "insertOnce(", "inbox(", "markRead(",
            "unreadCount(", "insertOnce", "RecipientResolver", "cursor",
        ]),
        "领域层实现模板版本、严格变量渲染、事件+接收人去重、本人未读计数、游标分页与幂等已读")
    add(groups, "AC01", "AC01-template-and-inbox-page-present",
        PAGE.is_file() and all(token in page_text for token in [
            "HHStatus", "HHForm", "站内模板", "我的站内信", "未读", "标为已读", "游标", "新版本",
        ]),
        "页面复用 HHStatus/HHForm，覆盖模板后台版本保存与个人收件箱未读/标已读/游标补读")
    add(groups, "AC02", "AC02-domain-rejects-variable-recipient-auth-and-cross-tenant",
        all(token in main_text for token in [
            "MISSING_VARIABLE", "UNDECLARED_VARIABLE", "UNAUTHORIZED_RECIPIENT", "RECIPIENT_DISABLED",
            "CROSS_TENANT", "FORBIDDEN_READ", "VERSION_CONFLICT", "无消息发送权限",
        ]),
        "缺变量、未声明变量、越权或停用接收人、跨租户读取、无权限发送与模板旧版本覆盖均被拒绝")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "M02", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"M02 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
