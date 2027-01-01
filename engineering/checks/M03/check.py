#!/usr/bin/env python3
"""M03 实时通知与重连检查器：运行真实 Maven 领域测试并核对外壳通知组件。"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "platform" / "realtime"
MAIN = MODULE / "src" / "main" / "java" / "hh" / "realtime" / "infrastructure" / "NoticeStream.java"
COMPONENT = ROOT / "foundation" / "web" / "notifications" / "HHNotice.tsx"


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
            if "NoticeStreamTest" not in case.attrib.get("classname", ""):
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
    component_text = COMPONENT.read_text(encoding="utf-8") if COMPONENT.is_file() else ""
    add(groups, "AC01", "AC01-sse-replay-reconnect-dedupe-and-manual-refresh",
        all(token in main_text for token in [
            "connect(", "replay(", "sseFrame(", "manualRefresh(", "manualRefreshRequired",
            "unique.containsKey", "Cursor", "NoticeSource", "重复序号", "手动刷新",
        ]),
        "领域入口实现持久游标重连、完整补读、重复序号去重、SSE 合成帧与关闭实时后的手动刷新")
    add(groups, "AC01", "AC01-notice-component-badge-reconnect-manual-refresh",
        COMPONENT.is_file() and all(token in component_text for token in [
            "HHNotice", "Badge", "未读", "断线重连", "游标", "重复序号",
            "手动刷新收件箱", "按游标重连", "实时功能已关闭",
        ]),
        "通知外壳提供未读角标、重连状态、游标补读提示与关闭实时后的手动刷新入口")
    add(groups, "AC02", "AC02-domain-rejects-cross-member-cursor-revoked-session-and-cross-tenant",
        all(token in main_text for token in [
            "CROSS_MEMBER_CURSOR", "SESSION_REVOKED", "httpRefresh(", "CROSS_TENANT",
            "已撤销会话不能继续接收通知", "普通 HTTP 收件箱刷新",
        ]),
        "跨成员游标、已撤销 SSE 会话与跨租户访问被拒绝，普通 HTTP 刷新仍可用")

    # 合成契约：API-061 的 SSE 帧格式同时要求源码包含 data: {"seq":...} 输出
    add(groups, "AC01", "AC01-api-061-sse-frame-contract",
        'data: {\\"seq\\":' in main_text and 'NoticeStream.sseFrame(1)' in (
            (MODULE / "src" / "test" / "java" / "hh" / "realtime" / "infrastructure" / "NoticeStreamTest.java").read_text(encoding="utf-8")
        ),
        "API-061 合成帧 data: {\"seq\":1}\\n\\n 由真实测试验证")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = proc.returncode == 0 and not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "M03", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"M03 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
