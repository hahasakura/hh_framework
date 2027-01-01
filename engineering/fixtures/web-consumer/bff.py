#!/usr/bin/env python3
"""TASK-R04 接入方 A/B 独立 BFF 夹具。

只提供合成数据与本地验证控制端口：A=P、B=P+Q 各自 issuer，三角色，
五条合成资源（A 3 条 + B 2 条），断流一次与撤权/过期/加载失败等可恢复场景。
控制端点 /__fixture/* 仅用于本地测试，生产接入包不依赖它们。
"""
from __future__ import annotations

import argparse
import copy
import json
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP_DEFAULTS = {
    "a": {
        "app_id": "app-a",
        "consumer": "A",
        "entry_id": "webA",
        "issuer": "https://id-a.example.invalid",
        "entry_name": "接入方 A 入口",
        "csrf": "csrf-r04-a",
        "resources": [
            {"app_id": "app-a", "kind": "resource", "code": "record.alpha", "label": "合成资源 A-1：接入方 A 的合成记录", "ordinal": 1, "enabled": True, "revision": 1},
            {"app_id": "app-a", "kind": "resource", "code": "record.beta", "label": "合成资源 A-2：接入方 A 的合成记录", "ordinal": 2, "enabled": True, "revision": 1},
            {"app_id": "app-a", "kind": "resource", "code": "file.gamma", "label": "合成资源 A-3：接入方 A 的合成附件", "ordinal": 3, "enabled": True, "revision": 1},
        ],
    },
    "b": {
        "app_id": "app-b",
        "consumer": "B",
        "entry_id": "webB",
        "issuer": "https://id-b.example.invalid",
        "entry_name": "接入方 B 入口",
        "csrf": "csrf-r04-b",
        "resources": [
            {"app_id": "app-b", "kind": "resource", "code": "record.delta", "label": "合成资源 B-1：接入方 B 的合成记录", "ordinal": 1, "enabled": True, "revision": 1},
            {"app_id": "app-b", "kind": "resource", "code": "record.epsilon", "label": "合成资源 B-2：接入方 B 的合成记录", "ordinal": 2, "enabled": True, "revision": 1},
        ],
    },
}

ROLE_ACTIONS = {
    "owner": ["session.read", "member.read", "file.upload", "file.manage", "file.download"],
    "operator": ["session.read", "member.read", "file.upload", "file.download"],
    "viewer": ["session.read", "member.read", "file.download"],
}
ROLE_REVISION = {"owner": 1, "operator": 2, "viewer": 3}

LONG_NOTICE = (
    "长文说明：接入包只消费公开 DTO 与公开运行配置，不在浏览器重新实现聚合或策略；"
    "租户、成员与上下文仅驻留当前标签页内存，URL 只保存非敏感筛选；"
    "拒绝或会话过期时立即清空正文并给出返回动作，旧请求结果按序号丢弃；"
    "附件上传、引用绑定、解除引用与下载均逐操作校验权限并携带幂等键，刷新不增加写入次数。"
)


