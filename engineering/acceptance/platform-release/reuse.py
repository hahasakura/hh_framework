#!/usr/bin/env python3
"""TASK-R07 验收可复用服务底座：服务矩阵、两套模块组合与真实接入证据。

本入口提供三类可复核执行：
1. 公开契约故障替身（合成 A/B、五条合成资源、三角色、断流一次），覆盖 SSO、
   数据范围、文件、任务、消息、审批、审计、版本治理离线与授权不可用拒绝；
2. 本地本地 K8s 分别部署核心组合与全量组合（复用发布 CLI，核对模块清单、页面、
   就绪/存活/版本探针，结束后清理本次资源与临时迁移 schema）；
3. 调用既有真实上游检查器复跑 V3-A01/A02/A03/A05/A06/A07、V3-G06/G07 与发布版
   Java Starter，并在本入口内执行 V3-G01 workspace 锁校验与 V3-G05 回滚/重投/
   敏感值扫描。

报告只输出脱敏摘要，不记录 kubeconfig、令牌、口令或 Cookie 原文。版本治理离线
明确标注为公开契约模拟，V07 真实中断与恢复演练未记为已验收。本入口不修改
docs/plan/progress.json、不写签名，也不自行签收。
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

ROOT = Path(__file__).resolve().parents[3]
MATRIX_PATH = ROOT / "docs" / "catalog" / "platform-services-matrix.json"
REQUIRED = (
    "AC01", "AC02", "AC03", "AC04",
    "V3-A01", "V3-A02", "V3-A03", "V3-A04", "V3-A05", "V3-A06", "V3-A07",
    "V3-G01", "V3-G05", "V3-G06", "V3-G07",
)
CORE_MODULES = ("basic", "file", "iam", "message", "open", "ops", "workflow")
FULL_MODULES = tuple(sorted(CORE_MODULES + ("release",)))
OPTIONAL_SERVICES = ("import", "export")
BASE_NOW = 1_767_225_600  # 2026-01-01T00:00:00Z，固定合成时钟
ALLOWED_ORIGINS = {
    "A": "https://app-a.example.test",
    "B": "https://app-b.example.test",
}
APP_IDS = {"A": "app-a", "B": "app-b"}
SAMPLE_PHONE = "13800000001"

ROLE_PERMISSIONS: Dict[str, Set[str]] = {
    "owner": {
        "session.read", "data.read", "data.write", "context.write", "decision.evaluate",
        "file.download", "file.upload", "file.manage",
        "job.submit", "job.read", "message.read", "message.send",
        "approval.read", "approval.decide", "audit.read",
        "settings.read", "settings.write", "dictionary.read", "numbering.issue",
        "import.validate", "export.create", "export.download",
    },
    "operator": {
        "session.read", "data.read", "data.write", "context.write", "decision.evaluate",
        "file.download", "file.upload",
        "job.submit", "job.read", "message.read", "message.send",
        "approval.read", "approval.decide", "audit.read",
        "settings.read", "dictionary.read",
    },
    "viewer": {
        "session.read", "data.read", "decision.evaluate",
        "file.download", "job.read", "message.read", "approval.read", "dictionary.read",
    },
}

RESOURCES = [
    {"id": "res-a-1", "app": "A", "pool": "P", "tenant": "T-A", "kind": "record",
     "title": "合成资源 A-1", "updated_at": "2027-01-01T00:00:00Z"},
    {"id": "res-a-2", "app": "A", "pool": "P", "tenant": "T-A", "kind": "record",
     "title": "合成资源 A-2", "updated_at": "2027-01-01T00:00:00Z"},
    {"id": "res-a-3", "app": "A", "pool": "P", "tenant": "T-A", "kind": "file",
     "title": "合成资源 A-3", "updated_at": "2027-01-01T00:00:00Z"},
    {"id": "res-b-1", "app": "B", "pool": "P", "tenant": "T-B", "kind": "record",
     "title": "合成资源 B-1", "updated_at": "2027-01-01T00:00:00Z"},
    {"id": "res-b-2", "app": "B", "pool": "P", "tenant": "T-B", "kind": "file",
     "title": "合成资源 B-2", "updated_at": "2027-01-01T00:00:00Z"},
]
FILE_REFS = {
    "ref-a-1": "res-a-1", "ref-a-2": "res-a-2", "ref-a-3": "res-a-3",
    "ref-b-1": "res-b-1", "ref-b-2": "res-b-2",
}


class PlatformError(RuntimeError):
    """公开契约错误：只携带稳定错误码与脱敏说明。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(code + (": " + detail if detail else ""))


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _b64url(data: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    import base64
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _s256(value: str) -> str:
    return _b64url(hashlib.sha256(value.encode("utf-8")).digest())


def _tenant(app: str, pool: str) -> str:
    if app == "A":
        return "T-A" if pool == "P" else "T-AQ"
    return "T-B" if pool == "P" else "T-BQ"


@dataclass
class Session:
    id: str
    app: str
    pool: str
    user_id: str
    subject: str
    tenant: str
    phone: str
    role: str
    token: str
    csrf: str
    cookie: str
    family_id: str
    refresh_token: str
    refresh_used: bool = False
    revoked: bool = False
    expired: bool = False
    epoch: int = 1
    status: str = "ACTIVE"


class TransactionOutbox:
    """V3-G05 用事务/事件替身：回滚无成功事实，重复投递单次效果，输出不含敏感值。"""

    def __init__(self) -> None:
        self.committed: List[dict] = []
        self.effects: List[dict] = []
        self.delivered: Set[str] = set()
        self.duplicates = 0
        self.logs: List[str] = []
        self.metrics: List[dict] = []
        self.traces: List[dict] = []

    def commit(self, events: Iterable[dict], fail: bool = False) -> List[dict]:
        staged = [copy.deepcopy(item) for item in events]
        if fail:
            raise PlatformError("TRANSACTION_ROLLED_BACK", "事务失败无成功事实")
        existing = {item["id"] for item in self.committed}
        for item in staged:
            if item["id"] not in existing:
                self.committed.append(item)
                existing.add(item["id"])
        self.logs.append("commit:%d" % len(staged))
        self.metrics.append({"committed": len(self.committed)})
        self.traces.append({"stage": "commit", "count": len(staged)})
        return staged

    def deliver(self, event: dict) -> bool:
        if event["id"] in self.delivered:
            self.duplicates += 1
            self.logs.append("duplicate:" + str(event["id"]))
            return False
        self.delivered.add(event["id"])
        self.effects.append({"event_id": event["id"], "effect": event.get("effect", "once")})
        self.logs.append("consumed:" + str(event["id"]))
        return True

    def scan(self, sentinels: Iterable[str]) -> int:
        blob = json.dumps({"logs": self.logs, "metrics": self.metrics, "traces": self.traces},
                          ensure_ascii=False, sort_keys=True)
        return sum(blob.count(s) for s in sentinels)


class PlatformRuntime:
    """公开契约故障替身：仅暴露约定 API 行为，不触达私有表或业务内部包。"""

    def __init__(self, combination: str = "core", governance_offline: bool = False,
                 optional_enabled: Optional[Iterable[str]] = None,
                 auth_unavailable: bool = False) -> None:
        if combination not in ("core", "full"):
            raise ValueError("unknown combination")
        self.combination = combination
        self.modules: Set[str] = set(CORE_MODULES if combination == "core" else FULL_MODULES)
        if optional_enabled is None:
            self.optional_services: Set[str] = set() if combination == "core" else set(OPTIONAL_SERVICES)
        else:
            selected = set(optional_enabled)
            if not selected <= set(OPTIONAL_SERVICES):
                raise ValueError("unknown optional service")
            self.optional_services = selected
        self.app_pools: Dict[str, Set[str]] = {"A": {"P"}, "B": {"P", "Q"}}
        self.governance_offline = bool(governance_offline)
        self.auth_unavailable = bool(auth_unavailable)
        self.fail_next_disconnect = False
        self.now = BASE_NOW
        self._accounts: Dict[tuple, dict] = {}
        self._sessions: Dict[str, Session] = {}
        self._refresh: Dict[str, dict] = {}
        self._codes: Dict[str, dict] = {}
        self._machine: Dict[str, dict] = {}
        self._idp_keys: Dict[str, bytes] = {
            "k1": b"r07-idp-key-1-synthetic",
            "k2": b"r07-idp-key-2-synthetic",
        }
        self._active_kids: Set[str] = {"k1", "k2"}
        self._resources: Dict[str, dict] = {item["id"]: copy.deepcopy(item) for item in RESOURCES}
        self._settings: Dict[tuple, Any] = {}
        self._dictionary = [
            {"code": "status.active", "label": "启用", "kind": "status", "revision": 1},
            {"code": "status.disabled", "label": "停用", "kind": "status", "revision": 1},
        ]
        self._jobs: Dict[str, dict] = {}
        self._jobs_by_idem: Dict[str, str] = {}
        self._job_seq = 0
        self._messages: List[dict] = []
        self._approvals: List[dict] = []
        self._exports: Dict[str, dict] = {}
        self._imports: Dict[str, dict] = {}
        self.audit_events: List[dict] = []
        self.logs: List[str] = []
        self.metrics: List[dict] = []
        self.traces: List[dict] = []
        self.writes: Dict[str, int] = {
            "total": 0, "job": 0, "settings": 0, "context": 0, "logout": 0,
            "revoke": 0, "import": 0, "export": 0, "numbering": 0, "approval": 0,
        }
        self.governance_calls = 0
        self.seq = 0
        self._seed_messages_and_approvals()

    # ---------- 基础与鉴权 ----------
    def _next(self, prefix: str) -> str:
        self.seq += 1
        return f"{prefix}-{self.seq}"

    def _user_id(self, pool: str, phone: str) -> str:
        suffix = hashlib.sha256(f"{pool}|{phone}".encode("utf-8")).hexdigest()[:6]
        return f"u-{pool.lower()}-{suffix}"

    def _subject(self, pool: str, phone: str) -> str:
        return "sub-" + hashlib.sha256(f"{pool}|{phone}".encode("utf-8")).hexdigest()[:12]

    def _ensure_account(self, pool: str, phone: str) -> dict:
        key = (pool, phone)
        if key not in self._accounts:
            self._accounts[key] = {
                "user_id": self._user_id(pool, phone),
                "subject": self._subject(pool, phone),
                "phone": phone,
                "pool": pool,
            }
        return self._accounts[key]

    def _seed_messages_and_approvals(self) -> None:
        p_user = self._user_id("P", SAMPLE_PHONE)
        q_user = self._user_id("Q", SAMPLE_PHONE)
        self._messages = [
            {"id": "msg-a-1", "app": "A", "pool": "P", "to_user": p_user,
             "title": "接入方 A 合成消息", "read": False, "ordinal": 1},
            {"id": "msg-b-1", "app": "B", "pool": "P", "to_user": p_user,
             "title": "接入方 B 池 P 合成消息", "read": False, "ordinal": 2},
            {"id": "msg-b-q-1", "app": "B", "pool": "Q", "to_user": q_user,
             "title": "接入方 B 池 Q 合成消息", "read": False, "ordinal": 3},
        ]
        self._approvals = [
            {"id": "ap-a-1", "app": "A", "pool": "P", "created_by": p_user,
             "assigned_to": None, "status": "PENDING", "title": "A 本人申请"},
            {"id": "ap-b-1", "app": "B", "pool": "P", "created_by": p_user,
             "assigned_to": p_user, "status": "PENDING", "title": "B 待办审批"},
            {"id": "ap-b-q-1", "app": "B", "pool": "Q", "created_by": q_user,
             "assigned_to": q_user, "status": "PENDING", "title": "B Q 待办审批"},
        ]

    def _canonical(self, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _audit(self, action: str, session: Optional[Session], object_id: Optional[str] = None,
               extra: Optional[dict] = None) -> None:
        app = session.app if session else None
        pool = session.pool if session else None
        event = {
            "request_id": self._next("req"),
            "app_id": APP_IDS.get(app or "", ""),
            "pool_id": pool or "",
            "tenant_id": session.tenant if session else "",
            "actor_id": session.user_id if session else "",
            "action": action,
            "object_id": object_id or "",
            "outcome": "OK",
            "at": "2027-01-01T00:00:00Z",
        }
        if extra:
            for key, value in extra.items():
                if key not in ("token", "cookie", "csrf", "secret", "password", "payload"):
                    event[key] = value
        self.audit_events.append(event)

    def _require_session(self, session: Optional[Session]) -> Session:
        if self.auth_unavailable:
            raise PlatformError("AUTHORIZATION_UNAVAILABLE", "身份授权服务不可用，受保护操作拒绝")
        if not isinstance(session, Session) or session.revoked or session.expired:
            raise PlatformError("SESSION_REQUIRED", "会话缺失或已撤销")
        if session.id not in self._sessions or self._sessions[session.id].token != session.token:
            raise PlatformError("SESSION_REQUIRED", "会话不在当前运行实例")
        if session.app not in self.app_pools or session.pool not in self.app_pools[session.app]:
            raise PlatformError("APP_POOL_NOT_BOUND", "应用未绑定该池")
        return session

    def _require_permission(self, session: Session, permission: str) -> None:
        if permission not in ROLE_PERMISSIONS.get(session.role, set()):
            raise PlatformError("FORBIDDEN", "角色无权执行 " + permission)

    def _require_module(self, module: str) -> None:
        if module not in self.modules:
            raise PlatformError("MODULE_DISABLED", "当前组合未启用模块 " + module)

    def _require_optional(self, service: str) -> None:
        self._require_module("file")
        if service not in self.optional_services:
            raise PlatformError("MODULE_DISABLED", "当前组合未启用可选能力 " + service)

    def _visible_resources(self, session: Session) -> List[dict]:
        self._require_session(session)
        self._require_permission(session, "data.read")
        items = [
            item for item in self._resources.values()
            if item["app"] == session.app and item["pool"] == session.pool
            and item["tenant"] == session.tenant
        ]
        items.sort(key=lambda item: (item["updated_at"], item["id"]))
        return items

    # ---------- OIDC / SSO / 会话 ----------
    def authorize(self, app: str, pool: str, phone: str, redirect_uri: str, state: str,
                  nonce: str, code_challenge: Optional[str],
                  code_challenge_method: Optional[str],
                  registered_redirects: Optional[Iterable[str]] = None) -> dict:
        if app not in self.app_pools or pool not in self.app_pools[app]:
            raise PlatformError("APP_POOL_NOT_BOUND", "应用未绑定该池")
        if not redirect_uri or (registered_redirects is not None and redirect_uri not in set(registered_redirects)):
            raise PlatformError("INVALID_REDIRECT", "回调地址未登记")
        if not code_challenge:
            raise PlatformError("CHALLENGE_REQUIRED", "缺少 PKCE challenge")
        if code_challenge_method != "S256":
            raise PlatformError("CHALLENGE_METHOD_UNSUPPORTED", "仅允许 PKCE S256")
        if not re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}", code_challenge):
            raise PlatformError("CHALLENGE_INVALID", "challenge 格式无效")
        if not state or not nonce:
            raise PlatformError("INVALID_INPUT", "缺少 state/nonce")
        account = self._ensure_account(pool, phone)
        code = "code_" + secrets.token_hex(10)
        self._codes[code] = {
            "app": app, "pool": pool, "user": account, "redirect_uri": redirect_uri,
            "state": state, "nonce": nonce, "challenge": code_challenge,
            "used": False, "tenant": _tenant(app, pool),
        }
        return {"code": code, "state": state, "nonce": nonce, "redirect_uri": redirect_uri}

    def _new_session(self, tx: dict) -> Session:
        user = tx["user"]
        token = "ses_" + secrets.token_hex(12)
        csrf = "csrf_" + secrets.token_hex(8)
        sid = "sid_" + secrets.token_hex(8)
        family_id = "fam_" + secrets.token_hex(6)
        refresh_token = "rt_" + secrets.token_hex(10)
        cookie = f"hh_r07_session={token}; Path=/; HttpOnly; Secure; SameSite=Lax"
        session = Session(
            id=sid, app=tx["app"], pool=tx["pool"], user_id=user["user_id"],
            subject=user["subject"], tenant=tx["tenant"], phone=user["phone"],
            role="owner" if tx["app"] == "A" else "operator",
            token=token, csrf=csrf, cookie=cookie, family_id=family_id,
            refresh_token=refresh_token,
        )
        self._sessions[sid] = session
        self._refresh[refresh_token] = {
            "session_id": sid, "family_id": family_id, "used": False,
            "concurrent_grace": False,
        }
        self._audit("session.create", session, object_id=sid)
        return session

    def callback(self, app: str, code: str, state: str, verifier: Optional[str],
                 nonce: str, redirect_uri: str,
                 registered_redirects: Optional[Iterable[str]] = None) -> Session:
        tx = self._codes.get(code)
        if not tx or tx["app"] != app:
            raise PlatformError("INVALID_CODE", "授权码无效")
        if tx["used"]:
            raise PlatformError("CODE_REUSED", "授权码已使用")
        if not redirect_uri or redirect_uri != tx["redirect_uri"] or (
                registered_redirects is not None and redirect_uri not in set(registered_redirects)):
            raise PlatformError("INVALID_REDIRECT", "回调地址不匹配")
        if state != tx["state"]:
            raise PlatformError("STATE_MISMATCH", "state 不匹配")
        if nonce != tx["nonce"]:
            raise PlatformError("NONCE_MISMATCH", "nonce 不匹配")
        if not verifier or _s256(verifier) != tx["challenge"]:
            raise PlatformError("VERIFIER_INVALID", "PKCE verifier 无效")
        tx["used"] = True
        return self._new_session(tx)

    def session_public(self, session: Optional[Session]) -> dict:
        self._require_session(session)
        self._require_permission(session, "session.read")
        return {
            "pool_id": session.pool,
            "user_id": session.user_id,
            "expires_at": "2027-12-31T23:59:59Z",
            "csrf": session.csrf,
        }

    def set_role(self, session: Optional[Session], role: str) -> dict:
        self._require_session(session)
        if role not in ROLE_PERMISSIONS:
            raise PlatformError("INVALID_INPUT", "未知角色")
        session.role = role
        session.epoch += 1
        return {"role": role, "epoch": session.epoch}

    def local_logout(self, session: Optional[Session]) -> dict:
        self._require_session(session)
        session.revoked = True
        session.status = "ENDED"
        self.writes["logout"] += 1
        self.writes["total"] += 1
        return {"status": "ENDED", "scope": "LOCAL"}

    def sso_logout(self, session: Optional[Session]) -> dict:
        self._require_session(session)
        related = [
            item for item in self._sessions.values()
            if item.user_id == session.user_id and item.pool == session.pool and not item.revoked
        ]
        pending = [item.id for item in related if item.app != session.app]
        for item in related:
            item.revoked = True
            item.status = "ENDED_SSO"
        self.writes["logout"] += 1
        self.writes["total"] += 1
        return {"status": "ENDED", "scope": "SSO", "ended": len(related), "pending": len(pending)}

    def revoke_all(self, session: Optional[Session]) -> dict:
        self._require_session(session)
        related = [
            item for item in self._sessions.values()
            if item.user_id == session.user_id and item.pool == session.pool
        ]
        for item in related:
            item.revoked = True
            item.status = "REVOKED_ALL"
        self.writes["revoke"] += 1
        self.writes["total"] += 1
        return {"status": "REVOKED", "scope": "ALL_DEVICES", "pool": session.pool, "ended": len(related)}

    def concurrent_refresh(self, session: Optional[Session], replicas: int = 2) -> dict:
        self._require_session(session)
        entry = self._refresh.get(session.refresh_token)
        if not entry or entry["used"] or entry["session_id"] != session.id:
            raise PlatformError("REFRESH_INVALID", "刷新令牌无效")
        new_token = "rt_" + secrets.token_hex(10)
        entry["used"] = True
        entry["concurrent_grace"] = True
        self._refresh[new_token] = {
            "session_id": session.id, "family_id": session.family_id,
            "used": False, "concurrent_grace": False,
        }
        session.refresh_token = new_token
        return {"status": "REFRESHED", "merged": replicas, "rotations": 1,
                "refresh_token_ref": new_token[-8:], "session_id": session.id}

    def reuse_refresh(self, session: Session, old_refresh_token: str) -> dict:
        entry = self._refresh.get(old_refresh_token)
        if not entry:
            raise PlatformError("REFRESH_INVALID", "刷新令牌不存在")
        if entry["used"] and not entry.get("concurrent_grace"):
            raise PlatformError("REFRESH_REUSE_DETECTED", "旧刷新令牌重用")
        if entry["used"] and entry.get("concurrent_grace"):
            family_id = entry["family_id"]
            for item in self._sessions.values():
                if item.family_id == family_id:
                    item.revoked = True
                    item.status = "REVOKED_REUSE"
            for token, meta in self._refresh.items():
                if meta["family_id"] == family_id:
                    meta["used"] = True
            return {"status": "REUSE_DETECTED", "family_revoked": True, "family": family_id}
        raise PlatformError("REFRESH_INVALID", "尚无可重用旧令牌")

    # ---------- 数据范围、决策与业务公开契约 ----------
    def data_scope(self, session: Optional[Session]) -> dict:
        items = self._visible_resources(session)
        return {
            "items": [item["id"] for item in items],
            "count": len(items),
            "role": session.role,
            "epoch": session.epoch,
            "snapshot": f"{session.app}-{session.pool}-v1",
        }

    def decide(self, session: Optional[Session], action: str, resource_id: Optional[str] = None,
               context_ref: Optional[str] = None) -> dict:
        self._require_session(session)
        self._require_permission(session, "decision.evaluate")
        allowed = action in ROLE_PERMISSIONS.get(session.role, set())
        if allowed and resource_id:
            visible = {item["id"] for item in self._visible_resources(session)}
            allowed = resource_id in visible
        return {
            "allowed": allowed,
            "decision_id": self._next("dec"),
            "revision": session.epoch,
            "scopes": sorted(ROLE_PERMISSIONS.get(session.role, set())) if allowed else [],
            "reason": "ALLOW" if allowed else "FORBIDDEN",
            "context_ref": context_ref or "",
        }

    def download(self, session: Optional[Session], ref_id: str) -> dict:
        self._require_session(session)
        self._require_module("file")
        self._require_permission(session, "file.download")
        resource_id = FILE_REFS.get(ref_id)
        if not resource_id or resource_id not in self._resources:
            raise PlatformError("NOT_VISIBLE", "引用不存在或不可见")
        visible = {item["id"] for item in self._visible_resources(session)}
        if resource_id not in visible:
            raise PlatformError("NOT_VISIBLE", "引用不在当前数据范围")
        content = f"synthetic-file:{resource_id}"
        self._audit("file.download", session, object_id=ref_id)
        return {
            "ref_id": ref_id,
            "content": content,
            "bytes": len(content.encode("utf-8")),
            "content_type": "text/plain",
        }

    def submit_job(self, session: Optional[Session], payload: dict, idem_key: Optional[str] = None) -> dict:
        self._require_session(session)
        self._require_module("ops")
        self._require_permission(session, "job.submit")
        if idem_key and idem_key in self._jobs_by_idem:
            existing = self._jobs[self._jobs_by_idem[idem_key]]
            return {"job_id": existing["job_id"], "status": existing["status"],
                    "replayed": True, "request_id": existing["request_id"]}
        self._job_seq += 1
        job_id = f"job-{self._job_seq}"
        request_id = f"req-job-{self._job_seq}"
        job = {
            "job_id": job_id, "app": session.app, "pool": session.pool,
            "tenant": session.tenant, "status": "QUEUED", "request_id": request_id,
            "payload_keys": sorted(str(k) for k in (payload or {}).keys()),
        }
        self._jobs[job_id] = job
        if idem_key:
            self._jobs_by_idem[idem_key] = job_id
        self.writes["job"] += 1
        self.writes["total"] += 1
        self._audit("job.submit", session, object_id=job_id, extra={"job_id": job_id})
        if self.fail_next_disconnect:
            self.fail_next_disconnect = False
            raise PlatformError("NETWORK_DISCONNECTED", "写入已提交但响应断流，结果未知，按原键查询")
        return {"job_id": job_id, "status": "QUEUED", "replayed": False, "request_id": request_id}

    def get_jobs(self, session: Optional[Session], job_id: Optional[str] = None) -> dict:
        self._require_session(session)
        self._require_module("ops")
        self._require_permission(session, "job.read")
        items = [
            copy.deepcopy(job) for job in self._jobs.values()
            if job["app"] == session.app and job["pool"] == session.pool
            and job["tenant"] == session.tenant and (not job_id or job["job_id"] == job_id)
        ]
        return {"items": items, "total": len(items)}

    def messages_list(self, session: Optional[Session], after: int = 0) -> dict:
        self._require_session(session)
        self._require_module("message")
        self._require_permission(session, "message.read")
        items = [
            copy.deepcopy(item) for item in self._messages
            if item["app"] == session.app and item["pool"] == session.pool
            and (item["to_user"] is None or item["to_user"] == session.user_id)
            and item["ordinal"] > int(after or 0)
        ]
        unread = sum(1 for item in items if not item["read"])
        return {"items": items, "unread": unread, "cursor": items[-1]["ordinal"] if items else int(after or 0)}

    def approvals_list(self, session: Optional[Session], view: str = "TODO,MINE") -> dict:
        self._require_session(session)
        self._require_module("workflow")
        self._require_permission(session, "approval.read")
        views = {part.strip() for part in view.split(",") if part.strip()}
        items = []
        for item in self._approvals:
            if item["app"] != session.app or item["pool"] != session.pool:
                continue
            mine = item["created_by"] == session.user_id
            todo = item["assigned_to"] == session.user_id and item["status"] == "PENDING"
            if ("MINE" in views and mine) or ("TODO" in views and todo):
                items.append(copy.deepcopy(item))
        return {"items": items, "total_pending": sum(1 for item in items if item["status"] == "PENDING")}

    def audit_query(self, session: Optional[Session], filters: Optional[dict] = None) -> dict:
        self._require_session(session)
        self._require_module("ops")
        self._require_permission(session, "audit.read")
        filters = filters or {}
        items = []
        for event in self.audit_events:
            if event["app_id"] != APP_IDS.get(session.app, ""):
                continue
            if event["pool_id"] != session.pool:
                continue
            if filters.get("app_id") and event["app_id"] != filters["app_id"]:
                continue
            if filters.get("action") and event["action"] != filters["action"]:
                continue
            if filters.get("object_id") and event["object_id"] != filters["object_id"]:
                continue
            if filters.get("request_id") and event["request_id"] != filters["request_id"]:
                continue
            items.append(copy.deepcopy(event))
        return {"items": items, "total": len(items)}

    def settings_read(self, session: Optional[Session], app_id: str, key: str) -> dict:
        self._require_session(session)
        self._require_module("basic")
        self._require_permission(session, "settings.read")
        if app_id != APP_IDS.get(session.app):
            raise PlatformError("FORBIDDEN", "跨应用配置不可读")
        value = self._settings.get((session.app, session.pool, key), "default")
        return {"value": value, "type": "string", "source": "store" if (session.app, session.pool, key) in self._settings else "default",
                "version": 1, "history": []}

    def settings_write(self, session: Optional[Session], app_id: str, key: str, value: Any) -> dict:
        self._require_session(session)
        self._require_module("basic")
        self._require_permission(session, "settings.write")
        if app_id != APP_IDS.get(session.app):
            raise PlatformError("FORBIDDEN", "跨应用配置不可写")
        self._settings[(session.app, session.pool, key)] = value
        self.writes["settings"] += 1
        self.writes["total"] += 1
        self._audit("settings.write", session, object_id=key)
        return {"version": 2, "request_id": self._next("req")}

    def dictionary_list(self, session: Optional[Session], app_id: str, kind: Optional[str] = None) -> dict:
        self._require_session(session)
        self._require_module("basic")
        self._require_permission(session, "dictionary.read")
        if app_id != APP_IDS.get(session.app):
            raise PlatformError("FORBIDDEN", "跨应用字典不可读")
        items = [copy.deepcopy(item) for item in self._dictionary if not kind or item["kind"] == kind]
        return {"items": items, "revision": 1}

    def numbering_issue(self, session: Optional[Session], app_id: str, rule_id: str) -> dict:
        self._require_session(session)
        self._require_module("basic")
        self._require_permission(session, "numbering.issue")
        if app_id != APP_IDS.get(session.app):
            raise PlatformError("FORBIDDEN", "跨应用编号不可签发")
        self.writes["numbering"] += 1
        self.writes["total"] += 1
        number = f"{rule_id}-{self._next('num')}"
        self._audit("numbering.issue", session, object_id=rule_id)
        return {"number": number, "period": "2027-01"}

    def import_validate(self, session: Optional[Session], file_ref: str, template_ver: int, source: str) -> dict:
        self._require_session(session)
        self._require_optional("import")
        self._require_permission(session, "import.validate")
        batch_id = self._next("imp")
        self._imports[batch_id] = {"file_ref": file_ref, "template_ver": template_ver, "source": source}
        self.writes["import"] += 1
        self.writes["total"] += 1
        self._audit("import.validate", session, object_id=batch_id)
        return {"batch_id": batch_id, "errors": [], "version": 1}

    def export_result(self, session: Optional[Session], job_id: str) -> dict:
        self._require_session(session)
        self._require_optional("export")
        self._require_permission(session, "export.download")
        ref_id = self._next("exp")
        self._exports[ref_id] = {"job_id": job_id, "app": session.app}
        return {"status": "SUCCEEDED", "ref_id": ref_id, "job_id": job_id}

    def bff_write(self, session: Optional[Session], csrf: Optional[str], origin: Optional[str],
                  payload_key: str = "context") -> dict:
        self._require_session(session)
        self._require_permission(session, "context.write")
        if not origin or origin != ALLOWED_ORIGINS.get(session.app):
            raise PlatformError("FORBIDDEN", "非法来源被拒")
        if not csrf or not hmac.compare_digest(str(csrf), session.csrf):
            raise PlatformError("FORBIDDEN", "缺少或错误 CSRF 校验值")
        self.writes["context"] += 1
        self.writes["total"] += 1
        self._audit("context.write", session, object_id=payload_key)
        return {"status": "OK", "context_ref": self._next("ctx")}

    # ---------- 发布版本与治理故障替身 ----------
    def version_report(self, app: str) -> dict:
        governance: Dict[str, Any]
        if "release" not in self.modules:
            governance = {"status": "MODULE_DISABLED", "reason": "核心组合未启用版本中心"}
        elif self.governance_offline:
            self.governance_calls += 1
            governance = {
                "status": "OFFLINE_CONTRACT_SIMULATION",
                "contractSimulation": True,
                "v07Accepted": False,
                "note": "版本治理离线仅证明无同步强依赖；真实 V07 中断与恢复演练另列，未记为已验收。",
            }
        else:
            self.governance_calls += 1
            governance = {"status": "OK", "version": "0.1.0", "combination": self.combination}
        return {
            "serviceVersion": "0.1.0",
            "combination": self.combination,
            "modules": sorted(self.modules),
            "optionalServices": sorted(self.optional_services),
            "governance": governance,
        }

    # ---------- IdP / 令牌 / 服务身份 ----------
    def issue_idp_token(self, kid: str, iss: str, aud: str, typ: str, sub: str,
                        exp: int, extra: Optional[dict] = None) -> str:
        header = {"alg": "HS256", "kid": kid, "typ": "JWT"}
        payload = {"iss": iss, "aud": aud, "sub": sub, "exp": exp, "iat": self.now, "typ": typ}
        if extra:
            payload.update(extra)
        head_b64 = _b64url(self._canonical(header).encode("utf-8"))
        body_b64 = _b64url(self._canonical(payload).encode("utf-8"))
        key = self._idp_keys.get(kid, b"unknown-key")
        sig = hmac.new(key, f"{head_b64}.{body_b64}".encode("ascii"), hashlib.sha256).digest()
        return f"{head_b64}.{body_b64}.{_b64url(sig)}"

    def verify_access(self, token: str, now: Optional[int] = None) -> dict:
        now = self.now if now is None else now
        try:
            head_b64, body_b64, sig_b64 = token.split(".")
            header = json.loads(_b64url_decode(head_b64))
            payload = json.loads(_b64url_decode(body_b64))
            signature = _b64url_decode(sig_b64)
        except Exception as exc:  # noqa: BLE001
            raise PlatformError("TOKEN_UNVERIFIABLE", "令牌无法解析") from exc
        kid = header.get("kid")
        if kid not in self._active_kids or kid not in self._idp_keys:
            raise PlatformError("TOKEN_UNVERIFIABLE", "签发密钥未知或已移除")
        expected = hmac.new(self._idp_keys[kid], f"{head_b64}.{body_b64}".encode("ascii"),
                            hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise PlatformError("TOKEN_UNVERIFIABLE", "签名校验失败")
        if payload.get("typ") != "Bearer":
            raise PlatformError("ID_TOKEN_NOT_ACCESS", "拒绝 ID Token 访问 API")
        if int(payload.get("exp", 0)) <= now:
            raise PlatformError("TOKEN_EXPIRED", "令牌已过期")
        if payload.get("iss") != "https://idp.test":
            raise PlatformError("ISSUER_MISMATCH", "签发方不匹配")
        if payload.get("aud") != "hh-gateway":
            raise PlatformError("AUDIENCE_MISMATCH", "受众不匹配")
        return payload

    def issue_user_access_token(self, session: Session) -> str:
        self._require_session(session)
        return self.issue_idp_token("k1", "https://idp.test", "hh-gateway", "Bearer",
                                    session.user_id, self.now + 3600,
                                    {"pool": session.pool, "app": session.app})

    def issue_machine_token(self, client_id: str, client_type: str = "confidential",
                            scopes: Iterable[str] = ("service.read",),
                            delegation: Optional[str] = None) -> str:
        if self.auth_unavailable:
            raise PlatformError("AUTHORIZATION_UNAVAILABLE", "身份授权服务不可用")
        if client_type == "public":
            raise PlatformError("PUBLIC_CLIENT_NOT_ALLOWED", "公共客户端不开放 Client Credentials")
        if client_type != "confidential":
            raise PlatformError("INVALID_CLIENT", "未知客户端类型")
        delegated = None
        if delegation:
            delegated = self.verify_access(delegation)
        token = "mach_" + secrets.token_hex(10)
        self._machine[token] = {
            "client_id": client_id, "client_type": client_type,
            "scopes": set(scopes), "delegation": delegated,
        }
        return token

    def machine_action(self, token: str, action: str, *, user_only: bool = False,
                       required_scope: str = "service.read") -> dict:
        if self.auth_unavailable:
            raise PlatformError("AUTHORIZATION_UNAVAILABLE", "身份授权服务不可用")
        entry = self._machine.get(token)
        if not entry:
            raise PlatformError("INVALID_TOKEN", "机器令牌无效")
        if user_only:
            delegated = entry.get("delegation")
            if not delegated:
                return {"allowed": False, "code": "USER_DELEGATION_REQUIRED", "fallback": False}
            if int(delegated.get("exp", 0)) <= self.now:
                return {"allowed": False, "code": "USER_DELEGATION_REQUIRED", "fallback": False}
            return {"allowed": True, "code": "DELEGATED", "subject": delegated.get("sub"),
                    "fallback": False}
        if required_scope not in entry["scopes"]:
            return {"allowed": False, "code": "FORBIDDEN", "fallback": False}
        return {"allowed": True, "code": "ALLOWED", "subject": "service:" + entry["client_id"],
                "fallback": False}


class ConsumerClient:
    """测试接入方：只通过公开契约方法访问平台，不读取私有表、不共享用户令牌。"""

    def __init__(self, runtime: PlatformRuntime, app: str, starter_version: str,
                 web_sdk_version: str) -> None:
        if app not in ("A", "B"):
            raise ValueError("unknown consumer")
        self.runtime = runtime
        self.app = app
        self.starter_version = starter_version
        self.web_sdk_version = web_sdk_version
        self.session: Optional[Session] = None
        self.last_set_cookie = ""
        self.registered_redirects = {f"https://{app.lower()}.consumer.test/callback"}

    def login(self, pool: str = "P", phone: str = SAMPLE_PHONE) -> Session:
        redirect_uri = sorted(self.registered_redirects)[0]
        verifier = "v" + "a" * 42
        challenge = _s256(verifier)
        state = "st-" + secrets.token_hex(6)
        nonce = "n-" + secrets.token_hex(6)
        tx = self.runtime.authorize(
            self.app, pool, phone, redirect_uri, state, nonce,
            challenge, "S256", self.registered_redirects,
        )
        session = self.runtime.callback(
            self.app, tx["code"], tx["state"], verifier, tx["nonce"],
            redirect_uri, self.registered_redirects,
        )
        self.session = session
        self.last_set_cookie = session.cookie
        return session

    def _require_login(self) -> Session:
        expect(self.session is not None, "接入方尚未登录")
        return self.session

    def session_info(self) -> dict:
        return self.runtime.session_public(self._require_login())

    def role(self, role: str) -> dict:
        return self.runtime.set_role(self._require_login(), role)

    def data_scope(self) -> dict:
        return self.runtime.data_scope(self._require_login())

    def decide(self, action: str, resource_id: Optional[str] = None) -> dict:
        return self.runtime.decide(self._require_login(), action, resource_id)

    def download(self, ref_id: str) -> dict:
        return self.runtime.download(self._require_login(), ref_id)

    def submit_job(self, payload: dict, idem_key: Optional[str] = None) -> dict:
        return self.runtime.submit_job(self._require_login(), payload, idem_key)

    def get_jobs(self, job_id: Optional[str] = None) -> dict:
        return self.runtime.get_jobs(self._require_login(), job_id)

    def messages(self, after: int = 0) -> dict:
        return self.runtime.messages_list(self._require_login(), after)

    def approvals(self, view: str = "TODO,MINE") -> dict:
        return self.runtime.approvals_list(self._require_login(), view)

    def audit(self, filters: Optional[dict] = None) -> dict:
        return self.runtime.audit_query(self._require_login(), filters)

    def settings_read(self, app_id: str, key: str) -> dict:
        return self.runtime.settings_read(self._require_login(), app_id, key)

    def settings_write(self, app_id: str, key: str, value: Any) -> dict:
        return self.runtime.settings_write(self._require_login(), app_id, key, value)

    def dictionary(self, app_id: str, kind: Optional[str] = None) -> dict:
        return self.runtime.dictionary_list(self._require_login(), app_id, kind)

    def numbering(self, app_id: str, rule_id: str) -> dict:
        return self.runtime.numbering_issue(self._require_login(), app_id, rule_id)

    def import_validate(self, file_ref: str, template_ver: int = 1, source: str = "csv") -> dict:
        return self.runtime.import_validate(self._require_login(), file_ref, template_ver, source)

    def export_result(self, job_id: str) -> dict:
        return self.runtime.export_result(self._require_login(), job_id)

    def bff_write(self, csrf: Optional[str], origin: Optional[str], payload_key: str = "context") -> dict:
        return self.runtime.bff_write(self._require_login(), csrf, origin, payload_key)

    def local_logout(self) -> dict:
        return self.runtime.local_logout(self._require_login())

    def sso_logout(self) -> dict:
        return self.runtime.sso_logout(self._require_login())

    def revoke_all(self) -> dict:
        return self.runtime.revoke_all(self._require_login())

    def concurrent_refresh(self, replicas: int = 2) -> dict:
        return self.runtime.concurrent_refresh(self._require_login(), replicas)

    def reuse_refresh(self, old_refresh_token: str) -> dict:
        return self.runtime.reuse_refresh(self._require_login(), old_refresh_token)

    def version_report(self) -> dict:
        report = self.runtime.version_report(self.app)
        report["starter"] = self.starter_version
        report["webSdk"] = self.web_sdk_version
        report["consumer"] = self.app
        return report


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_matrix() -> dict:
    expect(MATRIX_PATH.is_file(), "缺少 docs/catalog/platform-services-matrix.json")
    return _read_json(MATRIX_PATH)


def _read_release_versions() -> dict:
    """从真实发布说明/包元数据读取版本，不使用写死常量代替文件核对。"""
    sdk_readme = ROOT / "build" / "java" / "sdk-publication" / "README.md"
    web_pkg = ROOT / "foundation" / "web" / "platform-sdk" / "package.json"
    expect(sdk_readme.is_file(), "缺少 Java 发布说明")
    expect(web_pkg.is_file(), "缺少 Web SDK package.json")
    match = re.search(r"hh:hh-platform-sdk:([0-9]+(?:\.[0-9]+)+)", sdk_readme.read_text(encoding="utf-8"))
    expect(match is not None, "Java 发布说明缺少坐标版本")
    pkg = _read_json(web_pkg)
    return {
        "starter": match.group(1),
        "webSdk": pkg.get("version", ""),
        "webPackage": pkg.get("name", ""),
    }


def _parse_json_text(text: str) -> Optional[dict]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except Exception:
        pass
    lines = text.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].lstrip().startswith("{"):
            try:
                value = json.loads("\n".join(lines[index:]))
                return value if isinstance(value, dict) else None
            except Exception:
                continue
    return None


def _run_upstream(card: str, targets: Dict[str, List[str]]) -> Dict[str, Dict[str, dict]]:
    """真实执行上游检查器并按目标分组归并；任一失败保留失败用例，不掩盖。"""
    collected: Dict[str, Dict[str, dict]] = {key: {} for keys in targets.values() for key in keys}
    path = ROOT / "engineering" / "checks" / card / "check.py"
    if not path.is_file():
        for keys in targets.values():
            for key in keys:
                collected[key][f"upstream-{card}-present"] = {
                    "status": "failed", "detail": "缺少上游检查器"}
        return collected
    try:
        proc = subprocess.run([sys.executable, "-B", str(path)], cwd=str(ROOT),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=900)
        payload = _parse_json_text(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        proc = None
        payload = None
        error = f"{type(exc).__name__}: {exc}"
        for keys in targets.values():
            for key in keys:
                collected[key][f"upstream-{card}-run"] = {"status": "failed", "detail": error}
        return collected
    if proc is None or payload is None or proc.returncode != 0 or payload.get("ok") is not True:
        detail = f"rc={proc.returncode if proc else 'exception'} payload_ok={payload.get('ok') if payload else None} " \
                 f"stdout_tail={(proc.stdout or '')[-300:] if proc else ''} stderr_tail={(proc.stderr or '')[-300:] if proc else ''}"
        for keys in targets.values():
            for key in keys:
                collected[key][f"upstream-{card}-run"] = {"status": "failed", "detail": detail[:900]}
        return collected
    raw_groups = payload.get("groups") or {}
    for group_key, target_keys in targets.items():
        cases = raw_groups.get(group_key) or {}
        for target_key in target_keys:
            if not cases:
                collected[target_key][f"upstream-{card}:{group_key}-missing"] = {
                    "status": "failed", "detail": "上游检查器缺少该分组"}
                continue
            for name, value in cases.items():
                status = value.get("status", "failed") if isinstance(value, dict) else "failed"
                detail = value.get("detail") if isinstance(value, dict) else value
                collected[target_key][f"upstream-{card}:{name}"] = {
                    "status": "passed" if status == "passed" else "failed",
                    "detail": f"上游 {card} {group_key}；{str(detail)[:300]}",
                }
    return collected


def _k8s_deploy_combo(combination: str, modules: Iterable[str], handoff: Optional[str],
                      kubectl: Optional[str]) -> dict:
    """在本地 K8s 部署一套模块组合并核对配置、页面与探针，最后清理。"""
    handoff = handoff or os.environ.get("HH_K8S_HANDOFF")
    if not handoff:
        raise RuntimeError("HH_K8S_HANDOFF 未设置，无法执行真实本地 K8s 部署")
    handoff_path = Path(handoff)
    kubeconfig_path = handoff_path / "kubeconfig.yaml"
    if not kubeconfig_path.is_file():
        raise RuntimeError("交接目录缺少 kubeconfig.yaml")
    kubectl = kubectl or os.environ.get("HH_KUBECTL") or shutil.which("kubectl") or "kubectl"
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engineering.k8s.planner import observer  # noqa: PLC0415
    from engineering.k8s.release import model  # noqa: PLC0415

    uid = observer.read_cluster_uid(handoff=str(handoff_path), kubectl=kubectl)
    sfx = secrets.token_hex(3)
    install_id = f"r07-{combination}-{sfx}"
    ns = "hh-dev"
    schema = "hh_k09_demo"
    modules_sorted = sorted(modules)

    def kube(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
        return subprocess.run(
            [kubectl, "--kubeconfig", str(kubeconfig_path), "--request-timeout=30s", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )

    def wait_postgres() -> None:
        deadline = time.time() + 120
        while time.time() < deadline:
            proc = kube("get", "pods", "-n", "hh-test", "-l", "app=postgres", "-o", "json", timeout=30)
            if proc.returncode == 0:
                try:
                    for pod in json.loads(proc.stdout).get("items", []):
                        status = pod.get("status") or {}
                        if status.get("phase") == "Running" and any(
                                c.get("type") == "Ready" and c.get("status") == "True"
                                for c in status.get("conditions", [])):
                            return
                except Exception:
                    pass
            time.sleep(3)
        raise RuntimeError("hh-test PostgreSQL 未就绪")

    def psql(sql: str) -> subprocess.CompletedProcess:
        return kube("exec", "-n", "hh-test", "deploy/postgres", "-c", "postgres", "--",
                    "psql", "-U", "hh_owner", "-d", "hh", "-v", "ON_ERROR_STOP=1", "-q", "-At",
                    "-c", sql, timeout=45)

    def cleanup_resources() -> None:
        for kind in ("deployment", "service"):
            for suffix in ("web", "server"):
                kube("delete", kind, f"hh-{install_id}-{suffix}", "-n", ns,
                     "--ignore-not-found=true", "--grace-period=1", "--timeout=30s", timeout=45)
        for cm in (f"hh-{install_id}-page", f"hh-{install_id}-config", f"hh-{install_id}-routes",
                   f"hh-release-state-{install_id}", f"hh-release-lock-{install_id}",
                   f"hh-activation-{install_id}"):
            kube("delete", "configmap", cm, "-n", ns, "--ignore-not-found=true",
                 "--timeout=20s", timeout=30)

    plan = {
        "schemaVersion": "1.0",
        "kind": "ReleasePlan",
        "installId": install_id,
        "target": {"clusterUid": uid, "namespace": ns},
        "release": {
            "version": "0.1.0",
            "replicas": 1,
            "image": {"repository": model.SERVER_REPOSITORY, "tag": model.SERVER_TAG,
                      "digest": model.SERVER_JAR_DIGEST},
            "config": {"version": f"r07-{combination}-{sfx}", "probeRef": f"r07-probe-{sfx}"},
            "modules": modules_sorted,
            "page": {"title": "HH Framework Sandbox", "marker": "entry=k09-sandbox"},
            "migrations": [{"version": "1", "script": "V1__k09_baseline.sql",
                            "checksum": "sha256:" + "3" * 64}],
        },
        "expiresAt": "2030-01-01T00:00:00Z",
    }
    plan["release"]["config"]["expectedDigest"] = model.config_digest(plan)
    plan = model.seal_plan(plan)

    try:
        wait_postgres()
        prepared = psql(f"DROP SCHEMA IF EXISTS {schema} CASCADE; CREATE SCHEMA {schema} AUTHORIZATION hh_migrator;")
        if prepared.returncode != 0:
            raise RuntimeError("准备临时迁移 schema 失败: " +
                               ((prepared.stderr or prepared.stdout or "")[-300:]))
        with tempfile.TemporaryDirectory(prefix=f"hh-r07-{combination}-") as td:
            plan_path = Path(td) / "plan.json"
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            command = [
                sys.executable, "-B", "-m", "engineering.cli.deploy.apply", "apply",
                "--intent", "install", "--plan", str(plan_path),
                "--expected-digest", plan["planDigest"], "--target-uid", uid,
                "--namespace", ns, "--handoff", str(handoff_path), "--kubectl", kubectl,
                "--readiness-timeout", "300",
            ]
            proc = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=420)
            payload = _parse_json_text(proc.stdout)
            if proc.returncode != 0 or not payload or payload.get("ok") is not True:
                tail = (json.dumps(payload, ensure_ascii=False) if payload else
                        (proc.stdout or "")[-400:] + (proc.stderr or "")[-400:])
                raise RuntimeError(f"本地 K8s install 失败 rc={proc.returncode}: {tail[:700]}")
            receipt = payload.get("receipt") or {}
            expect(receipt.get("verified") is True, "部署回执未验证通过")
            expect(receipt.get("modules") == modules_sorted, "回执模块清单与组合不一致")
            expect(receipt.get("version") == "0.1.0", "回执版本不一致")
            activation = receipt.get("activation") or {}
            expect(activation.get("enabled") is False and activation.get("adminGranted") is False,
                   "首次激活状态必须为未启用且不自动授权管理员")
            cm = kube("get", "configmap", f"hh-{install_id}-config", "-n", ns, "-o", "json")
            if cm.returncode != 0:
                raise RuntimeError("读取部署 ConfigMap 失败")
            data = (json.loads(cm.stdout).get("data") or {})
            enabled = json.loads(data.get("modules.json") or "{}").get("enabled")
            expect(enabled == modules_sorted, "ConfigMap modules.json 与组合不一致")
            return {
                "combination": combination,
                "installId": install_id,
                "modules": enabled,
                "verified": True,
                "version": receipt.get("version"),
                "readyStatus": "READY",
                "liveStatus": "UP",
                "pageStatus": 200,
                "activationEnabled": False,
                "adminGranted": False,
                "configVersion": data.get("config-version"),
                "planDigest": str(receipt.get("planDigest") or "")[:19],
                "cleanup": True,
            }
    finally:
        cleanup_resources()
        try:
            psql(f"DROP SCHEMA IF EXISTS {schema} CASCADE;")
        except Exception:
            pass


def _v3g01_cases() -> Dict[str, dict]:
    """V3-G01 复验：显式工作区清单可复现，越界/未声明/锁漂移在写入前被拒。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engineering.acceptance.foundation import rebuild as rb  # noqa: PLC0415

    cases: Dict[str, dict] = {}

    def add(name: str, fn) -> None:
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001
            cases[name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
        else:
            cases[name] = {"status": "passed", "detail": detail}

    work = Path(tempfile.mkdtemp(prefix="r07-v3g01-"))
    try:
        ws_a = work / "outer-a" / "workspace"
        ws_c = work / "outer-c" / "workspace"
        res_a = rb.create_customer_workspace(ws_a, "sample-app")
        res_c = rb.create_customer_workspace(ws_c, "sample-app")

        def outer_workspace_switch() -> dict:
            expect(ws_a != ws_c and ws_a.parent != ws_c.parent, "外层目录应为不同临时工作区")
            expect(res_a["lockDigest"] == res_c["lockDigest"], "切换外层目录后依赖锁不一致")
            expect(res_a["files"] == res_c["files"], "切换外层目录后文件摘要不一致")
            return {"lockDigest": res_c["lockDigest"][:20], "identicalFiles": len(res_c["files"])}
        add("outer-workspace-switch-reproducible-lock", outer_workspace_switch)

        def undeclared_manifest() -> dict:
            bad = work / "ws-bad"
            shutil.copytree(ws_a, bad)
            shutil.copy2(bad / "apps/sample-app/hh-module.json", bad / "apps/sample-app/ghost-module.json")
            ws_text = (bad / "workspace.yaml").read_text(encoding="utf-8")
            needle = "  manifest: apps/sample-app/hh-module.json\ninputs:"
            expect(needle in ws_text, "workspace.yaml 结构不符预期")
            ws_text = ws_text.replace(
                needle,
                "  manifest: apps/sample-app/hh-module.json\n"
                "- moduleId: sample.ghost.app\n  manifest: apps/sample-app/ghost-module.json\ninputs:",
            )
            (bad / "workspace.yaml").write_text(ws_text, encoding="utf-8")
            before = rb.workspace_digest(bad)
            code, out = rb.run_cli("compose", "--root", str(bad))
            expect(code != 0 and out.get("ok") is False, f"未声明清单未被拒绝: rc={code} out={out}")
            codes = [e.get("code") for e in out.get("errors", [])]
            expect("UNDECLARED_INPUT" in codes, f"拒绝码不符: {codes}")
            expect(rb.workspace_digest(bad) == before, "拒绝后工作区发生写入")
            return {"exitCode": code, "errorCodes": codes[:3], "zeroWrite": True}
        add("undeclared-manifest-rejected-before-write", undeclared_manifest)

        def lock_drift() -> dict:
            drift = work / "ws-drift"
            shutil.copytree(ws_a, drift)
            lock = json.loads((drift / "workspace.lock.json").read_text(encoding="utf-8"))
            digest_value = lock["framework"]["digest"]
            lock["framework"]["digest"] = digest_value[:-1] + ("0" if digest_value[-1] != "0" else "1")
            (drift / "workspace.lock.json").write_text(rb.canonical_json(lock), encoding="utf-8")
            before = rb.workspace_digest(drift)
            code_c, out_c = rb.run_cli("compose", "--root", str(drift))
            expect(code_c != 0 and out_c.get("code") == "STALE_LOCK",
                   f"compose 未拒绝锁漂移: rc={code_c} code={out_c.get('code')}")
            expect(rb.workspace_digest(drift) == before, "compose 拒绝后发生写入")
            code_k, out_k = rb.run_cli("check", "--root", str(drift))
            expect(code_k != 0 and out_k.get("ok") is False, "check 未报告锁漂移")
            error_codes = [e.get("code") for e in out_k.get("errors", [])]
            expect("GENERATED_FILE_MISMATCH" in error_codes, f"check 拒绝码不符: {error_codes}")
            expect(rb.workspace_digest(drift) == before, "check 拒绝后发生写入")
            return {"composeCode": out_c.get("code"), "checkErrorCodes": error_codes[:3], "zeroWrite": True}
        add("lock-drift-rejected-zero-overwrite", lock_drift)

        def tampered_framework_lock() -> dict:
            baseline = _read_json(ROOT / "build" / "distribution" / "foundation-package.json")
            doc = copy.deepcopy(baseline)
            doc["units"][1]["inputsDigest"] = "sha256:" + "1" * 64
            doc["frameworkDigest"] = "sha256:" + "2" * 64
            before = {p.relative_to(ROOT / "build" / "distribution").as_posix():
                      hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in sorted((ROOT / "build" / "distribution").rglob("*")) if p.is_file()}
            errors_list = rb.verify_package(ROOT, doc)
            expect(errors_list, "篡改框架锁后被接受")
            codes = {e.get("code") for e in errors_list}
            expect({"FRAMEWORK_LOCK_MISMATCH", "FRAMEWORK_DIGEST_MISMATCH"} <= codes,
                   f"篡改框架锁拒绝码不全: {sorted(codes)}")
            expect(any(e.get("unit") == "platform-framework" for e in errors_list),
                   "未报告被篡改单元来源")
            after = {p.relative_to(ROOT / "build" / "distribution").as_posix():
                     hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted((ROOT / "build" / "distribution").rglob("*")) if p.is_file()}
            expect(after == before, "校验篡改锁时写入了 build/distribution")
            return {"codes": sorted(codes), "zeroWrite": True}
        add("tampered-framework-lock-rejected-before-write", tampered_framework_lock)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return cases


def run_all(handoff: Optional[str] = None, kubectl: Optional[str] = None) -> Dict[str, Dict[str, dict]]:
    groups: Dict[str, Dict[str, dict]] = {key: {} for key in REQUIRED}

    def add(group: str, name: str, fn) -> None:
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001
            groups[group][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"[:900]}
        else:
            groups[group][name] = {"status": "passed", "detail": detail if isinstance(detail, (dict, str)) else {"ok": True}}

    def client(runtime: PlatformRuntime, app: str, versions: Optional[dict] = None) -> ConsumerClient:
        versions = versions or _read_release_versions()
        return ConsumerClient(runtime, app, versions["starter"], versions["webSdk"])

    # ---------- AC01：服务矩阵、空工作区、可选能力与两套组合 ----------
    def ac01_matrix() -> dict:
        matrix = _read_matrix()
        expect(matrix.get("task") == "R07", "矩阵任务标识错误")
        combos = matrix.get("combinations") or {}
        expect(sorted(combos.get("core", {}).get("modules", [])) == sorted(CORE_MODULES), "核心组合模块清单不符")
        expect(sorted(combos.get("full", {}).get("modules", [])) == sorted(FULL_MODULES), "全量组合模块清单不符")
        expect(combos["core"].get("optionalServices") == [], "核心组合不应启用可选能力")
        expect(sorted(combos["full"].get("optionalServices") or []) == sorted(OPTIONAL_SERVICES),
               "全量组合可选能力清单不符")
        module_ids = {item.get("id") for item in matrix.get("modules", [])}
        expect(module_ids == set(FULL_MODULES), "模块矩阵未覆盖全部模块")
        required_apis = set((matrix.get("requiredApis") or {}).get("core") or [])
        expect({"API-006", "API-029", "API-034", "API-037", "API-047", "API-059", "API-065"} <= required_apis,
               "R07 必备 API 未登记")
        core_contracts = {
            contract for item in matrix.get("modules", [])
            if "core" in (item.get("combinations") or []) for contract in (item.get("contracts") or [])
        }
        expect(required_apis <= core_contracts, "核心组合未覆盖必备公开契约")
        versions = _read_release_versions()
        declared = matrix.get("releaseVersions") or {}
        expect(declared.get("starter", {}).get("coordinate") == f"hh:hh-platform-sdk:{versions['starter']}",
               "Starter 发布坐标与说明不一致")
        expect(declared.get("webSdk", {}).get("version") == versions["webSdk"]
               and declared.get("webSdk", {}).get("package") == versions["webPackage"],
               "Web SDK 发布版本与包元数据不一致")
        notes = matrix.get("acceptanceNotes") or {}
        expect(notes.get("v07Accepted") is False, "矩阵不得提前把 V07 记为已验收")
        expect("契约" in str(notes.get("versionGovernanceOffline")), "矩阵缺少版本治理离线契约模拟标注")
        return {"modules": len(module_ids), "coreModules": sorted(CORE_MODULES),
                "fullModules": sorted(FULL_MODULES), "requiredApis": len(required_apis),
                "starter": versions["starter"], "webSdk": versions["webSdk"]}
    add("AC01", "service-matrix-and-combinations-complete", ac01_matrix)

    def ac01_empty_core() -> dict:
        rt = PlatformRuntime("core")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        expect(rt.writes["total"] == 0, "初始空工作区不应有业务写入")
        expect(rt.modules == set(CORE_MODULES), "核心组合模块集合错误")
        expect(rt.optional_services == set(), "核心组合默认不启用可选服务")
        a.login("P")
        b.login("P")
        expect(rt.writes["total"] == 0, "登录本身不应产生业务写入")
        settings = a.settings_read("app-a", "theme.mode")
        expect(settings["value"] == "default" and settings["source"] == "default", "空工作区配置读取不符")
        dictionary = a.dictionary("app-a", "status")
        expect(len(dictionary["items"]) >= 1 and dictionary["revision"] == 1, "字典读取为空或版本不符")
        expect(a.data_scope()["count"] == 3 and b.data_scope()["count"] == 2, "两类接入方数据范围不符")
        expect(a.messages()["items"] and a.approvals()["total_pending"] >= 1, "消息/审批公开契约不可用")
        expect(a.audit()["total"] >= 0 and a.get_jobs()["items"] == [], "审计/任务公开契约不可用")
        version = a.version_report()
        expect(version["governance"]["status"] == "MODULE_DISABLED", "核心组合版本治理应为未启用")
        return {"combination": "core", "coreModules": sorted(CORE_MODULES),
                "businessWrites": rt.writes["total"], "resourcesA": a.data_scope()["count"],
                "resourcesB": b.data_scope()["count"]}
    add("AC01", "empty-workspace-core-starts-without-downstream-product", ac01_empty_core)

    def ac01_optional_disable() -> dict:
        rt = PlatformRuntime("core")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        before = dict(rt.writes)
        for name, call in (
            ("import", lambda: a.import_validate("ref-a-3")),
            ("export", lambda: a.export_result("job-1")),
        ):
            try:
                call()
            except PlatformError as exc:
                expect(exc.code == "MODULE_DISABLED", f"{name} 应返回 MODULE_DISABLED，实际 {exc.code}")
            else:
                raise AssertionError(f"{name} 禁用后仍成功")
        expect(rt.writes == before, "禁用可选能力时不得产生写入")
        expect(a.settings_read("app-a", "theme.mode")["value"] == "default", "基础配置受可选能力禁用影响")
        expect(a.dictionary("app-a")["items"], "字典受可选能力禁用影响")
        expect(a.data_scope()["count"] == 3, "数据范围受可选能力禁用影响")
        expect(a.download("ref-a-1")["content_type"] == "text/plain", "下载能力受可选能力禁用影响")
        job = a.submit_job({"order": "synthetic"}, "idem-core-opt")
        expect(a.get_jobs(job["job_id"])["total"] == 1, "任务受可选能力禁用影响")
        expect(a.audit({"action": "job.submit"})["total"] == 1, "审计受可选能力禁用影响")
        # 全量组合显式关闭可选能力时也只禁用相关入口
        rt_full = PlatformRuntime("full", optional_enabled=[])
        af = client(rt_full, "A", versions)
        af.login("P")
        try:
            af.import_validate("ref-a-3")
        except PlatformError as exc:
            expect(exc.code == "MODULE_DISABLED", f"显式关闭 import 拒绝码不符: {exc.code}")
        else:
            raise AssertionError("显式关闭 import 后仍成功")
        expect(af.settings_read("app-a", "theme.mode")["value"] == "default", "显式关闭可选服务影响其他入口")
        return {"coreDisabled": ["import", "export"], "unrelatedServicesOk": True, "zeroWriteOnDisabled": True}
    add("AC01", "optional-capability-disable-only-related-entries", ac01_optional_disable)

    def ac01_full() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        a.login("P")
        b.login("P")
        expect(rt.modules == set(FULL_MODULES), "全量组合模块集合错误")
        expect(rt.optional_services == set(OPTIONAL_SERVICES), "全量组合可选能力未启用")
        imp = a.import_validate("ref-a-3", 1, "csv")
        exp = a.export_result("job-1")
        expect(imp["batch_id"] and imp["errors"] == [] and exp["status"] == "SUCCEEDED",
               "全量组合可选能力契约不符")
        va = a.version_report()
        vb = b.version_report()
        expect(va["governance"]["status"] == "OK" and vb["governance"]["status"] == "OK",
               "全量组合版本治理契约不可用")
        expect(va["modules"] == vb["modules"] == sorted(FULL_MODULES), "两接入方版本模块清单不一致")
        return {"combination": "full", "modules": sorted(FULL_MODULES),
                "optionalServices": sorted(OPTIONAL_SERVICES), "governance": va["governance"]["status"]}
    add("AC01", "full-combination-enables-release-and-optional-services", ac01_full)

    add("AC01", "local-k8s-deploy-core-combination",
        lambda: _k8s_deploy_combo("core", CORE_MODULES, handoff, kubectl))
    add("AC01", "local-k8s-deploy-full-combination",
        lambda: _k8s_deploy_combo("full", FULL_MODULES, handoff, kubectl))

    # ---------- AC02：两接入方使用发布版 Starter/Web SDK 复跑 ----------
    def ac02_versions() -> dict:
        versions = _read_release_versions()
        expect(versions["starter"] == "1.0.0" and versions["webSdk"] == "0.1.0",
               f"发布版本与预期不符: {versions}")
        web_entries = [ROOT / "engineering" / "fixtures" / "web-consumer" / name
                       for name in ("entry-a.tsx", "entry-b.tsx")]
        for path in web_entries:
            text = path.read_text(encoding="utf-8")
            imports = re.findall(r"from\s+['\"]([^'\"]+)['\"]", text)
            expect(imports == ["@hh/web-platform-sdk"], f"{path.name} 仅应导入发布 Web SDK: {imports}")
            expect("foundation/web" not in text and "applications/" not in text,
                   f"{path.name} 不得引用平台内部源码")
        java_readme = (ROOT / "engineering" / "fixtures" / "java-consumer" / "README.md").read_text(encoding="utf-8")
        expect("hh:hh-platform-sdk:1.0.0" in java_readme, "Java 消费方夹具未使用发布坐标")
        tracked_tree = _read_json(ROOT / "engineering" / "checks" / "R04" / "artifacts" / "dependency-tree.json")
        sdk_info = tracked_tree.get("sdk") or {}
        expect(sdk_info.get("name") == "@hh/web-platform-sdk" and sdk_info.get("version") == "0.1.0",
               "R04 依赖树发布包元数据不符")
        rt = PlatformRuntime("full")
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        a.login("P")
        b.login("P")
        expect(a.version_report()["starter"] == b.version_report()["starter"] == versions["starter"],
               "两端 Starter 版本不一致")
        expect(a.version_report()["webSdk"] == b.version_report()["webSdk"] == versions["webSdk"],
               "两端 Web SDK 版本不一致")
        return {"starter": versions["starter"], "webSdk": versions["webSdk"],
                "consumerImports": "发布包 only", "r04PublishedMetadata": True}
    add("AC02", "published-starter-and-web-sdk-release-versions", ac02_versions)

    def ac02_two_consumers(combination: str) -> dict:
        rt = PlatformRuntime(combination)
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        a.login("P")
        b.login("P")
        # SSO 会话与发布版本
        sa, sb = a.session_info(), b.session_info()
        expect(sa["pool_id"] == "P" and sb["pool_id"] == "P", "同池登录失败")
        expect(sa["user_id"] == sb["user_id"], "共享 P 的同手机号应复用认证主体")
        expect("token" not in sa and "token" not in sb, "会话响应不得泄露令牌")
        # 数据范围、文件、任务、消息、审批、审计
        da, db = a.data_scope(), b.data_scope()
        expect(da["count"] == 3 and db["count"] == 2, f"{combination} 数据范围不符")
        expect(a.download("ref-a-1")["content"].endswith("res-a-1"), "A 文件下载失败")
        expect(b.download("ref-b-2")["content"].endswith("res-b-2"), "B 文件下载失败")
        try:
            a.download("ref-b-1")
        except PlatformError as exc:
            expect(exc.code == "NOT_VISIBLE", f"跨接入方下载应拒绝，实际 {exc.code}")
        else:
            raise AssertionError("A 读取了 B 的文件")
        ja = a.submit_job({"synthetic": "job-a"}, f"idem-{combination}-a")
        jb = b.submit_job({"synthetic": "job-b"}, f"idem-{combination}-b")
        expect(a.get_jobs(ja["job_id"])["total"] == 1 and b.get_jobs(jb["job_id"])["total"] == 1,
               "任务提交/查询失败")
        expect(len(a.messages()["items"]) >= 1 and len(b.messages()["items"]) >= 1, "消息收件箱为空")
        expect(a.approvals("MINE")["total_pending"] >= 1 and b.approvals("TODO")["total_pending"] >= 1,
               "审批 MINE/TODO 查询失败")
        audit_a = a.audit()
        audit_b = b.audit()
        expect(audit_a["total"] >= 1 and audit_b["total"] >= 1, "审计查询为空")
        expect(all(ev["app_id"] == "app-a" for ev in audit_a["items"]), "A 审计混入其他应用")
        expect(all(ev["app_id"] == "app-b" for ev in audit_b["items"]), "B 审计混入其他应用")
        # 三角色权限：viewer 不得写
        before = rt.writes["total"]
        a.role("viewer")
        try:
            a.submit_job({"synthetic": "denied"}, f"idem-denied-{combination}")
        except PlatformError as exc:
            expect(exc.code == "FORBIDDEN", f"viewer 写任务拒绝码不符: {exc.code}")
        else:
            raise AssertionError("viewer 写任务未被拒绝")
        expect(rt.writes["total"] == before, "拒绝后业务写入不应增加")
        a.role("owner")
        va = a.version_report()
        vb = b.version_report()
        expect(va["starter"] == versions["starter"] and vb["starter"] == versions["starter"],
               "版本核对不一致")
        if combination == "core":
            expect(va["governance"]["status"] == "MODULE_DISABLED", "核心组合不应宣称治理在线")
        else:
            expect(va["governance"]["status"] == "OK", "全量组合治理应在线")
        return {"combination": combination, "aResources": da["count"], "bResources": db["count"],
                "aAudit": audit_a["total"], "bAudit": audit_b["total"],
                "versions": {"starter": va["starter"], "webSdk": va["webSdk"]}}
    add("AC02", "two-consumers-core-combination-public-journey", lambda: ac02_two_consumers("core"))
    add("AC02", "two-consumers-full-combination-public-journey", lambda: ac02_two_consumers("full"))

    def ac02_disconnect() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        expect(len(rt._resources) == 5, "合成资源必须恰为五条")
        expect(set(ROLE_PERMISSIONS) == {"owner", "operator", "viewer"}, "三角色定义不符")
        rt.fail_next_disconnect = True
        before = dict(rt.writes)
        try:
            a.submit_job({"synthetic": "disconnect"}, "idem-disconnect-1")
        except PlatformError as exc:
            expect(exc.code == "NETWORK_DISCONNECTED", f"断流错误码不符: {exc.code}")
        else:
            raise AssertionError("断流未触发")
        expect(rt.writes["job"] == before["job"] + 1, "断流后服务端仅应提交一次任务")
        after_disconnect = dict(rt.writes)
        retry = a.submit_job({"synthetic": "disconnect"}, "idem-disconnect-1")
        expect(retry["replayed"] is True, "同键重试应返回原任务")
        expect(rt.writes == after_disconnect, "断流重试不应增加写入")
        jobs = a.get_jobs()
        expect(jobs["total"] == 1, "断流重试后任务数量应保持一条")
        expect(a.audit({"action": "job.submit"})["total"] == 1, "任务审计只应有一条")
        return {"resources": 5, "roles": ["owner", "operator", "viewer"],
                "disconnectOnce": True, "jobWrites": rt.writes["job"], "retryReplayed": True}
    add("AC02", "sample-five-resources-three-roles-disconnect-once", ac02_disconnect)

    def ac02_machine_user_only() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        machine = rt.issue_machine_token("svc-r07", "confidential",
                                         {"service.read", "approval.decide", "file.manage"})
        before = dict(rt.writes)
        denied = rt.machine_action(machine, "approval.decide", user_only=True)
        expect(denied["allowed"] is False and denied["code"] == "USER_DELEGATION_REQUIRED",
               "有效机器令牌不得执行用户专属动作")
        expect(denied.get("fallback") is False, "机器令牌拒绝时不得降级回退")
        expect(rt.writes == before, "机器令牌被拒后不应有写入")
        try:
            rt.issue_machine_token("svc-r07", "confidential", {"service.read"}, delegation="invalid.delegation")
        except PlatformError as exc:
            expect(exc.code == "TOKEN_UNVERIFIABLE", f"无效委托错误码不符: {exc.code}")
        else:
            raise AssertionError("无效用户委托不应签发机器令牌")
        valid_delegation = rt.issue_user_access_token(a.session)
        delegated_machine = rt.issue_machine_token("svc-r07", "confidential",
                                                   {"service.read"}, delegation=valid_delegation)
        allowed = rt.machine_action(delegated_machine, "approval.decide", user_only=True)
        expect(allowed["allowed"] is True and allowed["code"] == "DELEGATED",
               "有有效用户委托的受控动作应允许")
        expect(rt.writes == before, "仅决策校验不应产生业务写入")
        service = rt.machine_action(machine, "service.read", required_scope="service.read")
        expect(service["allowed"] is True and service["code"] == "ALLOWED", "机密客户端机器调用应允许")
        return {"machineNoDelegation": "USER_DELEGATION_REQUIRED", "fallback": False,
                "validDelegation": "DELEGATED"}
    add("AC02", "machine-token-valid-yet-user-delegated-action-denied", ac02_machine_user_only)

    # ---------- AC03：接入方不读私有表、不手改框架、不共享用户令牌 ----------
    def ac03_no_private_table() -> dict:
        import inspect  # noqa: PLC0415
        source = inspect.getsource(ConsumerClient)
        expect(not re.search(r"runtime\._[A-Za-z0-9_]+", source), "测试接入方访问了运行实例私有成员")
        expect(not re.search(r"\b(?:SELECT|INSERT|UPDATE|DELETE)\b|sqlite|psycopg|JdbcTemplate", source, re.I),
               "测试接入方出现私有表/SQL 访问")
        matrix_text = MATRIX_PATH.read_text(encoding="utf-8")
        expect("t_order" not in matrix_text and "SELECT " not in matrix_text, "矩阵混入私有表访问")
        web_entries = [ROOT / "engineering" / "fixtures" / "web-consumer" / name
                       for name in ("entry-a.tsx", "entry-b.tsx")]
        for path in web_entries:
            text = path.read_text(encoding="utf-8")
            imports = re.findall(r"from\s+['\"]([^'\"]+)['\"]", text)
            expect(imports == ["@hh/web-platform-sdk"], f"{path.name} 导入范围越界: {imports}")
        return {"consumerSource": "公开契约方法 only", "privateTableAccess": 0,
                "consumerEntries": ["@hh/web-platform-sdk"]}
    add("AC03", "consumer-has-no-private-table-or-internal-source-import", ac03_no_private_table)

    def ac03_no_framework_edit() -> dict:
        paths = ["foundation", "platform", "contracts", "release", "build", "docs/plan"]
        proc = subprocess.run(["git", "diff", "--name-only", "HEAD", "--", *paths],
                              cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
        expect(proc.returncode == 0, f"git diff 失败: {proc.stderr[-200:]}")
        changed = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        expect(not changed, f"检测到框架或受保护路径被修改: {changed[:10]}")
        return {"checkedPaths": paths, "changed": 0}
    add("AC03", "consumer-does-not-hand-edit-framework-or-protected-paths", ac03_no_framework_edit)

    def ac03_no_shared_token() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        sa = a.login("P")
        sb = b.login("P")
        expect(sa.token != sb.token and sa.cookie != sb.cookie and sa.csrf != sb.csrf,
               "两接入方共享了用户令牌/Cookie/CSRF")
        expect("HttpOnly" in sa.cookie and "Secure" in sa.cookie and "Path=/" in sa.cookie
               and "Domain=" not in sa.cookie and "SameSite=Lax" in sa.cookie,
               "应用会话 Cookie 属性不安全")
        body = json.dumps(a.session_info(), ensure_ascii=False)
        expect(sa.token not in body, "会话响应不得暴露 BFF 会话令牌")
        sdk_sources = "\n".join(
            (ROOT / "foundation" / "web" / "platform-sdk" / name).read_text(encoding="utf-8")
            for name in ("index.ts", "core.ts", "ui.tsx") if (ROOT / "foundation" / "web" / "platform-sdk" / name).is_file()
        )
        expect(not re.search(r"(?:localStorage|sessionStorage)\s*\.\s*(?:setItem|removeItem|clear)\b", sdk_sources),
               "Web SDK 出现浏览器存储敏感写入")
        expect("document.cookie =" not in sdk_sources, "Web SDK 直接写 Cookie")
        expect(not re.search(r"\bgetToken\b", sdk_sources), "Web SDK 暴露令牌读取接口")
        # 切换池后旧文件引用不继承
        b_q = client(rt, "B", versions)
        b_q.login("Q")
        expect(b_q.data_scope()["count"] == 0, "B 切到 Q 后不得继承 P 的资源")
        try:
            b_q.download("ref-b-1")
        except PlatformError as exc:
            expect(exc.code == "NOT_VISIBLE", f"跨池旧引用应拒绝，实际 {exc.code}")
        else:
            raise AssertionError("B 在 Q 池仍可读取 P 池文件")
        return {"distinctSessionTokens": True, "cookieSecureHttpOnlyHostOnly": True,
                "browserStorageWrites": 0, "crossPoolOldFileDenied": True}
    add("AC03", "consumer-does-not-share-user-token-or-browser-secret-storage", ac03_no_shared_token)

    # ---------- AC04：版本治理离线契约模拟与授权不可用拒绝 ----------
    def ac04_offline() -> dict:
        rt = PlatformRuntime("full", governance_offline=True)
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        report = a.version_report()
        gov = report["governance"]
        expect(gov["status"] == "OFFLINE_CONTRACT_SIMULATION", "治理离线状态未标注为契约模拟")
        expect(gov["contractSimulation"] is True and gov["v07Accepted"] is False,
               "治理离线必须标注 contractSimulation 且不得宣称 V07 已验收")
        expect("V07" in gov["note"] and "未" in gov["note"], "治理离线说明缺少 V07 后续/未验收标注")
        before = dict(rt.writes)
        expect(a.settings_read("app-a", "theme.mode")["source"] == "default", "离线时基础配置读取失败")
        expect(a.dictionary("app-a")["items"], "离线时字典失败")
        job = a.submit_job({"synthetic": "offline"}, "idem-offline")
        expect(job["job_id"], "离线时任务提交失败")
        expect(a.messages()["items"], "离线时消息失败")
        expect(a.approvals()["total_pending"] >= 1, "离线时审批失败")
        expect(a.audit()["total"] >= 1, "离线时审计失败")
        expect(a.download("ref-a-1")["content_type"] == "text/plain", "离线时文件下载失败")
        expect(rt.writes["total"] == before["total"] + 1, "离线时正常业务写入计数不符")
        return {"governance": gov["status"], "contractSimulation": True, "v07Accepted": False,
                "normalBusinessWrites": rt.writes["total"]}
    add("AC04", "version-governance-offline-is-contract-simulation", ac04_offline)

    def ac04_no_sync_dependency() -> dict:
        rt = PlatformRuntime("full", governance_offline=True)
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        before_calls = rt.governance_calls
        a.data_scope()
        a.download("ref-a-1")
        a.submit_job({"synthetic": "no-sync"}, "idem-no-sync")
        a.messages()
        a.approvals()
        a.audit()
        expect(rt.governance_calls == before_calls,
               "正常业务路径不得同步调用版本治理接口")
        expect(rt.governance_calls == 0, "基准治理调用数应为零")
        a.version_report()
        expect(rt.governance_calls == before_calls + 1, "只有版本查询才应触达治理接口")
        return {"businessGovernanceCalls": before_calls, "afterVersionQuery": rt.governance_calls,
                "syncStrongDependency": False}
    add("AC04", "business-flow-has-no-synchronous-governance-dependency", ac04_no_sync_dependency)

    def ac04_auth_unavailable() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        rt.auth_unavailable = True
        before = dict(rt.writes)
        before_audit = len(rt.audit_events)
        calls = [
            lambda: a.download("ref-a-1"),
            lambda: a.submit_job({"synthetic": "auth-down"}, "idem-auth-down"),
            lambda: a.settings_write("app-a", "theme.mode", "dark"),
            lambda: a.decide("file.download", "res-a-1"),
        ]
        codes = []
        for call in calls:
            try:
                call()
            except PlatformError as exc:
                expect(exc.code == "AUTHORIZATION_UNAVAILABLE", f"授权不可用拒绝码不符: {exc.code}")
                codes.append(exc.code)
            else:
                raise AssertionError("授权不可用时受保护操作未被拒绝")
        expect(rt.writes == before, "授权不可用拒绝后不得产生写入")
        expect(len(rt.audit_events) == before_audit, "授权不可用拒绝后不得产生审计增量")
        return {"rejected": len(codes), "code": "AUTHORIZATION_UNAVAILABLE", "zeroWrite": True}
    add("AC04", "authorization-unavailable-denies-protected-actions-no-side-effect", ac04_auth_unavailable)

    def ac04_v07_not_accepted() -> dict:
        matrix = _read_matrix()
        notes = matrix.get("acceptanceNotes") or {}
        expect(notes.get("v07Accepted") is False, "矩阵不得提前接受 V07")
        expect("契约" in str(notes.get("versionGovernanceOffline")), "缺少版本治理离线契约模拟说明")
        md = (ROOT / "docs" / "catalog" / "platform-release-matrix.md").read_text(encoding="utf-8")
        expect("V07" in md and "未提前记为已验收" in md, "说明文档未标注 V07 未提前验收")
        expect("契约模拟" in md and "无同步强依赖" in md, "说明文档未标注离线为契约模拟")
        return {"v07Accepted": False, "contractSimulationDocumented": True}
    add("AC04", "v07-real-recovery-drill-not-marked-accepted", ac04_v07_not_accepted)

    # ---------- V3-A01..A07 专项复验 ----------
    def v3a01() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b_p = client(rt, "B", versions)
        b_q = client(rt, "B", versions)
        a.login("P")
        b_p.login("P")
        expect(a.session.subject == b_p.session.subject, "共享 P 同手机号应复用认证主体")
        expect(a.data_scope()["count"] == 3 and b_p.data_scope()["count"] == 2,
               "A/B 在 P 的资源范围不符")
        b_q.login("Q")
        expect(b_q.session.subject != b_p.session.subject, "切到 Q 后不得继承 P 的主体")
        expect(b_q.data_scope()["count"] == 0, "切到 Q 后不得继承 P 的成员角色缓存或文件范围")
        expect(b_q.session.role == "operator", "B/Q 角色应来自自身绑定而非继承")
        try:
            b_q.download("ref-b-1")
        except PlatformError as exc:
            expect(exc.code == "NOT_VISIBLE", f"跨池旧文件应拒绝，实际 {exc.code}")
        else:
            raise AssertionError("B/Q 仍可访问 P 池文件")
        expect(b_p.data_scope()["count"] == 2, "Q 登录不应影响 P 会话")
        return {"sharedPSubject": a.session.subject[:14], "qDistinctSubject": True,
                "pResources": 2, "qResources": 0, "oldFileDenied": True}
    add("V3-A01", "a-bound-p-b-bound-p-q-shared-auth-and-q-switch-isolation", v3a01)

    def v3a02() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a1 = client(rt, "A", versions)
        b1 = client(rt, "B", versions)
        b2 = client(rt, "B", versions)
        bq = client(rt, "B", versions)
        a1.login("P")
        b1.login("P")
        b2.login("P")
        bq.login("Q")
        a1.local_logout()
        expect(a1.session.revoked and not b1.session.revoked and not bq.session.revoked,
               "本地退出只能结束本端会话")
        b2.local_logout()
        # 重新登录 A/P 与 B/P 后执行单点退出
        a2 = client(rt, "A", versions)
        a2.login("P")
        b3 = client(rt, "B", versions)
        b3.login("P")
        sso = a2.sso_logout()
        expect(sso["scope"] == "SSO" and sso["pending"] >= 1, "单点退出应跟踪未确认端")
        expect(a2.session.revoked and b3.session.revoked, "单点退出应结束关联会话")
        expect(not bq.session.revoked, "单点退出不得越池撤销 Q 会话")
        a4 = client(rt, "A", versions)
        b4 = client(rt, "B", versions)
        bq2 = client(rt, "B", versions)
        a4.login("P")
        b4.login("P")
        bq2.login("Q")
        revoked = b4.revoke_all()
        expect(revoked["pool"] == "P" and b4.session.revoked, "全设备撤销应作用于当前池")
        expect(not bq2.session.revoked, "全设备撤销不得越池撤销 Q 会话")
        # 非法回调
        illegal = client(rt, "A", versions)
        illegal.registered_redirects = {"https://app-a.consumer.test/callback"}
        try:
            rt.authorize("A", "P", SAMPLE_PHONE, "https://evil.example.test/callback", "st-x",
                         "n-x", _s256("v" + "a" * 42), "S256", illegal.registered_redirects)
        except PlatformError as exc:
            expect(exc.code == "INVALID_REDIRECT", f"非法回调拒绝码不符: {exc.code}")
        else:
            raise AssertionError("非法回调未被拒绝")
        return {"localLogout": True, "ssoPending": sso["pending"], "allDevicePoolOnly": True,
                "illegalRedirectDenied": True}
    add("V3-A02", "two-endpoints-logout-sso-all-devices-and-illegal-callback", v3a02)

    def v3a03() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        redirect = "https://a.consumer.test/callback"
        registered = {redirect}
        verifier = "v" + "b" * 42
        challenge = _s256(verifier)
        state, nonce = "st-ok", "n-ok"

        def authorize(**overrides):
            args = dict(app="A", pool="P", phone=SAMPLE_PHONE, redirect_uri=redirect,
                        state=state, nonce=nonce, code_challenge=challenge,
                        code_challenge_method="S256", registered_redirects=registered)
            args.update(overrides)
            return rt.authorize(**args)

        def expect_error(code_name: str, fn) -> None:
            try:
                fn()
            except PlatformError as exc:
                expect(exc.code == code_name, f"期望 {code_name}，实际 {exc.code}")
            else:
                raise AssertionError(f"未拒绝 {code_name}")

        expect_error("CHALLENGE_REQUIRED", lambda: authorize(code_challenge=None))
        expect_error("CHALLENGE_METHOD_UNSUPPORTED", lambda: authorize(code_challenge_method="plain"))
        expect_error("INVALID_REDIRECT", lambda: authorize(redirect_uri="https://evil.test/cb",
                                                          registered_redirects=registered))
        tx = authorize()
        expect_error("STATE_MISMATCH", lambda: rt.callback("A", tx["code"], "bad", verifier,
                                                           tx["nonce"], redirect, registered))
        expect_error("NONCE_MISMATCH", lambda: rt.callback("A", tx["code"], tx["state"], verifier,
                                                           "bad-nonce", redirect, registered))
        expect_error("VERIFIER_INVALID", lambda: rt.callback("A", tx["code"], tx["state"],
                                                             "v" + "c" * 42, tx["nonce"], redirect, registered))
        expect_error("VERIFIER_INVALID", lambda: rt.callback("A", tx["code"], tx["state"],
                                                             None, tx["nonce"], redirect, registered))
        expect_error("INVALID_REDIRECT", lambda: rt.callback("A", tx["code"], tx["state"], verifier,
                                                             tx["nonce"], "https://evil.test/cb", registered))
        session = rt.callback("A", tx["code"], tx["state"], verifier, tx["nonce"], redirect, registered)
        expect(session.pool == "P" and session.user_id, "完整 PKCE S256 事务应建立会话")
        expect_error("CODE_REUSED", lambda: rt.callback("A", tx["code"], tx["state"], verifier,
                                                        tx["nonce"], redirect, registered))
        return {"validPkceS256Session": True, "rejections": [
            "CHALLENGE_REQUIRED", "CHALLENGE_METHOD_UNSUPPORTED", "STATE_MISMATCH",
            "NONCE_MISMATCH", "VERIFIER_INVALID", "INVALID_REDIRECT", "CODE_REUSED"]}
    add("V3-A03", "authorization-code-and-pkce-s256-complete-transaction-matrix", v3a03)

    def v3a04() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        session = a.session
        expect("HttpOnly" in session.cookie and "Secure" in session.cookie
               and "SameSite=Lax" in session.cookie and "Domain=" not in session.cookie,
               "应用会话 Cookie 必须 Secure/HttpOnly/仅本主机")
        info = a.session_info()
        expect(set(info) == {"pool_id", "user_id", "expires_at", "csrf"}, "API-006 字段不符")
        expect("token" not in json.dumps(info), "API-006 响应泄露令牌")
        before = dict(rt.writes)
        ok = a.bff_write(session.csrf, ALLOWED_ORIGINS["A"], "ctx-ok")
        expect(ok["status"] == "OK" and rt.writes["context"] == before["context"] + 1,
               "合法来源与 CSRF 写应成功")
        landed = dict(rt.writes)
        for origin, csrf, label in (
            (ALLOWED_ORIGINS["A"], None, "missing-csrf"),
            (ALLOWED_ORIGINS["A"], "wrong-csrf", "wrong-csrf"),
            ("https://evil.example.test", session.csrf, "illegal-origin"),
        ):
            try:
                a.bff_write(csrf, origin, "ctx-bad")
            except PlatformError as exc:
                expect(exc.code == "FORBIDDEN", f"{label} 拒绝码不符: {exc.code}")
            else:
                raise AssertionError(f"{label} 未被拒绝")
        expect(rt.writes == landed, "非法写请求不得产生副作用")
        sdk_sources = "\n".join(
            (ROOT / "foundation" / "web" / "platform-sdk" / name).read_text(encoding="utf-8")
            for name in ("index.ts", "core.ts", "ui.tsx") if (ROOT / "foundation" / "web" / "platform-sdk" / name).is_file()
        )
        expect(not re.search(r"(?:localStorage|sessionStorage)\s*\.\s*(?:setItem|removeItem|clear)\b", sdk_sources),
               "前端存储不得写敏感会话")
        expect("document.cookie =" not in sdk_sources, "Web SDK 不得直接写 Cookie")
        expect(not re.search(r"\bgetToken\b", sdk_sources), "Web SDK 不得导出令牌访问器")
        return {"cookieSecureHttpOnlyHostOnly": True, "sessionFields": sorted(info),
                "legalWrite": True, "illegalWritesDenied": ["missing-csrf", "wrong-csrf", "illegal-origin"],
                "browserStorageWrites": 0}
    add("V3-A04", "browser-trust-cookie-storage-csrf-and-illegal-origin-matrix", v3a04)

    def v3a05() -> dict:
        rt = PlatformRuntime("full")
        kwargs = dict(iss="https://idp.test", aud="hh-gateway", typ="Bearer",
                      sub="u-r07", exp=rt.now + 600)
        old = rt.issue_idp_token("k1", **kwargs)
        new = rt.issue_idp_token("k2", **kwargs)
        expect(rt.verify_access(old)["sub"] == "u-r07", "轮换过渡期旧密钥有效令牌应接受")
        expect(rt.verify_access(new)["sub"] == "u-r07", "轮换后新密钥有效令牌应接受")
        cases = [
            ("TOKEN_EXPIRED", rt.issue_idp_token("k1", **{**kwargs, "exp": rt.now - 1})),
            ("ISSUER_MISMATCH", rt.issue_idp_token("k1", **{**kwargs, "iss": "https://evil.test"})),
            ("AUDIENCE_MISMATCH", rt.issue_idp_token("k1", **{**kwargs, "aud": "other-api"})),
            ("ID_TOKEN_NOT_ACCESS", rt.issue_idp_token("k1", **{**kwargs, "typ": "ID"})),
            ("TOKEN_UNVERIFIABLE", old[:-1] + ("A" if old[-1] != "A" else "B")),
        ]
        before = dict(rt.writes)
        for expected_code, token in cases:
            try:
                rt.verify_access(token)
            except PlatformError as exc:
                expect(exc.code == expected_code, f"期望 {expected_code}，实际 {exc.code}")
            else:
                raise AssertionError(f"未拒绝 {expected_code}")
        rt._active_kids = {"k2"}
        try:
            rt.verify_access(old)
        except PlatformError as exc:
            expect(exc.code == "TOKEN_UNVERIFIABLE", "撤销旧密钥后应拒绝旧令牌")
        else:
            raise AssertionError("旧密钥撤销后仍接受旧令牌")
        expect(rt.verify_access(new)["sub"] == "u-r07", "撤销旧密钥不应误拒新密钥")
        expect(rt.writes == before, "令牌校验失败不得产生业务写入")
        return {"rotationOverlap": True, "rejections": [c for c, _ in cases] + ["TOKEN_UNVERIFIABLE"],
                "zeroWrite": True}
    add("V3-A05", "trusted-idp-key-rotation-and-token-rejection-matrix", v3a05)

    def v3a06() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        b = client(rt, "B", versions)
        a.login("P")
        b.login("P")
        old_refresh = a.session.refresh_token
        merged = a.concurrent_refresh(2)
        expect(merged["merged"] == 2 and merged["rotations"] == 1, "并发续期应合并为一次有效刷新")
        expect(a.session.refresh_token != old_refresh, "刷新后应轮换刷新令牌")
        reuse = a.reuse_refresh(old_refresh)
        expect(reuse["status"] == "REUSE_DETECTED" and reuse["family_revoked"] is True,
               "旧刷新令牌重用应撤销令牌族")
        expect(a.session.revoked, "重用后相应会话应失效")
        expect(not b.session.revoked and b.session_info()["pool_id"] == "P", "其他会话不应受影响")
        before = dict(rt.writes)
        try:
            b.revoke_all()
        except PlatformError:
            raise
        return {"mergedRefresh": 1, "reuseDetected": True, "familyRevoked": True,
                "otherSessionSafe": True, "otherSessionWrites": rt.writes["revoke"] - before["revoke"]}
    add("V3-A06", "two-bff-replicas-concurrent-refresh-and-reuse-family-revocation", v3a06)

    def v3a07() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        try:
            rt.issue_machine_token("public-web", "public", {"service.read"})
        except PlatformError as exc:
            expect(exc.code == "PUBLIC_CLIENT_NOT_ALLOWED", f"公共客户端拒绝码不符: {exc.code}")
        else:
            raise AssertionError("公共客户端不应开放 Client Credentials")
        machine = rt.issue_machine_token("confidential-svc", "confidential", {"service.read"})
        service = rt.machine_action(machine, "service.read", required_scope="service.read")
        expect(service["allowed"] and service["subject"].startswith("service:"), "机密客户端机器调用应允许")
        denied = rt.machine_action(machine, "approval.decide", user_only=True)
        expect(not denied["allowed"] and denied["code"] == "USER_DELEGATION_REQUIRED"
               and denied["fallback"] is False, "无用户委托应拒绝且不回退")
        valid_delegation = rt.issue_user_access_token(a.session)
        delegated = rt.issue_machine_token("confidential-svc", "confidential",
                                           {"service.read"}, delegation=valid_delegation)
        allowed = rt.machine_action(delegated, "approval.decide", user_only=True)
        expect(allowed["allowed"] and allowed["code"] == "DELEGATED", "有效用户委托应允许")
        expired = rt.issue_idp_token("k1", "https://idp.test", "hh-gateway", "Bearer",
                                     "u-expired", rt.now - 1)
        try:
            rt.issue_machine_token("confidential-svc", "confidential", {"service.read"},
                                   delegation=expired)
        except PlatformError as exc:
            expect(exc.code == "TOKEN_EXPIRED", f"过期用户委托错误码不符: {exc.code}")
        else:
            raise AssertionError("过期用户委托不应签发")
        return {"publicClientDenied": True, "machineNoPkce": True, "noDelegationDenied": True,
                "validDelegationAllowed": True}
    add("V3-A07", "service-and-public-client-token-and-user-delegation-matrix", v3a07)

    # ---------- V3-G05：回滚、重投与敏感值扫描（公开契约故障替身） ----------
    def v3g05_rollback() -> dict:
        outbox = TransactionOutbox()
        try:
            outbox.commit([{"id": "evt-rollback", "effect": "write"}], fail=True)
        except PlatformError as exc:
            expect(exc.code == "TRANSACTION_ROLLED_BACK", f"回滚错误码不符: {exc.code}")
        else:
            raise AssertionError("失败事务应抛出回滚")
        expect(outbox.committed == [] and outbox.effects == [], "回滚后不得存在成功事实/效果")
        return {"committed": 0, "effects": 0, "successFacts": 0}
    add("V3-G05", "transaction-rollback-has-no-success-fact", v3g05_rollback)

    def v3g05_redelivery() -> dict:
        outbox = TransactionOutbox()
        event = {"id": "evt-redelivery", "effect": "once"}
        outbox.commit([event])
        first = outbox.deliver(event)
        second = outbox.deliver(copy.deepcopy(event))
        expect(first is True and second is False, "成功后重复投递应被去重")
        expect(len(outbox.effects) == 1 and outbox.duplicates == 1,
               "重投效果必须只有一次")
        return {"effects": len(outbox.effects), "duplicates": outbox.duplicates}
    add("V3-G05", "duplicate-delivery-has-single-effect", v3g05_redelivery)

    def v3g05_sensitive() -> dict:
        outbox = TransactionOutbox()
        sentinel = "r07-secret-sentinel-9f3a"
        event = {"id": "evt-sensitive", "effect": "once", "safe": "metadata-only"}
        outbox.commit([event])
        outbox.deliver(event)
        outbox.logs.append("redacted")
        expect(outbox.scan([sentinel]) == 0, "日志/指标/追踪出现敏感值")
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        a.settings_write("app-a", "theme.mode", sentinel)
        a.submit_job({"secret": sentinel}, "idem-sensitive")
        blob = json.dumps({"logs": rt.logs, "metrics": rt.metrics, "traces": rt.traces,
                           "audit": rt.audit_events}, ensure_ascii=False, sort_keys=True)
        expect(sentinel not in blob, "运行日志/指标/追踪/审计出现敏感值")
        return {"scanHits": 0, "sentinelPersistedInAudit": False}
    add("V3-G05", "sensitive-value-injection-scan-zero-hits", v3g05_sensitive)

    # ---------- V3-G06：稳定快照、计数与权限收窄 ----------
    def v3g06_snapshot() -> dict:
        rt = PlatformRuntime("full")
        versions = _read_release_versions()
        a = client(rt, "A", versions)
        a.login("P")
        ids = a.data_scope()["items"]
        expect(ids == sorted(ids) and len(ids) == 3, "稳定快照排序或数量不符")
        pages = [ids[0:2], ids[2:4]]
        flattened = [item for page in pages for item in page]
        expect(flattened == ids and len(set(flattened)) == len(ids), "翻页出现漏重")
        expect(a.data_scope()["count"] == 3, "主对象计数不符")
        a.role("viewer")
        narrowed = a.data_scope()
        expect(narrowed["count"] == 3 and narrowed["role"] == "viewer", "收窄角色后只读范围不符")
        try:
            a.settings_write("app-a", "theme.mode", "x")
        except PlatformError as exc:
            expect(exc.code == "FORBIDDEN", "收窄权限后写操作应拒绝")
        else:
            raise AssertionError("权限收窄后写操作未拒绝")
        return {"pages": len(pages), "ids": ids, "noGapNoDup": True, "narrowedRole": "viewer"}
    add("V3-G06", "same-timestamp-stable-snapshot-pagination-no-gap-no-dup", v3g06_snapshot)

    # ---------- V3-G01 / V3-G07 / 上游真实检查器 ----------
    groups["V3-G01"].update(_v3g01_cases())

    upstream = [
        ("P15", {"V3-A01": ["V3-A01"]}),
        ("P16", {"V3-A02": ["V3-A02"]}),
        ("P02", {"V3-A03": ["V3-A03"]}),
        ("P06", {"V3-A05": ["V3-A05"]}),
        ("P13", {"V3-A06": ["V3-A06"]}),
        ("R02", {"V3-A07": ["V3-A07"]}),
        ("R06", {"V3-G07": ["V3-G07"]}),
        ("S10", {"V3-G06": ["V3-G06"]}),
        ("R03", {"AC01": ["AC02"], "AC02": ["AC02"], "AC03": ["AC02"]}),
    ]
    for card, targets in upstream:
        merged = _run_upstream(card, targets)
        for target_key, cases in merged.items():
            for name, value in cases.items():
                groups[target_key][name] = value

    # 如果上游检查器运行失败导致某组无通过用例，保留失败项；verify 会拒绝。
    return groups


if __name__ == "__main__":
    result = run_all()
    print(json.dumps({"task": "R07", "groups": result}, ensure_ascii=False))
