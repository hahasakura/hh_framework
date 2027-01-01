#!/usr/bin/env python3
"""S07 任务调度与运维控制台检查器：运行真实 JUnit 用例并核对调度规则、接口契约与页面约束。"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "jobs"
DOMAIN = MODULE / "src" / "main" / "java" / "hh" / "jobs" / "domain"
APP = MODULE / "src" / "main" / "java" / "hh" / "jobs" / "application"
PAGE = MODULE / "web" / "SchedulePage.tsx"
TEST_CLASS = "ScheduleS07Test"


def read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def collect_cases():
    cases = {}
    reports = MODULE / "target" / "surefire-reports"
    for xml in sorted(reports.glob("TEST-*.xml")):
        try:
            root = ET.parse(xml).getroot()
        except ET.ParseError:
            continue
        for case in root.findall("testcase"):
            classname = case.attrib.get("classname", "")
            if not classname.endswith(TEST_CLASS):
                continue
            name = case.attrib.get("name", "").split("(")[0]
            failed = case.find("failure") is not None or case.find("error") is not None
            cases[name] = not failed
    return cases


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []

    def add(group, name, ok, detail):
        groups[group][name] = {"status": "passed" if ok else "failed", "detail": detail}

    # 清理旧报告，防止残留结果伪造通过
    reports = MODULE / "target" / "surefire-reports"
    if reports.is_dir():
        for xml in reports.glob("TEST-*.xml"):
            xml.unlink()

    proc = subprocess.run(
        ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", str(MODULE / "pom.xml"), "verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ),
        timeout=900,
    )
    if proc.returncode != 0:
        tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-12:])[:800]
        errors.append("mvn exit=" + str(proc.returncode) + ": " + tail)

    cases = collect_cases()
    for name, passed in sorted(cases.items()):
        short = name.lower()
        if short.startswith("s07ac01"):
            add("AC01", name, passed, name)
        elif short.startswith("s07ac02"):
            add("AC02", name, passed, name)
    for group, prefix in (("AC01", "s07ac01"), ("AC02", "s07ac02")):
        if not any(key.lower().startswith(prefix) for key in groups[group]):
            add(group, prefix + "-tests-not-run", False, "not run")

    required = [
        DOMAIN / "Schedule.java",
        APP / "JobOpsService.java",
        PAGE,
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    add("AC01", "s07-deliverables-present", not missing,
        "领域、应用与页面交付物齐全" if not missing else "缺少：" + ", ".join(missing))

    schedule = read(DOMAIN / "Schedule.java")
    service = read(APP / "JobOpsService.java")
    page = read(PAGE)

    # AC01：调度聚合规则、接口契约与运维页组件复用
    add("AC01", "s07-schedule-domain-rules",
        all(token in schedule for token in [
            "triggerKey", "MissedPolicy", "SKIP", "ONCE", "PAUSED", "ACTIVE",
            "resume(", "pause(", "tick(", "history(", "CROSS_TENANT_HISTORY",
            "INVALID_EXPRESSION", "STALE_GENERATION", "RECEIPT_REQUIRED",
        ]),
        "调度聚合支持一次性/周期、时区、错过策略、暂停恢复、手动触发与幂等触发键")
    add("AC01", "s07-api-contract-and-ports",
        all(token in service for token in [
            "listJobs(", "listSchedules(", "cancelJob(", "updateSchedule(", "lookupResult(",
            "compareAndSet", "EffectPort", "lease_owner", "last_renewed", "unknown_reason",
            "expectedVersion", "STALE_GENERATION", "UNKNOWN_RESULT_RECONCILE_FIRST",
        ])
        and "/v1/jobs" in page and "/v1/schedules" in page and "/v1/schedules/update" in page
        and "/v1/results" in page and "/v1/jobs/cancel" in page,
        "API-047/048/049/050/086 字段、权限与 compareAndSet 端口一致")
    add("AC01", "s07-page-uses-hh-components-and-same-origin",
        all(token in page for token in [
            "HHShell", "HHStatus", "HHList", "HHDetail", "HHConfirmDiff",
            "joinSitePath", "isSameOriginSitePath", "credentials: 'same-origin'",
            "X-HH-Context", "X-CSRF-Token", "Idempotency-Key",
            "lease_owner", "generation", "last_renewed", "attempts", "unknown_reason",
            "暂无作业与调度数据", "PAUSE", "RESUME", "TRIGGER",
        ])
        and "http://" not in page and "https://" not in page
        and "localStorage" not in page and "dangerouslySetInnerHTML" not in page,
        "PAGE-016 复用 HH 组件、同源 BFF 与 CSRF/幂等头，不存敏感值")

    # AC02：非法输入、跨租户、越权与无限补跑拒绝
    add("AC02", "s07-rejections-and-tenant-isolation",
        all(token in schedule for token in [
            "INVALID_EXPRESSION", "INVALID_ZONE", "CROSS_TENANT_HISTORY", "FORBIDDEN_TRIGGER",
            "PLAN_PAUSED", "VERSION_CONFLICT", "STALE_GENERATION", "MAX_INTERVAL_SECONDS",
        ])
        and all(token in service for token in [
            "FORBIDDEN_RETRY", "FORBIDDEN_CANCEL", "FORBIDDEN_SCHEDULE", "CROSS_TENANT_JOB",
            "UNKNOWN_RESULT_RECONCILE_FIRST", "RECEIPT_REQUIRED", "STALE_GENERATION",
        ]),
        "非法表达式、跨租户、越权重跑与取消、结果未知未对账均被拒绝")
    add("AC02", "s07-page-clears-sensitive-on-reject",
        "clearSensitive" in page and "401" in page and "403" in page
        and "confirmReceipt" in page and "未知" in page
        and not re.search(r"localStorage|sessionStorage|document\\.cookie", page),
        "页面拒绝后清空敏感草稿，结果未知先查回执再触发，不在浏览器存储敏感值")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S07",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"S07 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