def iso_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class FixtureState:
    def __init__(self, app: str, static_dir: str, config_path: str):
        self.app = app
        self.defaults = APP_DEFAULTS[app]
        self.static_dir = Path(static_dir)
        self.default_config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.runtime_config = copy.deepcopy(self.default_config)
        self.role = "owner"
        self.pool = "P"
        self.session_expired = False
        self.empty = False
        self.bad_entry = False
        self.dictionary_empty = False
        self.fail_next = ""
        self.upload_disconnect_once = False
        self.bad_redirect_origin = False
        self.delay_config_ms = 0
        self.cookies: dict[str, dict] = {}
        self.contexts: dict[str, dict] = {}
        self.idempotency: dict[str, dict] = {}
        self.objects: dict[str, dict] = {}
        self.refs: dict[str, dict] = {}
        self.request_counter = 0
        self.context_revision = 0
        self.upload_counter = 0
        self.ref_counter = 0
        self.writes = {"context": 0, "upload": 0, "reference": 0, "logout": 0, "revoke": 0, "total": 0}
        self.requests: list[dict] = []
        self.issued = 0

    def next_request_id(self, tag: str) -> str:
        self.request_counter += 1
        return f"req-r04-{self.app}-{tag}-{self.request_counter}"

    def new_cookie(self, pool: str) -> str:
        self.issued += 1
        token = f"s-{self.app}-{pool}-{self.issued}"
        self.cookies[token] = {"pool": pool, "user_id": self.user_id(pool)}
        self.pool = pool
        return token

    def user_id(self, pool: str) -> str:
        return f"u-{self.app}-{pool.lower()}"

    def entry(self, pool: str, entry_id: str | None = None) -> dict:
        code = self.defaults["entry_id"]
        app_id = self.defaults["app_id"]
        suffix = "" if pool == "P" else "q"
        if self.app == "a":
            tenant, member, org = ("T-A", "m-a", "o-a") if pool == "P" else ("T-AQ", "m-aq", "o-aq")
        else:
            tenant, member, org = ("T-B", "m-b", "o-b") if pool == "P" else ("T-BQ", "m-bq", "o-bq")
        return {
            "entry_id": entry_id or code,
            "app_id": app_id,
            "tenant_id": tenant,
            "member_id": member,
            "org_id": org,
            "name": self.defaults["entry_name"] if entry_id is None else "错误入口（合成）",
            "launch_key": f"pool-{pool}-{suffix or 'p'}",
        }

    def actions(self) -> list[str]:
        return list(ROLE_ACTIONS.get(self.role, ROLE_ACTIONS["viewer"]))

    def dictionary_items(self) -> list[dict]:
        if self.dictionary_empty:
            return []
        items = [copy.deepcopy(item) for item in self.defaults["resources"]]
        items.append({
            "app_id": self.defaults["app_id"],
            "kind": "notice",
            "code": "notice.long",
            "label": LONG_NOTICE,
            "ordinal": 9,
            "enabled": True,
            "revision": 1,
        })
        return items

    def summary(self) -> dict:
        return {
            "app": self.app,
            "appId": self.defaults["app_id"],
            "role": self.role,
            "pool": self.pool,
            "writes": dict(self.writes),
            "uploadWrites": self.writes["upload"],
            "referenceWrites": self.writes["reference"],
            "totalWrites": self.writes["total"],
            "contextRevision": self.context_revision,
            "objects": sorted(self.objects.keys()),
            "refs": {key: {"objectId": value["object_id"], "version": value["version"], "bound": value["bound"]} for key, value in self.refs.items()},
            "requests": list(self.requests),
            "runtimeConfig": copy.deepcopy(self.runtime_config),
            "sessionExpired": self.session_expired,
            "uploadDisconnectOnce": self.upload_disconnect_once,
        }


