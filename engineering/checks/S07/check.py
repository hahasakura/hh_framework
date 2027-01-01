#!/usr/bin/env python3
"""S07 任务调度与运维控制台检查器：运行真实 Maven 领域测试并核对管理页交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "jobs"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "jobs" / "domain" / "Schedule.java"
PAGE = MODULE / "web" / "SchedulePage.tsx"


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
            if "ScheduleTest" not in case.attrib.get("classname", ""):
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
    add(groups, "AC01", "AC01-schedule-dedup-pause-resume-and-clock-policy",
        all(token in main_text for token in [
            "ONCE", "PERIODIC", "SKIP", "CATCH_UP", "triggerKey(", "advanceTo(",
            "triggerManual(", "pause(", "resume(", "nextLocalTime(",
        ]),
        "领域层支持一次性/周期计划、时区、SKIP/ONCE 错过策略、唯一触发键、暂停恢复与手动触发")
    add(groups, "AC01", "AC01-management-page-presents-plan-history-actions",
        PAGE.is_file() and all(token in page_text for token in [
            "HHStatus", "HHForm", "执行历史", "暂停计划", "恢复计划", "手动触发",
            "时区", "错过", "代次", "回执",
        ]),
        "管理页复用 HHStatus/HHForm，展示计划、时区、错过策略、执行历史，并支持暂停恢复、手动触发与按代次取消")
    add(groups, "AC02", "AC02-domain-rejects-invalid-expression-unbounded-catchup-auth-and-cross-tenant",
        all(token in main_text for token in [
            "INVALID_EXPRESSION", "INVALID_ZONE", "UNBOUNDED_CATCHUP", "FORBIDDEN",
            "CROSS_TENANT", "VERSION_CONFLICT", "SCHEDULE_PAUSED", "无任务运维权限",
        ]),
        "非法表达式、非法时区、无限补跑、无权限重跑、跨租户访问与旧版本覆盖均被拒绝")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S07", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S07 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
