#!/usr/bin/env python3
"""TASK-R04 真实 Chromium 工作台。

在临时目录构建发布包与 A/B/干净应用入口，启动两个独立 BFF，
在 1440x900 / 1280x720 / 390x844 三视口运行真实登录、切端、切池、受限请求、
撤权/空态/错误/过期恢复、键盘归焦与刷新零新增写入检查，并生成截图与依赖树证据。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FIXTURES = HERE.parents[1] / "fixtures" / "web-consumer"
ROOT = HERE.parents[2]
SDK_DIR = ROOT / "foundation" / "web" / "platform-sdk"
BFF = FIXTURES / "bff.py"
BUILD_SDK = FIXTURES / "build-sdk.mjs"
BUILD_CLEAN = FIXTURES / "build-clean.mjs"
BUILD_NODE = FIXTURES / "build-node-sdk.mjs"
NODE_TEST = HERE / "sdk-node-test.mjs"
CONFIG_A = FIXTURES / "config-a.json"
CONFIG_B = FIXTURES / "config-b.json"
CONFIG_CLEAN_A = FIXTURES / "config-a.json"
CHROMIUM = os.environ.get("R04_CHROMIUM", "/usr/local/bin/chromium")
VIEWPORTS = [("1440x900", 1440, 900), ("1280x720", 1280, 720), ("390x844", 390, 844)]
SCREENSHOT_STATES = [
    ("A", "A-anonymous"), ("A", "A-ready"), ("A", "A-denied"), ("A", "A-empty"),
    ("A", "A-error"), ("A", "A-expired"), ("A", "A-entry-error"), ("B", "B-ready"),
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not png")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_json(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def fixture_reset(base: str) -> dict:
    return http_json(f"{base}/__fixture/reset", "POST")


def fixture_control(base: str, **kwargs: Any) -> dict:
    return http_json(f"{base}/__fixture/state", "POST", kwargs)


def fixture_state(base: str) -> dict:
    return http_json(f"{base}/__fixture/state", "GET")


class Servers:
    def __init__(self) -> None:
        self.procs: list[subprocess.Popen] = []

    def start(self, app: str, static_dir: Path, config: Path) -> str:
        port = free_port()
        proc = subprocess.Popen(
            [sys.executable, "-B", str(BFF), "--app", app, "--port", str(port),
             "--static-dir", str(static_dir), "--config", str(config)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(proc)
        deadline = time.time() + 10
        line = ""
        while time.time() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"BFF exited early: {err[-400:]}")
            if proc.stdout:
                line = proc.stdout.readline().strip()
            if line.startswith("{"):
                ready = json.loads(line)
                if ready.get("ready"):
                    return f"http://127.0.0.1:{port}"
            time.sleep(0.05)
        raise RuntimeError("BFF start timeout")

    def stop(self) -> None:
        for proc in self.procs:
            try:
                proc.terminate()
            except OSError:
                pass
        for proc in self.procs:
            try:
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except OSError:
                    pass


def run_cmd(command: list[str], timeout: int = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)


def package_names(inputs: list[str]) -> list[dict]:
    found: dict[str, str] = {}
    for path in inputs:
        match = re.search(r"/\.pnpm/([^/]+)/node_modules/((?:@[^/]+/)?[^/]+)", path)
        if match:
            key = match.group(2)
            found[key] = match.group(1)
    return [{"name": name, "pnpm": pin} for name, pin in sorted(found.items())]


def react_runtime_dirs(inputs: list[str]) -> list[str]:
    dirs: set[str] = set()
    for path in inputs:
        for match in re.finditer(r"([^/]+/react@[^/]+)/node_modules/react/", path):
            dirs.add(match.group(1))
        for match in re.finditer(r"([^/]+/react-dom@[^/]+)/node_modules/react-dom/", path):
            dirs.add(match.group(1))
    return sorted(dirs)


def analyze_build(build_dir: Path, package_dir: Path) -> dict:
    meta = json.loads((build_dir / "build-meta.json").read_text(encoding="utf-8"))
    inputs = list(meta.get("inputs") or [])
    react_dirs = sorted({m.group(1) for path in inputs for m in [re.search(r"([^/]+/react@[^/]+)/node_modules/react/", path)] if m})
    react_dom_dirs = sorted({m.group(1) for path in inputs for m in [re.search(r"([^/]+/react-dom@[^/]+)/node_modules/react-dom/", path)] if m})
    forbidden = [path for path in inputs if any(token in path for token in
                 ("/foundation/web/", "/applications/sandbox-web/src/", "/applications/sandbox-web/.umi/", "/release/web/", "/engineering/checks/"))]
    package_inputs = []
    for path in inputs:
        if "web-platform-sdk/" in path and "/node_modules/@hh/web-platform-sdk/" in path:
            package_inputs.append("node_modules/@hh/web-platform-sdk/" + path.split("web-platform-sdk/", 1)[1])
    package_inputs = sorted(set(package_inputs))
    css_path = build_dir / "assets" / "hh-platform-sdk.css"
    return {
        "packageDir": "node_modules/@hh/web-platform-sdk",
        "packageDist": "node_modules/@hh/web-platform-sdk/dist/hh-platform-sdk.js",
        "packageSha256": sha256_file(package_dir / "dist" / "hh-platform-sdk.js"),
        "cssSha256": sha256_file(css_path) if css_path.is_file() else "",
        "appSha256": meta.get("appSha256"),
        "appBytes": meta.get("appBytes"),
        "reactRuntimeDirs": react_dirs,
        "reactRuntimeFileCount": sum(1 for path in inputs if "/node_modules/react/" in path),
        "reactDomRuntimeDirs": react_dom_dirs,
        "packageInputs": package_inputs,
        "forbiddenInputs": forbidden,
        "packages": package_names(inputs),
        "totalInputs": len(inputs),
    }


def make_context(browser, width: int, height: int, base: str, issuer: str):
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    if issuer:
        page.route(f"{issuer}/**", lambda route: route.fulfill(status=302, headers={"Location": base + "/demo?sso=ok"}))
    return context, page, errors


def login_and_wait(page, base: str, expect: str = "ready") -> None:
    page.goto(base + "/demo", wait_until="domcontentloaded")
    page.wait_for_selector("[data-testid=page-title]", timeout=15000)
    if expect == "anonymous":
        page.wait_for_selector("[data-testid=anonymous-state]", timeout=15000)
        return
    page.locator("[data-testid=login-button]").click()
    if expect == "ready":
        page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
    elif expect == "empty":
        page.wait_for_selector("[data-testid=empty-state]", timeout=20000)
    elif expect == "error":
        page.wait_for_selector("[data-testid=error-state]", timeout=20000)
    else:
        raise ValueError(expect)


def assert_common(page, checks, consumer: str, app_id: str, config_version: str, theme: str) -> None:
    title = page.locator("[data-testid=page-title]").inner_text()
    summary = page.locator("[data-testid=config-summary]").inner_text()
    checks.append(("page-title-before-content", title == "接入方 A 与 B" and page.evaluate("""() => {
      const title = document.querySelector('[data-testid=page-title]');
      const content = document.querySelector('[data-testid=ready-content]');
      return Boolean(title && content && (title.compareDocumentPosition(content) & Node.DOCUMENT_POSITION_FOLLOWING));
    }"""), f"title={title}"))
    checks.append(("independent-config-and-theme", app_id in summary and config_version in summary and f"主题 {theme}" in summary and f"接入方 {consumer}" in summary, summary))
    overflow = page.evaluate("() => ({w: window.innerWidth, doc: document.documentElement.scrollWidth, body: document.body.scrollWidth})")
    checks.append(("no-horizontal-overflow", overflow["doc"] <= overflow["w"] + 1 and overflow["body"] <= overflow["w"] + 1, str(overflow)))
    card = page.locator(".hh-consumer-card").bounding_box()
    checks.append(("card-max-width-960", bool(card) and card["width"] <= 960.5 and card["width"] <= overflow["w"], str(card)))
    actions_box = page.locator("[data-testid=action-area]").bounding_box()
    if overflow["w"] >= 1280:
        checks.append(("action-area-height-56", bool(actions_box) and abs(actions_box["height"] - 56) <= 1.5, str(actions_box)))
    else:
        checks.append(("action-area-min-height-56", bool(actions_box) and actions_box["height"] >= 55.5 and overflow["doc"] <= overflow["w"] + 1, str(actions_box)))
    tokens = page.evaluate("""() => {
      const root = document.querySelector('[data-testid=consumer-root]');
      return root ? {primary: getComputedStyle(root).getPropertyValue('--hh-color-primary').trim(), theme: root.dataset.theme} : {};
    }""")
    expected_primary = "#1677ff" if theme == "hh-default" else "#722ed1"
    checks.append(("theme-token-applied", tokens.get("theme") == theme and tokens.get("primary", "").lower() == expected_primary, str(tokens)))


def full_consumer_flow(browser, viewport_id: str, width: int, height: int, servers: dict[str, str], consumer: str) -> tuple[list, list[tuple[str, str, Path]]]:
    base = servers[consumer]
    issuer = "https://id-a.example.invalid" if consumer == "A" else "https://id-b.example.invalid"
    fixture_reset(base)
    checks: list[tuple[str, bool, str]] = []
    shots: list[tuple[str, Path]] = []
    context, page, page_errors = make_context(browser, width, height, base, issuer)
    try:
        # 匿名态截图
        login_and_wait(page, base, "anonymous")
        if consumer == "A":
            shot = output_shots_tmp / viewport_id / "A-anonymous.png"
            shot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shot))
            shots.append(("A-anonymous", shot))
        checks.append(("anonymous-login-entry", page.locator("[data-testid=login-button]").is_visible(), "匿名登录入口可见"))
        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        checks.append(("anonymous-no-overflow", bool(overflow), "匿名态无横向溢出"))

        # 登录 + 入口上下文 + 字典 + 上传/绑定/下载
        page.locator("[data-testid=login-button]").click()
        page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
        app_id = "app-a" if consumer == "A" else "app-b"
        config_version = "cfg-a-1" if consumer == "A" else "cfg-b-1"
        theme = "hh-default" if consumer == "A" else "hh-purple"
        assert_common(page, checks, consumer, app_id, config_version, theme)
        expected_user = "u-a-p" if consumer == "A" else "u-b-p"
        expected_entry = "webA" if consumer == "A" else "webB"
        expected_tenant = "T-A" if consumer == "A" else "T-B"
        login_text = page.locator("[data-testid=login-state]").inner_text()
        entry_text = page.locator("[data-testid=entry-active]").inner_text()
        checks.append(("login-session-source-values", f"池 P" in login_text and expected_user in login_text, login_text))
        checks.append(("entry-context-source-values", expected_entry in entry_text and expected_tenant in entry_text and "rev " in entry_text, entry_text))
        dict_items = page.locator("[data-testid=dict-item]")
        count = dict_items.count()
        expected_codes = ["record.alpha", "record.beta", "file.gamma", "notice.long"] if consumer == "A" else ["record.delta", "record.epsilon", "notice.long"]
        codes = [dict_items.nth(i).get_attribute("data-code") for i in range(count)]
        labels = [dict_items.nth(i).inner_text() for i in range(count)]
        checks.append(("dictionary-source-values", codes == expected_codes and count == len(expected_codes) and all(code in " ".join(labels) for code in expected_codes), f"codes={codes}"))
        checks.append(("dictionary-long-text", any("长文说明" in text for text in labels) and page.locator("[data-kind=notice]").is_visible(), "长文条目可见"))
        # 键盘：启动器 Esc 归焦
        page.locator("[data-testid=launcher-trigger]").click()
        page.wait_for_selector(".hh-launcher-panel", timeout=5000)
        launcher_text = page.locator(".hh-launcher-panel").inner_text()
        checks.append(("launcher-entry-visible", f"接入方 {consumer} 入口" in launcher_text, launcher_text[:80]))
        page.keyboard.press("Escape")
        page.wait_for_selector(".hh-launcher-panel", state="detached", timeout=5000)
        active = page.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')")
        checks.append(("launcher-esc-returns-focus", active == "launcher-trigger", f"active={active}"))
        # 上传 / 绑定 / 下载 / 详情
        upload_value = f"hello-r04-{consumer}"
        upload_name = f"report-{consumer}-{viewport_id}.txt"
        page.locator("#hh-upload-input").set_input_files({"name": upload_name, "mimeType": "text/plain", "buffer": upload_value.encode("utf-8")})
        page.wait_for_selector("[data-testid=upload-result]", timeout=15000)
        upload_text = page.locator("[data-testid=upload-result]").inner_text()
        checks.append(("upload-complete-with-object", "obj-" + consumer.lower() in upload_text and "版本 1" in upload_text and "done" in upload_text, upload_text))
        page.locator("[data-testid=bind-button]").click()
        page.wait_for_selector("[data-testid=reference-info]", timeout=15000)
        ref_text = page.locator("[data-testid=reference-info]").inner_text()
        checks.append(("reference-bind", "已绑定" in ref_text and "ref-" + consumer.lower() in ref_text and "版本 2" in ref_text, ref_text))
        page.locator("[data-testid=download-button]").click()
        page.wait_for_selector("[data-testid=download-result]", timeout=15000)
        download_text = page.locator("[data-testid=download-result]").inner_text()
        checks.append(("download-source-value", f"下载内容：{upload_value}" in download_text and upload_name in download_text, download_text))
        page.locator("[data-testid=detail-open]").click()
        page.wait_for_selector("[role=dialog]", timeout=5000)
        dialog_text = page.locator("[role=dialog]").inner_text()
        checks.append(("detail-drawer-content", "附件详情" in dialog_text and upload_name in dialog_text, "详情抽屉打开"))
        page.keyboard.press("Escape")
        page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
        active = page.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')")
        checks.append(("detail-esc-returns-focus", active == "detail-open", f"active={active}"))
        # 截图 ready（截图前可把抽屉关闭完成）
        shot = output_shots_tmp / viewport_id / f"{consumer}-ready.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(shot))
        shots.append((f"{consumer}-ready", shot))
        # 刷新不增加写入次数
        before = fixture_state(base)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
        page.wait_for_timeout(300)
        after = fixture_state(base)
        checks.append(("refresh-no-extra-write",
                      before.get("writes", {}).get("total") == after.get("writes", {}).get("total")
                      and before.get("writes", {}).get("upload") == after.get("writes", {}).get("upload")
                      and before.get("writes", {}).get("reference") == after.get("writes", {}).get("reference"),
                      f"before={before.get('writes')} after={after.get('writes')}"))
        # 三个视口都跑，但业务断言只在 A 首次避免重复；这里仍检查 B 的独立数据
        checks.append(("no-page-error", not page_errors, "; ".join(page_errors)[:300]))
    finally:
        context.close()
    return checks, shots


output_shots_tmp: Path = Path("/tmp")


def screenshot_state(browser, viewport_id: str, width: int, height: int, base: str, issuer: str, state_name: str, setup) -> tuple[Path, dict]:
    context, page, errors = make_context(browser, width, height, base, issuer)
    try:
        setup(page, base)
        path = output_shots_tmp / viewport_id / f"{state_name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path))
        overflow = page.evaluate("() => ({w: innerWidth, doc: document.documentElement.scrollWidth, body: document.body.scrollWidth})")
        return path, {"overflow": overflow, "errors": errors}
    finally:
        context.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    global output_shots_tmp
    output_shots_tmp = output / "screenshots"
    if output_shots_tmp.exists():
        shutil.rmtree(output_shots_tmp)
    output_shots_tmp.mkdir(parents=True)

    report: dict[str, Any] = {"task": "R04", "ok": False, "cases": [], "screenshots": [], "errors": []}
    cases: list[dict] = report["cases"]
    errors: list[str] = report["errors"]

    def add(group: str, name: str, passed: bool, detail: str = "") -> None:
        cases.append({"group": group, "name": name, "status": "passed" if passed else "failed", "detail": str(detail)[:1000]})
        if not passed:
            errors.append(f"{group}:{name}:{str(detail)[:300]}")

    work = Path(tempfile.mkdtemp(prefix="r04-workbench-"))
    servers = Servers()
    try:
        # 1) 发布包构建与干净消费入口独立构建
        pkg = work / "published" / "hh-web-platform-sdk"
        pkg.parent.mkdir(parents=True)
        proc = run_cmd(["node", str(BUILD_SDK), "--out", str(pkg)])
        add("AC01", "build-release-package", proc.returncode == 0 and (pkg / "dist" / "hh-platform-sdk.js").is_file(),
            f"rc={proc.returncode} {proc.stderr[-300:] if proc.returncode else ''}")
        release_manifest = json.loads((pkg / "release-manifest.json").read_text(encoding="utf-8"))

        builds: dict[str, dict] = {}
        dists: dict[str, Path] = {}
        for name, entry_file in (("A", "entry-a.tsx"), ("B", "entry-b.tsx"), ("C", "entry-a.tsx")):
            clean_root = work / "clean" / name
            clean_pkg = clean_root / "node_modules" / "@hh" / "web-platform-sdk"
            shutil.copytree(pkg, clean_pkg)
            src = clean_root / "src"
            src.mkdir(parents=True)
            entry_copy = src / entry_file
            shutil.copy2(FIXTURES / entry_file, entry_copy)
            out = clean_root / "dist"
            proc = run_cmd(["node", str(BUILD_CLEAN), "--package", str(clean_pkg), "--entry", str(entry_copy), "--out", str(out)])
            add("AC01" if name != "C" else "AC03", f"clean-build-{name}", proc.returncode == 0 and (out / "assets" / "app.js").is_file(),
                f"rc={proc.returncode} {proc.stderr[-300:] if proc.returncode else ''}")
            info = analyze_build(out, clean_pkg)
            builds[name] = info
            dists[name] = out
            add("AC01" if name != "C" else "AC03", f"single-react-runtime-{name}",
                len(info["reactRuntimeDirs"]) == 1 and len(info["reactDomRuntimeDirs"]) == 1
                and all("react@19.3.1" in item for item in info["reactRuntimeDirs"])
                and all("react-dom@19.3.1" in item for item in info["reactDomRuntimeDirs"]),
                f"react={info['reactRuntimeDirs']} dom={info['reactDomRuntimeDirs']}")
            add("AC01" if name != "C" else "AC03", f"no-platform-internal-import-{name}",
                not info["forbiddenInputs"] and info["packageInputs"] == ["node_modules/@hh/web-platform-sdk/dist/hh-platform-sdk.js"],
                f"packageInputs={info['packageInputs']} forbidden={info['forbiddenInputs'][:5]}")
        add("AC03", "same-static-package-reused",
            builds["A"]["packageSha256"] == builds["B"]["packageSha256"] == builds["C"]["packageSha256"] == sha256_file(pkg / "dist" / "hh-platform-sdk.js"),
            f"A={builds['A']['packageSha256'][:12]} B={builds['B']['packageSha256'][:12]} C={builds['C']['packageSha256'][:12]}")
        dependency_tree = {
            "task": "R04",
            "sdk": {"name": release_manifest["name"], "version": release_manifest["version"], "files": release_manifest["files"]},
            "builds": builds,
            "sharedPackageSha256": sha256_file(pkg / "dist" / "hh-platform-sdk.js"),
            "reactRuntimeSummary": {key: {"react": value["reactRuntimeDirs"], "reactDom": value["reactDomRuntimeDirs"]} for key, value in builds.items()},
        }
        (output / "dependency-tree.json").write_text(json.dumps(dependency_tree, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # 2) 启动 A/B/C 三个 BFF
        bases = {
            "A": servers.start("a", dists["A"], CONFIG_A),
            "B": servers.start("b", dists["B"], CONFIG_B),
            "C": servers.start("a", dists["C"], CONFIG_CLEAN_A),
        }
        report["bases"] = {key: re.sub(r":\d+$", ":<port>", value) for key, value in bases.items()}

        # 3) Node 真实 BFF SDK 契约检查
        node_sdk = work / "sdk-core.mjs"
        proc = run_cmd(["node", str(BUILD_NODE), str(node_sdk)])
        node_result_path = work / "node-result.json"
        env = dict(os.environ)
        env.update({
            "R04_BASE_A": bases["A"], "R04_BASE_B": bases["B"],
            "R04_CONFIG_A": str(CONFIG_A), "R04_CONFIG_B": str(CONFIG_B),
        })
        node_proc = run_cmd(["node", str(NODE_TEST), str(node_sdk), str(node_result_path)], env=env) if proc.returncode == 0 else proc
        if node_result_path.is_file():
            node_result = json.loads(node_result_path.read_text(encoding="utf-8"))
            for item in node_result.get("cases", []):
                add(item.get("group", "AC01"), item.get("name", "node-case"), bool(item.get("passed")), item.get("detail", ""))
        else:
            add("AC01", "sdk-node-contract-run", False, f"rc={node_proc.returncode} {node_proc.stderr[-500:]}")

        # 4) 真实 Chromium 三视口
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROMIUM, headless=True, args=["--no-sandbox"])
            report["runtime"] = {"chromiumVersion": browser.version, "account": "local", "mode": "real-chromium"}
            report["viewports"] = [{"id": vid, "width": w, "height": h} for vid, w, h in VIEWPORTS]
            try:
                for vid, width, height in VIEWPORTS:
                    # A 全流程
                    checks, shots = full_consumer_flow(browser, vid, width, height, bases, "A")
                    for name, passed, detail in checks:
                        group = "AC01" if name in ("page-title-before-content", "independent-config-and-theme", "no-horizontal-overflow", "card-max-width-960", "action-area-height-56", "action-area-min-height-56", "theme-token-applied", "anonymous-login-entry", "anonymous-no-overflow", "login-session-source-values", "entry-context-source-values", "dictionary-source-values", "dictionary-long-text", "launcher-entry-visible", "launcher-esc-returns-focus", "upload-complete-with-object", "reference-bind", "download-source-value", "detail-drawer-content", "detail-esc-returns-focus", "no-page-error") else "AC02"
                        add(group, f"{vid}:A:{name}", passed, detail)
                    for state_name, path in shots:
                        report["screenshots"].append({"state": state_name, "viewport": vid, "path": f"screenshots/{vid}/{state_name}.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                    # B 全流程
                    checks, shots = full_consumer_flow(browser, vid, width, height, bases, "B")
                    for name, passed, detail in checks:
                        add("AC01" if name not in ("no-horizontal-overflow", "card-max-width-960", "action-area-height-56", "action-area-min-height-56", "no-page-error") else "AC01", f"{vid}:B:{name}", passed, detail)
                    for state_name, path in shots:
                        report["screenshots"].append({"state": state_name, "viewport": vid, "path": f"screenshots/{vid}/{state_name}.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})

                    # A 拒绝态（撤权）
                    fixture_reset(bases["A"])
                    context, page, _ = make_context(browser, width, height, bases["A"], "https://id-a.example.invalid")
                    try:
                        login_and_wait(page, bases["A"], "ready")
                        fixture_control(bases["A"], role="viewer")
                        page.locator("#hh-upload-input").set_input_files({"name": "denied.txt", "mimeType": "text/plain", "buffer": b"denied"})
                        page.wait_for_selector("[data-testid=denied-state]", timeout=15000)
                        denied_text = page.locator("[data-testid=denied-state]").inner_text()
                        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
                        body_cleared = page.locator("[data-testid=ready-content]").count() == 0 and "长文说明" not in page.locator("body").inner_text()
                        path = output_shots_tmp / vid / "A-denied.png"
                        page.screenshot(path=str(path))
                        report["screenshots"].append({"state": "A-denied", "viewport": vid, "path": f"screenshots/{vid}/A-denied.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                        add("AC02", f"{vid}:A:denied-clears-body", body_cleared and "无权访问" in denied_text and "请求编号" in denied_text and overflow, denied_text[:200])
                        page.locator("[data-testid=return-button]").click()
                        page.wait_for_selector("[data-testid=anonymous-state]", timeout=10000)
                        add("AC02", f"{vid}:A:denied-return-action", page.locator("[data-testid=login-button]").is_visible(), "返回匿名登录入口")
                    finally:
                        context.close()

                    # A 空态
                    fixture_reset(bases["A"])
                    fixture_control(bases["A"], dictionaryEmpty=True)
                    context, page, _ = make_context(browser, width, height, bases["A"], "https://id-a.example.invalid")
                    try:
                        login_and_wait(page, bases["A"], "empty")
                        empty_text = page.locator("[data-testid=empty-state]").inner_text()
                        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
                        path = output_shots_tmp / vid / "A-empty.png"
                        page.screenshot(path=str(path))
                        report["screenshots"].append({"state": "A-empty", "viewport": vid, "path": f"screenshots/{vid}/A-empty.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                        add("AC01", f"{vid}:A:empty-exact-message", "暂无接入方 A 与 B数据" in empty_text and "返回或重试" in empty_text and overflow, empty_text[:200])
                        page.locator("button", has_text="返回或重试").click()
                        page.wait_for_selector("[data-testid=anonymous-state]", timeout=10000)
                        add("AC01", f"{vid}:A:empty-return", page.locator("[data-testid=login-button]").is_visible(), "空态可返回")
                    finally:
                        context.close()

                    # A 加载失败可恢复
                    fixture_reset(bases["A"])
                    fixture_control(bases["A"], failNext="dictionary")
                    context, page, _ = make_context(browser, width, height, bases["A"], "https://id-a.example.invalid")
                    try:
                        login_and_wait(page, bases["A"], "error")
                        error_text = page.locator("[data-testid=error-state]").inner_text()
                        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
                        path = output_shots_tmp / vid / "A-error.png"
                        page.screenshot(path=str(path))
                        report["screenshots"].append({"state": "A-error", "viewport": vid, "path": f"screenshots/{vid}/A-error.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                        add("AC02", f"{vid}:A:load-failure-request-id", "请求编号：req-r04-a-dict-fail-" in error_text and "重新读取" in error_text and overflow, error_text[:200])
                        page.locator("button", has_text="重新读取").click()
                        page.wait_for_selector("[data-testid=ready-content]", timeout=15000)
                        add("AC02", f"{vid}:A:load-failure-recovered", page.locator("[data-testid=dict-item]").count() == 4, "重新读取恢复字典")
                    finally:
                        context.close()

                    # A 过期会话可恢复
                    fixture_reset(bases["A"])
                    context, page, _ = make_context(browser, width, height, bases["A"], "https://id-a.example.invalid")
                    try:
                        login_and_wait(page, bases["A"], "ready")
                        fixture_control(bases["A"], sessionExpired=True)
                        page.locator("#hh-upload-input").set_input_files({"name": "expired.txt", "mimeType": "text/plain", "buffer": b"expired"})
                        page.wait_for_selector("[data-testid=expired-state]", timeout=15000)
                        expired_text = page.locator("[data-testid=expired-state]").inner_text()
                        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
                        path = output_shots_tmp / vid / "A-expired.png"
                        page.screenshot(path=str(path))
                        report["screenshots"].append({"state": "A-expired", "viewport": vid, "path": f"screenshots/{vid}/A-expired.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                        cleared = page.locator("[data-testid=ready-content]").count() == 0 and "长文说明" not in page.locator("body").inner_text()
                        add("AC02", f"{vid}:A:expired-clears-body-request-id", cleared and "会话已过期" in expired_text and "请求编号" in expired_text and overflow, expired_text[:200])
                        fixture_control(bases["A"], sessionExpired=False)
                        page.locator("[data-testid=relogin-button]").click()
                        page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
                        add("AC02", f"{vid}:A:expired-relogin-recovered", "u-a-p" in page.locator("[data-testid=login-state]").inner_text(), page.locator("[data-testid=login-state]").inner_text())
                        fixture_state_after = fixture_state(bases["A"])
                        add("AC02", f"{vid}:A:expired-no-unexpected-upload-write", fixture_state_after.get("writes", {}).get("upload") == 0, str(fixture_state_after.get("writes")))
                    finally:
                        context.close()

                    # A 错误入口可恢复（仅首个视口做功能，其余仍截图至少一次）
                    fixture_reset(bases["A"])
                    fixture_control(bases["A"], badEntry=True)
                    context, page, _ = make_context(browser, width, height, bases["A"], "https://id-a.example.invalid")
                    try:
                        login_and_wait(page, bases["A"], "error")
                        entry_error = page.locator("[data-testid=error-state]").inner_text()
                        overflow = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
                        path = output_shots_tmp / vid / "A-entry-error.png"
                        page.screenshot(path=str(path))
                        report["screenshots"].append({"state": "A-entry-error", "viewport": vid, "path": f"screenshots/{vid}/A-entry-error.png",
                                                     "width": png_size(path)[0], "height": png_size(path)[1], "sha256": sha256_file(path), "bytes": path.stat().st_size})
                        add("AC02", f"{vid}:A:wrong-entry-error", "请求编号：req-r04-a-entry-error-" in entry_error and overflow, entry_error[:160])
                        fixture_control(bases["A"], badEntry=False)
                        page.locator("button", has_text="重新读取").click()
                        page.wait_for_selector("[data-testid=ready-content]", timeout=15000)
                        add("AC02", f"{vid}:A:wrong-entry-recovered", "webA" in page.locator("[data-testid=entry-active]").inner_text(), page.locator("[data-testid=entry-active]").inner_text())
                    finally:
                        context.close()

                # 5) 切池重建身份（1440 视口）
                fixture_reset(bases["A"])
                context, page, _ = make_context(browser, 1440, 900, bases["A"], "https://id-a.example.invalid")
                try:
                    login_and_wait(page, bases["A"], "ready")
                    before_ref = page.locator("[data-testid=entry-active]").inner_text()
                    page.locator("[data-testid=switch-pool-button]").click()
                    page.wait_for_function("() => document.querySelector('[data-testid=login-state]')?.innerText.includes('u-a-q')", timeout=20000)
                    page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
                    login_text = page.locator("[data-testid=login-state]").inner_text()
                    entry_text = page.locator("[data-testid=entry-active]").inner_text()
                    add("AC01", "1440:A:switch-pool-rebuilds-identity",
                        "池 Q" in login_text and "u-a-q" in login_text and "T-AQ" in entry_text and before_ref != entry_text,
                        f"afterLogin={login_text} afterEntry={entry_text}")
                finally:
                    context.close()

                # 6) AC03 干净应用复用同一静态包、切换允许配置无重构建 + 非法配置/非法来源拒绝
                fixture_reset(bases["C"])
                clean_meta_before = builds["C"]
                context, page, _ = make_context(browser, 1280, 720, bases["C"], "https://id-a.example.invalid")
                try:
                    login_and_wait(page, bases["C"], "anonymous")
                    before_summary = page.locator("[data-testid=config-summary]").inner_text()
                    default_cfg = json.loads(CONFIG_CLEAN_A.read_text(encoding="utf-8"))
                    fixture_control(bases["C"], runtimeConfig={**default_cfg, "configVersion": "cfg-a-2", "featureFlags": {"baseRuntime": True, "probeRefresh": False}})
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("[data-testid=anonymous-state]", timeout=15000)
                    after_summary = page.locator("[data-testid=config-summary]").inner_text()
                    add("AC03", "clean-app-config-switch-no-rebuild",
                        "cfg-a-1" in before_summary and "cfg-a-2" in after_summary
                        and sha256_file(dists["C"] / "assets" / "app.js") == clean_meta_before["appSha256"],
                        f"before={before_summary} after={after_summary}")
                    # 非法来源配置（同源路径约束）
                    fixture_control(bases["C"], runtimeConfig={**default_cfg, "apiBase": "https://evil.example"})
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("[data-testid=config-error-state]", timeout=15000)
                    illegal_text = page.locator("[data-testid=config-error-state]").inner_text()
                    add("AC03", "illegal-config-source-rejected",
                        "运行配置加载失败" in illegal_text and "请求编号：req-r04-a-config-" in illegal_text
                        and page.locator("[data-testid=ready-content]").count() == 0,
                        illegal_text[:240])
                    # 非法登录跳转来源（签发方白名单）
                    fixture_reset(bases["C"])
                    fixture_control(bases["C"], badRedirectOrigin=True)
                    page.goto(bases["C"] + "/demo", wait_until="domcontentloaded")
                    page.wait_for_selector("[data-testid=login-button]", timeout=15000)
                    page.locator("[data-testid=login-button]").click()
                    page.wait_for_selector("[data-testid=anonymous-state]", timeout=15000)
                    page.wait_for_function("() => document.querySelector('[data-testid=anonymous-state]')?.innerText.includes('认证跳转地址未通过校验')", timeout=10000)
                    bad_redirect_text = page.locator("[data-testid=anonymous-state]").inner_text()
                    add("AC03", "illegal-issuer-origin-rejected",
                        "认证跳转地址未通过校验" in bad_redirect_text and "请求编号" in bad_redirect_text
                        and page.locator("[data-testid=ready-content]").count() == 0,
                        bad_redirect_text[:240])
                    fixture_control(bases["C"], badRedirectOrigin=False)
                    page.locator("button", has_text="重新读取").click()
                    page.wait_for_selector("[data-testid=ready-content]", timeout=20000)
                    add("AC03", "illegal-issuer-origin-recovered",
                        "u-a-p" in page.locator("[data-testid=login-state]").inner_text(),
                        page.locator("[data-testid=login-state]").inner_text())
                finally:
                    context.close()
            finally:
                browser.close()

        # 截图清单与文件核对；同时写 UTF-8 安全的 base64 文本副本，便于纯文本通道同步证据
        for item in report["screenshots"]:
            path = output / item["path"]
            if not path.is_file():
                continue
            b64_rel = item["path"] + ".b64"
            b64_text = base64.b64encode(path.read_bytes()).decode("ascii") + "\n"
            b64_path = output / b64_rel
            b64_path.write_text(b64_text, encoding="ascii")
            item["b64Path"] = b64_rel
            item["b64Sha256"] = hashlib.sha256(b64_text.encode("ascii")).hexdigest()
        manifest_path = output_shots_tmp / "manifest.json"
        manifest_path.write_text(json.dumps({"task": "R04", "screenshots": report["screenshots"]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shot_ok = True
        for item in report["screenshots"]:
            path = output / item["path"]
            if not path.is_file():
                shot_ok = False
                continue
            w, h = png_size(path)
            if (w, h) != tuple(int(part) for part in item["viewport"].split("x")) or sha256_file(path) != item["sha256"]:
                shot_ok = False
        add("AC01", "screenshots-three-viewports-manifest", shot_ok and len(report["screenshots"]) >= 24, f"screenshots={len(report['screenshots'])}")
    except Exception as exc:  # noqa: BLE001
        import traceback
        add("AC01", "workbench-exception", False, f"{type(exc).__name__}: {exc} {traceback.format_exc()[-800:]}")
    finally:
        servers.stop()
        shutil.rmtree(work, ignore_errors=True)

    report["ok"] = bool(cases) and all(item["status"] == "passed" for item in cases) and not errors
    report["summary"] = f"R04 workbench {sum(1 for c in cases if c['status'] == 'passed')}/{len(cases)}"
    (output / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report["summary"])
    if not report["ok"]:
        for item in cases:
            if item["status"] != "passed":
                print(f"FAIL {item['group']} {item['name']}: {item['detail']}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
