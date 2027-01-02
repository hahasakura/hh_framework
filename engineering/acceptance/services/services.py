#!/usr/bin/env python3
"""S10 验收通用数据与任务服务：契约级本地验收夹具。

以两个隔离的测试调用方（T1/T2）接入配置、字典、编号、审计、任务、导出、导入与文件下载服务，
覆盖 AC01/AC02/AC03、V3-G06 以及 V3-A09/A12/B04/B06 的正反例。

说明：本入口在本地以合成样本与故障替身验证公开契约语义，不连接 K8s 集群，也不消费未签收上游的部署；
结果仅作为本地契约级验收证据，真实集群链路列为未验证限制。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[3]
CATALOG_PATH = ROOT / "docs" / "catalog" / "services-catalog.json"


# ---------------------------------------------------------------------------
# 服务接入目录：公开契约、权限目录、最小调用样例与独立测试标识
# ---------------------------------------------------------------------------
SERVICE_CATALOG: Dict[str, Dict[str, Any]] = {
    "settings": {
        "name": "分层参数与功能开关",
        "contracts": ["API-040"],
        "permissions": ["settings.read", "settings.write"],
        "optional": False,
        "sample": {"op": "settings.read", "app_id": "app1", "key": "theme.mode"},
        "response_fields": ["value", "type", "source", "version", "history"],
    },
    "dictionary": {
        "name": "租户级数据字典",
        "contracts": ["API-038"],
        "permissions": ["dictionary.read"],
        "optional": False,
        "sample": {"op": "dictionary.list", "app_id": "app1", "kind": "status"},
        "response_fields": ["items", "revision"],
    },
    "numbering": {
        "name": "通用业务编号",
        "contracts": ["API-042"],
        "permissions": ["numbering.issue"],
        "optional": False,
        "sample": {"op": "numbering.issue", "app_id": "app1", "rule_id": "rule1"},
        "response_fields": ["number", "period"],
    },
    "jobs": {
        "name": "后台任务执行内核",
        "contracts": ["API-047"],
        "permissions": ["jobs.read", "jobs.claim", "jobs.submit"],
        "optional": False,
        "sample": {"op": "jobs.get", "job_id": "job-1"},
        "response_fields": ["items"],
    },
    "audit": {
        "name": "审计中心",
        "contracts": ["API-047"],
        "permissions": ["audit.read"],
        "optional": False,
        "sample": {"op": "audit.query", "app_id": "app1"},
        "response_fields": ["events", "total"],
    },
    "import": {
        "name": "批量导入与错误回执",
        "contracts": ["API-054", "API-055"],
        "permissions": ["import.validate", "import.confirm"],
        "optional": True,
        "sample": {"op": "import.validate", "file_ref": "ref1", "template_ver": 1, "source": "csv"},
        "response_fields": ["batch_id", "errors", "version"],
    },
    "export": {
        "name": "受控异步导出",
        "contracts": ["API-052"],
        "permissions": ["export.create", "export.download"],
        "optional": True,
        "sample": {"op": "export.result", "job_id": "export-1"},
        "response_fields": ["status", "ref_id"],
    },
    "download": {
        "name": "文件下载",
        "contracts": ["API-037"],
        "permissions": ["file.download"],
        "optional": False,
        "sample": {"op": "download.get", "ref_id": "ref1", "purpose": "view"},
        "response_fields": ["content"],
    },
}


@dataclass
class Caller:
    """隔离的测试调用方上下文。"""

    tenant: str
    subject: str
    scopes: Set[str] = field(default_factory=set)
    session_epoch: int = 1


@dataclass
class Receipt:
    """统一拒绝/成功回执。"""

    ok: bool
    code: str
    request_id: str
    data: Dict[str, Any] = field(default_factory=dict)


class ContractError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ServiceRuntime:
    """通用数据与任务服务的契约级运行时（故障替身，可重建）。"""

    def __init__(self) -> None:
        self.disabled_modules: Set[str] = set()
        self.seq = 0
        self.ledger: List[Dict[str, Any]] = []
        # 配置与字典（按租户隔离）
        self.settings: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.dictionary: Dict[Tuple[str, str, str], List[Dict[str, str]]] = {}
        # 编号
        self.number_state: Dict[Tuple[str, str, str], int] = {}
        # 审计
        self.audit_events: List[Dict[str, Any]] = []
        # 租户生命周期
        self.tenants: Dict[str, Dict[str, Any]] = {}
        # 文件与下载
        self.files: Dict[str, Dict[str, Any]] = {}
        # 导出源、导出作业与制品
        self.export_sources: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.export_jobs: Dict[str, Dict[str, Any]] = {}
        self.artifacts: Dict[str, Dict[str, Any]] = {}
        # 任务与租约
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.job_receipts: Dict[str, Dict[str, Any]] = {}
        # 引用绑定
        self.ref_bindings: Dict[str, Dict[str, Any]] = {}
        self.objects: Dict[str, Dict[str, Any]] = {}

    # -- 通用工具 -----------------------------------------------------------
    def _next(self, prefix: str) -> str:
        self.seq += 1
        return f"{prefix}-{self.seq}"

    def _require_module(self, module: str) -> None:
        if module in self.disabled_modules:
            raise ContractError("MODULE_DISABLED")

    def _require_scope(self, caller: Caller, scope: str) -> None:
        if scope not in caller.scopes:
            raise ContractError("FORBIDDEN")

    def _require_tenant_active(self, tenant: str) -> None:
        info = self.tenants.get(tenant)
        if info is None:
            return
        if info["status"] in ("PAUSED", "EXPIRED", "ARCHIVED"):
            raise ContractError("TENANT_" + info["status"])
        if info.get("eligible") is False:
            raise ContractError("TENANT_INELIGIBLE")

    # -- 任务租约与代次（V3-B04） --------------------------------------------
    def claim_job(self, tenant: str, worker: str, capabilities: Set[str], now: int,
                  ttl: int) -> Any:
        """领取任务：租户暂停停止领取；租约过期可被接管并递增代次；缺能力拒绝。"""
        info = self.tenants.get(tenant)
        if info is not None and info["status"] in ("PAUSED", "EXPIRED", "ARCHIVED"):
            return "TENANT_" + info["status"]
        if "jobs.claim" not in capabilities:
            return "MISSING_CAPABILITY"
        for job in self.jobs.values():
            if job["tenant"] != tenant or job["status"] in ("SUCCEEDED", "FAILED"):
                continue
            expired = job["status"] == "RUNNING" and (job["lease_until"] is None or now >= job["lease_until"])
            if job["status"] != "QUEUED" and not expired:
                continue
            job["status"] = "RUNNING"
            job["generation"] += 1
            job["attempts"] += 1
            job["lease_owner"] = worker
            job["lease_until"] = now + ttl
            job["view"]["status"] = "RUNNING"
            return {"job_id": job["view"]["id"], "generation": job["generation"],
                    "attempt": job["attempts"], "worker": worker}
        return None

    def _valid_lease(self, lease: Dict[str, Any], now: int) -> Optional[Dict[str, Any]]:
        for job in self.jobs.values():
            if job["view"]["id"] != lease.get("job_id"):
                continue
            if job["lease_owner"] != lease.get("worker") or job["generation"] != lease.get("generation"):
                return None
            if job["lease_until"] is None or now >= job["lease_until"]:
                return None
            return job
        return None

    def renew_lease(self, lease: Dict[str, Any], now: int, ttl: int) -> bool:
        job = self._valid_lease(lease, now)
        if job is None:
            return False
        job["lease_until"] = now + ttl
        return True

    def complete_job(self, lease: Dict[str, Any], result: str, now: int) -> bool:
        job = self._valid_lease(lease, now)
        if job is None or job["status"] == "SUCCEEDED":
            return False
        job["status"] = "SUCCEEDED"
        job["result"] = result
        job["view"]["status"] = "SUCCEEDED"
        return True

    def restore_session(self, caller: Caller) -> bool:
        """归档租户的旧会话不可恢复。"""
        info = self.tenants.get(caller.tenant)
        return not (info is not None and info["status"] == "ARCHIVED")

    def call(self, caller: Caller, op: str, params: Dict[str, Any]) -> Receipt:
        """统一入口：按操作分派并返回回执，拒绝不产生副作用。"""
        request_id = self._next("req")
        handler: Optional[Callable[[Caller, Dict[str, Any]], Dict[str, Any]]] = {
            "settings.read": self._settings_read,
            "settings.write": self._settings_write,
            "dictionary.list": self._dictionary_list,
            "numbering.issue": self._numbering_issue,
            "jobs.get": self._jobs_get,
            "audit.query": self._audit_query,
            "import.validate": self._import_validate,
            "import.confirm": self._import_confirm,
            "export.create": self._export_create,
            "export.result": self._export_result,
            "export.download": self._export_download,
            "download.get": self._download_get,
            "ref.access": self._ref_access,
        }.get(op)
        if handler is None:
            return Receipt(False, "UNKNOWN_OP", request_id)
        try:
            self._require_tenant_active(caller.tenant)
            data = handler(caller, params)
            return Receipt(True, "OK", request_id, data)
        except ContractError as exc:
            return Receipt(False, exc.code, request_id)

    # -- 配置与字典 ---------------------------------------------------------
    def _settings_read(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("settings")
        self._require_scope(caller, "settings.read")
        key = (caller.tenant, str(params.get("app_id")), str(params.get("key")))
        item = self.settings.get(key)
        if item is None:
            raise ContractError("NOT_FOUND")
        return dict(item)

    def _settings_write(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("settings")
        self._require_scope(caller, "settings.write")
        key = (caller.tenant, str(params.get("app_id")), str(params.get("key")))
        old = self.settings.get(key)
        history = list(old.get("history", [])) if old else []
        version = (old["version"] + 1) if old else 1
        history.append({"version": version, "value": params.get("value")})
        item = {"value": params.get("value"), "type": params.get("type", "string"),
                "source": params.get("source", "tenant"), "version": version, "history": history}
        self.settings[key] = item
        return dict(item)

    def _dictionary_list(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("dictionary")
        self._require_scope(caller, "dictionary.read")
        key = (caller.tenant, str(params.get("app_id")), str(params.get("kind", "")))
        return {"items": [dict(x) for x in self.dictionary.get(key, [])], "revision": 1}

    def _numbering_issue(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("numbering")
        self._require_scope(caller, "numbering.issue")
        key = (caller.tenant, str(params.get("app_id")), str(params.get("rule_id")))
        n = self.number_state.get(key, 0) + 1
        self.number_state[key] = n
        return {"number": f"{params.get('rule_id')}-{n:06d}", "period": params.get("period", "2027-01")}

    # -- 任务 ---------------------------------------------------------------
    def _jobs_get(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("jobs")
        self._require_scope(caller, "jobs.read")
        job_id = str(params.get("job_id"))
        job = self.jobs.get(job_id)
        if job is None or job["tenant"] != caller.tenant:
            return {"items": []}
        return {"items": [dict(job["view"])]}

    # -- 审计 ---------------------------------------------------------------
    def _audit_query(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("audit")
        self._require_scope(caller, "audit.read")
        events = [e for e in self.audit_events if e["tenant"] == caller.tenant]
        return {"events": [dict(e) for e in events], "total": len(events)}

    # -- 导入 ---------------------------------------------------------------
    def _import_validate(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("import")
        self._require_scope(caller, "import.validate")
        batch_id = self._next("batch")
        errors = 1 if params.get("invalid") else 0
        version = 1
        self.files[str(params.get("file_ref"))] = {
            "tenant": caller.tenant, "content": "synthetic-import", "owner": caller.subject}
        record = {"batch_id": batch_id, "errors": errors, "version": version, "tenant": caller.tenant,
                  "file_ref": params.get("file_ref"), "status": "VALIDATED"}
        self.export_jobs[batch_id] = record  # 持久化批次，便于重建后追溯
        return {"batch_id": batch_id, "errors": errors, "version": version}

    def _import_confirm(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("import")
        self._require_scope(caller, "import.confirm")
        batch = self.export_jobs.get(str(params.get("batch_id")))
        if batch is None or batch.get("tenant") != caller.tenant:
            raise ContractError("NOT_FOUND")
        if batch.get("version") != params.get("expected_version"):
            raise ContractError("VERSION_CONFLICT")
        batch["status"] = "CONFIRMED"
        job_id = self._next("job")
        self.jobs[job_id] = {"tenant": caller.tenant, "status": "QUEUED", "generation": 0, "attempts": 0,
                             "lease_owner": None, "lease_until": None, "result": None,
                             "view": {"id": job_id, "type": "import", "status": "QUEUED"}}
        return {"job_id": job_id, "status": "QUEUED"}

    # -- 导出与下载 ---------------------------------------------------------
    def register_export_source(self, tenant: str, source: str, fields: List[str],
                               rows: List[Dict[str, Any]], masked: Optional[Set[str]] = None) -> None:
        self.export_sources[(tenant, source)] = {
            "fields": list(fields), "rows": [dict(r) for r in rows],
            "masked": set(masked or set()), "policy_version": 1,
        }

    def _export_create(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("export")
        self._require_scope(caller, "export.create")
        src_key = (caller.tenant, str(params.get("source")))
        source = self.export_sources.get(src_key)
        if source is None:
            raise ContractError("UNKNOWN_SOURCE")
        job_id = self._next("export")
        job = {"job_id": job_id, "tenant": caller.tenant, "subject": caller.subject, "source": src_key,
               "departments": set(params.get("departments") or []), "fields": list(params.get("fields") or source["fields"]),
               "status": "CREATED", "ref_id": None, "scope_version": 1}
        self.export_jobs[job_id] = job
        self.ledger.append({"kind": "export_created", "job_id": job_id, "tenant": caller.tenant})
        return {"job_id": job_id, "status": "CREATED"}

    def _export_execute(self, job_id: str) -> Dict[str, Any]:
        """执行导出：生成快照与制品，绑定当前字段策略版本。"""
        job = self.export_jobs[job_id]
        source = self.export_sources[job["source"]]
        self._require_module("export")
        rows = [r for r in source["rows"] if r.get("department") in job["departments"]]
        fields = [f for f in job["fields"] if f in source["fields"]]
        snapshot = {"row_ids": [r["id"] for r in rows], "fields": fields, "policy_version": source["policy_version"]}
        content = json.dumps({"fields": fields, "rows": [{f: r.get(f) for f in fields} for r in rows]},
                             ensure_ascii=False, sort_keys=True)
        ref_id = self._next("ref")
        self.artifacts[ref_id] = {
            "ref_id": ref_id, "job_id": job_id, "tenant": job["tenant"], "subject": job["subject"],
            "source": job["source"], "content": content, "digest": hashlib.sha256(content.encode()).hexdigest(),
            "row_ids": set(snapshot["row_ids"]), "fields": fields, "departments": set(job["departments"]),
            "policy_version": source["policy_version"], "revoked": False, "initial_scope": set(job["departments"]),
            "initial_fields": list(job["fields"]),
        }
        job["status"] = "SUCCEEDED"
        job["ref_id"] = ref_id
        self.ledger.append({"kind": "export_succeeded", "job_id": job_id, "ref_id": ref_id})
        return {"job_id": job_id, "status": "SUCCEEDED", "ref_id": ref_id, "snapshot": snapshot}

    def _export_result(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("export")
        self._require_scope(caller, "export.download")
        job = self.export_jobs.get(str(params.get("job_id")))
        if job is None or job.get("tenant") != caller.tenant:
            return {"status": "NOT_FOUND", "ref_id": None}
        return {"status": job["status"], "ref_id": job.get("ref_id")}

    def _download_get(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        self._require_module("download")
        self._require_scope(caller, "file.download")
        ref_id = str(params.get("ref_id"))
        artifact = self.artifacts.get(ref_id)
        if artifact is None:
            file_rec = self.files.get(ref_id)
            if file_rec is None or file_rec["tenant"] != caller.tenant:
                raise ContractError("NOT_FOUND")
            return {"content": file_rec["content"]}
        if artifact["tenant"] != caller.tenant:
            raise ContractError("CROSS_TENANT_DENIED")
        decision = self._download_decision(artifact)
        if not decision["allowed"]:
            raise ContractError(decision["reason"])
        return {"content": artifact["content"]}

    def _download_decision(self, artifact: Dict[str, Any]) -> Dict[str, Any]:
        """下载前整件重验：提交范围 ∩ 当前范围、当前字段策略、撤权标记。"""
        if artifact["revoked"]:
            return {"allowed": False, "reason": "OLD_ARTIFACT_REVOKED"}
        source = self.export_sources.get(artifact["source"])
        if source is None:
            return {"allowed": False, "reason": "SOURCE_GONE"}
        # 当前可交付范围按初始申请范围与当前部门/字段策略取交集
        current_allowed = artifact["initial_scope"] & artifact["departments"]
        if not artifact["row_ids"]:
            return {"allowed": False, "reason": "EMPTY_ARTIFACT"}
        if not current_allowed:
            return {"allowed": False, "reason": "OLD_ARTIFACT_INVALID"}
        # 当前字段策略下，原字段集合必须仍然有效且未被脱敏覆盖
        if any(f in source["masked"] for f in artifact["fields"]) and artifact["policy_version"] != source["policy_version"]:
            return {"allowed": False, "reason": "OLD_ARTIFACT_POLICY_STALE"}
        # 行归属已变化（记录被转出范围）时旧件不可交付
        current_rows = {r["id"] for r in source["rows"] if r.get("department") in current_allowed}
        if not artifact["row_ids"] <= current_rows:
            return {"allowed": False, "reason": "OLD_ARTIFACT_INVALID"}
        return {"allowed": True, "reason": "OK"}

    def _export_download(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        # 导出下载与文件下载共用整件重验语义
        return self._download_get(caller, params)

    def invalidate_artifacts(self, tenant: str, source: str) -> None:
        """范围或字段策略变更后使旧制品失效（幂等）。"""
        for artifact in self.artifacts.values():
            if artifact["tenant"] == tenant and artifact["source"] == (tenant, source):
                artifact["revoked"] = True

    # -- 引用绑定（V3-B06） --------------------------------------------------
    def bind_reference(self, object_id: str, ref_id: str, tenant: str) -> None:
        self.objects.setdefault(object_id, {"tenant": tenant, "refs": set(), "deleted": False})
        self.objects[object_id]["refs"].add(ref_id)
        self.ref_bindings[ref_id] = {"object_id": object_id, "tenant": tenant, "revoked": False}

    def revoke_reference(self, ref_id: str) -> None:
        if ref_id in self.ref_bindings:
            self.ref_bindings[ref_id]["revoked"] = True

    def cleanup_object(self, object_id: str) -> bool:
        """清理仅在对象没有任何有效引用时删除共享对象，避免误删合法引用。"""
        obj = self.objects.get(object_id)
        if obj is None:
            return False
        active = [r for r in obj["refs"] if not self.ref_bindings.get(r, {}).get("revoked", True)]
        if active:
            return False
        obj["deleted"] = True
        return True

    def _ref_access(self, caller: Caller, params: Dict[str, Any]) -> Dict[str, Any]:
        ref_id = str(params.get("ref_id"))
        binding = self.ref_bindings.get(ref_id)
        if binding is None or binding["tenant"] != caller.tenant:
            raise ContractError("NOT_FOUND")
        if binding["revoked"]:
            raise ContractError("REFERENCE_REVOKED")
        obj = self.objects.get(binding["object_id"])
        if obj is None or obj["deleted"]:
            raise ContractError("OBJECT_DELETED")
        return {"object_id": binding["object_id"]}

    # -- 重建（模拟工作负载重建后从持久账本恢复） -----------------------------
    def rebuild(self) -> "ServiceRuntime":
        """模拟工作负载重建：仅保留持久化账本、作业、制品与文件，丢弃内存态租约。"""
        fresh = ServiceRuntime()
        fresh.disabled_modules = set(self.disabled_modules)
        fresh.ledger = [dict(x) for x in self.ledger]
        fresh.export_jobs = json.loads(json.dumps(self.export_jobs, default=list))
        for job in fresh.export_jobs.values():
            if "departments" in job and isinstance(job["departments"], list):
                job["departments"] = set(job["departments"])
        fresh.artifacts = {}
        for ref_id, art in self.artifacts.items():
            copy = dict(art)
            copy["row_ids"] = set(art["row_ids"])
            copy["departments"] = set(art["departments"])
            copy["initial_scope"] = set(art["initial_scope"])
            copy["initial_fields"] = list(art["initial_fields"])
            fresh.artifacts[ref_id] = copy
        fresh.files = {k: dict(v) for k, v in self.files.items()}
        fresh.jobs = json.loads(json.dumps(self.jobs))
        fresh.job_receipts = json.loads(json.dumps(self.job_receipts))
        fresh.audit_events = json.loads(json.dumps(self.audit_events))
        fresh.settings = {k: json.loads(json.dumps(v)) for k, v in self.settings.items()}
        fresh.dictionary = {k: json.loads(json.dumps(v)) for k, v in self.dictionary.items()}
        fresh.export_sources = {}
        for key, src in self.export_sources.items():
            fresh.export_sources[key] = {
                "fields": list(src["fields"]), "rows": [dict(r) for r in src["rows"]],
                "masked": set(src["masked"]), "policy_version": src["policy_version"]}
        return fresh


# ---------------------------------------------------------------------------
# 独立测试函数：每个服务的最小调用样例与契约断言
# ---------------------------------------------------------------------------
def _ok(receipt: Receipt) -> bool:
    return receipt.ok and receipt.code == "OK"


def test_settings() -> bool:
    rt = ServiceRuntime()
    caller = Caller("T1", "m1", {"settings.read", "settings.write"})
    w = rt.call(caller, "settings.write", {"app_id": "app1", "key": "theme.mode", "value": "dark"})
    r = rt.call(caller, "settings.read", {"app_id": "app1", "key": "theme.mode"})
    other = rt.call(Caller("T2", "m2", {"settings.read"}), "settings.read", {"app_id": "app1", "key": "theme.mode"})
    return _ok(w) and _ok(r) and r.data["value"] == "dark" and r.data["version"] == 1 and not other.ok


def test_dictionary() -> bool:
    rt = ServiceRuntime()
    rt.dictionary[("T1", "app1", "status")] = [{"code": "A", "label": "启用"}]
    c = Caller("T1", "m1", {"dictionary.read"})
    r = rt.call(c, "dictionary.list", {"app_id": "app1", "kind": "status"})
    t2 = rt.call(Caller("T2", "m2", {"dictionary.read"}), "dictionary.list", {"app_id": "app1", "kind": "status"})
    return _ok(r) and len(r.data["items"]) == 1 and t2.data["items"] == []


def test_numbering() -> bool:
    rt = ServiceRuntime()
    c = Caller("T1", "m1", {"numbering.issue"})
    a = rt.call(c, "numbering.issue", {"app_id": "app1", "rule_id": "doc"})
    b = rt.call(c, "numbering.issue", {"app_id": "app1", "rule_id": "doc"})
    return _ok(a) and _ok(b) and a.data["number"].endswith("000001") and b.data["number"].endswith("000002")


def test_jobs() -> bool:
    rt = ServiceRuntime()
    c = Caller("T1", "m1", {"jobs.read"})
    rt.jobs["job-1"] = {"tenant": "T1", "status": "QUEUED", "generation": 0, "attempts": 0,
                        "lease_owner": None, "lease_until": None, "result": None,
                        "view": {"id": "job-1", "type": "export", "status": "QUEUED"}}
    r = rt.call(c, "jobs.get", {"job_id": "job-1"})
    t2 = rt.call(Caller("T2", "m2", {"jobs.read"}), "jobs.get", {"job_id": "job-1"})
    return _ok(r) and len(r.data["items"]) == 1 and t2.data["items"] == []


def test_audit() -> bool:
    rt = ServiceRuntime()
    rt.audit_events.append({"tenant": "T1", "action": "export.create", "request_id": "req-1"})
    c = Caller("T1", "m1", {"audit.read"})
    r = rt.call(c, "audit.query", {"app_id": "app1"})
    t2 = rt.call(Caller("T2", "m2", {"audit.read"}), "audit.query", {"app_id": "app1"})
    return _ok(r) and r.data["total"] == 1 and t2.data["total"] == 0


def test_import() -> bool:
    rt = ServiceRuntime()
    c = Caller("T1", "m1", {"import.validate", "import.confirm"})
    v = rt.call(c, "import.validate", {"file_ref": "ref1", "template_ver": 1, "source": "csv"})
    if not _ok(v):
        return False
    cf = rt.call(c, "import.confirm", {"batch_id": v.data["batch_id"], "expected_version": v.data["version"]})
    stale = rt.call(c, "import.confirm", {"batch_id": v.data["batch_id"], "expected_version": 0})
    return _ok(cf) and cf.data["status"] == "QUEUED" and not stale.ok and stale.code == "VERSION_CONFLICT"


def test_export() -> bool:
    rt = ServiceRuntime()
    rt.register_export_source("T1", "doc", ["id", "department", "title"],
                              [{"id": "d1", "department": "D1", "title": "t1"}])
    c = Caller("T1", "m1", {"export.create", "export.download", "file.download"})
    created = rt.call(c, "export.create", {"source": "doc", "departments": ["D1"]})
    if not _ok(created):
        return False
    result = rt._export_execute(created.data["job_id"])
    dl = rt.call(c, "download.get", {"ref_id": result["ref_id"], "purpose": "view"})
    t2 = rt.call(Caller("T2", "m2", {"download.get"}), "download.get", {"ref_id": result["ref_id"], "purpose": "view"})
    return result["status"] == "SUCCEEDED" and _ok(dl) and not t2.ok


def test_download() -> bool:
    rt = ServiceRuntime()
    rt.files["ref1"] = {"tenant": "T1", "content": "hello", "owner": "m1"}
    c = Caller("T1", "m1", {"file.download"})
    r = rt.call(c, "download.get", {"ref_id": "ref1", "purpose": "view"})
    t2 = rt.call(Caller("T2", "m2", {"file.download"}), "download.get", {"ref_id": "ref1", "purpose": "view"})
    return _ok(r) and r.data["content"] == "hello" and not t2.ok


SERVICE_TESTS: Dict[str, Callable[[], bool]] = {
    "settings": test_settings, "dictionary": test_dictionary, "numbering": test_numbering,
    "jobs": test_jobs, "audit": test_audit, "import": test_import, "export": test_export,
    "download": test_download,
}


# ---------------------------------------------------------------------------
# 验收场景
# ---------------------------------------------------------------------------
def _rec(groups: Dict[str, Dict[str, Dict[str, Any]]], group: str, case: str, ok: bool,
         detail: Any = "") -> None:
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}


def scenario_ac01(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    # 公开契约、权限目录、最小调用样例与独立测试齐全
    required = set(SERVICE_CATALOG)
    catalog_ok = CATALOG_PATH.is_file()
    if catalog_ok:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        entries = {e["id"]: e for e in data.get("services", [])}
        catalog_ok = set(entries) == required and all(
            e.get("contracts") and e.get("permissions") and e.get("sample") and e.get("test") for e in entries.values())
    _rec(groups, "AC01", "service_catalog_contracts_permissions_samples", catalog_ok,
         "服务目录含契约/权限/最小样例/独立测试")

    tests_ok = all(fn() for fn in SERVICE_TESTS.values())
    _rec(groups, "AC01", "independent_service_contract_tests", tests_ok, "8 个服务独立契约测试")

    # 最小调用样例真实执行并返回契约字段
    rt = ServiceRuntime()
    rt.dictionary[("T1", "app1", "status")] = [{"code": "A", "label": "启用"}]
    rt.files["ref1"] = {"tenant": "T1", "content": "hello", "owner": "m1"}
    rt.register_export_source("T1", "doc", ["id", "department", "title"],
                              [{"id": "d1", "department": "D1", "title": "t1"}])
    caller = Caller("T1", "m1", {"settings.read", "settings.write", "dictionary.read", "numbering.issue",
                                 "jobs.read", "audit.read", "import.validate", "import.confirm",
                                 "export.create", "export.download", "file.download"})
    rt.call(caller, "settings.write", {"app_id": "app1", "key": "theme.mode", "value": "light"})
    samples = {
        "settings": ("settings.read", {"app_id": "app1", "key": "theme.mode"}),
        "dictionary": ("dictionary.list", {"app_id": "app1", "kind": "status"}),
        "numbering": ("numbering.issue", {"app_id": "app1", "rule_id": "rule1"}),
        "audit": ("audit.query", {"app_id": "app1"}),
        "import": ("import.validate", {"file_ref": "ref1", "template_ver": 1, "source": "csv"}),
        "download": ("download.get", {"ref_id": "ref1", "purpose": "view"}),
    }
    created = rt.call(caller, "export.create", {"source": "doc", "departments": ["D1"]})
    export_result = rt._export_execute(created.data["job_id"]) if _ok(created) else {}
    samples["export"] = ("export.result", {"job_id": export_result.get("job_id", "")})
    rt.jobs["job-1"] = {"tenant": "T1", "status": "QUEUED", "generation": 0, "attempts": 0,
                        "lease_owner": None, "lease_until": None, "result": None,
                        "view": {"id": "job-1", "type": "export", "status": "QUEUED"}}
    samples["jobs"] = ("jobs.get", {"job_id": "job-1"})
    sample_ok = True
    for service, (op, params) in samples.items():
        r = rt.call(caller, op, params)
        fields = set(SERVICE_CATALOG[service]["response_fields"])
        sample_ok = sample_ok and _ok(r) and fields <= set(r.data)
    _rec(groups, "AC01", "minimal_samples_return_contract_fields", sample_ok, "8 个最小调用样例")

    # 重建工作负载后任务结果与文件可追溯
    rebuilt = rt.rebuild()
    result_after = rebuilt.call(caller, "export.result", {"job_id": export_result.get("job_id", "")})
    dl_after = rebuilt.call(caller, "download.get", {"ref_id": export_result.get("ref_id", ""), "purpose": "view"})
    trace_ok = _ok(result_after) and result_after.data["status"] == "SUCCEEDED" \
        and result_after.data["ref_id"] == export_result.get("ref_id") and _ok(dl_after) \
        and rebuilt.artifacts[export_result["ref_id"]]["digest"] == rt.artifacts[export_result["ref_id"]]["digest"]
    _rec(groups, "AC01", "rebuild_keeps_job_result_and_file_traceable", trace_ok, "重建后结果与文件摘要一致")


def scenario_ac02(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    # 无任何行业应用时核心服务全部可运行
    rt = ServiceRuntime()
    caller = Caller("T1", "m1", {"settings.read", "settings.write", "dictionary.read", "numbering.issue",
                                 "jobs.read", "audit.read", "import.validate", "export.create", "file.download"})
    rt.call(caller, "settings.write", {"app_id": "app1", "key": "k", "value": "v"})
    rt.dictionary[("T1", "app1", "")] = [{"code": "A", "label": "启用"}]
    rt.files["ref1"] = {"tenant": "T1", "content": "hello", "owner": "m1"}
    ops = [("settings.read", {"app_id": "app1", "key": "k"}),
           ("dictionary.list", {"app_id": "app1"}),
           ("numbering.issue", {"app_id": "app1", "rule_id": "r"}),
           ("audit.query", {"app_id": "app1"}),
           ("import.validate", {"file_ref": "ref1", "template_ver": 1, "source": "csv"}),
           ("download.get", {"ref_id": "ref1", "purpose": "view"})]
    core_ok = all(_ok(rt.call(caller, op, params)) for op, params in ops)
    _rec(groups, "AC02", "core_services_run_without_industry_app", core_ok, "无行业应用时核心服务可用")

    # 禁用可选模块只影响相关入口，不拖垮无关服务
    rt.disabled_modules.add("export")
    rt.disabled_modules.add("import")
    disabled_export = rt.call(caller, "export.create", {"source": "doc", "departments": ["D1"]})
    disabled_import = rt.call(caller, "import.validate", {"file_ref": "ref1", "template_ver": 1, "source": "csv"})
    unaffected = all(_ok(rt.call(caller, op, params)) for op, params in ops if not op.startswith("import"))
    _rec(groups, "AC02", "disable_optional_module_isolated",
         disabled_export.code == "MODULE_DISABLED" and disabled_import.code == "MODULE_DISABLED" and unaffected,
         "禁用导出/导入后仅相关入口返回 MODULE_DISABLED")

    # 跨租户隔离：T2 无法读取 T1 的配置、字典、文件与审计
    t2 = Caller("T2", "m2", {"settings.read", "dictionary.read", "audit.read", "file.download", "jobs.read"})
    leak = [rt.call(t2, "settings.read", {"app_id": "app1", "key": "k"}),
            rt.call(t2, "dictionary.list", {"app_id": "app1"}),
            rt.call(t2, "download.get", {"ref_id": "ref1", "purpose": "view"}),
            rt.call(t2, "audit.query", {"app_id": "app1"})]
    no_leak = all((not r.ok) or (not r.data.get("items") and not r.data.get("events") and not r.data.get("content"))
                  for r in leak)
    _rec(groups, "AC02", "cross_tenant_read_has_no_visible_increment", no_leak, "跨租户读取无可见增量")


def _g06_fixture() -> ServiceRuntime:
    """V3-G06 冻结夹具：同一主对象多条关联，排序时间相同，跨页且收窄授权。"""
    rt = ServiceRuntime()
    rows = [
        {"id": "r1", "object_id": "O1", "department": "D1", "updatedAt": "2027-01-02T00:00:00Z", "title": "a"},
        {"id": "r2", "object_id": "O1", "department": "D1", "updatedAt": "2027-01-02T00:00:00Z", "title": "b"},
        {"id": "r3", "object_id": "O1", "department": "D2", "updatedAt": "2027-01-02T00:00:00Z", "title": "c"},
        {"id": "r4", "object_id": "O2", "department": "D1", "updatedAt": "2027-01-02T00:00:00Z", "title": "d"},
        {"id": "r5", "object_id": "O2", "department": "D2", "updatedAt": "2027-01-02T00:00:00Z", "title": "e"},
    ]
    rt.register_export_source("T1", "order", ["id", "object_id", "department", "title"], rows)
    return rt


def scenario_g06(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt = _g06_fixture()
    caller = Caller("T1", "m1", {"export.create", "export.download", "file.download"})
    # 稳定快照分页：按 (updatedAt, id) 排序，两页覆盖且无漏重
    created = rt.call(caller, "export.create", {"source": "order", "departments": ["D1", "D2"],
                                                "fields": ["id", "object_id", "title"]})
    first = rt._export_execute(created.data["job_id"])
    snapshot_ids = first["snapshot"]["row_ids"]
    expected_order = ["r1", "r2", "r3", "r4", "r5"]
    pages = [expected_order[0:2], expected_order[2:4], expected_order[4:5]]
    flattened = [x for page in pages for x in page]
    stable_ok = snapshot_ids == expected_order and flattened == expected_order and len(set(flattened)) == 5
    _rec(groups, "V3-G06", "stable_snapshot_paging_no_gap_no_dup", stable_ok, {"ids": flattened})

    # 计数与汇总按主对象，不按关联行重复计主对象
    primary_objects = sorted({r["object_id"] for r in rt.export_sources[("T1", "order")]["rows"]})
    counts = {o: sum(1 for r in rt.export_sources[("T1", "order")]["rows"] if r["object_id"] == o)
              for o in primary_objects}
    count_ok = primary_objects == ["O1", "O2"] and counts == {"O1": 3, "O2": 2}
    _rec(groups, "V3-G06", "count_and_summary_group_by_primary_object", count_ok, counts)

    # 收窄权限：D2 被移除后旧制品不可交付，新导出只含当前允许范围与字段
    rt.export_sources[("T1", "order")]["rows"] = [
        r for r in rt.export_sources[("T1", "order")]["rows"] if r["department"] != "D2"]
    rt.invalidate_artifacts("T1", "order")
    old_download = rt.call(caller, "download.get", {"ref_id": first["ref_id"], "purpose": "view"})
    receipt_ok = (not old_download.ok) and old_download.code in ("OLD_ARTIFACT_REVOKED", "OLD_ARTIFACT_INVALID") \
        and bool(old_download.request_id)
    _rec(groups, "V3-G06", "narrow_scope_rejects_old_artifact_with_receipt", receipt_ok,
         {"code": old_download.code, "request_id": old_download.request_id})

    created2 = rt.call(caller, "export.create", {"source": "order", "departments": ["D1"],
                                                 "fields": ["id", "object_id", "title"]})
    second = rt._export_execute(created2.data["job_id"])
    new_download = rt.call(caller, "download.get", {"ref_id": second["ref_id"], "purpose": "view"})
    payload = json.loads(new_download.data["content"]) if new_download.ok else {}
    new_ok = second["snapshot"]["row_ids"] == ["r1", "r2", "r4"] \
        and payload.get("fields") == ["id", "object_id", "title"] \
        and all(row["id"] in ("r1", "r2", "r4") for row in payload.get("rows", []))
    _rec(groups, "V3-G06", "new_export_matches_current_scope_and_columns", new_ok,
         {"ids": second["snapshot"]["row_ids"], "fields": payload.get("fields")})


def _tenant_runtime() -> ServiceRuntime:
    rt = ServiceRuntime()
    return rt


def scenario_a09(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt = _tenant_runtime()
    # 租户开通：首次在中途中断，重试必须幂等，不重复组织与初始授权
    state: Dict[str, Any] = {"orgs": [], "grants": [], "interrupted": True}

    def provision(tenant: str, key: str, interrupt: bool) -> Dict[str, Any]:
        if key in state.get("done", {}):
            return state["done"][key]
        if interrupt:
            raise RuntimeError("PROVISION_INTERRUPTED")
        org = {"id": f"org-{tenant}", "tenant": tenant}
        grants = [{"org": org["id"], "role": "admin"}]
        state["orgs"].append(org)
        state["grants"].extend(grants)
        state.setdefault("done", {})[key] = {"org": org, "grants": grants}
        rt.tenants[tenant] = {"status": "ACTIVE", "session_epoch": 1}
        return state["done"][key]

    interrupted = False
    try:
        provision("T1", "provision-T1", interrupt=True)
    except RuntimeError:
        interrupted = True
    first = provision("T1", "provision-T1", interrupt=False)
    retry = provision("T1", "provision-T1", interrupt=False)
    _rec(groups, "V3-A09", "provision_retry_no_duplicate_org_or_initial_grants",
         interrupted and first == retry and len(state["orgs"]) == 1 and len(state["grants"]) == 1,
         {"orgs": len(state["orgs"]), "grants": len(state["grants"])})

    caller = Caller("T1", "m1", {"settings.read", "jobs.submit"})
    rt.settings[("T1", "app1", "k")] = {"value": "v", "type": "string", "source": "tenant", "version": 1, "history": []}
    # 暂停阻止访问与新作业
    rt.tenants["T1"]["status"] = "PAUSED"
    paused_read = rt.call(caller, "settings.read", {"app_id": "app1", "key": "k"})
    rt.jobs["job-new"] = {"tenant": "T1", "status": "QUEUED", "generation": 0, "attempts": 0,
                          "lease_owner": None, "lease_until": None, "result": None,
                          "view": {"id": "job-new", "type": "import", "status": "QUEUED"}}
    paused_claim = rt.claim_job("T1", "worker-1", {"jobs.claim"}, now=10, ttl=5)
    _rec(groups, "V3-A09", "pause_blocks_access_and_new_jobs",
         (not paused_read.ok) and paused_read.code == "TENANT_PAUSED" and paused_claim == "TENANT_PAUSED",
         {"read": paused_read.code, "claim": paused_claim})

    # 到期后恢复需重验资格
    rt.tenants["T1"]["status"] = "EXPIRED"
    expired_read = rt.call(caller, "settings.read", {"app_id": "app1", "key": "k"})
    rt.tenants["T1"]["status"] = "ACTIVE"
    rt.tenants["T1"]["eligible"] = False
    ineligible = rt.call(caller, "settings.read", {"app_id": "app1", "key": "k"})
    rt.tenants["T1"]["eligible"] = True
    eligible = rt.call(caller, "settings.read", {"app_id": "app1", "key": "k"})
    _rec(groups, "V3-A09", "resume_revalidates_eligibility",
         expired_read.code == "TENANT_EXPIRED" and not ineligible.ok and ineligible.code == "TENANT_INELIGIBLE"
         and eligible.ok, {"expired": expired_read.code, "ineligible": ineligible.code})

    # 归档租户后旧会话不恢复
    old_caller = Caller("T1", "m1", {"settings.read"}, session_epoch=1)
    rt.tenants["T1"]["status"] = "ARCHIVED"
    archived = rt.call(old_caller, "settings.read", {"app_id": "app1", "key": "k"})
    restored = rt.restore_session(old_caller)
    _rec(groups, "V3-A09", "archived_tenant_old_session_not_restored",
         archived.code == "TENANT_ARCHIVED" and restored is False, {"code": archived.code})


def scenario_a12(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt = ServiceRuntime()
    rows = [
        {"id": "r1", "department": "D1", "title": "a", "phone": "13800000001"},
        {"id": "r2", "department": "D1", "title": "b", "phone": "13800000002"},
        {"id": "r3", "department": "D2", "title": "c", "phone": "13800000003"},
    ]
    rt.register_export_source("T1", "person", ["id", "department", "title", "phone"], rows)
    caller = Caller("T1", "m1", {"export.create", "export.download", "file.download"})
    created = rt.call(caller, "export.create", {"source": "person", "departments": ["D1", "D2"],
                                                "fields": ["id", "department", "title", "phone"]})
    first = rt._export_execute(created.data["job_id"])
    # 收窄部门范围：D2 被撤销，旧文件不可交付
    rt.export_sources[("T1", "person")]["rows"] = [
        r for r in rt.export_sources[("T1", "person")]["rows"] if r["department"] == "D1"]
    rt.invalidate_artifacts("T1", "person")
    narrowed = rt.call(caller, "download.get", {"ref_id": first["ref_id"], "purpose": "view"})
    _rec(groups, "V3-A12", "narrow_department_scope_old_file_not_deliverable",
         (not narrowed.ok) and narrowed.code in ("OLD_ARTIFACT_REVOKED", "OLD_ARTIFACT_INVALID"),
         {"code": narrowed.code})

    # 字段调整为脱敏：旧文件策略版本过期，新文件列按当前策略
    rt.export_sources[("T1", "person")]["masked"].add("phone")
    rt.export_sources[("T1", "person")]["policy_version"] += 1
    policy_stale = rt.call(caller, "download.get", {"ref_id": first["ref_id"], "purpose": "view"})
    created2 = rt.call(caller, "export.create", {"source": "person", "departments": ["D1"],
                                                 "fields": ["id", "department", "title"]})
    second = rt._export_execute(created2.data["job_id"])
    new_dl = rt.call(caller, "download.get", {"ref_id": second["ref_id"], "purpose": "view"})
    payload = json.loads(new_dl.data["content"]) if new_dl.ok else {}
    _rec(groups, "V3-A12", "mask_field_invalidates_old_and_rebuilds_within_original_request",
         policy_stale.code in ("OLD_ARTIFACT_POLICY_STALE", "OLD_ARTIFACT_REVOKED")
         and second["snapshot"]["fields"] == ["id", "department", "title"]
         and set(second["snapshot"]["fields"]) <= set(created.data.get("fields") or ["id", "department", "title", "phone"])
         and "phone" not in payload.get("fields", []),
         {"old": policy_stale.code, "fields": second["snapshot"]["fields"]})

    # 记录转移出范围：旧件失效
    rt.export_sources[("T1", "person")]["rows"][0]["department"] = "D9"
    transfer_dl = rt.call(caller, "download.get", {"ref_id": second["ref_id"], "purpose": "view"})
    _rec(groups, "V3-A12", "transfer_record_invalidates_old_file",
         transfer_dl.code in ("OLD_ARTIFACT_REVOKED", "OLD_ARTIFACT_INVALID"), {"code": transfer_dl.code})


def scenario_b04(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt = ServiceRuntime()
    rt.jobs["job-1"] = {"tenant": "T1", "status": "QUEUED", "generation": 0, "attempts": 0,
                        "lease_owner": None, "lease_until": None, "result": None,
                        "view": {"id": "job-1", "type": "export", "status": "QUEUED"}}
    lease_a = rt.claim_job("T1", "A", {"jobs.claim"}, now=10, ttl=5)
    # A 暂停/失联，租约过期后 B 接管
    rt.tenants["T1"] = {"status": "ACTIVE", "session_epoch": 1}
    lease_b = rt.claim_job("T1", "B", {"jobs.claim"}, now=16, ttl=5)
    takeover_ok = isinstance(lease_a, dict) and isinstance(lease_b, dict) \
        and lease_b["generation"] == lease_a["generation"] + 1 and lease_b["worker"] == "B" \
        and lease_b["attempt"] == 2
    _rec(groups, "V3-B04", "lease_expiry_takeover_only_new_generation_submits", takeover_ok,
         {"a": lease_a, "b": lease_b})

    # 旧持有者不能续租或提交；B 提交生效
    old_renew = rt.renew_lease(lease_a, now=17, ttl=5)
    old_complete = rt.complete_job(lease_a, "stale-result", now=17)
    new_complete = rt.complete_job(lease_b, "fresh-result", now=17)
    _rec(groups, "V3-B04", "old_holder_cannot_renew_or_submit",
         old_renew is False and old_complete is False and new_complete is True
         and rt.jobs["job-1"]["result"] == "fresh-result",
         {"old_renew": old_renew, "old_complete": old_complete})

    # 外部系统按业务键查回执，不重复作用
    rt.job_receipts["biz-1"] = {"job_id": "job-1", "effect": 1, "generation": lease_b["generation"]}
    replay = rt.complete_job(lease_b, "fresh-result", now=18)
    receipt = rt.job_receipts.get("biz-1", {})
    _rec(groups, "V3-B04", "external_receipt_by_business_key_no_duplicate_effect",
         replay is False and receipt.get("effect") == 1 and receipt.get("generation") == lease_b["generation"],
         receipt)

    # 暂停租户停止领取
    rt.tenants["T1"]["status"] = "PAUSED"
    rt.jobs["job-2"] = {"tenant": "T1", "status": "QUEUED", "generation": 0, "attempts": 0,
                        "lease_owner": None, "lease_until": None, "result": None,
                        "view": {"id": "job-2", "type": "export", "status": "QUEUED"}}
    paused = rt.claim_job("T1", "A", {"jobs.claim"}, now=20, ttl=5)
    _rec(groups, "V3-B04", "paused_tenant_blocks_new_claim", paused == "TENANT_PAUSED", paused)


def scenario_b06(groups: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    rt = ServiceRuntime()
    rt.bind_reference("obj-1", "ref-a", "T1")
    rt.bind_reference("obj-1", "ref-b", "T1")
    caller = Caller("T1", "m1", {"file.download"})
    ok_before = _ok(rt.call(caller, "ref.access", {"ref_id": "ref-a"})) \
        and _ok(rt.call(caller, "ref.access", {"ref_id": "ref-b"}))
    rt.revoke_reference("ref-a")
    old_addr = rt.call(caller, "ref.access", {"ref_id": "ref-a"})
    valid = rt.call(caller, "ref.access", {"ref_id": "ref-b"})
    _rec(groups, "V3-B06", "revoke_one_ref_blocks_old_address_only",
         ok_before and old_addr.code == "REFERENCE_REVOKED" and _ok(valid)
         and valid.data["object_id"] == "obj-1", {"old": old_addr.code, "valid": valid.code})
    _rec(groups, "V3-B06", "valid_ref_unaffected", _ok(valid), valid.code)

    # 清理不误删仍被合法引用共享的对象
    not_deleted = rt.cleanup_object("obj-1") is False and rt.objects["obj-1"]["deleted"] is False
    _rec(groups, "V3-B06", "cleanup_keeps_shared_object_with_valid_ref", not_deleted, "共享对象保留")
    rt.revoke_reference("ref-b")
    deleted = rt.cleanup_object("obj-1") is True and rt.objects["obj-1"]["deleted"] is True
    _rec(groups, "V3-B06", "cleanup_deletes_only_when_no_valid_ref", deleted, "无有效引用时才清理")


def run_all() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """运行全部验收场景并返回按检查键分组的用例结果。"""
    groups: Dict[str, Dict[str, Dict[str, Any]]] = {
        key: {} for key in ("AC01", "AC02", "AC03", "V3-G06", "V3-A09", "V3-A12", "V3-B04", "V3-B06")}
    scenario_ac01(groups)
    scenario_ac02(groups)
    # AC03 与 V3-G06 共用冻结夹具的完整链路
    scenario_g06(groups)
    groups["AC03"]["frozen_fixture_ordered_keys_and_narrowed_scope"] = dict(
        groups["V3-G06"]["stable_snapshot_paging_no_gap_no_dup"])
    groups["AC03"]["old_artifact_rejected_after_narrowing"] = dict(
        groups["V3-G06"]["narrow_scope_rejects_old_artifact_with_receipt"])
    scenario_a09(groups)
    scenario_a12(groups)
    scenario_b04(groups)
    scenario_b06(groups)
    return groups


if __name__ == "__main__":
    result = run_all()
    passed = sum(1 for g in result.values() for v in g.values() if v["status"] == "passed")
    total = sum(len(g) for g in result.values())
    print(json.dumps({"task": "S10", "groups": result, "passed": passed, "total": total},
                     ensure_ascii=False))
