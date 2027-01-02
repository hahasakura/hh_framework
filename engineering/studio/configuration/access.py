"""HH Deploy Studio 档案读取与动作授权（W38）：分动作鉴权、可见投影与受理判定。

输入输出契约：授权上下文、档案和动作 → 可见目标投影与受理判定。

本模块只处理合成/脱敏离线契约夹具，不连接集群、不启动业务服务、不写业务表：
- 按读取、编辑、检测、确认分别鉴权，先按上下文分区与可读状态过滤，再聚合清单与判定；
- 拒绝不得冒充空目标：未授权/上下文缺失时不返回清单与数量，合法空范围才给空清单；
- 拒绝不泄露统计：未授权动作不输出其他目标标识、名称或合计；
- 同名空间不等于同一目标，投影与会话一律以稳定 UID 为关联键；
- 读取失败与尚未安装显式区分，失败不显示为可新装。

现场 UI 操作、真实集群读回与目标写入由对应获准联调卡复验，本层不宣称现场已验证。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

TASK = "W38"
SCHEMA_VERSION = "1.0"
DEFAULT_NOW = "2027-01-02T00:00:00Z"

# 已登记的四个动作：读取、编辑、检测（检查）、确认（交接）
ACTIONS = ("read", "edit", "inspect", "confirm")
ACTION_LABELS = {
    "read": "读取",
    "edit": "编辑",
    "inspect": "检测",
    "confirm": "确认",
}

# 目标档案可读状态：正常 / 无记录 / 读取失败
READ_STATES = ("ok", "missing", "unreadable")
# 目标状态（沿用 W51 档案口径）：可新装 / 已受管 / 引导未完成 / 外部管理 / 不可核验
TARGET_STATUSES = (
    "installable", "managed", "bootstrap_incomplete", "externally_managed", "unverifiable",
)
# 允许编辑的目标状态
_EDITABLE_STATUSES = ("installable", "managed")

_CONTEXT_KEYS = ("authorized_partition", "workspace_id", "app", "env",
                 "cluster_uid", "namespace", "generation")

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization|kubeconfig)")
_VALUE_PATTERNS = (
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
)

BOUNDARY = {
    "testedBoundary": "local-contract-fixture",
    "claimsLiveUiVerified": False,
    "claimsLiveClusterVerified": False,
    "pendingJointChecks": [
        "获准隔离目标的现场 UI 操作与实际读回由联调卡复验",
        "真实集群只读核对与目标写入由获准联调卡复验",
    ],
}


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def default_context() -> dict:
    return {
        "authorized_partition": "partition-dev",
        "workspace_id": "hh-sample",
        "app": "A",
        "env": "test",
        "cluster_uid": "cluster-uid-dev",
        "namespace": "hh-test",
        "generation": 7,
    }


def _normalize_context(context) -> dict:
    if not isinstance(context, dict):
        return {}
    out = {key: context[key] for key in _CONTEXT_KEYS
           if key in context and context[key] not in (None, "")}
    if isinstance(out.get("generation"), str) and out["generation"].isdigit():
        out["generation"] = int(out["generation"])
    return out


def make_actor(subject: str, *, generation, scopes, display_name: str | None = None) -> dict:
    """构造授权身份快照；作用域只保留四个已登记动作位。"""
    scope_list = [s for s in (scopes or []) if s in ACTIONS]
    return {
        "subject": subject,
        "generation": generation,
        "scopes": scope_list,
        "displayName": display_name or subject,
    }


def read_only_actor() -> dict:
    return make_actor("demo-readonly", generation=7, scopes=["read"],
                      display_name="演示只读用户")


def editor_actor() -> dict:
    return make_actor("demo-editor", generation=7, scopes=list(ACTIONS),
                      display_name="演示编辑用户")


def make_archive(*, target_uid: str, display_name: str, namespace: str = "hh-test",
                 app: str = "A", env: str = "test", partition: str = "partition-dev",
                 workspace_id: str = "hh-sample", status: str = "managed",
                 read_state: str = "ok", takeover_allowed: bool = False,
                 generation: int = 7, secret_token: str | None = None,
                 reason: str | None = None) -> dict:
    """构造可重复的合成目标档案；secret_token 仅用于脱敏断言，不进入投影。"""
    if status not in TARGET_STATUSES:
        raise ValueError(f"unknown target status: {status}")
    if read_state not in READ_STATES:
        raise ValueError(f"unknown read state: {read_state}")
    return {
        "targetUid": target_uid,
        "displayName": display_name,
        "namespace": namespace,
        "app": app,
        "env": env,
        "partition": partition,
        "workspaceId": workspace_id,
        "generation": generation,
        "status": status,
        "readState": read_state,
        "takeoverAllowed": bool(takeover_allowed),
        "reason": reason,
        "secretToken": secret_token,
    }


def _actor_valid(actor) -> tuple[bool, str | None]:
    """核对授权身份：主体非空、代次为正整数、作用域为动作列表。"""
    if not isinstance(actor, dict):
        return False, "ACTOR_UNAUTHORIZED"
    subject = actor.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        return False, "ACTOR_UNAUTHORIZED"
    generation = actor.get("generation")
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
        return False, "ACTOR_UNAUTHORIZED"
    scopes = actor.get("scopes")
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
        return False, "ACTOR_UNAUTHORIZED"
    return True, None


def _context_matches(archive: dict, ctx: dict) -> dict:
    """按授权分区/工作区/应用/环境/命名空间核对归属。

    cluster_uid 是目标稳定身份本身，不作为清单聚合的过滤键；直接请求指定目标时
    再单独核对 UID。同名空间不等于同一目标，关联一律以 UID 为准。
    """
    required = {
        "namespace": archive.get("namespace"),
        "workspace_id": archive.get("workspaceId"),
        "app": archive.get("app"),
        "env": archive.get("env"),
        "authorized_partition": archive.get("partition"),
    }
    matched, missing = [], []
    for key, value in required.items():
        if key not in ctx or ctx[key] in (None, ""):
            missing.append(key)
            continue
        if value == ctx[key]:
            matched.append(key)
        else:
            missing.append(key)
    linked = not missing
    return {"linked": linked, "keysMatched": matched, "missingKeys": missing}


def _redact(archive: dict, removed: list) -> dict:
    """投影前剥离敏感键与凭据值；只记录路径与原因，不回传原值。"""
    safe = copy.deepcopy(archive)
    for key in list(safe):
        if _SENSITIVE_KEY_RE.search(str(key)):
            if safe.get(key) not in (None, "", []):
                removed.append({"path": f"archive.{key}", "reason": "sensitive-key"})
            safe.pop(key, None)
    for key, value in list(safe.items()):
        if isinstance(value, str):
            for reason, pattern in _VALUE_PATTERNS:
                if pattern.search(value):
                    removed.append({"path": f"archive.{key}", "reason": reason})
                    safe[key] = "[REDACTED]"
                    break
    return safe


def _action_allowed(action: str, actor: dict, archive: dict) -> tuple[bool, str | None]:
    """逐动作判定：先核对身份作用域，再核对目标状态与接管资格。"""
    if action not in actor.get("scopes", []):
        return False, "ACTION_NOT_AUTHORIZED"
    status = archive.get("status")
    if action == "read":
        return True, None
    if action == "edit":
        if status not in _EDITABLE_STATUSES:
            return False, "TARGET_STATE_NOT_EDITABLE"
        return True, None
    if action == "inspect":
        if archive.get("readState") != "ok":
            return False, "TARGET_UNREADABLE"
        return True, None
    if action == "confirm":
        if not archive.get("takeoverAllowed") or status not in _EDITABLE_STATUSES:
            return False, "TARGET_NOT_TAKEOVER"
        return True, None
    return False, "UNKNOWN_ACTION"


def _project(archive: dict, actor: dict, action: str) -> dict:
    """生成可见目标投影：仅保留稳定标识与逐动作受理标记。"""
    actions = {}
    for candidate in ACTIONS:
        allowed, _reason = _action_allowed(candidate, actor, archive)
        actions[candidate] = allowed
    return {
        "targetUid": archive.get("targetUid"),
        "displayName": archive.get("displayName"),
        "namespace": archive.get("namespace"),
        "app": archive.get("app"),
        "env": archive.get("env"),
        "partition": archive.get("partition"),
        "status": archive.get("status"),
        "readState": archive.get("readState"),
        "takeoverAllowed": bool(archive.get("takeoverAllowed")),
        "actions": actions,
        "requestedActionAdmitted": actions.get(action, False),
    }


def _rejection(action: str, code: str, location: str, reason: str) -> dict:
    return {"action": action, "code": code, "location": location, "reason": reason}


def authorize(context, actor, archives, action: str, *, now: str | None = None) -> dict:
    """授权上下文、档案和动作 → 可见目标投影与受理判定。

    纯函数：不读取现场、不发起写入。actor/context 无效或动作未授权时不返回清单与数量；
    目标级拒绝仍给出投影边界，但不产出认领或写入动作。
    """
    removed: list[dict] = []
    ctx = _normalize_context(context)
    now = now or DEFAULT_NOW

    def result(admitted: bool, reason: str | None, rejections: list[dict] | None,
               visible: list[dict] | None, count=None, with_scope: bool = True) -> dict:
        receipt = {
            "rawValuesExported": False,
            "removedFields": copy.deepcopy(removed),
            "rulesApplied": sorted({item["reason"] for item in removed}),
        }
        receipt["receiptId"] = digest_of(receipt)
        return {
            "task": TASK,
            "schemaVersion": SCHEMA_VERSION,
            "action": action,
            "admission": {
                "state": "admitted" if admitted else "rejected",
                "reason": reason,
                "rejections": rejections or [],
            },
            "projection": {
                "visible": visible,
                "visibleCount": count,
                "scope": copy.deepcopy(ctx) if with_scope else None,
            },
            "redaction": receipt,
            "boundaries": copy.deepcopy(BOUNDARY),
            "evaluatedAt": now,
        }

    if action not in ACTIONS:
        return result(False, "UNKNOWN_ACTION",
                      [_rejection(action, "UNKNOWN_ACTION", "root", "动作未登记")], None,
                      with_scope=False)

    actor_ok, actor_reason = _actor_valid(actor)
    if not actor_ok:
        return result(False, actor_reason,
                      [_rejection(action, actor_reason, "actor", "授权身份无效或已失效")], None,
                      with_scope=False)

    missing_ctx = [key for key in ("authorized_partition", "workspace_id", "app", "env",
                                   "cluster_uid", "namespace")
                   if ctx.get(key) in (None, "")]
    if missing_ctx:
        return result(False, "CONTEXT_INCOMPLETE",
                      [_rejection(action, "CONTEXT_INCOMPLETE", "context", "授权上下文不完整")],
                      None, with_scope=False)

    # 先过滤：无记录 / 读取失败 / 上下文不匹配分别排除，不进入聚合
    visible: list[dict] = []
    rejections: list[dict] = []
    blocking: list[str] = []
    for archive in archives or []:
        if archive is None:
            # 无记录不阻断清单读取，但不投影为空目标
            rejections.append(_rejection(action, "TARGET_MISSING", "-", "无目标档案记录"))
            continue
        safe = _redact(archive, removed)
        match = _context_matches(safe, ctx)
        if not match["linked"]:
            # 范围外目标对当前身份静默，不进入投影也不进入统计
            continue
        if safe.get("readState") == "unreadable":
            blocking.append("TARGET_UNREADABLE")
            rejections.append(_rejection(action, "TARGET_UNREADABLE",
                                         str(safe.get("targetUid")), "目标档案读取失败"))
            continue
        proj = _project(safe, actor, action)
        visible.append(proj)
        allowed, gate_reason = _action_allowed(action, actor, safe)
        if not allowed and gate_reason not in ("ACTION_NOT_AUTHORIZED", None):
            rejections.append(_rejection(action, gate_reason,
                                         str(safe.get("targetUid")), "目标状态不受理该动作"))

    if action not in actor.get("scopes", []):
        # 动作未授权：不返回清单、不给数量，拒绝只绑定请求动作
        return result(False, "ACTION_NOT_AUTHORIZED",
                      [_rejection(action, "ACTION_NOT_AUTHORIZED", "action",
                                   f"当前身份无{ACTION_LABELS[action]}权限")], None,
                      with_scope=False)

    admitted_targets = [p for p in visible if p["requestedActionAdmitted"]]
    if action == "read":
        if visible:
            return result(True, None, rejections, visible, len(visible))
        if blocking:
            return result(False, blocking[0], rejections, None)
        return result(True, None, rejections, [], 0)

    if admitted_targets:
        return result(True, None, rejections, visible, len(visible))

    target_reason = next((r["code"] for r in rejections
                          if r["code"] not in ("TARGET_UNREADABLE", "TARGET_MISSING")), None)
    reason = target_reason or "TARGET_NOT_ADMITTED"
    return result(False, reason, rejections, visible, None)


# ---------------------------------------------------------------------------
# SV39 会话状态：同名区分、重读选择、取消清理与迟到结果隔离
# ---------------------------------------------------------------------------

class TargetSelectionSession:
    """目标选择与会话状态机：跟踪当前目标、未保存草稿、未提交确认与在途读取。

    纯内存夹具，不连接现场；切换目标即解除旧在途绑定，迟到结果按请求标识与当前
    UID 双重核对，不得覆盖新目标详情。
    """

    def __init__(self, *, context, actor: dict, archives=None):
        self.context = _normalize_context(context)
        self.actor = actor
        self.archives = [a for a in (archives or []) if a is not None]
        self.archives_by_uid = {a["targetUid"]: a for a in self.archives}
        self.selected_uid: str | None = None
        self.detail: dict | None = None
        self.draft: dict | None = None
        self.confirmation: dict | None = None
        self._inflight: dict[str, str] = {}
        self._next_req = 0

    def _visible(self) -> list[dict]:
        return [a for a in self.archives
                if a.get("readState") == "ok" and _context_matches(a, self.context)["linked"]]

    def find_by_name(self, name: str) -> list[dict]:
        """按展示名查找；同名多目标须由调用方按 UID 消歧。"""
        return [a for a in self._visible() if a.get("displayName") == name]

    def open_target(self, target_uid: str) -> dict:
        """按稳定 UID 打开目标；解除旧在途、清空旧草稿与确认。"""
        visible_uids = {a["targetUid"] for a in self._visible()}
        if target_uid not in visible_uids:
            return {"state": "not_found", "reason": "TARGET_NOT_IN_SCOPE",
                    "targetUid": target_uid}
        self._inflight.clear()
        self.selected_uid = target_uid
        self.draft = None
        self.confirmation = None
        archive = self.archives_by_uid[target_uid]
        self.detail = _project(archive, self.actor, "read")
        return {"state": "opened", "projection": self.detail}

    def open_target_by_name(self, name: str) -> dict:
        """按名解析：同名不同 UID 判为歧义，禁止按名匹配目标。"""
        matches = self.find_by_name(name)
        if len(matches) > 1:
            return {
                "state": "ambiguous",
                "reason": "SAME_NAME_DIFFERENT_TARGET_UID",
                "targets": [{"targetUid": a["targetUid"], "displayName": a["displayName"]}
                            for a in matches],
            }
        if len(matches) == 1:
            return self.open_target(matches[0]["targetUid"])
        return {"state": "not_found", "reason": "TARGET_NOT_FOUND", "displayName": name}

    def set_draft(self, changes: dict) -> None:
        self.draft = dict(changes or {})

    def request_reread(self) -> dict:
        """发起重新读取；存在未保存输入时要求明确选择，旧详情与确认一并失效。"""
        if self.draft is not None:
            return {
                "state": "choice_required",
                "choices": ["save_first", "discard"],
                "oldDetailInvalidated": True,
                "confirmationInvalidated": True,
                "selectedUid": self.selected_uid,
            }
        self._next_req += 1
        request_id = f"req-{self._next_req:03d}"
        self._inflight[request_id] = self.selected_uid
        return {"state": "inflight", "requestId": request_id, "selectedUid": self.selected_uid}

    def cancel(self) -> dict:
        """取消当前编辑/在途：清空草稿与确认，保留当前目标。"""
        self.draft = None
        self.confirmation = None
        self._inflight.clear()
        return {"state": "cancelled", "selectedUid": self.selected_uid}

    def switch_target(self, target_uid: str) -> dict:
        """切换目标：解除旧在途绑定，清空旧详情、草稿与确认后打开新目标。"""
        self._inflight.clear()
        return self.open_target(target_uid)

    def deliver_result(self, request_id: str, archive: dict | None = None) -> dict:
        """投递读取结果；请求标识过期或与当前目标不符时拒绝覆盖。"""
        uid = self._inflight.get(request_id)
        if uid is None or uid != self.selected_uid:
            return {"state": "stale", "applied": False,
                    "reason": "STALE_RESULT_REJECTED", "selectedUid": self.selected_uid}
        self._inflight.pop(request_id, None)
        source = archive or self.archives_by_uid.get(uid)
        self.detail = _project(source, self.actor, "read")
        return {"state": "applied", "applied": True, "targetUid": uid}

    def state(self) -> dict:
        return {
            "selectedUid": self.selected_uid,
            "hasDraft": self.draft is not None,
            "hasConfirmation": self.confirmation is not None,
            "detail": self.detail,
            "inflight": list(self._inflight),
        }


def synthetic_bundle() -> dict:
    """可重复读取的合成夹具：范围内同名双 UID、可新装、外部管理、范围外与读取失败样本。"""
    ctx = default_context()
    archives = [
        make_archive(target_uid="cluster-uid-dev", display_name="sample-app",
                     status="managed", takeover_allowed=True),
        make_archive(target_uid="cluster-uid-beta", display_name="sample-app",
                     status="installable", takeover_allowed=False),
        make_archive(target_uid="cluster-uid-external", display_name="legacy-app",
                     status="externally_managed", takeover_allowed=False),
        make_archive(target_uid="cluster-uid-other", display_name="other-app",
                     app="B", env="prod", status="managed", takeover_allowed=False),
        make_archive(target_uid="cluster-uid-down", display_name="down-app",
                     read_state="unreadable", status="unverifiable"),
        None,
    ]
    bundle = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "SyntheticStudioAccessBundle",
        "context": ctx,
        "archives": archives,
    }
    bundle["bundleDigest"] = digest_of(bundle)
    return bundle
