#!/usr/bin/env python3
"""U11 验收统一工作台检查器。

真实运行隔离浏览器工作台、视觉放行门禁负例和上游 Vitest 回归，校验交付物与证据完整性；
任何必测项未执行、失败或报告/截图不一致均返回非零。
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import concurrent.futures
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
WORKBENCH = ROOT / "engineering" / "acceptance" / "ui" / "workbench.py"
APP_HTML = ROOT / "engineering" / "acceptance" / "ui" / "app.html"
README = ROOT / "engineering" / "acceptance" / "ui" / "README.md"
DESIGN_DOC = ROOT / "docs" / "design" / "U11-acceptance-workbench.md"
ISSUES_DOC = ROOT / "docs" / "design" / "U11-issues.md"
REVIEW_DOC = ROOT / "docs" / "design" / "U11-visual-review.md"
DESIGN_SHOTS = ROOT / "docs" / "design" / "screenshots" / "U11"
VITEST = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
DIRECTORY = ROOT / "platform" / "identity" / "web" / "directory"
AUTH_SDK = ROOT / "foundation" / "web" / "auth-sdk"
SANDBOX_WEB = ROOT / "applications" / "sandbox-web"
REQUIRED_VIEWPORTS = {
    "1440x900": (1440, 900),
    "1280x720": (1280, 720),
    "390x844": (390, 844),
}
REQUIRED_SCREENSHOTS = [
    "01-login", "02-admin-directory", "03-empty-collection", "04-error-200",
    "05-member-created-long-dept", "06-member-security", "07-member-admin-denied",
    "08-admin-dark", "09-account-security-dark", "10-grant-preview", "11-grant-applied",
    "12-member-admin-allowed", "13-grant-revoked", "14-member-revoked-denied", "15-audit-trace",
    "stability-1", "stability-2",
]
REQUIRED_ASSERTIONS = [
    "login_entry_redirect_and_config_version", "admin_login_enters_directory",
    "empty_collection_sample", "error_200_sample", "double_click_single_mutation",
    "long_department_sample", "create_button_reenabled", "ordinary_member_security_center",
    "member_admin_page_denied", "member_admin_api_denied_with_request_id",
    "admin_theme_dark_applied", "theme_consistent_personal_and_admin",
    "theme_dark_toggle_back_light", "grant_preview_added_one", "grant_apply_success",
    "member_switches_to_admin_allowed", "revoke_preview_removed_one", "revoke_apply_success",
    "revoked_old_tab_ui_denied", "revoked_old_tab_api_denied_consistent",
    "revoked_ui_keeps_security_center", "audit_trace_first_admin_grant_revoke_denied",
    "audit_trace_contains_all_events", "keyboard_focus_visible_traversal",
    "visual_duplicate_capture_stable", "browser_no_console_errors",
]
REQUIRED_A10_CASES = [
    "two_tabs_same_id_distinct_tenant_data", "tenant_switch_broadcast_and_context_version",
    "late_response_discarded_no_old_data", "old_form_submit_rejected_zero_write",
    "no_cross_tenant_write_or_display", "browser_no_console_errors",
]
REQUIRED_G02_CASES = [
    "same_artifact_digest_two_configs", "config_a_version_traceable",
    "config_b_version_traceable", "a-ext_config_rejected_no_login",
    "a-unknown_config_rejected_no_login", "network_records_captured",
]
REQUIRED_G03_CASES = [
    "preview_returns_diff_version_and_role_snapshot", "tampered_path_zero_write",
    "actor_change_zero_write", "expired_preview_zero_write",
    "concurrent_submit_single_success", "lost_receipt_retry_idempotent_single_effect",
    "resource_sync_never_auto_grants_roles",
]


def add(groups: dict[str, dict[str, dict[str, Any]]], group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def sha256_file(path: Path) -> str:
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


def evaluate_release_gate(review: Any) -> dict[str, Any]:
    """AC02 视觉放行门禁：缺基准审查、缺授权反例或存在未说明视觉差异一律拒绝。"""
    codes: list[str] = []
    if not isinstance(review, dict):
        return {"allowed": False, "codes": ["BASELINE_REVIEW_MISSING", "AUTH_NEGATIVE_MISSING", "VISUAL_EVIDENCE_MISSING"]}
    baseline = review.get("baselineReview")
    baseline_ok = (
        isinstance(baseline, dict)
        and baseline.get("status") in ("reviewed", "reviewed-fixture", "reviewed-candidate")
        and bool(str(baseline.get("reviewer") or "").strip())
        and bool(str(baseline.get("doc") or "").strip())
    )
    if not baseline_ok:
        codes.append("BASELINE_REVIEW_MISSING")
    negatives = review.get("authorizationNegatives")
    negatives_ok = (
        isinstance(negatives, dict)
        and negatives.get("passed") is True
        and isinstance(negatives.get("required"), list)
        and len(negatives.get("required") or []) >= 1
    )
    if not negatives_ok:
        codes.append("AUTH_NEGATIVE_MISSING")
    diffs = review.get("unexplainedVisualDiffs")
    if diffs is None or not isinstance(diffs, list):
        codes.append("VISUAL_EVIDENCE_MISSING")
    else:
        for item in diffs:
            if not isinstance(item, dict) or not str(item.get("explanation") or "").strip():
                codes.append("UNEXPLAINED_VISUAL_DIFF")
                break
    if not review.get("screenshotCount"):
        # 未携带截图数量时以稳定性审查状态判定证据完整性，避免空报告被放行。
        if baseline_ok and not review.get("visualDiffPolicy"):
            codes.append("VISUAL_EVIDENCE_MISSING")
    return {"allowed": not codes, "codes": codes}


def check_case_map(report_cases: dict[str, Any], group: str, required: list[str]) -> tuple[bool, str]:
    cases = report_cases.get(group) if isinstance(report_cases, dict) else None
    if not isinstance(cases, dict) or not cases:
        return False, f"{group} 无真实用例记录"
    missing = [name for name in required if cases.get(name, {}).get("status") != "passed"]
    failed = [name for name, row in cases.items() if not isinstance(row, dict) or row.get("status") != "passed"]
    ok = not missing and not failed
    detail = f"{group} 用例总数={len(cases)} 必测缺失/未通过={missing} 失败={failed[:5]}"
    return ok, detail


def check_workbench_report(groups: dict[str, dict[str, dict[str, Any]]], errors: list[str],
                           report: dict[str, Any], out_dir: Path) -> None:
    runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
    artifact = runtime.get("appArtifact") if isinstance(runtime.get("appArtifact"), dict) else {}
    runtime_ok = (
        report.get("task") == "U11" and report.get("ok") is True and not report.get("errors")
        and bool(str(runtime.get("chromiumVersion") or "").startswith("146."))
        and artifact.get("sha256") == sha256_file(APP_HTML)
        and Path(str(runtime.get("appArtifact", {}).get("path", ""))).name == "app.html"
    )
    add(groups, "AC01", "AC01-workbench-real-chromium-runtime", runtime_ok,
        f"ok={report.get('ok')} chromium={runtime.get('chromiumVersion')} artifact={artifact.get('sha256')} errors={report.get('errors')}")

    viewports = report.get("viewports") if isinstance(report.get("viewports"), list) else []
    vp_by_id = {str(item.get("id")): item for item in viewports if isinstance(item, dict)}
    vp_ok = set(vp_by_id) == set(REQUIRED_VIEWPORTS) and all(
        int(vp_by_id[vid].get("width", 0)) == w and int(vp_by_id[vid].get("height", 0)) == h
        for vid, (w, h) in REQUIRED_VIEWPORTS.items()
    )
    add(groups, "AC01", "AC01-three-viewports-executed", vp_ok, f"viewports={sorted(vp_by_id)}")

    assertion_problems: list[str] = []
    for vid in REQUIRED_VIEWPORTS:
        item = vp_by_id.get(vid, {})
        assertions = item.get("assertions") if isinstance(item.get("assertions"), dict) else {}
        for name in REQUIRED_ASSERTIONS:
            if assertions.get(name, {}).get("passed") is not True:
                assertion_problems.append(f"{vid}:{name}")
    add(groups, "AC01", "AC01-required-viewport-assertions-passed", not assertion_problems,
        "三视口必测断言全部通过" if not assertion_problems else f"未通过断言集={assertion_problems[:20]}")

    # 截图文件、PNG 尺寸、字节数与摘要逐项核对
    shots = report.get("screenshots") if isinstance(report.get("screenshots"), list) else []
    shot_problems: list[str] = []
    shot_by_id: dict[str, dict[str, Any]] = {}
    for entry in shots:
        if not isinstance(entry, dict):
            shot_problems.append("non-dict screenshot entry")
            continue
        rel = str(entry.get("path") or "")
        path = out_dir / rel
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
            shot_problems.append(f"digest-mismatch:{rel}")
        if width != int(entry.get("width", -1)) or height != int(entry.get("height", -1)):
            shot_problems.append(f"size-mismatch:{rel}")
        shot_by_id[str(entry.get("id"))] = entry
    for vid, (width, height) in REQUIRED_VIEWPORTS.items():
        for name in REQUIRED_SCREENSHOTS:
            key = f"{vid}-{name}"
            entry = shot_by_id.get(key)
            if not entry:
                shot_problems.append(f"missing-manifest:{key}")
            elif int(entry.get("width", 0)) != width or int(entry.get("height", 0)) != height:
                shot_problems.append(f"viewport-png-size:{key}:{entry.get('width')}x{entry.get('height')}")
    for prefix, expected in (
        ("a10-", ["a10-tenant-b", "a10-late-response-discarded", "a10-stale-form-rejected"]),
        ("g02-", ["g02-config-a", "g02-config-b", "g02-config-a-ext-rejected", "g02-config-a-unknown-rejected"]),
    ):
        for key in expected:
            if key not in shot_by_id:
                shot_problems.append(f"missing-manifest:{key}")
    min_shots = len(REQUIRED_SCREENSHOTS) * 3 + 7
    add(groups, "AC01", "AC01-screenshots-manifest-digest-and-size-verified",
        len(shots) >= min_shots and not shot_problems,
        f"screenshots={len(shots)} problems={shot_problems[:20]}")

    overflow_problems: list[str] = []
    for item in viewports:
        assertions = item.get("assertions") if isinstance(item.get("assertions"), dict) else {}
        for name, row in assertions.items():
            if str(name).startswith("overflow_") and (not isinstance(row, dict) or row.get("passed") is not True):
                overflow_problems.append(f"{item.get('id')}:{name}")
    add(groups, "AC01", "AC01-no-horizontal-overflow-all-states",
        bool(viewports) and not overflow_problems,
        "所有截图状态均无横向溢出" if not overflow_problems else f"溢出失败={overflow_problems}")

    keyboard_ok = bool(viewports) and all(
        isinstance(item.get("keyboard"), dict) and int(item["keyboard"].get("focusRingCount", 0)) >= 4
        for item in viewports
    )
    add(groups, "AC01", "AC01-keyboard-focus-ring-all-viewports", keyboard_ok,
        f"focusRingCounts={[item.get('keyboard', {}).get('focusRingCount') for item in viewports]}")

    # 场景报告的用例映射
    report_cases = report.get("cases") if isinstance(report.get("cases"), dict) else {}
    for group, required in (
        ("AC01", [
            "three_viewports_key_paths_executed", "all_viewports_no_horizontal_overflow",
            "all_viewports_keyboard_focus",
        ]),
        ("V3-A10", REQUIRED_A10_CASES),
        ("V3-G02", REQUIRED_G02_CASES),
        ("V3-G03", REQUIRED_G03_CASES),
    ):
        ok, detail = check_case_map(report_cases, group, required)
        if group == "AC01":
            # 合并工作台逐视口断言与汇总断言到同一个 AC01 组。
            for name, row in (report_cases.get("AC01") or {}).items():
                groups["AC01"][f"workbench:{name}"] = row
            add(groups, "AC01", "AC01-workbench-assertions-all-passed", ok, detail)
        else:
            for name, row in (report_cases.get(group) or {}).items():
                groups[group][f"workbench:{name}"] = row
            add(groups, group, f"{group}-required-browser-scenarios-passed", ok, detail)

    # AC02 视觉审查与放行门禁
    review = report.get("visualReview") if isinstance(report.get("visualReview"), dict) else {}
    add(groups, "AC02", "AC02-workbench-visual-review-present",
        review.get("baselineReview", {}).get("status") in ("reviewed", "reviewed-fixture", "reviewed-candidate")
        and review.get("authorizationNegatives", {}).get("passed") is True
        and review.get("unexplainedVisualDiffs") == [],
        f"baseline={review.get('baselineReview')} authNegativesPassed={review.get('authorizationNegatives', {}).get('passed')} diffs={review.get('unexplainedVisualDiffs')}")
    gate_input = dict(review)
    gate_input["screenshotCount"] = len(shots)
    valid_gate = evaluate_release_gate(gate_input)
    add(groups, "AC02", "AC02-release-gate-allows-complete-review", valid_gate["allowed"] and not valid_gate["codes"],
        f"allowed={valid_gate['allowed']} codes={valid_gate['codes']}")
    no_baseline = copy.deepcopy(gate_input)
    no_baseline.pop("baselineReview", None)
    gate_missing_baseline = evaluate_release_gate(no_baseline)
    add(groups, "AC02", "AC02-release-gate-rejects-missing-baseline-review",
        not gate_missing_baseline["allowed"] and "BASELINE_REVIEW_MISSING" in gate_missing_baseline["codes"],
        f"codes={gate_missing_baseline['codes']}")
    no_auth = copy.deepcopy(gate_input)
    no_auth["authorizationNegatives"] = {"passed": False, "required": []}
    gate_missing_auth = evaluate_release_gate(no_auth)
    add(groups, "AC02", "AC02-release-gate-rejects-missing-authorization-negatives",
        not gate_missing_auth["allowed"] and "AUTH_NEGATIVE_MISSING" in gate_missing_auth["codes"],
        f"codes={gate_missing_auth['codes']}")
    unexplained = copy.deepcopy(gate_input)
    unexplained["unexplainedVisualDiffs"] = [{"viewport": "1440x900", "explanation": ""}]
    gate_unexplained = evaluate_release_gate(unexplained)
    add(groups, "AC02", "AC02-release-gate-rejects-unexplained-visual-diff",
        not gate_unexplained["allowed"] and "UNEXPLAINED_VISUAL_DIFF" in gate_unexplained["codes"],
        f"codes={gate_unexplained['codes']}")


def parse_vitest_json(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    rows: list[dict[str, Any]] = []
    for suite in data.get("testResults", []):
        for case in suite.get("assertionResults", []):
            rows.append({
                "title": str(case.get("title") or "").strip(),
                "status": str(case.get("status") or ""),
                "file": str(suite.get("name") or ""),
            })
    return rows


def run_vitest_target(groups: dict[str, dict[str, dict[str, Any]]], errors: list[str], group: str,
                      cwd: Path, out: Path, label: str, extra: list[str], case_name: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    if not VITEST.is_file():
        add(groups, group, case_name, False, "缺少 applications/sandbox-web/node_modules/vitest/vitest.mjs")
        errors.append(f"{label}: missing vitest runner")
        return
    command = ["node", str(VITEST), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)] + extra
    try:
        proc = run_command(command, timeout=900, cwd=cwd)
    except Exception as exc:  # noqa: BLE001
        add(groups, group, case_name, False, f"Vitest 执行异常：{type(exc).__name__}: {exc}")
        errors.append(f"{label}: {exc}")
        return
    rows = parse_vitest_json(out)
    executed = [row for row in rows if row["status"] in ("passed", "failed")]
    passed = [row for row in executed if row["status"] == "passed"]
    failed = [row for row in executed if row["status"] != "passed"]
    ok = proc.returncode == 0 and len(passed) >= 1 and not failed
    tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-8:])[:500]
    add(groups, group, case_name, ok,
        f"{label}: rc={proc.returncode} passed={len(passed)} failed={len(failed)} titles={[r['title'] for r in executed][:4]} {tail if not ok else ''}".strip())
    for row in executed:
        groups[group][f"vitest:{label}:{row['title']}"] = {
            "status": "passed" if row["status"] == "passed" else "failed",
            "detail": f"{row['file']} / {row['title']}",
        }
    if not ok:
        errors.append(f"{label}: vitest rc={proc.returncode} passed={len(passed)} failed={len(failed)}")


def main() -> int:
    groups: dict[str, dict[str, dict[str, Any]]] = {key: {} for key in ("AC01", "AC02", "V3-A10", "V3-G02", "V3-G03")}
    errors: list[str] = []

    # 1. 交付物与文档
    required_files = [WORKBENCH, APP_HTML, README, DESIGN_DOC, ISSUES_DOC, REVIEW_DOC, Path(__file__).resolve()]
    missing = [str(path.relative_to(ROOT)) for path in required_files if not path.is_file()]
    readme_text = README.read_text(encoding="utf-8") if README.is_file() else ""
    design_text = DESIGN_DOC.read_text(encoding="utf-8") if DESIGN_DOC.is_file() else ""
    review_text = REVIEW_DOC.read_text(encoding="utf-8") if REVIEW_DOC.is_file() else ""
    docs_ok = (
        not missing
        and all(token in readme_text for token in ("workbench.py", "check.py", "隔离", "正式视觉基准", "限制"))
        and all(token in design_text for token in ("AC01", "AC02", "V3-A10", "V3-G02", "V3-G03", "验收", "限制"))
        and all(token in review_text for token in ("基准审查", "双次", "未说明", "正式视觉基准"))
    )
    add(groups, "AC01", "AC01-deliverables-and-docs-present", docs_ok,
        "交付物与说明齐全" if docs_ok else f"缺失={missing} 或文档关键字不完整")
    if missing:
        errors.append("missing deliverables: " + ", ".join(missing))

    # 2. 真实运行工作台（隔离 HTTP 夹具 + 真实 Chromium）
    with tempfile.TemporaryDirectory(prefix="u11-check-") as tmp_dir:
        tmp = Path(tmp_dir)
        report_dir = tmp / "workbench"
        report_path = report_dir / "acceptance-report.json"
        try:
            proc = run_command([sys.executable, "-B", str(WORKBENCH), "--output", str(report_dir)], timeout=1200)
            if not report_path.is_file():
                tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-12:])[:800]
                errors.append(f"workbench report missing rc={proc.returncode}: {tail}")
                add(groups, "AC01", "AC01-workbench-ran-and-produced-report", False, f"rc={proc.returncode} {tail}")
                report: dict[str, Any] = {}
            else:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                add(groups, "AC01", "AC01-workbench-ran-and-produced-report", proc.returncode == 0 and report.get("ok") is True,
                    f"rc={proc.returncode} ok={report.get('ok')} total={report.get('total_passed')}/{report.get('total_cases')}")
                if proc.returncode != 0 or report.get("ok") is not True:
                    errors.append(f"workbench not ok rc={proc.returncode} errors={report.get('errors')}")
                check_workbench_report(groups, errors, report, report_dir)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"workbench exception: {type(exc).__name__}: {exc}")
            add(groups, "AC01", "AC01-workbench-ran-and-produced-report", False, f"{type(exc).__name__}: {exc}")
            report = {}

        # 3. 交付的可视证据文件（docs/design/screenshots/U11）
        shot_files = sorted(DESIGN_SHOTS.rglob("*.png")) if DESIGN_SHOTS.is_dir() else []
        bad_shots: list[str] = []
        for path in shot_files:
            try:
                w, h = png_size(path.read_bytes())
                if w < 300 or h < 200:
                    bad_shots.append(f"{path.name}:{w}x{h}")
            except ValueError:
                bad_shots.append(f"{path.name}:not-png")
        add(groups, "AC01", "AC01-delivered-design-screenshots-valid",
            len(shot_files) >= 3 and not bad_shots,
            f"交付真实截图 {len(shot_files)} 张，无效={bad_shots}")
        if len(shot_files) < 3 or bad_shots:
            errors.append("design screenshots insufficient or invalid")

        # 4. 上游真实 Vitest 回归：V3-G03、V3-A10、V3-G02（四组独立定向回归并行执行）
        vitest_jobs = [
            ("V3-G03", DIRECTORY, tmp / "directory-v3g03.json",
             "directory-v3-g03", ["-t", "v3-g03"], "V3-G03-upstream-vitest-v3-g03"),
            ("V3-G03", DIRECTORY, tmp / "directory-ec331.json",
             "directory-ec331", ["-t", "ec331"], "V3-G03-upstream-vitest-lost-receipt"),
            ("V3-A10", AUTH_SDK, tmp / "auth-sdk-v3a10.json",
             "auth-sdk-v3a10", ["-t", "v3a10"], "V3-A10-upstream-vitest-v3a10"),
            ("V3-G02", SANDBOX_WEB, tmp / "sandbox-runtime-home.json",
             "sandbox-runtime-home", ["tests/runtime.test.ts", "tests/home.test.tsx"],
             "V3-G02-upstream-vitest-runtime-home"),
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(run_vitest_target, groups, errors, group, cwd, out, label, extra, case_name)
                for group, cwd, out, label, extra, case_name in vitest_jobs
            ]
            for future in futures:
                future.result()

        # 5. AC02 独立门禁静态校验（无报告时使用空输入验证拒绝能力）
        if not report:
            empty_gate = evaluate_release_gate({})
            add(groups, "AC02", "AC02-release-gate-fails-closed-without-report",
                not empty_gate["allowed"] and "BASELINE_REVIEW_MISSING" in empty_gate["codes"],
                f"codes={empty_gate['codes']}")

    # 6. 缺组保护：任何 required group 为空或存在失败均非零
    for group, cases in groups.items():
        if not cases:
            add(groups, group, group + "-tests-not-run", False, "该检查组无用例")
        if any(row["status"] != "passed" for row in cases.values()):
            errors.append(f"{group} has failed cases")

    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for row in cases.values() if row["status"] == "passed")
    ok = not errors and total > 0 and passed == total
    print(json.dumps({
        "task": "U11",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U11 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
