#!/usr/bin/env python3
"""U11 验收统一工作台：隔离 HTTP 夹具 + 真实 Chromium + 真实 HTTP 场景验证。

本入口只使用允许路径内的隔离夹具与真实浏览器/HTTP 客户端，输出脱敏后的验收报告与
截图清单。它验证路由隔离、普通成员安全中心、管理授权与撤权、三视口无溢出、键盘焦点、
双端主题、V3-A10 跨标签页上下文、V3-G02 运行配置门禁和 V3-G03 资源预览计划保护。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
import platform
import secrets
import shutil
import socket
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
APP_HTML = HERE / "app.html"
REPORT_NAME = "acceptance-report.json"
FIXED_AUDIT_TIME = "2027-01-01T12:00:00+08:00"
BOOTSTRAP_REQUEST_ID = "req-U11-BOOTSTRAP-0001"
LONG_DEPARTMENT = "企业数字化转型与全球供应链协同运营管理中心（华东区域事业部）"
ERROR_200 = (
    "请求处理失败：企业成员导入校验未通过。错误详情：第1行字段格式不符合平台校验规则，请修正后重新提交。"
    "错误详情：第2行字段格式不符合平台校验规则，请修正后重新提交。错误详情：第3行字段格式不符合平台校验规则，请修正后重新提交。"
    "错误详情：第4行字段格式不符合平台校验规则，请修正后重新提交。错误详情：第5行字段格式不符合平台校验规则，请修正后重新提交。"
    "错误详情：第6行字段格式不符合平台校验规则，请修正后"
)
if len(ERROR_200) != 200:
    # 合成 200 字错误样本必须与 U10 矩阵保持完全一致，长度偏差直接拒绝运行。
    raise RuntimeError(f"U11 合成错误文案长度必须为 200，当前为 {len(ERROR_200)}")

ROLES = {
    "role-admin": {"name": "平台管理员", "permissions": ["directory.manage", "grants.manage", "audit.read", "resources.manage"]},
    "role-directory-manager": {"name": "组织与成员管理员", "permissions": ["directory.manage"]},
    "role-grants-manager": {"name": "授权管理员", "permissions": ["grants.manage"]},
    "role-auditor": {"name": "审计员", "permissions": ["audit.read"]},
    "role-resource-manager": {"name": "资源管理员", "permissions": ["resources.manage"]},
}

USERS = {
    "admin": {
        "password": "Fixture-Admin-2027!",
        "display_name": "平台管理员",
        "subject_id": "u-admin",
        "memberships": ["T1", "T2"],
    },
    "admin2": {
        "password": "Fixture-Admin2-2027!",
        "display_name": "第二管理员",
        "subject_id": "u-admin2",
        "memberships": ["T1"],
    },
    "member": {
        "password": "Fixture-Member-2027!",
        "display_name": "普通成员",
        "subject_id": "u-member",
        "memberships": ["T1"],
    },
}

TENANTS = {"T1": {"name": "甲租户示例集团"}, "T2": {"name": "乙租户示例集团"}}
VIEWPORTS = [
    {"id": "1440x900", "width": 1440, "height": 900},
    {"id": "1280x720", "width": 1280, "height": 720},
    {"id": "390x844", "width": 390, "height": 844},
]

CONFIGS = {
    "a": {
        "schemaVersion": "hh-runtime-config/1.0",
        "configVersion": "2027.01.01-a",
        "entryOrigin": "/deploy/a/login",
        "defaultTenant": "T1",
        "appName": "HH Framework 验收工作台 A",
        "theme": "light",
        "locale": "zh-CN",
    },
    "b": {
        "schemaVersion": "hh-runtime-config/1.0",
        "configVersion": "2027.01.01-b",
        "entryOrigin": "/deploy/b/login",
        "defaultTenant": "T2",
        "appName": "HH Framework 验收工作台 B",
        "theme": "light",
        "locale": "zh-CN",
    },
    "a-ext": {
        "schemaVersion": "hh-runtime-config/1.0",
        "configVersion": "2027.01.01-ext",
        "entryOrigin": "https://evil.example/login",
        "defaultTenant": "T1",
        "appName": "HH Framework 验收工作台 A",
        "theme": "light",
        "locale": "zh-CN",
    },
    "a-unknown": {
        "schemaVersion": "hh-runtime-config/1.0",
        "configVersion": "2027.01.01-unknown",
        "entryOrigin": "/deploy/a-unknown/login",
        "defaultTenant": "T1",
        "appName": "HH Framework 验收工作台 A",
        "theme": "light",
        "locale": "zh-CN",
        "debugMode": True,
    },
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def canonical_digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(text.encode("utf-8"))


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


class FixtureState:
    """隔离验收夹具的内存状态；所有写入在锁内完成并记录脱敏审计。"""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.request_seq = 0
        self.token_seq = 0
        self.preview_seq = 0
        self.member_seq = 0
        self.sessions: dict[str, dict[str, Any]] = {}
        self.users = USERS
        self.tenants = TENANTS
        self.roles = ROLES
        self.user_roles: dict[str, dict[str, list[str]]] = {
            "admin": {"T1": ["role-admin"], "T2": ["role-admin"]},
            "admin2": {"T1": ["role-admin"]},
            "member": {"T1": []},
        }
        self.members: dict[str, list[dict[str, Any]]] = {
            "T1": [{
                "id": "member",
                "pool_id": "P1",
                "user_id": "u-member",
                "display_name": "普通成员",
                "department": "研发中心",
                "status": "ACTIVE",
                "version": 1,
            }],
            "T2": [],
        }
        self.orgs: dict[str, dict[str, dict[str, Any]]] = {
            "T1": {"dept-001": {"id": "dept-001", "name": "甲租户研发中心", "version": 1, "tenant_id": "T1"}},
            "T2": {"dept-001": {"id": "dept-001", "name": "乙租户市场中心", "version": 1, "tenant_id": "T2"}},
        }
        self.grant_versions = {"T1": 1, "T2": 1}
        self.grant_previews: dict[str, dict[str, Any]] = {}
        self.resource_previews: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
        self.apps: dict[str, dict[str, dict[str, Any]]] = {
            "T1": {"app-demo": {
                "id": "app-demo",
                "name": "示例应用",
                "version": 1,
                "resources": [{"method": "GET", "path": "/v1/members", "name": "成员查询"}],
            }},
            "T2": {"app-demo": {
                "id": "app-demo",
                "name": "示例应用",
                "version": 1,
                "resources": [{"method": "GET", "path": "/v1/members", "name": "成员查询"}],
            }},
        }
        self.audits: dict[str, list[dict[str, Any]]] = {
            "T1": [{
                "request_id": BOOTSTRAP_REQUEST_ID,
                "tenant_id": "T1",
                "actor_id": "system",
                "object_id": "admin",
                "action": "bootstrap.admin.activated",
                "outcome": "SUCCESS",
                "occurred_at": FIXED_AUDIT_TIME,
                "app_id": "app-demo",
                "diff": "首次管理员激活（合成夹具初态）",
            }],
            "T2": [{
                "request_id": "req-U11-BOOTSTRAP-0002",
                "tenant_id": "T2",
                "actor_id": "system",
                "object_id": "admin",
                "action": "bootstrap.admin.activated",
                "outcome": "SUCCESS",
                "occurred_at": FIXED_AUDIT_TIME,
                "app_id": "app-demo",
                "diff": "首次管理员激活（乙租户合成夹具初态）",
            }],
        }

    def next_request_id(self) -> str:
        with self.lock:
            self.request_seq += 1
            return f"req-U11-{self.request_seq:06d}"

    def next_preview(self, prefix: str) -> str:
        self.preview_seq += 1
        return f"{prefix}-{self.preview_seq:06d}"

    def audit(self, tenant_id: str, actor_id: str, action: str, object_id: str,
              outcome: str, diff: str, request_id: str) -> None:
        self.audits.setdefault(tenant_id, []).append({
            "request_id": request_id,
            "tenant_id": tenant_id,
            "actor_id": actor_id,
            "object_id": object_id,
            "action": action,
            "outcome": outcome,
            "occurred_at": FIXED_AUDIT_TIME,
            "app_id": "app-demo",
            "diff": diff,
        })

    def permissions(self, user_id: str, tenant_id: str) -> list[str]:
        perms: set[str] = set()
        for role_id in self.user_roles.get(user_id, {}).get(tenant_id, []):
            perms.update(self.roles.get(role_id, {}).get("permissions", []))
        return sorted(perms)

    def role_snapshot(self, tenant_id: str) -> list[dict[str, str]]:
        snapshot: list[dict[str, str]] = []
        for user_id, by_tenant in self.user_roles.items():
            for role_id in by_tenant.get(tenant_id, []):
                snapshot.append({"subject_id": self.users[user_id]["subject_id"], "role_id": role_id})
        return sorted(snapshot, key=lambda item: (item["subject_id"], item["role_id"]))

    def member_roles_display(self, member: dict[str, Any], tenant_id: str) -> list[str]:
        if member.get("id") == "member":
            role_ids = self.user_roles["member"].get(tenant_id, [])
            return [self.roles[rid]["name"] for rid in role_ids if rid in self.roles]
        return []

    def session_payload(self, session: dict[str, Any]) -> dict[str, Any]:
        user = self.users[session["user_id"]]
        tenant_id = session["tenant_id"]
        role_ids = self.user_roles.get(session["user_id"], {}).get(tenant_id, [])
        return {
            "user_id": session["user_id"],
            "display_name": user["display_name"],
            "subject_id": user["subject_id"],
            "tenant": {"id": tenant_id, "name": self.tenants[tenant_id]["name"]},
            "tenants": [{"id": tid, "name": self.tenants[tid]["name"]} for tid in user["memberships"]],
            "roles": [self.roles[rid]["name"] for rid in role_ids if rid in self.roles],
            "permissions": self.permissions(session["user_id"], tenant_id),
            "context_version": session["context_version"],
            "theme": session.get("theme", "light"),
            "csrf": session["csrf"],
        }


class FixtureHandler(BaseHTTPRequestHandler):
    """隔离 HTTP 夹具：静态前端制品、运行配置、同源会话与公开 API 契约。"""

    server_version = "HH-U11-Fixture/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    @property
    def state(self) -> FixtureState:
        return self.server.state  # type: ignore[attr-defined]

    def _dispatch(self, method: str) -> None:
        self.req_id = self.state.next_request_id()
        parsed = urllib.parse.urlsplit(self.path)
        self.route_path = parsed.path
        self.query = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()}
        try:
            if method == "GET" and self.route_path.startswith("/deploy/"):
                self._serve_deploy()
                return
            if self.route_path.startswith("/v1/"):
                self._api(method)
                return
            self._send_json(404, {"code": "NOT_FOUND", "message": "接口不存在"})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _serve_deploy(self) -> None:
        parts = self.route_path.split("/")
        deploy_id = parts[2] if len(parts) > 2 else ""
        rest = "/".join(parts[3:])
        if deploy_id not in CONFIGS:
            self._send_json(404, {"code": "DEPLOY_NOT_FOUND", "message": "部署不存在"})
            return
        if rest == "runtime-config.json":
            payload = json.dumps(CONFIGS[deploy_id], ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Request-ID", self.req_id)
            self.end_headers()
            self.wfile.write(payload)
            return
        payload = APP_HTML.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-ID", self.req_id)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, status: int, data: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        body = dict(data)
        body.setdefault("request_id", self.req_id)
        payload = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-ID", self.req_id)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _drop_connection(self) -> None:
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.connection.close()
        except OSError:
            pass

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > 1024 * 1024:
            self._send_json(413, {"code": "PAYLOAD_TOO_LARGE", "message": "请求体过大"})
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"code": "INVALID_JSON", "message": "请求体不是合法 JSON"})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"code": "INVALID_JSON", "message": "请求体必须是对象"})
            return None
        return data

    def _session(self) -> tuple[str | None, dict[str, Any] | None]:
        cookie_header = self.headers.get("Cookie") or ""
        token = None
        for part in cookie_header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "hh_u11_sid":
                token = value
                break
        if not token:
            return None, None
        with self.state.lock:
            session = self.state.sessions.get(token)
            if session is None:
                return None, None
            return token, session

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host") or ""
        return origin.rstrip("/") == f"http://{host}"

    def _guard(self, need_csrf: bool = True) -> tuple[str | None, dict[str, Any] | None, bool]:
        token, session = self._session()
        if session is None:
            self._send_json(401, {"code": "UNAUTHENTICATED", "message": "请先登录"})
            return token, session, False
        if not self._origin_ok():
            self._send_json(403, {"code": "ORIGIN_MISMATCH", "message": "请求来源不一致"})
            return token, session, False
        if need_csrf and self.headers.get("X-CSRF-Token") != session["csrf"]:
            self._send_json(403, {"code": "CSRF_INVALID", "message": "CSRF 校验失败"})
            return token, session, False
        return token, session, True

    def _has_perm(self, session: dict[str, Any], permission: str) -> bool:
        return permission in self.state.permissions(session["user_id"], session["tenant_id"])

    def _deny(self, session: dict[str, Any], action: str, object_id: str, message: str) -> None:
        with self.state.lock:
            self.state.audit(session["tenant_id"], session["user_id"], action, object_id, "REJECTED",
                             "权限不足被拒绝（脱敏）", self.req_id)
        self._send_json(403, {"code": "FORBIDDEN", "message": message})

    def _api(self, method: str) -> None:
        path = self.route_path
        if method == "POST" and path == "/v1/auth/login":
            self._login()
            return
        if method == "GET" and path == "/v1/session":
            _, session = self._session()
            if session is None:
                self._send_json(401, {"code": "UNAUTHENTICATED", "message": "未登录"})
                return
            with self.state.lock:
                payload = self.state.session_payload(session)
            self._send_json(200, {"session": payload})
            return
        if method == "GET":
            self._api_get(path)
        elif method == "POST":
            self._api_post(path)
        else:
            self._send_json(405, {"code": "METHOD_NOT_ALLOWED", "message": "方法不支持"})

    def _login(self) -> None:
        if not self._origin_ok():
            self._send_json(403, {"code": "ORIGIN_MISMATCH", "message": "登录来源不一致"})
            return
        body = self._read_json()
        if body is None:
            return
        username = str(body.get("username") or "")
        password = str(body.get("password") or "")
        user = self.state.users.get(username)
        if not user or user["password"] != password:
            self._send_json(401, {"code": "INVALID_CREDENTIALS", "message": "账号或密码错误"})
            return
        token = secrets.token_urlsafe(24)
        with self.state.lock:
            session = {
                "user_id": username,
                "tenant_id": user["memberships"][0],
                "context_version": 1,
                "csrf": secrets.token_urlsafe(16),
                "theme": "light",
            }
            self.state.sessions[token] = session
            self.state.audit(session["tenant_id"], username, "auth.login", user["subject_id"], "SUCCESS",
                             "同源会话登录成功（合成夹具）", self.req_id)
            payload = self.state.session_payload(session)
        self._send_json(200, {"session": payload}, headers={
            "Set-Cookie": f"hh_u11_sid={token}; HttpOnly; SameSite=Lax; Path=/"
        })

    def _api_get(self, path: str) -> None:
        _, session, ok = self._guard(need_csrf=False)
        if not ok or session is None:
            return
        if path == "/v1/account/security":
            with self.state.lock:
                user = self.state.users[session["user_id"]]
                payload = {
                    "subject_id": user["subject_id"],
                    "display_name": user["display_name"],
                    "tenant": {"id": session["tenant_id"], "name": self.state.tenants[session["tenant_id"]]["name"]},
                }
            self._send_json(200, payload)
            return
        if path == "/v1/directory/members":
            if not self._has_perm(session, "directory.manage"):
                self._deny(session, "directory.members.read", "members", "缺少组织与成员管理授权")
                return
            with self.state.lock:
                tenant = session["tenant_id"]
                members = []
                for member in self.state.members.get(tenant, []):
                    item = dict(member)
                    item["roles"] = self.state.member_roles_display(member, tenant)
                    members.append(item)
            self._send_json(200, {"tenant_id": tenant, "members": members})
            return
        if path == "/v1/directory/orgs":
            if not self._has_perm(session, "directory.manage"):
                self._deny(session, "directory.orgs.read", "orgs", "缺少组织与成员管理授权")
                return
            with self.state.lock:
                tenant = session["tenant_id"]
                context_version = session["context_version"]
                orgs = [dict(item) for item in self.state.orgs.get(tenant, {}).values()]
            delay_ms = 0
            try:
                delay_ms = max(0, min(3000, int(self.query.get("delay_ms") or "0")))
            except ValueError:
                delay_ms = 0
            if delay_ms:
                time.sleep(delay_ms / 1000.0)
            self._send_json(200, {"tenant_id": tenant, "context_version": context_version, "orgs": orgs})
            return
        if path == "/v1/grants/state":
            if not self._has_perm(session, "grants.manage"):
                self._deny(session, "grants.state.read", "grants", "缺少授权管理权限")
                return
            with self.state.lock:
                tenant = session["tenant_id"]
                if tenant != "T1":
                    self._send_json(404, {"code": "MEMBER_NOT_FOUND", "message": "当前租户没有目标成员"})
                    return
                roles = [{"id": rid, "name": self.state.roles[rid]["name"]} for rid in self.state.roles if rid != "role-admin"]
                payload = {
                    "member_id": "member",
                    "roles": roles,
                    "member_roles": list(self.state.user_roles["member"].get(tenant, [])),
                    "version": self.state.grant_versions[tenant],
                }
            self._send_json(200, payload)
            return
        if path == "/v1/audit":
            if not self._has_perm(session, "audit.read"):
                self._deny(session, "audit.read", "audit", "缺少审计查询权限")
                return
            with self.state.lock:
                tenant = session["tenant_id"]
                items = list(self.state.audits.get(tenant, []))
            request_id = self.query.get("request_id")
            action = self.query.get("action")
            object_id = self.query.get("object_id")
            if request_id:
                items = [item for item in items if item["request_id"] == request_id]
            if action:
                items = [item for item in items if item["action"] == action]
            if object_id:
                items = [item for item in items if item["object_id"] == object_id]
            self._send_json(200, {"items": items, "total": len(items)})
            return
        if path == "/v1/resources":
            if not self._has_perm(session, "resources.manage"):
                self._deny(session, "resources.read", "resources", "缺少资源管理权限")
                return
            with self.state.lock:
                tenant = session["tenant_id"]
                app = self.state.apps[tenant]["app-demo"]
                payload = {
                    "app": json.loads(json.dumps(app)),
                    "role_snapshot": self.state.role_snapshot(tenant),
                    "grants_count": len(self.state.role_snapshot(tenant)),
                }
            self._send_json(200, payload)
            return
        self._send_json(404, {"code": "NOT_FOUND", "message": "接口不存在"})

    def _api_post(self, path: str) -> None:
        if path == "/v1/directory/member":
            self._create_member()
            return
        if path == "/v1/directory/org/update":
            self._update_org()
            return
        if path == "/v1/grants":
            self._grants()
            return
        if path == "/v1/resources/sync/preview":
            self._resource_preview()
            return
        if path == "/v1/resources/sync/apply":
            self._resource_apply()
            return
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        body = self._read_json()
        if body is None:
            return
        if path == "/v1/auth/logout":
            cookie_header = self.headers.get("Cookie") or ""
            token = None
            for part in cookie_header.split(";"):
                name, _, value = part.strip().partition("=")
                if name == "hh_u11_sid":
                    token = value
                    break
            with self.state.lock:
                if token:
                    self.state.sessions.pop(token, None)
            self._send_json(200, {"ok": True}, headers={"Set-Cookie": "hh_u11_sid=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"})
            return
        if path == "/v1/auth/context":
            tenant_id = str(body.get("tenant_id") or "")
            with self.state.lock:
                if tenant_id not in self.state.users[session["user_id"]]["memberships"]:
                    self._send_json(403, {"code": "TENANT_FORBIDDEN", "message": "当前账号不属于目标租户"})
                    return
                session["tenant_id"] = tenant_id
                session["context_version"] += 1
                self.state.audit(tenant_id, session["user_id"], "auth.context.switch", tenant_id, "SUCCESS",
                                 "切换租户上下文（脱敏）", self.req_id)
                payload = self.state.session_payload(session)
            self._send_json(200, {"session": payload})
            return
        if path == "/v1/preferences/theme":
            theme = str(body.get("theme") or "")
            if theme not in ("light", "dark"):
                self._send_json(400, {"code": "THEME_INVALID", "message": "主题值非法"})
                return
            with self.state.lock:
                session["theme"] = theme
                payload = self.state.session_payload(session)
            self._send_json(200, {"session": payload})
            return
        self._send_json(404, {"code": "NOT_FOUND", "message": "接口不存在"})

    def _create_member(self) -> None:
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        if not self._has_perm(session, "directory.manage"):
            self._deny(session, "member.create", "members", "缺少组织与成员管理授权")
            return
        body = self._read_json()
        if body is None:
            return
        idem = self.headers.get("Idempotency-Key") or ""
        if not idem:
            self._send_json(400, {"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "缺少幂等键"})
            return
        member = body.get("member") if isinstance(body.get("member"), dict) else {}
        display_name = str(member.get("display_name") or "").strip()
        department = str(member.get("department") or "").strip()
        tenant = session["tenant_id"]
        with self.state.lock:
            cached = self.state.idempotency.get((tenant, idem))
            if cached is not None:
                status, payload = cached
                self._send_json(status, payload, headers={"Idempotency-Replayed": "true"})
                return
            if display_name == "触发200字错误":
                self.state.audit(tenant, session["user_id"], "member.create.failed", "members", "FAILED",
                                 "创建成员校验失败（脱敏）", self.req_id)
                payload = {"code": "VALIDATION_ERROR", "message": ERROR_200, "request_id": self.req_id}
                self._send_json(422, payload)
                return
            if not display_name:
                self._send_json(400, {"code": "VALIDATION_ERROR", "message": "成员姓名不能为空"})
                return
            self.state.member_seq += 1
            new_id = f"m-{self.state.member_seq:04d}"
            record = {
                "id": new_id,
                "pool_id": str(member.get("pool_id") or "P1"),
                "user_id": str(member.get("user_id") or "u-created"),
                "display_name": display_name,
                "department": department or "未分配部门",
                "status": "ACTIVE",
                "version": 1,
            }
            self.state.members.setdefault(tenant, []).append(record)
            self.state.audit(tenant, session["user_id"], "member.create", new_id, "SUCCESS",
                             f"创建成员（部门长度 {len(record['department'])}）", self.req_id)
            payload = {"id": new_id, "version": 1, "request_id": self.req_id, "member": dict(record)}
            self.state.idempotency[(tenant, idem)] = (201, payload)
        self._send_json(201, payload)

    def _update_org(self) -> None:
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        if not self._has_perm(session, "directory.manage"):
            self._deny(session, "org.update", "orgs", "缺少组织与成员管理授权")
            return
        body = self._read_json()
        if body is None:
            return
        org_id = str(body.get("id") or "")
        name = str(body.get("name") or "").strip()
        context_header = self.headers.get("X-HH-Context") or ""
        with self.state.lock:
            tenant = session["tenant_id"]
            expected_context = f"{tenant}:{session['context_version']}"
            if context_header != expected_context:
                self.state.audit(tenant, session["user_id"], "org.update", org_id, "REJECTED",
                                 "上下文版本失效，提交被拒绝且零写入", self.req_id)
                self._send_json(409, {
                    "code": "CONTEXT_STALE", "message": "上下文已失效，请刷新后重试",
                    "current_context_version": session["context_version"], "tenant_id": tenant,
                })
                return
            org = self.state.orgs.get(tenant, {}).get(org_id)
            if org is None:
                self._send_json(404, {"code": "ORG_NOT_FOUND", "message": "部门不存在"})
                return
            try:
                expected_version = int(body.get("expected_version", -1))
            except (TypeError, ValueError):
                expected_version = -1
            if expected_version != org["version"]:
                self.state.audit(tenant, session["user_id"], "org.update", org_id, "REJECTED",
                                 "版本冲突，提交被拒绝且零写入", self.req_id)
                self._send_json(409, {"code": "VERSION_CONFLICT", "message": "数据版本冲突"})
                return
            org["name"] = name
            org["version"] += 1
            self.state.audit(tenant, session["user_id"], "org.update", org_id, "SUCCESS",
                             "更新部门名称（脱敏）", self.req_id)
            payload = dict(org)
            payload["request_id"] = self.req_id
        self._send_json(200, payload)

    def _grants(self) -> None:
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        if not self._has_perm(session, "grants.manage"):
            self._deny(session, "grants.update", "grants", "缺少授权管理权限")
            return
        body = self._read_json()
        if body is None:
            return
        member_id = str(body.get("member_id") or "")
        role_id = str(body.get("role_id") or "")
        operation = str(body.get("operation") or "grant")
        mode = str(body.get("mode") or "PREVIEW").upper()
        reason = str(body.get("reason") or "")
        try:
            expected_version = int(body.get("expected_version", -1))
        except (TypeError, ValueError):
            expected_version = -1
        with self.state.lock:
            tenant = session["tenant_id"]
            if tenant != "T1" or member_id != "member" or role_id not in self.state.roles or role_id == "role-admin" or operation not in ("grant", "revoke"):
                self._send_json(400, {"code": "INVALID_REQUEST", "message": "授权参数非法"})
                return
            current_roles = self.state.user_roles["member"].setdefault(tenant, [])
            version = self.state.grant_versions[tenant]
            if mode == "PREVIEW":
                if expected_version != version:
                    self.state.audit(tenant, session["user_id"], "grant.preview", member_id, "REJECTED",
                                     "版本冲突预览被拒绝且零写入", self.req_id)
                    self._send_json(409, {"code": "VERSION_CONFLICT", "message": "授权版本已变化，请刷新后重试"})
                    return
                added = [role_id] if operation == "grant" and role_id not in current_roles else []
                removed = [role_id] if operation == "revoke" and role_id in current_roles else []
                digest = canonical_digest({
                    "kind": "grant", "tenant": tenant, "member_id": member_id, "role_id": role_id,
                    "operation": operation, "expected_version": expected_version, "actor": session["user_id"],
                })
                preview_ref = self.state.next_preview("gpv")
                self.state.grant_previews[preview_ref] = {
                    "tenant": tenant, "actor": session["user_id"], "digest": digest,
                    "expected_version": expected_version, "used": False,
                    "expires_at": time.time() + 600, "member_id": member_id, "role_id": role_id,
                    "operation": operation, "reason": reason,
                }
                self._send_json(200, {
                    "mode": "PREVIEW", "added": added, "removed": removed, "blocked": [], "unchanged": [],
                    "version": version, "preview_ref": preview_ref,
                })
                return
            if mode != "APPLY":
                self._send_json(400, {"code": "INVALID_MODE", "message": "不支持的授权模式"})
                return
            preview_ref = str(body.get("preview_ref") or "")
            preview = self.state.grant_previews.get(preview_ref)
            if preview is None or preview.get("tenant") != tenant:
                self._send_json(404, {"code": "PREVIEW_NOT_FOUND", "message": "预览计划不存在或已过期"})
                return
            digest = canonical_digest({
                "kind": "grant", "tenant": tenant, "member_id": member_id, "role_id": role_id,
                "operation": operation, "expected_version": expected_version, "actor": session["user_id"],
            })
            if preview["actor"] != session["user_id"]:
                self.state.audit(tenant, session["user_id"], "grant.apply", member_id, "REJECTED",
                                 "预览计划操作者不匹配，零写入", self.req_id)
                self._send_json(403, {"code": "PREVIEW_ACTOR_MISMATCH", "message": "预览计划操作者不匹配"})
                return
            if time.time() >= float(preview["expires_at"]):
                self.state.audit(tenant, session["user_id"], "grant.apply", member_id, "REJECTED",
                                 "预览计划已过期，零写入", self.req_id)
                self._send_json(410, {"code": "PREVIEW_EXPIRED", "message": "预览计划已过期，请重新预览"})
                return
            if preview["digest"] != digest:
                self.state.audit(tenant, session["user_id"], "grant.apply", member_id, "REJECTED",
                                 "预览计划被篡改，零写入", self.req_id)
                self._send_json(409, {"code": "PLAN_TAMPERED", "message": "预览计划内容与确认时不一致"})
                return
            if preview["used"]:
                self._send_json(409, {"code": "PREVIEW_USED", "message": "预览计划已使用"})
                return
            if expected_version != version:
                self.state.audit(tenant, session["user_id"], "grant.apply", member_id, "REJECTED",
                                 "授权版本冲突，零写入", self.req_id)
                self._send_json(409, {"code": "VERSION_CONFLICT", "message": "授权版本已变化，请刷新后重试"})
                return
            preview["used"] = True
            added: list[str] = []
            removed: list[str] = []
            if operation == "grant" and role_id not in current_roles:
                current_roles.append(role_id)
                added.append(role_id)
            elif operation == "revoke" and role_id in current_roles:
                current_roles.remove(role_id)
                removed.append(role_id)
            self.state.grant_versions[tenant] += 1
            new_version = self.state.grant_versions[tenant]
            action_name = "grant.revoke" if operation == "revoke" else "grant.apply"
            self.state.audit(tenant, session["user_id"], action_name, member_id, "SUCCESS",
                             f"{'撤销' if operation == 'revoke' else '授予'}角色 {role_id}（脱敏）", self.req_id)
            self._send_json(200, {
                "mode": "APPLY", "action": action_name, "added": added, "removed": removed,
                "blocked": [], "unchanged": [], "version": new_version, "preview_ref": preview_ref,
            })

    @staticmethod
    def _normalize_changes(changes: Any) -> list[dict[str, str]]:
        normalized: list[dict[str, str]] = []
        if not isinstance(changes, list):
            return normalized
        for item in changes:
            if isinstance(item, dict):
                normalized.append({
                    "method": str(item.get("method") or "GET").upper(),
                    "path": str(item.get("path") or ""),
                    "name": str(item.get("name") or ""),
                })
        return sorted(normalized, key=lambda row: (row["method"], row["path"], row["name"]))

    def _resource_preview(self) -> None:
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        if not self._has_perm(session, "resources.manage"):
            self._deny(session, "resource.sync.preview", "resources", "缺少资源管理权限")
            return
        body = self._read_json()
        if body is None:
            return
        app_id = str(body.get("app_id") or "app-demo")
        changes = self._normalize_changes(body.get("changes"))
        try:
            expected_version = int(body.get("expected_version", -1))
        except (TypeError, ValueError):
            expected_version = -1
        try:
            ttl_ms = int(body.get("ttl_ms", 300000))
        except (TypeError, ValueError):
            ttl_ms = 300000
        with self.state.lock:
            tenant = session["tenant_id"]
            app = self.state.apps.get(tenant, {}).get(app_id)
            if app is None:
                self._send_json(404, {"code": "APP_NOT_FOUND", "message": "应用不存在"})
                return
            if expected_version != app["version"]:
                self.state.audit(tenant, session["user_id"], "resource.sync.preview", app_id, "REJECTED",
                                 "资源版本冲突，预览被拒绝且零写入", self.req_id)
                self._send_json(409, {"code": "VERSION_CONFLICT", "message": "资源版本已变化，请刷新后重试"})
                return
            existing = {(item["method"], item["path"]) for item in app["resources"]}
            added = [f"{item['method']} {item['path']}" for item in changes if (item["method"], item["path"]) not in existing]
            digest = canonical_digest({
                "kind": "resource", "tenant": tenant, "app_id": app_id,
                "changes": changes, "expected_version": expected_version, "actor": session["user_id"],
            })
            preview_ref = self.state.next_preview("rpv")
            expires_at = time.time() + ttl_ms / 1000.0
            self.state.resource_previews[preview_ref] = {
                "tenant": tenant, "actor": session["user_id"], "app_id": app_id,
                "changes": changes, "expected_version": expected_version, "digest": digest,
                "used": False, "expires_at": expires_at,
            }
            role_snapshot = self.state.role_snapshot(tenant)
            self.state.audit(tenant, session["user_id"], "resource.sync.preview", app_id, "SUCCESS",
                             f"资源同步预览新增接口 {len(added)} 个，角色快照不变", self.req_id)
            self._send_json(200, {
                "preview_ref": preview_ref, "digest": digest,
                "diff": {"added": added, "removed": [], "changed": []},
                "version": app["version"], "role_snapshot": role_snapshot,
                "grants_count": len(role_snapshot), "expires_at": expires_at,
            })

    def _resource_apply(self) -> None:
        _, session, ok = self._guard(need_csrf=True)
        if not ok or session is None:
            return
        if not self._has_perm(session, "resources.manage"):
            self._deny(session, "resource.sync.apply", "resources", "缺少资源管理权限")
            return
        body = self._read_json()
        if body is None:
            return
        idem = self.headers.get("Idempotency-Key") or ""
        if not idem:
            self._send_json(400, {"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "缺少幂等键"})
            return
        drop_receipt = self.headers.get("X-HH-Drop-Receipt") == "1"
        preview_ref = str(body.get("preview_ref") or "")
        app_id = str(body.get("app_id") or "app-demo")
        changes = self._normalize_changes(body.get("changes"))
        try:
            expected_version = int(body.get("expected_version", -1))
        except (TypeError, ValueError):
            expected_version = -1
        with self.state.lock:
            tenant = session["tenant_id"]
            cached = self.state.idempotency.get((tenant, idem))
            if cached is not None:
                status, payload = cached
                self._send_json(status, payload, headers={"Idempotency-Replayed": "true"})
                return
            preview = self.state.resource_previews.get(preview_ref)
            if preview is None or preview.get("tenant") != tenant:
                self._send_json(404, {"code": "PREVIEW_NOT_FOUND", "message": "预览计划不存在"})
                return
            if preview["actor"] != session["user_id"]:
                self.state.audit(tenant, session["user_id"], "resource.sync.apply", app_id, "REJECTED",
                                 "预览计划操作者不匹配，零写入", self.req_id)
                self._send_json(403, {"code": "PREVIEW_ACTOR_MISMATCH", "message": "预览计划操作者不匹配"})
                return
            if time.time() >= float(preview["expires_at"]):
                self.state.audit(tenant, session["user_id"], "resource.sync.apply", app_id, "REJECTED",
                                 "预览计划已过期，零写入", self.req_id)
                self._send_json(410, {"code": "PREVIEW_EXPIRED", "message": "预览计划已过期，请重新预览"})
                return
            digest = canonical_digest({
                "kind": "resource", "tenant": tenant, "app_id": app_id,
                "changes": changes, "expected_version": expected_version, "actor": session["user_id"],
            })
            if preview["digest"] != digest or preview["app_id"] != app_id:
                self.state.audit(tenant, session["user_id"], "resource.sync.apply", app_id, "REJECTED",
                                 "预览计划被篡改（路径或版本不一致），零写入", self.req_id)
                self._send_json(409, {"code": "PLAN_TAMPERED", "message": "预览计划内容与确认时不一致"})
                return
            if preview["used"]:
                self._send_json(409, {"code": "PREVIEW_USED", "message": "预览计划已使用"})
                return
            app = self.state.apps[tenant].get(app_id)
            if app is None:
                self._send_json(404, {"code": "APP_NOT_FOUND", "message": "应用不存在"})
                return
            if expected_version != app["version"]:
                self.state.audit(tenant, session["user_id"], "resource.sync.apply", app_id, "REJECTED",
                                 "资源版本冲突，零写入", self.req_id)
                self._send_json(409, {"code": "VERSION_CONFLICT", "message": "资源版本已变化"})
                return
            preview["used"] = True
            existing = {(item["method"], item["path"]) for item in app["resources"]}
            added_paths: list[str] = []
            for item in changes:
                key = (item["method"], item["path"])
                if key not in existing:
                    app["resources"].append(dict(item))
                    existing.add(key)
                    added_paths.append(f"{item['method']} {item['path']}")
            app["version"] += 1
            role_snapshot = self.state.role_snapshot(tenant)
            self.state.audit(tenant, session["user_id"], "resource.sync.apply", app_id, "SUCCESS",
                             f"资源同步应用新增 {len(added_paths)} 个接口，未新增角色授权（脱敏）", self.req_id)
            payload = {
                "status": "applied", "preview_ref": preview_ref, "app_id": app_id,
                "version": app["version"], "added_paths": added_paths,
                "resources_count": len(app["resources"]),
                "role_snapshot": role_snapshot, "grants_count": len(role_snapshot),
                "request_id": self.req_id,
            }
            self.state.idempotency[(tenant, idem)] = (200, payload)
            if drop_receipt:
                # 已提交本地事实与幂等回执后主动断开连接，模拟回执丢失。
                self._drop_connection()
                return
        self._send_json(200, payload)


class FixtureServer:
    """在随机本地端口启动隔离夹具；每个场景使用全新状态避免串扰。"""

    def __init__(self) -> None:
        self.state = FixtureState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        self.httpd.daemon_threads = True
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def host(self) -> str:
        return "127.0.0.1"

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def __enter__(self) -> "FixtureServer":
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def record(cases: dict[str, dict[str, dict[str, Any]]], group: str, name: str, ok: bool, detail: str) -> bool:
    status = "passed" if ok else "failed"
    cases.setdefault(group, {})[name] = {"status": status, "detail": detail}
    return bool(ok)


def put(cases: dict[str, dict[str, Any]], name: str, ok: bool, detail: str) -> bool:
    """场景局部扁平用例表写入，供 run_workbench 合并到对应检查键。"""
    cases[name] = {"status": "passed" if ok else "failed", "detail": detail}
    return bool(ok)


def launch_browser(playwright: Any) -> tuple[Any, str]:
    from playwright.sync_api import Error as PlaywrightError

    executable = os.environ.get("HH_CHROMIUM_EXECUTABLE", "").strip()
    candidates = [
        executable,
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
        shutil.which("google-chrome") or "",
        shutil.which("google-chrome-stable") or "",
    ]
    browser_path = next((item for item in candidates if item and Path(item).is_file()), "")
    if not browser_path:
        raise PlaywrightError("未找到 Chromium 浏览器，可通过 HH_CHROMIUM_EXECUTABLE 指定")
    browser = playwright.chromium.launch(
        executable_path=browser_path,
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            "--force-color-profile=srgb",
            "--disable-lcd-text",
            "--font-render-hinting=none",
        ],
    )
    return browser, str(browser.version)


class Recorder:
    """收集某个浏览器流程的截图、断言与网络记录，并即时校验文件完整性。"""

    def __init__(self, out_dir: Path, viewport_id: str, width: int, height: int) -> None:
        self.out_dir = out_dir
        self.viewport_id = viewport_id
        self.width = width
        self.height = height
        self.screenshots: list[dict[str, Any]] = []
        self.assertions: dict[str, dict[str, Any]] = {}

    def check(self, name: str, ok: bool, detail: str) -> bool:
        self.assertions[name] = {"passed": bool(ok), "detail": detail}
        return bool(ok)

    def screenshot(self, page: Any, name: str) -> dict[str, Any]:
        folder = self.out_dir / "screenshots" / self.viewport_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.png"
        page.evaluate("() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); }")
        page.wait_for_timeout(60)
        page.screenshot(path=str(path), full_page=False)
        data = path.read_bytes()
        w, h = png_size(data)
        rel = path.relative_to(self.out_dir).as_posix()
        entry = {
            "id": f"{self.viewport_id}-{name}",
            "viewport": self.viewport_id,
            "name": name,
            "path": rel,
            "sha256": sha256_bytes(data),
            "bytes": len(data),
            "width": w,
            "height": h,
        }
        self.screenshots.append(entry)
        return entry

    def probe(self, page: Any, label: str) -> dict[str, Any]:
        data = page.evaluate(
            """() => {
              const controls = [...document.querySelectorAll('button,a,input,select')].filter((el) => {
                const r = el.getClientRects();
                return r.length > 0 && getComputedStyle(el).visibility !== 'hidden';
              });
              const name = (el) => (el.getAttribute('aria-label') || (el.innerText || '').trim() || el.getAttribute('title') || el.getAttribute('placeholder') || '').trim();
              return {
                innerWidth: window.innerWidth,
                docScrollWidth: document.documentElement.scrollWidth,
                bodyScrollWidth: document.body.scrollWidth,
                missingNames: controls.filter((el) => !name(el)).map((el) => el.tagName + ':' + (el.getAttribute('data-testid') || '')),
                controlCount: controls.length,
                theme: document.documentElement.dataset.theme || '',
                h1: document.querySelector('h1')?.textContent || '',
              };
            }"""
        )
        overflow_ok = int(data["docScrollWidth"]) <= int(data["innerWidth"]) + 1 and int(data["bodyScrollWidth"]) <= int(data["innerWidth"]) + 1
        names_ok = int(data["controlCount"]) > 0 and not data["missingNames"]
        self.check(f"overflow_{label}", overflow_ok,
                   f"{label}: inner={data['innerWidth']} doc={data['docScrollWidth']} body={data['bodyScrollWidth']}")
        self.check(f"accessible_names_{label}", names_ok,
                   f"{label}: 控件 {data['controlCount']} 个，缺少可访问名称 {data['missingNames']}")
        return data


def attach_network(page: Any) -> dict[str, Any]:
    log: dict[str, Any] = {"requests": [], "consoleErrors": [], "httpFailureMessages": []}

    def on_console(msg: Any) -> None:
        if msg.type != "error":
            return
        text = str(msg.text)
        # 预期拒绝样本（401/403/409/422）会触发浏览器资源加载失败日志，与真实脚本异常分开记录。
        if text.startswith("Failed to load resource:"):
            log["httpFailureMessages"].append(text)
        else:
            log["consoleErrors"].append(text)

    page.on("request", lambda req: log["requests"].append({
        "method": req.method, "url": req.url, "resourceType": req.resource_type,
    }))
    page.on("console", on_console)
    page.on("pageerror", lambda err: log["consoleErrors"].append(str(err)))
    return log


def browser_login(page: Any, base: str, username: str, password: str) -> None:
    page.goto(base + "/login", wait_until="load")
    page.wait_for_selector('[data-testid="login-page"]', timeout=15000)
    page.fill('[data-testid="login-username"]', username)
    page.fill('[data-testid="login-password"]', password)
    page.click('[data-testid="login-submit"]')


def read_theme_colors(page: Any) -> dict[str, str]:
    return page.evaluate(
        """() => ({
          theme: document.documentElement.dataset.theme || '',
          bodyBg: getComputedStyle(document.body).backgroundColor,
          pageBgVar: getComputedStyle(document.documentElement).getPropertyValue('--page-bg').trim(),
          surfaceVar: getComputedStyle(document.documentElement).getPropertyValue('--surface').trim(),
        })"""
    )


def run_viewport_journey(browser: Any, viewport: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    vp_id = viewport["id"]
    rec = Recorder(out_dir, vp_id, int(viewport["width"]), int(viewport["height"]))
    result: dict[str, Any] = {
        "id": vp_id, "width": viewport["width"], "height": viewport["height"],
        "assertions": {}, "requestIds": {}, "keyboard": {}, "screenshots": [],
        "theme": {}, "auditTrace": {}, "network": {},
    }
    with FixtureServer() as server:
        base = server.url + "/deploy/a"
        context = browser.new_context(
            viewport={"width": viewport["width"], "height": viewport["height"]},
            locale="zh-CN", timezone_id="Asia/Shanghai", color_scheme="light",
            reduced_motion="reduce", device_scale_factor=1,
        )
        try:
            page = context.new_page()
            net = attach_network(page)
            # 1. 未登录访问管理后台路由 → 登录入口
            page.goto(base + "/admin/directory", wait_until="load")
            page.wait_for_selector('[data-testid="login-page"]', timeout=15000)
            config_version = page.inner_text('[data-testid="config-version"]')
            rec.check("login_entry_redirect_and_config_version", config_version == "2027.01.01-a", f"configVersion={config_version}")
            rec.screenshot(page, "01-login")
            rec.probe(page, "login")

            # 2. 管理员真实登录进入管理后台
            browser_login(page, base, "admin", "Fixture-Admin-2027!")
            page.wait_for_selector('[data-testid="directory-page"]', timeout=15000)
            rec.check("admin_login_enters_directory", page.locator('[data-testid="nav-admin-directory"]').count() == 1
                      and page.locator('[data-testid="nav-admin-grants"]').count() == 1
                      and page.locator('[data-testid="nav-admin-audit"]').count() == 1
                      and page.locator('[data-testid="member-row"]').count() >= 1,
                      "管理员登录后展示管理导航与成员列表")
            rec.screenshot(page, "02-admin-directory")
            rec.probe(page, "admin-directory")

            # 3. 空集合样本
            page.fill('[data-testid="member-search"]', "不存在的成员")
            page.wait_for_selector('[data-testid="empty-state"]', timeout=5000)
            empty_text = page.inner_text('[data-testid="empty-state"]')
            rec.check("empty_collection_sample", "成员列表为空" in empty_text, f"empty={empty_text}")
            rec.screenshot(page, "03-empty-collection")
            rec.probe(page, "empty-collection")
            page.fill('[data-testid="member-search"]', "")

            # 4. 200 字错误样本
            before_members = len(server.state.members["T1"])
            page.fill('[data-testid="member-name"]', "触发200字错误")
            page.click('[data-testid="create-member"]')
            page.wait_for_selector('[data-testid="error-alert"]:not([hidden])', timeout=10000)
            error_text = page.inner_text('[data-testid="error-text"]')
            error_req = page.inner_text('[data-testid="error-request-id"]')
            rec.check("error_200_sample", len(error_text) == 200 and error_req.startswith("req-U11-") and len(server.state.members["T1"]) == before_members,
                      f"errorLength={len(error_text)} requestId={error_req} members={len(server.state.members['T1'])}")
            rec.screenshot(page, "04-error-200")
            rec.probe(page, "error-200")

            # 5. 长部门名 + 双击防重
            page.fill('[data-testid="member-name"]', "测试成员")
            department_value = page.input_value('[data-testid="member-department"]')
            post_before = sum(1 for item in net["requests"] if item["method"] == "POST" and item["url"].endswith("/v1/directory/member"))
            page.locator('[data-testid="create-member"]').dblclick()
            page.wait_for_selector('[data-testid="member-row"]:has-text("测试成员")', timeout=15000)
            page.wait_for_selector('[data-testid="create-success"]:not([hidden])', timeout=5000)
            post_after = sum(1 for item in net["requests"] if item["method"] == "POST" and item["url"].endswith("/v1/directory/member"))
            created = [m for m in server.state.members["T1"] if m["display_name"] == "测试成员"]
            rec.check("double_click_single_mutation",
                      post_after - post_before == 1 and len(created) == 1 and len(server.state.members["T1"]) == before_members + 1,
                      f"doubleClickPosts={post_after - post_before} createdRows={len(created)} total={len(server.state.members['T1'])}")
            rec.check("long_department_sample",
                      len(department_value) >= 20 and created and created[0]["department"] == department_value
                      and page.locator('[data-testid="member-department-cell"]:has-text("企业数字化转型与全球供应链协同运营管理中心")').count() >= 1,
                      f"longDepartmentLength={len(department_value)}")
            rec.screenshot(page, "05-member-created-long-dept")
            rec.probe(page, "member-created")
            # 双击按钮在请求完成后恢复可用
            rec.check("create_button_reenabled", page.is_enabled('[data-testid="create-member"]'), "创建完成后按钮恢复可用")

            # 6. 普通成员安全中心 + 管理页/API 拒绝
            mctx = browser.new_context(
                viewport={"width": viewport["width"], "height": viewport["height"]},
                locale="zh-CN", timezone_id="Asia/Shanghai", color_scheme="light",
                reduced_motion="reduce", device_scale_factor=1,
            )
            mpage = mctx.new_page()
            mnet = attach_network(mpage)
            browser_login(mpage, base, "member", "Fixture-Member-2027!")
            mpage.wait_for_selector('[data-testid="security-page"]', timeout=15000)
            member_subject = mpage.inner_text('[data-testid="security-subject"]')
            member_nav_admin = mpage.locator('[data-testid="nav-admin-directory"]').count()
            rec.check("ordinary_member_security_center", member_subject == "u-member" and member_nav_admin == 0,
                      f"subject={member_subject} adminNavCount={member_nav_admin}")
            rec.screenshot(mpage, "06-member-security")
            rec.probe(mpage, "member-security")

            mpage.goto(base + "/admin/directory", wait_until="load")
            mpage.wait_for_selector('[data-testid="denied-panel"]', timeout=15000)
            denied_text = mpage.inner_text('[data-testid="denied-panel"]')
            pre_grant_denied_req = mpage.get_attribute('[data-testid="denied-panel"]', "data-request-id") or ""
            rec.check("member_admin_page_denied", "无权访问管理后台" in denied_text and pre_grant_denied_req.startswith("req-U11-")
                      and mpage.locator('[data-testid="member-row"]').count() == 0,
                      f"requestId={pre_grant_denied_req}")
            rec.screenshot(mpage, "07-member-admin-denied")
            rec.probe(mpage, "member-admin-denied")
            direct = mpage.evaluate(
                """async () => {
                  const r = await fetch('/v1/directory/members', { credentials: 'same-origin', cache: 'no-store' });
                  let b = {}; try { b = await r.json(); } catch (e) {}
                  return { status: r.status, code: b.code, requestId: b.request_id || r.headers.get('X-Request-ID') };
                }"""
            )
            rec.check("member_admin_api_denied_with_request_id",
                      direct.get("status") == 403 and direct.get("code") == "FORBIDDEN" and str(direct.get("requestId") or "").startswith("req-U11-"),
                      f"status={direct.get('status')} code={direct.get('code')} requestId={direct.get('requestId')}")
            result["requestIds"]["preGrantDenied"] = pre_grant_denied_req

            # 7. 双端主题：管理端切深色后个人端保持一致
            admin_light = read_theme_colors(page)
            page.click('[data-testid="theme-toggle"]')
            page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'", timeout=5000)
            admin_dark = read_theme_colors(page)
            rec.check("admin_theme_dark_applied",
                      admin_dark["theme"] == "dark" and admin_dark["bodyBg"] != admin_light["bodyBg"] and admin_dark["pageBgVar"] != admin_light["pageBgVar"],
                      f"light={admin_light['bodyBg']} dark={admin_dark['bodyBg']} var={admin_dark['pageBgVar']}")
            rec.screenshot(page, "08-admin-dark")
            rec.probe(page, "admin-dark")
            page.click('[data-testid="nav-account-security"]')
            page.wait_for_selector('[data-testid="security-page"]', timeout=10000)
            personal_dark = read_theme_colors(page)
            security_theme_text = page.inner_text('[data-testid="security-theme"]')
            rec.check("theme_consistent_personal_and_admin",
                      personal_dark["theme"] == "dark" and personal_dark["bodyBg"] == admin_dark["bodyBg"]
                      and personal_dark["pageBgVar"] == admin_dark["pageBgVar"] and security_theme_text == "深色",
                      f"admin={admin_dark['bodyBg']} personal={personal_dark['bodyBg']} label={security_theme_text}")
            rec.check("theme_dark_toggle_back_light",
                      True, "稍后在真实页面切回浅色并校验")
            rec.screenshot(page, "09-account-security-dark")
            rec.probe(page, "account-security-dark")
            page.click('[data-testid="theme-toggle"]')
            page.wait_for_function("() => document.documentElement.dataset.theme === 'light'", timeout=5000)
            personal_light = read_theme_colors(page)
            rec.assertions["theme_dark_toggle_back_light"] = {
                "passed": bool(personal_light["theme"] == "light" and personal_light["bodyBg"] != personal_dark["bodyBg"]),
                "detail": f"dark={personal_dark['bodyBg']} light={personal_light['bodyBg']}",
            }

            # 8. 管理员授予角色
            page.click('[data-testid="nav-admin-grants"]')
            page.wait_for_selector('[data-testid="grants-page"]', timeout=10000)
            page.select_option('[data-testid="grant-member"]', "member")
            page.select_option('[data-testid="grant-role"]', "role-directory-manager")
            page.select_option('[data-testid="grant-operation"]', "grant")
            page.click('[data-testid="grant-preview"]')
            page.wait_for_selector('[data-testid="grant-preview-panel"]:not([hidden])', timeout=10000)
            preview_text = page.inner_text('[data-testid="grant-preview-panel"]')
            rec.check("grant_preview_added_one", "新增 1" in preview_text and "撤销 0" in preview_text, preview_text)
            rec.screenshot(page, "10-grant-preview")
            rec.probe(page, "grant-preview")
            page.click('[data-testid="grant-apply"]')
            page.wait_for_selector('[data-testid="grant-result"]:not([hidden])', timeout=10000)
            grant_result = page.inner_text('[data-testid="grant-result"]')
            grant_req = page.inner_text('[data-testid="grant-result-request-id"]')
            rec.check("grant_apply_success", "新增 1" in grant_result and "grant.apply" in grant_result and grant_req.startswith("req-U11-"),
                      f"result={grant_result}")
            rec.screenshot(page, "11-grant-applied")
            rec.probe(page, "grant-applied")
            result["requestIds"]["grantApply"] = grant_req

            # 9. 成员切换到管理端可见授权结果
            mpage.goto(base + "/admin/directory", wait_until="load")
            mpage.wait_for_selector('[data-testid="directory-page"]', timeout=15000)
            rec.check("member_switches_to_admin_allowed", mpage.locator('[data-testid="nav-admin-directory"]').count() == 1
                      and mpage.locator('[data-testid="member-row"]').count() >= 2,
                      "撤权前成员可进入管理后台并读取成员列表")
            rec.screenshot(mpage, "12-member-admin-allowed")
            rec.probe(mpage, "member-admin-allowed")

            # 10. 管理员撤销角色
            page.click('[data-testid="nav-admin-grants"]')
            page.wait_for_selector('[data-testid="grants-page"]', timeout=10000)
            page.select_option('[data-testid="grant-member"]', "member")
            page.select_option('[data-testid="grant-role"]', "role-directory-manager")
            page.select_option('[data-testid="grant-operation"]', "revoke")
            page.click('[data-testid="grant-preview"]')
            page.wait_for_selector('[data-testid="grant-preview-panel"]:not([hidden])', timeout=10000)
            revoke_preview = page.inner_text('[data-testid="grant-preview-panel"]')
            rec.check("revoke_preview_removed_one", "撤销 1" in revoke_preview and "新增 0" in revoke_preview, revoke_preview)
            page.click('[data-testid="grant-apply"]')
            page.wait_for_selector('[data-testid="grant-result"]:not([hidden])', timeout=10000)
            revoke_result = page.inner_text('[data-testid="grant-result"]')
            revoke_req = page.inner_text('[data-testid="grant-result-request-id"]')
            rec.check("revoke_apply_success", "撤销 1" in revoke_result and "grant.revoke" in revoke_result and revoke_req.startswith("req-U11-"),
                      f"result={revoke_result}")
            rec.screenshot(page, "13-grant-revoked")
            rec.probe(page, "grant-revoked")
            result["requestIds"]["grantRevoke"] = revoke_req

            # 11. 撤权后旧管理标签页刷新：UI 与 API 均拒绝
            mpage.reload(wait_until="load")
            mpage.wait_for_selector('[data-testid="denied-panel"]', timeout=15000)
            revoked_denied_req = mpage.get_attribute('[data-testid="denied-panel"]', "data-request-id") or ""
            revoked_text = mpage.inner_text('[data-testid="denied-panel"]')
            rec.check("revoked_old_tab_ui_denied", "无权访问管理后台" in revoked_text and revoked_denied_req.startswith("req-U11-")
                      and mpage.locator('[data-testid="member-row"]').count() == 0,
                      f"requestId={revoked_denied_req}")
            rec.screenshot(mpage, "14-member-revoked-denied")
            rec.probe(mpage, "member-revoked-denied")
            revoked_direct = mpage.evaluate(
                """async () => {
                  const r = await fetch('/v1/directory/members', { credentials: 'same-origin', cache: 'no-store' });
                  let b = {}; try { b = await r.json(); } catch (e) {}
                  return { status: r.status, code: b.code, requestId: b.request_id || r.headers.get('X-Request-ID') };
                }"""
            )
            rec.check("revoked_old_tab_api_denied_consistent",
                      revoked_direct.get("status") == 403 and revoked_direct.get("code") == "FORBIDDEN"
                      and str(revoked_direct.get("requestId") or "").startswith("req-U11-"),
                      f"status={revoked_direct.get('status')} requestId={revoked_direct.get('requestId')}")
            rec.check("revoked_ui_keeps_security_center", True, "撤权后安全中心仍可访问，将在下一步验证")
            mpage.goto(base + "/account/security", wait_until="load")
            mpage.wait_for_selector('[data-testid="security-page"]', timeout=15000)
            rec.assertions["revoked_ui_keeps_security_center"] = {
                "passed": bool(mpage.locator('[data-testid="security-subject"]').count() == 1),
                "detail": "撤权后普通成员仍可访问本人安全中心",
            }
            result["requestIds"]["revokedDenied"] = revoked_denied_req

            # 12. 管理工作台审计页追溯首次管理员激活、授权、撤权与拒绝请求号
            page.click('[data-testid="nav-admin-audit"]')
            page.wait_for_selector('[data-testid="audit-page"]', timeout=10000)
            audit_checks: list[dict[str, Any]] = []
            trace_expectations = [
                ("bootstrap", BOOTSTRAP_REQUEST_ID, "bootstrap.admin.activated", "SUCCESS"),
                ("grant", grant_req, "grant.apply", "SUCCESS"),
                ("revoke", revoke_req, "grant.revoke", "SUCCESS"),
                ("revokedDenied", revoked_denied_req, "directory.members.read", "REJECTED"),
            ]
            for label, request_id, expected_action, expected_outcome in trace_expectations:
                page.fill('[data-testid="audit-request-id"]', request_id)
                page.click('[data-testid="audit-search"]')
                page.wait_for_function(
                    """(rid) => {
                      const rows = [...document.querySelectorAll('[data-testid="audit-row"]')];
                      return rows.length === 1 && rows[0].dataset.requestId === rid;
                    }""",
                    arg=request_id, timeout=10000,
                )
                row = page.locator('[data-testid="audit-row"]').first
                action = row.get_attribute("data-action") or ""
                outcome = row.get_attribute("data-outcome") or ""
                audit_checks.append({"label": label, "requestId": request_id, "action": action, "outcome": outcome})
            rec.check("audit_trace_first_admin_grant_revoke_denied",
                      all(item["action"] == exp[2] and item["outcome"] == exp[3] for item, exp in zip(audit_checks, trace_expectations)),
                      json.dumps(audit_checks, ensure_ascii=False))
            page.fill('[data-testid="audit-request-id"]', "")
            page.click('[data-testid="audit-search"]')
            page.wait_for_function(
                """() => document.querySelectorAll('[data-testid="audit-row"]').length >= 5""", timeout=10000
            )
            all_actions = page.evaluate("() => [...document.querySelectorAll('[data-testid=\"audit-row\"]')].map(r => r.dataset.action)")
            rec.check("audit_trace_contains_all_events",
                      all(evt in all_actions for evt in ("bootstrap.admin.activated", "member.create", "grant.apply", "grant.revoke", "directory.members.read")),
                      f"actions={all_actions}")
            rec.screenshot(page, "15-audit-trace")
            rec.probe(page, "audit-trace")
            result["auditTrace"] = {"entries": audit_checks, "allActions": all_actions}

            # 13. 键盘焦点与可访问名称
            page.click('[data-testid="nav-admin-directory"]')
            page.wait_for_selector('[data-testid="directory-page"]', timeout=10000)
            page.evaluate("() => { document.activeElement && document.activeElement.blur(); }")
            focus_sequence = []
            for _ in range(8):
                page.keyboard.press("Tab")
                active = page.evaluate(
                    """() => {
                      const a = document.activeElement;
                      if (!a) return null;
                      const s = getComputedStyle(a);
                      return {
                        tag: a.tagName,
                        name: (a.getAttribute('aria-label') || a.innerText || a.value || '').trim().slice(0, 60),
                        visible: !!(a.offsetWidth || a.offsetHeight || a.getClientRects().length),
                        outlineStyle: s.outlineStyle,
                        outlineWidth: s.outlineWidth,
                      };
                    }"""
                )
                if active:
                    focus_sequence.append(active)
            unique_names = {item["name"] for item in focus_sequence if item["name"]}
            focus_ring_count = sum(1 for item in focus_sequence if item["outlineStyle"] != "none" and item["outlineWidth"] not in ("0px", "0", ""))
            keyboard_ok = (len(unique_names) >= 4 and all(item["name"] and item["visible"] for item in focus_sequence)
                           and focus_ring_count >= 4)
            rec.check("keyboard_focus_visible_traversal", keyboard_ok,
                      f"focus={len(focus_sequence)} unique={len(unique_names)} ring={focus_ring_count}")
            result["keyboard"] = {"sequence": focus_sequence, "focusRingCount": focus_ring_count}

            # 14. 视觉基准稳定性：同一状态连续两次截图必须完全一致
            series = []
            for idx in (1, 2):
                shot = rec.screenshot(page, f"stability-{idx}")
                series.append(shot["sha256"])
            rec.check("visual_duplicate_capture_stable", series[0] == series[1], f"sha1={series[0][:12]} sha2={series[1][:12]}")

            # 最终网络与脚本错误
            rec.check("browser_no_console_errors", not net["consoleErrors"] and not mnet["consoleErrors"],
                      f"consoleErrors={net['consoleErrors'] + mnet['consoleErrors']}")
            result["network"] = {"adminRequests": net["requests"], "memberRequests": mnet["requests"]}
            mctx.close()
        finally:
            context.close()
    result["assertions"] = rec.assertions
    result["screenshots"] = [item["id"] for item in rec.screenshots]
    return {"result": result, "screenshots": rec.screenshots}


def run_v3_a10(browser: Any, out_dir: Path) -> dict[str, Any]:
    cases: dict[str, dict[str, Any]] = {}
    details: dict[str, Any] = {}
    vp_id = "a10"
    rec = Recorder(out_dir, vp_id, 1280, 720)
    with FixtureServer() as server:
        base = server.url + "/deploy/a"
        context = browser.new_context(
            viewport={"width": 1280, "height": 720}, locale="zh-CN",
            timezone_id="Asia/Shanghai", color_scheme="light", reduced_motion="reduce", device_scale_factor=1,
        )
        try:
            page1 = context.new_page()
            net1 = attach_network(page1)
            browser_login(page1, base, "admin", "Fixture-Admin-2027!")
            page1.wait_for_selector('[data-testid="directory-page"]', timeout=15000)
            page1.goto(base + "/admin/directory/org/dept-001", wait_until="load")
            page1.wait_for_selector('[data-testid="org-editor"]', timeout=15000)
            name_a = page1.inner_text('[data-testid="org-current-name"]')
            ctx_a = page1.inner_text('[data-testid="org-context"]')
            put(cases, "two_tabs_same_id_distinct_tenant_data",
                   "甲租户研发中心" in name_a and "T1" in ctx_a, f"tab1={name_a}/{ctx_a}")

            page2 = context.new_page()
            attach_network(page2)
            page2.goto(base + "/admin/directory/org/dept-001", wait_until="load")
            page2.wait_for_selector('[data-testid="org-editor"]', timeout=15000)
            # 页面 1 发起旧上下文的延迟读取；页面 2 切换到乙租户
            page1.click('[data-testid="slow-load"]')
            page2.select_option('[data-testid="tenant-select"]', "T2")
            page2.wait_for_function(
                """() => (document.querySelector('[data-testid="org-current-name"]')?.textContent || '').includes('乙租户市场中心')
                         && (document.querySelector('[data-testid="org-context"]')?.textContent || '').includes('T2')""",
                timeout=10000,
            )
            name_b = page2.inner_text('[data-testid="org-current-name"]')
            ctx_b = page2.inner_text('[data-testid="org-context"]')
            put(cases, "tenant_switch_broadcast_and_context_version",
                   "乙租户市场中心" in name_b and "T2" in ctx_b and "v2" in ctx_b, f"tab2={name_b}/{ctx_b}")
            put(cases, "two_tabs_same_id_distinct_tenant_data",
                   "乙租户市场中心" in name_b and "甲租户研发中心" in name_a, f"tab1={name_a} tab2={name_b}")
            rec.screenshot(page2, "tenant-b")
            page1.wait_for_selector('[data-testid="late-discarded"]:not([hidden])', timeout=10000)
            discarded = page1.get_attribute('[data-testid="late-discarded"]', "data-discarded") == "true"
            page1_text = page1.inner_text("body")
            put(cases, "late_response_discarded_no_old_data",
                   discarded and "乙租户市场中心" not in page1_text and "甲租户研发中心" in page1_text,
                   f"discarded={discarded} page1HasA={'甲租户研发中心' in page1_text} page1HasB={'乙租户市场中心' in page1_text}")
            rec.screenshot(page1, "late-response-discarded")

            # 页面 1 提交旧表单：携带 T1:1 旧上下文，服务端当前为 T2:2
            page1.fill('[data-testid="org-name"]', "甲租户研发中心-旧表单提交")
            page1.click('[data-testid="org-save"]')
            page1.wait_for_selector('[data-testid="context-stale"]:not([hidden])', timeout=10000)
            stale_text = page1.inner_text('[data-testid="context-stale"]')
            stale_code = page1.get_attribute('[data-testid="context-stale"]', "data-code")
            stale_req = page1.get_attribute('[data-testid="context-stale"]', "data-request-id")
            rec.screenshot(page1, "stale-form-rejected")
            org_t1 = dict(server.state.orgs["T1"]["dept-001"])
            org_t2 = dict(server.state.orgs["T2"]["dept-001"])
            zero_write = (org_t1["name"] == "甲租户研发中心" and org_t1["version"] == 1
                          and org_t2["name"] == "乙租户市场中心" and org_t2["version"] == 1)
            put(cases, "old_form_submit_rejected_zero_write",
                   stale_code == "CONTEXT_STALE" and "上下文已失效" in stale_text and str(stale_req or "").startswith("req-U11-") and zero_write,
                   f"code={stale_code} requestId={stale_req} t1={org_t1} t2={org_t2}")
            page2_text = page2.inner_text("body")
            put(cases, "no_cross_tenant_write_or_display",
                   zero_write and "甲租户研发中心" not in page2_text and "乙租户市场中心" in page2_text
                   and not any(entry["action"] == "org.update" and entry["outcome"] == "SUCCESS" for entry in server.state.audits["T1"])
                   and not any(entry["action"] == "org.update" and entry["outcome"] == "SUCCESS" for entry in server.state.audits["T2"]),
                   f"t1Audit={server.state.audits['T1']} t2Audit={server.state.audits['T2']}")
            put(cases, "browser_no_console_errors", not net1["consoleErrors"], f"errors={net1['consoleErrors']}")
            details = {"orgT1": org_t1, "orgT2": org_t2, "staleRequestId": stale_req,
                       "tab1": name_a, "tab2": name_b}
        finally:
            context.close()
    return {"cases": cases, "screenshots": rec.screenshots, "details": details}


def http_get_raw(server: FixtureServer, path: str) -> tuple[int, bytes, dict[str, str]]:
    conn = http.client.HTTPConnection(server.host, server.port, timeout=10)
    conn.request("GET", path)
    resp = conn.getresponse()
    body = resp.read()
    headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, body, headers


def run_v3_g02(browser: Any, out_dir: Path) -> dict[str, Any]:
    cases: dict[str, dict[str, Any]] = {}
    details: dict[str, Any] = {}
    vp_id = "g02"
    rec = Recorder(out_dir, vp_id, 1280, 720)
    with FixtureServer() as server:
        # 静态制品摘要：直接从未经浏览器缓存的 HTTP 响应字节计算
        docs = {}
        configs = {}
        for deploy in ("a", "b", "a-ext", "a-unknown"):
            status, body, _ = http_get_raw(server, f"/deploy/{deploy}/login")
            docs[deploy] = {"status": status, "sha256": sha256_bytes(body), "bytes": len(body)}
            status_cfg, cfg_body, _ = http_get_raw(server, f"/deploy/{deploy}/runtime-config.json")
            configs[deploy] = {"status": status_cfg, "sha256": sha256_bytes(cfg_body), "bytes": len(cfg_body)}
        app_digest = sha256_file(APP_HTML)
        same_artifact = all(docs[d]["status"] == 200 and docs[d]["sha256"] == app_digest for d in docs)
        put(cases, "same_artifact_digest_two_configs",
               same_artifact and docs["a"]["sha256"] == docs["b"]["sha256"]
               and configs["a"]["sha256"] != configs["b"]["sha256"],
               f"artifact={app_digest} cfgA={configs['a']['sha256'][:12]} cfgB={configs['b']['sha256'][:12]}")

        context = browser.new_context(
            viewport={"width": 1280, "height": 720}, locale="zh-CN",
            timezone_id="Asia/Shanghai", color_scheme="light", reduced_motion="reduce", device_scale_factor=1,
        )
        try:
            records: dict[str, Any] = {}
            for deploy, expected_version, expected_app in (
                ("a", "2027.01.01-a", "HH Framework 验收工作台 A"),
                ("b", "2027.01.01-b", "HH Framework 验收工作台 B"),
            ):
                page = context.new_page()
                net = attach_network(page)
                page.goto(f"{server.url}/deploy/{deploy}/login", wait_until="load")
                page.wait_for_selector('[data-testid="login-page"]', timeout=15000)
                version = page.inner_text('[data-testid="config-version"]')
                app_name = page.inner_text('[data-testid="app-name"]')
                put(cases, f"config_{deploy}_version_traceable",
                       version == expected_version and app_name == expected_app
                       and any("/runtime-config.json" in item["url"] for item in net["requests"]),
                       f"version={version} appName={app_name}")
                rec.screenshot(page, f"config-{deploy}")
                records[deploy] = {"version": version, "appName": app_name, "requests": net["requests"]}
                page.close()

            for deploy, expected_code in (("a-ext", "EXTERNAL_ORIGIN"), ("a-unknown", "UNKNOWN_CONFIG_KEY")):
                page = context.new_page()
                net = attach_network(page)
                page.goto(f"{server.url}/deploy/{deploy}/login", wait_until="load")
                page.wait_for_selector('[data-testid="config-rejected"]', timeout=15000)
                code_text = page.inner_text('[data-testid="config-error-code"]')
                login_page_count = page.locator('[data-testid="login-page"]').count()
                login_requests = [item for item in net["requests"] if "/v1/auth/login" in item["url"] or "/v1/session" in item["url"]]
                external_requests = [item for item in net["requests"] if "evil.example" in item["url"]]
                put(cases, f"{deploy}_config_rejected_no_login",
                       expected_code in code_text and login_page_count == 0 and not login_requests and not external_requests,
                       f"code={code_text} loginRequests={login_requests} externalRequests={external_requests}")
                rec.screenshot(page, f"config-{deploy}-rejected")
                records[deploy] = {"code": code_text, "requests": net["requests"], "loginRequests": login_requests}
                page.close()
            put(cases, "network_records_captured",
                   all(records.get(deploy, {}).get("requests") for deploy in ("a", "b", "a-ext", "a-unknown")),
                   "已保留四个部署入口的浏览器网络记录")
        finally:
            context.close()
    details = {"artifactSha256": app_digest, "documents": docs, "configs": configs}
    return {"cases": cases, "screenshots": rec.screenshots, "details": details}


class ApiClient:
    """真实 HTTP 客户端，用于 V3-G03 资源预览/应用与丢失回执重放。"""

    def __init__(self, server: FixtureServer) -> None:
        self.server = server
        self.cookie = ""
        self.csrf = ""
        self.username = ""

    def call(self, method: str, path: str, body: dict[str, Any] | None = None,
             headers: dict[str, str] | None = None, timeout: float = 10) -> tuple[int, dict[str, str], dict[str, Any]]:
        conn = http.client.HTTPConnection(self.server.host, self.server.port, timeout=timeout)
        hdrs = {"Accept": "application/json"}
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        if self.csrf and method == "POST":
            hdrs["X-CSRF-Token"] = self.csrf
        if body is not None:
            hdrs["Content-Type"] = "application/json"
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        else:
            payload = None
        hdrs.update(headers or {})
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return status, resp_headers, data

    def login(self, username: str, password: str) -> None:
        status, headers, data = self.call("POST", "/v1/auth/login", {"username": username, "password": password})
        if status != 200:
            raise RuntimeError(f"login failed for {username}: {status} {data}")
        self.username = username
        self.cookie = headers.get("set-cookie", "").split(";")[0]
        self.csrf = data["session"]["csrf"]


def run_v3_g03(out_dir: Path) -> dict[str, Any]:
    cases: dict[str, dict[str, Any]] = {}
    details: dict[str, Any] = {}
    with FixtureServer() as server:
        admin = ApiClient(server)
        admin.login("admin", "Fixture-Admin-2027!")
        admin2 = ApiClient(server)
        admin2.login("admin2", "Fixture-Admin2-2027!")
        changes = [{"method": "POST", "path": "/v1/reports/export", "name": "报表导出"}]
        initial_status, _, initial = admin.call("GET", "/v1/resources")
        initial_version = initial["app"]["version"]
        initial_resources = initial["app"]["resources"]
        initial_roles = initial["role_snapshot"]

        # 预览
        status, _, preview = admin.call("POST", "/v1/resources/sync/preview", {
            "app_id": "app-demo", "changes": changes, "expected_version": initial_version, "ttl_ms": 300000,
        })
        preview_ok = status == 200 and preview.get("preview_ref") and preview.get("role_snapshot") == initial_roles
        put(cases, "preview_returns_diff_version_and_role_snapshot",
               preview_ok and preview.get("diff", {}).get("added") == ["POST /v1/reports/export"],
               f"status={status} diff={preview.get('diff')} version={preview.get('version')}")
        preview_ref = preview.get("preview_ref", "")

        # 篡改路径：同一 preview_ref 携带变更后的路径 → 拒绝且零写
        tampered_changes = [{"method": "POST", "path": "/v1/reports/export-tampered", "name": "报表导出"}]
        status, _, data = admin.call("POST", "/v1/resources/sync/apply", {
            "preview_ref": preview_ref, "app_id": "app-demo", "changes": tampered_changes,
            "expected_version": initial_version,
        }, headers={"Idempotency-Key": "idem-tampered"})
        _, _, after_tamper = admin.call("GET", "/v1/resources")
        tamper_zero = (status == 409 and data.get("code") == "PLAN_TAMPERED"
                       and after_tamper["app"]["version"] == initial_version
                       and after_tamper["app"]["resources"] == initial_resources
                       and after_tamper["role_snapshot"] == initial_roles)
        put(cases, "tampered_path_zero_write", tamper_zero,
               f"status={status} code={data.get('code')} version={after_tamper['app']['version']}")

        # 换操作者：admin2 使用 admin 的 preview_ref → 拒绝且零写
        status, _, data = admin2.call("POST", "/v1/resources/sync/apply", {
            "preview_ref": preview_ref, "app_id": "app-demo", "changes": changes,
            "expected_version": initial_version,
        }, headers={"Idempotency-Key": "idem-actor"})
        _, _, after_actor = admin.call("GET", "/v1/resources")
        actor_zero = (status == 403 and data.get("code") == "PREVIEW_ACTOR_MISMATCH"
                      and after_actor["app"]["version"] == initial_version
                      and after_actor["app"]["resources"] == initial_resources
                      and after_actor["role_snapshot"] == initial_roles)
        put(cases, "actor_change_zero_write", actor_zero,
               f"status={status} code={data.get('code')} version={after_actor['app']['version']}")

        # 过期计划：ttl 1ms → 过期后应用被拒且零写
        status, _, expired_preview = admin.call("POST", "/v1/resources/sync/preview", {
            "app_id": "app-demo", "changes": changes, "expected_version": initial_version, "ttl_ms": 1,
        })
        time.sleep(0.03)
        status, _, data = admin.call("POST", "/v1/resources/sync/apply", {
            "preview_ref": expired_preview.get("preview_ref"), "app_id": "app-demo",
            "changes": changes, "expected_version": initial_version,
        }, headers={"Idempotency-Key": "idem-expired"})
        _, _, after_expired = admin.call("GET", "/v1/resources")
        expired_zero = (status == 410 and data.get("code") == "PREVIEW_EXPIRED"
                        and after_expired["app"]["version"] == initial_version
                        and after_expired["app"]["resources"] == initial_resources)
        put(cases, "expired_preview_zero_write", expired_zero,
               f"status={status} code={data.get('code')} version={after_expired['app']['version']}")

        # 并发提交同一合法计划：仅一个成功，其余冲突，零重复写入
        def concurrent_apply(key: str) -> tuple[int, dict[str, Any]]:
            client = ApiClient(server)
            client.cookie = admin.cookie
            client.csrf = admin.csrf
            st, _, body = client.call("POST", "/v1/resources/sync/apply", {
                "preview_ref": preview_ref, "app_id": "app-demo", "changes": changes,
                "expected_version": initial_version,
            }, headers={"Idempotency-Key": key})
            return st, body

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(concurrent_apply, "idem-concurrent-1"),
                       pool.submit(concurrent_apply, "idem-concurrent-2")]
            results = [future.result(timeout=10) for future in futures]
        statuses = sorted(item[0] for item in results)
        success_body = next((body for st, body in results if st == 200), {})
        conflict_body = next((body for st, body in results if st != 200), {})
        _, _, after_concurrent = admin.call("GET", "/v1/resources")
        added_paths = [f"{item['method']} {item['path']}" for item in after_concurrent["app"]["resources"]]
        _, _, audit_after_concurrent = admin.call("GET", "/v1/audit?action=resource.sync.apply")
        success_audits = [item for item in audit_after_concurrent["items"] if item["outcome"] == "SUCCESS"]
        concurrent_ok = (
            statuses == [200, 409] and success_body.get("status") == "applied"
            and conflict_body.get("code") == "PREVIEW_USED"
            and after_concurrent["app"]["version"] == initial_version + 1
            and added_paths.count("POST /v1/reports/export") == 1
            and after_concurrent["role_snapshot"] == initial_roles
            and len(success_audits) == 1
        )
        put(cases, "concurrent_submit_single_success", concurrent_ok,
               f"statuses={statuses} version={after_concurrent['app']['version']} "
               f"conflict={conflict_body.get('code')} auditSuccess={len(success_audits)}")
        details["concurrentReceipt"] = success_body

        # 丢失回执：服务端已提交但连接被断开；同幂等键重试返回原结果且不重复写
        version_after_concurrent = after_concurrent["app"]["version"]
        lost_changes = [{"method": "GET", "path": "/v1/audit/export", "name": "审计导出"}]
        status, _, lost_preview = admin.call("POST", "/v1/resources/sync/preview", {
            "app_id": "app-demo", "changes": lost_changes,
            "expected_version": version_after_concurrent, "ttl_ms": 300000,
        })
        lost_request = {
            "preview_ref": lost_preview.get("preview_ref"), "app_id": "app-demo",
            "changes": lost_changes, "expected_version": version_after_concurrent,
        }
        receipt_lost = False
        status_lost = None
        try:
            status_lost, _, _ = admin.call("POST", "/v1/resources/sync/apply", lost_request,
                                           headers={"Idempotency-Key": "idem-lost-receipt", "X-HH-Drop-Receipt": "1"})
        except (http.client.RemoteDisconnected, ConnectionResetError, http.client.BadStatusLine, BrokenPipeError, OSError):
            receipt_lost = True
        _, _, after_lost_commit = admin.call("GET", "/v1/resources")
        committed_once = (after_lost_commit["app"]["version"] == version_after_concurrent + 1
                          and any(item["path"] == "/v1/audit/export" for item in after_lost_commit["app"]["resources"]))
        retry_status, retry_headers, retry_body = admin.call(
            "POST", "/v1/resources/sync/apply", lost_request,
            headers={"Idempotency-Key": "idem-lost-receipt"},
        )
        _, _, after_retry = admin.call("GET", "/v1/resources")
        _, _, audits_after_retry = admin.call("GET", "/v1/audit?action=resource.sync.apply")
        success_audits_after = [item for item in audits_after_retry["items"]
                                if item["outcome"] == "SUCCESS" and item["object_id"] == "app-demo"]
        # 并发成功 1 次 + 丢失回执成功 1 次，重试不得新增审计或版本
        lost_ok = (
            receipt_lost and committed_once
            and retry_status == 200 and retry_headers.get("idempotency-replayed") == "true"
            and retry_body.get("status") == "applied"
            and retry_body.get("version") == version_after_concurrent + 1
            and after_retry["app"]["version"] == version_after_concurrent + 1
            and sum(1 for item in after_retry["app"]["resources"] if item["path"] == "/v1/audit/export") == 1
            and after_retry["role_snapshot"] == initial_roles
            and len(success_audits_after) == 2
        )
        put(cases, "lost_receipt_retry_idempotent_single_effect", lost_ok,
               f"receiptLost={receipt_lost} retryStatus={retry_status} replay={retry_headers.get('idempotency-replayed')} "
               f"version={after_retry['app']['version']} audits={len(success_audits_after)}")
        put(cases, "resource_sync_never_auto_grants_roles",
               after_retry["role_snapshot"] == initial_roles and after_retry["grants_count"] == len(initial_roles),
               f"roles={after_retry['role_snapshot']} grantsCount={after_retry['grants_count']}")
        details.update({
            "initialVersion": initial_version,
            "initialResources": initial_resources,
            "initialRoleSnapshot": initial_roles,
            "preview": preview,
            "afterRetry": after_retry,
            "lostReceiptRetry": retry_body,
            "lostReceiptHeaders": {k: v for k, v in retry_headers.items() if k in ("idempotency-replayed", "x-request-id")},
            "resourceSyncAuditSuccessCount": len(success_audits_after),
        })
    return {"cases": cases, "details": details}


def run_workbench(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    cases: dict[str, dict[str, dict[str, Any]]] = {"AC01": {}, "AC02": {}, "V3-A10": {}, "V3-G02": {}, "V3-G03": {}}
    screenshots: list[dict[str, Any]] = []
    viewport_reports: list[dict[str, Any]] = []
    scenario_details: dict[str, Any] = {}
    errors: list[str] = []
    runtime: dict[str, Any] = {
        "python": platform.python_version(), "platform": platform.platform(),
        "appArtifact": {"path": "engineering/acceptance/ui/app.html", "sha256": sha256_file(APP_HTML), "bytes": APP_HTML.stat().st_size},
    }
    with sync_playwright() as playwright:
        browser, chromium_version = launch_browser(playwright)
        runtime["chromiumVersion"] = chromium_version
        try:
            for viewport in VIEWPORTS:
                try:
                    outcome = run_viewport_journey(browser, viewport, output_dir)
                    result = outcome["result"]
                    screenshots.extend(outcome["screenshots"])
                    viewport_reports.append(result)
                    vp_prefix = f"{viewport['id']}:"
                    for name, row in result["assertions"].items():
                        record(cases, "AC01", vp_prefix + name, bool(row.get("passed")), str(row.get("detail", "")))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"viewport {viewport['id']} failed: {type(exc).__name__}: {exc}")
                    record(cases, "AC01", f"{viewport['id']}:browser_journey_exception", False, f"{type(exc).__name__}: {exc}")
            # 跨视口汇总用例
            expected_vp = {item["id"] for item in VIEWPORTS}
            seen_vp = {item["id"] for item in viewport_reports}
            record(cases, "AC01", "three_viewports_key_paths_executed", seen_vp == expected_vp and not errors,
                   f"executed={sorted(seen_vp)} errors={errors}")
            record(cases, "AC01", "all_viewports_no_horizontal_overflow",
                   bool(viewport_reports) and all(
                       all(row["passed"] for key, row in item["assertions"].items() if key.startswith("overflow_"))
                       for item in viewport_reports),
                   "三视口全部页面状态均无横向溢出")
            record(cases, "AC01", "all_viewports_keyboard_focus",
                   bool(viewport_reports) and all(item["keyboard"].get("focusRingCount", 0) >= 4 for item in viewport_reports),
                   "三视口键盘 Tab 遍历焦点可见")

            # 独立浏览器/HTTP 场景
            for group, runner in (("V3-A10", lambda: run_v3_a10(browser, output_dir)),
                                  ("V3-G02", lambda: run_v3_g02(browser, output_dir))):
                try:
                    outcome = runner()
                    screenshots.extend(outcome.get("screenshots", []))
                    scenario_details[group] = outcome.get("details", {})
                    for key, row in outcome["cases"].items():
                        cases[group][key] = row
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{group} failed: {type(exc).__name__}: {exc}")
                    record(cases, group, f"{group}:scenario_exception", False, f"{type(exc).__name__}: {exc}")
        finally:
            browser.close()
    try:
        g03 = run_v3_g03(output_dir)
        scenario_details["V3-G03"] = g03.get("details", {})
        for key, row in g03["cases"].items():
            cases["V3-G03"][key] = row
    except Exception as exc:  # noqa: BLE001
        errors.append(f"V3-G03 failed: {type(exc).__name__}: {exc}")
        record(cases, "V3-G03", "V3-G03:scenario_exception", False, f"{type(exc).__name__}: {exc}")

    # 授权反例聚合结果（供 AC02 放行门禁使用）
    auth_negative_names = [
        "ordinary_member_security_center", "member_admin_page_denied",
        "member_admin_api_denied_with_request_id", "revoked_old_tab_ui_denied",
        "revoked_old_tab_api_denied_consistent",
    ]
    auth_negatives_ok = bool(viewport_reports) and all(
        item["assertions"].get(name, {}).get("passed") is True
        for item in viewport_reports for name in auth_negative_names
    )
    auth_negatives_ok = auth_negatives_ok and cases.get("V3-A10", {}).get("old_form_submit_rejected_zero_write", {}).get("status") == "passed"
    auth_negatives_ok = auth_negatives_ok and cases.get("V3-G03", {}).get("tampered_path_zero_write", {}).get("status") == "passed"
    auth_negatives_ok = auth_negatives_ok and cases.get("V3-G03", {}).get("actor_change_zero_write", {}).get("status") == "passed"

    # 双次截图稳定性差异必须为空或逐条有解释；当前没有动态区域，全部要求零差异。
    stability_checks = [
        item["assertions"].get("visual_duplicate_capture_stable", {})
        for item in viewport_reports
    ]
    unexplained_diffs: list[dict[str, Any]] = []
    for item in viewport_reports:
        if not item["assertions"].get("visual_duplicate_capture_stable", {}).get("passed"):
            unexplained_diffs.append({"viewport": item["id"], "explanation": ""})
    visual_review = {
        "baselineReview": {
            "status": "reviewed-fixture" if viewport_reports and all(
                row.get("passed") for row in stability_checks
            ) else "not-reviewed",
            "reviewer": "U11 本地验收工作台（自动候选稳定性审查，不代表正式视觉签收）",
            "doc": "docs/design/U11-visual-review.md",
        },
        "authorizationNegatives": {
            "passed": bool(auth_negatives_ok),
            "required": auth_negative_names,
        },
        "unexplainedVisualDiffs": unexplained_diffs,
        "visualDiffPolicy": "所有截图双次采集摘要必须一致；如出现差异必须逐条说明，否则不得放行",
    }

    all_case_rows = [row for group in cases.values() for row in group.values()]
    passed = sum(1 for row in all_case_rows if row["status"] == "passed")
    total = len(all_case_rows)
    ok = not errors and total > 0 and passed == total
    report = {
        "task": "U11",
        "ok": ok,
        "runtime": runtime,
        "cases": cases,
        "viewports": viewport_reports,
        "screenshots": screenshots,
        "scenarioDetails": scenario_details,
        "visualReview": visual_review,
        "errors": errors,
        "total_passed": passed,
        "total_cases": total,
        "limitations": [
            "本地复核使用隔离 HTTP 夹具和真实 Chromium，不连接 K8s 或真实身份后台；不代表正式签收。",
            "工作台前端为 U11 允许路径内的验收夹具页面，按 PAGE-003/006/009/012 与 API-017/028/034 契约验证；既有组件测试由 check.py 真实复跑。",
            "截图候选仅用于视觉稳定性与审查输入，不写入 engineering/visual/baselines 正式基准。",
        ],
    }
    (output_dir / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="U11 验收统一工作台")
    parser.add_argument("--output", default=str(ROOT / ".hh-tmp" / "U11" / "workbench"))
    args = parser.parse_args(argv)
    out_dir = Path(args.output).resolve()
    try:
        report = run_workbench(out_dir)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"task": "U11", "ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    summary = {
        "task": "U11",
        "ok": report["ok"],
        "total_passed": report["total_passed"],
        "total_cases": report["total_cases"],
        "errors": report["errors"],
        "report": str(out_dir / REPORT_NAME),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
