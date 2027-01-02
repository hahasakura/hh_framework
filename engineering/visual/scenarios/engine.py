#!/usr/bin/env python3
"""U10 浏览器与视觉回归引擎。

职责：
- 固定 Chromium、字体、时区、视口、合成数据与时间，连续采集多轮截图并校验稳定性；
- 校验键盘焦点、可访问名称、长文/空态/拒绝状态、无横向溢出与双击防重；
- 提供 candidate → review → lock → compare 流程，输出实际图、预期图与差异图；
- 拒绝写入正式视觉基准目录，拒绝自动放宽阈值，缺失基准或漂移时非零退出。

本引擎只服务本地复核与候选差异生成，不修改 CI、正式基准或签批登记。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

# numpy、PIL 与 playwright 在真正需要时再导入，避免 lock 与参数校验失败等
# 不触碰浏览器的调用也承担数百毫秒的模块加载成本。
ROOT = Path(__file__).resolve().parents[3]
SCENARIO_DIR = Path(__file__).resolve().parent
DEFAULT_MATRIX = SCENARIO_DIR / "matrix.json"
DEFAULT_FIXTURE = SCENARIO_DIR / "fixture.html"
FORMAL_BASELINE_DIR = (ROOT / "engineering" / "visual" / "baselines").resolve()
TMP_ROOT = (ROOT / ".hh-tmp").resolve()

# 正式阈值冻结在实现中：任何放宽都会在引擎入口直接拒绝。
FROZEN_THRESHOLD = {"maxDiffRatio": 0.0, "perPixelTolerance": 0}
REQUIRED_STATES = {"normal", "empty", "loading", "error", "unauthorized", "conflict"}
REQUIRED_VIEWPORTS = [(1440, 900), (1280, 720), (390, 844)]
APPROVAL_ROLE = "visual-baseline-maintainer"
SUPPORTED_MODES = ("candidate", "lock", "compare")


class VisualError(Exception):
    """携带稳定错误码的视觉回归错误。"""

    def __init__(self, code: str, message: str, detail: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def sha256_bytes(data: bytes) -> str:
    return __import__("hashlib").sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = __import__("hashlib").sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(payload.encode("utf-8"))


def load_json(path: Path, code: str) -> Any:
    if not path.is_file():
        raise VisualError(code, f"缺少 JSON 文件：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VisualError(code, f"无法解析 JSON：{path}：{exc}") from exc


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def guard_output(path: Path) -> Path:
    """禁止把候选/锁定/比较结果写入正式基准或仓库源码目录。"""
    resolved = path.resolve()
    if resolved == FORMAL_BASELINE_DIR or is_relative_to(resolved, FORMAL_BASELINE_DIR):
        raise VisualError(
            "FORMAL_BASELINE_FORBIDDEN",
            "测试任务不得写入正式视觉基准目录；正式基准只能由独立维护人走受保护变更确认。",
        )
    if is_relative_to(resolved, ROOT) and not is_relative_to(resolved, TMP_ROOT):
        raise VisualError(
            "OUTPUT_FORBIDDEN",
            "视觉回归产物只能写入 .hh-tmp/ 或仓库外临时目录，禁止污染源码树。",
        )
    return resolved


def threshold_digest() -> str:
    return canonical_digest(FROZEN_THRESHOLD)


def validate_threshold(value: Any, code_prefix: str = "THRESHOLD") -> None:
    if not isinstance(value, dict):
        raise VisualError(f"{code_prefix}_INVALID", "阈值必须是包含 maxDiffRatio 与 perPixelTolerance 的对象。")
    try:
        ratio = float(value.get("maxDiffRatio"))
        tolerance = int(value.get("perPixelTolerance"))
    except (TypeError, ValueError) as exc:
        raise VisualError(f"{code_prefix}_INVALID", "阈值字段格式非法。") from exc
    actual = {"maxDiffRatio": ratio, "perPixelTolerance": tolerance}
    if actual == FROZEN_THRESHOLD:
        return
    relaxed = ratio > FROZEN_THRESHOLD["maxDiffRatio"] or tolerance > FROZEN_THRESHOLD["perPixelTolerance"]
    if relaxed:
        raise VisualError(
            "THRESHOLD_RELAXED",
            "禁止自动放宽视觉回归阈值；如需调整必须走独立审批并重新锁定基准。",
            {"expected": FROZEN_THRESHOLD, "actual": actual},
        )
    raise VisualError(
        f"{code_prefix}_MODIFIED",
        "视觉回归阈值被修改；不得由测试任务更新正式阈值。",
        {"expected": FROZEN_THRESHOLD, "actual": actual},
    )


def load_matrix(path: Path) -> dict[str, Any]:
    matrix = load_json(path, "MATRIX_MISSING")
    if not isinstance(matrix, dict):
        raise VisualError("MATRIX_INVALID", "矩阵必须是 JSON 对象。")
    if matrix.get("schemaVersion") != "hh-visual-matrix/1.0" or matrix.get("task") != "U10":
        raise VisualError("MATRIX_INVALID", "矩阵版本或任务标识不正确。")
    env = matrix.get("environment")
    if not isinstance(env, dict):
        raise VisualError("MATRIX_INVALID", "缺少 environment 配置。")
    for key in ("browser", "browserVersion", "locale", "timezone", "fixedTime", "fontFamilies"):
        if not env.get(key):
            raise VisualError("ENVIRONMENT_UNPINNED", f"固定环境缺少字段：{key}")
    if env.get("browser") != "chromium":
        raise VisualError("ENVIRONMENT_UNPINNED", "仅允许固定 Chromium 浏览器。")
    if env.get("timezone") != "Asia/Shanghai" or env.get("locale") != "zh-CN":
        raise VisualError("ENVIRONMENT_UNPINNED", "时区与语言必须固定为 Asia/Shanghai / zh-CN。")
    policy = matrix.get("policy")
    if not isinstance(policy, dict):
        raise VisualError("MATRIX_INVALID", "缺少 policy 配置。")
    validate_threshold(
        {"maxDiffRatio": policy.get("maxDiffRatio"), "perPixelTolerance": policy.get("perPixelTolerance")},
        "MATRIX_THRESHOLD",
    )
    if int(policy.get("rounds", 0)) < 3:
        raise VisualError("ROUNDS_TOO_FEW", "视觉稳定性至少需要连续三轮。")
    if policy.get("allowBaselineAutoUpdate") is not False:
        raise VisualError("BASELINE_AUTO_UPDATE_FORBIDDEN", "禁止自动更新视觉基准。")
    if policy.get("writesCi") is not False or policy.get("writesFormalBaseline") is not False:
        raise VisualError("WRITE_POLICY_VIOLATION", "U10 不得写 CI 或正式视觉基准。")
    viewports = matrix.get("viewports")
    if not isinstance(viewports, list) or len(viewports) < 3:
        raise VisualError("VIEWPORT_INCOMPLETE", "至少需要三个视口。")
    seen_viewports = []
    for item in viewports:
        if not isinstance(item, dict) or not item.get("id"):
            raise VisualError("VIEWPORT_INVALID", "视口配置非法。")
        seen_viewports.append((int(item.get("width", 0)), int(item.get("height", 0))))
    if seen_viewports != REQUIRED_VIEWPORTS:
        raise VisualError("VIEWPORT_INCOMPLETE", "固定视口必须为 1440×900、1280×720、390×844。")
    scenarios = matrix.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise VisualError("MATRIX_INVALID", "缺少场景列表。")
    states = set()
    ids = set()
    has_double_click = False
    for scenario in scenarios:
        if not isinstance(scenario, dict) or not scenario.get("id"):
            raise VisualError("MATRIX_INVALID", "场景缺少 id。")
        if scenario["id"] in ids:
            raise VisualError("MATRIX_INVALID", f"场景 id 重复：{scenario['id']}")
        ids.add(scenario["id"])
        states.add(scenario.get("state"))
        if scenario.get("interaction") == "double-click":
            has_double_click = True
        regions = scenario.get("dynamicRegions")
        if not isinstance(regions, list):
            raise VisualError("DYNAMIC_REGION_UNREGISTERED", f"场景 {scenario['id']} 缺少 dynamicRegions 登记。")
        for region in regions:
            if not isinstance(region, dict) or not region.get("id") or not region.get("selector") or not region.get("reason"):
                raise VisualError("DYNAMIC_REGION_UNREGISTERED", f"场景 {scenario['id']} 的动态区域登记不完整。")
    if not REQUIRED_STATES <= states:
        raise VisualError("STATE_COVERAGE_INCOMPLETE", "场景必须覆盖正常、空、加载、错误、无权、冲突。")
    if not has_double_click:
        raise VisualError("SAMPLE_COVERAGE_INCOMPLETE", "缺少双击防重场景。")
    samples = matrix.get("syntheticSamples") or {}
    error_message = samples.get("errorMessage") or ""
    if len(error_message) != 200 or int(samples.get("errorMessageLength", 0)) != 200:
        raise VisualError("ERROR_MESSAGE_LENGTH_INVALID", "错误文案必须严格为 200 字。")
    if len(str(samples.get("longDepartmentName") or "")) < 20:
        raise VisualError("LONG_DEPARTMENT_MISSING", "缺少长部门名合成样本。")
    return matrix


def resolve_browser() -> str:
    candidates = [
        os.environ.get("HH_CHROMIUM_EXECUTABLE", ""),
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
        shutil.which("google-chrome") or "",
        shutil.which("google-chrome-stable") or "",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise VisualError("BROWSER_UNAVAILABLE", "未找到可执行的 Chromium 浏览器。")


def fixed_clock_script(fixed_time: str) -> str:
    return f"""
    (() => {{
      const fixed = Date.parse({json.dumps(fixed_time)});
      const RealDate = Date;
      class FixedDate extends RealDate {{
        constructor(...args) {{
          if (args.length === 0) {{ super(fixed); }} else {{ super(...args); }}
        }}
        static now() {{ return fixed; }}
      }}
      FixedDate.parse = RealDate.parse;
      FixedDate.UTC = RealDate.UTC;
      window.Date = FixedDate;
    }})();
    """


def check_environment(matrix: dict[str, Any], browser_version: str) -> dict[str, Any]:
    env = matrix["environment"]
    expected = str(env["browserVersion"]).strip()
    actual = str(browser_version).strip()
    if actual != expected:
        raise VisualError(
            "ENVIRONMENT_MISMATCH",
            f"Chromium 版本不一致：要求 {expected}，实际 {actual}。",
        )
    return {
        "browser": env["browser"],
        "browserVersion": actual,
        "locale": env["locale"],
        "timezone": env["timezone"],
        "colorScheme": env.get("colorScheme"),
        "reducedMotion": env.get("reducedMotion"),
        "deviceScaleFactor": int(env.get("deviceScaleFactor", 1)),
        "fixedTime": env["fixedTime"],
        "fixedDisplayTime": env.get("fixedDisplayTime"),
        "fontFamilies": list(env["fontFamilies"]),
    }


async def collect_probes(
    page: Any,
    scenario: dict[str, Any],
    samples: dict[str, Any],
    expected_display_time: str,
    run_keyboard: bool,
) -> dict[str, Any]:
    """收集溢出、可访问名称、状态契约、键盘焦点与双击防重探针。"""
    overflow = await page.evaluate(
        """() => ({
          innerWidth: window.innerWidth,
          innerHeight: window.innerHeight,
          docScrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body.scrollWidth,
          docScrollHeight: document.documentElement.scrollHeight
        })"""
    )
    overflow_ok = (
        int(overflow["docScrollWidth"]) <= int(overflow["innerWidth"])
        and int(overflow["bodyScrollWidth"]) <= int(overflow["innerWidth"])
    )

    accessible = await page.evaluate(
        """() => {
          const buttons = [...document.querySelectorAll('button')].filter((el) => !el.hidden);
          const links = [...document.querySelectorAll('a')].filter((el) => !el.hidden);
          const inputs = [...document.querySelectorAll('input')].filter((el) => !el.hidden);
          const name = (el) => (
            el.getAttribute('aria-label')
            || (el.innerText || '').trim()
            || el.getAttribute('title')
            || ''
          );
          return {
            buttons: buttons.map((el) => ({ name: name(el), disabled: !!el.disabled })),
            links: links.map((el) => ({ name: name(el) })),
            inputs: inputs.map((el) => ({ name: name(el) })),
          };
        }"""
    )
    total_controls = len(accessible["buttons"]) + len(accessible["links"]) + len(accessible["inputs"])
    names_ok = (
        total_controls > 0
        and all(bool(item["name"]) for item in accessible["buttons"])
        and all(bool(item["name"]) for item in accessible["links"])
        and all(bool(item["name"]) for item in accessible["inputs"])
    )

    state_probe = await page.evaluate(
        """() => ({
          scenario: document.documentElement.dataset.scenario || '',
          fixedTime: document.querySelector('[data-fixed-time]')?.textContent || '',
          errorText: document.querySelector('[data-error-message]')?.textContent || '',
          errorLength: document.querySelector('[data-error-message]')?.dataset.errorLength || '',
          busy: document.querySelector('[data-state-panel], #state-panel')?.getAttribute('aria-busy') || '',
          alertText: document.querySelector('#state-panel [role="alert"]')?.textContent || '',
          emptyText: document.querySelector('.empty-desc')?.textContent || '',
          primaryHidden: !!document.querySelector('#primary-action')?.hidden,
          requestCount: Number(window.__hhRequestCount || 0),
          primaryDisabled: !!document.querySelector('#primary-action')?.disabled
        })"""
    )
    state_ok = state_probe["fixedTime"] == expected_display_time
    state = scenario.get("state")
    if state == "normal":
        state_ok = state_ok and state_probe["errorLength"] == ""
        if scenario.get("interaction") == "double-click":
            state_ok = state_ok and state_probe["requestCount"] == 1 and state_probe["primaryDisabled"]
        else:
            state_ok = state_ok and state_probe["requestCount"] == 0 and not state_probe["primaryDisabled"]
    elif state == "empty":
        state_ok = state_ok and samples.get("emptyCollection", "") in state_probe["emptyText"]
    elif state == "loading":
        state_ok = state_ok and state_probe["busy"] == "true"
    elif state == "error":
        state_ok = (
            state_ok
            and len(state_probe["errorText"]) == 200
            and state_probe["errorLength"] == "200"
            and state_probe["errorText"] == samples.get("errorMessage")
        )
    elif state == "unauthorized":
        state_ok = state_ok and "无权访问" in state_probe["alertText"] and state_probe["primaryHidden"]
    elif state == "conflict":
        state_ok = state_ok and "数据冲突" in state_probe["alertText"]

    keyboard_probe: dict[str, Any] = {"checked": False, "passed": True, "stops": []}
    if run_keyboard:
        keyboard_probe["checked"] = True
        await page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")
        stops = []
        for _ in range(6):
            await page.keyboard.press("Tab")
            focused = await page.evaluate(
                """() => {
                  const el = document.activeElement;
                  if (!el || el === document.body) return null;
                  const style = window.getComputedStyle(el);
                  const outlineWidth = parseFloat(style.outlineWidth || '0');
                  const hasOutline = style.outlineStyle !== 'none' && style.outlineStyle !== '' && outlineWidth >= 2;
                  const hasShadow = !!style.boxShadow && style.boxShadow !== 'none';
                  return {
                    tag: el.tagName,
                    name: el.getAttribute('aria-label') || (el.innerText || '').trim() || el.getAttribute('href') || '',
                    outlineWidth,
                    outlineStyle: style.outlineStyle,
                    boxShadow: style.boxShadow,
                    visibleIndicator: hasOutline || hasShadow
                  };
                }"""
            )
            if focused:
                stops.append(focused)
        unique_stops = []
        seen = set()
        for stop in stops:
            key = (stop["tag"], stop["name"])
            if key not in seen:
                seen.add(key)
                unique_stops.append(stop)
        keyboard_probe["stops"] = unique_stops
        keyboard_probe["passed"] = len(unique_stops) >= 2 and all(stop["visibleIndicator"] for stop in unique_stops)

    return {
        "overflow": dict(overflow, passed=overflow_ok),
        "accessibleNames": {"passed": names_ok, **accessible},
        "stateContract": {"passed": state_ok, "state": state, **state_probe},
        "keyboard": keyboard_probe,
    }


async def resolve_dynamic_regions(page: Any, scenario: dict[str, Any]) -> list[dict[str, Any]]:
    resolved = []
    for region in scenario.get("dynamicRegions") or []:
        locator = page.locator(region["selector"])
        if await locator.count() != 1:
            raise VisualError(
                "DYNAMIC_REGION_MISSING",
                f"场景 {scenario['id']} 的动态区域选择器未唯一匹配：{region['selector']}",
            )
        box = await locator.bounding_box()
        if not box or box.get("width", 0) <= 0 or box.get("height", 0) <= 0:
            raise VisualError(
                "DYNAMIC_REGION_MISSING",
                f"场景 {scenario['id']} 的动态区域不可见：{region['selector']}",
            )
        rect = [
            max(0, int(round(box["x"]))),
            max(0, int(round(box["y"]))),
            max(1, int(round(box["width"]))),
            max(1, int(round(box["height"]))),
        ]
        resolved.append(
            {
                "id": region["id"],
                "selector": region["selector"],
                "reason": region["reason"],
                "mask": bool(region.get("mask", True)),
                "rect": rect,
            }
        )
    return resolved


async def capture_once(
    browser: Any,
    matrix: dict[str, Any],
    scenario: dict[str, Any],
    viewport: dict[str, Any],
    fixture_path: Path,
    screenshot_path: Path,
    first_round: bool,
) -> tuple[dict[str, Any], list[str]]:
    """在隔离页面中采集一张固定环境截图；仅首轮运行探针与动态区域解析。"""
    env = matrix["environment"]
    samples = matrix["syntheticSamples"]
    context = await browser.new_context(
        viewport={"width": int(viewport["width"]), "height": int(viewport["height"])},
        locale=env["locale"],
        timezone_id=env["timezone"],
        color_scheme=env.get("colorScheme", "light"),
        reduced_motion=env.get("reducedMotion", "reduce"),
        device_scale_factor=int(env.get("deviceScaleFactor", 1)),
    )
    await context.add_init_script(fixed_clock_script(env["fixedTime"]))
    page = await context.new_page()
    probes: dict[str, Any] = {}
    resolved_regions: list[dict[str, Any]] = []
    try:
        url = fixture_path.resolve().as_uri() + f"?scenario={scenario['id']}&fixed={env['fixedTime']}"
        await page.goto(url, wait_until="load", timeout=30000)
        await page.wait_for_function("document.documentElement.dataset.fixtureReady === 'true'", timeout=15000)
        await page.evaluate("async () => { await document.fonts.ready; return true; }")
        # 字体就绪后再等两帧完成栅格化与首屏稳定，并保留 80ms 固定缓冲；实测去掉固定等待
        # 会在并发采集时偶发圆角抗锯齿 ±1 抖动（UNSTABLE_CAPTURE），可用 HH_VISUAL_SETTLE_MS 调整。
        await page.evaluate("() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        settle_ms = int(os.environ.get("HH_VISUAL_SETTLE_MS", "80"))
        if settle_ms > 0:
            await page.wait_for_timeout(settle_ms)

        if scenario.get("interaction") == "double-click":
            # 模拟用户连续双击主按钮，验证写入防连点只产生一次提交。
            await page.locator("#primary-action").dblclick(timeout=10000)
            await page.mouse.move(0, 0)
            await page.wait_for_function("window.__hhRequestCount === 1", timeout=5000)
            # 鼠标双击后主动移除焦点，避免浏览器对禁用按钮焦点态的光栅化差异。
            await page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")

        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(screenshot_path), full_page=False)
        if first_round:
            # 后续轮次只校验截图摘要稳定，探针与动态区域结果与首轮一致，无需重复采集。
            resolved_regions = await resolve_dynamic_regions(page, scenario)
            probes = await collect_probes(page, scenario, samples, str(env.get("fixedDisplayTime") or ""), True)
    finally:
        await context.close()

    probe_errors: list[str] = []
    if first_round:
        if not probes["overflow"]["passed"]:
            probe_errors.append(f"{scenario['id']}@{viewport['id']} 页面出现横向溢出")
        if not probes["accessibleNames"]["passed"]:
            probe_errors.append(f"{scenario['id']}@{viewport['id']} 存在缺少可访问名称的控件")
        if not probes["stateContract"]["passed"]:
            probe_errors.append(f"{scenario['id']}@{viewport['id']} 状态契约不符")
        if probes["keyboard"]["checked"] and not probes["keyboard"]["passed"]:
            probe_errors.append(f"{scenario['id']}@{viewport['id']} 键盘焦点指示不足")
    return {"probes": probes, "dynamicRegions": resolved_regions}, probe_errors


def capture_concurrency() -> int:
    """采集并发度：默认按 CPU 核数限制在 1-4，可用 HH_VISUAL_CONCURRENCY 覆盖。"""
    raw = os.environ.get("HH_VISUAL_CONCURRENCY", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value >= 1:
            return min(value, 16)
    return max(1, min(4, os.cpu_count() or 1))


async def _capture_pair(
    browser: Any,
    matrix: dict[str, Any],
    scenario: dict[str, Any],
    viewport: dict[str, Any],
    fixture_path: Path,
    round_dir: Path,
    rounds: int,
) -> tuple[dict[str, Any], list[str]]:
    """采集单个场景×视口的全部轮次，并校验同环境连续多轮摘要一致。"""
    hashes: list[str] = []
    round_paths: list[Path] = []
    first_meta: dict[str, Any] = {}
    probe_errors: list[str] = []
    for index in range(1, rounds + 1):
        path = round_dir / scenario["id"] / viewport["id"] / f"round-{index}.png"
        meta, errors = await capture_once(
            browser,
            matrix,
            scenario,
            viewport,
            fixture_path,
            path,
            first_round=(index == 1),
        )
        probe_errors.extend(errors)
        if index == 1:
            first_meta = meta
        hashes.append(sha256_file(path))
        round_paths.append(path)
    if len(set(hashes)) != 1:
        raise VisualError(
            "UNSTABLE_CAPTURE",
            f"同环境连续 {rounds} 轮截图不稳定：{scenario['id']}@{viewport['id']}",
            {"roundHashes": hashes},
        )
    return (
        {
            "scenario": scenario["id"],
            "state": scenario.get("state"),
            "interaction": scenario.get("interaction"),
            "viewport": viewport["id"],
            "width": int(viewport["width"]),
            "height": int(viewport["height"]),
            "sha256": hashes[0],
            "roundHashes": hashes,
            "stableRounds": rounds,
            "dynamicRegions": first_meta.get("dynamicRegions") or [],
            "probes": first_meta.get("probes") or {},
            "_roundPaths": [str(p) for p in round_paths],
        },
        probe_errors,
    )


async def _capture_suite_async(
    matrix: dict[str, Any],
    fixture_path: Path,
    output_dir: Path,
    rounds: int,
    browser_path: str,
    round_dir: Path,
) -> dict[str, Any]:
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    jobs = [
        (scenario, viewport)
        for scenario in matrix["scenarios"]
        for viewport in matrix["viewports"]
    ]
    results: list[dict[str, Any] | None] = [None] * len(jobs)
    errors: list[str] = []
    browser_version = ""
    semaphore = asyncio.Semaphore(capture_concurrency())
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=browser_path,
                headless=True,
                args=list(matrix["environment"].get("deterministicArgs") or []),
            )
            try:
                browser_version = browser.version
                check_environment(matrix, browser_version)

                async def run_job(index: int, scenario: dict[str, Any], viewport: dict[str, Any]) -> None:
                    # 每个场景×视口在独立 context 中采集，与其它组合互不共享状态；
                    # 只限制同时运行的任务数，截图轮次与判定逻辑保持不变。
                    async with semaphore:
                        capture, probe_errors = await _capture_pair(
                            browser, matrix, scenario, viewport, fixture_path, round_dir, rounds
                        )
                    results[index] = capture
                    errors.extend(probe_errors)

                outcomes = await asyncio.gather(
                    *(run_job(index, scenario, viewport) for index, (scenario, viewport) in enumerate(jobs)),
                    return_exceptions=True,
                )
                for outcome in outcomes:
                    if isinstance(outcome, VisualError):
                        raise outcome
                    if isinstance(outcome, PlaywrightError):
                        raise VisualError("BROWSER_CAPTURE_FAILED", f"Chromium 采集失败：{outcome}") from outcome
                    if isinstance(outcome, BaseException):
                        raise outcome
            finally:
                await browser.close()
    except VisualError:
        raise
    except PlaywrightError as exc:
        raise VisualError("BROWSER_CAPTURE_FAILED", f"Chromium 采集失败：{exc}") from exc

    if errors:
        raise VisualError("VISUAL_PROBE_FAILED", "；".join(errors[:8]), {"errors": errors})
    captures = [capture for capture in results if capture is not None]
    if len(captures) != len(jobs):
        raise VisualError("BROWSER_CAPTURE_FAILED", "Chromium 采集任务结果不完整。")
    return {
        "browserVersion": browser_version,
        "chromiumPath": Path(browser_path).name,
        "captures": captures,
        "roundDir": round_dir,
    }


def capture_suite(
    matrix: dict[str, Any],
    fixture_path: Path,
    output_dir: Path,
    rounds: int,
) -> dict[str, Any]:
    """并发采集全部场景 × 视口多轮截图，并校验同环境三轮哈希稳定。"""
    if rounds < 1:
        raise VisualError("ROUNDS_INVALID", "截图轮次必须大于 0。")
    browser_path = resolve_browser()
    round_dir = output_dir / "_rounds"
    if round_dir.exists():
        shutil.rmtree(round_dir)
    return asyncio.run(_capture_suite_async(matrix, fixture_path, output_dir, rounds, browser_path, round_dir))


def public_capture(capture: dict[str, Any], file_path: str) -> dict[str, Any]:
    result = {key: value for key, value in capture.items() if key != "_roundPaths"}
    result["file"] = file_path
    return result


def capture_identity(captures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "scenario": item["scenario"],
            "viewport": item["viewport"],
            "sha256": item["sha256"],
            "width": item["width"],
            "height": item["height"],
            "dynamicRegions": item["dynamicRegions"],
        }
        for item in captures
    ]


def candidate_digest(matrix_digest_value: str, environment: dict[str, Any], rounds: int, captures: list[dict[str, Any]]) -> str:
    return canonical_digest(
        {
            "task": "U10",
            "matrixDigest": matrix_digest_value,
            "environment": environment,
            "threshold": FROZEN_THRESHOLD,
            "rounds": rounds,
            "captures": capture_identity(captures),
        }
    )


def baseline_digest(manifest: dict[str, Any]) -> str:
    payload = {
        "schemaVersion": manifest.get("schemaVersion"),
        "task": manifest.get("task"),
        "matrixDigest": manifest.get("matrixDigest"),
        "candidateDigest": manifest.get("candidateDigest"),
        "threshold": manifest.get("threshold"),
        "thresholdDigest": manifest.get("thresholdDigest"),
        "rounds": manifest.get("rounds"),
        "captures": manifest.get("captures"),
        "approval": manifest.get("approval"),
    }
    return canonical_digest(payload)


def run_candidate(matrix_path: Path, fixture_path: Path, output_dir: Path, rounds: int | None) -> dict[str, Any]:
    matrix = load_matrix(matrix_path)
    guard_output(output_dir)
    matrix_digest_value = sha256_file(matrix_path)
    round_count = int(rounds if rounds is not None else matrix["policy"]["rounds"])
    suite = capture_suite(matrix, fixture_path, output_dir, round_count)
    environment = check_environment(matrix, suite["browserVersion"])
    captures = []
    for capture in suite["captures"]:
        rel = f"candidates/{capture['scenario']}/{capture['viewport']}.png"
        target = output_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(capture["_roundPaths"][0], target)
        captures.append(public_capture(capture, rel))
    shutil.rmtree(suite["roundDir"], ignore_errors=True)
    digest = candidate_digest(matrix_digest_value, environment, round_count, captures)
    manifest = {
        "schemaVersion": "hh-visual-candidate/1.0",
        "task": "U10",
        "status": "candidate",
        "formalBaseline": False,
        "candidateVersion": "candidate-" + digest[:12],
        "matrixDigest": matrix_digest_value,
        "environment": environment,
        "threshold": FROZEN_THRESHOLD,
        "thresholdDigest": threshold_digest(),
        "rounds": round_count,
        "totalCaptures": len(captures),
        "captures": captures,
        "candidateDigest": digest,
        "approval": {
            "decision": "pending",
            "reviewer": None,
            "role": None,
            "approvedAt": None,
            "comment": "等待独立视觉基准维护人评审，测试任务不得自动批准或写入正式基准",
        },
        "outputDir": str(output_dir),
        "outputPolicy": "candidate-only; formal baseline requires independent maintainer approval",
    }
    write_json(output_dir / "candidate-manifest.json", manifest)
    return {
        "ok": True,
        "mode": "candidate",
        "candidateVersion": manifest["candidateVersion"],
        "candidateDigest": digest,
        "matrixDigest": matrix_digest_value,
        "totalCaptures": len(captures),
        "rounds": round_count,
        "manifest": str(output_dir / "candidate-manifest.json"),
        "errors": [],
    }


def validate_approval(approval: Any, candidate_digest_value: str, matrix_digest_value: str) -> dict[str, Any]:
    if not isinstance(approval, dict):
        raise VisualError("APPROVAL_INVALID", "审批记录必须是 JSON 对象。")
    if approval.get("decision") != "approved":
        raise VisualError("APPROVAL_DECISION_INVALID", "审批记录 decision 必须为 approved。")
    if approval.get("role") != APPROVAL_ROLE:
        raise VisualError("APPROVAL_ROLE_INVALID", f"审批角色必须为 {APPROVAL_ROLE}。")
    if not approval.get("reviewer") or not approval.get("approvedAt"):
        raise VisualError("APPROVAL_INVALID", "审批记录必须包含 reviewer 与 approvedAt。")
    if approval.get("candidateDigest") != candidate_digest_value:
        raise VisualError("APPROVAL_CANDIDATE_MISMATCH", "审批记录绑定的候选摘要不匹配。")
    if approval.get("matrixDigest") != matrix_digest_value:
        raise VisualError("APPROVAL_MATRIX_MISMATCH", "审批记录绑定的场景矩阵摘要不匹配。")
    if approval.get("thresholdDigest") != threshold_digest():
        raise VisualError("APPROVAL_THRESHOLD_MISMATCH", "审批记录绑定的阈值摘要不匹配。")
    return approval


def run_lock(
    matrix_path: Path,
    candidate_dir: Path,
    approval_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """模拟独立维护人执行锁定：仅在临时目录生成可用基准，禁止写入正式基准。"""
    matrix = load_matrix(matrix_path)
    guard_output(output_dir)
    matrix_digest_value = sha256_file(matrix_path)
    candidate = load_json(candidate_dir / "candidate-manifest.json", "CANDIDATE_MISSING")
    if candidate.get("status") != "candidate" or candidate.get("formalBaseline") is not False:
        raise VisualError("CANDIDATE_INVALID", "候选清单状态非法，不能作为待锁定候选。")
    if candidate.get("matrixDigest") != matrix_digest_value:
        raise VisualError("CANDIDATE_STALE", "候选清单绑定的矩阵摘要与当前矩阵不一致，请重新生成候选。")
    validate_threshold(candidate.get("threshold"), "CANDIDATE_THRESHOLD")
    if candidate.get("thresholdDigest") != threshold_digest():
        raise VisualError("CANDIDATE_THRESHOLD_MISMATCH", "候选阈值摘要不匹配。")
    captures = candidate.get("captures") or []
    if not captures or candidate.get("totalCaptures") != len(captures):
        raise VisualError("CANDIDATE_INVALID", "候选截图清单不完整。")
    expected_captures = [
        {
            "scenario": item.get("scenario"),
            "viewport": item.get("viewport"),
            "sha256": item.get("sha256"),
            "width": item.get("width"),
            "height": item.get("height"),
            "dynamicRegions": item.get("dynamicRegions") or [],
        }
        for item in captures
    ]
    if candidate_digest(matrix_digest_value, candidate.get("environment") or {}, int(candidate.get("rounds", 0)), captures) != candidate.get("candidateDigest"):
        raise VisualError("CANDIDATE_DIGEST_MISMATCH", "候选清单摘要不一致，候选文件可能被改动。")
    for item in captures:
        source = candidate_dir / str(item.get("file") or "")
        if not source.is_file():
            raise VisualError("CANDIDATE_FILE_MISSING", f"候选截图缺失：{item.get('file')}")
        if sha256_file(source) != item.get("sha256"):
            raise VisualError("CANDIDATE_FILE_MISMATCH", f"候选截图摘要不一致：{item.get('file')}")
    approval = load_json(approval_path, "APPROVAL_MISSING")
    approval = validate_approval(approval, str(candidate.get("candidateDigest")), matrix_digest_value)
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    locked_captures = []
    for item, identity in zip(captures, expected_captures):
        rel = f"expected/{identity['scenario']}/{identity['viewport']}.png"
        target = output_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(candidate_dir / str(item["file"]), target)
        locked_captures.append(
            {
                "scenario": identity["scenario"],
                "viewport": identity["viewport"],
                "file": rel,
                "sha256": identity["sha256"],
                "width": identity["width"],
                "height": identity["height"],
                "dynamicRegions": identity["dynamicRegions"],
            }
        )
    manifest = {
        "schemaVersion": "hh-visual-baseline/1.0",
        "task": "U10",
        "status": "locked",
        "matrixDigest": matrix_digest_value,
        "candidateDigest": candidate.get("candidateDigest"),
        "threshold": FROZEN_THRESHOLD,
        "thresholdDigest": threshold_digest(),
        "rounds": candidate.get("rounds"),
        "captures": locked_captures,
        "approval": approval,
        "lockedAt": approval.get("approvedAt"),
    }
    manifest["baselineDigest"] = baseline_digest(manifest)
    manifest["baselineVersion"] = "baseline-" + str(manifest["baselineDigest"])[:12]
    write_json(output_dir / "approved-manifest.json", manifest)
    return {
        "ok": True,
        "mode": "lock",
        "baselineVersion": manifest["baselineVersion"],
        "baselineDigest": manifest["baselineDigest"],
        "totalCaptures": len(locked_captures),
        "manifest": str(output_dir / "approved-manifest.json"),
        "errors": [],
    }


def load_locked_baseline(baseline_dir: Path, matrix_path: Path, expected_captures: list[tuple[str, str]]) -> dict[str, Any]:
    manifest_path = baseline_dir / "approved-manifest.json"
    if not baseline_dir.is_dir() or not manifest_path.is_file():
        raise VisualError("BASELINE_MISSING", f"缺少已审定视觉基准：{manifest_path}")
    manifest = load_json(manifest_path, "BASELINE_MISSING")
    if manifest.get("status") != "locked":
        raise VisualError("BASELINE_NOT_LOCKED", "视觉基准尚未锁定。")
    matrix_digest_value = sha256_file(matrix_path)
    if manifest.get("matrixDigest") != matrix_digest_value:
        raise VisualError("BASELINE_STALE", "视觉基准与当前场景矩阵摘要不一致，需要独立维护人重新评审。")
    validate_threshold(manifest.get("threshold"), "THRESHOLD")
    if manifest.get("thresholdDigest") != threshold_digest():
        raise VisualError("THRESHOLD_MODIFIED", "视觉基准阈值摘要不匹配。")
    approval = manifest.get("approval")
    validate_approval(approval, str(manifest.get("candidateDigest")), matrix_digest_value)
    recorded_digest = manifest.get("baselineDigest")
    if not recorded_digest or baseline_digest(manifest) != recorded_digest:
        raise VisualError("BASELINE_DIGEST_MISMATCH", "视觉基准摘要不一致，基准文件或清单可能被改动。")
    captures = manifest.get("captures") or []
    keys = {(str(item.get("scenario")), str(item.get("viewport"))) for item in captures}
    if keys != set(expected_captures):
        raise VisualError("BASELINE_INCOMPLETE", "视觉基准截图集合与场景矩阵不一致。")
    for item in captures:
        file_path = baseline_dir / str(item.get("file") or "")
        if not file_path.is_file():
            raise VisualError("BASELINE_MISSING", f"缺少基准截图：{item.get('file')}")
        if sha256_file(file_path) != item.get("sha256"):
            raise VisualError("BASELINE_DIGEST_MISMATCH", f"基准截图摘要不一致：{item.get('file')}")
    return manifest


def mask_rects(shape: tuple[int, int], rects: list[list[int]]) -> np.ndarray:
    import numpy as np

    height, width = shape
    mask = np.zeros((height, width), dtype=bool)
    for rect in rects:
        if not isinstance(rect, list) or len(rect) != 4:
            continue
        x, y, w, h = [int(value) for value in rect]
        x0 = max(0, min(width, x))
        y0 = max(0, min(height, y))
        x1 = max(0, min(width, x + w))
        y1 = max(0, min(height, y + h))
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = True
    return mask


def diff_pair(
    expected_path: Path,
    actual_path: Path,
    diff_path: Path,
    dynamic_regions: list[dict[str, Any]],
) -> dict[str, Any]:
    """逐像素比较实际图与预期图，生成差异图并返回指标；动态区域按登记遮蔽。"""
    import numpy as np
    from PIL import Image

    expected_image = Image.open(expected_path).convert("RGB")
    actual_image = Image.open(actual_path).convert("RGB")
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    if expected_image.size != actual_image.size:
        width, height = expected_image.size
        Image.new("RGB", (width, height), (255, 0, 0)).save(diff_path)
        return {
            "dimensionsMatch": False,
            "expectedSize": list(expected_image.size),
            "actualSize": list(actual_image.size),
            "changedPixels": -1,
            "totalPixels": width * height,
            "diffRatio": 1.0,
            "exceeded": True,
        }
    expected_array = np.asarray(expected_image, dtype=np.int16)
    actual_array = np.asarray(actual_image, dtype=np.int16)
    height, width = expected_array.shape[:2]
    channel_delta = np.abs(expected_array - actual_array).max(axis=2)
    changed = channel_delta > int(FROZEN_THRESHOLD["perPixelTolerance"])
    regions = [region.get("rect") for region in dynamic_regions if region.get("mask", True) and region.get("rect")]
    if regions:
        changed &= ~mask_rects((height, width), regions)
    changed_pixels = int(changed.sum())
    total_pixels = int(width * height)
    ratio = changed_pixels / total_pixels if total_pixels else 0.0
    base = (expected_array.astype(np.float32) * 0.25 + 190.0).clip(0, 255).astype(np.uint8)
    diff_array = np.stack([base[:, :, 0], base[:, :, 1], base[:, :, 2]], axis=2)
    diff_array[changed] = np.array([255, 0, 0], dtype=np.uint8)
    Image.fromarray(diff_array, mode="RGB").save(diff_path)
    exceeded = ratio > float(FROZEN_THRESHOLD["maxDiffRatio"])
    return {
        "dimensionsMatch": True,
        "expectedSize": [width, height],
        "actualSize": [width, height],
        "changedPixels": changed_pixels,
        "totalPixels": total_pixels,
        "diffRatio": round(ratio, 8),
        "exceeded": exceeded,
    }


def merge_dynamic_masks(
    baseline_regions: list[dict[str, Any]],
    actual_regions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """同一 id 的动态区域取基准与实际位置并集，避免登记区域位置变化造成误报。"""
    merged: dict[str, dict[str, Any]] = {}
    for region in baseline_regions:
        merged[region["id"]] = {
            "id": region["id"],
            "selector": region.get("selector"),
            "reason": region.get("reason"),
            "mask": bool(region.get("mask", True)),
            "rect": region.get("rect"),
        }
    for region in actual_regions:
        if region["id"] in merged:
            current = merged[region["id"]]
            left = min(current["rect"][0], region["rect"][0])
            top = min(current["rect"][1], region["rect"][1])
            right = max(
                current["rect"][0] + current["rect"][2],
                region["rect"][0] + region["rect"][2],
            )
            bottom = max(
                current["rect"][1] + current["rect"][3],
                region["rect"][1] + region["rect"][3],
            )
            current["rect"] = [left, top, right - left, bottom - top]
        else:
            merged[region["id"]] = dict(region)
    return list(merged.values())


def run_compare(
    matrix_path: Path,
    fixture_path: Path,
    baseline_dir: Path,
    output_dir: Path,
    rounds: int | None,
) -> dict[str, Any]:
    matrix = load_matrix(matrix_path)
    guard_output(output_dir)
    matrix_digest_value = sha256_file(matrix_path)
    round_count = int(rounds if rounds is not None else matrix["policy"]["rounds"])
    expected_keys = [
        (str(scenario["id"]), str(viewport["id"]))
        for scenario in matrix["scenarios"]
        for viewport in matrix["viewports"]
    ]
    baseline = load_locked_baseline(baseline_dir, matrix_path, expected_keys)
    baseline_by_key = {(str(item["scenario"]), str(item["viewport"])): item for item in baseline["captures"]}
    suite = capture_suite(matrix, fixture_path, output_dir, round_count)
    environment = check_environment(matrix, suite["browserVersion"])
    if baseline.get("approval", {}).get("matrixDigest") != matrix_digest_value:
        raise VisualError("APPROVAL_MATRIX_MISMATCH", "审批记录与当前场景矩阵不一致。")
    failures: list[dict[str, Any]] = []
    capture_summaries: list[dict[str, Any]] = []
    for capture in suite["captures"]:
        key = (capture["scenario"], capture["viewport"])
        baseline_item = baseline_by_key[key]
        expected_path = baseline_dir / baseline_item["file"]
        output_case = output_dir / "compare" / capture["scenario"] / capture["viewport"]
        output_case.mkdir(parents=True, exist_ok=True)
        actual_output = output_case / "actual.png"
        expected_output = output_case / "expected.png"
        diff_output = output_case / "diff.png"
        expected_path_resolved = expected_path.resolve()
        shutil.copyfile(capture["_roundPaths"][0], actual_output)
        shutil.copyfile(expected_path_resolved, expected_output)
        merged_regions = merge_dynamic_masks(
            baseline_item.get("dynamicRegions") or [],
            capture.get("dynamicRegions") or [],
        )
        round_metrics = []
        first_metrics: dict[str, Any] | None = None
        round_hashes = capture.get("roundHashes") or []
        for index, round_path in enumerate(capture["_roundPaths"], start=1):
            if index == 1:
                metrics = diff_pair(expected_path_resolved, Path(round_path), diff_output, merged_regions)
                first_metrics = metrics
            elif first_metrics is not None and index - 1 < len(round_hashes) and round_hashes[index - 1] == round_hashes[0]:
                # 三轮摘要一致即像素完全相同：复用第 1 轮指标，避免重复解码、重复比较与覆盖写差异图。
                metrics = dict(first_metrics)
            else:
                metrics = diff_pair(expected_path_resolved, Path(round_path), diff_output, merged_regions)
            metrics["round"] = index
            round_metrics.append(metrics)
            if metrics["exceeded"] or not metrics["dimensionsMatch"]:
                failures.append(
                    {
                        "code": "DIFF_DETECTED",
                        "scenario": capture["scenario"],
                        "viewport": capture["viewport"],
                        "round": index,
                        "diffRatio": metrics["diffRatio"],
                        "changedPixels": metrics["changedPixels"],
                        "actual": str(actual_output),
                        "expected": str(expected_output),
                        "diff": str(diff_output),
                    }
                )
        capture_summaries.append(
            {
                "scenario": capture["scenario"],
                "viewport": capture["viewport"],
                "sha256": capture["sha256"],
                "roundHashes": capture["roundHashes"],
                "stableRounds": capture["stableRounds"],
                "dynamicRegions": merged_regions,
                "probes": capture["probes"],
                "rounds": round_metrics,
                "files": {
                    "actual": str(actual_output),
                    "expected": str(expected_output),
                    "diff": str(diff_output),
                },
            }
        )
    shutil.rmtree(suite["roundDir"], ignore_errors=True)
    summary = {
        "ok": not failures,
        "mode": "compare",
        "baselineVersion": baseline.get("baselineVersion"),
        "baselineDigest": baseline.get("baselineDigest"),
        "matrixDigest": matrix_digest_value,
        "environment": environment,
        "threshold": FROZEN_THRESHOLD,
        "rounds": round_count,
        "totalCaptures": len(capture_summaries),
        "captures": capture_summaries,
        "errors": failures,
    }
    write_json(output_dir / "compare-summary.json", summary)
    return summary


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="U10 浏览器与视觉回归引擎")
    parser.add_argument("--mode", choices=SUPPORTED_MODES, required=True)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--rounds", type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        if not args.fixture.is_file():
            raise VisualError("FIXTURE_MISSING", f"缺少合成夹具：{args.fixture}")
        if args.mode == "candidate":
            result = run_candidate(args.matrix, args.fixture, args.output, args.rounds)
            code = 0
        elif args.mode == "lock":
            if not args.candidate or not args.approval:
                raise VisualError("ARGUMENT_MISSING", "lock 模式需要 --candidate 与 --approval。")
            result = run_lock(args.matrix, args.candidate, args.approval, args.output)
            code = 0
        else:
            if not args.baseline:
                raise VisualError("ARGUMENT_MISSING", "compare 模式需要 --baseline。")
            result = run_compare(args.matrix, args.fixture, args.baseline, args.output, args.rounds)
            code = 0 if result.get("ok") else 1
    except VisualError as exc:
        result = {
            "ok": False,
            "mode": args.mode,
            "errors": [{"code": exc.code, "message": exc.message, "detail": exc.detail}],
        }
        code = 1
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
