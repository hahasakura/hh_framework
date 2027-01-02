#!/usr/bin/env python3
"""TASK-V07 检查器：验收版本中心首期四项能力。

组合本地离线双接入方端到端验收引擎、真实 Java 版本治理模块测试与
既有 V05 只读页面真实三视口 Chromium 工作台；仅输出脱敏合成证据。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED = ("AC01", "AC02", "V3-E06", "V3-D01", "V3-D02", "V3-D03", "V3-G08")
ENGINE_PATH = ROOT / "engineering/acceptance/version-center/version_e2e.py"
WORKBENCH = ROOT / "engineering/checks/V05/workbench.py"
JAVA_MODULES = ("contracts", "tracking", "compatibility", "receipts", "query")
REQUIRED_VIEWPORTS = {"1440x900": (1440, 900), "1280x720": (1280, 720), "390x844": (390, 844)}


def load_engine():
    spec = importlib.util.spec_from_file_location("hh_v07_acceptance", ENGINE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 V07 验收引擎")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_command(command: list[str], *, timeout: int = 600, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=str(cwd or ROOT), stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def maven_command(module: str) -> list[str]:
    pom = str(ROOT / "release" / module / "pom.xml")
    if os.name == "nt":
        return ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", pom, "clean", "test"]
    return ["sh", str(ROOT / "mvnw"), "-B", "-q", "-f", pom, "clean", "test"]


def surefire_counts(module: str) -> tuple[int, int, list[str]]:
    reports = ROOT / "release" / module / "target" / "surefire-reports"
    xmls = sorted(reports.glob("TEST-*.xml")) if reports.is_dir() else []
    total = 0
    passed = 0
    names: list[str] = []
    for xml in xmls:
        try:
            root = ET.parse(xml).getroot()
        except ET.ParseError:
            continue
        for case in root.findall("testcase"):
            total += 1
            ok = case.find("failure") is None and case.find("error") is None and case.find("skipped") is None
            passed += 1 if ok else 0
            names.append((case.attrib.get("name") or "").split("(")[0])
    return passed, total, names


def run_real_java_tests() -> tuple[bool, str]:
    started = time.monotonic()
    modules: dict[str, Any] = {}
    ok = True
    for module in JAVA_MODULES:
        rc = 1
        tail = ""
        try:
            proc = run_command(maven_command(module), timeout=600)
            rc = proc.returncode
            tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-8:])[:400]
        except Exception as exc:  # noqa: BLE001
            tail = f"{type(exc).__name__}: {exc}"[:400]
        passed, total, names = surefire_counts(module)
        module_ok = rc == 0 and total > 0 and passed == total
        modules[module] = {
            "rc": rc, "passed": passed, "total": total, "ok": module_ok,
            "tests": names[:8], "tail": tail if not module_ok else "",
        }
        if not module_ok:
            ok = False
    elapsed = round(time.monotonic() - started, 3)
    detail = json.dumps({
        "command": "mvnw -B -q -f release/<module>/pom.xml clean test",
        "modules": {name: {"rc": item["rc"], "passed": item["passed"], "total": item["total"], "ok": item["ok"]}
                    for name, item in modules.items()},
        "seconds": elapsed, "totalTests": sum(item["total"] for item in modules.values()),
    }, ensure_ascii=False, sort_keys=True)
    return ok, detail[:1000]


def run_real_browser() -> tuple[bool, str]:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="v07-check-") as tmp_dir:
        work_dir = Path(tmp_dir) / "workbench"
        report_path = work_dir / "acceptance-report.json"
        try:
            proc = run_command([sys.executable, "-B", str(WORKBENCH), "--output", str(work_dir)], timeout=900)
        except Exception as exc:  # noqa: BLE001
            return False, f"workbench exception: {type(exc).__name__}: {exc}"[:900]
        if proc.returncode != 0 or not report_path.is_file():
            tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-10:])[:700]
            return False, f"workbench failed rc={proc.returncode}: {tail}"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
        viewports = report.get("viewports") if isinstance(report.get("viewports"), list) else []
        vp_by_id = {str(item.get("id")): item for item in viewports if isinstance(item, dict)}
        vp_ok = set(vp_by_id) == set(REQUIRED_VIEWPORTS) and all(
            int(vp_by_id[vid].get("width", 0)) == w and int(vp_by_id[vid].get("height", 0)) == h
            for vid, (w, h) in REQUIRED_VIEWPORTS.items()
        )
        cases = report.get("cases") if isinstance(report.get("cases"), dict) else {}
        case_counts = {
            group: {
                "total": len(rows) if isinstance(rows, dict) else 0,
                "passed": sum(1 for row in (rows or {}).values()
                              if isinstance(row, dict) and row.get("status") == "passed"),
            }
            for group, rows in cases.items()
        }
        shots = report.get("screenshots") if isinstance(report.get("screenshots"), list) else []
        shot_ok = len(shots) > 0
        for entry in shots:
            rel = str(entry.get("path") or "") if isinstance(entry, dict) else ""
            path = work_dir / rel
            if not path.is_file():
                shot_ok = False
                break
            data = path.read_bytes()
            if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
                shot_ok = False
                break
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
            if int(entry.get("width", width)) != width or int(entry.get("height", height)) != height:
                shot_ok = False
                break
        chromium_version = str(runtime.get("chromiumVersion") or "")
        chromium_major = int(chromium_version.split(".")[0]) if chromium_version.split(".")[0].isdigit() else 0
        ok = (
            report.get("task") == "V05" and report.get("ok") is True and not report.get("errors")
            and chromium_major >= 146
            and runtime.get("buildOutputPresent") is True and vp_ok and shot_ok
            and all(item["total"] > 0 and item["passed"] == item["total"] for item in case_counts.values())
            and {"AC01", "AC02"} <= set(case_counts)
        )
        detail = json.dumps({
            "reportTask": report.get("task"), "ok": report.get("ok"),
            "chromiumVersion": runtime.get("chromiumVersion"),
            "buildOutputPresent": runtime.get("buildOutputPresent"),
            "viewports": sorted(vp_by_id), "cases": case_counts,
            "screenshotCount": len(shots), "screenshotsValid": shot_ok,
            "errors": report.get("errors") or [], "seconds": round(time.monotonic() - started, 3),
            "command": "python -B engineering/checks/V05/workbench.py --output <tmp>/workbench",
        }, ensure_ascii=False, sort_keys=True)
        return ok, detail[:1000]


def run_all() -> dict[str, Any]:
    engine = load_engine()
    output = engine.run_all(ROOT)
    raw_groups = output.get("groups") if isinstance(output.get("groups"), dict) else {}
    groups: dict[str, dict[str, dict[str, Any]]] = {key: {} for key in REQUIRED}
    for key in REQUIRED:
        raw_cases = raw_groups.get(key) if isinstance(raw_groups.get(key), dict) else {}
        for name, row in raw_cases.items():
            if isinstance(row, dict):
                groups[key][name] = {
                    "status": "passed" if row.get("status") == "passed" else "failed",
                    "detail": str(row.get("detail", ""))[:1000],
                }
            else:
                groups[key][name] = {"status": "failed", "detail": str(row)[:1000]}
        if not groups[key]:
            groups[key]["V07-no-cases"] = {"status": "failed", "detail": "该必需检查组未执行任何用例"}

    java_ok, java_detail = run_real_java_tests()
    groups["V3-E06"]["real-java-governance-module-tests"] = {
        "status": "passed" if java_ok else "failed", "detail": java_detail,
    }
    browser_ok, browser_detail = run_real_browser()
    groups["AC01"]["real-chromium-readonly-page-three-viewports"] = {
        "status": "passed" if browser_ok else "failed", "detail": browser_detail,
    }

    errors: list[str] = []
    for key in REQUIRED:
        for name, row in groups[key].items():
            if row["status"] != "passed":
                errors.append(f"{key}/{name}: {row['detail'][:300]}")
    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for row in cases.values() if row["status"] == "passed")
    ok = not errors and total > 0 and passed == total
    return {
        "task": "V07",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"V07 {passed}/{total}",
    }


def main() -> int:
    payload = run_all()
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
