#!/usr/bin/env python3
"""TASK-V05 只读版本管理页检查器。

真实运行 release/query Maven 权限/契约测试、Java 只读查询响应入口、
独立构建 React 19 + Ant Design Pro 页面、三视口真实 Chromium 工作台，
并核对交付截图、查询响应与只读无写入口。任何必测项未执行或失败均非零。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "release" / "web"
QUERY = ROOT / "release" / "query"
CHECK_DIR = ROOT / "engineering" / "checks" / "V05"
WORKBENCH = CHECK_DIR / "workbench.py"
SHOTS = WEB / "screenshots" / "V05"
REQUIRED_VIEWPORTS = {"1440x900": (1440, 900), "1280x720": (1280, 720), "390x844": (390, 844)}
REQUIRED_STATES = [
    "list-default", "list-filter-mixed", "list-filter-unverified", "list-filter-rolledback",
    "upgrades-overdue", "list-empty", "list-error", "list-long", "list-denied",
    "detail-cross-scope-denied", "detail-three-columns", "detail-mixed-expanded",
    "upgrades-default",
]


def add(groups: dict[str, dict[str, dict[str, Any]]], group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail[:1000]}


def sha256_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def run_command(command: list[str], timeout: int = 900, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=str(cwd or ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def maven_command() -> list[str]:
    pom = str(QUERY / "pom.xml")
    if os.name == "nt":
        return ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", pom, "clean", "test"]
    return ["sh", str(ROOT / "mvnw"), "-B", "-q", "-f", pom, "clean", "test"]


def java_command() -> list[str] | None:
    for candidate in ("java", str(Path(os.environ.get("JAVA_HOME", "")) / "bin" / "java")):
        if candidate and (candidate == "java" or Path(candidate).is_file()):
            return [candidate, "-cp", str(QUERY / "target" / "classes"), "hh.query.interfaces.VersionQuery"]
    return None


def parse_surefire(groups: dict[str, dict[str, dict[str, Any]]], errors: list[str]) -> tuple[int, int]:
    reports = QUERY / "target" / "surefire-reports"
    xmls = sorted(reports.glob("TEST-*.xml")) if reports.is_dir() else []
    total = 0
    passed = 0
    for xml in xmls:
        try:
            root = ET.parse(xml).getroot()
        except ET.ParseError:
            continue
        for case in root.findall("testcase"):
            name = (case.attrib.get("name") or "").split("(")[0]
            ok = case.find("failure") is None and case.find("error") is None and case.find("skipped") is None
            group = "AC01" if name.lower().startswith("ac01") else "AC02" if name.lower().startswith("ac02") else None
            if group:
                groups[group][f"java:{name}"] = {
                    "status": "passed" if ok else "failed",
                    "detail": f"{xml.name} / {name}",
                }
                total += 1
                passed += 1 if ok else 0
    if total == 0:
        errors.append("release/query Maven tests not executed")
        add(groups, "AC01", "java:no-tests-executed", False, "未找到 ac01/ac02 单元测试结果")
    return passed, total


def verify_report(groups: dict[str, dict[str, dict[str, Any]]], errors: list[str], report: dict[str, Any], work_dir: Path) -> None:
    runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
    runtime_ok = (
        report.get("task") == "V05" and report.get("ok") is True and not report.get("errors")
        and str(runtime.get("chromiumVersion") or "").startswith("146.")
        and runtime.get("buildOutputPresent") is True
        and bool(str(runtime.get("appDir") or ""))
    )
    add(groups, "AC01", "V05-workbench-real-chromium-runtime", runtime_ok,
        f"ok={report.get('ok')} chromium={runtime.get('chromiumVersion')} errors={report.get('errors')}")

    viewports = report.get("viewports") if isinstance(report.get("viewports"), list) else []
    vp_by_id = {str(item.get("id")): item for item in viewports if isinstance(item, dict)}
    vp_ok = set(vp_by_id) == set(REQUIRED_VIEWPORTS) and all(
        int(vp_by_id[vid].get("width", 0)) == w and int(vp_by_id[vid].get("height", 0)) == h
        for vid, (w, h) in REQUIRED_VIEWPORTS.items()
    )
    add(groups, "AC01", "V05-workbench-three-viewports", vp_ok, f"viewports={sorted(vp_by_id)}")

    report_cases = report.get("cases") if isinstance(report.get("cases"), dict) else {}
    for group in ("AC01", "AC02"):
        cases = report_cases.get(group) if isinstance(report_cases.get(group), dict) else {}
        for name, row in cases.items():
            if isinstance(row, dict) and row.get("status") == "passed":
                groups[group][f"browser:{name}"] = {"status": "passed", "detail": str(row.get("detail") or "passed")}
            else:
                groups[group][f"browser:{name}"] = {"status": "failed", "detail": json.dumps(row, ensure_ascii=False)[:500]}
                errors.append(f"browser case failed: {name}")
        if not cases:
            add(groups, group, "V05-browser-cases-present", False, "工作台报告缺少该组真实浏览器用例")

    # 核对工作台临时截图文件、摘要与 PNG 尺寸
    shots = report.get("screenshots") if isinstance(report.get("screenshots"), list) else []
    shot_problems: list[str] = []
    seen: set[str] = set()
    for entry in shots:
        if not isinstance(entry, dict):
            shot_problems.append("non-dict")
            continue
        rel = str(entry.get("path") or "")
        path = work_dir / rel
        if not path.is_file():
            shot_problems.append(f"missing:{rel}")
            continue
        data = path.read_bytes()
        try:
            width, height = png_size(data)
        except ValueError:
            shot_problems.append(f"not-png:{rel}")
            continue
        if sha256_file(path) != entry.get("sha256") or len(data) != int(entry.get("bytes", -1)):
            shot_problems.append(f"digest-bytes-mismatch:{rel}")
        if width != int(entry.get("width", -1)) or height != int(entry.get("height", -1)):
            shot_problems.append(f"size-mismatch:{rel}")
        vp_id = str(entry.get("viewport") or "")
        expected = REQUIRED_VIEWPORTS.get(vp_id)
        if not expected or (width, height) != expected:
            shot_problems.append(f"viewport-mismatch:{rel}:{width}x{height}")
        state = str(entry.get("state") or "")
        if state in REQUIRED_STATES:
            seen.add(f"{vp_id}:{state}")
    for vp_id in REQUIRED_VIEWPORTS:
        for state in REQUIRED_STATES:
            if f"{vp_id}:{state}" not in seen:
                shot_problems.append(f"missing-state:{vp_id}:{state}")
    add(groups, "AC01", "V05-workbench-screenshots-manifest-verified",
        len(shots) >= len(REQUIRED_STATES) * len(REQUIRED_VIEWPORTS) and not shot_problems,
        f"screenshots={len(shots)} problems={shot_problems[:20]}")

    # 查询响应契约
    responses = report.get("queryResponses") if isinstance(report.get("queryResponses"), dict) else {}
    required_keys = {
        "API-076": ("items", "unknown", "total", "request_id"),
        "API-077": ("targets", "builds", "batches", "confidence", "request_id"),
        "API-078": ("items", "pending", "total", "request_id"),
    }
    resp_problems: list[str] = []
    for key, fields in required_keys.items():
        item = responses.get(key) if isinstance(responses.get(key), dict) else {}
        body = item.get("body") if isinstance(item.get("body"), dict) else {}
        if item.get("status") != 200:
            resp_problems.append(f"{key}:status={item.get('status')}")
        for field in fields:
            if field not in body:
                resp_problems.append(f"{key}:missing:{field}")
        if not str(body.get("request_id") or "").startswith("req-V05-"):
            resp_problems.append(f"{key}:request_id")
    add(groups, "AC01", "V05-query-responses-contract", not resp_problems,
        "API-076/077/078 真实同源查询响应字段齐全" if not resp_problems else f"{resp_problems[:10]}")

    read_only = report.get("readOnly") if isinstance(report.get("readOnly"), dict) else {}
    attempts = read_only.get("writeAttempts") if isinstance(read_only.get("writeAttempts"), list) else []
    ro_ok = (
        int(read_only.get("registryRows", -1)) == 0
        and len(attempts) >= 4
        and all(isinstance(item, dict) and item.get("applied") is False for item in attempts)
        and read_only.get("methods") == ["GET"]
        and int(read_only.get("apiRequestCount", 0)) > 0
    )
    add(groups, "AC02", "V05-readonly-zero-write-and-get-only", ro_ok,
        f"registryRows={read_only.get('registryRows')} methods={read_only.get('methods')} writeAttempts={len(attempts)} apiRequests={read_only.get('apiRequestCount')}")


def main() -> int:
    groups: dict[str, dict[str, dict[str, Any]]] = {"AC01": {}, "AC02": {}}
    errors: list[str] = []

    # 1. 交付物与静态源码约束
    required_files = [
        WEB / "HHVersionCompare.tsx", WEB / "app.tsx", WEB / "version.css", WEB / "build.mjs", WEB / "README.md",
        QUERY / "pom.xml", QUERY / "src" / "main" / "java" / "hh" / "query" / "interfaces" / "VersionQuery.java",
        QUERY / "src" / "test" / "java" / "hh" / "query" / "interfaces" / "VersionQueryTest.java",
        CHECK_DIR / "check.py", WORKBENCH,
    ]
    missing = [str(path.relative_to(ROOT)) for path in required_files if not path.is_file()]
    add(groups, "AC01", "V05-deliverables-present", not missing,
        "交付物齐全" if not missing else f"缺失={missing}")
    if missing:
        errors.append("missing deliverables: " + ", ".join(missing))

    tsx = (WEB / "HHVersionCompare.tsx").read_text(encoding="utf-8") if (WEB / "HHVersionCompare.tsx").is_file() else ""
    readme = (WEB / "README.md").read_text(encoding="utf-8") if (WEB / "README.md").is_file() else ""
    shell_pkg = (ROOT / "applications" / "sandbox-web" / "package.json").read_text(encoding="utf-8")
    frontend_ok = (
        "from 'react'" in tsx
        and "HHList" in tsx and "HHDetail" in tsx and "HHHistory" in tsx and "HHStatus" in tsx
        and "/v1/versions" in tsx and "/v1/versions/detail" in tsx and "/v1/versions/upgrades" in tsx
        and "/versions/detail" in tsx and "/versions/upgrades" in tsx
        and "React 19" in readme and "@ant-design/pro-components" in shell_pkg and '"react": "19.' in shell_pkg
    )
    add(groups, "AC01", "V05-frontend-react-antdpro-hh-template-reuse", frontend_ok,
        "React 19 + Ant Design Pro v6 与 HH 列表/详情/历史/状态模板复用，只读页路由与 API 入口齐全")

    # 只读源码：仅 GET、无写动作、无写接口/写路由
    method_values = [part.split("'")[0] for part in tsx.split("method: '")[1:]]
    static_readonly_ok = (
        method_values == ["GET"]
        and all(token not in tsx for token in ("method: 'POST'", "method: 'PUT'", "method: 'PATCH'", "method: 'DELETE'", "/v1/registry"))
        and all(word not in tsx for word in ("发布任务", "审批通过", "修改策略", "申请豁免", "执行回滚"))
        and "只读" in tsx
    )
    add(groups, "AC02", "V05-frontend-source-readonly-no-write", static_readonly_ok,
        f"fetch methods={method_values}；无发布/审批/改策略/豁免/回滚实现")

    # 2. Java 真实 Maven 测试
    maven_ok = False
    try:
        proc = run_command(maven_command(), timeout=600)
        maven_ok = proc.returncode == 0
        tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-10:])[:800]
        add(groups, "AC01", "V05-java-query-maven-tests-exit0", maven_ok, f"rc={proc.returncode} {tail}")
        if not maven_ok:
            errors.append(f"release/query maven test failed rc={proc.returncode}: {tail}")
    except Exception as exc:  # noqa: BLE001
        add(groups, "AC01", "V05-java-query-maven-tests-exit0", False, f"{type(exc).__name__}: {exc}")
        errors.append(f"maven exception: {exc}")
    java_passed, java_total = parse_surefire(groups, errors)
    if java_total > 0:
        add(groups, "AC02", "V05-java-query-tests-real", java_passed == java_total and java_total >= 8,
            f"release/query 真实单元测试 {java_passed}/{java_total} 通过")
        if java_passed != java_total or java_total < 8:
            errors.append(f"java tests insufficient or failing: {java_passed}/{java_total}")

    # 3. Java 只读查询响应入口
    java_cmd = java_command()
    response_ok = False
    response_detail = "java unavailable"
    if java_cmd:
        try:
            proc = run_command(java_cmd, timeout=120)
            text = (proc.stdout or "").strip()
            response_ok = proc.returncode == 0 and text.count("request_id") >= 3 and "items" in text and "batches" in text
            response_detail = f"rc={proc.returncode} bytes={len(text)} head={text[:300]}"
        except Exception as exc:  # noqa: BLE001
            response_detail = f"{type(exc).__name__}: {exc}"
    add(groups, "AC01", "V05-java-query-responses-json", response_ok, response_detail)
    if not response_ok:
        errors.append("java query responses main failed")

    # 4. 交付截图目录核对（release/web/screenshots/V05，三视口真实 PNG）
    shot_files = sorted(SHOTS.rglob("*.png")) if SHOTS.is_dir() else []
    delivered_problems: list[str] = []
    for path in shot_files:
        try:
            width, height = png_size(path.read_bytes())
        except ValueError:
            delivered_problems.append(f"{path.name}:not-png")
            continue
        if width < 300 or height < 200:
            delivered_problems.append(f"{path.relative_to(SHOTS)}:{width}x{height}")
    for vp_id, (width, height) in REQUIRED_VIEWPORTS.items():
        for state in REQUIRED_STATES:
            path = SHOTS / vp_id / f"{state}.png"
            if not path.is_file():
                delivered_problems.append(f"missing:{vp_id}/{state}.png")
            else:
                try:
                    w, h = png_size(path.read_bytes())
                    if (w, h) != (width, height):
                        delivered_problems.append(f"size:{vp_id}/{state}.png:{w}x{h}")
                except ValueError:
                    delivered_problems.append(f"invalid:{vp_id}/{state}.png")
    add(groups, "AC01", "V05-delivered-screenshots-valid",
        len(shot_files) >= len(REQUIRED_STATES) * len(REQUIRED_VIEWPORTS) and not delivered_problems,
        f"交付截图={len(shot_files)} problems={delivered_problems[:20]}")

    # 5. 真实浏览器工作台
    with tempfile.TemporaryDirectory(prefix="v05-check-") as tmp_dir:
        tmp = Path(tmp_dir)
        work_dir = tmp / "workbench"
        report_path = work_dir / "acceptance-report.json"
        try:
            proc = run_command([sys.executable, "-B", str(WORKBENCH), "--output", str(work_dir)], timeout=900)
            if proc.returncode != 0 or not report_path.is_file():
                tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-12:])[:800]
                add(groups, "AC01", "V05-workbench-ran-and-produced-report", False, f"rc={proc.returncode} {tail}")
                errors.append(f"workbench failed rc={proc.returncode}: {tail}")
                report: dict[str, Any] = {}
            else:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                add(groups, "AC01", "V05-workbench-ran-and-produced-report",
                    proc.returncode == 0 and report.get("ok") is True,
                    f"rc={proc.returncode} ok={report.get('ok')} total={report.get('total_passed')}/{report.get('total_cases')}")
                if not report.get("ok"):
                    errors.append(f"workbench report not ok: {report.get('errors')}")
                verify_report(groups, errors, report, work_dir)
        except Exception as exc:  # noqa: BLE001
            add(groups, "AC01", "V05-workbench-ran-and-produced-report", False, f"{type(exc).__name__}: {exc}")
            errors.append(f"workbench exception: {type(exc).__name__}: {exc}")

    for group, cases in groups.items():
        if not cases:
            add(groups, group, f"V05-{group}-tests-not-run", False, "该组无用例")
        if any(row["status"] != "passed" for row in cases.values()):
            errors.append(f"{group} has failed cases")
    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for row in cases.values() if row["status"] == "passed")
    ok = not errors and total > 0 and passed == total
    print(json.dumps({
        "task": "V05",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"V05 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
