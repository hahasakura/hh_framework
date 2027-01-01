#!/usr/bin/env python3
"""S05 审计中心与留存策略检查器：运行真实 JUnit 用例并核对领域规则、接口契约与页面约束。"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "audit"
DOMAIN = MODULE / "src" / "main" / "java" / "hh" / "audit" / "domain"
APP = MODULE / "src" / "main" / "java" / "hh" / "audit" / "application"
PAGE = MODULE / "web" / "AuditPage.tsx"
TEST_CLASS = "AuditCenterS05Test"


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

    # 先清理旧报告，防止残留结果伪造通过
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
        if short.startswith("ac01"):
            add("AC01", name, passed, name)
        elif short.startswith("ac02"):
            add("AC02", name, passed, name)
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        if not any(key.lower().startswith(prefix) for key in groups[group]):
            add(group, prefix + "-tests-not-run", False, "not run")

    # 交付物必须实际存在
    required = [
        DOMAIN / "RetentionPolicy.java",
        DOMAIN / "AuditFact.java",
        DOMAIN / "RedactedDiff.java",
        DOMAIN / "RequestId.java",
        APP / "AuditCenterService.java",
        APP / "AuditRepository.java",
        PAGE,
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    add("AC01", "ac01-deliverables-present", not missing,
        "领域、应用与页面交付物齐全" if not missing else "缺少：" + ", ".join(missing))

    retention = read(DOMAIN / "RetentionPolicy.java")
    fact = read(DOMAIN / "AuditFact.java")
    redacted = read(DOMAIN / "RedactedDiff.java")
    service = read(APP / "AuditCenterService.java")
    repository = read(APP / "AuditRepository.java")
    page = read(PAGE)

    # AC01：预览边界、脱敏契约与页面结构
    add("AC01", "ac01-retention-preview-boundary-rules",
        "preview(" in retention and "ChronoUnit.DAYS" in retention and "isBefore(cutoff)" in retention
        and "RETENTION_UNDECIDED" in retention and "frozenCount" in retention
        and "CROSS_TENANT_AUDIT" in retention,
        "保留预览按 Instant 截止点只读统计，冻结与未定保留期规则落地")
    add("AC01", "ac01-api034-audit-contract-fields",
        all(key in fact for key in ['"request_id"', '"actor_id"', '"object_id"', '"action"',
                                    '"outcome"', '"occurred_at"', '"diff"', '"app_id"'])
        and "audit" in service.lower() and "/v1/audit" in page,
        "API-034 审计项字段与查询路径一致")
    add("AC01", "ac01-page-uses-hh-components-and-same-origin",
        all(token in page for token in [
            "HHShell", "HHStatus", "HHList", "HHDetail", "HHConfirmDiff",
            "/v1/audit", "/v1/retention/preview", "/v1/retention",
            "joinSitePath", "isSameOriginSitePath", "credentials: 'same-origin'",
            "X-HH-Context", "X-CSRF-Token", "Idempotency-Key", "暂无审计中心数据",
        ])
        and "http://" not in page and "https://" not in page
        and "localStorage" not in page and "dangerouslySetInnerHTML" not in page,
        "PAGE-012 复用 HH 组件、同源 BFF 与 CSRF/幂等头，不存敏感值")

    # AC02：脱敏、不可篡改、零删除与越权拒绝
    add("AC02", "ac02-redaction-mask-and-immutable-fact",
        "MASK" in redacted and "SENSITIVE_KEY" in redacted and "SENSITIVE_VALUE" in redacted
        and "unmodifiableMap" in redacted and "unmodifiableMap" in fact
        and "capture(" in fact,
        "敏感键与疑似秘密值统一遮蔽，事实与差异映射不可变")
    add("AC02", "ac02-repository-append-only-and-preview-zero-delete",
        "appendOnce" in repository and "findByTenant" in repository
        and not re.search(r"\b(delete|remove|update|modify)\w*\s*\(", repository)
        and "Preview" in retention and "cleanable++" in retention
        and "clearSensitive" in page and "401" in page and "403" in page,
        "审计仓储只追加不提供删改，预览零删除，页面拒绝时清敏感草稿")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "S05",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"S05 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
