#!/usr/bin/env python3
"""S09 批量导入与错误回执检查器：运行真实 Maven 领域测试并核对页面交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "data-transfer" / "import"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "import" / "domain" / "ImportBatch.java"
PAGE = MODULE / "web" / "ImportBatchPage.tsx"


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict[str, dict]] = {"AC01": {}, "AC02": {}}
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
            if "ImportBatchTest" not in case.attrib.get("classname", ""):
                continue
            name = case.attrib.get("name", "").split("(")[0]
            cases[name] = case.find("failure") is None and case.find("error") is None

    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        found = sorted(name for name in cases if name.startswith(prefix))
        if not found:
            add(groups, group, prefix + "-tests-not-run", False, "not run")
        for name in found:
            add(groups, group, name, cases[name], name)

    text = MAIN.read_text(encoding="utf-8") if MAIN.is_file() else ""
    page = PAGE.read_text(encoding="utf-8") if PAGE.is_file() else ""
    add(groups, "AC01", "AC01-template-validate-row-errors-receipt-and-idempotent-confirm",
        all(token in text for token in [
            "registerTemplate(", "validate(", "confirm(", "readReceipt(", "REQUIRED_MISSING",
            "INVALID_EMAIL", "DUPLICATE_KEY", "import.confirm.replay", "COMMIT_FAILED",
        ]), "版本化模板、试校验行级错误回执、确认导入一次与批次重放幂等")
    add(groups, "AC01", "AC01-import-page-validate-receipt-confirm",
        PAGE.is_file() and all(token in page for token in [
            "HHForm", "HHStatus", "批量导入", "试校验", "错误回执", "确认导入", "整批",
        ]), "批量导入页复用 HHForm/HHStatus，展示试校验、错误回执与确认导入")
    add(groups, "AC02", "AC02-cross-tenant-sensitive-template-role-tenant-file-revalidation",
        all(token in text for token in [
            "CROSS_TENANT", "SENSITIVE_COLUMN_FORBIDDEN", "TEMPLATE_EXPIRED",
            "PERMISSION_CHANGED", "TENANT_SUSPENDED", "DIGEST_MISMATCH", "VERSION_CONFLICT",
            "DATA_CHANGED", "confirmWithWriter(", "roleVersion",
        ]), "跨租户、敏感列越权、过期模板、预检后权限/租户/文件变化与批中失败均零写")
    add(groups, "AC02", "AC02-receipt-independent-authorization",
        "UNAUTHORIZED_RECEIPT" in text and "import.receipt.read" in text,
        "受限错误回执独立鉴权")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for group in groups.values() for row in group.values() if row["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and passed == total
    print(json.dumps({
        "task": "S09", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S09 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
