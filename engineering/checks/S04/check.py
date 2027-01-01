#!/usr/bin/env python3
"""S04 文件生命周期与管理页检查器：运行真实 Maven 聚合测试并核对页面交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "file"
QUOTA = MODULE / "src" / "main" / "java" / "hh" / "file" / "domain" / "QuotaAccount.java"
FILE_OBJECT = MODULE / "src" / "main" / "java" / "hh" / "file" / "domain" / "FileObject.java"
PAGE = MODULE / "web" / "FilesPage.tsx"


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict[str, dict]] = {"AC01": {}, "AC02": {}, "V3-B06": {}}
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
            classname = case.attrib.get("classname", "")
            if "QuotaAccountTest" not in classname and "FileLifecycleS04Test" not in classname:
                continue
            name = case.attrib.get("name", "").split("(")[0]
            cases[f"{classname.rsplit('.', 1)[-1]}.{name}"] = (
                case.find("failure") is None and case.find("error") is None
            )

    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02"), ("V3-B06", "v3b06")):
        found = [key for key in cases if key.split(".", 1)[-1].startswith(prefix)]
        if not found:
            add(groups, group, prefix + "-tests-not-run", False, "not run")
        for key in sorted(found):
            add(groups, group, key, cases[key], key)

    quota_text = QUOTA.read_text(encoding="utf-8") if QUOTA.is_file() else ""
    file_text = FILE_OBJECT.read_text(encoding="utf-8") if FILE_OBJECT.is_file() else ""
    page_text = PAGE.read_text(encoding="utf-8") if PAGE.is_file() else ""

    add(groups, "AC01", "AC01-quota-reserve-confirm-release-and-idempotency",
        all(token in quota_text for token in [
            "reserve(", "confirm(", "release(", "releaseExpired(", "HOLD_KEY_CONFLICT",
            "QUOTA_EXCEEDED", "MIME_NOT_ALLOWED", "FILE_TOO_LARGE", "HOLD_ALREADY_CONFIRMED",
        ]), "QuotaAccount 实现配额预占/确认/释放、同键幂等与配额/类型/大小拒绝原因")
    add(groups, "AC01", "AC01-files-page-quota-and-cleanup-preview",
        PAGE.is_file() and all(token in page_text for token in [
            "HHUpload", "HHStatus", "清理预览", "配额", "SHA-256", "解除引用", "有效引用",
        ]), "FilesPage 复用 HHUpload/HHStatus，展示配额、摘要、引用与只读清理预览")
    add(groups, "AC02", "AC02-quota-atomic-and-zero-side-effect-rejections",
        all(token in quota_text for token in [
            "synchronized", "releaseExpiredInternal", "reservedBytes", "confirmedBytes",
            "HOLD_EXPIRED", "HOLD_RELEASED",
        ]), "并发预占同步裁决，拒绝时零增量，过期预占只释放一次")
    add(groups, "AC02", "AC02-files-page-limited-management-no-direct-storage",
        PAGE.is_file() and "ObjectStore" not in page_text
        and all(token in page_text for token in [
            "onBindReference", "onUnbindReference", "onPreviewCleanup", "清理仅先预览",
        ]), "管理页只提交受控命令，不直连对象存储，清理预览不执行删除")
    add(groups, "V3-B06", "V3-B06-two-refs-unbind-one-preview-cleanup-safe",
        all(token in file_text for token in [
            "previewCleanup(", "executeCleanup(", "activeReferenceCount(", "unbind(",
        ]), "FileObject 增加有效引用计数、清理预览与执行清理，部分解除不影响合法引用且不误删")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for cases_group in groups.values() for row in cases_group.values() if row["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and passed == total
    print(json.dumps({
        "task": "S04", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"S04 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
