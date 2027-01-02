#!/usr/bin/env python3
"""U10 浏览器和视觉回归检查器。

在临时目录中真实运行：
- 候选采集（三轮稳定性、固定视口/字体/时区/时间、键盘与无横向溢出）；
- 候选 → 独立审批夹具 → 锁定 → 审定基准比较，校验实际/预期/差异图输出；
- 位置与行距测试副本漂移检出、缺失基准、阈值放宽拒绝、正式基准写入阻断。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
VISUAL_DIR = ROOT / "engineering" / "visual" / "scenarios"
ENGINE = VISUAL_DIR / "engine.py"
MATRIX_PATH = VISUAL_DIR / "matrix.json"
FIXTURE_PATH = VISUAL_DIR / "fixture.html"
README_PATH = VISUAL_DIR / "README.md"
NODE_TEST = ROOT / "applications" / "sandbox-web" / "tests" / "visual" / "visual-contract.test.mjs"
FORMAL_BASELINE_DIR = ROOT / "engineering" / "visual" / "baselines"


def add(groups: dict[str, dict], group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {
        "status": "passed" if ok else "failed",
        "detail": detail,
    }


def run_command(
    command: list[str],
    timeout: int = 900,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = {**os.environ, **env} if env else None
    return subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        timeout=timeout,
    )


def parse_engine(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            continue
    return {}


def error_codes(payload: dict[str, Any]) -> list[str]:
    codes = []
    for item in payload.get("errors") or []:
        if isinstance(item, dict) and item.get("code"):
            codes.append(str(item["code"]))
    return codes


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    groups: dict[str, dict] = {"AC01": {}, "AC02": {}}
    errors: list[str] = []

    # 1. 交付物与契约测试
    required = [MATRIX_PATH, FIXTURE_PATH, ENGINE, README_PATH, NODE_TEST, Path(__file__).resolve()]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    readme = README_PATH.read_text(encoding="utf-8") if README_PATH.is_file() else ""
    readme_ok = all(token in readme for token in ("candidate", "review", "lock", "baseline", "dynamicRegions"))
    add(
        groups,
        "AC01",
        "AC01-deliverables-and-docs-present",
        not missing and readme_ok,
        "交付物与流程说明齐全" if not missing and readme_ok else f"缺失或说明不全：{missing}",
    )

    node_proc = run_command(["node", "--test", str(NODE_TEST)], timeout=120)
    add(
        groups,
        "AC01",
        "AC01-node-contract-tests",
        node_proc.returncode == 0,
        f"node --test 退出码 {node_proc.returncode}",
    )

    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    required_states = {"normal", "empty", "loading", "error", "unauthorized", "conflict"}
    states = {item.get("state") for item in matrix.get("scenarios", [])}
    matrix_ok = (
        matrix.get("task") == "U10"
        and int(matrix.get("policy", {}).get("rounds", 0)) == 3
        and float(matrix.get("policy", {}).get("maxDiffRatio", 1)) == 0.0
        and int(matrix.get("policy", {}).get("perPixelTolerance", 1)) == 0
        and required_states <= states
        and len(matrix.get("syntheticSamples", {}).get("errorMessage", "")) == 200
        and any(item.get("interaction") == "double-click" for item in matrix.get("scenarios", []))
    )
    add(
        groups,
        "AC01",
        "AC01-matrix-and-samples",
        matrix_ok,
        "矩阵固定三轮/零阈值并覆盖全部状态与 200 字错误、双击样本" if matrix_ok else "矩阵契约不完整",
    )

    candidate_manifest: dict[str, Any] = {}
    baseline_manifest: dict[str, Any] = {}
    candidate_dir = Path()
    baseline_dir = Path()
    approval_path = Path()
    baseline_before = ""
    with tempfile.TemporaryDirectory(prefix="u10-check-") as tmp_dir:
        tmp = Path(tmp_dir)
        candidate_dir = tmp / "candidate"
        baseline_dir = tmp / "baseline"
        approval_path = tmp / "approval.json"
        compare_dir = tmp / "compare"

        # 2. 真实 Chromium 候选采集（三轮）
        try:
            candidate_proc = run_command(
                [sys.executable, "-B", str(ENGINE), "--mode", "candidate", "--output", str(candidate_dir)]
            )
            candidate_result = parse_engine(candidate_proc)
            candidate_manifest = json.loads(
                (candidate_dir / "candidate-manifest.json").read_text(encoding="utf-8")
            )
            captures = candidate_manifest.get("captures") or []
            captures_ok = (
                candidate_proc.returncode == 0
                and candidate_result.get("ok") is True
                and candidate_manifest.get("status") == "candidate"
                and candidate_manifest.get("formalBaseline") is False
                and candidate_manifest.get("rounds") == 3
                and candidate_manifest.get("totalCaptures") == 21
                and len(captures) == 21
                and all(
                    item.get("stableRounds") == 3
                    and len(item.get("roundHashes") or []) == 3
                    and len(set(item.get("roundHashes") or [])) == 1
                    and (candidate_dir / str(item.get("file") or "")).is_file()
                    and sha256_file(candidate_dir / str(item.get("file") or "")) == item.get("sha256")
                    for item in captures
                )
                and candidate_manifest.get("approval", {}).get("decision") == "pending"
            )
            add(
                groups,
                "AC01",
                "AC01-candidate-three-rounds-stable",
                captures_ok,
                f"候选 21 张 × 3 轮稳定，candidate={candidate_manifest.get('candidateVersion')}"
                if captures_ok
                else f"候选流程失败：rc={candidate_proc.returncode} {error_codes(candidate_result)}",
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"candidate failed: {exc}")
            captures = []
            add(groups, "AC01", "AC01-candidate-three-rounds-stable", False, f"候选流程异常：{exc}")

        # 3. 键盘、长文、空态、拒绝、无横向溢出、双击与动态区域探针
        viewports = {item["id"] for item in matrix.get("viewports", [])}
        seen_viewports = {item.get("viewport") for item in captures}
        probes_ok = bool(captures) and seen_viewports == viewports and all(
            item.get("probes", {}).get("overflow", {}).get("passed") is True
            and item.get("probes", {}).get("accessibleNames", {}).get("passed") is True
            and item.get("probes", {}).get("stateContract", {}).get("passed") is True
            and item.get("probes", {}).get("keyboard", {}).get("checked") is True
            and item.get("probes", {}).get("keyboard", {}).get("passed") is True
            for item in captures
        )
        captures_by_id = {(item.get("scenario"), item.get("viewport")): item for item in captures}
        double_ok = all(
            item.get("probes", {}).get("stateContract", {}).get("requestCount") == 1
            and item.get("probes", {}).get("stateContract", {}).get("primaryDisabled") is True
            for item in captures
            if item.get("scenario") == "double-click"
        ) and bool([item for item in captures if item.get("scenario") == "double-click"])
        error_ok = all(
            len(str(item.get("probes", {}).get("stateContract", {}).get("errorText") or "")) == 200
            for item in captures
            if item.get("scenario") == "error-200"
        ) and bool([item for item in captures if item.get("scenario") == "error-200"])
        probes_ok = probes_ok and double_ok and error_ok
        add(
            groups,
            "AC01",
            "AC01-viewports-keyboard-overflow-doubleclick",
            probes_ok,
            "三视口键盘焦点/无横向溢出/长文/空态/无权/冲突/200 字错误/双击防重全部通过"
            if probes_ok
            else "探针存在失败项",
        )

        region_expected = {item["id"]: len(item.get("dynamicRegions") or []) for item in matrix["scenarios"]}
        region_ok = bool(captures) and all(
            len(item.get("dynamicRegions") or []) == region_expected.get(item.get("scenario"), -1)
            for item in captures
        )
        loading_regions = [
            region
            for item in captures
            if item.get("scenario") == "loading"
            for region in (item.get("dynamicRegions") or [])
        ]
        region_ok = (
            region_ok
            and bool(loading_regions)
            and all(
                region.get("id") == "loading-progress"
                and region.get("mask") is True
                and isinstance(region.get("rect"), list)
                and len(region["rect"]) == 4
                and region["rect"][2] > 0
                and region["rect"][3] > 0
                for region in loading_regions
            )
        )
        add(
            groups,
            "AC01",
            "AC01-dynamic-regions-registered",
            region_ok,
            "动态区域逐项登记，loading-progress 在三视口均有可遮蔽矩形"
            if region_ok
            else "动态区域登记或矩形缺失",
        )

        # 4. 独立评审夹具 → 临时锁定基准
        locked_ok = False
        if candidate_manifest:
            try:
                approval = {
                    "schemaVersion": "hh-visual-approval/1.0",
                    "task": "U10",
                    "decision": "approved",
                    "reviewer": "独立视觉基准维护人（U10 本地验证夹具）",
                    "role": "visual-baseline-maintainer",
                    "approvedAt": "2027-01-01T12:00:00+08:00",
                    "candidateDigest": candidate_manifest["candidateDigest"],
                    "matrixDigest": candidate_manifest["matrixDigest"],
                    "thresholdDigest": candidate_manifest["thresholdDigest"],
                    "fixtureOnly": True,
                    "comment": "仅用于本地检查器验证候选-评审-锁定流程，不是正式签收或正式视觉基准",
                }
                approval_path.write_text(json.dumps(approval, ensure_ascii=False, indent=2), encoding="utf-8")
                lock_proc = run_command(
                    [
                        sys.executable,
                        "-B",
                        str(ENGINE),
                        "--mode",
                        "lock",
                        "--candidate",
                        str(candidate_dir),
                        "--approval",
                        str(approval_path),
                        "--output",
                        str(baseline_dir),
                    ]
                )
                lock_result = parse_engine(lock_proc)
                baseline_manifest_path = baseline_dir / "approved-manifest.json"
                if baseline_manifest_path.is_file():
                    baseline_manifest = json.loads(baseline_manifest_path.read_text(encoding="utf-8"))
                expected_files_ok = bool(baseline_manifest) and all(
                    (baseline_dir / str(item.get("file") or "")).is_file()
                    and sha256_file(baseline_dir / str(item.get("file") or "")) == item.get("sha256")
                    for item in baseline_manifest.get("captures") or []
                )
                locked_ok = (
                    lock_proc.returncode == 0
                    and lock_result.get("ok") is True
                    and baseline_manifest.get("status") == "locked"
                    and baseline_manifest.get("approval", {}).get("decision") == "approved"
                    and baseline_manifest.get("approval", {}).get("role") == "visual-baseline-maintainer"
                    and baseline_manifest.get("approval", {}).get("fixtureOnly") is True
                    and baseline_manifest.get("threshold") == {"maxDiffRatio": 0.0, "perPixelTolerance": 0}
                    and bool(baseline_manifest.get("baselineDigest"))
                    and len(baseline_manifest.get("captures") or []) == 21
                    and expected_files_ok
                )
                add(
                    groups,
                    "AC01",
                    "AC01-candidate-review-lock-flow",
                    locked_ok,
                    f"候选经审批夹具锁定为临时基准 {baseline_manifest.get('baselineVersion')}"
                    if locked_ok
                    else f"锁定流程失败：rc={lock_proc.returncode} {error_codes(lock_result)}",
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"lock failed: {exc}")
                add(groups, "AC01", "AC01-candidate-review-lock-flow", False, f"锁定流程异常：{exc}")
        else:
            add(groups, "AC01", "AC01-candidate-review-lock-flow", False, "候选清单缺失，无法锁定")

        # 5. 对审定基准比较：三轮结果与 actual/expected/diff 输出
        compare_summary: dict[str, Any] = {}
        if locked_ok:
            baseline_manifest_path = baseline_dir / "approved-manifest.json"
            baseline_before = sha256_file(baseline_manifest_path)
            compare_proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "compare",
                    "--baseline",
                    str(baseline_dir),
                    "--output",
                    str(compare_dir),
                ]
            )
            compare_summary = parse_engine(compare_proc)
            compare_captures = compare_summary.get("captures") or []
            compare_ok = (
                compare_proc.returncode == 0
                and compare_summary.get("ok") is True
                and compare_summary.get("totalCaptures") == 21
                and compare_summary.get("threshold") == {"maxDiffRatio": 0.0, "perPixelTolerance": 0}
                and len(compare_captures) == 21
                and all(
                    item.get("stableRounds") == 3
                    and len(set(item.get("roundHashes") or [])) == 1
                    and len(item.get("rounds") or []) == 3
                    and all(
                        metric.get("exceeded") is False
                        and metric.get("dimensionsMatch") is True
                        and float(metric.get("diffRatio", 1)) == 0.0
                        for metric in item.get("rounds") or []
                    )
                    for item in compare_captures
                )
            )
            add(
                groups,
                "AC01",
                "AC01-approved-baseline-compare-stable",
                compare_ok,
                f"审定临时基准比较三轮全部 0 差异，baseline={compare_summary.get('baselineVersion')}"
                if compare_ok
                else f"基准比较失败：rc={compare_proc.returncode} {error_codes(compare_summary)}",
            )
            outputs_ok = len(compare_captures) == 21 and all(
                (Path(str(item.get("files", {}).get("actual") or ""))).is_file()
                and (Path(str(item.get("files", {}).get("expected") or ""))).is_file()
                and (Path(str(item.get("files", {}).get("diff") or ""))).is_file()
                and Path(str(item.get("files", {}).get("diff") or "")).stat().st_size > 0
                and item.get("dynamicRegions") is not None
                for item in compare_captures
            )
            add(
                groups,
                "AC01",
                "AC01-actual-expected-diff-outputs",
                outputs_ok,
                "每个场景/视口均输出 actual.png、expected.png、diff.png 与动态区域登记"
                if outputs_ok
                else "实际图/预期图/差异图输出不完整",
            )
        else:
            add(groups, "AC01", "AC01-approved-baseline-compare-stable", False, "基准未锁定，跳过比较")
            add(groups, "AC01", "AC01-actual-expected-diff-outputs", False, "基准未锁定，未生成差异图")

        # 6. AC02 漂移反例、缺失基准、阈值放宽与正式基准保护
        fixture_source = FIXTURE_PATH.read_text(encoding="utf-8")

        def run_mutation(name: str, old: str, new: str) -> tuple[int, dict[str, Any], Path]:
            mutated = tmp / f"{name}.html"
            if old not in fixture_source:
                raise AssertionError(f"夹具缺少可变标记：{old}")
            mutated.write_text(fixture_source.replace(old, new, 1), encoding="utf-8")
            out_dir = tmp / f"compare-{name}"
            proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "compare",
                    "--fixture",
                    str(mutated),
                    "--baseline",
                    str(baseline_dir),
                    "--output",
                    str(out_dir),
                    "--rounds",
                    "1",
                ],
                # 两个漂移反例并行执行时各分一半 CPU 核数，避免过度争用影响截图稳定性。
                env={"HH_VISUAL_CONCURRENCY": str(max(1, (os.cpu_count() or 1) // 2))},
            )
            payload = parse_engine(proc)
            return proc.returncode, payload, out_dir

        if locked_ok:
            def safe_mutation(name: str, old: str, new: str) -> tuple[int, dict[str, Any], Path] | Exception:
                try:
                    return run_mutation(name, old, new)
                except Exception as exc:  # noqa: BLE001
                    return exc

            # 位置与行距两个漂移反例相互独立，各自使用独立夹具副本与输出目录，并行执行缩短等待。
            mutation_specs = {
                "position": ("--primary-offset-x: 0px;", "--primary-offset-x: 12px;"),
                "line-height": ("--fixture-line-height: 26px;", "--fixture-line-height: 34px;"),
            }
            with ThreadPoolExecutor(max_workers=2) as pool:
                mutation_futures = {
                    name: pool.submit(safe_mutation, name, old, new)
                    for name, (old, new) in mutation_specs.items()
                }
                mutation_results = {name: future.result() for name, future in mutation_futures.items()}

            try:
                position_result = mutation_results["position"]
                if isinstance(position_result, Exception):
                    raise position_result
                rc, payload, out_dir = position_result
                drift_errors = [item for item in payload.get("errors") or [] if item.get("code") == "DIFF_DETECTED"]
                diff_files_exist = bool(drift_errors) and all(
                    Path(str(item.get("diff") or "")).is_file()
                    and Path(str(item.get("actual") or "")).is_file()
                    and Path(str(item.get("expected") or "")).is_file()
                    for item in drift_errors
                )
                pos_ok = (
                    rc != 0
                    and payload.get("ok") is False
                    and bool(drift_errors)
                    and diff_files_exist
                    and any(int(item.get("changedPixels", 0)) > 0 and float(item.get("diffRatio", 0)) > 0 for item in drift_errors)
                )
                add(
                    groups,
                    "AC02",
                    "AC02-position-change-detected",
                    pos_ok,
                    f"主按钮位置偏移 12px 被检出，差异场景数 {len(drift_errors)}，差异图已输出"
                    if pos_ok
                    else f"位置漂移未按预期失败：rc={rc} errors={error_codes(payload)}",
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"position mutation failed: {exc}")
                add(groups, "AC02", "AC02-position-change-detected", False, f"位置漂移验证异常：{exc}")

            try:
                line_result = mutation_results["line-height"]
                if isinstance(line_result, Exception):
                    raise line_result
                rc, payload, out_dir = line_result
                drift_errors = [item for item in payload.get("errors") or [] if item.get("code") == "DIFF_DETECTED"]
                diff_files_exist = bool(drift_errors) and all(
                    Path(str(item.get("diff") or "")).is_file()
                    and Path(str(item.get("actual") or "")).is_file()
                    and Path(str(item.get("expected") or "")).is_file()
                    for item in drift_errors
                )
                line_ok = (
                    rc != 0
                    and payload.get("ok") is False
                    and bool(drift_errors)
                    and diff_files_exist
                    and any(int(item.get("changedPixels", 0)) > 0 and float(item.get("diffRatio", 0)) > 0 for item in drift_errors)
                )
                add(
                    groups,
                    "AC02",
                    "AC02-line-height-change-detected",
                    line_ok,
                    f"行距 26px→34px 被检出，差异场景数 {len(drift_errors)}，差异图已输出"
                    if line_ok
                    else f"行距漂移未按预期失败：rc={rc} errors={error_codes(payload)}",
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"line-height mutation failed: {exc}")
                add(groups, "AC02", "AC02-line-height-change-detected", False, f"行距漂移验证异常：{exc}")

            # 缺失基准
            missing_proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "compare",
                    "--baseline",
                    str(tmp / "missing-baseline"),
                    "--output",
                    str(tmp / "compare-missing"),
                ]
            )
            missing_payload = parse_engine(missing_proc)
            missing_ok = (
                missing_proc.returncode != 0
                and missing_payload.get("ok") is False
                and "BASELINE_MISSING" in error_codes(missing_payload)
            )
            add(
                groups,
                "AC02",
                "AC02-missing-baseline-fails",
                missing_ok,
                "缺失基准返回 BASELINE_MISSING 且非零退出" if missing_ok else f"缺失基准未阻断：{error_codes(missing_payload)}",
            )

            # 阈值放宽（候选/基准清单与矩阵两条路径）
            tampered_dir = tmp / "tampered-baseline"
            shutil.copytree(baseline_dir, tampered_dir)
            tampered_manifest_path = tampered_dir / "approved-manifest.json"
            tampered_manifest = json.loads(tampered_manifest_path.read_text(encoding="utf-8"))
            tampered_manifest["threshold"]["maxDiffRatio"] = 0.25
            tampered_manifest_path.write_text(
                json.dumps(tampered_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            relax_proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "compare",
                    "--baseline",
                    str(tampered_dir),
                    "--output",
                    str(tmp / "compare-relaxed"),
                ]
            )
            relax_payload = parse_engine(relax_proc)
            matrix_copy = tmp / "matrix-relaxed.json"
            relaxed_matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
            relaxed_matrix["policy"]["maxDiffRatio"] = 0.2
            matrix_copy.write_text(json.dumps(relaxed_matrix, ensure_ascii=False, indent=2), encoding="utf-8")
            matrix_relax_proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "compare",
                    "--matrix",
                    str(matrix_copy),
                    "--baseline",
                    str(baseline_dir),
                    "--output",
                    str(tmp / "compare-relaxed-matrix"),
                ]
            )
            matrix_relax_payload = parse_engine(matrix_relax_proc)
            threshold_ok = (
                relax_proc.returncode != 0
                and "THRESHOLD_RELAXED" in error_codes(relax_payload)
                and matrix_relax_proc.returncode != 0
                and "THRESHOLD_RELAXED" in error_codes(matrix_relax_payload)
            )
            add(
                groups,
                "AC02",
                "AC02-threshold-relaxation-rejected",
                threshold_ok,
                "基准清单与场景矩阵的阈值放宽均被拒绝" if threshold_ok else f"阈值放宽未阻断：{error_codes(relax_payload)} / {error_codes(matrix_relax_payload)}",
            )

            # 正式基准写入保护与基准不被自动改写
            formal_proc = run_command(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "--mode",
                    "lock",
                    "--candidate",
                    str(candidate_dir),
                    "--approval",
                    str(approval_path),
                    "--output",
                    str(FORMAL_BASELINE_DIR),
                ]
            )
            formal_payload = parse_engine(formal_proc)
            manifest_after = sha256_file(baseline_dir / "approved-manifest.json")
            guard_ok = (
                formal_proc.returncode != 0
                and "FORMAL_BASELINE_FORBIDDEN" in error_codes(formal_payload)
                and not FORMAL_BASELINE_DIR.exists()
                and manifest_after == baseline_before
            )
            add(
                groups,
                "AC02",
                "AC02-formal-baseline-write-blocked",
                guard_ok,
                "正式基准目录写入被阻断，且比较/漂移反例未改写临时基准" if guard_ok else "正式基准保护或不可变校验失败",
            )
        else:
            for case in (
                "AC02-position-change-detected",
                "AC02-line-height-change-detected",
                "AC02-missing-baseline-fails",
                "AC02-threshold-relaxation-rejected",
                "AC02-formal-baseline-write-blocked",
            ):
                add(groups, "AC02", case, False, "基准未锁定，无法执行反例")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for group in groups.values() for row in group.values() if row["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(
        json.dumps(
            {
                "task": "U10",
                "ok": ok,
                "groups": groups,
                "total_passed": passed,
                "total_cases": total,
                "errors": errors,
                "summary": f"U10 {passed}/{total}",
            },
            ensure_ascii=False,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
