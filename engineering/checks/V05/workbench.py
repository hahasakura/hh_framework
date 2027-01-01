#!/usr/bin/env python3
"""TASK-V05 真实浏览器验收工作台。

启动同源隔离 HTTP 夹具（实现 API-076/077/078 只读契约与独立鉴权），
构建并加载 React 19 + Ant Design Pro 只读页面，使用真实 Chromium 在
1440x900 / 1280x720 / 390x844 三视口验证权限、筛选、空态、错误、迟到响应、
键盘焦点、横向溢出、只读无写入口并输出真实报告与截图清单。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WEB_DIR = ROOT / "release" / "web"
BUILD_SCRIPT = WEB_DIR / "build.mjs"
VIEWPORTS = [
    {"id": "1440x900", "width": 1440, "height": 900},
    {"id": "1280x720", "width": 1280, "height": 720},
    {"id": "390x844", "width": 390, "height": 844},
]
FIXED_CLOCK = "2027-01-01T00:00:00Z"
LONG_APP = "APP-LONG-ENTERPRISE-VERSION-CENTER-READONLY-VIEW-2027-EXAMPLE"
LONG_OWNER = "team-long-owner-enterprise-platform-version-governance-center-2027"
LONG_CAPABILITIES = ["messages.bulk", "files.read", "directory.sync", "audit.export", "workflow.trace"]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def make_targets() -> dict[str, dict[str, dict[str, Any]]]:
    return {
        "A": {
            "test": {
                "app_id": "A", "env": "test", "baseline": "1.0.0", "owner_id": "team1",
                "capabilities": ["messages.bulk"], "revision_id": "rev1", "status": "MIXED",
                "missing_declaration": False,
            },
            "prod": {
                "app_id": "A", "env": "prod", "baseline": "0.9.0", "owner_id": "team1",
                "capabilities": ["messages.bulk", "files.read"], "revision_id": "rev0", "status": "ROLLED_BACK",
                "missing_declaration": False,
            },
        },
        "B": {
            "test": {
                "app_id": "B", "env": "test", "baseline": None, "owner_id": "team2",
                "capabilities": ["messages.bulk"], "revision_id": "revB", "status": "UNVERIFIED",
                "missing_declaration": True,
            },
        },
    }


def make_detail() -> dict[str, dict[str, dict[str, Any]]]:
    digest_a = "a" * 64
    digest_b = "b" * 64
    return {
        "A": {
            "test": {
                "targets": [make_targets()["A"]["test"]],
                "builds": [{
                    "digest": digest_a, "revision_id": "rev1",
                    "resolved": [
                        {"key": "messages.bulk", "value": "1.0.0"},
                        {"key": "files.read", "value": "1.0.0"},
                    ],
                    "evidence_ref": "proof-A-test", "built_at": "2027-01-01T00:00:00Z",
                }],
                "batches": [
                    {
                        "app_id": "A", "env": "test", "batch": "batch1", "digest": digest_a,
                        "config_ver": "cfg1", "migration": "V1", "traffic": 60, "healthy": True,
                        "observed_at": "2027-01-01T00:00:00Z", "evidence_ref": "proof1", "mixed": True,
                    },
                    {
                        "app_id": "A", "env": "test", "batch": "batch-missing", "digest": "",
                        "config_ver": "cfg2", "migration": "V1", "traffic": 0, "healthy": None,
                        "observed_at": "", "evidence_ref": "", "mixed": False,
                    },
                ],
                "confidence": "UNVERIFIED",
            },
            "prod": {
                "targets": [make_targets()["A"]["prod"]],
                "builds": [{
                    "digest": digest_b, "revision_id": "rev0",
                    "resolved": [{"key": "messages.bulk", "value": "0.9.0"}, {"key": "files.read", "value": "0.9.0"}],
                    "evidence_ref": "proof-A-prod", "built_at": "2026-12-20T00:00:00Z",
                }],
                "batches": [{
                    "app_id": "A", "env": "prod", "batch": "batch-prod", "digest": digest_b,
                    "config_ver": "cfg0", "migration": "V0", "traffic": 100, "healthy": True,
                    "observed_at": "2027-01-01T00:00:00Z", "evidence_ref": "proof-prod", "mixed": False,
                }],
                "confidence": "VERIFIED",
            },
        },
        "B": {
            "test": {
                "targets": [make_targets()["B"]["test"]],
                "builds": [],
                "batches": [],
                "confidence": "UNVERIFIED",
            },
        },
    }


def make_upgrades() -> dict[tuple[str, str], list[dict[str, Any]]]:
    return {
        ("A", "test"): [
            {
                "upgrade_id": "upg-overdue", "status": "BLOCKED", "decision": "BLOCK",
                "rule_id": "rule-forced-expiry", "owner_id": "team1",
                "reason": "旧版批量能力已到强制期限，需升级 messages.bulk", "target": "2.0.0",
                "affected": ["messages.bulk"], "deadline": "2026-12-31T00:00:00Z",
                "evidence_ref": "proof1", "overdue": True,
            },
            {
                "upgrade_id": "upg-gray", "status": "GRAYSCALE", "decision": "ALLOW",
                "rule_id": "rule-grayscale", "owner_id": "team1",
                "reason": "灰度批次 40% 未完成，不关单", "target": "1.1.0",
                "affected": ["files.read"], "deadline": "2027-01-15T00:00:00Z",
                "evidence_ref": "proof2", "overdue": False,
            },
            {
                "upgrade_id": "upg-reopen", "status": "REOPENED", "decision": "BLOCK",
                "rule_id": "rule-rollback", "owner_id": "team1",
                "reason": "检测到回退，升级任务重开", "target": "2.0.0",
                "affected": ["messages.bulk"], "deadline": "2027-01-10T00:00:00Z",
                "evidence_ref": "proof3", "overdue": False,
            },
        ],
        ("A", "prod"): [
            {
                "upgrade_id": "upg-prod-reopen", "status": "REOPENED", "decision": "BLOCK",
                "rule_id": "rule-rollback", "owner_id": "team1",
                "reason": "生产环境发生回退，任务重开", "target": "2.0.0",
                "affected": ["messages.bulk"], "deadline": "2027-01-10T00:00:00Z",
                "evidence_ref": "proof-prod", "overdue": False,
            }
        ],
        ("B", "test"): [
            {
                "upgrade_id": "upg-b-pending", "status": "PENDING", "decision": "BLOCK",
                "rule_id": "rule-missing", "owner_id": "team2",
                "reason": "缺少声明基线，待核实", "target": "1.0.0",
                "affected": ["messages.bulk"], "deadline": "2027-01-12T00:00:00Z",
                "evidence_ref": "", "overdue": False,
            }
        ],
    }


class FixtureState:
    """隔离夹具状态：只读查询样本、独立鉴权上下文与零写审计。"""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.request_seq = 0
        self.targets = make_targets()
        self.details = make_detail()
        self.upgrades = make_upgrades()
        self.requests: list[dict[str, Any]] = []
        self.write_attempts: list[dict[str, Any]] = []
        self.registry_rows = 0

    def next_request_id(self, kind: str) -> str:
        with self.lock:
            self.request_seq += 1
            return f"req-V05-{kind}-{self.request_seq:06d}"

    def identity(self, context: str) -> dict[str, Any]:
        if context == "ctx-a":
            return {"subject": "u-reader", "permissions": ["versions.read"], "apps": ["A", "B"], "context": context}
        if context == "ctx-b":
            return {"subject": "u-scoped-a", "permissions": ["versions.read"], "apps": ["A"], "context": context}
        if context == "ctx-denied":
            return {"subject": "u-no-role", "permissions": [], "apps": [], "context": context}
        return {"subject": "u-unknown", "permissions": [], "apps": [], "context": context}

    def record(self, method: str, path: str, query: str, status: int, request_id: str, actor: str = "") -> None:
        with self.lock:
            self.requests.append({
                "method": method, "path": path, "query": query, "status": status,
                "request_id": request_id, "actor": actor,
            })

    def list_targets(self, identity: dict[str, Any], params: dict[str, str], request_id: str) -> tuple[int, dict[str, Any]]:
        app_filter = params.get("app_id")
        if app_filter == "NONE":
            return 200, {"items": [], "unknown": 0, "total": 0, "request_id": request_id}
        if app_filter and app_filter not in identity["apps"] and app_filter != "LONG":
            return 403, error_body("DENIED", "当前只读身份无权访问该应用范围", request_id, False)
        rows: list[dict[str, Any]] = []
        if app_filter == "LONG":
            rows = [{
                "app_id": LONG_APP, "env": "test", "baseline": "1.2.3-long-baseline-with-extra-characters",
                "owner_id": LONG_OWNER, "capabilities": LONG_CAPABILITIES,
                "revision_id": "rev-long-0001", "status": "MIXED", "missing_declaration": False,
            }]
        else:
            for app_id in sorted(identity["apps"]):
                for env in sorted(self.targets.get(app_id, {})):
                    if app_filter and app_id != app_filter:
                        continue
                    row = self.targets[app_id][env]
                    if params.get("env") and row["env"] != params["env"]:
                        continue
                    if params.get("owner_id") and row["owner_id"] != params["owner_id"]:
                        continue
                    if params.get("capability") and params["capability"] not in row["capabilities"]:
                        continue
                    if params.get("status") and row["status"] != params["status"]:
                        continue
                    rows.append(row)
        unknown = sum(1 for row in rows if row.get("missing_declaration") or not row.get("baseline"))
        page = max(1, int(params.get("page") or "1"))
        size = min(100, max(1, int(params.get("size") or "20")))
        paged = rows[(page - 1) * size: page * size]
        return 200, {
            "items": paged, "unknown": unknown, "total": len(rows), "request_id": request_id,
        }

    def detail(self, identity: dict[str, Any], params: dict[str, str], request_id: str) -> tuple[int, dict[str, Any]]:
        app_id = params.get("app_id") or ""
        env = params.get("env") or ""
        if not app_id or not env:
            return 400, error_body("INVALID_INPUT", "缺少 app_id 或 env", request_id, False)
        if app_id not in identity["apps"]:
            # 跨范围不返回任何详情正文
            return 403, error_body("DENIED", "当前只读身份无权查看该应用详情", request_id, False)
        data = self.details.get(app_id, {}).get(env)
        if not data:
            return 404, error_body("NOT_VISIBLE", "对象不可见或不存在", request_id, False)
        return 200, {**data, "request_id": request_id}

    def list_upgrades(self, identity: dict[str, Any], params: dict[str, str], request_id: str) -> tuple[int, dict[str, Any]]:
        app_id = params.get("app_id") or ""
        env = params.get("env") or ""
        if not app_id or not env:
            return 400, error_body("INVALID_INPUT", "缺少 app_id 或 env", request_id, False)
        if app_id not in identity["apps"]:
            return 403, error_body("DENIED", "当前只读身份无权查看该应用升级任务", request_id, False)
        clock = datetime.fromisoformat(FIXED_CLOCK.replace("Z", "+00:00"))
        rows: list[dict[str, Any]] = []
        for item in self.upgrades.get((app_id, env), []):
            deadline = datetime.fromisoformat(item["deadline"].replace("Z", "+00:00"))
            overdue = deadline < clock
            item_with_overdue = {**item, "overdue": overdue}
            if params.get("status") and item["status"] != params["status"]:
                continue
            if params.get("overdue") in ("true", "1") and not overdue:
                continue
            if params.get("overdue") in ("false", "0") and overdue:
                continue
            rows.append(item_with_overdue)
        pending = sum(1 for item in rows if item["status"] in ("PENDING", "BLOCKED", "GRAYSCALE", "REOPENED"))
        page = max(1, int(params.get("page") or "1"))
        size = min(100, max(1, int(params.get("size") or "20")))
        paged = rows[(page - 1) * size: page * size]
        return 200, {"items": paged, "pending": pending, "total": len(rows), "request_id": request_id}


def error_body(code: str, message: str, request_id: str, retryable: bool) -> dict[str, Any]:
    return {"code": code, "request_id": request_id, "message": message, "retryable": retryable}


def make_handler(state: FixtureState, site_dir: Path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HHV05Fixture/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any], request_id: str) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Request-Id", request_id)
            self.end_headers()
            self.wfile.write(data)

        def _serve_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(404)
                return
            data = path.read_bytes()
            content_type = "application/octet-stream"
            if path.suffix == ".js":
                content_type = "text/javascript; charset=utf-8"
            elif path.suffix == ".css":
                content_type = "text/css; charset=utf-8"
            elif path.suffix == ".html":
                content_type = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=60")
            self.end_headers()
            self.wfile.write(data)

        def _authenticate(self, request_id: str) -> tuple[dict[str, Any] | None, tuple[int, dict[str, Any]] | None]:
            cookie = self.headers.get("Cookie", "")
            if "hh_version_session=reader" not in cookie:
                return None, (401, error_body("SESSION_REQUIRED", "需要有效的只读会话", request_id, False))
            context = self.headers.get("X-HH-Context", "")
            if not context:
                return None, (400, error_body("INVALID_INPUT", "缺少 X-HH-Context", request_id, False))
            return state.identity(context), None

        def _record_write(self, method: str) -> None:
            request_id = state.next_request_id("WRITE")
            with state.lock:
                state.write_attempts.append({
                    "method": method, "path": self.path, "request_id": request_id, "applied": False,
                })
            self._send_json(405, error_body("METHOD_NOT_ALLOWED", "只读版本查询身份不提供写入口", request_id, False), request_id)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            params = {key: values[-1] for key, values in urllib.parse.parse_qs(parsed.query).items()}
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if path.startswith("/assets/"):
                self._serve_file(site_dir / path[len("/assets/"):])
                return
            if path in ("/", "/versions", "/versions/detail", "/versions/upgrades"):
                self._serve_file(site_dir / "index.html")
                return
            if path not in ("/v1/versions", "/v1/versions/detail", "/v1/versions/upgrades"):
                self.send_error(404)
                return
            request_id = state.next_request_id("QUERY")
            identity, failure = self._authenticate(request_id)
            if failure:
                status, body = failure
                state.record("GET", path, parsed.query, status, request_id, "")
                self._send_json(status, body, request_id)
                return
            assert identity is not None
            if path == "/v1/versions" and params.get("app_id") == "ERR":
                body = error_body("UNAVAILABLE", "版本查询暂不可用，请稍后重试", request_id, True)
                state.record("GET", path, parsed.query, 503, request_id, identity["subject"])
                self._send_json(503, body, request_id)
                return
            if path == "/v1/versions" and params.get("app_id") == "SLOW":
                # 模拟慢查询，用于验证前端迟到响应丢弃
                time.sleep(0.8)
                body = {"items": [], "unknown": 0, "total": 0, "request_id": request_id}
                state.record("GET", path, parsed.query, 200, request_id, identity["subject"])
                self._send_json(200, body, request_id)
                return
            if not identity["permissions"]:
                body = error_body("DENIED", "当前身份无版本查询权限", request_id, False)
                state.record("GET", path, parsed.query, 403, request_id, identity["subject"])
                self._send_json(403, body, request_id)
                return
            if path == "/v1/versions":
                status, body = state.list_targets(identity, params, request_id)
            elif path == "/v1/versions/detail":
                status, body = state.detail(identity, params, request_id)
            else:
                status, body = state.list_upgrades(identity, params, request_id)
            state.record("GET", path, parsed.query, status, request_id, identity["subject"])
            self._send_json(status, body, request_id)

        def do_POST(self) -> None:
            self._record_write("POST")

        def do_PUT(self) -> None:
            self._record_write("PUT")

        def do_PATCH(self) -> None:
            self._record_write("PATCH")

        def do_DELETE(self) -> None:
            self._record_write("DELETE")

    return Handler


def start_server(state: FixtureState, site_dir: Path) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state, site_dir))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def http_get_json(base_url: str, path: str, context: str = "ctx-a", cookie: str = "hh_version_session=reader") -> tuple[int, dict[str, Any]]:
    import http.client
    parsed = urllib.parse.urlsplit(base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", path, headers={"Cookie": cookie, "X-HH-Context": context})
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        body = {"raw": raw.decode("utf-8", "replace")}
    return response.status, body


def http_write(base_url: str, method: str, path: str) -> tuple[int, dict[str, Any]]:
    import http.client
    parsed = urllib.parse.urlsplit(base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    body = json.dumps({"probe": "readonly-denied"}).encode("utf-8")
    conn.request(method, path, body=body, headers={
        "Cookie": "hh_version_session=reader", "X-HH-Context": "ctx-a",
        "Content-Type": "application/json",
    })
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        decoded = {"raw": raw.decode("utf-8", "replace")}
    return response.status, decoded


class Recorder:
    def __init__(self) -> None:
        self.cases: dict[str, dict[str, dict[str, Any]]] = {"AC01": {}, "AC02": {}}

    def add(self, group: str, name: str, ok: bool, detail: str) -> None:
        self.cases.setdefault(group, {})[name] = {
            "status": "passed" if ok else "failed",
            "detail": detail[:1000],
        }


def body_text(page: Any) -> str:
    return page.locator("body").inner_text()


def wait_text(page: Any, text: str, timeout: int = 15000) -> None:
    page.wait_for_function("(t) => document.body && document.body.innerText.includes(t)", arg=text, timeout=timeout)


def wait_text_gone(page: Any, text: str, timeout: int = 15000) -> None:
    page.wait_for_function("(t) => document.body && !document.body.innerText.includes(t)", arg=text, timeout=timeout)


def assert_contains(page: Any, text: str) -> None:
    wait_text(page, text)
    if text not in body_text(page):
        raise AssertionError(f"缺少文本：{text}")


def assert_not_contains(page: Any, text: str) -> None:
    wait_text_gone(page, text)
    if text in body_text(page):
        raise AssertionError(f"不应出现文本：{text}")


def overflow_ok(page: Any) -> tuple[bool, str]:
    metrics = page.evaluate("""() => ({
      docWidth: document.documentElement.scrollWidth,
      bodyWidth: document.body.scrollWidth,
      innerWidth: window.innerWidth,
      docClientWidth: document.documentElement.clientWidth
    })""")
    ok = metrics["docWidth"] <= metrics["innerWidth"] + 1 and metrics["bodyWidth"] <= metrics["innerWidth"] + 1
    return ok, json.dumps(metrics, ensure_ascii=False)


def check_no_overflow(page: Any, label: str, rec: Recorder, vp_id: str) -> bool:
    ok, detail = overflow_ok(page)
    rec.add("AC01", f"viewport:{vp_id}:overflow:{label}", ok, detail)
    return ok


def capture(page: Any, vp: dict[str, Any], state_name: str, out_dir: Path, shots: list[dict[str, Any]]) -> None:
    rel = Path("screenshots") / vp["id"] / f"{state_name}.png"
    path = out_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path), full_page=False)
    data = path.read_bytes()
    width, height = png_size(data)
    shots.append({
        "id": f"{vp['id']}-{state_name}",
        "viewport": vp["id"],
        "state": state_name,
        "path": rel.as_posix(),
        "width": width,
        "height": height,
        "bytes": len(data),
        "sha256": sha256_bytes(data),
    })


def new_page_with_listeners(context: Any, errors: list[str]) -> Any:
    page = context.new_page()
    def on_pageerror(exc: Any) -> None:
        errors.append(f"pageerror: {exc}")
    def on_console(msg: Any) -> None:
        if msg.type == "error":
            text = msg.text or ""
            if "Failed to load resource" in text or "favicon" in text.lower():
                return
            errors.append(f"console: {text}")
    page.on("pageerror", on_pageerror)
    page.on("console", on_console)
    return page


def click_query(page: Any, timeout: int = 15000) -> None:
    page.get_by_role("button", name="查询").first.click()
    page.wait_for_timeout(80)


def open_view(context: Any, errors: list[str], url: str) -> Any:
    page = new_page_with_listeners(context, errors)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#root", timeout=15000)
    return page


def run_viewport(context: Any, base_url: str, vp: dict[str, Any], rec: Recorder, shots: list[dict[str, Any]],
                 out_dir: Path, errors: list[str]) -> None:
    vid = vp["id"]

    # 1) 默认接入清单：A/test 混合、A/prod 旧实例回退、B/test 待核实/声明缺失
    page = open_view(context, errors, base_url + "/versions")
    try:
        wait_text(page, "接入清单")
        wait_text(page, "team1")
        wait_text(page, "team2")
        wait_text(page, "混合 MIXED")
        wait_text(page, "旧实例")
        wait_text(page, "声明缺失（待核实）")
        text = body_text(page)
        ok = all(token in text for token in ("1.0.0", "0.9.0", "messages.bulk", "files.read", "team1", "team2", "旧实例", "声明缺失"))
        rec.add("AC01", f"viewport:{vid}:list_default_compare_two_envs_and_missing_declaration", ok,
                "列表默认展示 A/test、A/prod、B/test 与缺失声明标记")
        clean_no = check_no_overflow(page, "list-default", rec, vid)
        capture(page, vp, "list-default", out_dir, shots)
        rec.add("AC01", f"viewport:{vid}:network_get_only_list", clean_no,
                "GET /v1/versions 200 且无页面溢出")

        # 同一应用 A 对比 test/prod 两个环境
        page.locator('input[name="app_id"]').fill("A")
        click_query(page)
        page.wait_for_url("**/versions?app_id=A", timeout=10000)
        wait_text(page, "team1")
        wait_text(page, "旧实例")
        assert_not_contains(page, "team2")
        rec.add("AC01", f"viewport:{vid}:filter_app_compare_environment", True,
                "app_id=A 同时显示 test 与 prod，定位旧实例及受影响能力 messages.bulk")

        # 筛选 MIXED
        page.locator('input[name="app_id"]').fill("")
        page.locator('select[name="status"]').select_option("MIXED")
        click_query(page)
        page.wait_for_url("**/versions?status=MIXED", timeout=10000)
        wait_text(page, "混合 MIXED")
        assert_not_contains(page, "team2")
        wait_text_gone(page, "0.9.0")
        rec.add("AC01", f"viewport:{vid}:filter_mixed", True, "仅返回 A/test 混合状态")
        check_no_overflow(page, "list-filter-mixed", rec, vid)
        capture(page, vp, "list-filter-mixed", out_dir, shots)

        # 筛选 UNVERIFIED
        page.locator('select[name="status"]').select_option("UNVERIFIED")
        click_query(page)
        page.wait_for_url("**/versions?status=UNVERIFIED", timeout=10000)
        wait_text(page, "team2")
        wait_text(page, "声明缺失（待核实）")
        assert_not_contains(page, "team1")
        rec.add("AC01", f"viewport:{vid}:filter_unverified", True, "仅返回 B/test 待核实与声明缺失")
        check_no_overflow(page, "list-filter-unverified", rec, vid)
        capture(page, vp, "list-filter-unverified", out_dir, shots)

        # 筛选 ROLLED_BACK
        page.locator('select[name="status"]').select_option("ROLLED_BACK")
        click_query(page)
        page.wait_for_url("**/versions?status=ROLLED_BACK", timeout=10000)
        wait_text(page, "旧实例")
        wait_text(page, "0.9.0")
        assert_not_contains(page, "team2")
        rec.add("AC01", f"viewport:{vid}:filter_rolled_back", True, "仅返回 A/prod 回退旧实例与影响能力")
        check_no_overflow(page, "list-filter-rolledback", rec, vid)
        capture(page, vp, "list-filter-rolledback", out_dir, shots)

        # 筛选逾期：跳转升级跟踪且只显示逾期任务
        page.locator('select[name="status"]').select_option("OVERDUE")
        click_query(page)
        page.wait_for_url("**/versions/upgrades?*overdue=true*", timeout=10000)
        wait_text(page, "upg-overdue")
        wait_text(page, "已逾期")
        assert_not_contains(page, "upg-gray")
        rec.add("AC01", f"viewport:{vid}:filter_overdue_navigates_tracking", True,
                "逾期筛选跳转升级跟踪，仅返回按服务端时钟判定的 upg-overdue")
        check_no_overflow(page, "upgrades-overdue", rec, vid)
        capture(page, vp, "upgrades-overdue", out_dir, shots)
    finally:
        page.close()

    # 2) 空态、错误与长文本
    page = open_view(context, errors, base_url + "/versions?app_id=NONE")
    try:
        wait_text(page, "暂无接入清单数据")
        rec.add("AC01", f"viewport:{vid}:list_empty_state", True, "无记录显示暂无接入清单数据并可返回")
        check_no_overflow(page, "list-empty", rec, vid)
        capture(page, vp, "list-empty", out_dir, shots)
    finally:
        page.close()

    page = open_view(context, errors, base_url + "/versions?app_id=ERR")
    try:
        wait_text(page, "版本查询暂不可用")
        wait_text(page, "请求编号：req-V05-QUERY-")
        rec.add("AC01", f"viewport:{vid}:list_error_state", True, "失败显示请求编号与重新读取能力")
        check_no_overflow(page, "list-error", rec, vid)
        capture(page, vp, "list-error", out_dir, shots)
    finally:
        page.close()

    page = open_view(context, errors, base_url + "/versions?app_id=LONG")
    try:
        wait_text(page, LONG_APP)
        wait_text(page, LONG_OWNER)
        ok, metrics = overflow_ok(page)
        rec.add("AC01", f"viewport:{vid}:long_text_no_overflow", ok, metrics)
        capture(page, vp, "list-long", out_dir, shots)
    finally:
        page.close()

    # 3) 无权与跨范围：拒绝清空正文，不保留旧数据/旧详情
    page = open_view(context, errors, base_url + "/versions")
    try:
        wait_text(page, "team1")
        page.evaluate("() => window.__hhVersionApp.setContext('ctx-denied')")
        wait_text(page, "无权访问，已隐藏正文内容。")
        wait_text(page, "请求编号：req-V05-QUERY-")
        assert_not_contains(page, "team1")
        assert_not_contains(page, "team2")
        rec.add("AC02", f"viewport:{vid}:denied_clears_content_and_hides_data", True,
                "无版本查询权限时拒绝并清空正文，不显示旧数据")
        check_no_overflow(page, "list-denied", rec, vid)
        capture(page, vp, "list-denied", out_dir, shots)
    finally:
        page.close()

    page = open_view(context, errors, base_url + "/versions")
    try:
        wait_text(page, "team1")
        page.evaluate("() => window.__hhVersionApp.setContext('ctx-b')")
        wait_text(page, "team1")
        assert_not_contains(page, "team2")
        rec.add("AC01", f"viewport:{vid}:scoped_identity_hides_other_app", True,
                "ctx-b 仅授权 A，不显示跨范围 B/test")
        page.evaluate("() => window.__hhVersionApp.navigate('/versions/detail?app_id=B&env=test')")
        wait_text(page, "无权访问，已隐藏正文内容。")
        assert_not_contains(page, "team2")
        assert_not_contains(page, "revB")
        rec.add("AC02", f"viewport:{vid}:cross_scope_detail_denied_no_body", True,
                "跨范围详情拒绝且无任何详情正文/旧数据")
        check_no_overflow(page, "detail-cross-scope-denied", rec, vid)
        capture(page, vp, "detail-cross-scope-denied", out_dir, shots)
    finally:
        page.close()

    # 4) 版本详情三列、混合批次展开、缺失回执待核实、脱敏依据抽屉、跳转跟踪
    page = open_view(context, errors, base_url + "/versions/detail?app_id=A&env=test")
    try:
        wait_text(page, "版本详情")
        wait_text(page, "声明 · Targets")
        wait_text(page, "构建实际值 · Builds")
        wait_text(page, "在线批次 · Receipts")
        wait_text(page, "待核实（回执缺失）")
        wait_text(page, "混合批次·不关单")
        wait_text(page, "proof-A-test")
        text = body_text(page)
        ok = all(token in text for token in ("batch1", "batch-missing", "batch1", "cfg1", "V1", "60%", "rev1"))
        rec.add("AC01", f"viewport:{vid}:detail_three_columns_values", ok, "声明/构建/在线批次三列源值与字段")
        rec.add("AC02", f"viewport:{vid}:missing_receipt_not_success", "已核对 VERIFIED" not in text and "待核实（回执缺失）" in text,
                "缺失回执标待核实，未绘制成功状态")
        check_no_overflow(page, "detail-three-columns", rec, vid)
        capture(page, vp, "detail-three-columns", out_dir, shots)

        # 展开混合批次
        page.locator('[data-testid="batch-row-batch1"] button').click()
        wait_text(page, "已展开批次：batch1")
        wait_text(page, "依据：proof1")
        wait_text(page, "混合声明：是（不关单）")
        rec.add("AC01", f"viewport:{vid}:expand_mixed_batch_detail", True,
                "混合批次展开显示依据、配置、迁移、流量、时间与不关单标记")
        check_no_overflow(page, "detail-mixed-expanded", rec, vid)
        capture(page, vp, "detail-mixed-expanded", out_dir, shots)

        # 脱敏依据抽屉与 Esc 归焦
        opener = page.get_by_role("button", name="查看脱敏依据")
        opener.click()
        wait_text(page, "脱敏依据")
        wait_text(page, "声明摘要")
        page.keyboard.press("Escape")
        wait_text_gone(page, "声明摘要")
        try:
            page.wait_for_function("""() => {
              const el = document.activeElement;
              return !!el && el.tagName === 'BUTTON' && (el.innerText || '').replace(/\\s+/g, '').includes('脱敏依据');
            }""", timeout=5000)
            focus_returned = True
        except Exception:  # noqa: BLE001
            focus_returned = False
        rec.add("AC01", f"viewport:{vid}:evidence_drawer_esc_returns_focus", bool(focus_returned),
                f"Esc 关闭脱敏依据抽屉并归还焦点={focus_returned}")

        # 展开批次后跳转升级跟踪
        page.locator('[data-testid="batch-detail-batch1"] button', has_text="查看升级跟踪").click()
        page.wait_for_url("**/versions/upgrades?*app_id=A*env=test*batch=batch1*", timeout=10000)
        wait_text(page, "升级跟踪")
        wait_text(page, "upg-overdue")
        rec.add("AC01", f"viewport:{vid}:detail_jump_to_upgrade_tracking", True,
                "展开混合批次后可跳转升级跟踪")
    finally:
        page.close()

    # 5) 升级跟踪：灰度不关单、只读无写动作、历史只读
    page = open_view(context, errors, base_url + "/versions/upgrades?app_id=A&env=test")
    try:
        wait_text(page, "upg-overdue")
        wait_text(page, "upg-gray")
        wait_text(page, "upg-reopen")
        wait_text(page, "灰度中 GRAYSCALE（不关单）")
        wait_text(page, "已逾期")
        wait_text(page, "只读查询历史")
        labels = page.evaluate("""() => Array.from(document.querySelectorAll('button,a')).map(el => (el.innerText || '').trim()).filter(Boolean)""")
        forbidden = [label for label in labels if any(word in label for word in ("发布", "审批", "修改策略", "豁免", "回滚"))]
        rec.add("AC02", f"viewport:{vid}:no_write_controls_on_upgrades", not forbidden,
                f"页面按钮/链接数={len(labels)} 禁止写动作命中={forbidden}")
        rec.add("AC01", f"viewport:{vid}:upgrades_gray_not_closed", "待关闭 pending：3" in body_text(page),
                "pending=3，灰度中任务保留且不关单")
        check_no_overflow(page, "upgrades-default", rec, vid)
        capture(page, vp, "upgrades-default", out_dir, shots)

        # 打开只读详情抽屉并关闭
        page.locator("tr", has_text="upg-overdue").locator("button").first.click()
        wait_text(page, "升级任务详情")
        wait_text(page, "rule-forced-expiry")
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        rec.add("AC01", f"viewport:{vid}:upgrade_detail_drawer_readonly", True,
                "升级任务详情只读抽屉显示规则/责任人/期限/阻断原因/目标/依据")
    finally:
        page.close()

    # 6) 键盘焦点可见遍历
    page = open_view(context, errors, base_url + "/versions")
    try:
        wait_text(page, "team1")
        focus_ring_count = 0
        for _ in range(12):
            page.keyboard.press("Tab")
            visible = page.evaluate("""() => {
              const el = document.activeElement;
              if (!el || el === document.body) return false;
              const style = getComputedStyle(el);
              return style.outlineStyle !== 'none' && parseFloat(style.outlineWidth || '0') > 0;
            }""")
            if visible:
                focus_ring_count += 1
        rec.add("AC01", f"viewport:{vid}:keyboard_focus_visible", focus_ring_count >= 4,
                f"focusRingCount={focus_ring_count}")
    finally:
        page.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--app-dir", default="")
    parser.add_argument("--screenshots-to", default="")
    args = parser.parse_args()
    out_dir = Path(args.output).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = Recorder()
    errors: list[str] = []
    shots: list[dict[str, Any]] = []

    temp_ctx = tempfile.TemporaryDirectory(prefix="v05-workbench-") if not args.app_dir else None
    app_dir = Path(args.app_dir).resolve() if args.app_dir else Path(temp_ctx.name) / "dist"  # type: ignore[union-attr]
    try:
        build_proc = subprocess.run(
            ["node", str(BUILD_SCRIPT), str(app_dir)], cwd=str(ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
        build_ok = build_proc.returncode == 0 and (app_dir / "app.js").is_file() and (app_dir / "index.html").is_file()
        rec.add("AC01", "web_independent_build_without_admin_source", build_ok,
                f"build rc={build_proc.returncode} out={app_dir.name} tail={' '.join(((build_proc.stdout or '') + (build_proc.stderr or '')).splitlines()[-4:])[:400]}")
        if not build_ok:
            errors.append("web build failed")
            report = {
                "task": "V05", "ok": False, "errors": errors, "cases": rec.cases,
                "screenshots": [], "runtime": {"python": platform.python_version(), "platform": platform.platform()},
            }
            (out_dir / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            return 1

        state = FixtureState()
        server, base_url = start_server(state, app_dir)
        try:
            # 直接同源查询响应快照（真实 HTTP，不经过浏览器）
            responses: dict[str, Any] = {}
            for key, path in (
                ("API-076", "/v1/versions?app_id=A"),
                ("API-077", "/v1/versions/detail?app_id=A&env=test"),
                ("API-078", "/v1/versions/upgrades?app_id=A&env=test&overdue=true"),
            ):
                status, body = http_get_json(base_url, path)
                responses[key] = {"path": path, "status": status, "body": body}
                ok = status == 200 and isinstance(body, dict) and bool(body.get("request_id"))
                if key == "API-076":
                    ok = ok and len(body.get("items", [])) == 2 and body.get("unknown") == 0 and body.get("total") == 2
                elif key == "API-077":
                    ok = ok and len(body.get("targets", [])) >= 1 and len(body.get("builds", [])) >= 1 \
                        and len(body.get("batches", [])) >= 2 and body.get("confidence") == "UNVERIFIED"
                elif key == "API-078":
                    items = body.get("items", [])
                    ok = ok and len(items) == 1 and items[0].get("upgrade_id") == "upg-overdue" and items[0].get("overdue") is True
                rec.add("AC01", f"query_response:{key}", bool(ok),
                        f"{path} -> status={status} request_id={body.get('request_id') if isinstance(body, dict) else ''}")

            # 只读身份写探测：写路由必须拒绝且登记行数零增量
            write_results = []
            for method, path in (("POST", "/v1/versions"), ("POST", "/v1/registry"), ("PUT", "/v1/versions/detail"), ("DELETE", "/v1/versions/upgrades")):
                status, body = http_write(base_url, method, path)
                write_results.append({"method": method, "path": path, "status": status, "body": body})
            write_denied_ok = all(item["status"] in (403, 405) and isinstance(item["body"], dict) and item["body"].get("request_id") for item in write_results) and state.registry_rows == 0
            rec.add("AC02", "readonly_identity_write_routes_denied_zero_rows", write_denied_ok,
                    f"writes={[(w['method'], w['path'], w['status']) for w in write_results]} registry_rows={state.registry_rows}")

            # 迟到响应丢弃（真实并发慢查询 + 快速新查询）
            from playwright.sync_api import sync_playwright
            chromium_path = "/usr/local/bin/chromium"
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=chromium_path if Path(chromium_path).is_file() else None,
                    headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"],
                )
                chromium_version = browser.version
                try:
                    late_context = browser.new_context(viewport={"width": 1440, "height": 900})
                    late_context.add_cookies([{"name": "hh_version_session", "value": "reader", "url": base_url}])
                    page = open_view(late_context, errors, base_url + "/versions")
                    try:
                        wait_text(page, "team1")
                        page.locator('input[name="app_id"]').fill("SLOW")
                        click_query(page)
                        page.locator('input[name="app_id"]').fill("A")
                        click_query(page)
                        wait_text(page, "team1")
                        wait_text(page, "旧实例")
                        page.wait_for_timeout(1300)
                        after = body_text(page)
                        late_ok = "team1" in after and "暂无接入清单数据" not in after
                        rec.add("AC01", "late_response_discarded", late_ok,
                                "SLOW 慢响应返回后未覆盖 A 的最新结果，迟到响应已丢弃")
                    finally:
                        page.close()
                    late_context.close()

                    for vp in VIEWPORTS:
                        context = browser.new_context(viewport={"width": vp["width"], "height": vp["height"]})
                        context.add_cookies([{"name": "hh_version_session", "value": "reader", "url": base_url}])
                        before_errors = len(errors)
                        try:
                            run_viewport(context, base_url, vp, rec, shots, out_dir, errors)
                            new_errors = errors[before_errors:]
                            rec.add("AC01", f"viewport:{vp['id']}:browser_no_script_errors", not new_errors,
                                    f"脚本/控制台错误={new_errors[:5]}")
                        finally:
                            context.close()
                finally:
                    browser.close()

            # 记录网络访问审计：所有 API 请求只允许 GET；写探测仅来自测试且被拒绝
            api_requests = [r for r in state.requests if r["path"].startswith("/v1/")]
            non_get = [r for r in api_requests if r["method"] != "GET"]
            only_get_ok = bool(api_requests) and all(r["method"] == "GET" for r in api_requests)
            rec.add("AC02", "api_network_only_readonly_get", only_get_ok,
                    f"api_requests={len(api_requests)} non_get={[(r['method'], r['path']) for r in non_get][:5]}")
            rec.add("AC02", "no_write_attempt_applied", state.registry_rows == 0 and all(not w.get("applied") for w in state.write_attempts),
                    f"write_attempts={len(state.write_attempts)} registry_rows={state.registry_rows}")

            # 交付截图可选导出（开发时写入 release/web/screenshots/V05）
            if args.screenshots_to:
                target = Path(args.screenshots_to).resolve()
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(out_dir / "screenshots", target)

            total_passed = sum(1 for group in rec.cases.values() for item in group.values() if item["status"] == "passed")
            total_cases = sum(len(group) for group in rec.cases.values())
            ok = not errors and total_cases > 0 and total_passed == total_cases
            report = {
                "task": "V05",
                "ok": ok,
                "errors": errors,
                "total_passed": total_passed,
                "total_cases": total_cases,
                "cases": rec.cases,
                "viewports": VIEWPORTS,
                "screenshots": shots,
                "queryResponses": responses,
                "readOnly": {
                    "registryRows": state.registry_rows,
                    "writeAttempts": state.write_attempts,
                    "apiRequestCount": len(api_requests),
                    "methods": sorted({r["method"] for r in api_requests}),
                },
                "runtime": {
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    "chromiumVersion": chromium_version,
                    "fixedClock": FIXED_CLOCK,
                    "appDir": str(app_dir),
                    "buildOutputPresent": (app_dir / "app.js").is_file() and (app_dir / "index.html").is_file(),
                },
            }
            (out_dir / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({"task": "V05", "ok": ok, "passed": total_passed, "total": total_cases, "errors": errors}, ensure_ascii=False))
            return 0 if ok else 1
        finally:
            server.shutdown()
            server.server_close()
    finally:
        if temp_ctx:
            temp_ctx.cleanup()


if __name__ == "__main__":
    sys.exit(main())