def make_handler(state: FixtureState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HHFixture/1.0"

        def log_message(self, fmt, *args):  # noqa: N802
            return

        def _record(self, method: str, path: str, status: int, request_id: str = "", idem: str = "", new_write: str = "") -> None:
            state.requests.append({
                "method": method,
                "path": path,
                "status": status,
                "requestId": request_id,
                "idempotencyKey": idem,
                "newWrite": new_write,
            })
            if len(state.requests) > 400:
                state.requests = state.requests[-400:]

        def _send_json(self, status: int, body: dict | None, request_id: str, extra_headers: dict | None = None, set_cookie: str | None = None, method: str = "", path: str = "", idem: str = "", new_write: str = "") -> None:
            payload = dict(body or {})
            if payload.get("ok") is False and "code" in payload:
                pass
            payload.setdefault("request_id", request_id)
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Request-Id", request_id)
            if set_cookie:
                self.send_header("Set-Cookie", set_cookie)
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)
            self._record(method or self.command, path or urlparse(self.path).path, status, request_id, idem, new_write)

        def _error(self, status: int, code: str, message: str, tag: str = "error") -> None:
            request_id = state.next_request_id(tag)
            self._send_json(status, {"code": code, "message": message, "retryable": status in (429, 503)}, request_id)

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            return self.rfile.read(length) if length > 0 else b""

        def _json_body(self) -> dict:
            raw = self._read_body()
            if not raw:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:  # noqa: BLE001
                return {}

        def _cookie(self) -> str:
            raw = self.headers.get("Cookie", "")
            for part in raw.split(";"):
                if "=" in part:
                    key, value = part.strip().split("=", 1)
                    if key == "hh_r04_session":
                        return value
            return ""

        def _session(self) -> tuple[str, dict] | tuple[None, None]:
            token = self._cookie()
            info = state.cookies.get(token)
            if not info or state.session_expired:
                return None, None
            return token, info

        def _require_session(self, tag: str = "session") -> tuple[str, dict] | tuple[None, None]:
            token, info = self._session()
            if not info:
                request_id = state.next_request_id(tag)
                self._send_json(401, {"code": "SESSION_REQUIRED", "message": "会话已过期，请重新登录", "retryable": False}, request_id)
                return None, None
            return token, info

        def _require_context(self, info: dict, tag: str = "context") -> dict | None:
            context_ref = self.headers.get("X-HH-Context", "")
            ctx = state.contexts.get(context_ref)
            if not ctx or ctx.get("pool") != info["pool"]:
                request_id = state.next_request_id(tag)
                self._send_json(403, {"code": "DENIED", "message": "标签页上下文无效或已过期", "retryable": False}, request_id)
                return None
            return ctx

        def _require_csrf(self, info: dict, tag: str = "csrf") -> bool:
            expected = f"{state.defaults['csrf']}-{info['pool'].lower()}"
            provided = self.headers.get("X-CSRF-Token", "")
            if not provided or provided != expected:
                request_id = state.next_request_id(tag)
                self._send_json(403, {"code": "DENIED", "message": "CSRF 校验失败", "retryable": False}, request_id)
                return False
            return True

        def _idem_key(self, tag: str = "idem") -> str:
            key = self.headers.get("Idempotency-Key", "").strip()
            if not key:
                request_id = state.next_request_id(tag)
                self._send_json(400, {"code": "INVALID_INPUT", "message": "缺少 Idempotency-Key", "retryable": False}, request_id)
                return ""
            return key

        def _consume_fail(self, name: str) -> bool:
            if state.fail_next == name:
                state.fail_next = ""
                return True
            return False

        def _serve_static(self, path: str) -> bool:
            if path in ("/", "/demo"):
                file_path = state.static_dir / "index.html"
            elif path.startswith("/assets/"):
                rel = path[len("/assets/"):]
                if "/" in rel or "\\" in rel or ".." in rel:
                    return False
                file_path = state.static_dir / "assets" / rel
            else:
                return False
            if not file_path.is_file():
                return False
            data = file_path.read_bytes()
            content_type = "text/html; charset=utf-8"
            if file_path.suffix == ".js":
                content_type = "text/javascript; charset=utf-8"
            elif file_path.suffix == ".css":
                content_type = "text/css; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return True

        # ---- GET ----
        def do_GET(self):  # noqa: N802
            with state.lock:
                self._handle_get()

        def _handle_get(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query, keep_blank_values=True)
            if path == "/runtime-config.json":
                request_id = state.next_request_id("config")
                if state.delay_config_ms > 0:
                    delay = state.delay_config_ms / 1000.0
                    state.delay_config_ms = 0
                    time.sleep(delay)
                data = json.dumps(state.runtime_config, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Request-Id", request_id)
                self.end_headers()
                self.wfile.write(data)
                self._record("GET", path, 200, request_id)
                return
            if path == "/__fixture/state":
                self._send_json(200, state.summary(), state.next_request_id("fixture"))
                return
            if path == "/v1/auth/start":
                self._handle_auth_start(query)
                return
            if path == "/v1/session":
                token, info = self._require_session("session")
                if not info:
                    return
                request_id = state.next_request_id("session")
                self._send_json(200, {
                    "pool_id": info["pool"],
                    "user_id": info["user_id"],
                    "expires_at": iso_after(3600),
                    "csrf": f"{state.defaults['csrf']}-{info['pool'].lower()}",
                }, request_id, set_cookie=f"hh_r04_session={token}; Path=/; HttpOnly; SameSite=Lax")
                return
            if path == "/v1/entries":
                self._handle_entries(query)
                return
            if path == "/v1/permissions/me":
                self._handle_permissions()
                return
            if path == "/v1/dictionary":
                self._handle_dictionary(query)
                return
            if path == "/v1/downloads":
                self._handle_download(query)
                return
            if self._serve_static(path):
                return
            self._error(404, "NOT_VISIBLE", "资源不存在或不可见", "notfound")

        def _handle_auth_start(self, query):
            entry_id = (query.get("entry_id") or [""])[0]
            pool_id = (query.get("pool_id") or [""])[0]
            return_key = (query.get("return_key") or [""])[0]
            request_id = state.next_request_id("login")
            if not entry_id or not pool_id or not return_key or pool_id not in ("P", "Q"):
                self._send_json(400, {"code": "INVALID_INPUT", "message": "登录参数无效", "retryable": False}, request_id)
                return
            if entry_id != state.defaults["entry_id"]:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "入口不存在或不可见", "retryable": False}, request_id)
                return
            token = state.new_cookie(pool_id)
            issuer = "https://evil.example.invalid" if state.bad_redirect_origin else state.defaults["issuer"]
            location = f"{issuer}/{pool_id}/authorize?return_key={return_key}"
            cookie = f"hh_r04_session={token}; Path=/; HttpOnly; SameSite=Lax"
            if self.headers.get("X-HH-SDK-Redirect-Capture") == "1":
                self._send_json(200, {"redirect": location}, request_id, set_cookie=cookie)
                return
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Set-Cookie", cookie)
            self.send_header("X-Request-Id", request_id)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self._record("GET", "/v1/auth/start", 303, request_id)

        def _handle_entries(self, query):
            token, info = self._require_session("entries")
            if not info:
                return
            if self._consume_fail("entries"):
                self._send_json(503, {"code": "UNAVAILABLE", "message": "入口加载失败，请重新读取", "retryable": True}, state.next_request_id("entries-fail"))
                return
            app_id_filter = (query.get("app_id") or [""])[0]
            if app_id_filter and app_id_filter != state.defaults["app_id"]:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "入口不在当前应用范围内", "retryable": False}, state.next_request_id("entries-cross"))
                return
            if state.empty:
                entries = []
            elif state.bad_entry:
                entries = [state.entry(info["pool"], "webX")]
            else:
                entries = [state.entry(info["pool"])]
            self._send_json(200, {"entries": entries}, state.next_request_id("entries"))

        def _handle_permissions(self):
            token, info = self._require_session("permissions")
            if not info:
                return
            ctx = self._require_context(info, "permissions")
            if not ctx:
                return
            self._send_json(200, {
                "actions": state.actions(),
                "revision": ROLE_REVISION.get(state.role, 1),
            }, state.next_request_id("permissions"))

        def _handle_dictionary(self, query):
            token, info = self._require_session("dictionary")
            if not info:
                return
            ctx = self._require_context(info, "dictionary")
            if not ctx:
                return
            if "member.read" not in state.actions():
                self._send_json(403, {"code": "DENIED", "message": "无权读取字典", "retryable": False}, state.next_request_id("dict-denied"))
                return
            if self._consume_fail("dictionary"):
                self._send_json(503, {"code": "UNAVAILABLE", "message": "字典加载失败，请重新读取", "retryable": True}, state.next_request_id("dict-fail"))
                return
            app_id = (query.get("app_id") or [""])[0]
            if not app_id:
                self._send_json(400, {"code": "INVALID_INPUT", "message": "缺少应用标识", "retryable": False}, state.next_request_id("dict-input"))
                return
            if app_id != state.defaults["app_id"]:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "字典不在当前应用范围内", "retryable": False}, state.next_request_id("dict-cross"))
                return
            items = state.dictionary_items()
            kind = (query.get("kind") or [""])[0]
            if kind:
                items = [item for item in items if item["kind"] == kind]
            codes_raw = (query.get("codes") or [""])[0]
            if codes_raw:
                codes = {part for part in codes_raw.split(",") if part}
                items = [item for item in items if item["code"] in codes]
            revision_raw = (query.get("revision") or [""])[0]
            if revision_raw:
                try:
                    revision = int(revision_raw)
                    items = [item for item in items if item["revision"] == revision]
                except ValueError:
                    self._send_json(400, {"code": "INVALID_INPUT", "message": "revision 无效", "retryable": False}, state.next_request_id("dict-input"))
                    return
            try:
                page = max(1, int((query.get("page") or ["1"])[0]))
                size = max(1, min(100, int((query.get("size") or ["20"])[0])))
            except ValueError:
                self._send_json(400, {"code": "INVALID_INPUT", "message": "分页参数无效", "retryable": False}, state.next_request_id("dict-input"))
                return
            total = len(items)
            start = (page - 1) * size
            paged = items[start:start + size]
            self._send_json(200, {"items": paged, "total": total}, state.next_request_id("dictionary"))

        def _handle_download(self, query):
            token, info = self._require_session("download")
            if not info:
                return
            ctx = self._require_context(info, "download")
            if not ctx:
                return
            if "file.download" not in state.actions():
                self._send_json(403, {"code": "DENIED", "message": "无权下载附件", "retryable": False}, state.next_request_id("download-denied"))
                return
            if self._consume_fail("download"):
                self._send_json(503, {"code": "UNAVAILABLE", "message": "附件下载失败，请重新读取", "retryable": True}, state.next_request_id("download-fail"))
                return
            ref_id = (query.get("ref_id") or [""])[0]
            purpose = (query.get("purpose") or [""])[0]
            if not ref_id or not purpose:
                self._send_json(400, {"code": "INVALID_INPUT", "message": "下载参数无效", "retryable": False}, state.next_request_id("download-input"))
                return
            ref = state.refs.get(ref_id)
            if not ref or not ref.get("bound") or ref["app"] != state.defaults["app_id"] or ref["pool"] != info["pool"]:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "引用不存在或不可见", "retryable": False}, state.next_request_id("download-notvisible"))
                return
            obj = state.objects.get(ref["object_id"])
            if not obj:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "对象不存在或不可见", "retryable": False}, state.next_request_id("download-notvisible"))
                return
            data = obj["bytes"]
            request_id = state.next_request_id("download")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{obj["filename"]}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Request-Id", request_id)
            self.end_headers()
            self.wfile.write(data)
            self._record("GET", "/v1/downloads", 200, request_id)

        # ---- POST ----
        def do_POST(self):  # noqa: N802
            with state.lock:
                self._handle_post()

        def _handle_post(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/__fixture/reset":
                state.reset()
                self._send_json(200, {"ok": True, "state": state.summary()}, "req-fixture-reset")
                return
            if path == "/__fixture/state":
                body = self._json_body()
                self._apply_control(body)
                self._send_json(200, {"ok": True, "state": state.summary()}, "req-fixture-state")
                return
            if path == "/v1/auth/logout":
                self._handle_logout()
                return
            if path == "/v1/auth/revoke":
                self._handle_revoke()
                return
            if path == "/v1/contexts":
                self._handle_contexts()
                return
            if path == "/v1/uploads":
                self._handle_uploads()
                return
            if path == "/v1/references":
                self._handle_references()
                return
            self._error(404, "NOT_VISIBLE", "资源不存在或不可见", "notfound")

        def _apply_control(self, body: dict) -> None:
            if "role" in body and body["role"] in ROLE_ACTIONS:
                state.role = body["role"]
            if "pool" in body and body["pool"] in ("P", "Q"):
                state.pool = body["pool"]
            for key in ("sessionExpired", "empty", "badEntry", "dictionaryEmpty", "uploadDisconnectOnce", "badRedirectOrigin"):
                if key in body:
                    attr = {
                        "sessionExpired": "session_expired",
                        "empty": "empty",
                        "badEntry": "bad_entry",
                        "dictionaryEmpty": "dictionary_empty",
                        "uploadDisconnectOnce": "upload_disconnect_once",
                        "badRedirectOrigin": "bad_redirect_origin",
                    }[key]
                    setattr(state, attr, bool(body[key]))
            if "failNext" in body:
                state.fail_next = str(body["failNext"] or "")
            if "delayConfigMs" in body:
                try:
                    state.delay_config_ms = max(0, min(5000, int(body["delayConfigMs"])))
                except (TypeError, ValueError):
                    state.delay_config_ms = 0
            if "runtimeConfig" in body and isinstance(body["runtimeConfig"], dict):
                state.runtime_config = copy.deepcopy(body["runtimeConfig"])

        def _handle_contexts(self):
            token, info = self._require_session("context")
            if not info:
                return
            if not self._require_csrf(info, "context"):
                return
            idem = self._idem_key("context")
            if not idem:
                return
            body = self._json_body()
            request_id = state.next_request_id("context")
            cache_key = f"context:{idem}"
            if cache_key in state.idempotency:
                cached = copy.deepcopy(state.idempotency[cache_key]["body"])
                cached["request_id"] = request_id
                self._send_json(200, cached, request_id, method="POST", path="/v1/contexts", idem=idem)
                return
            required = ("entry_id", "tenant_id", "member_id", "org_id")
            if any(not isinstance(body.get(key), str) or not body.get(key) for key in required):
                self._send_json(400, {"code": "INVALID_INPUT", "message": "上下文参数无效", "retryable": False}, request_id)
                return
            if state.bad_entry and body["entry_id"] == "webX":
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "入口不存在或不可见", "retryable": False}, state.next_request_id("entry-error"))
                return
            expected = state.entry(info["pool"])
            if any(body[key] != expected[key] for key in required):
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "入口或组织不在当前可见范围内", "retryable": False}, request_id)
                return
            state.context_revision += 1
            context_ref = f"ctx-{state.app}-{info['pool']}-{state.context_revision}"
            ctx_body = {
                "context_ref": context_ref,
                "expires_at": iso_after(1800),
                "revision": state.context_revision,
                "app_id": state.defaults["app_id"],
                "request_id": request_id,
            }
            state.contexts[context_ref] = {"pool": info["pool"], "entry_id": body["entry_id"], "revision": state.context_revision}
            state.idempotency[cache_key] = {"body": copy.deepcopy(ctx_body)}
            state.writes["context"] += 1
            state.writes["total"] += 1
            self._send_json(200, ctx_body, request_id, method="POST", path="/v1/contexts", idem=idem, new_write="context")

        def _handle_logout(self):
            token, info = self._require_session("logout")
            if not info:
                return
            if not self._require_csrf(info, "logout"):
                return
            idem = self._idem_key("logout")
            if not idem:
                return
            body = self._json_body()
            request_id = state.next_request_id("logout")
            cache_key = f"logout:{idem}"
            if cache_key not in state.idempotency:
                if body.get("intent") != "LOCAL":
                    self._send_json(400, {"code": "INVALID_INPUT", "message": "退出意图无效", "retryable": False}, request_id)
                    return
                state.writes["logout"] += 1
                state.writes["total"] += 1
                state.idempotency[cache_key] = {"body": {"status": "ENDED"}}
                state.cookies.pop(token, None)
            self._send_json(200, {"status": "ENDED"}, request_id, set_cookie="hh_r04_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax", method="POST", path="/v1/auth/logout", idem=idem)

        def _handle_revoke(self):
            token, info = self._require_session("revoke")
            if not info:
                return
            if not self._require_csrf(info, "revoke"):
                return
            idem = self._idem_key("revoke")
            if not idem:
                return
            body = self._json_body()
            request_id = state.next_request_id("revoke")
            cache_key = f"revoke:{idem}"
            if cache_key in state.idempotency:
                cached = copy.deepcopy(state.idempotency[cache_key]["body"])
                cached["request_id"] = request_id
                self._send_json(200, cached, request_id, method="POST", path="/v1/auth/revoke", idem=idem)
                return
            if body.get("scope") not in ("SSO", "ALL_DEVICES") or not isinstance(body.get("return_key"), str):
                self._send_json(400, {"code": "INVALID_INPUT", "message": "撤销参数无效", "retryable": False}, request_id)
                return
            payload = {"receipt_id": f"rcpt-{state.app}-{len(state.idempotency) + 1}", "pending": 2, "request_id": request_id}
            state.idempotency[cache_key] = {"body": copy.deepcopy(payload)}
            state.writes["revoke"] += 1
            state.writes["total"] += 1
            self._send_json(200, payload, request_id, method="POST", path="/v1/auth/revoke", idem=idem, new_write="revoke")

        def _handle_uploads(self):
            token, info = self._require_session("upload")
            if not info:
                return
            ctx = self._require_context(info, "upload")
            if not ctx:
                return
            if not self._require_csrf(info, "upload"):
                return
            idem = self._idem_key("upload")
            if not idem:
                return
            raw = self._read_body()
            request_id = state.next_request_id("upload")
            if "file.upload" not in state.actions():
                self._send_json(403, {"code": "DENIED", "message": "无权上传附件", "retryable": False}, state.next_request_id("upload-denied"))
                return
            cache_key = f"upload:{idem}"
            if cache_key in state.idempotency:
                cached = copy.deepcopy(state.idempotency[cache_key]["body"])
                cached["request_id"] = request_id
                self._send_json(200, cached, request_id, method="POST", path="/v1/uploads", idem=idem)
                return
            if self._consume_fail("upload"):
                self._send_json(503, {"code": "UNAVAILABLE", "message": "附件上传暂不可用", "retryable": True}, state.next_request_id("upload-fail"))
                return
            if self._consume_fail("upload_413"):
                self._send_json(413, {"code": "TOO_LARGE", "message": "附件超出大小限制", "retryable": False}, state.next_request_id("upload-too-large"))
                return
            if self._consume_fail("upload_429"):
                self._send_json(429, {"code": "QUOTA", "message": "附件配额不足", "retryable": True}, state.next_request_id("upload-quota"))
                return
            parsed = self._parse_multipart(raw)
            if parsed is None:
                self._send_json(400, {"code": "INVALID_INPUT", "message": "缺少多段表单 file", "retryable": False}, request_id)
                return
            filename, file_bytes = parsed
            if len(file_bytes) > 1024 * 1024:
                self._send_json(413, {"code": "TOO_LARGE", "message": "附件超出大小限制", "retryable": False}, state.next_request_id("upload-too-large"))
                return
            state.upload_counter += 1
            object_id = f"obj-{state.app}-{state.upload_counter}"
            payload = {"object_id": object_id, "expires_at": iso_after(3600), "version": 1, "request_id": request_id}
            state.objects[object_id] = {
                "app": state.defaults["app_id"],
                "pool": info["pool"],
                "filename": filename or f"upload-{state.upload_counter}.bin",
                "bytes": file_bytes,
                "size": len(file_bytes),
                "version": 1,
                "bound_ref_id": None,
            }
            state.idempotency[cache_key] = {"body": copy.deepcopy(payload)}
            state.writes["upload"] += 1
            state.writes["total"] += 1
            if state.upload_disconnect_once:
                state.upload_disconnect_once = False
                # 已写入对象与幂等缓存后断流：客户端应显示写结果未知，刷新不增加写，按原键重试取回同一结果
                self._record("POST", "/v1/uploads", 0, request_id, idem, "upload")
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.connection.close()
                return
            self._send_json(200, payload, request_id, method="POST", path="/v1/uploads", idem=idem, new_write="upload")

        def _parse_multipart(self, raw: bytes) -> tuple[str, bytes] | None:
            content_type = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in content_type or "boundary=" not in content_type:
                return None
            boundary = content_type.split("boundary=", 1)[1].strip().strip('"')
            marker = ("--" + boundary).encode("utf-8")
            for part in raw.split(marker):
                if b"\r\n\r\n" not in part:
                    continue
                head, data = part.split(b"\r\n\r\n", 1)
                if b'name="file"' not in head:
                    continue
                filename = "upload.bin"
                for fragment in head.decode("utf-8", "replace").split(";"):
                    fragment = fragment.strip()
                    if fragment.startswith("filename="):
                        filename = fragment.split("=", 1)[1].strip().strip('"') or filename
                if data.endswith(b"\r\n"):
                    data = data[:-2]
                return filename, data
            return None

        def _handle_references(self):
            token, info = self._require_session("reference")
            if not info:
                return
            ctx = self._require_context(info, "reference")
            if not ctx:
                return
            if not self._require_csrf(info, "reference"):
                return
            idem = self._idem_key("reference")
            if not idem:
                return
            body = self._json_body()
            request_id = state.next_request_id("reference")
            if "file.manage" not in state.actions():
                self._send_json(403, {"code": "DENIED", "message": "无权管理附件引用", "retryable": False}, state.next_request_id("reference-denied"))
                return
            cache_key = f"reference:{idem}"
            if cache_key in state.idempotency:
                cached = copy.deepcopy(state.idempotency[cache_key]["body"])
                cached["request_id"] = request_id
                self._send_json(200, cached, request_id, method="POST", path="/v1/references", idem=idem)
                return
            if self._consume_fail("reference"):
                self._send_json(503, {"code": "UNAVAILABLE", "message": "引用操作暂不可用", "retryable": True}, state.next_request_id("reference-fail"))
                return
            action = body.get("action")
            object_id = body.get("object_id")
            expected = body.get("expected_version")
            if action not in ("BIND", "UNBIND") or not isinstance(object_id, str) or not isinstance(expected, int):
                self._send_json(400, {"code": "INVALID_INPUT", "message": "引用参数无效", "retryable": False}, request_id)
                return
            obj = state.objects.get(object_id)
            if not obj or obj["app"] != state.defaults["app_id"] or obj["pool"] != info["pool"]:
                self._send_json(404, {"code": "NOT_VISIBLE", "message": "对象不存在或不可见", "retryable": False}, request_id)
                return
            if action == "BIND":
                if expected != obj["version"]:
                    self._send_json(409, {"code": "CONFLICT", "message": "数据版本冲突，请刷新后重试", "retryable": False}, request_id)
                    return
                state.ref_counter += 1
                ref_id = f"ref-{state.app}-{state.ref_counter}"
                version = expected + 1
                state.refs[ref_id] = {
                    "app": state.defaults["app_id"],
                    "pool": info["pool"],
                    "object_id": object_id,
                    "owner_ref": str(body.get("owner_ref") or ""),
                    "purpose": str(body.get("purpose") or ""),
                    "version": version,
                    "bound": True,
                }
                obj["bound_ref_id"] = ref_id
                payload = {"ref_id": ref_id, "version": version, "request_id": request_id}
            else:
                ref_id = body.get("ref_id")
                ref = state.refs.get(ref_id) if isinstance(ref_id, str) else None
                if not ref or not ref["bound"] or ref["app"] != state.defaults["app_id"] or ref["pool"] != info["pool"]:
                    self._send_json(404, {"code": "NOT_VISIBLE", "message": "引用不存在或不可见", "retryable": False}, request_id)
                    return
                if expected != ref["version"]:
                    self._send_json(409, {"code": "CONFLICT", "message": "数据版本冲突，请刷新后重试", "retryable": False}, request_id)
                    return
                ref["version"] = expected + 1
                ref["bound"] = False
                obj["bound_ref_id"] = None
                payload = {"ref_id": ref_id, "version": ref["version"], "request_id": request_id}
            state.idempotency[cache_key] = {"body": copy.deepcopy(payload)}
            state.writes["reference"] += 1
            state.writes["total"] += 1
            self._send_json(200, payload, request_id, method="POST", path="/v1/references", idem=idem, new_write="reference")

        do_PUT = None  # type: ignore[assignment]

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", choices=["a", "b"], required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--static-dir", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    state = FixtureState(args.app, args.static_dir, args.config)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    server.daemon_threads = True
    print(json.dumps({"ready": True, "app": args.app, "port": args.port, "base": f"http://{args.host}:{args.port}"}), flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
