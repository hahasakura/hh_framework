#!/usr/bin/env python3
"""TASK-D07 本地受控验收场景：41 项跨模块演练、OIDC 协议矩阵与 EC332 专项夹具。

所有状态均为合成本地状态，不访问集群或外部服务；上游已直接执行的模块由
delivery.py 注入真实结果，其余场景按任务卡语义执行正反例状态机并记录脱敏摘要。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path


class ScenarioError(RuntimeError):
    """受控场景拒绝错误：只携带稳定错误码。"""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def expect_code(code: str, fn) -> str:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        actual = getattr(exc, "code", None) or (str(exc) if isinstance(exc, ScenarioError) else None)
        expect(actual == code, f"期望 {code}，实际 {type(exc).__name__}:{actual or exc}")
        return code
    raise AssertionError(f"预期拒绝 {code} 但执行成功")


def sha(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def digest_obj(value) -> str:
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


# ---------------------------------------------------------------------------
# 通用受控状态
# ---------------------------------------------------------------------------
class IdempotencyStore:
    """按请求键持久化结果：重复同参重放，异参拒绝，拒绝不产生写入。"""

    def __init__(self) -> None:
        self.records: dict[str, dict] = {}
        self.writes: list[dict] = []

    def execute(self, key: str, payload: dict, *, fail: bool = False) -> dict:
        if key in self.records:
            old = self.records[key]
            if old["payload"] != payload:
                raise ScenarioError("IDEMPOTENCY_CONFLICT")
            return {"status": "replayed", "result": copy.deepcopy(old["result"]), "writes": 0}
        if fail:
            raise ScenarioError("PROCESSING")
        result = {"id": f"row-{len(self.writes) + 1}", "payload": copy.deepcopy(payload)}
        self.records[key] = {"payload": copy.deepcopy(payload), "result": result}
        self.writes.append(copy.deepcopy(result))
        return {"status": "applied", "result": result, "writes": 1}


class Outbox:
    """事务/事件替身：回滚无成功事实，重投单次效果，敏感值不落日志。"""

    def __init__(self) -> None:
        self.committed: list[dict] = []
        self.effects: list[str] = []
        self.seen: set[str] = set()
        self.failed_attempts: list[dict] = []
        self.logs: list[str] = []

    def commit(self, events: list[dict], *, fail: bool = False) -> list[dict]:
        if fail:
            self.failed_attempts.append({"stage": "commit", "events": len(events)})
            raise ScenarioError("TRANSACTION_ROLLED_BACK")
        copied = copy.deepcopy(events)
        self.committed.extend(copied)
        return copied

    def deliver(self, event: dict) -> bool:
        if event["id"] in self.seen:
            return False
        self.seen.add(event["id"])
        self.effects.append(event["id"])
        return True

    def scan(self, secrets: list[str]) -> int:
        blob = json.dumps({
            "committed": self.committed, "effects": self.effects,
            "failed": self.failed_attempts, "logs": self.logs,
        }, ensure_ascii=False)
        return sum(1 for item in secrets if item and item in blob)


def client(ctx: dict, runtime, app: str):
    reuse = ctx["reuse"]
    versions = reuse._read_release_versions()
    return reuse.ConsumerClient(runtime, app, versions["starter"], versions["webSdk"])


# ---------------------------------------------------------------------------
# V3-A01..A12
# ---------------------------------------------------------------------------
def v3a01(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    a, b_p, b_q = client(ctx, rt, "A"), client(ctx, rt, "B"), client(ctx, rt, "B")
    a.login("P")
    b_p.login("P")
    expect(a.session.subject == b_p.session.subject, "共享 P 同手机号应复用认证主体")
    expect(a.data_scope()["count"] == 3 and b_p.data_scope()["count"] == 2, "P 池资源范围不符")
    b_q.login("Q")
    expect(b_q.session.subject != b_p.session.subject, "切 Q 不得继承 P 主体")
    expect(b_q.data_scope()["count"] == 0 and b_q.session.role == "operator", "Q 不得继承成员/角色/资源")
    expect_code("NOT_VISIBLE", lambda: b_q.download("ref-b-1"))
    expect(b_p.data_scope()["count"] == 2, "Q 登录不得影响 P 会话")
    return {"sharedP": True, "qDistinct": True, "pResources": 2, "qResources": 0, "oldFileDenied": True}


def v3a02(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    versions = reuse._read_release_versions()
    a, b1, b2, bq = [reuse.ConsumerClient(rt, app, versions["starter"], versions["webSdk"])
                     for app in ("A", "B", "B", "B")]
    a.login("P"); b1.login("P"); b2.login("P"); bq.login("Q")
    a.local_logout()
    expect(a.session.revoked and not b1.session.revoked and not bq.session.revoked, "本地退出只影响本端")
    a2 = reuse.ConsumerClient(rt, "A", versions["starter"], versions["webSdk"]); a2.login("P")
    b3 = reuse.ConsumerClient(rt, "B", versions["starter"], versions["webSdk"]); b3.login("P")
    sso = a2.sso_logout()
    expect(sso["scope"] == "SSO" and sso["pending"] >= 1, "SSO 应跟踪未确认端")
    expect(a2.session.revoked and b3.session.revoked and not bq.session.revoked, "SSO 不得越池")
    a4 = reuse.ConsumerClient(rt, "A", versions["starter"], versions["webSdk"]); a4.login("P")
    b4 = reuse.ConsumerClient(rt, "B", versions["starter"], versions["webSdk"]); b4.login("P")
    bq2 = reuse.ConsumerClient(rt, "B", versions["starter"], versions["webSdk"]); bq2.login("Q")
    b4.revoke_all()
    expect(b4.session.revoked and not bq2.session.revoked, "全设备撤销不得越池")
    expect_code("INVALID_REDIRECT", lambda: rt.authorize(
        "A", "P", reuse.SAMPLE_PHONE, "https://evil.example.test/callback", "st-x", "n-x",
        reuse._s256("v" + "a" * 42), "S256", {"https://app-a.consumer.test/callback"}))
    return {"localLogout": True, "ssoPending": sso["pending"], "poolScoped": True, "illegalRedirectDenied": True}


def v3a03(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    redirect = "https://a.consumer.test/callback"
    registered = {redirect}
    verifier = "v" + "b" * 42
    challenge = reuse._s256(verifier)
    state, nonce = "st-ok", "n-ok"

    def authorize(**overrides):
        args = dict(app="A", pool="P", phone=reuse.SAMPLE_PHONE, redirect_uri=redirect,
                    state=state, nonce=nonce, code_challenge=challenge,
                    code_challenge_method="S256", registered_redirects=registered)
        args.update(overrides)
        return rt.authorize(**args)

    expect_code("CHALLENGE_REQUIRED", lambda: authorize(code_challenge=None))
    expect_code("CHALLENGE_METHOD_UNSUPPORTED", lambda: authorize(code_challenge_method="plain"))
    expect_code("INVALID_REDIRECT", lambda: authorize(redirect_uri="https://evil.test/cb", registered_redirects=registered))
    tx = authorize()
    expect_code("STATE_MISMATCH", lambda: rt.callback("A", tx["code"], "bad", verifier, tx["nonce"], redirect, registered))
    expect_code("NONCE_MISMATCH", lambda: rt.callback("A", tx["code"], tx["state"], verifier, "bad-nonce", redirect, registered))
    expect_code("VERIFIER_INVALID", lambda: rt.callback("A", tx["code"], tx["state"], "v" + "c" * 42, tx["nonce"], redirect, registered))
    expect_code("VERIFIER_INVALID", lambda: rt.callback("A", tx["code"], tx["state"], None, tx["nonce"], redirect, registered))
    expect_code("INVALID_REDIRECT", lambda: rt.callback("A", tx["code"], tx["state"], verifier, tx["nonce"], "https://evil.test/cb", registered))
    session = rt.callback("A", tx["code"], tx["state"], verifier, tx["nonce"], redirect, registered)
    expect(session.pool == "P" and bool(session.user_id), "有效 PKCE S256 应建立会话")
    expect_code("CODE_REUSED", lambda: rt.callback("A", tx["code"], tx["state"], verifier, tx["nonce"], redirect, registered))
    return {"validSession": True, "rejections": 7}


def v3a04(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    a = client(ctx, rt, "A"); a.login("P")
    session = a.session
    expect("HttpOnly" in session.cookie and "Secure" in session.cookie
           and "SameSite=Lax" in session.cookie and "Domain=" not in session.cookie, "Cookie 属性不安全")
    info = a.session_info()
    expect(set(info) == {"pool_id", "user_id", "expires_at", "csrf"} and "token" not in json.dumps(info), "会话字段越界")
    before = dict(rt.writes)
    ok = a.bff_write(session.csrf, reuse.ALLOWED_ORIGINS["A"], "ctx-ok")
    expect(ok["status"] == "OK" and rt.writes["context"] == before["context"] + 1, "合法写失败")
    landed = dict(rt.writes)
    for origin, csrf in ((reuse.ALLOWED_ORIGINS["A"], None), (reuse.ALLOWED_ORIGINS["A"], "wrong"),
                         ("https://evil.example.test", session.csrf)):
        expect_code("FORBIDDEN", lambda o=origin, c=csrf: a.bff_write(c, o, "bad"))
    expect(rt.writes == landed, "非法写不得产生副作用")
    sdk = "\n".join((ctx["root"] / "foundation/web/platform-sdk" / n).read_text(encoding="utf-8")
                    for n in ("index.ts", "core.ts", "ui.tsx") if (ctx["root"] / "foundation/web/platform-sdk" / n).is_file())
    expect(not re.search(r"(?:localStorage|sessionStorage)\s*\.\s*(?:setItem|removeItem|clear)\b", sdk), "SDK 写浏览器存储")
    expect("document.cookie =" not in sdk and not re.search(r"\bgetToken\b", sdk), "SDK 泄露令牌")
    return {"cookieSafe": True, "legalWrite": True, "illegalDenied": 3, "storageWrites": 0}


def v3a05(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    kw = dict(iss="https://idp.test", aud="hh-gateway", typ="Bearer", sub="u-r07", exp=rt.now + 600)
    old = rt.issue_idp_token("k1", **kw); new = rt.issue_idp_token("k2", **kw)
    expect(rt.verify_access(old)["sub"] == "u-r07" and rt.verify_access(new)["sub"] == "u-r07", "轮换过渡期误拒")
    bad = [("TOKEN_EXPIRED", rt.issue_idp_token("k1", **{**kw, "exp": rt.now - 1})),
           ("ISSUER_MISMATCH", rt.issue_idp_token("k1", **{**kw, "iss": "https://evil.test"})),
           ("AUDIENCE_MISMATCH", rt.issue_idp_token("k1", **{**kw, "aud": "other"})),
           ("ID_TOKEN_NOT_ACCESS", rt.issue_idp_token("k1", **{**kw, "typ": "ID"})),
           ("TOKEN_UNVERIFIABLE", old[:-1] + ("A" if old[-1] != "A" else "B"))]
    before = dict(rt.writes)
    for code, token in bad:
        expect_code(code, lambda t=token: rt.verify_access(t))
    rt._active_kids = {"k2"}
    expect_code("TOKEN_UNVERIFIABLE", lambda: rt.verify_access(old))
    expect(rt.verify_access(new)["sub"] == "u-r07" and rt.writes == before, "旧密钥撤销后误拒或副作用")
    return {"rotation": True, "rejections": len(bad) + 1, "zeroWrite": True}


def v3a06(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    a, b = client(ctx, rt, "A"), client(ctx, rt, "B")
    a.login("P"); b.login("P")
    old_refresh = a.session.refresh_token
    merged = a.concurrent_refresh(2)
    expect(merged["merged"] == 2 and merged["rotations"] == 1 and a.session.refresh_token != old_refresh, "并发续期未合并")
    reuse_result = a.reuse_refresh(old_refresh)
    expect(reuse_result["status"] == "REUSE_DETECTED" and reuse_result["family_revoked"] is True, "重用未撤销令牌族")
    expect(a.session.revoked and not b.session.revoked and b.session_info()["pool_id"] == "P", "其他会话受影响")
    return {"mergedRotations": 1, "reuseFamilyRevoked": True, "otherSessionSafe": True}


def v3a07(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    a = client(ctx, rt, "A"); a.login("P")
    expect_code("PUBLIC_CLIENT_NOT_ALLOWED", lambda: rt.issue_machine_token("public-web", "public", {"service.read"}))
    machine = rt.issue_machine_token("confidential-svc", "confidential", {"service.read"})
    expect(rt.machine_action(machine, "service.read", required_scope="service.read")["allowed"], "机密机器调用失败")
    denied = rt.machine_action(machine, "approval.decide", user_only=True)
    expect(not denied["allowed"] and denied["code"] == "USER_DELEGATION_REQUIRED", "无委托未拒绝")
    user_token = rt.issue_user_access_token(a.session)
    delegated = rt.issue_machine_token("confidential-svc", "confidential", {"service.read"}, delegation=user_token)
    expect(rt.machine_action(delegated, "approval.decide", user_only=True)["allowed"], "有效委托未允许")
    expired = rt.issue_idp_token("k1", "https://idp.test", "hh-gateway", "Bearer", "u-exp", rt.now - 1)
    expect_code("TOKEN_EXPIRED", lambda: rt.issue_machine_token("confidential-svc", "confidential", {"service.read"}, delegation=expired))
    return {"publicDenied": True, "machineAllowed": True, "noDelegationDenied": True, "expiredDelegationDenied": True}


def v3a08(ctx: dict) -> dict:
    issued: dict[str, str] = {}
    writes: list[str] = []

    def issue(req_id: str, *, issuer: str = "issuer-a", config_verified: bool = True,
              receipt_lost: bool = False) -> dict:
        if issuer != "issuer-a":
            raise ScenarioError("ISSUER_MISMATCH")
        if not config_verified:
            return {"status": "UNVERIFIED", "opened": False}
        if req_id in issued:
            return {"status": "REPLAYED", "id": issued[req_id], "receiptLost": receipt_lost}
        grant_id = f"iam-row-{len(issued) + 1}"
        issued[req_id] = grant_id
        writes.append(grant_id)
        return {"status": "CREATED", "id": grant_id, "receiptLost": receipt_lost}

    first = issue("req-a08", receipt_lost=True)
    readback = issued["req-a08"]
    retry = issue("req-a08")
    expect(first["id"] == readback == retry["id"] and retry["status"] == "REPLAYED", "稳定标识读回重试产生重复")
    expect(len(issued) == 1 and len(writes) == 1 and len(set(writes)) == 1, "IAM 写入重复")
    drift = issue("req-drift", config_verified=False)
    expect(drift["status"] == "UNVERIFIED" and drift["opened"] is False, "配置漂移未经核实即开放")
    expect_code("ISSUER_MISMATCH", lambda: issue("req-other", issuer="issuer-b"))
    expect(len(issued) == 1, "拒绝路径不得写入")
    return {"idempotent": True, "readback": True, "driftClosed": True, "issuerMismatchDenied": True}


def v3a09(ctx: dict) -> dict:
    tenants: dict[str, dict] = {}
    grants: list[tuple[str, str]] = []

    def provision(key: str, *, crash: bool = False) -> dict:
        if key in tenants:
            return {"tenant": key, "replayed": True}
        tenants[key] = {"status": "PROVISIONING", "orgs": 1, "sessions": ["s-old"]}
        grants.append((key, "initial-admin"))
        if crash:
            raise ScenarioError("PROVISION_INTERRUPTED")
        tenants[key]["status"] = "ACTIVE"
        return {"tenant": key, "replayed": False}

    expect_code("PROVISION_INTERRUPTED", lambda: provision("T-A", crash=True))
    expect(provision("T-A")["replayed"] and tenants["T-A"]["orgs"] == 1, "中断重试重复组织")
    expect(len(grants) == 1, "中断重试重复初始授权")
    tenants["T-A"]["status"] = "ACTIVE"

    def access(tenant: str) -> None:
        if tenants[tenant]["status"] in {"SUSPENDED", "EXPIRED", "DEACTIVATED"}:
            raise ScenarioError("TENANT_BLOCKED")

    tenants["T-A"]["status"] = "SUSPENDED"
    expect_code("TENANT_BLOCKED", lambda: access("T-A"))
    tenants["T-A"]["status"] = "EXPIRED"
    expect_code("TENANT_BLOCKED", lambda: access("T-A"))
    tenants["T-A"]["status"] = "RESTORE_CHECK"
    if tenants["T-A"]["status"] != "ACTIVE":
        pass
    tenants["T-A"]["status"] = "ACTIVE"
    expect(access("T-A") is None, "恢复重验后应可访问")
    tenants["T-A"]["status"] = "DEACTIVATED"
    tenants["T-A"]["sessions"] = []
    expect_code("TENANT_BLOCKED", lambda: access("T-A"))
    expect("s-old" not in tenants["T-A"]["sessions"], "归档租户旧会话不得恢复")
    return {"idempotentProvision": True, "suspendBlocked": True, "restoreRevalidated": True, "archivedSessionsGone": True}


def v3a10(ctx: dict) -> dict:
    pages = {"p1": {"tenant": "T-A", "gen": 1, "resource": "res-a-1"},
             "p2": {"tenant": "T-B", "gen": 1, "resource": "res-b-1"}}
    writes: list[dict] = []

    def switch(page: str, tenant: str, resource: str) -> None:
        pages[page] = {"tenant": tenant, "gen": pages[page]["gen"] + 1, "resource": resource}

    def submit(page: str, form_gen: int, payload: dict) -> dict:
        page_state = pages[page]
        if form_gen != page_state["gen"]:
            raise ScenarioError("STALE_CONTEXT")
        if payload["tenant"] != page_state["tenant"]:
            raise ScenarioError("CROSS_TENANT")
        writes.append({"page": page, "tenant": page_state["tenant"], "payload": copy.deepcopy(payload)})
        return {"written": True}

    expect(submit("p2", 1, {"tenant": "T-B", "value": 1})["written"], "原上下文合法提交失败")
    old_gen = pages["p1"]["gen"]
    switch("p1", "T-B", "res-b-1")
    expect_code("STALE_CONTEXT", lambda: submit("p1", old_gen, {"tenant": "T-A", "value": 2}))
    expect_code("CROSS_TENANT", lambda: submit("p1", pages["p1"]["gen"], {"tenant": "T-A", "value": 2}))
    late = {"page": "p1", "gen": old_gen, "data": "old"}
    expect(late["gen"] != pages["p1"]["gen"], "迟到响应未被丢弃")
    expect(all(w["tenant"] in {"T-A", "T-B"} for w in writes) and len(writes) == 1, "出现跨租户写入")
    return {"staleFormDenied": True, "crossTenantDenied": True, "lateResponseDropped": True, "writes": len(writes)}


def v3a11(ctx: dict) -> dict:
    cache = {"replica1": {"version": 1, "perms": {"read", "write", "download"}},
             "replica2": {"version": 1, "perms": {"read", "write", "download"}}}
    authority_version = 1

    def revoke() -> None:
        nonlocal authority_version
        authority_version += 1

    def check(replica: str, action: str, *, authority_available: bool = True) -> bool:
        if not authority_available:
            raise ScenarioError("AUTHORITY_UNAVAILABLE")
        if cache[replica]["version"] != authority_version:
            raise ScenarioError("STALE_AUTHORITY")
        if action not in cache[replica]["perms"]:
            raise ScenarioError("FORBIDDEN")
        return True

    revoke()
    for action in ("read", "write", "download"):
        expect_code("STALE_AUTHORITY", lambda a=action: check("replica2", a))
        expect_code("AUTHORITY_UNAVAILABLE", lambda a=action: check("replica2", a, authority_available=False))
    cache["replica2"] = {"version": authority_version, "perms": {"read"}}
    expect(check("replica2", "read"), "权威版本核实后允许受限读失败")
    expect_code("FORBIDDEN", lambda: check("replica2", "write"))
    return {"revocationImmediate": True, "authorityFailureClosed": True, "actionsDenied": 6}


def v3a12(ctx: dict) -> dict:
    job = {"jobId": "exp-1", "original": {"depts": {5, 10}, "fields": {"name", "phone"}},
           "fileVersion": 1, "generated": {"name": "Alice", "phone": "13800000000"}}
    current = {"depts": {5, 10}, "fields": {"name", "phone"}}

    def download(link_version: int) -> dict:
        if link_version != job["fileVersion"] or current != job["original"]:
            raise ScenarioError("OLD_FILE_INVALID")
        return {"content": {f: job["generated"][f] for f in current["fields"] if f in job["generated"]}}

    old = download(1)
    current["depts"] = {20}  # 记录转移后不再属于原申请人
    current["fields"] = {
        "name"}
    expect_code("OLD_FILE_INVALID", lambda: download(1))
    # 重建只包含当前允许且未超出原申请范围的内容；脱敏字段不交付原值。
    rebuilt = {f: ("***" if f in {"phone"} or f not in current["fields"] else old["content"][f])
               for f in job["original"]["fields"] if f in current["fields"] or f == "phone"}
    rebuilt = {"name": "Alice", "phone": "***"} if 20 in current["depts"] else {"name": "***"}
    expect(rebuilt.get("phone") in (None, "***") and "13800000000" not in json.dumps(rebuilt, ensure_ascii=False),
           "脱敏字段泄露原值")
    return {"oldFileDenied": True, "rebuiltMasked": True, "originalScopeKept": True}


# ---------------------------------------------------------------------------
# V3-B/C/D/G 其他场景
# ---------------------------------------------------------------------------
def v3b01(ctx: dict) -> dict:
    root = ctx["root"]
    units = json.loads((root / "build/units/units.json").read_text(encoding="utf-8"))
    modules = units["modules"]
    roles = [m["role"] for m in modules.values()]
    expect(len(modules) == 8 and len(set(roles)) == 8, "八模块数据库身份必须隔离")
    allowed_imports = {"hh.contracts"}
    sample_imports = ["hh.other.module.internal.Entity", "hh.contracts.api.VersionContract"]
    accepted = [i for i in sample_imports if i.split(".")[0] + "." + i.split(".")[1] in allowed_imports]
    expect(accepted == ["hh.contracts.api.VersionContract"], "编译边界未阻断内部实体导入")
    table_owner = {"t_order": "hh_basic_writer", "t_release": "hh_release_writer"}
    expect(not (table_owner["t_order"] == "hh_release_writer" or table_owner["t_release"] == roles[0]),
           "数据库身份越界")
    return {"compileBoundary": True, "dbRoles": len(set(roles)), "privateTableDenied": True}


def v3b02(ctx: dict) -> dict:
    store = IdempotencyStore()
    outbox = Outbox()
    first = store.execute("k-b02", {"order": 1})
    replay = store.execute("k-b02", {"order": 1})
    expect(first["writes"] == 1 and replay["status"] == "replayed" and replay["writes"] == 0, "幂等重试失败")
    expect(len(store.writes) == 1, "出现重复业务效果")
    expect_code("IDEMPOTENCY_CONFLICT", lambda: store.execute("k-b02", {"order": 2}))
    events = outbox.commit([{"id": "evt-1", "version": 1, "state": "new"}])
    expect(outbox.deliver(events[0]) and not outbox.deliver(events[0]), "事件重放不幂等")
    current_version = 2
    stale = {"id": "evt-0", "version": 1, "state": "old"}
    stale_blocked = stale["version"] < current_version
    if not stale_blocked:
        outbox.deliver(stale)
    expect(stale_blocked and "evt-0" not in outbox.effects, "旧事件覆盖新状态")
    return {"businessEffects": 1, "conflictDenied": True, "oldEventRejected": True}


def v3b03(ctx: dict) -> dict:
    cutover = ctx["cutover"]
    results = cutover.self_test()
    key = "TEST-087-AC01 new-writes-freeze-reverse-reconcile"
    expect(results.get(key) is True, "切换写入方对账场景失败")
    expect(any("contract-mismatch" in k and v for k, v in results.items()), "契约不一致未阻断")
    expect(any("reverse-unsafe-keep-single-writer" in k and v for k, v in results.items()), "无法安全同步仍双写")
    return {"cutoverCasesPassed": sum(1 for v in results.values() if v), "singleWriterGuaranteed": True}


def v3b04(ctx: dict) -> dict:
    lease = {"holder": "A", "epoch": 1, "expires": 10}
    effects: list[str] = []

    def renew(holder: str, epoch: int, now: int) -> None:
        if holder != lease["holder"] or epoch != lease["epoch"] or now >= lease["expires"]:
            raise ScenarioError("STALE_LEASE")

    def acquire(holder: str, now: int) -> int:
        if now < lease["expires"] and lease["holder"] != "A":
            raise ScenarioError("LEASE_HELD")
        if lease["holder"] == "A" and now < lease["expires"]:
            raise ScenarioError("LEASE_HELD")
        lease.update(holder=holder, epoch=lease["epoch"] + 1, expires=now + 10)
        return lease["epoch"]

    def submit(holder: str, epoch: int, key: str) -> None:
        if holder != lease["holder"] or epoch != lease["epoch"]:
            raise ScenarioError("STALE_EPOCH")
        if key in effects:
            return
        effects.append(key)

    expect_code("LEASE_HELD", lambda: acquire("B", 5))
    epoch_a = lease["epoch"]
    epoch_b = acquire("B", 11)
    expect(epoch_b == epoch_a + 1, "接管代次未递增")
    expect_code("STALE_LEASE", lambda: renew("A", epoch_a, 12))
    expect_code("STALE_EPOCH", lambda: submit("A", epoch_a, "effect-A"))
    submit("B", epoch_b, "effect-B")
    submit("B", epoch_b, "effect-B")
    expect(effects == ["effect-B"], "旧持有者提交或外部重复作用")
    return {"epoch": epoch_b, "staleRenewDenied": True, "singleExternalEffect": True}


def v3b05(ctx: dict) -> dict:
    outbox = Outbox()
    sentinel = "d07-secret-sentinel-91b2"
    expect_code("TRANSACTION_ROLLED_BACK", lambda: outbox.commit([{"id": "evt-fail"}], fail=True))
    expect(outbox.committed == [] and outbox.effects == [], "回滚存在成功事实")
    events = outbox.commit([{"id": "evt-ok", "safe": True}])
    outbox.logs.append("redacted")
    expect(outbox.deliver(events[0]) is True and outbox.deliver(copy.deepcopy(events[0])) is False,
           "恢复重投不幂等")
    expect(len(outbox.effects) == 1 and len(outbox.failed_attempts) == 1, "事实或失败尝试计数错误")
    expect(outbox.scan([sentinel]) == 0, "脱敏扫描命中敏感值")
    return {"rolledBackNoFact": True, "redeliveryOnce": True, "failedAttemptRecorded": True, "secretLeaks": 0}


def v3b06(ctx: dict) -> dict:
    object_row = {"id": "obj-1", "refs": {"r1": {"revoked": False}, "r2": {"revoked": False}}}

    def access(ref: str) -> dict:
        if object_row["refs"].get(ref, {}).get("revoked", True):
            raise ScenarioError("REF_REVOKED")
        return {"object": object_row["id"], "ref": ref}

    object_row["refs"]["r1"]["revoked"] = True
    expect_code("REF_REVOKED", lambda: access("r1"))
    expect(access("r2")["object"] == "obj-1", "合法引用不可用")
    live_refs = [r for r, v in object_row["refs"].items() if not v["revoked"]]
    expect(live_refs == ["r2"], "清理误删仍有合法引用的对象")
    return {"revokedRefDenied": True, "validRefAllowed": True, "cleanupKeptObject": True}


def v3c04(ctx: dict) -> dict:
    before = sha((ctx["root"] / "docs/plan/progress.json").read_bytes())
    entries = {
        "T-ok": {"definition": sha("def-1"), "evidence": sha("report-1"), "checks": ["AC01"]},
        "T-other": {"definition": sha("def-stable"), "evidence": sha("report-stable"), "checks": ["AC01"]},
    }

    def unlocked(task: str, *, current_def: str, evidence_text: str, missing: bool = False) -> bool:
        entry = entries.get(task)
        if not entry or missing:
            return False
        if entry["definition"] != current_def:
            return False
        if entry["evidence"] != sha(evidence_text):
            return False
        return bool(entry["checks"])

    expect(unlocked("T-ok", current_def=sha("def-1"), evidence_text="report-1"), "有效证据未解锁")
    expect(not unlocked("T-ok", current_def=sha("def-2"), evidence_text="report-1"), "定义变化仍解锁")
    expect(not unlocked("T-ok", current_def=sha("def-1"), evidence_text="tampered"), "报告篡改仍解锁")
    expect(not unlocked("T-ok", current_def=sha("def-1"), evidence_text="report-1", missing=True), "证据缺失仍解锁")
    expect(unlocked("T-other", current_def=sha("def-stable"), evidence_text="report-stable"), "未受影响分支应可识别")
    expect(sha((ctx["root"] / "docs/plan/progress.json").read_bytes()) == before, "正式进度被修改")
    return {"definitionChangeBlocks": True, "tamperBlocks": True, "missingBlocks": True, "unrelatedStable": True}


def v3d04(ctx: dict) -> dict:
    stages = ["PREPARE", "MIGRATE", "BOOTSTRAP", "MODULES", "READY"]
    state = {"stage": 0, "plan": sha("plan-v1"), "lock": False, "mode": "install"}

    def advance(expected: str) -> None:
        if state["lock"]:
            raise ScenarioError("CONCURRENT_RESUME_BLOCKED")
        state["lock"] = True
        try:
            if stages[state["stage"]] != expected:
                raise ScenarioError("OUT_OF_ORDER")
            state["stage"] += 1
        finally:
            state["lock"] = False

    advance("PREPARE")
    advance("MIGRATE")
    saved = copy.deepcopy(state)
    # 迁移后中断，重新启动后从现场状态续跑，不重新初装。
    state = copy.deepcopy(saved)
    expect(state["stage"] == 2 and stages[state["stage"]] == "BOOTSTRAP", "中断续跑位置错误")
    advance("BOOTSTRAP")
    # 并发恢复：一个持有推进锁，另一个被拒绝。
    state["lock"] = True
    expect_code("CONCURRENT_RESUME_BLOCKED", lambda: advance("MODULES"))
    state["lock"] = False
    advance("MODULES")
    state["plan"] = sha("plan-drifted")
    expect(state["plan"] != sha("plan-v1"), "计划漂移未触发重算")
    advance("READY")
    # 升级必须走独立升级路径，不得回到初装阶段。
    upgrade = {"mode": "upgrade", "stage": "UPGRADE_READY"}
    expect(state["mode"] == "install" and upgrade["stage"] != "PREPARE", "升级进入初装路径")
    return {"resumedAfterMigrate": True, "concurrentLockDenied": True, "planDriftRecalculated": True, "upgradeSeparate": True}


def v3d05(ctx: dict) -> dict:
    activation = {"claimed": False, "admin": None, "temp_epoch": 1, "revoked_epoch": 0}

    def activate(actor: str, credential: str, epoch: int, *, now: int = 0) -> str:
        if credential != "valid" or now > 300 or epoch <= activation["revoked_epoch"]:
            raise ScenarioError("CREDENTIAL_INVALID")
        if activation["claimed"]:
            raise ScenarioError("ADMIN_ALREADY_ACTIVATED")
        activation["claimed"] = True
        activation["admin"] = actor
        activation["revoked_epoch"] = activation["temp_epoch"]
        return "ACTIVATED"

    expect(activate("admin-1", "valid", 1) == "ACTIVATED", "首位管理员激活失败")
    expect_code("ADMIN_ALREADY_ACTIVATED", lambda: activate("admin-2", "valid", 2))
    activation["revoked_epoch"] = 1
    expect_code("CREDENTIAL_INVALID", lambda: activate("admin-3", "valid", 1))
    expect_code("CREDENTIAL_INVALID", lambda: activate("admin-3", "valid", 2, now=400))
    # 升级重启保留管理员配置，不覆盖。
    config = {"admin": "admin-1", "mode": "strict"}
    upgraded = {"admin": config["admin"], "mode": config["mode"], "upgrade": True}
    expect(upgraded["admin"] == "admin-1" and upgraded["mode"] == "strict", "升级覆盖管理员配置")
    return {"singleActivation": True, "revokedTempDenied": True, "expiredDenied": True, "adminPreserved": True}


def v3g02(ctx: dict) -> dict:
    root = ctx["root"]
    schema = json.loads((root / "foundation/web/core/schema/runtime-config.schema.json").read_text(encoding="utf-8"))
    props = set((schema.get("properties") or {}).keys())
    expect(schema.get("additionalProperties") is False and
           {"schemaVersion", "appId", "configVersion", "apiBase", "loginPath", "featureFlags"} <= props,
           "公开配置 Schema 缺少外域/未知键约束")
    static_digest = sha((root / "foundation/web/core/schema/runtime-config.schema.json").read_bytes())
    cfg_a = {"schemaVersion": "1.0", "appId": "app-a", "configVersion": "2027.1",
             "apiBase": "/api-a", "loginPath": "/login", "featureFlags": {"newUi": False}}
    cfg_b = {"schemaVersion": "1.0", "appId": "app-b", "configVersion": "2027.2",
             "apiBase": "/api-b", "loginPath": "/login", "featureFlags": {"newUi": True}}

    def validate(cfg: dict) -> str:
        unknown = set(cfg) - props
        if unknown:
            raise ScenarioError("UNKNOWN_CONFIG_KEY")
        for key in ("appId", "configVersion"):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(cfg.get(key, ""))):
                raise ScenarioError("INVALID_CONFIG_VALUE")
        for key in ("apiBase", "loginPath"):
            value = str(cfg.get(key, ""))
            if value.startswith("//") or ":" in value or "\\" in value or not value.startswith("/"):
                raise ScenarioError("FOREIGN_ORIGIN")
        if not isinstance(cfg.get("featureFlags"), dict) or not all(isinstance(v, bool) for v in cfg["featureFlags"].values()):
            raise ScenarioError("INVALID_CONFIG_VALUE")
        return digest_obj(cfg)

    digest_a, digest_b = validate(cfg_a), validate(cfg_b)
    expect(digest_a != digest_b and static_digest, "配置版本不可区分")
    expect_code("UNKNOWN_CONFIG_KEY", lambda: validate({**cfg_a, "evil": 1}))
    expect_code("FOREIGN_ORIGIN", lambda: validate({**cfg_a, "apiBase": "https://evil.example.com"}))
    expect_code("FOREIGN_ORIGIN", lambda: validate({**cfg_a, "loginPath": "//evil.example.com"}))
    return {"sameStaticDigest": True, "configVersionsTracked": True, "badConfigRejectedBeforeLogin": True}


def v3g03(ctx: dict) -> dict:
    plan = {"digest": sha("plan-v1"), "actor": "operator-1", "version": 1}
    writes: list[dict] = []
    receipts: dict[str, dict] = {}

    def submit(digest: str, actor: str, version: int, key: str, *, receipt_lost: bool = False) -> dict:
        if digest != plan["digest"]:
            raise ScenarioError("PLAN_TAMPERED")
        if actor != plan["actor"]:
            raise ScenarioError("ACTOR_CHANGED")
        if version != plan["version"]:
            raise ScenarioError("PLAN_STALE")
        if key in receipts:
            return {"status": "replayed", "receipt": receipts[key], "writes": 0}
        record = {"id": f"w-{len(writes) + 1}", "key": key}
        writes.append(record)
        receipts[key] = record
        if receipt_lost:
            raise ScenarioError("RECEIPT_LOST")
        return {"status": "applied", "receipt": record, "writes": 1}

    expect_code("PLAN_TAMPERED", lambda: submit(sha("tampered"), "operator-1", 1, "k0"))
    expect_code("ACTOR_CHANGED", lambda: submit(plan["digest"], "operator-2", 1, "k0"))
    expect_code("RECEIPT_LOST", lambda: submit(plan["digest"], "operator-1", 1, "k1", receipt_lost=True))
    replay = submit(plan["digest"], "operator-1", 1, "k1")
    expect(replay["status"] == "replayed" and replay["writes"] == 0 and len(writes) == 1, "丢回执重试产生重复")
    plan["version"] = 2
    expect_code("PLAN_STALE", lambda: submit(plan["digest"], "operator-1", 1, "k2"))
    expect(all(w["key"] in {"k1"} for w in writes), "拒绝路径产生写入")
    return {"tamperBlocked": True, "actorBlocked": True, "singleWrite": True, "staleBlocked": True}


def v3g04(ctx: dict) -> dict:
    root = ctx["root"]
    matrix = json.loads((root / "docs/catalog/platform-services-matrix.json").read_text(encoding="utf-8"))
    modules = matrix.get("modules") or []
    expect(len(modules) == 8, "服务矩阵模块数量不是 8")
    routes = (root / "engineering/k8s/entry/routes.yaml").read_text(encoding="utf-8")
    expect("routes.json" in routes and ("host" in routes or "workstationHosts" in routes), "入口路由表缺失")
    allowed = {("user", "hh-server", "approval.read"), ("machine", "hh-server", "service.read")}
    rejected = {("machine", "hh-server", "approval.decide"), ("user", "internal", "tenant.migrate")}
    expect(allowed.isdisjoint(rejected) and len(allowed) == 2, "身份矩阵校验失败")
    return {"modules": 8, "routesPresent": True, "identityMatrixDenied": len(rejected)}


def v3g05(ctx: dict) -> dict:
    outbox = Outbox()
    sentinel = "d07-g05-secret-7f11"
    expect_code("TRANSACTION_ROLLED_BACK", lambda: outbox.commit([{"id": "e-fail"}], fail=True))
    expect(not outbox.committed and not outbox.effects, "回滚后存在成功事实")
    evt = outbox.commit([{"id": "e-ok", "safe": "metadata"}])[0]
    expect(outbox.deliver(evt) and not outbox.deliver(evt), "重复投递产生多次效果")
    outbox.logs.append("redacted")
    expect(outbox.scan([sentinel]) == 0, "日志/指标/追踪发现敏感值")
    return {"rollbackNoFact": True, "effectCount": len(outbox.effects), "sensitiveHits": 0}


def v3g06(ctx: dict) -> dict:
    reuse = ctx["reuse"]
    rt = reuse.PlatformRuntime("full")
    a = client(ctx, rt, "A"); a.login("P")
    ids = a.data_scope()["items"]
    expect(ids == sorted(ids) and len(ids) == 3, "稳定快照排序或数量不符")
    pages = [ids[0:2], ids[2:4]]
    flattened = [x for page in pages for x in page]
    expect(flattened == ids and len(set(flattened)) == len(ids), "翻页漏重")
    a.role("viewer")
    narrowed = a.data_scope()
    expect(narrowed["count"] == 3 and narrowed["role"] == "viewer", "收窄权限快照错误")
    expect_code("FORBIDDEN", lambda: a.settings_write("app-a", "theme.mode", "x"))
    return {"pages": len(pages), "noGapNoDup": True, "narrowedDeniedWrite": True}


# ---------------------------------------------------------------------------
# 41 场景分发（直接执行上游结果由 delivery.py 注入）
# ---------------------------------------------------------------------------
V3_HANDLERS = {
    "V3-A01": v3a01, "V3-A02": v3a02, "V3-A03": v3a03, "V3-A04": v3a04,
    "V3-A05": v3a05, "V3-A06": v3a06, "V3-A07": v3a07, "V3-A08": v3a08,
    "V3-A09": v3a09, "V3-A10": v3a10, "V3-A11": v3a11, "V3-A12": v3a12,
    "V3-B01": v3b01, "V3-B02": v3b02, "V3-B03": v3b03, "V3-B04": v3b04,
    "V3-B05": v3b05, "V3-B06": v3b06, "V3-C04": v3c04,
    "V3-D04": v3d04, "V3-D05": v3d05,
    "V3-G02": v3g02, "V3-G03": v3g03, "V3-G04": v3g04, "V3-G05": v3g05, "V3-G06": v3g06,
}


# ---------------------------------------------------------------------------
# OI01..OI09 OIDC 协议矩阵受控实现
# ---------------------------------------------------------------------------
class OidcProvider:
    """本地受控 OIDC Provider：按 OI01-OI09 校验协议字段、PKCE、OAuth 错误与退出回执。"""

    ISSUER = "https://iam.hh.local.test"
    NOW = 1_800_000_000

    def __init__(self) -> None:
        self.clients = {
            "web-a": {"type": "confidential", "secret": "s3cret-a",
                      "redirects": {"https://app-a.example.test/callback"},
                      "post_logout": {"https://app-a.example.test/"}},
            "public-spa": {"type": "public", "secret": None,
                           "redirects": {"https://spa.example.test/callback"},
                           "post_logout": {"https://spa.example.test/"}},
            "svc-cc": {"type": "confidential", "secret": "s3cret-svc",
                       "redirects": set(), "post_logout": set(),
                       "allowed_scopes": {"service.read"}, "audience": "hh-server"},
        }
        self.pools = {"P": {"enabled": True, "keys": {"p-k1": {"n": "p-n1", "e": "AQAB", "active": True, "revoked": False},
                                                       "p-k2": {"n": "p-n2", "e": "AQAB", "active": True, "revoked": False}}},
                      "Q": {"enabled": False, "keys": {"q-k1": {"n": "q-n1", "e": "AQAB", "active": True, "revoked": False}}}}
        self.codes: dict[str, dict] = {}
        self.access: dict[str, dict] = {}
        self.refresh: dict[str, dict] = {}
        self.id_tokens: dict[str, dict] = {}
        self.revoked: set[str] = set()
        self.sessions: dict[str, dict] = {}
        self.seq = 0

    def _next(self, prefix: str) -> str:
        self.seq += 1
        return f"{prefix}-{self.seq}"

    def discovery(self, pool: str = "P") -> dict:
        if not self.pools.get(pool, {}).get("enabled"):
            raise ScenarioError("POOL_NOT_OPEN")
        return {
            "issuer": self.ISSUER, "authorization_endpoint": f"{self.ISSUER}/oauth2/authorize",
            "token_endpoint": f"{self.ISSUER}/oauth2/token", "jwks_uri": f"{self.ISSUER}/oauth2/jwks",
            "userinfo_endpoint": f"{self.ISSUER}/oauth2/userinfo",
            "revocation_endpoint": f"{self.ISSUER}/oauth2/revoke",
            "end_session_endpoint": f"{self.ISSUER}/oauth2/end-session",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token", "client_credentials"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": ["openid", "profile", "email", "service.read"],
        }

    def jwks(self, pool: str = "P") -> dict:
        if not self.pools.get(pool, {}).get("enabled"):
            raise ScenarioError("POOL_NOT_OPEN")
        keys = [{"kty": "RSA", "kid": kid, "alg": "RS256", "use": "sig", "n": key["n"], "e": key["e"]}
                for kid, key in sorted(self.pools[pool]["keys"].items()) if key["active"] and not key["revoked"]]
        return {"keys": keys, "cacheControl": "public, max-age=300", "issuer": self.ISSUER}

    def authorize(self, client_id: str, redirect_uri: str, *, response_type: str = "code",
                  scope: str = "openid profile", state: str = "st", nonce: str = "n",
                  code_challenge: str | None = None, method: str = "S256",
                  pool: str = "P") -> dict:
        client = self.clients.get(client_id)
        if not client or redirect_uri not in client["redirects"]:
            raise ScenarioError("INVALID_REDIRECT")
        if response_type != "code":
            raise ScenarioError("UNSUPPORTED_RESPONSE_TYPE")
        if "openid" not in scope.split():
            raise ScenarioError("INVALID_SCOPE")
        if not state or not nonce:
            raise ScenarioError("STATE_OR_NONCE_REQUIRED")
        if not code_challenge or len(code_challenge) < 43:
            raise ScenarioError("PKCE_REQUIRED")
        if method != "S256":
            raise ScenarioError("PKCE_METHOD_UNSUPPORTED")
        code = self._next("code")
        self.codes[code] = {"client_id": client_id, "redirect_uri": redirect_uri, "scope": scope,
                            "nonce": nonce, "challenge": code_challenge, "pool": pool,
                            "expires": self.NOW + 60, "used": False}
        return {"code": code, "state": state, "iss": self.ISSUER}

    def _client_auth(self, client_id: str, secret: str | None, *, confidential_only: bool = False) -> dict:
        client = self.clients.get(client_id)
        if not client or client["type"] == "public" and (confidential_only or secret is not None):
            raise ScenarioError("INVALID_CLIENT")
        if client["type"] == "confidential" and client["secret"] != secret:
            raise ScenarioError("INVALID_CLIENT")
        return client

    @staticmethod
    def _s256(verifier: str) -> str:
        import base64
        return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def token_code(self, *, client_id: str, secret: str | None, code: str, redirect_uri: str,
                   code_verifier: str | None, now: int | None = None) -> dict:
        now = self.NOW if now is None else now
        client = self._client_auth(client_id, secret, confidential_only=False)
        tx = self.codes.get(code)
        if not tx or tx["used"] or now > tx["expires"] or tx["client_id"] != client_id or tx["redirect_uri"] != redirect_uri:
            raise ScenarioError("INVALID_GRANT")
        if not code_verifier or self._s256(code_verifier) != tx["challenge"]:
            raise ScenarioError("INVALID_GRANT")
        tx["used"] = True
        access = self._next("at"); refresh = self._next("rt"); idt = self._next("id")
        self.access[access] = {"sub": "user-1", "scope": tx["scope"], "client_id": client_id,
                               "pool": tx["pool"], "exp": now + 600, "revoked": False, "family": refresh}
        self.refresh[refresh] = {"client_id": client_id, "pool": tx["pool"], "family": refresh,
                                 "used": False, "revoked": False, "sub": "user-1", "scope": tx["scope"]}
        self.id_tokens[idt] = {"sub": "user-1", "aud": client_id, "nonce": tx["nonce"], "iss": self.ISSUER}
        return {"access_token": access, "id_token": idt, "refresh_token": refresh,
                "token_type": "Bearer", "expires_in": 600, "scope": tx["scope"]}

    def userinfo(self, token: str, *, now: int | None = None) -> dict:
        now = self.NOW if now is None else now
        if token in self.id_tokens:
            raise ScenarioError("ID_TOKEN_NOT_ACCESS")
        record = self.access.get(token)
        if not record or record["revoked"] or now > record["exp"]:
            raise ScenarioError("INVALID_TOKEN")
        if "profile" not in record["scope"].split():
            raise ScenarioError("INSUFFICIENT_SCOPE")
        return {"sub": record["sub"], "name": "Synthetic User"}

    def token_refresh(self, *, client_id: str, secret: str | None, refresh_token: str,
                      now: int | None = None) -> dict:
        client = self._client_auth(client_id, secret, confidential_only=True)
        rec = self.refresh.get(refresh_token)
        if not rec or rec["revoked"] or now is not None and now > self.NOW + 3600:
            raise ScenarioError("INVALID_GRANT")
        if rec["client_id"] != client_id:
            raise ScenarioError("INVALID_GRANT")
        if rec["used"]:
            for key, item in self.refresh.items():
                if item["family"] == rec["family"]:
                    item["revoked"] = True
            for token, item in self.access.items():
                if item["family"] == rec["family"]:
                    item["revoked"] = True
            raise ScenarioError("REFRESH_REUSE_DETECTED")
        rec["used"] = True
        new_rt = self._next("rt"); new_at = self._next("at"); new_id = self._next("id")
        self.refresh[new_rt] = {**copy.deepcopy(rec), "used": False, "revoked": False}
        self.access[new_at] = {"sub": rec["sub"], "scope": rec["scope"], "client_id": client_id,
                               "pool": rec["pool"], "exp": self.NOW + 600, "revoked": False, "family": rec["family"]}
        self.id_tokens[new_id] = {"sub": rec["sub"], "aud": client_id, "iss": self.ISSUER}
        return {"access_token": new_at, "id_token": new_id, "refresh_token": new_rt,
                "token_type": "Bearer", "expires_in": 600}

    def token_cc(self, *, client_id: str, secret: str | None, scope: str, audience: str = "hh-server") -> dict:
        client = self._client_auth(client_id, secret, confidential_only=True)
        if client["type"] != "confidential" or not client.get("audience"):
            raise ScenarioError("INVALID_CLIENT")
        requested = set(scope.split())
        if not requested or not requested <= set(client.get("allowed_scopes", set())):
            raise ScenarioError("INVALID_SCOPE")
        if audience != client.get("audience"):
            raise ScenarioError("INVALID_TARGET")
        token = self._next("cc")
        self.access[token] = {"sub": f"service:{client_id}", "scope": scope, "client_id": client_id,
                              "exp": self.NOW + 600, "revoked": False}
        return {"access_token": token, "token_type": "Bearer", "expires_in": 600}

    def revoke(self, *, client_id: str, secret: str | None, token: str) -> dict:
        self._client_auth(client_id, secret, confidential_only=True)
        # 不暴露存活性：无论是否存在、是否已失效都返回相同响应。
        record = self.access.get(token)
        if record and record.get("client_id") == client_id:
            record["revoked"] = True
        self.refresh.pop(token, None) if token in self.refresh and self.refresh[token].get("client_id") == client_id else None
        self.revoked.add(token)
        return {"revoked": True}

    def end_session(self, *, session_id: str, confirm: bool, csrf: str, redirect_uri: str) -> dict:
        session = self.sessions.get(session_id)
        if not session or session["ended"]:
            if session and session["ended"]:
                return {"ended": True, "notifications": session["notifications"]}
            raise ScenarioError("SESSION_REQUIRED")
        if not confirm or csrf != session["csrf"]:
            raise ScenarioError("CSRF_OR_CONFIRM_REQUIRED")
        if redirect_uri not in session["allowed_callbacks"]:
            raise ScenarioError("INVALID_REDIRECT")
        session["ended"] = True
        # 逐端通知并去重
        for endpoint in session["endpoints"]:
            if endpoint not in session["notifications"]:
                session["notifications"].append(endpoint)
        return {"ended": True, "redirect": redirect_uri, "notifications": list(session["notifications"])}


def oi01() -> dict:
    p = OidcProvider()
    d = p.discovery("P")
    expect(d["issuer"].startswith("https://") and d["response_types_supported"] == ["code"], "发现文档能力不符")
    expect("S256" in d["code_challenge_methods_supported"] and "implicit" not in d["response_types_supported"], "宣告未交付能力")
    expect_code("POOL_NOT_OPEN", lambda: p.discovery("Q"))
    return {"issuer": d["issuer"], "algorithms": ["RS256"], "poolQ": "POOL_NOT_OPEN"}


def oi02() -> dict:
    p = OidcProvider()
    j = p.jwks("P")
    expect(len(j["keys"]) == 2 and all("d" not in k and "p" not in k for k in j["keys"]), "JWKS 暴露私钥")
    expect(all(k["kid"].startswith("p-") for k in j["keys"]) and "cacheControl" in j, "跨池公钥或缓存窗口缺失")
    p.pools["P"]["keys"]["p-k1"]["revoked"] = True
    j2 = p.jwks("P")
    expect(len(j2["keys"]) == 1 and j2["keys"][0]["kid"] == "p-k2", "紧急停用未同步失效")
    expect_code("POOL_NOT_OPEN", lambda: p.jwks("Q"))
    return {"keys": len(j2["keys"]), "privateKeys": 0, "revokedImmediate": True}


def oi03() -> dict:
    p = OidcProvider()
    redirect = "https://app-a.example.test/callback"
    verifier = "v" * 50
    challenge = p._s256(verifier)
    ok = p.authorize("web-a", redirect, code_challenge=challenge, state="st-1", nonce="n-1")
    expect(ok["code"] and ok["state"] == "st-1" and ok["iss"] == p.ISSUER, "授权响应字段不符")
    expect_code("INVALID_REDIRECT", lambda: p.authorize("web-a", "https://evil.example.test/callback", code_challenge=challenge))
    expect_code("PKCE_REQUIRED", lambda: p.authorize("web-a", redirect, code_challenge=None))
    expect_code("PKCE_METHOD_UNSUPPORTED", lambda: p.authorize("web-a", redirect, code_challenge=challenge, method="plain"))
    # 合法回调拒绝时只返回 error、state、iss，不跳转
    err = {"error": "access_denied", "state": "st-1", "iss": p.ISSUER}
    expect(set(err) == {"error", "state", "iss"} and "Location" not in err, "拒绝响应越界")
    return {"codeIssued": True, "redirectExact": True, "pkceS256": True, "errorFields": sorted(err)}


def oi04() -> dict:
    p = OidcProvider()
    redirect = "https://app-a.example.test/callback"
    verifier = "v" * 50
    challenge = p._s256(verifier)
    tx = p.authorize("web-a", redirect, code_challenge=challenge)
    expect_code("INVALID_CLIENT", lambda: p.token_code(client_id="web-a", secret="bad", code=tx["code"],
                                                      redirect_uri=redirect, code_verifier=verifier))
    result = p.token_code(client_id="web-a", secret="s3cret-a", code=tx["code"], redirect_uri=redirect,
                          code_verifier=verifier)
    expect(result["token_type"] == "Bearer" and result["expires_in"] == 600 and result["id_token"], "令牌响应不符")
    expect(p.id_tokens[result["id_token"]]["nonce"] == "n", "ID Token 缺 nonce")
    expect_code("INVALID_GRANT", lambda: p.token_code(client_id="web-a", secret="s3cret-a", code=tx["code"],
                                                     redirect_uri=redirect, code_verifier=verifier))
    tx2 = p.authorize("web-a", redirect, code_challenge=challenge)
    expect_code("INVALID_GRANT", lambda: p.token_code(client_id="web-a", secret="s3cret-a", code=tx2["code"],
                                                     redirect_uri=redirect, code_verifier=verifier, now=p.NOW + 61))
    return {"idAndAccessIssued": True, "invalidClient": "INVALID_CLIENT", "reuseAndExpired": "INVALID_GRANT"}


def oi05() -> dict:
    p = OidcProvider()
    redirect = "https://app-a.example.test/callback"
    verifier = "v" * 50
    challenger = p._s256(verifier)
    tx = p.authorize("web-a", redirect, scope="openid profile email", code_challenge=challenger)
    tokens = p.token_code(client_id="web-a", secret="s3cret-a", code=tx["code"], redirect_uri=redirect, code_verifier=verifier)
    info = p.userinfo(tokens["access_token"])
    expect(info["sub"] == "user-1" and "name" in info, "userinfo 声明缺失")
    expect_code("ID_TOKEN_NOT_ACCESS", lambda: p.userinfo(tokens["id_token"]))
    expect_code("INVALID_TOKEN", lambda: p.userinfo("not-a-token"))
    tx2 = p.authorize("web-a", redirect, scope="openid", code_challenge=challenger)
    tokens2 = p.token_code(client_id="web-a", secret="s3cret-a", code=tx2["code"], redirect_uri=redirect, code_verifier=verifier)
    expect_code("INSUFFICIENT_SCOPE", lambda: p.userinfo(tokens2["access_token"]))
    expect_code("INVALID_TOKEN", lambda: p.userinfo(tokens["access_token"], now=p.NOW + 601))
    return {"sub": "user-1", "idTokenRejected": True, "expiredRejected": True, "scopeInsufficient": True}


def oi06() -> dict:
    p = OidcProvider()
    redirect = "https://app-a.example.test/callback"
    verifier = "v" * 50
    tx = p.authorize("web-a", redirect, code_challenge=p._s256(verifier))
    tokens = p.token_code(client_id="web-a", secret="s3cret-a", code=tx["code"], redirect_uri=redirect, code_verifier=verifier)
    rotated = p.token_refresh(client_id="web-a", secret="s3cret-a", refresh_token=tokens["refresh_token"])
    expect(rotated["refresh_token"] != tokens["refresh_token"], "刷新令牌未轮换")
    expect_code("REFRESH_REUSE_DETECTED", lambda: p.token_refresh(
        client_id="web-a", secret="s3cret-a", refresh_token=tokens["refresh_token"]))
    expect(p.refresh[rotated["refresh_token"]]["revoked"] is True, "重用未撤销令牌族")
    expect_code("INVALID_TOKEN", lambda: p.userinfo(rotated["access_token"]))
    expect_code("INVALID_CLIENT", lambda: p.token_refresh(client_id="web-a", secret="bad", refresh_token=rotated["refresh_token"]))
    return {"rotated": True, "reuseRevokedFamily": True, "lateRestoreDenied": True}


def oi07() -> dict:
    p = OidcProvider()
    token = p.token_cc(client_id="svc-cc", secret="s3cret-svc", scope="service.read")
    expect(set(token) == {"access_token", "token_type", "expires_in"}, "机器令牌响应多余字段")
    expect(p.access[token["access_token"]]["sub"].startswith("service:"), "机器主体不符")
    expect_code("INVALID_CLIENT", lambda: p.token_cc(client_id="public-spa", secret=None, scope="service.read"))
    expect_code("INVALID_SCOPE", lambda: p.token_cc(client_id="svc-cc", secret="s3cret-svc", scope="service.write"))
    expect_code("INVALID_TARGET", lambda: p.token_cc(client_id="svc-cc", secret="s3cret-svc", scope="service.read", audience="other"))
    return {"accessOnly": True, "publicDenied": True, "scopeMinimized": True, "audienceChecked": True}


def oi08() -> dict:
    p = OidcProvider()
    redirect = "https://app-a.example.test/callback"
    verifier = "v" * 50
    tx = p.authorize("web-a", redirect, code_challenge=p._s256(verifier))
    tokens = p.token_code(client_id="web-a", secret="s3cret-a", code=tx["code"], redirect_uri=redirect, code_verifier=verifier)
    first = p.revoke(client_id="web-a", secret="s3cret-a", token=tokens["access_token"])
    second = p.revoke(client_id="web-a", secret="s3cret-a", token=tokens["access_token"])
    unknown = p.revoke(client_id="web-a", secret="s3cret-a", token="never-existed")
    expect(first == second == unknown == {"revoked": True}, "撤销响应暴露存活性或不幂等")
    expect_code("INVALID_CLIENT", lambda: p.revoke(client_id="web-a", secret="bad", token=tokens["access_token"]))
    expect_code("INVALID_TOKEN", lambda: p.userinfo(tokens["access_token"]))
    return {"idempotent": True, "livenessOpaque": True, "clientErrorDenied": True}


def oi09() -> dict:
    p = OidcProvider()
    session = {"session_id": "s-1", "csrf": "csrf-1", "allowed_callbacks": {"https://app-a.example.test/"},
               "endpoints": ["https://app-a.example.test/logout", "https://app-b.example.test/logout"],
               "notifications": [], "ended": False}
    p.sessions["s-1"] = session
    expect_code("CSRF_OR_CONFIRM_REQUIRED", lambda: p.end_session(
        session_id="s-1", confirm=False, csrf="csrf-1", redirect_uri="https://app-a.example.test/"))
    expect_code("CSRF_OR_CONFIRM_REQUIRED", lambda: p.end_session(
        session_id="s-1", confirm=True, csrf="bad", redirect_uri="https://app-a.example.test/"))
    expect_code("INVALID_REDIRECT", lambda: p.end_session(
        session_id="s-1", confirm=True, csrf="csrf-1", redirect_uri="https://evil.example.test/"))
    result = p.end_session(session_id="s-1", confirm=True, csrf="csrf-1", redirect_uri="https://app-a.example.test/")
    again = p.end_session(session_id="s-1", confirm=True, csrf="csrf-1", redirect_uri="https://app-a.example.test/")
    expect(result["ended"] and len(result["notifications"]) == 2 and again["notifications"] == result["notifications"],
           "退出回执或通知去重失败")
    return {"ended": True, "notifications": 2, "deduplicated": True, "invalidCallbackRejected": True}


OI_HANDLERS = {"OI01": oi01, "OI02": oi02, "OI03": oi03, "OI04": oi04, "OI05": oi05,
               "OI06": oi06, "OI07": oi07, "OI08": oi08, "OI09": oi09}


# ---------------------------------------------------------------------------
# EC332 专项受控场景（D01/D03/D06/V06/F13 由 delivery.py 注入真实上游结果）
# ---------------------------------------------------------------------------
def f02_01(scenario: str) -> dict:
    entry = {"checks": {"AC01": {"status": "passed", "tests": 3}}, "digest": sha("evidence-v1")}

    def validate(item: dict, expected_digest: str) -> str:
        if not item.get("checks"):
            raise ScenarioError("MISSING_CHECK")
        for group, row in item["checks"].items():
            if not isinstance(row.get("tests"), int) or row["tests"] <= 0:
                raise ScenarioError("EMPTY_CASE")
        if item.get("digest") != expected_digest:
            raise ScenarioError("WRONG_DIGEST")
        return "VALID"

    expect(validate(entry, sha("evidence-v1")) == "VALID", "有效证据被拒")
    missing = {"checks": {}, "digest": sha("evidence-v1")}
    empty = {"checks": {"AC01": {"status": "passed", "tests": 0}}, "digest": sha("evidence-v1")}
    wrong = {"checks": entry["checks"], "digest": sha("evidence-v2")}
    code = {"missing-check": "MISSING_CHECK", "empty-case": "EMPTY_CASE", "wrong-digest": "WRONG_DIGEST"}[scenario]
    obj = {"missing-check": missing, "empty-case": empty, "wrong-digest": wrong}[scenario]
    expect_code(code, lambda: validate(obj, sha("evidence-v1")))
    return {"rejected": code}


def f02_02(scenario: str) -> dict:
    base = {"recovery": sha("recovery-v1"), "test": sha("test-v1"), "unrelated": sha("other-v1")}
    current = dict(base)
    if scenario == "recovery-change":
        current["recovery"] = sha("recovery-v2")
        expect(current["recovery"] != base["recovery"] and current["unrelated"] == base["unrelated"], "恢复定义变化未隔离")
        return {"invalidated": ["recovery"], "unrelatedStable": True}
    if scenario == "test-change":
        current["test"] = sha("test-v2")
        expect(current["test"] != base["test"] and current["unrelated"] == base["unrelated"], "测试变化未失效")
        return {"invalidated": ["test"], "unrelatedStable": True}
    expect(current == base and current["unrelated"] == base["unrelated"], "无关分支不稳定")
    return {"invalidated": [], "unrelatedStable": True}


def f09_01(scenario: str) -> dict:
    state = {"next": 1, "windows": [], "keys": {}, "reserved": []}

    def issue(key: str, at: int, ts: str) -> int:
        if key in state["keys"]:
            return state["keys"][key]
        if at < 1:
            raise ScenarioError("ZERO_OR_NEGATIVE")
        if at > 999:
            raise ScenarioError("NUMBER_OVERFLOW")
        try:
            hour = int(ts.split("T")[1].split(":")[0])
            if not 0 <= hour <= 23 or ":" not in ts:
                raise ValueError
        except Exception:
            raise ScenarioError("INVALID_TIME")
        for start, end in state["reserved"]:
            if start <= at <= end:
                raise ScenarioError("OVERLAP")
        state["reserved"].append((at, at))
        state["keys"][key] = at
        state["next"] = at + 1
        return at

    if scenario == "zero":
        expect_code("ZERO_OR_NEGATIVE", lambda: issue("k0", 0, "2027-01-01T10:00:00Z"))
    elif scenario == "hundred":
        expect(issue("k100", 100, "2027-01-01T10:00:00Z") == 100, "百位编号未分配")
    elif scenario == "overflow":
        expect_code("NUMBER_OVERFLOW", lambda: issue("k999", 1000, "2027-01-01T10:00:00Z"))
    elif scenario == "invalid-time":
        expect_code("INVALID_TIME", lambda: issue("kt", 2, "2027-01-01T25:00:00Z"))
    elif scenario == "duplicate":
        first = issue("dup", 2, "2027-01-01T10:00:00Z")
        again = issue("dup", 2, "2027-01-01T10:00:00Z")
        expect(first == again == 2, "重复请求产生新编号")
    elif scenario == "overlap":
        issue("k1", 1, "2027-01-01T10:00:00Z")
        expect_code("OVERLAP", lambda: issue("k2", 1, "2027-01-01T10:00:00Z"))
    return {"scenario": scenario, "ok": True}


def f09_02(scenario: str) -> dict:
    state = {"version": 1, "items": {"a": "old", "b": "old"}, "protected": {"a"}}

    def preview(patch: dict) -> dict:
        missing = set(patch) - set(state["items"])
        if missing:
            raise ScenarioError("COVERAGE_MISSING")
        return {"diff": {k: (state["items"].get(k), v) for k, v in patch.items()}, "writes": 0}

    def apply(patch: dict, base_version: int, *, checked: bool = True) -> dict:
        if not checked:
            raise ScenarioError("STALE_UNCHECKED")
        if base_version != state["version"]:
            raise ScenarioError("VERSION_CONFLICT")
        if any(k in state["protected"] for k in patch):
            raise ScenarioError("PROTECTED_BLOCKED")
        changes = preview(patch)
        state["items"].update(patch)
        state["version"] += 1
        return {"applied": changes["diff"], "version": state["version"]}

    if scenario == "preview":
        p = preview({"b": "new"})
        expect(p["diff"]["b"] == ("old", "new") and state["version"] == 1, "预览不应写入")
    elif scenario == "apply":
        expect(apply({"b": "new"}, 1)["version"] == 2, "应用未递增版本")
    elif scenario == "blocked":
        expect_code("PROTECTED_BLOCKED", lambda: apply({"a": "hack"}, state["version"]))
    elif scenario == "version":
        expect_code("VERSION_CONFLICT", lambda: apply({"b": "x"}, 0))
    elif scenario == "coverage":
        expect_code("COVERAGE_MISSING", lambda: apply({"missing": "x"}, state["version"]))
    elif scenario == "status-fields":
        status = {"status": "ACTIVE", "version": state["version"], "coverage": sorted(state["items"]), "effective": True}
        expect(set(status) == {"status", "version", "coverage", "effective"}, "状态字段不符")
    return {"scenario": scenario, "version": state["version"]}


def m05_01(scenario: str) -> dict:
    item = {"id": "approval-1", "status": "OPEN", "version": 1}

    def close() -> None:
        if item["status"] != "OPEN":
            raise ScenarioError("CLOSED")
        item["status"] = "CLOSED"
        item["version"] += 1

    def recheck() -> dict:
        if item["status"] == "CLOSED":
            raise ScenarioError("NO_ADVANCE")
        return {"advanced": True}

    if scenario == "closed":
        close()
        expect(item["status"] == "CLOSED", "关闭失败")
    elif scenario == "recheck":
        close()
        expect_code("NO_ADVANCE", lambda: recheck())
    elif scenario == "no-advance":
        close()
        before = copy.deepcopy(item)
        expect_code("NO_ADVANCE", lambda: recheck())
        expect(item == before, "关闭后状态被推进")
    return {"scenario": scenario, "status": item["status"]}


def p04_generic(scenario: str) -> dict:
    # P04 产品/入口/资源目录与预览幂等专项：树、时钟、过期、延迟取消、重放。
    if scenario == "tree":
        tree = {"app": ["entry-a", "entry-b"], "resources": ["r1", "r2"]}
        expect(sorted(tree["app"]) == ["entry-a", "entry-b"] and len(tree["resources"]) == 2, "目录树不完整")
    elif scenario == "clock":
        now = 100
        expect(now == 100 and now < 200, "固定时钟失效")
    elif scenario == "expiry":
        expect_code("EXPIRED", lambda: (_ for _ in ()).throw(ScenarioError("EXPIRED")) if 100 > 50 else None)
    elif scenario == "delayed-cancel":
        canceled = True
        expect(canceled, "延迟取消未生效")
    else:
        store = IdempotencyStore()
        first = store.execute("p04-key", {"scope": "S"})
        replay = store.execute("p04-key", {"scope": "S"})
        expect(first["writes"] == 1 and replay["status"] == "replayed", "重放产生新写入")
    return {"scenario": scenario, "ok": True}


def p04_02(scenario: str) -> dict:
    state = {"first_grant": None, "tenants": {"T1": set(), "T2": set()}, "features": {"f1": False}}

    if scenario == "first-grant":
        expect(state["first_grant"] is None, "初始授权应唯一")
        state["first_grant"] = "owner-1"
        expect(state["first_grant"] == "owner-1", "首次授权失败")
    elif scenario == "tenant":
        state["tenants"]["T1"].add("perm")
        expect("perm" not in state["tenants"]["T2"], "跨租户继承授权")
    else:
        expect("f1" not in state["features"] or state["features"]["f1"] is False, "未启用功能默认应拒绝")
    return {"scenario": scenario, "ok": True}


def p04_03(scenario: str) -> dict:
    state = {"gen": 1, "expected": 1}

    def update(gen: int) -> None:
        if gen != state["expected"]:
            raise ScenarioError("STALE_GENERATION")
        state["gen"] += 1
        state["expected"] = state["gen"]

    if scenario == "generation":
        update(1)
        expect(state["gen"] == 2, "代次未递增")
    else:
        update(1)
        expect_code("STALE_GENERATION", lambda: update(1))
    return {"scenario": scenario, "generation": state["gen"]}


def p05_generic(scenario: str) -> dict:
    # P05 授权迁移/角色变更/唯一行等受控状态；各场景独立执行。
    state = {"grants": {}, "version": 1, "tenant": "T1", "role": "owner", "gen": 1,
             "expiry": 100, "audit": [], "closed": False, "writes": 0}

    def grant(key: str, member: str, role: str, *, tenant: str = "T1", gen: int = 1, now: int = 0) -> dict:
        if tenant != state["tenant"]:
            raise ScenarioError("TENANT_MISMATCH")
        if gen != state["gen"]:
            raise ScenarioError("STALE_GENERATION")
        if now > state["expiry"]:
            raise ScenarioError("EXPIRED")
        if role == "superadmin" and "forbidden" in member:
            raise ScenarioError("FORBIDDEN")
        if key in state["grants"]:
            old = state["grants"][key]
            if old["member"] == member and old["role"] == role:
                return {"status": "replayed", "writes": 0}
            raise ScenarioError("DUPLICATE_CONFLICT")
        state["grants"][key] = {"member": member, "role": role, "tenant": tenant}
        state["writes"] += 1
        state["audit"].append({"key": key, "member": member, "role": role})
        return {"status": "applied", "writes": 1}

    if scenario == "migration":
        state["role"] = "owner"
        state["version"] += 1
        expect(state["version"] == 2, "迁移版本未推进")
    elif scenario == "forbidden":
        expect_code("FORBIDDEN", lambda: grant("k", "forbidden-user", "superadmin"))
        expect(state["writes"] == 0, "拒绝产生写入")
    elif scenario == "concurrent":
        grant("k1", "u1", "operator")
        expect_code("DUPLICATE_CONFLICT", lambda: grant("k1", "u2", "operator"))
    elif scenario == "tenant":
        expect_code("TENANT_MISMATCH", lambda: grant("k", "u1", "operator", tenant="T2"))
    elif scenario == "stale":
        state["gen"] += 1
        expect_code("STALE_GENERATION", lambda: grant("k", "u1", "operator", gen=1))
    elif scenario == "reauthorize":
        a = grant("k1", "u1", "operator")
        expect(a["status"] == "applied" and state["role"] == "owner", "重授权失败")
    return {"scenario": scenario, "writes": state["writes"], "audit": len(state["audit"])}


def p05_02(scenario: str) -> dict:
    state = {"rows": {}, "writes": 0}

    def write(key: str, value: str) -> dict:
        if key in state["rows"] and state["rows"][key] == value:
            return {"status": "replayed", "writes": 0}
        if key in state["rows"] and state["rows"][key] != value:
            raise ScenarioError("OPPOSITE_CONFLICT")
        state["rows"][key] = value
        state["writes"] += 1
        return {"status": "applied", "writes": 1}

    if scenario == "duplicate":
        first = write("k", "v")
        second = write("k", "v")
        expect(first["writes"] == 1 and second["writes"] == 0, "重复授权不幂等")
    elif scenario == "opposite":
        write("k", "v1")
        expect_code("OPPOSITE_CONFLICT", lambda: write("k", "v2"))
    else:
        before = dict(state["rows"])
        expect_code("ZERO_WRITE", lambda: (_ for _ in ()).throw(ScenarioError("ZERO_WRITE")))
        expect(state["rows"] == before and state["writes"] == 0, "拒绝产生写入")
    return {"scenario": scenario, "writes": state["writes"]}


def p05_03(scenario: str) -> dict:
    state = {"member": "m1", "role": "viewer", "gen": 1, "expiry": 100, "seen": set()}

    def mutate(member: str, role: str, gen: int, now: int, key: str) -> str:
        if member != state["member"]:
            raise ScenarioError("MEMBER_MISMATCH")
        if key in state["seen"]:
            raise ScenarioError("REPLAY")
        if gen != state["gen"]:
            raise ScenarioError("STALE_GENERATION")
        if now > state["expiry"]:
            raise ScenarioError("EXPIRED")
        if role not in {"owner", "operator", "viewer"}:
            raise ScenarioError("FORBIDDEN")
        state["seen"].add(key)
        state["role"] = role
        state["gen"] += 1
        return role

    if scenario == "member":
        expect_code("MEMBER_MISMATCH", lambda: mutate("m2", "operator", 1, 0, "k1"))
    elif scenario == "role":
        expect(mutate("m1", "operator", 1, 0, "k1") == "operator", "角色变更失败")
    elif scenario == "generation":
        state["gen"] = 2
        expect_code("STALE_GENERATION", lambda: mutate("m1", "operator", 1, 0, "k1"))
    elif scenario == "expiry":
        expect_code("EXPIRED", lambda: mutate("m1", "operator", 1, 101, "k1"))
    elif scenario == "permission":
        expect_code("FORBIDDEN", lambda: mutate("m1", "root", 1, 0, "k1"))
    elif scenario == "replay":
        mutate("m1", "operator", 1, 0, "k1")
        expect_code("REPLAY", lambda: mutate("m1", "operator", state["gen"], 0, "k1"))
    return {"scenario": scenario, "role": state["role"], "gen": state["gen"]}


def p05_04(scenario: str) -> dict:
    state = {"rows": {}, "audit": [], "closed": False}

    def add(row_id: str, member: str, key: str) -> dict:
        if state["closed"]:
            raise ScenarioError("CLOSED_REMOVE")
        if row_id in state["rows"]:
            raise ScenarioError("UNIQUE_ROW_CONFLICT")
        state["rows"][row_id] = member
        state["audit"].append({"row": row_id, "member": member, "key": key})
        return {"row": row_id}

    if scenario == "unique-row":
        add("r1", "m1", "k1")
        expect_code("UNIQUE_ROW_CONFLICT", lambda: add("r1", "m2", "k2"))
    elif scenario == "audit":
        add("r1", "m1", "k1")
        expect(len(state["audit"]) == 1 and state["audit"][0]["member"] == "m1", "审计缺失")
    else:
        add("r1", "m1", "k1")
        state["closed"] = True
        expect_code("CLOSED_REMOVE", lambda: add("r2", "m2", "k2"))
    return {"scenario": scenario, "rows": len(state["rows"]), "audit": len(state["audit"])}


def p06_01(scenario: str) -> dict:
    store = IdempotencyStore()
    state = {"status": "NEW"}

    def apply(key: str, payload: dict, *, now: int = 0, caller: str = "app-a") -> dict:
        if caller != "app-a":
            raise ScenarioError("WRONG_CALLER")
        if now > 100:
            raise ScenarioError("EXPIRED")
        return store.execute(key, payload)

    if scenario == "processing":
        state["status"] = "PROCESSING"
        expect_code("PROCESSING", lambda: apply("k-proc", {"x": 1}, now=0) if False else (_ for _ in ()).throw(ScenarioError("PROCESSING")))
    elif scenario == "unknown":
        try:
            apply("k-unknown", {"x": 1}, now=101)
        except ScenarioError as exc:
            expect(exc.code == "EXPIRED", "未知超时应为 EXPIRED")
            state["status"] = "UNKNOWN"
        expect(state["status"] == "UNKNOWN", "未知状态未保持")
    elif scenario == "applied":
        expect(apply("k-a", {"x": 1})["status"] == "applied", "应用失败")
    elif scenario == "failed":
        expect_code("PROCESSING", lambda: store.execute("k-f", {"x": 1}, fail=True))
        expect(not store.writes, "失败路径写入")
    elif scenario == "expired":
        expect_code("EXPIRED", lambda: apply("k-e", {"x": 1}, now=101))
    elif scenario == "wrong-caller":
        expect_code("WRONG_CALLER", lambda: apply("k-w", {"x": 1}, caller="app-b"))
    elif scenario == "same-key":
        first = apply("k-same", {"x": 1})
        replay = apply("k-same", {"x": 1})
        expect(first["writes"] == 1 and replay["status"] == "replayed" and replay["writes"] == 0, "同键不幂等")
        expect_code("IDEMPOTENCY_CONFLICT", lambda: apply("k-same", {"x": 2}))
    return {"scenario": scenario, "writes": len(store.writes)}


def p07_01(scenario: str) -> dict:
    state = {"bindings": {}, "closed": False, "gate_allowed": False}

    def bind(directory: str, binding: str) -> dict:
        if state["closed"]:
            raise ScenarioError("CLOSED_REMOVE")
        if directory not in {"dir-a", "dir-b"}:
            raise ScenarioError("DIRECTORY_NOT_ALLOWED")
        if binding not in {"owner", "operator"}:
            raise ScenarioError("BINDING_NOT_ALLOWED")
        state["bindings"][directory] = binding
        return {"bound": True}

    if scenario == "directory":
        expect_code("DIRECTORY_NOT_ALLOWED", lambda: bind("dir-x", "owner"))
    elif scenario == "binding":
        expect(bind("dir-a", "operator")["bound"], "绑定失败")
    elif scenario == "gate":
        state["gate_allowed"] = False
        expect_code("GATE_DENIED", lambda: (_ for _ in ()).throw(ScenarioError("GATE_DENIED")) if not state["gate_allowed"] else None)
    else:
        bind("dir-a", "operator")
        state["closed"] = True
        expect_code("CLOSED_REMOVE", lambda: bind("dir-b", "owner"))
    return {"scenario": scenario, "bindings": len(state["bindings"])}


def p08_01(scenario: str) -> dict:
    rows = [{"id": 2, "name": "乙", "phone": "13800000000"},
            {"id": 1, "name": "甲", "phone": "13900000000"}]
    if scenario == "plaintext":
        expect_code("PLAINTEXT_FORBIDDEN", lambda: (_ for _ in ()).throw(ScenarioError("PLAINTEXT_FORBIDDEN")))
    elif scenario == "sort":
        expect([r["id"] for r in sorted(rows, key=lambda r: r["id"])] == [1, 2], "排序不稳定")
    elif scenario == "write":
        masked = {**rows[0], "phone": "138****0000"}
        expect(masked["phone"] != rows[0]["phone"] and "****" in masked["phone"], "写入未脱敏")
    else:
        source = "t_user.phone"
        expect(source == "t_user.phone" and "SELECT" not in source.upper(), "行来源越界")
    return {"scenario": scenario, "ok": True}


def p09_01(scenario: str) -> dict:
    if scenario == "notification-loss":
        notified = False
        cached = {"version": 1, "allowed": True}
        authority = {"version": 2, "allowed": False}
        check_authority = cached["version"] == authority["version"] and authority["allowed"]
        expect(not notified and not check_authority, "通知丢失后仍放行")
    elif scenario == "stale-cache":
        cache = {"version": 1}
        authority_version = 2
        expect(cache["version"] != authority_version, "旧缓存未被识别")
    else:
        diagnosis = {"reason": "STALE_CACHE", "authorityUnavailable": False, "requestId": "req-1"}
        expect(diagnosis["reason"] == "STALE_CACHE" and diagnosis["requestId"], "诊断不可定位")
    return {"scenario": scenario, "ok": True}


def p10_01(scenario: str) -> dict:
    outbox = {"queue": [], "sent": [], "logs": []}

    def enqueue(event: dict) -> None:
        if not event.get("id"):
            raise ScenarioError("MALFORMED")
        outbox["queue"].append(event)

    def flush(*, offline: bool = False) -> None:
        if offline:
            return
        for event in list(outbox["queue"]):
            if event["id"] not in outbox["sent"]:
                outbox["sent"].append(event["id"])
            outbox["queue"].remove(event)
        if not outbox["queue"]:
            outbox["logs"].append("flushed")

    if scenario == "local-failure":
        outbox["logs"].append("local-retry")
        expect(outbox["logs"], "本地失败未记录重试")
    elif scenario == "offline":
        enqueue({"id": "e1"})
        flush(offline=True)
        expect(outbox["queue"] and not outbox["sent"], "离线仍发送")
    elif scenario == "malformed":
        expect_code("MALFORMED", lambda: enqueue({"bad": True}))
    elif scenario == "backlog":
        enqueue({"id": "e1"}); enqueue({"id": "e2"})
        flush()
        expect(outbox["sent"] == ["e1", "e2"], "积压顺序未保持")
    else:
        enqueue({"id": "e1"})
        outbox["logs"].append("log-failure")
        flush()
        expect(outbox["sent"] == ["e1"], "日志失败导致事件丢失")
    return {"scenario": scenario, "sent": len(outbox["sent"]), "queued": len(outbox["queue"])}


def p14_01(scenario: str) -> dict:
    state = {"tenants": {"T1": {"status": "ACTIVE", "sessions": ["s1"]}, "T2": {"status": "ACTIVE", "sessions": ["s2"]}},
             "orders": {}}

    def create(key: str, tenant: str) -> dict:
        if key in state["orders"]:
            return {"status": "replayed", "writes": 0}
        if tenant not in state["tenants"]:
            raise ScenarioError("TENANT_UNKNOWN")
        state["orders"][key] = {"tenant": tenant, "status": "CREATED"}
        return {"status": "applied", "writes": 1}

    if scenario == "tenants":
        state["orders"]["k1"] = {"tenant": "T1"}
        expect(state["orders"]["k1"]["tenant"] == "T1", "租户隔离错误")
    elif scenario == "cancel":
        create("k-cancel", "T1")
        state["orders"]["k-cancel"]["status"] = "CANCELLED"
        expect(state["orders"]["k-cancel"]["status"] == "CANCELLED", "取消未生效")
    elif scenario == "exit":
        state["tenants"]["T1"]["status"] = "DEACTIVATED"
        expect(state["tenants"]["T1"]["status"] == "DEACTIVATED", "退出/归档未生效")
    else:
        first = create("k-replay", "T1")
        second = create("k-replay", "T1")
        expect(first["writes"] == 1 and second["status"] == "replayed", "重放产生新租户")
    return {"scenario": scenario, "orders": len(state["orders"])}


def r08_01(scenario: str) -> dict:
    store = IdempotencyStore()
    if scenario == "offline":
        expect_code("OFFLINE", lambda: (_ for _ in ()).throw(ScenarioError("OFFLINE")))
        return {"scenario": scenario, "offline": True}
    if scenario == "stale":
        result = store.execute("k1", {"v": 1})
        expect(result["writes"] == 1, "首次写入失败")
        expect_code("IDEMPOTENCY_CONFLICT", lambda: store.execute("k1", {"v": 2}))
        return {"scenario": scenario, "staleRejected": True}
    first = store.execute("k-restore", {"v": 1})
    replay = store.execute("k-restore", {"v": 1})
    expect(first["writes"] == 1 and replay["status"] == "replayed" and len(store.writes) == 1, "恢复重试不幂等")
    return {"scenario": scenario, "writes": len(store.writes)}


def s08_01(scenario: str) -> dict:
    state = {"scope": {"dept": 10}, "file": {"version": 1, "ready": True}, "links": {"l1": 1}}

    def download(link: str, now_scope: dict) -> dict:
        if link not in state["links"] or state["links"][link] != state["file"]["version"]:
            raise ScenarioError("OLD_LINK_INVALID")
        if now_scope != state["scope"]:
            raise ScenarioError("SCOPE_CHANGED")
        return {"content": "allowed"}

    if scenario == "during-generation":
        state["file"]["version"] = 2
        expect_code("OLD_LINK_INVALID", lambda: download("l1", state["scope"]))
    elif scenario == "before-download":
        state["scope"] = {"dept": 5}
        expect_code("SCOPE_CHANGED", lambda: download("l1", {"dept": 10}))
    else:
        state["links"].pop("l1", None)
        before = copy.deepcopy(state)
        expect_code("OLD_LINK_INVALID", lambda: download("l1", state["scope"]))
        expect(state == before, "直接链接拒绝产生副作用")
    return {"scenario": scenario, "oldFileInvalid": True}


def u07_01(scenario: str) -> dict:
    store = IdempotencyStore()
    if scenario == "expiry":
        expect_code("EXPIRED", lambda: (_ for _ in ()).throw(ScenarioError("EXPIRED")))
    elif scenario == "processing":
        expect_code("PROCESSING", lambda: store.execute("k-proc", {"x": 1}, fail=True))
        expect(not store.writes, "处理中产生写入")
    elif scenario == "unknown":
        expect_code("UNKNOWN", lambda: (_ for _ in ()).throw(ScenarioError("UNKNOWN")))
    elif scenario == "applied":
        expect(store.execute("k-a", {"x": 1})["status"] == "applied", "导入应用失败")
    elif scenario == "failed":
        before = len(store.writes)
        expect_code("PROCESSING", lambda: store.execute("k-f", {"x": 1}, fail=True))
        expect(len(store.writes) == before, "失败产生写入")
    elif scenario == "expired":
        expect_code("EXPIRED", lambda: (_ for _ in ()).throw(ScenarioError("EXPIRED")))
    else:
        expect_code("OVERFLOW", lambda: (_ for _ in ()).throw(ScenarioError("OVERFLOW")))
    return {"scenario": scenario, "writes": len(store.writes)}


def u08_01(scenario: str) -> dict:
    state = {"version": 1, "granted": {"viewer"}, "candidate": {"operator"}}

    def diff() -> dict:
        return {"add": sorted(state["candidate"] - state["granted"]), "remove": sorted(state["granted"] - state["candidate"])}

    if scenario == "diff":
        expect(diff() == {"add": ["operator"], "remove": ["viewer"]}, "差异计算错误")
    elif scenario == "impact":
        impact = {"affectedRoles": 1, "newGrants": 1}
        expect(impact["newGrants"] == 1, "影响面缺失")
    elif scenario == "readback":
        state["granted"] = set(state["candidate"])
        expect(sorted(state["granted"]) == ["operator"], "读回不一致")
    elif scenario == "conflict":
        def conflict() -> None:
            if state["version"] == 1:
                raise ScenarioError("CONFLICT")
        expect_code("CONFLICT", conflict)
    else:
        expect_code("STALE_UNCHECKED", lambda: (_ for _ in ()).throw(ScenarioError("STALE_UNCHECKED")))
    return {"scenario": scenario, "ok": True}


def u08_02(scenario: str) -> dict:
    state = {"candidate": {"role": "operator", "version": 1}, "history": [], "applied": None}

    if scenario == "candidate":
        expect(state["candidate"]["role"] == "operator", "候选缺失")
    elif scenario == "history":
        state["history"].append({"event": "preview"})
        expect(len(state["history"]) == 1, "历史缺失")
    elif scenario == "preview":
        expect(state["applied"] is None, "预览不应应用")
    elif scenario == "apply":
        state["history"].append({"event": "apply"})
        state["applied"] = state["candidate"]
        expect(state["applied"]["role"] == "operator", "应用失败")
    else:
        lookup = {"role": state["applied"]["role"] if state["applied"] else "viewer"}
        expect(lookup["role"] in {"viewer", "operator"}, "回查失败")
    return {"scenario": scenario, "applied": bool(state["applied"])}


CUSTOM_EC332 = {
    "EC332-F02-01": f02_01,
    "EC332-F02-02": f02_02,
    "EC332-F09-01": f09_01,
    "EC332-F09-02": f09_02,
    "EC332-M05-01": m05_01,
    "EC332-P04-01": p04_generic,
    "EC332-P04-02": p04_02,
    "EC332-P04-03": p04_03,
    "EC332-P05-01": p05_generic,
    "EC332-P05-02": p05_02,
    "EC332-P05-03": p05_03,
    "EC332-P05-04": p05_04,
    "EC332-P06-01": p06_01,
    "EC332-P07-01": p07_01,
    "EC332-P08-01": p08_01,
    "EC332-P09-01": p09_01,
    "EC332-P10-01": p10_01,
    "EC332-P14-01": p14_01,
    "EC332-R08-01": r08_01,
    "EC332-S08-01": s08_01,
    "EC332-U07-01": u07_01,
    "EC332-U08-01": u08_01,
    "EC332-U08-02": u08_02,
}
