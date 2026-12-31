#!/usr/bin/env python3
"""K10 真实浏览器探测（Playwright Chromium）：HTTPS 前后端、配置门禁、网络与截图证据。

由 `engineering/acceptance/k8s/smoke.py` 使用带 Playwright 的 Python 解释器调用；
不输出凭据、不访问测试主机的非目标站点。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def select_headers(headers: dict) -> dict:
    wanted = {"content-type", "cache-control", "x-request-id", "x-trace-id", "location", "server"}
    return {k.lower(): v for k, v in headers.items() if k.lower() in wanted}


def collect_dom(page) -> dict:
    body_text = page.locator("body").inner_text()
    meta = None
    if page.locator(".hh-meta").count() > 0:
        meta = page.locator(".hh-meta").first.inner_text()
    h1 = None
    if page.locator("h1").count() > 0:
        h1 = page.locator("h1").first.inner_text()
    overflow = page.evaluate(
        """() => ({
          innerWidth: window.innerWidth,
          innerHeight: window.innerHeight,
          documentScrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body.scrollWidth,
          tableWrapWidth: (() => {
            const el = document.querySelector('.hh-table-wrap');
            return el ? { clientWidth: el.clientWidth, scrollWidth: el.scrollWidth } : null;
          })(),
        })"""
    )
    return {"title": page.title(), "h1": h1, "meta": meta, "bodyText": body_text, "overflow": overflow}


def collect_network(responses, requests, failed) -> dict:
    net = []
    for response in responses:
        request = response.request
        url = response.url
        entry = {
            "method": request.method,
            "url": url,
            "resourceType": request.resource_type,
            "status": response.status,
            "headers": select_headers(response.headers),
        }
        lower = url.lower()
        if response.status == 200 and (
            lower.endswith(".json") or "/v1/" in lower or lower.endswith(".js") or lower.endswith(".css")
            or lower.endswith("/") or request.resource_type in ("document", "script", "xhr", "fetch")
        ):
            try:
                body = response.body()
                entry["bodySha256"] = sha256_hex(body)
                entry["bodyBytes"] = len(body)
                if lower.endswith("runtime-config.json"):
                    entry["bodyText"] = body.decode("utf-8", "replace")
            except Exception as exc:  # pragma: no cover - 诊断字段
                entry["bodyError"] = type(exc).__name__
        net.append(entry)
    return {
        "requests": [
            {"method": r["method"], "url": r["url"], "resourceType": r["resourceType"]}
            for r in requests
        ],
        "responses": net,
        "failed": failed,
    }


def probe_valid(browser, name: str, url: str, screenshot_dir: Path, viewports: list[tuple[int, int]]) -> dict:
    result = {"url": url, "viewports": [], "instance": None}
    for idx, (width, height) in enumerate(viewports):
        context = browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN",
                                      ignore_https_errors=True)
        page = context.new_page()
        requests, responses, failed, console_errors = [], [], [], []
        page.on("request", lambda r: requests.append(
            {"method": r.method, "url": r.url, "resourceType": r.resource_type}))
        page.on("response", lambda r: responses.append(r))
        page.on("requestfailed", lambda r: failed.append({"url": r.url, "failure": r.failure}))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_function(
            "document.body.innerText.includes('基础运行页') && document.body.innerText.includes('0.1.0') "
            "&& document.body.innerText.includes('READY') && document.body.innerText.includes('UP')",
            timeout=60000,
        )
        dom = collect_dom(page)
        shot = screenshot_dir / f"k10-{name}-{width}x{height}.png"
        page.screenshot(path=str(shot), full_page=False)
        network = collect_network(responses, requests, failed)
        entry = {"viewport": f"{width}x{height}", "screenshot": shot.name, "dom": dom,
                 "network": network, "consoleErrors": console_errors}
        if idx == 0:
            # 键盘可达性与长文本输入（仅首个视口记录一次）
            focus_order = []
            for _ in range(8):
                page.keyboard.press("Tab")
                active = page.evaluate(
                    "() => { const a = document.activeElement; return a ? {tag: a.tagName, "
                    "text: (a.innerText || a.value || '').slice(0, 40), aria: a.getAttribute('aria-label') || ''} : null }")
                if active:
                    focus_order.append(active)
            # 仅选择可见输入框，跳过组件库隐藏的辅助 input
            fields = page.locator("input:visible, textarea:visible")
            inputs = fields.count()
            input_fill = None
            if inputs:
                field = fields.first
                field.focus()
                field.fill("检查备注" * 10)
                input_fill = field.input_value()
            entry["keyboard"] = {"focusOrder": focus_order, "inputCount": inputs,
                                 "filledLength": len(input_fill or "")}
            # 重新读取一次页面状态，确保键盘操作不影响业务就绪状态
            entry["dom"] = collect_dom(page)
        result["viewports"].append(entry)
        # 提取当前视口业务响应（用于核对 request_id 与摘要；避免跨视口串用请求编号）
        current_api = []
        for resp in responses:
            u = resp.url
            if "/v1/version" in u or "/v1/health/ready" in u or "/v1/health/live" in u:
                if resp.status == 200:
                    try:
                        body = resp.json()
                    except Exception:
                        body = None
                    current_api.append({
                        "url": u, "status": resp.status,
                        "requestIdHeader": resp.headers.get("x-request-id"),
                        "body": body,
                    })
        result.setdefault("api", []).extend(current_api)
        # 校验当前视口响应头与 DOM 请求编号一致
        version_entry = next((x for x in current_api if "/v1/version" in x["url"]), None)
        if version_entry and version_entry.get("body"):
            visible_ids = {
                str(x["body"].get("request_id")):
                str(x["body"].get("request_id")) in dom["bodyText"]
                for x in current_api if isinstance(x.get("body"), dict)
            }
            result["instance"] = {
                "version": version_entry["body"].get("version"),
                "digest": version_entry["body"].get("digest"),
                "requestId": version_entry["body"].get("request_id"),
                "requestIdHeader": version_entry.get("requestIdHeader"),
                "requestIdVisible": str(version_entry["body"].get("request_id")) in dom["bodyText"],
                "requestIdVisibleAny": any(visible_ids.values()),
                "visibleRequestIds": visible_ids,
                "meta": dom.get("meta"),
                "title": dom.get("title"),
                "h1": dom.get("h1"),
            }
        context.close()
    return result


def probe_invalid(browser, name: str, url: str, screenshot_dir: Path) -> dict:
    context = browser.new_context(viewport={"width": 1280, "height": 720}, locale="zh-CN",
                                  ignore_https_errors=True)
    page = context.new_page()
    requests, responses, failed, console_errors = [], [], [], []
    page.on("request", lambda r: requests.append(
        {"method": r.method, "url": r.url, "resourceType": r.resource_type}))
    page.on("response", lambda r: responses.append(r))
    page.on("requestfailed", lambda r: failed.append({"url": r.url, "failure": r.failure}))
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: console_errors.append(str(e)))
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_selector("text=运行配置不可用", timeout=30000)
    page.wait_for_timeout(1200)
    dom = collect_dom(page)
    shot = screenshot_dir / f"k10-{name}-1280x720.png"
    page.screenshot(path=str(shot), full_page=False)
    network = collect_network(responses, requests, failed)
    result = {"url": url, "dom": dom, "network": network, "consoleErrors": console_errors,
              "screenshots": [shot.name]}
    context.close()
    return result


def find_chromium() -> str | None:
    """在本地 Playwright 浏览器的多个版本目录中查找可执行文件，兼容版本号不一致。"""
    env = os.environ.get("K10_CHROMIUM_EXECUTABLE")
    if env and Path(env).is_file():
        return env
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    if not base.is_dir():
        return None
    patterns = ["chromium-*/chrome-win64/chrome.exe", "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"]
    for pat in patterns:
        for exe in sorted(base.glob(pat), reverse=True):
            if exe.is_file():
                return str(exe)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    screenshot_dir = Path(spec["screenshotDir"])
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    result = {"ok": False, "browser": {}, "valid": {}, "invalid": {}, "error": None}
    try:
        with sync_playwright() as p:
            exe = find_chromium()
            # 显式禁用代理，避免环境 HTTPS_PROXY 劫持本地 nip.io/NodePort 访问
            launch_kwargs = {"headless": True,
                             "args": ["--no-sandbox", "--no-proxy-server", "--proxy-bypass-list=*"]}
            if exe:
                launch_kwargs["executable_path"] = exe
            browser = p.chromium.launch(**launch_kwargs)
            result["browser"] = {"name": "chromium", "version": browser.version, "headless": True,
                                 "executable": Path(exe).name if exe else "playwright-default"}
            only = spec.get("only") or ["a", "b", "ext", "unknown"]
            if "a" in only:
                result["valid"]["a"] = probe_valid(browser, "a", spec["urls"]["a"], screenshot_dir,
                                                    [(1440, 900), (1280, 720), (390, 844)])
            if "b" in only:
                result["valid"]["b"] = probe_valid(browser, "b", spec["urls"]["b"], screenshot_dir,
                                                    [(1440, 900), (390, 844)])
            if "ext" in only:
                result["invalid"]["ext"] = probe_invalid(browser, "ext", spec["urls"]["ext"], screenshot_dir)
            if "unknown" in only:
                result["invalid"]["unknown"] = probe_invalid(browser, "unknown", spec["urls"]["unknown"],
                                                             screenshot_dir)
            browser.close()
        result["ok"] = True
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["trace"] = traceback.format_exc()[-2000:]
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "error": result["error"]}, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
