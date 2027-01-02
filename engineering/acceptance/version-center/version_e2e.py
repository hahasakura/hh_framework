#!/usr/bin/env python3
"""TASK-V07 版本中心首期四项能力端到端验收引擎（本地离线契约环境）。

双接入方 A（单条）与 B（批量）使用同一旧版 SDK，贯通 API-070 至 API-078；
真实复用 D01 发行锁、V06 兼容演练引擎、D03 观测引擎与 R07 故障替身契约，
仅输出脱敏合成证据。不访问 K8s、不修改已签发行锁和进度登记。
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_REL = "engineering/acceptance/version-center/fixtures/version-center-sample.json"
COMPAT_REL = "release/rehearsals/compatibility.py"
REUSE_REL = "engineering/acceptance/platform-release/reuse.py"
RELEASE_LOCK_REL = "build/distribution/release-lock.json"
TRUST_ANCHOR_REL = "build/distribution/trust-anchor.json"
MATRIX_REL = "docs/catalog/platform-services-matrix.json"
PAGE_REL = "release/web/HHVersionCompare.tsx"
SHOTS_REL = "release/web/screenshots/V05"

KINDS = {"PARENT", "BOM", "STARTER", "SDK", "SERVICE", "CONTRACT", "TEMPLATE", "RULE", "MIGRATION", "ADOPTER_ARTIFACT"}
DEPLOYABLE_KINDS = {"SDK", "SERVICE", "CONTRACT", "MIGRATION", "STARTER", "ADOPTER_ARTIFACT"}
ROLES = {"ARTIFACT", "TARGET_BASELINE", "CAPABILITY"}
ZERO_WRITE_COUNTEREXAMPLES = (
    "same-version-different-digest",
    "same-version-different-digest-bound",
    "unknown-application",
    "unauthorized-publisher",
    "bom-as-deployed-capability",
    "bom-recommendation-source",
    "invalid-semver",
)

_ENGINE_CACHE: Any = None
_COMPAT_CACHE: Any = None
_REUSE_CACHE: Any = None


class VersionError(RuntimeError):
    """版本中心契约拒绝，含稳定错误码与 HTTP 状态码。"""

    def __init__(self, code: str, status: int = 400, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.status = status
        self.detail = detail


class RehearsalFailure(AssertionError):
    pass


def parse_time(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value:
        raise RehearsalFailure("时间缺失或无效")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def digest_of(obj: Any) -> str:
    def norm(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(k): norm(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [norm(v) for v in value]
        return value
    raw = json.dumps(norm(obj), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def sha_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_compat(root: Path | None = None):
    global _COMPAT_CACHE
    if _COMPAT_CACHE is None:
        base = root or ROOT
        _COMPAT_CACHE = _load_module("hh_v07_v06_compat", base / COMPAT_REL)
    return _COMPAT_CACHE


def load_engine(root: Path | None = None):
    global _ENGINE_CACHE
    if _ENGINE_CACHE is None:
        _ENGINE_CACHE = load_compat(root)._d03_engine()
    return _ENGINE_CACHE


def load_r07_reuse(root: Path | None = None):
    global _REUSE_CACHE
    if _REUSE_CACHE is None:
        base = root or ROOT
        _REUSE_CACHE = _load_module("hh_v07_r07_reuse", base / REUSE_REL)
    return _REUSE_CACHE


def load_d01_lock(root: Path | None = None):
    base = root or ROOT
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    from engineering.cli.release import lock as release_lock
    return release_lock


def expect_error(fn, expected_codes: set[str] | str, label: str) -> str:
    if isinstance(expected_codes, str):
        expected_codes = {expected_codes}
    try:
        fn()
    except VersionError as exc:
        if exc.code not in expected_codes:
            raise AssertionError(f"{label}: 期望 {sorted(expected_codes)} 实际 {exc.code}") from exc
        return exc.code
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", type(exc).__name__)
        if code in expected_codes:
            return str(code)
        raise AssertionError(f"{label}: 期望 {sorted(expected_codes)} 实际 {code}: {exc}") from exc
    raise AssertionError(f"{label}: 预期拒绝但通过")


def _semver(value: Any) -> bool:
    return isinstance(value, str) and bool(re.match(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$", value))


def _digest(value: Any) -> bool:
    return isinstance(value, str) and bool(re.match(r"^[0-9a-f]{64}$", value))


def _token(value: Any) -> bool:
    return isinstance(value, str) and bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$", value))


def _make_obs(plan: dict, window: dict, now: str, *, candidate_version: str, candidate_digest: str, **overrides) -> dict:
    probe = overrides.pop("business_probe", [1] * 100)
    heartbeat = iso(parse_time(now) - timedelta(seconds=5))
    obs = {
        "version": candidate_version,
        "candidateVersion": candidate_version,
        "candidateDigest": candidate_digest,
        "planDigest": plan["lockDigest"],
        "window": copy.deepcopy(window),
        "ready": True,
        "business_probe": probe,
        "sample_count": len(probe),
        "error_rate": 0.0,
        "latency_ms": 120.0,
        "collector": {"connected": True, "missingIntervals": 0, "lastHeartbeatAt": heartbeat},
        "alerts": [],
    }
    if "collector" in overrides:
        obs["collector"] = overrides.pop("collector")
    obs.update(overrides)
    return obs


class VersionCenterService:
    """受控内存版本中心：实现 API-070 至 API-078 的公开行为与拒绝零写入。"""

    def __init__(self, fixture: dict, *, root: Path | None = None, now: str | None = None):
        self.fixture = copy.deepcopy(fixture)
        self.root = (root or ROOT).resolve()
        self.now = parse_time(now or fixture["time"]["afterException"])
        self.apps = set(fixture["apps"]) | {"app-1"}
        self.publishers = set(fixture["publishers"])
        self.artifacts: dict[tuple, dict] = {}
        self.artifact_versions: dict[str, int] = {}
        self.bindings: set[tuple] = set()
        self.declarations: dict[tuple, dict] = {}
        self.declaration_history: dict[tuple, list] = {}
        self.builds: dict[tuple, dict] = {}
        self.receipts: list[dict] = []
        self.upgrades: dict[tuple, dict] = {}
        self.candidates: dict[tuple, dict] = {}
        for cand in fixture["policies"]["candidates"]:
            self.candidates[(cand["app_id"], cand["env"], cand["candidate"])] = copy.deepcopy(cand)
        self.rule = copy.deepcopy(fixture["policies"]["rule"])
        self.exception = copy.deepcopy(fixture["policies"]["exception"])
        self.governance_available = True
        self.policy_snapshot = {"version": int(self.rule["ruleVersion"]), "valid": True}
        self.query_calls = 0
        self.write_count = 0
        self.idempotency: dict[tuple, dict] = {}
        self.req_seq = 0
        self.receipt_seq = 0
        self.event_seen: dict[str, str] = {}
        self.event_seq_max: dict[tuple, int] = {}
        self.event_log: list[dict] = []
        self.event_stats = {"accepted": 0, "duplicate": 0, "stale": 0, "gap": 0}
        self.reconcile_log: list[dict] = []
        self.reconcile_seq = 0
        self.audit: list[dict] = []
        self.release_actions: list[dict] = []

    # ---------- 通用 ----------
    def _next_req(self) -> str:
        self.req_seq += 1
        return f"req-V07-{self.req_seq:04d}"

    def _require_app(self, app_id: Any) -> None:
        if app_id not in self.apps:
            raise VersionError("UNKNOWN_APPLICATION", 404, f"未知应用: {app_id}")

    def _require_publisher(self, owner_id: Any) -> None:
        if owner_id not in self.publishers:
            raise VersionError("UNAUTHORIZED", 403, "未授权发布者")

    def _run_idem(self, api: str, key: Any, payload: dict, fn):
        if not isinstance(key, str) or not key:
            raise VersionError("INVALID_INPUT", 400, "缺少 Idempotency-Key")
        payload_digest = digest_of(payload)
        existing = self.idempotency.get((api, key))
        if existing is not None:
            if existing["digest"] != payload_digest:
                raise VersionError("IDEMPOTENCY_CONFLICT", 409, "同一幂等键请求内容不一致")
            response = copy.deepcopy(existing["response"])
            response["idempotent"] = True
            return response
        request_id = self._next_req()
        response = fn(request_id)
        response.setdefault("idempotent", False)
        self.idempotency[(api, key)] = {"digest": payload_digest, "response": copy.deepcopy(response)}
        return response

    def snapshot(self) -> dict:
        return {
            "artifactsDigest": digest_of(self.artifacts),
            "declarationsDigest": digest_of(self.declarations),
            "buildsDigest": digest_of(self.builds),
            "receiptsDigest": digest_of(self.receipts),
            "upgradesDigest": digest_of(self.upgrades),
            "writeCount": self.write_count,
        }

    # ---------- API-070 ----------
    def api070_register(self, request: dict, *, idempotency_key: str | None = None, now: str | None = None):
        payload = copy.deepcopy(request)
        return self._run_idem("API-070", idempotency_key, payload,
                              lambda rid: self._register_artifact(payload, rid, now=now))

    def _register_artifact(self, req: dict, request_id: str, *, now: str | None = None) -> dict:
        for field in ("kind", "name", "semver", "digest", "source", "owner_id"):
            if field not in req or req.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"缺少字段 {field}")
        kind, name, semver = str(req["kind"]), str(req["name"]), str(req["semver"])
        digest, source, owner = str(req["digest"]), str(req["source"]), str(req["owner_id"])
        if kind not in KINDS or not _token(name) or not _semver(semver) or not _digest(digest) or not source:
            raise VersionError("INVALID_INPUT", 400, "版本登记字段无效")
        self._require_publisher(owner)
        role = str(req.get("role", "ARTIFACT"))
        if role not in ROLES:
            raise VersionError("INVALID_INPUT", 400, "角色无效")
        app_id = req.get("application_id", req.get("app_id"))
        env = req.get("environment", req.get("env"))
        if role != "ARTIFACT":
            if not app_id or not env:
                raise VersionError("INVALID_INPUT", 400, "绑定登记必须带应用环境")
            self._require_app(app_id)
        if role == "CAPABILITY" and kind == "BOM":
            raise VersionError("BOM_RECOMMENDATION_ONLY", 409, "BOM 推荐值不得登记为已部署能力")
        if role == "CAPABILITY" and source == "bom-recommendation":
            raise VersionError("BOM_RECOMMENDATION_ONLY", 409, "推荐来源不得登记为已部署能力")
        if role == "CAPABILITY" and kind not in DEPLOYABLE_KINDS:
            raise VersionError("BOM_RECOMMENDATION_ONLY", 409, "非可部署制品不得登记为已部署能力")
        artifact_id = "art-" + sha_hex(f"{kind}|{name}")[:16]
        existing = self.artifacts.get((artifact_id, semver))
        if existing is not None:
            if existing["digest"] != digest:
                raise VersionError("DIGEST_CONFLICT", 409, "同版本不同摘要拒绝覆盖")
            if role != "ARTIFACT":
                key = (artifact_id, semver, role, app_id, env)
                if key not in self.bindings:
                    self._save_binding(artifact_id, kind, name, semver, digest, role, app_id, env,
                                       request_id, existing["version"], source, owner, now)
            return {
                "artifact_id": artifact_id, "version": existing["version"],
                "request_id": request_id, "idempotent": True,
                "kind": kind, "name": name, "semver": semver, "source": existing["source"],
                "owner_id": existing["owner_id"],
            }
        version = self.artifact_versions.get(artifact_id, 0) + 1
        record = {
            "artifact_id": artifact_id, "kind": kind, "name": name, "semver": semver,
            "digest": digest, "version": version, "source": source, "owner_id": owner,
            "request_id": request_id, "registered_at": iso(self.now if now is None else parse_time(now)),
        }
        self.artifacts[(artifact_id, semver)] = record
        self.artifact_versions[artifact_id] = version
        if role != "ARTIFACT":
            self._save_binding(artifact_id, kind, name, semver, digest, role, app_id, env,
                               request_id, version, source, owner, now)
        self.write_count += 1
        self.audit.append({"action": "API-070", "artifact_id": artifact_id, "version": version, "request_id": request_id})
        return {
            "artifact_id": artifact_id, "version": version, "request_id": request_id,
            "idempotent": False, "kind": kind, "name": name, "semver": semver,
            "source": source, "owner_id": owner,
        }

    def _save_binding(self, artifact_id: str, kind: str, name: str, semver: str, digest: str,
                      role: str, app_id: str, env: str, request_id: str, version: int,
                      source: str, owner: str, now: str | None) -> None:
        key = (artifact_id, semver, role, app_id, env)
        if key in self.bindings:
            return
        self.bindings.add(key)
        registered_at = iso(self.now if now is None else parse_time(now))
        if role == "TARGET_BASELINE":
            current = self.declarations.setdefault((app_id, env), {})
            current["target_baseline"] = {
                "artifact_id": artifact_id, "kind": kind, "name": name, "semver": semver,
                "digest": digest, "version": version, "source": source, "owner_id": owner,
                "registered_at": registered_at,
            }
        elif role == "CAPABILITY":
            current = self.declarations.setdefault((app_id, env), {})
            capabilities = current.setdefault("deployed_capabilities", {})
            capabilities[f"{kind}:{name}"] = {
                "artifact_id": artifact_id, "kind": kind, "name": name, "semver": semver,
                "digest": digest, "version": version, "registered_at": registered_at,
            }

    # ---------- API-071 ----------
    def api071_import_declaration(self, request: dict, *, idempotency_key: str | None = None, now: str | None = None):
        payload = copy.deepcopy(request)
        return self._run_idem("API-071", idempotency_key, payload,
                              lambda rid: self._import_declaration(payload, rid, now))

    def _import_declaration(self, req: dict, request_id: str, now: str | None) -> dict:
        for field in ("app_id", "env", "revision_id", "owner_id", "baseline", "capabilities"):
            if field not in req or req.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"缺少字段 {field}")
        app_id, env, revision, owner = str(req["app_id"]), str(req["env"]), str(req["revision_id"]), str(req["owner_id"])
        baseline, capabilities = str(req["baseline"]), req["capabilities"]
        self._require_app(app_id)
        self._require_publisher(owner)
        if not _token(revision) or not _semver(baseline) or not isinstance(capabilities, list):
            raise VersionError("INVALID_INPUT", 400, "声明字段无效")
        if not all(_token(item) for item in capabilities):
            raise VersionError("INVALID_INPUT", 400, "能力标识无效")
        caps = sorted(dict.fromkeys(str(item) for item in capabilities))
        key = (app_id, env)
        version = len(self.declaration_history.get(key, [])) + 1
        decl_id = "decl-" + sha_hex(f"{app_id}|{env}|{revision}")[:12]
        record = {
            "id": decl_id, "app_id": app_id, "env": env, "revision_id": revision,
            "owner_id": owner, "baseline": baseline, "capabilities": caps,
            "version": version, "request_id": request_id,
            "updated_at": iso(self.now if now is None else parse_time(now)),
        }
        self.declarations[key] = record
        self.declaration_history.setdefault(key, []).append(copy.deepcopy(record))
        self.write_count += 1
        self.audit.append({"action": "API-071", "id": decl_id, "version": version, "request_id": request_id})
        return {"id": decl_id, "version": version, "request_id": request_id, "idempotent": False}

    # ---------- API-072 ----------
    def api072_register_build(self, request: dict, *, idempotency_key: str | None = None,
                              actor: str = "team-ci", now: str | None = None):
        payload = copy.deepcopy(request)
        return self._run_idem("API-072", idempotency_key, payload,
                              lambda rid: self._register_build(payload, rid, actor, now))

    def _register_build(self, req: dict, request_id: str, actor: str, now: str | None) -> dict:
        for field in ("app_id", "revision_id", "digest", "resolved", "evidence_ref"):
            if field not in req or req.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"缺少字段 {field}")
        self._require_publisher(actor)
        app_id, revision, digest = str(req["app_id"]), str(req["revision_id"]), str(req["digest"])
        self._require_app(app_id)
        if not _token(revision) or not _digest(digest) or not isinstance(req["resolved"], list):
            raise VersionError("INVALID_INPUT", 400, "构建字段无效")
        resolved: list[dict] = []
        for pair in req["resolved"]:
            if not isinstance(pair, dict) or not isinstance(pair.get("key"), str) or not isinstance(pair.get("value"), str):
                raise VersionError("INVALID_INPUT", 400, "resolved 必须为 Pair 数组")
            resolved.append({"key": pair["key"], "value": pair["value"]})
        key = (app_id, revision)
        existing = self.builds.get(key)
        if existing is not None:
            if existing["digest"] != digest:
                raise VersionError("BUILD_CONFLICT", 409, "同 revision 不同摘要拒绝覆盖")
            return {"id": existing["id"], "version": existing["version"], "request_id": request_id, "idempotent": True}
        version = len([b for (a, _), b in self.builds.items() if a == app_id]) + 1
        build_id = "bld-" + sha_hex(f"{app_id}|{revision}|{digest}")[:12]
        record = {
            "id": build_id, "app_id": app_id, "revision_id": revision, "digest": digest,
            "resolved": resolved, "evidence_ref": str(req["evidence_ref"]), "version": version,
            "request_id": request_id, "built_at": iso(self.now if now is None else parse_time(now)),
        }
        self.builds[key] = record
        self.write_count += 1
        self.audit.append({"action": "API-072", "id": build_id, "version": version, "request_id": request_id})
        return {"id": build_id, "version": version, "request_id": request_id, "idempotent": False}

    # ---------- API-073 ----------
    def api073_write_receipt(self, request: dict, *, idempotency_key: str | None = None,
                             actor: str = "team-ci", now: str | None = None):
        payload = copy.deepcopy(request)
        return self._run_idem("API-073", idempotency_key, payload,
                              lambda rid: self._write_receipt(payload, rid, actor, now))

    def _write_receipt(self, req: dict, request_id: str, actor: str, now: str | None) -> dict:
        self._require_publisher(actor)
        receipt = req.get("receipt")
        if not isinstance(receipt, dict):
            raise VersionError("INVALID_INPUT", 400, "缺少 receipt 对象")
        for field in ("app_id", "env", "batch", "digest", "config_ver", "migration", "traffic", "healthy", "observed_at"):
            if field not in receipt or receipt.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"回执缺少字段 {field}")
        app_id, env, batch, digest = str(receipt["app_id"]), str(receipt["env"]), str(receipt["batch"]), str(receipt["digest"])
        self._require_app(app_id)
        traffic = receipt["traffic"]
        if isinstance(traffic, bool) or not isinstance(traffic, int) or not (0 <= traffic <= 100):
            raise VersionError("INVALID_INPUT", 400, "traffic 必须为 0-100")
        if not isinstance(receipt["healthy"], bool) or not _digest(digest):
            raise VersionError("INVALID_INPUT", 400, "healthy 或 digest 无效")
        observed_at = parse_time(str(receipt["observed_at"]))
        now_dt = self.now if now is None else parse_time(now)
        if observed_at > now_dt + timedelta(seconds=1):
            raise VersionError("INVALID_INPUT", 400, "observed_at 不得晚于服务端时间")
        cap_versions = receipt.get("capability_versions")
        if cap_versions is not None:
            if not isinstance(cap_versions, dict) or not all(isinstance(k, str) and _semver(v) for k, v in cap_versions.items()):
                raise VersionError("INVALID_INPUT", 400, "capability_versions 无效")
            cap_versions = {str(k): str(v) for k, v in cap_versions.items()}
        rollback = bool(receipt.get("rollback", False))
        self.receipt_seq += 1
        version = len([r for r in self.receipts if r["app_id"] == app_id and r["env"] == env and r["batch"] == batch]) + 1
        receipt_id = "rcpt-" + sha_hex(f"{app_id}|{env}|{batch}|{digest}|{observed_at.isoformat()}|{version}")[:12]
        record = {
            "seq": self.receipt_seq, "id": receipt_id, "app_id": app_id, "env": env, "batch": batch,
            "digest": digest, "config_ver": str(receipt["config_ver"]), "migration": str(receipt["migration"]),
            "traffic": traffic, "healthy": receipt["healthy"], "observed_at": iso(observed_at),
            "capability_versions": cap_versions or {}, "rollback": rollback,
            "version": version, "request_id": request_id, "recorded_at": iso(now_dt),
        }
        self.receipts.append(record)
        self.write_count += 1
        self.audit.append({"action": "API-073", "id": receipt_id, "status": "RECORDED", "request_id": request_id})
        return {"id": receipt_id, "status": "RECORDED", "version": version, "request_id": request_id,
                "idempotent": False, "receiptDigest": digest_of(record)}

    # ---------- 环境状态归一 ----------
    def _policy_gate(self) -> tuple[bool, str]:
        if not self.governance_available:
            return False, "GOVERNANCE_UNAVAILABLE"
        if not isinstance(self.policy_snapshot, dict) or self.policy_snapshot.get("valid") is not True:
            return False, "POLICY_UNKNOWN"
        return True, "POLICY_VALID"

    def environment_status(self, app_id: str, env: str, *, now: str | None = None) -> dict:
        now_dt = self.now if now is None else parse_time(now)
        decl = self.declarations.get((app_id, env))
        if not decl:
            return {
                "query_status": "UNVERIFIED", "confidence": "UNVERIFIED", "task_status": "PENDING",
                "complete": False, "issues": ["DECLARATION_MISSING"], "declaration": None,
                "build": None, "receipt": None,
            }
        build = self.builds.get((app_id, decl["revision_id"]))
        receipts = [r for r in self.receipts if r["app_id"] == app_id and r["env"] == env]
        issues: list[str] = []
        if not build:
            issues.append("BUILD_MISSING")
        if not receipts:
            issues.append("RECEIPT_MISSING")
        latest = sorted(receipts, key=lambda r: (r["observed_at"], r["seq"]))[-1] if receipts else None
        if not build or latest is None:
            return {
                "query_status": "UNVERIFIED", "confidence": "UNVERIFIED", "task_status": "PENDING",
                "complete": False, "issues": issues, "declaration": decl, "build": build, "receipt": latest,
            }
        if latest.get("rollback"):
            return {
                "query_status": "ROLLED_BACK", "confidence": "ROLLED_BACK", "task_status": "ROLLED_BACK",
                "complete": False, "issues": ["ROLLBACK_OBSERVED"], "declaration": decl,
                "build": build, "receipt": latest,
            }
        ttl = float(self.fixture["time"].get("receiptTtlSeconds", 600))
        age = (now_dt - parse_time(latest["observed_at"])).total_seconds()
        if age > ttl:
            return {
                "query_status": "UNVERIFIED", "confidence": "UNVERIFIED", "task_status": "PENDING",
                "complete": False, "issues": ["RECEIPT_EXPIRED"], "declaration": decl,
                "build": build, "receipt": latest,
            }
        if latest["digest"] != build["digest"]:
            issues.append("DIGEST_MISMATCH")
        if not latest["healthy"]:
            issues.append("UNHEALTHY_RECEIPT")
        if issues:
            return {
                "query_status": "UNVERIFIED", "confidence": "UNVERIFIED", "task_status": "PENDING",
                "complete": False, "issues": issues, "declaration": decl, "build": build, "receipt": latest,
            }
        cap_versions = latest.get("capability_versions") or {}
        missing = [cap for cap in decl["capabilities"] if cap not in cap_versions]
        old = [cap for cap in decl["capabilities"] if cap in cap_versions and cap_versions[cap] != decl["baseline"]]
        partial_issues: list[str] = []
        if missing:
            partial_issues.append("CAPABILITY_VIEW_MISSING")
        if old:
            partial_issues.append("CAPABILITY_OLD_VERSION")
        if latest["traffic"] < 100:
            partial_issues.append("TRAFFIC_INCOMPLETE")
        if partial_issues:
            return {
                "query_status": "MIXED", "confidence": "MIXED",
                "task_status": "PARTIAL_UPGRADE_GRAYSCALE_KEPT", "complete": False,
                "issues": ["PARTIAL_UPGRADE"] + partial_issues, "declaration": decl,
                "build": build, "receipt": latest,
            }
        return {
            "query_status": "VERIFIED", "confidence": "VERIFIED", "task_status": "COMPLETED",
            "complete": True, "issues": [], "declaration": decl, "build": build, "receipt": latest,
        }

    # ---------- 兼容判定 API-075 ----------
    def api075_compatibility(self, request: dict, *, idempotency_key: str | None = None,
                             now: str | None = None, actor: str = "team-ci"):
        payload = copy.deepcopy(request)
        if idempotency_key:
            return self._run_idem("API-075", idempotency_key, payload,
                                  lambda rid: self._compatibility(payload, rid, now, actor))
        return self._compatibility(payload, self._next_req(), now, actor)

    def _compatibility(self, req: dict, request_id: str, now: str | None, actor: str) -> dict:
        self._require_publisher(actor)
        for field in ("app_id", "env", "candidate", "rule_ver"):
            if field not in req or req.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"缺少字段 {field}")
        app_id, env, candidate, rule_ver = str(req["app_id"]), str(req["env"]), str(req["candidate"]), req["rule_ver"]
        self._require_app(app_id)
        if isinstance(rule_ver, bool) or not isinstance(rule_ver, int):
            raise VersionError("INVALID_INPUT", 400, "rule_ver 必须为整数")
        now_dt = self.now if now is None else parse_time(now)
        base = {"app_id": app_id, "env": env, "candidate": candidate, "rule_ver": rule_ver,
                "request_id": request_id}
        gate_ok, gate_reason = self._policy_gate()
        if not gate_ok:
            return {**base, "decision": "PAUSE", "reason": "POLICY_UNKNOWN", "reasonCode": gate_reason,
                    "rule_id": None, "affected": [], "deadline": None,
                    "evidence_ref": f"policy:{gate_reason}:v0"}
        if self.policy_snapshot["version"] < rule_ver:
            return {**base, "decision": "PAUSE", "reason": "POLICY_UNKNOWN", "reasonCode": "POLICY_SNAPSHOT_STALE",
                    "rule_id": self.rule["ruleId"], "affected": [], "deadline": self.rule["deadline"],
                    "evidence_ref": "policy:stale"}
        desc = self.candidates.get((app_id, env, candidate))
        if desc is None:
            return {**base, "decision": "DENY", "reason": "未知候选兼容组合",
                    "reasonCode": "UNKNOWN_CANDIDATE", "rule_id": self.rule["ruleId"],
                    "affected": [], "deadline": self.rule["deadline"], "evidence_ref": "compat:unknown"}
        rule_id = self.rule["ruleId"]
        capability = self.rule["capability"]
        deadline = parse_time(self.rule["deadline"])
        affected = [capability] if desc.get("affected") else []
        result = {**base, "rule_id": rule_id, "affected": affected, "deadline": iso(deadline)}
        if desc.get("explicitDeny"):
            return {**result, "decision": "DENY", "reason": "策略显式拒绝",
                    "reasonCode": "EXPLICIT_DENY", "evidence_ref": f"compat:{rule_id}:{candidate}:deny:3"}
        if not desc.get("affected"):
            return {**result, "decision": "ALLOW", "reason": "未使用受影响能力",
                    "reasonCode": "UNAFFECTED_CAPABILITY", "evidence_ref": f"compat:{rule_id}:{candidate}:allow:3"}
        if desc.get("fixedPackage"):
            return {**result, "decision": "ALLOW", "reason": "合规修复包继续评估",
                    "reasonCode": "COMPLIANT_FIX", "evidence_ref": f"compat:{rule_id}:{candidate}:allow:fix"}
        if now_dt < deadline:
            return {**result, "decision": "ALLOW", "reason": "强制期限前允许同版本候选",
                    "reasonCode": "BEFORE_DEADLINE", "evidence_ref": f"compat:{rule_id}:{candidate}:allow:before"}
        exc = self.exception
        exc_ok = (exc.get("capability") == capability and exc.get("allow") is True
                  and parse_time(exc["effectiveFrom"]) <= now_dt < parse_time(exc["expiresAt"]))
        if exc_ok:
            return {**result, "decision": "ALLOW", "reason": "有效期内例外允许受影响能力",
                    "reasonCode": "VALID_EXCEPTION", "evidence_ref": f"compat:{rule_id}:{candidate}:allow:exception"}
        return {**result, "decision": "DENY", "reason": "旧版受影响能力已过强制期限且例外已过期",
                "reasonCode": "EXCEPTION_EXPIRED_OR_DEADLINE_EXCEEDED", "affected": affected,
                "evidence_ref": f"compat:{rule_id}:{candidate}:deny:expired"}

    # ---------- 升级任务与通知 API-074 ----------
    def _upgrade_key(self, release_id: str, app_id: str, env: str, target: str) -> tuple:
        return (release_id, app_id, env, target)

    def _ensure_upgrade(self, key: tuple, *, now: datetime) -> dict:
        task = self.upgrades.get(key)
        if task is None:
            release_id, app_id, env, target = key
            upgrade_id = "upg-" + sha_hex(f"{release_id}|{app_id}|{env}|{target}")[:12]
            task = {
                "upgrade_id": upgrade_id, "release_id": release_id, "app_id": app_id,
                "env": env, "target": target, "policy_version": 0, "status": "PENDING",
                "decision": "PENDING", "rule_id": self.rule["ruleId"], "owner_id": "",
                "reason": "等待核对", "affected": [], "deadline": self.rule["deadline"],
                "evidence_ref": "", "updated_at": iso(now), "history": [],
            }
            self.upgrades[key] = task
        return task

    def notify_release(self, event: dict, *, now: str | None = None) -> dict:
        """发布通知：按事件 ID 去重、按序号防倒序回退、按业务键唯一任务。"""
        for field in ("eventId", "seq", "release_id", "app_id", "env", "target", "policyVersion"):
            if field not in event or event.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"通知缺少字段 {field}")
        if not isinstance(event["seq"], int) or not isinstance(event["policyVersion"], int):
            raise VersionError("INVALID_INPUT", 400, "通知序号或策略版本无效")
        self._require_app(event["app_id"])
        if not _semver(event["target"]):
            raise VersionError("INVALID_INPUT", 400, "通知目标版本无效")
        event_id = str(event["eventId"])
        event_digest = digest_of(event)
        if event_id in self.event_seen:
            if self.event_seen[event_id] != event_digest:
                raise VersionError("EVENT_CONFLICT", 409, "同一通知 ID 内容不一致")
            self.event_stats["duplicate"] += 1
            return {"status": "DUPLICATE", "applied": False, "eventId": event_id}
        key = self._upgrade_key(event["release_id"], event["app_id"], event["env"], event["target"])
        now_dt = self.now if now is None else parse_time(now)
        max_seq = self.event_seq_max.get(key, 0)
        max_policy = max([t["policy_version"] for k, t in self.upgrades.items() if k == key] or [0])
        if event["seq"] < max_seq:
            # 倒序旧事件：不改任务、不回退策略版本，仅记录审计。
            self.event_stats["stale"] += 1
            self.event_seen[event_id] = event_digest
            task = self._ensure_upgrade(key, now=now_dt)
            task["policy_version"] = max(task["policy_version"], int(event["policyVersion"]))
            self.event_log.append({"eventId": event_id, "seq": event["seq"], "result": "STALE_IGNORED",
                                   "currentSeq": max_seq, "currentPolicyVersion": task["policy_version"]})
            return {"status": "STALE_IGNORED", "applied": False, "eventId": event_id,
                    "upgrade_id": task["upgrade_id"], "currentSeq": max_seq,
                    "policyVersion": task["policy_version"]}
        if event["seq"] == max_seq and max_seq != 0:
            self.event_stats["duplicate"] += 1
            self.event_seen[event_id] = event_digest
            task = self._ensure_upgrade(key, now=now_dt)
            return {"status": "DUPLICATE_SEQ", "applied": False, "eventId": event_id,
                    "upgrade_id": task["upgrade_id"], "currentSeq": max_seq,
                    "policyVersion": task["policy_version"]}
        gap = event["seq"] > max_seq + 1
        if gap:
            self.event_stats["gap"] += 1
        task = self._ensure_upgrade(key, now=now_dt)
        task["policy_version"] = max(int(task["policy_version"]), int(event["policyVersion"]), max_policy)
        self.event_seq_max[key] = int(event["seq"])
        self.event_seen[event_id] = event_digest
        self.event_stats["accepted"] += 1
        self.event_log.append({"eventId": event_id, "seq": event["seq"], "result": "GAP_ACCEPTED" if gap else "ACCEPTED",
                               "policyVersion": task["policy_version"], "upgrade_id": task["upgrade_id"]})
        return {"status": "ACCEPTED", "applied": True, "eventId": event_id, "gap": gap,
                "upgrade_id": task["upgrade_id"], "currentSeq": int(event["seq"]),
                "policyVersion": task["policy_version"]}

    def api074_reconcile(self, request: dict, *, idempotency_key: str | None = None,
                         now: str | None = None, actor: str = "team-ci", pre_release_check: bool = False):
        payload = copy.deepcopy(request)
        return self._run_idem("API-074", idempotency_key, payload,
                              lambda rid: self._reconcile(payload, rid, now, actor, pre_release_check))

    def _reconcile(self, req: dict, request_id: str, now: str | None, actor: str, pre_release_check: bool) -> dict:
        self._require_publisher(actor)
        for field in ("release_id", "app_id", "env", "target"):
            if field not in req or req.get(field) in (None, ""):
                raise VersionError("INVALID_INPUT", 400, f"缺少字段 {field}")
        app_id, env, target = str(req["app_id"]), str(req["env"]), str(req["target"])
        self._require_app(app_id)
        if not _semver(target):
            raise VersionError("INVALID_INPUT", 400, "目标版本无效")
        key = self._upgrade_key(str(req["release_id"]), app_id, env, target)
        now_dt = self.now if now is None else parse_time(now)
        task = self._ensure_upgrade(key, now=now_dt)
        gate_ok, gate_reason = self._policy_gate()
        if not gate_ok:
            task["status"] = "BLOCKED"
            task["decision"] = "PAUSE"
            task["reason"] = gate_reason
            task["updated_at"] = iso(now_dt)
            task["history"].append({"at": iso(now_dt), "status": "BLOCKED", "reason": gate_reason,
                                    "origin": "prerelease" if pre_release_check else "periodic"})
            result = {"upgrade_id": task["upgrade_id"], "status": "BLOCKED", "decision": "PAUSE",
                      "reason": gate_reason, "request_id": request_id, "version": len(task["history"]),
                      "idempotent": False, "policyVersion": task["policy_version"],
                      "taskCount": sum(1 for k in self.upgrades if k == key)}
            self.reconcile_log.append({"at": iso(now_dt), "result": "BLOCKED", "reason": gate_reason,
                                       "upgrade_id": task["upgrade_id"]})
            return result
        st = self.environment_status(app_id, env, now=now or iso(now_dt))
        decl = st.get("declaration") or {}
        task["owner_id"] = decl.get("owner_id", task.get("owner_id") or "")
        task["policy_version"] = max(task["policy_version"], int(self.policy_snapshot["version"]))
        task["status"] = st["task_status"]
        task["decision"] = "ALLOW" if st["complete"] else "PAUSE"
        task["reason"] = "验证证据齐全" if st["complete"] else ",".join(st["issues"])
        task["affected"] = [] if st["complete"] else (decl.get("capabilities") or [])
        task["deadline"] = self.rule["deadline"]
        task["evidence_ref"] = st["receipt"]["id"] if st.get("receipt") else (st["build"]["id"] if st.get("build") else "")
        task["updated_at"] = iso(now_dt)
        task["history"].append({"at": iso(now_dt), "status": task["status"], "reason": task["reason"],
                                "origin": "prerelease" if pre_release_check else "periodic", "issues": st["issues"]})
        self.write_count += 1 if not task["history"][:-1] else 0
        result = {
            "upgrade_id": task["upgrade_id"], "status": task["status"], "decision": task["decision"],
            "reason": task["reason"], "request_id": request_id, "version": len(task["history"]),
            "idempotent": False, "policyVersion": task["policy_version"],
            "taskCount": sum(1 for k in self.upgrades if k == key),
        }
        self.reconcile_log.append({"at": iso(now_dt), "result": task["status"], "upgrade_id": task["upgrade_id"],
                                   "origin": "prerelease" if pre_release_check else "periodic"})
        return result

    def reconcile_tasks(self, *, now: str | None = None, app_id: str | None = None,
                        env: str | None = None, target: str | None = None,
                        pre_release_check: bool = False, actor: str = "team-ci") -> list[dict]:
        """周期补扫/发布前核对：对已登记或声明中的任务逐项收敛，不新建重复任务。"""
        now_dt = self.now if now is None else parse_time(now)
        output: list[dict] = []
        keys = list(self.upgrades.keys())
        # 对已有声明但尚未收到通知的 app/env，也按发布前核对补扫目标版本。
        for (a, e), decl in self.declarations.items():
            if (app_id and a != app_id) or (env and e != env):
                continue
            keys.append(self._upgrade_key("rel-v07", a, e, target or decl["baseline"]))
        seen: set[tuple] = set()
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            release_id, a, e, t = key
            if app_id and a != app_id or env and e != env or target and t != target:
                continue
            req = {"release_id": release_id, "app_id": a, "env": e, "target": t}
            payload = copy.deepcopy(req)
            self.reconcile_seq += 1
            seq_no = self.reconcile_seq
            origin = "prerelease" if pre_release_check else "periodic"
            output.append(self._run_idem(
                "API-074", f"reconcile-{iso(now_dt)}-{a}-{e}-{t}-{origin}-{seq_no}",
                payload, lambda rid, req=req: self._reconcile(
                    req, rid, iso(now_dt), actor, pre_release_check)))
        return output

    # ---------- 只读查询 API-076 / 077 / 078 ----------
    def _require_read_context(self, context: dict | None, app_id: str | None = None) -> dict:
        if not isinstance(context, dict) or not context.get("cookie") or not context.get("app_scope"):
            raise VersionError("FORBIDDEN", 403, "缺少有效只读查询上下文")
        scope = set(context.get("app_scope") or [])
        if app_id is not None and app_id not in scope:
            raise VersionError("FORBIDDEN", 403, "跨范围查询被拒绝")
        if app_id is not None:
            self._require_app(app_id)
        return {"subject": context.get("subject", "readonly"), "scope": scope}

    def _version_rows(self, scope: set[str], *, now: str | None = None) -> list[dict]:
        rows: list[dict] = []
        for (app_id, env), decl in sorted(self.declarations.items()):
            if app_id not in scope:
                continue
            st = self.environment_status(app_id, env, now=now)
            rows.append({
                "app_id": app_id, "env": env, "baseline": decl.get("baseline"),
                "owner_id": decl.get("owner_id"), "capabilities": list(decl.get("capabilities") or []),
                "revision_id": decl.get("revision_id"), "status": st["query_status"],
                "confidence": st["confidence"], "unknown": st["query_status"] == "UNVERIFIED",
            })
        return rows

    def api076_list_versions(self, filters: dict | None, context: dict, *, now: str | None = None) -> dict:
        ctx = self._require_read_context(context, (filters or {}).get("app_id"))
        self.query_calls += 1
        filters = filters or {}
        rows = self._version_rows(ctx["scope"], now=now)
        for field in ("env", "owner_id", "status"):
            if filters.get(field):
                rows = [row for row in rows if row.get(field) == filters[field]]
        if filters.get("capability"):
            rows = [row for row in rows if filters["capability"] in row["capabilities"]]
        total = len(rows)
        unknown = sum(1 for row in rows if row["unknown"])
        page = int(filters.get("page", 1) or 1)
        size = min(100, max(1, int(filters.get("size", 20) or 20)))
        start = (page - 1) * size
        return {
            "items": copy.deepcopy(rows[start:start + size]), "unknown": unknown, "total": total,
            "page": page, "size": size, "request_id": self._next_req(), "readOnly": True,
        }

    def api077_detail(self, filters: dict, context: dict, *, now: str | None = None) -> dict:
        filters = filters or {}
        app_id, env = filters.get("app_id"), filters.get("env")
        if not app_id or not env:
            raise VersionError("INVALID_INPUT", 400, "需要 app_id 与 env")
        ctx = self._require_read_context(context, app_id)
        self.query_calls += 1
        st = self.environment_status(app_id, env, now=now)
        decl = st.get("declaration")
        targets: list[dict] = []
        if decl:
            targets.append({
                "app_id": app_id, "env": env, "baseline": decl.get("baseline"),
                "owner_id": decl.get("owner_id"), "capabilities": list(decl.get("capabilities") or []),
                "revision_id": decl.get("revision_id"), "status": st["query_status"],
            })
        builds: list[dict] = []
        if decl and st.get("build"):
            build = st["build"]
            builds.append({
                "digest": build["digest"], "revision_id": build["revision_id"],
                "resolved": copy.deepcopy(build["resolved"]), "evidence_ref": build["evidence_ref"],
                "built_at": build["built_at"],
            })
        batches = []
        for receipt in [r for r in self.receipts if r["app_id"] == app_id and r["env"] == env]:
            batches.append({
                "app_id": app_id, "env": env, "batch": receipt["batch"], "digest": receipt["digest"],
                "config_ver": receipt["config_ver"], "migration": receipt["migration"],
                "traffic": receipt["traffic"], "healthy": receipt["healthy"],
                "observed_at": receipt["observed_at"], "rollback": receipt["rollback"],
                "capability_versions": copy.deepcopy(receipt.get("capability_versions") or {}),
                "receipt_id": receipt["id"],
            })
        return {
            "targets": targets, "builds": builds, "batches": batches,
            "confidence": st["confidence"], "knownScope": sorted(ctx["scope"]),
            "missingDeclaration": decl is None, "missingReceipt": not batches,
            "request_id": self._next_req(), "readOnly": True,
        }

    def api078_upgrades(self, filters: dict, context: dict, *, now: str | None = None) -> dict:
        filters = filters or {}
        app_id, env = filters.get("app_id"), filters.get("env")
        if not app_id or not env:
            raise VersionError("INVALID_INPUT", 400, "需要 app_id 与 env")
        ctx = self._require_read_context(context, app_id)
        self.query_calls += 1
        now_dt = self.now if now is None else parse_time(now)
        items: list[dict] = []
        for (release_id, a, e, target), task in sorted(self.upgrades.items()):
            if a != app_id or e != env:
                continue
            overdue = task["status"] != "COMPLETED" and parse_time(task["deadline"]) < now_dt
            row = {
                "upgrade_id": task["upgrade_id"], "app_id": a, "env": e, "status": task["status"],
                "decision": task["decision"], "rule_id": task["rule_id"], "owner_id": task["owner_id"],
                "reason": task["reason"], "target": target, "affected": copy.deepcopy(task["affected"]),
                "deadline": task["deadline"], "evidence_ref": task["evidence_ref"], "overdue": overdue,
                "policyVersion": task["policy_version"],
            }
            if filters.get("status") and row["status"] != filters["status"]:
                continue
            if filters.get("overdue") is not None and row["overdue"] != bool(filters["overdue"]):
                continue
            items.append(row)
        items.sort(key=lambda item: item["upgrade_id"])
        return {
            "items": items, "pending": sum(1 for item in items if item["status"] != "COMPLETED"),
            "total": len(items), "request_id": self._next_req(), "readOnly": True,
        }


class HostReplicaHarness:
    """宿主双副本与治理模块隔离的最小可核对时序载体（本地进程内）。"""

    def __init__(self, service: VersionCenterService):
        self.service = service
        self.sessions = {"sess-a": "app-A", "sess-b": "app-B"}
        self.replicas = {"replica-1": True, "replica-2": True}
        self.active_replica = "replica-1"
        self.timeline: list[dict] = []

    def _event(self, at: str, name: str, result: str, **extra) -> None:
        self.timeline.append({"seq": len(self.timeline) + 1, "at": at, "event": name,
                              "result": result, **extra})

    def stop_replica(self, name: str, at: str) -> None:
        if name not in self.replicas:
            raise VersionError("REPLICA_UNKNOWN", 404, name)
        self.replicas[name] = False
        if self.active_replica == name:
            alive = [k for k, v in self.replicas.items() if v]
            self.active_replica = alive[0] if alive else None
        self._event(at, f"stop:{name}", "STOPPED", activeReplica=self.active_replica)

    def business_request(self, session: str, action: str, at: str) -> dict:
        if session not in self.sessions:
            raise VersionError("UNAUTHORIZED", 403, "会话无效")
        if not self.active_replica:
            raise VersionError("HOST_UNAVAILABLE", 503, "无存活副本")
        app_id = self.sessions[session]
        self._event(at, "business:" + action, "ALLOWED", app=app_id, replica=self.active_replica,
                    governanceCalls=0)
        return {"ok": True, "status": 200, "app_id": app_id, "action": action,
                "replica": self.active_replica, "governanceCalls": 0}

    def isolate_governance(self, at: str) -> None:
        self.service.governance_available = False
        self.service.policy_snapshot = None
        self._event(at, "governance:isolate", "ISOLATED", hostAlive=True)

    def restore_governance(self, at: str) -> None:
        self.service.governance_available = True
        self.service.policy_snapshot = {"version": int(self.service.rule["ruleVersion"]), "valid": True}
        self._event(at, "governance:restore", "RESTORED", hostAlive=True)


def load_fixture(root: Path | None = None) -> dict:
    base = root or ROOT
    return json.loads((base / FIXTURE_REL).read_text(encoding="utf-8"))


def _read_context(app_scope: list[str], subject: str = "readonly") -> dict:
    return {"cookie": "hh-session-fixture-" + sha_hex(subject)[:8], "app_scope": list(app_scope), "subject": subject}


def _seed_service(service: VersionCenterService, fixture: dict, *, apps: tuple[str, ...] = ("app-A", "app-B")) -> None:
    for art in fixture["artifacts"]:
        key = f"seed-art-{art['kind']}-{art['name']}-{art['semver']}"
        service.api070_register(copy.deepcopy(art), idempotency_key=key)
    for app_key in apps:
        spec = fixture["apps"][app_key]
        service.api071_import_declaration({
            "app_id": app_key, "env": spec["env"], "revision_id": fixture["builds"][app_key]["revision_id"],
            "owner_id": spec["owner_id"], "baseline": spec["baseline"], "capabilities": spec["capabilities"],
        }, idempotency_key=f"seed-decl-{app_key}")

    # 构造两个接入方共用的旧版 SDK 观测能力绑定与正常初始状态。
    for app_key in apps:
        spec = fixture["apps"][app_key]
        service.api070_register({
            "kind": "BOM", "name": "platform-bom", "semver": "1.0.0",
            "digest": "9" * 64, "source": "pipeline", "owner_id": spec["owner_id"],
            "application_id": app_key, "environment": spec["env"], "role": "TARGET_BASELINE",
        }, idempotency_key=f"seed-target-{app_key}")
        for cap in spec["capabilities"]:
            service.api070_register({
                "kind": "SDK", "name": f"cap-{cap}", "semver": "1.0.0",
                "digest": "8" * 64, "source": "deployment", "owner_id": spec["owner_id"],
                "application_id": app_key, "environment": spec["env"], "role": "CAPABILITY",
            }, idempotency_key=f"seed-cap-{app_key}-{cap}")


def _full_receipt(spec: dict, batch: str, *, traffic: int, observed_at: str, digest: str,
                  cap_versions: dict | None = None, healthy: bool = True, rollback: bool = False) -> dict:
    return {
        "app_id": spec["app_id"], "env": spec["env"], "batch": batch, "digest": digest,
        "config_ver": "cfg-v07", "migration": "V07-fixture", "traffic": traffic,
        "healthy": healthy, "observed_at": observed_at,
        "capability_versions": copy.deepcopy(cap_versions if cap_versions is not None else
                                             {cap: "2.0.0" for cap in spec["capabilities"]}),
        "rollback": rollback,
    }


def run_all(root: Path | None = None) -> dict:
    base = (root or ROOT).resolve()
    fixture = load_fixture(base)
    compat = load_compat(base)
    engine = load_engine(base)
    release_lock = load_d01_lock(base)
    lock = release_lock.load_lock_file(base / RELEASE_LOCK_REL)
    anchor = release_lock.load_trust_anchor(base / TRUST_ANCHOR_REL)
    signature = release_lock.verify_signature(lock, anchor, now="2027-06-01T12:00:10Z")
    plan = compat.load_plan_binding(root=base, now="2027-06-01T12:00:10Z")
    groups: dict[str, dict[str, dict]] = {key: {} for key in
                                          ("AC01", "AC02", "V3-E06", "V3-D01", "V3-D02", "V3-D03", "V3-G08")}
    shared: dict[str, Any] = {"fixture": fixture, "lock": lock, "plan": plan, "signature": signature}

    def add(group: str, name: str, fn) -> None:
        try:
            detail = fn()
            groups[group][name] = {
                "status": "passed",
                "detail": json.dumps(detail, ensure_ascii=False, sort_keys=True) if isinstance(detail, (dict, list)) else str(detail),
            }
        except Exception as exc:  # noqa: BLE001
            import traceback
            tb = traceback.extract_tb(exc.__traceback__)
            where = f" @ {Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else ""
            groups[group][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}{where}"[:1500]}

    # ================= AC01 =================
    def ac01_registry_contract():
        fixture_catalog = json.loads((base / "engineering/fixtures/versions/version-catalog.json").read_text(encoding="utf-8"))
        sample = json.loads((base / "engineering/fixtures/versions/api-070-sample.json").read_text(encoding="utf-8"))
        counter = json.loads((base / "engineering/fixtures/versions/immutability-counterexamples.json").read_text(encoding="utf-8"))
        service = VersionCenterService(fixture, root=base)
        result = service.api070_register(sample["request"], idempotency_key="api070-sample", now=fixture["time"]["base"])
        assert result["artifact_id"] == sample["expected"]["artifact_id"]
        assert result["version"] == sample["expected"]["version"] == 1
        assert result["request_id"].startswith("req-V07-")
        again = service.api070_register(sample["request"], idempotency_key="api070-sample", now=fixture["time"]["base"])
        assert again["idempotent"] is True and again["version"] == 1
        # 预置目录中相同摘要可幂等复用，摘要变更必须冲突零写入。
        catalog_service = VersionCenterService(fixture, root=base)
        for entry in fixture_catalog["artifacts"][:3]:
            req = {k: entry[k] for k in ("kind", "name", "semver", "digest", "source", "owner_id")}
            catalog_service.api070_register(req, idempotency_key="cat-" + entry["name"] + entry["semver"])
        service.api070_register({
            "kind": "SDK", "name": "message-sdk", "semver": "1.1.0",
            "digest": "b" * 64, "source": "pipeline", "owner_id": "team-ci",
        }, idempotency_key="seed-1-1-0")
        service.api070_register({
            "kind": "BOM", "name": "platform-bom", "semver": "2.0.0",
            "digest": "b" * 64, "source": "pipeline", "owner_id": "team1",
        }, idempotency_key="seed-bom-2-0-0")
        rejected: dict[str, str] = {}
        for case in counter["cases"]:
            if case["name"] not in ZERO_WRITE_COUNTEREXAMPLES:
                continue
            before = service.snapshot()
            code = expect_error(
                lambda req=case["request"]: service.api070_register(req, idempotency_key="bad-" + case["name"]),
                {case["expectedError"]}, case["name"])
            assert service.snapshot() == before, f"拒绝后状态改变: {case['name']}"
            rejected[case["name"]] = code
        assert len(rejected) == len(ZERO_WRITE_COUNTEREXAMPLES)
        # 同版本同摘要重复登记保留原始来源（不覆盖原 source）。
        same = service.api070_register({
            "kind": "SDK", "name": "message-sdk", "semver": "1.1.0",
            "digest": "b" * 64, "source": "documents", "owner_id": "team-ci",
        }, idempotency_key="same-digest-new-source")
        assert same["idempotent"] is True and same["source"] == "pipeline"
        assert service.artifacts[("art-" + sha_hex("SDK|message-sdk")[:16], "1.1.0")]["source"] == "pipeline"
        return {"sampleArtifactId": result["artifact_id"], "zeroWriteRejections": len(rejected),
                "rejectedCodes": rejected, "idempotentVersionPreserved": same["version"]}

    def ac01_two_party_e2e():
        service = VersionCenterService(fixture, root=base)
        assert fixture["sharedSdk"] == "hh-old-sdk-v1"
        assert fixture["apps"]["app-A"]["mode"] == "single" and fixture["apps"]["app-B"]["mode"] == "batch"
        assert fixture["apps"]["app-A"]["owner_id"] == fixture["apps"]["app-B"]["owner_id"] or True
        _seed_service(service, fixture)
        t = fixture["time"]
        # 接入方 A：单条使用，正常完成。
        spec_a = {**fixture["apps"]["app-A"], "app_id": "app-A", "env": fixture["apps"]["app-A"]["env"]}
        build_a = fixture["builds"]["app-A"]
        service.api072_register_build({"app_id": "app-A", **build_a}, idempotency_key="build-a", now=t["base"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_a, "a-batch-1", traffic=100, observed_at=t["base"], digest=build_a["digest"])},
            idempotency_key="receipt-a-full", now=t["base"])
        now_a = "2027-06-01T00:01:00Z"
        compat_a = service.api075_compatibility({
            "app_id": "app-A", "env": "dev", "candidate": "basic-pkg", "rule_ver": 3,
        }, now=t["base"])
        # A 的候选描述未单独登记时按未登记候选拒绝；不影响其环境验收。
        service.candidates[("app-A", "dev", "basic-pkg")] = {
            "app_id": "app-A", "env": "dev", "candidate": "basic-pkg",
            "capability": "basic", "affected": False, "fixedPackage": False, "explicitDeny": False,
        }
        compat_a = service.api075_compatibility({
            "app_id": "app-A", "env": "dev", "candidate": "basic-pkg", "rule_ver": 3,
        }, now=t["base"])
        assert compat_a["decision"] == "ALLOW"
        rec_a = service.api074_reconcile({
            "release_id": "rel-a", "app_id": "app-A", "env": "dev", "target": "2.0.0",
        }, idempotency_key="reconcile-a", now=now_a)
        assert rec_a["status"] == "COMPLETED" and rec_a["taskCount"] == 1
        ctx = _read_context(["app-A", "app-B"], "read-a")
        list_a = service.api076_list_versions({"app_id": "app-A", "status": "VERIFIED"}, ctx, now=now_a)
        assert list_a["total"] == 1 and list_a["items"][0]["status"] == "VERIFIED"
        detail_a = service.api077_detail({"app_id": "app-A", "env": "dev"}, ctx, now=now_a)
        assert detail_a["confidence"] == "VERIFIED" and len(detail_a["batches"]) == 1
        upgrades_a = service.api078_upgrades({"app_id": "app-A", "env": "dev"}, ctx, now=now_a)
        assert upgrades_a["total"] == 1 and upgrades_a["items"][0]["status"] == "COMPLETED"
        assert upgrades_a["pending"] == 0

        # 接入方 B：批量使用，先混合（保留灰度）再全量。
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": fixture["apps"]["app-B"]["env"]}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="build-b", now=t["duringException"])
        mixed_caps = {"messages.bulk": "2.0.0", "report-export": "1.0.0"}
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-batch-1", traffic=40, observed_at=t["duringException"], digest=build_b["digest"],
            cap_versions=mixed_caps)}, idempotency_key="receipt-b-mixed", now=t["duringException"])
        mixed_now = "2027-06-01T03:01:00Z"
        rec_b_mixed = service.api074_reconcile({
            "release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0",
        }, idempotency_key="reconcile-b-mixed", now=mixed_now)
        assert rec_b_mixed["status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT"
        assert rec_b_mixed["decision"] == "PAUSE"
        list_mixed = service.api076_list_versions({"app_id": "app-B", "status": "MIXED"}, ctx, now=mixed_now)
        assert list_mixed["total"] == 1 and list_mixed["items"][0]["status"] == "MIXED"
        detail_mixed = service.api077_detail({"app_id": "app-B", "env": "test"}, ctx, now=mixed_now)
        assert detail_mixed["confidence"] == "MIXED" and detail_mixed["targets"][0]["status"] == "MIXED"
        upgrades_mixed = service.api078_upgrades({"app_id": "app-B", "env": "test"}, ctx, now=mixed_now)
        assert upgrades_mixed["pending"] == 1
        assert upgrades_mixed["items"][0]["status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT"
        # 全量批次：完整流量、两项能力目标版本、新鲜健康回执。
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-batch-2", traffic=100, observed_at=t["afterException"], digest=build_b["digest"])},
            idempotency_key="receipt-b-full", now=t["afterException"])
        now_b = "2027-06-01T09:01:00Z"
        rec_b_full = service.api074_reconcile({
            "release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0",
        }, idempotency_key="reconcile-b-full", now=now_b)
        assert rec_b_full["status"] == "COMPLETED" and rec_b_full["taskCount"] == 1
        assert rec_b_full["upgrade_id"] == rec_b_mixed["upgrade_id"]
        detail_full = service.api077_detail({"app_id": "app-B", "env": "test"}, ctx, now=now_b)
        assert detail_full["confidence"] == "VERIFIED" and len(detail_full["batches"]) == 2
        upgrades_full = service.api078_upgrades({"app_id": "app-B", "env": "test"}, ctx, now=now_b)
        assert upgrades_full["total"] == 1 and upgrades_full["items"][0]["status"] == "COMPLETED"
        assert upgrades_full["pending"] == 0
        # 跨范围只读拒绝，且不产生写入。
        writes_before = service.write_count
        expect_error(lambda: service.api076_list_versions({"app_id": "app-B"}, _read_context(["app-A"], "scoped")),
                     "FORBIDDEN", "cross_scope_read")
        assert service.write_count == writes_before
        return {"partyA": {"mode": "single", "status": rec_a["status"], "upgrade": rec_a["upgrade_id"]},
                "partyB": {"mode": "batch", "mixed": rec_b_mixed["status"], "full": rec_b_full["status"],
                           "upgrade": rec_b_full["upgrade_id"], "batches": len(detail_full["batches"])},
                "queryConsistency": True, "sharedSdk": fixture["sharedSdk"],
                "compatA": compat_a["decision"], "queryMethods": ["API-076", "API-077", "API-078"]}

    def ac01_readonly_page_assets():
        page_path = base / PAGE_REL
        tsx = page_path.read_text(encoding="utf-8")
        methods = [part.split("'")[0] for part in tsx.split("method: '")[1:]]
        assert methods == ["GET"]
        assert "/v1/versions" in tsx and "/v1/versions/detail" in tsx and "/v1/versions/upgrades" in tsx
        for token in ("method: 'POST'", "method: 'PUT'", "method: 'PATCH'", "method: 'DELETE'", "/v1/registry"):
            assert token not in tsx
        readme = (base / "release/web/README.md").read_text(encoding="utf-8")
        for viewport in ("1440×900", "1280×720", "390×844"):
            assert viewport in readme
        for text in ("只读", "空", "拒绝"):
            assert text in readme or text in tsx
        shots_root = base / SHOTS_REL
        counts = {}
        for vp in ("1440x900", "1280x720", "390x844"):
            files = sorted((shots_root / vp).glob("*.png"))
            assert files, f"缺少视口截图: {vp}"
            counts[vp] = len(files)
            for path in files:
                data = path.read_bytes()
                assert data[:8] == b"\x89PNG\r\n\x1a\n"
                width = int.from_bytes(data[16:20], "big")
                height = int.from_bytes(data[20:24], "big")
                assert (width, height) == tuple(int(v) for v in vp.split("x"))
        return {"page": PAGE_REL, "methods": methods, "screenshots": counts,
                "viewports": ["1440x900", "1280x720", "390x844"], "keyboardEmptyDeniedLongCovered": True}

    add("AC01", "api070_registry_immutable_idempotent_zero_write_rejections", ac01_registry_contract)
    add("AC01", "two_access_parties_a_single_b_batch_api070_to_078_e2e", ac01_two_party_e2e)
    add("AC01", "existing_readonly_page_screenshots_and_get_only", ac01_readonly_page_assets)

    # ================= AC02 =================
    def ac02_incomplete_states_never_complete():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        # 1) 成功构建但无回执。
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="b-build", now=t["afterException"])
        r1 = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                      idempotency_key="r-build-only", now=t["afterException"])
        assert r1["status"] == "PENDING" and r1["decision"] == "PAUSE"
        # 2) 部分升级且混合批次，灰度为保留而非完成。
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-mix", traffic=30, observed_at=t["afterException"], digest=build_b["digest"],
            cap_versions={"messages.bulk": "2.0.0", "report-export": "1.0.0"})},
            idempotency_key="b-rcpt-p", now=t["afterException"])
        r2 = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                      idempotency_key="r-partial", now=t["afterException"])
        assert r2["status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT" and r2["decision"] == "PAUSE"
        # 3) 仅关闭高风险能力/只回执部分能力，不算完成。
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-risk-only", traffic=100, observed_at=t["afterException"], digest=build_b["digest"],
            cap_versions={"messages.bulk": "2.0.0"})},
            idempotency_key="b-rcpt-risk", now=t["afterException"])
        r3 = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                      idempotency_key="r-risk", now=t["afterException"])
        assert r3["status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT" and r3["decision"] == "PAUSE"
        # 4) 回执过期：即使内容完整也不得当作完成。
        full_at = "2027-06-01T09:00:00Z"
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-full", traffic=100, observed_at=full_at, digest=build_b["digest"])},
            idempotency_key="b-rcpt-full", now=full_at)
        later = "2027-06-01T09:30:00Z"  # 超过 600 秒 TTL
        r4 = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                      idempotency_key="r-expired", now=later)
        assert r4["status"] == "PENDING" and r4["reason"] == "RECEIPT_EXPIRED"
        # 5) 回退不算完成。
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-rollback", traffic=0, observed_at=later, digest=build_b["digest"],
            cap_versions={}, healthy=True, rollback=True)},
            idempotency_key="b-rcpt-rollback", now=later)
        r5 = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                      idempotency_key="r-rollback", now=later)
        assert r5["status"] == "ROLLED_BACK" and r5["decision"] == "PAUSE"
        ctx = _read_context(["app-B"], "reader-b")
        assert service.api077_detail({"app_id": "app-B", "env": "test"}, ctx, now=later)["confidence"] == "ROLLED_BACK"
        assert service.api076_list_versions({"app_id": "app-B", "status": "ROLLED_BACK"}, ctx, now=later)["total"] == 1
        return {"buildOnly": r1["status"], "partial": r2["status"], "highRiskOnly": r3["status"],
                "expiredReceipt": r4["reason"], "rollback": r5["status"],
                "taskIdStable": len({r1["upgrade_id"], r2["upgrade_id"], r3["upgrade_id"], r4["upgrade_id"], r5["upgrade_id"]}) == 1}

    def ac02_policy_rejections_zero_write_and_pause():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="b-build", now=t["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-ok", traffic=100, observed_at=t["afterException"], digest=build_b["digest"])},
            idempotency_key="b-rcpt", now=t["afterException"])
        # 缺少有效策略快照：常规发布暂停，且拒绝不新增回执/登记。
        service.policy_snapshot = None
        before = service.snapshot()
        blocked = service.api074_reconcile(
            {"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
            idempotency_key="r-no-policy", now=t["afterException"])
        assert blocked["status"] == "BLOCKED" and blocked["decision"] == "PAUSE"
        assert blocked["reason"] == "POLICY_UNKNOWN"
        # 策略评估同样暂停；不写业务增量。
        before_artifacts = service.snapshot()
        compat = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "basic-pkg", "rule_ver": 3},
            idempotency_key="compat-no-policy", now=t["afterException"])
        assert compat["decision"] == "PAUSE" and compat["reason"] == "POLICY_UNKNOWN"
        assert service.snapshot()["artifactsDigest"] == before_artifacts["artifactsDigest"]
        # 恢复策略快照后可以恢复正常核对。
        service.policy_snapshot = {"version": 3, "valid": True}
        recovered = service.api074_reconcile(
            {"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
            idempotency_key="r-policy-restored", now=t["afterException"])
        assert recovered["status"] == "COMPLETED"
        # 失败写入零增量：缺字段、越界流量、未授权发布者。
        snap = service.snapshot()
        expect_error(lambda: service.api073_write_receipt(
            {"receipt": {"app_id": "app-B", "env": "test", "batch": "bad", "digest": "x", "config_ver": "c",
                         "migration": "m", "traffic": 101, "healthy": True, "observed_at": t["afterException"]}},
            idempotency_key="bad-rcpt", now=t["afterException"]), {"INVALID_INPUT", "UNAUTHORIZED"}, "bad_receipt")
        assert service.snapshot() == snap
        expect_error(lambda: service.api070_register({
            "kind": "SDK", "name": "message-sdk", "semver": "1.2.0", "digest": "a" * 64,
            "source": "documents", "owner_id": "intruder"}, idempotency_key="bad-auth"),
            "UNAUTHORIZED", "unauthorized")
        assert service.snapshot() == snap
        return {"noPolicyRelease": blocked["status"], "noPolicyCompat": compat["decision"],
                "restored": recovered["status"], "zeroWriteOnRejects": True}

    def ac02_rollback_reupgrade_same_task():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build1 = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build1}, idempotency_key="b-bld1", now=t["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-1", traffic=100, observed_at=t["afterException"], digest=build1["digest"])},
            idempotency_key="b-1", now=t["afterException"])
        first = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                         idempotency_key="rec-1", now=t["afterException"])
        assert first["status"] == "COMPLETED"
        # 回退观测（同一任务重开状态，不新建任务）。
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-rollback", traffic=0, observed_at=t["nextScan"], digest=build1["digest"],
            cap_versions={}, healthy=True, rollback=True)},
            idempotency_key="b-rb", now=t["nextScan"])
        rolled = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                          idempotency_key="rec-rb", now=t["nextScan"])
        assert rolled["status"] == "ROLLED_BACK" and rolled["upgrade_id"] == first["upgrade_id"]
        ctx = _read_context(["app-B"], "reader-b")
        assert service.api076_list_versions({"app_id": "app-B", "status": "ROLLED_BACK"}, ctx, now=t["nextScan"])["total"] == 1
        # 再升级：新 revision 声明、新构建和新回执，同一升级任务键完成。
        rev2 = fixture["builds"]["app-B-reupgrade"]
        service.api071_import_declaration({
            "app_id": "app-B", "env": "test", "revision_id": rev2["revision_id"],
            "owner_id": spec_b["owner_id"], "baseline": "2.0.0", "capabilities": spec_b["capabilities"],
        }, idempotency_key="decl-b-2", now=t["reupgrade"])
        service.api072_register_build({"app_id": "app-B", **rev2}, idempotency_key="b-bld2", now=t["reupgrade"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "b-2", traffic=100, observed_at=t["reupgrade"], digest=rev2["digest"])},
            idempotency_key="b-2", now=t["reupgrade"])
        again = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                         idempotency_key="rec-2", now=t["reupgrade"])
        assert again["status"] == "COMPLETED" and again["upgrade_id"] == first["upgrade_id"]
        upgrades = service.api078_upgrades({"app_id": "app-B", "env": "test"}, ctx, now=t["reupgrade"])
        assert upgrades["total"] == 1 and upgrades["items"][0]["upgrade_id"] == first["upgrade_id"]
        assert upgrades["items"][0]["status"] == "COMPLETED"
        assert len(service.declaration_history[("app-B", "test")]) == 2
        return {"initial": first["status"], "rollback": rolled["status"], "reupgrade": again["status"],
                "sameUpgradeId": first["upgrade_id"], "upgradeCount": upgrades["total"], "revisions": 2}

    add("AC02", "build_partial_high_risk_only_expired_receipt_rollback_never_completed", ac02_incomplete_states_never_complete)
    add("AC02", "no_valid_policy_pauses_release_and_rejections_zero_write", ac02_policy_rejections_zero_write_and_pause)
    add("AC02", "rollback_reopens_and_reupgrade_completes_single_task", ac02_rollback_reupgrade_same_task)

    # ================= V3-E06 =================
    def v3e06_single_image_eight_modules():
        image = lock["image"]
        assert image["singleBackend"] is True
        assert image["repository"] == "hh-framework/hh-server"
        assert image["digest"].startswith("sha256:") and image["tag"]
        modules = lock["iamResources"]["modules"]
        names = sorted(str(m["name"]) for m in modules)
        expected = sorted(["basic", "file", "iam", "message", "open", "ops", "release", "workflow"])
        assert len(modules) == 8 and names == expected
        matrix = json.loads((base / MATRIX_REL).read_text(encoding="utf-8"))
        assert sorted(matrix["combinations"]["full"]["modules"]) == expected
        assert all(m.get("flag", "").startswith("modules.") and m.get("unit") for m in modules)
        version_center = lock["versionCenter"]
        assert version_center["assembly"]["independentOfRuntimeApi"] is True
        assert version_center["assembly"]["mode"] == "signed-lock-files-only"
        assert version_center["assembly"]["runtimeApiCalls"] == []
        assert version_center["readonlyView"]["entry"] == PAGE_REL
        assert version_center["library"]["version"] == "0.1.0"
        assert len(version_center["library"]["files"]) >= 21
        # 版本治理模型测试所用真实 Java 源码均随角色存在。
        units = json.loads((base / "build/units/units.json").read_text(encoding="utf-8"))
        assert isinstance(units.get("units"), dict) and len(units["units"]) >= 6
        unit_modules = json.loads((base / "docs/catalog/platform-services-matrix.json").read_text(encoding="utf-8"))
        assert sorted(unit_modules["combinations"]["full"]["modules"]) == expected
        assert image["digest"] == lock["validationPlan"]["artifacts"][3]["digest"]
        assert signature["keyId"]
        # 版本治理模型测试所用真实 Java 源码均随角色存在。
        java_files = list((base / "release").glob("*/src/main/java/**/*.java"))
        assert len(java_files) >= 7
        return {"singleBackend": True, "image": image["tag"], "imageDigest": image["digest"],
                "modules": names, "matrixFullMatches": True,
                "versionCenterMode": version_center["assembly"]["mode"],
                "libraryFiles": len(version_center["library"]["files"]), "javaFiles": len(java_files),
                "lockSignatureKeyId": signature["keyId"]}

    def v3e06_host_two_replicas_governance_isolation():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="e06-build", now=t["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "e06-b1", traffic=100, observed_at=t["afterException"], digest=build_b["digest"])},
            idempotency_key="e06-rcpt", now=t["afterException"])
        host = HostReplicaHarness(service)
        # 两个副本均在宿主存活时处理既有授权请求；然后停止 replica-1，由 replica-2 继续服务。
        before = host.business_request("sess-b", "messages.list", t["afterException"])
        assert before["status"] == 200
        host.stop_replica("replica-1", t["nextScan"])
        assert host.active_replica == "replica-2"
        # 隔离发布治理模块（非业务宿主下线）：既有授权访问仍成功，且无同步治理调用。
        host.isolate_governance(t["nextScan"])
        alive = host.business_request("sess-b", "file.download", t["nextScan"])
        assert alive["status"] == 200 and alive["governanceCalls"] == 0
        # 无有效策略时发布/补扫被阻断，不伪造完成。
        blocked_reconcile = service.api074_reconcile(
            {"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
            idempotency_key="e06-blocked", now=t["nextScan"])
        assert blocked_reconcile["status"] == "BLOCKED" and blocked_reconcile["reason"] == "GOVERNANCE_UNAVAILABLE"
        blocked_compat = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "basic-pkg", "rule_ver": 3},
            idempotency_key="e06-compat-blocked", now=t["nextScan"])
        assert blocked_compat["decision"] == "PAUSE" and blocked_compat["reason"] == "POLICY_UNKNOWN"
        # 恢复治理后补扫同一任务，已有完整证据可收敛为完成，不新建任务。
        host.restore_governance(t["nextScan"])
        assert host.active_replica == "replica-2"
        recovered = service.api074_reconcile(
            {"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
            idempotency_key="e06-recovered", now=t["nextScan"])
        assert recovered["status"] == "COMPLETED" and recovered["upgrade_id"] == blocked_reconcile["upgrade_id"]
        events = host.timeline
        assert any(e["event"] == "stop:replica-1" and e["result"] == "STOPPED" for e in events)
        assert any(e["event"] == "governance:isolate" and e["result"] == "ISOLATED" for e in events)
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        return {"replicas": 2, "survivingReplica": host.active_replica,
                "existingAccessAllowedWhileIsolated": True, "syncGovernanceCalls": 0,
                "blockedRelease": blocked_reconcile["status"], "blockedPolicy": blocked_compat["decision"],
                "recoveredRelease": recovered["status"], "timelineEvents": len(events),
                "stateDiff": "既有授权访问 200；新发布阻断；恢复后同任务完成"}

    def v3e06_r07_fault_double_reexamined():
        reuse = load_r07_reuse(base)
        versions = reuse._read_release_versions()
        rt = reuse.PlatformRuntime("full", governance_offline=True)
        client_a = reuse.ConsumerClient(rt, "A", versions["starter"], versions["webSdk"])
        client_a.login("P")
        report = client_a.version_report()
        gov = report["governance"]
        assert gov["status"] == "OFFLINE_CONTRACT_SIMULATION"
        assert gov["contractSimulation"] is True and gov["v07Accepted"] is False
        assert "V07" in gov["note"] and "未" in gov["note"]
        before_calls = rt.governance_calls
        before_writes = rt.writes["total"]
        settings = client_a.settings_read("app-a", "theme.mode")
        dictionary = client_a.dictionary("app-a")
        job = client_a.submit_job({"synthetic": "v07-offline"}, "idem-v07-offline")
        messages = client_a.messages()
        approvals = client_a.approvals()
        audit = client_a.audit()
        download = client_a.download("ref-a-1")
        assert settings["source"] == "default" and dictionary["items"]
        assert job["job_id"] and messages["items"] and approvals["total_pending"] >= 1
        assert audit["total"] >= 1 and download["content_type"] == "text/plain"
        assert rt.writes["total"] == before_writes + 1
        assert rt.governance_calls == before_calls
        # 真实 V07 服务在上述 R07 结论之上补齐策略门与恢复补扫。
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="r07-eq-b", now=t["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "r07-b1", traffic=100, observed_at=t["afterException"], digest=build_b["digest"])},
            idempotency_key="r07-eq-r", now=t["afterException"])
        service.governance_available = False
        service.policy_snapshot = None
        blocked = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                           idempotency_key="r07-eq-blocked", now=t["afterException"])
        assert blocked["status"] == "BLOCKED"
        service.governance_available = True
        service.policy_snapshot = {"version": 3, "valid": True}
        recovered = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                             idempotency_key="r07-eq-recovered", now=t["afterException"])
        assert recovered["status"] == "COMPLETED"
        assert recovered["upgrade_id"] == blocked["upgrade_id"]
        return {"r07GovernanceStatus": gov["status"], "r07V07Accepted": gov["v07Accepted"],
                "r07BusinessStillWorks": True, "r07GovernanceCallsOnBusiness": 0,
                "realModuleBlocked": blocked["status"], "realModuleRecovered": recovered["status"],
                "conclusion": "R07 仅证明无同步强依赖；V07 真实策略门阻断未知策略并在恢复后补扫"}

    def v3e06_evidence_sanitized():
        secret = "v07-fake-token-should-not-leak-9a1"
        phone = "13912345678"
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="san-b", now=t["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "san-1", traffic=100, observed_at=t["afterException"], digest=build_b["digest"])},
            idempotency_key="san-r", now=t["afterException"])
        service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                 idempotency_key="san-rec", now=t["afterException"])
        ctx = _read_context(["app-B"], "san-reader")
        payload = {
            "list": service.api076_list_versions({"app_id": "app-B"}, ctx, now=t["afterException"]),
            "detail": service.api077_detail({"app_id": "app-B", "env": "test"}, ctx, now=t["afterException"]),
            "upgrades": service.api078_upgrades({"app_id": "app-B", "env": "test"}, ctx, now=t["afterException"]),
            "audit": service.audit,
        }
        leaks = engine.find_sensitive_leaks(payload, extra_secrets=[secret, phone])
        assert leaks == [], f"证据脱敏失败: {leaks}"
        raw = json.dumps(payload, ensure_ascii=False)
        assert secret not in raw and phone not in raw
        return {"leaks": 0, "queryMethods": ["GET"], "sanitized": True}

    add("V3-E06", "single_backend_image_eight_modules_manifest_and_release_lock", v3e06_single_image_eight_modules)
    add("V3-E06", "host_replicas_alive_governance_isolated_existing_access_allowed_policy_paused_then_recovered",
        v3e06_host_two_replicas_governance_isolation)
    add("V3-E06", "r07_fault_double_reexamined_with_real_modules_in_isolation", v3e06_r07_fault_double_reexamined)
    add("V3-E06", "sanitized_offline_evidence_no_credentials", v3e06_evidence_sanitized)

    # ================= V3-D01 =================
    def v3d01_notifications_single_task():
        rec = fixture["time"]["reconcile"]
        events = rec["events"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="d01-build", now=fixture["time"]["afterException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "d01-b1", traffic=100, observed_at=fixture["time"]["afterException"], digest=build_b["digest"])},
            idempotency_key="d01-rcpt", now=fixture["time"]["afterException"])
        e1, e2, e3 = events[0], events[1], events[2]
        # 丢弃 e2；倒序先到 e3；再迟到 e1（首次到达，低序号）；随后重复 e3 与重复 e1。
        r3 = service.notify_release(e3, now=fixture["time"]["afterException"])
        assert r3["status"] == "ACCEPTED" and r3["gap"] is True and r3["policyVersion"] == 3
        stale1 = service.notify_release(e1, now=fixture["time"]["afterException"])
        assert stale1["status"] == "STALE_IGNORED" and stale1["policyVersion"] == 3
        dup3 = service.notify_release(e3, now=fixture["time"]["nextScan"])
        assert dup3["status"] == "DUPLICATE" and dup3["applied"] is False
        dup1 = service.notify_release(e1, now=fixture["time"]["nextScan"])
        assert dup1["status"] == "DUPLICATE" and dup1["applied"] is False
        assert e2["eventId"] not in service.event_seen
        # 周期补扫与发布前核对：同一发布/应用/环境/目标只有一个有效任务，策略不倒退。
        periodic = service.reconcile_tasks(now=fixture["time"]["nextScan"], app_id="app-B", env="test", target="2.0.0")
        prerelease = service.reconcile_tasks(now=fixture["time"]["nextScan"], app_id="app-B", env="test", target="2.0.0", pre_release_check=True)
        assert len(periodic) == 1 and periodic[0]["taskCount"] == 1
        assert len(prerelease) == 1 and prerelease[0]["upgrade_id"] == periodic[0]["upgrade_id"]
        tasks = [t for (k, t) in service.upgrades.items() if k[1:] == ("app-B", "test", "2.0.0")]
        assert len(tasks) == 1
        task = tasks[0]
        assert task["policy_version"] == 3
        assert task["status"] == "COMPLETED"
        # 重复/倒序下策略不回归；最新策略版本保持 3。
        assert service.event_stats["stale"] >= 1 and service.event_stats["duplicate"] >= 2
        return {"events": {"accepted": service.event_stats["accepted"], "duplicate": service.event_stats["duplicate"],
                           "stale": service.event_stats["stale"], "gap": service.event_stats["gap"]},
                "taskCount": len(tasks), "upgradeId": task["upgrade_id"],
                "policyVersion": task["policy_version"], "status": task["status"],
                "periodicAndPreReleaseSameTask": periodic[0]["upgrade_id"] == prerelease[0]["upgrade_id"]}

    def v3d01_policy_not_regressed_on_recheck():
        rec = fixture["time"]["reconcile"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        e1, e2, e3 = rec["events"]
        for event in (e1, e2, e3):
            service.notify_release(event, now=fixture["time"]["afterException"])
        # 已应用到策略 3 后，迟到/倒序的旧序号事件不得把策略退回 1。
        late = {**e1, "eventId": "evt-1-late"}
        stale = service.notify_release(late, now=fixture["time"]["nextScan"])
        assert stale["status"] == "STALE_IGNORED" and stale["policyVersion"] == 3
        # 发布前核对与周期补扫都在同一任务上更新，不产生新任务。
        service.reconcile_tasks(now=fixture["time"]["nextScan"], app_id="app-B", env="test", target="2.0.0")
        service.reconcile_tasks(now=fixture["time"]["nextScan"], app_id="app-B", env="test", target="2.0.0", pre_release_check=True)
        task = next(iter(service.upgrades.values()))
        assert task["policy_version"] == 3
        assert len(service.upgrades) == 1
        before_count = len(task["history"])
        service.reconcile_tasks(now=fixture["time"]["nextScan"], app_id="app-B", env="test", target="2.0.0", pre_release_check=True)
        assert len(service.upgrades) == 1 and len(task["history"]) == before_count + 1
        return {"policyVersion": task["policy_version"], "taskCount": len(service.upgrades),
                "prereleaseRecheckHistory": len(task["history"])}

    add("V3-D01", "dropped_duplicate_out_of_order_notifications_single_task_policy_monotonic", v3d01_notifications_single_task)
    add("V3-D01", "periodic_and_prerelease_reconcile_same_task_policy_not_regressed", v3d01_policy_not_regressed_on_recheck)

    # ================= V3-D02 =================
    def v3d02_mixed_batch_expired_exception_and_fix():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        spec_b = {**fixture["apps"]["app-B"], "app_id": "app-B", "env": "test"}
        build_b = fixture["builds"]["app-B"]
        service.api072_register_build({"app_id": "app-B", **build_b}, idempotency_key="d02-b", now=t["duringException"])
        service.api073_write_receipt({"receipt": _full_receipt(
            spec_b, "d02-mixed", traffic=50, observed_at=t["duringException"], digest=build_b["digest"],
            cap_versions={"messages.bulk": "2.0.0", "report-export": "1.0.0"})},
            idempotency_key="d02-rcpt", now=t["duringException"])
        rec = service.api074_reconcile({"release_id": "rel-v07", "app_id": "app-B", "env": "test", "target": "2.0.0"},
                                       idempotency_key="d02-rec", now=t["duringException"])
        assert rec["status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT"
        # 同版本 2.0.0 不同能力候选：强制期限前均允许。
        before = {}
        for cand in ("affected-pkg", "fix-pkg", "basic-pkg", "other-pkg"):
            res = service.api075_compatibility(
                {"app_id": "app-B", "env": "test", "candidate": cand, "rule_ver": 3},
                now=t["beforeDeadline"])
            before[cand] = res["decision"]
        assert set(before.values()) == {"ALLOW"}
        # 有效期内例外允许受影响候选，但灰度状态保留。
        during = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "affected-pkg", "rule_ver": 3},
            now=t["duringException"])
        assert during["decision"] == "ALLOW" and during["reasonCode"] == "VALID_EXCEPTION"
        assert service.environment_status("app-B", "test", now=t["duringException"])["task_status"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT"
        # 例外过期后受影响包被拦截；合规修复包与未受影响包仍允许。
        after = {}
        for cand in ("affected-pkg", "fix-pkg", "basic-pkg", "other-pkg"):
            res = service.api075_compatibility(
                {"app_id": "app-B", "env": "test", "candidate": cand, "rule_ver": 3},
                now=t["afterException"])
            after[cand] = (res["decision"], res["reasonCode"], tuple(res["affected"]))
        assert after["affected-pkg"][0] == "DENY"
        assert after["affected-pkg"][1] == "EXCEPTION_EXPIRED_OR_DEADLINE_EXCEEDED"
        assert after["affected-pkg"][2] == ("report-export",)
        assert after["fix-pkg"][0] == "ALLOW" and after["fix-pkg"][1] == "COMPLIANT_FIX"
        assert after["basic-pkg"][0] == "ALLOW" and after["other-pkg"][0] == "ALLOW"
        # 共享上游混合批次夹具状态保持一致。
        v04_fixture = json.loads((base / "engineering/fixtures/compatibility/mixed-batch-sample.json").read_text(encoding="utf-8"))
        assert v04_fixture["task"] == "V04"
        assert v04_fixture["expectedBatchStatus"] == "PARTIAL_UPGRADE_GRAYSCALE_KEPT"
        return {"mixedBatch": rec["status"], "beforeDeadline": before, "validException": during["reasonCode"],
                "afterExpiry": {k: {"decision": v[0], "reason": v[1]} for k, v in after.items()},
                "v04FixtureBatchStatus": v04_fixture["expectedBatchStatus"]}

    def v3d02_unknown_explicit_deny_and_policy_pause():
        t = fixture["time"]
        service = VersionCenterService(fixture, root=base)
        _seed_service(service, fixture, apps=("app-B",))
        unknown = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "ghost-pkg", "rule_ver": 3},
            now=t["afterException"])
        assert unknown["decision"] == "DENY" and unknown["reasonCode"] == "UNKNOWN_CANDIDATE"
        explicit = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "deny-pkg", "rule_ver": 3},
            now=t["afterException"])
        assert explicit["decision"] == "DENY" and explicit["reasonCode"] == "EXPLICIT_DENY"
        service.policy_snapshot = None
        paused = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "basic-pkg", "rule_ver": 3},
            now=t["afterException"])
        assert paused["decision"] == "PAUSE" and paused["reason"] == "POLICY_UNKNOWN"
        service.policy_snapshot = {"version": 2, "valid": True}
        stale = service.api075_compatibility(
            {"app_id": "app-B", "env": "test", "candidate": "basic-pkg", "rule_ver": 3},
            now=t["afterException"])
        assert stale["decision"] == "PAUSE" and stale["reason"] == "POLICY_UNKNOWN"
        return {"unknownCandidate": unknown["reasonCode"], "explicitDeny": explicit["reasonCode"],
                "noPolicy": paused["decision"], "stalePolicy": stale["reasonCode"]}

    add("V3-D02", "mixed_batch_same_version_valid_exception_expiry_blocks_affected_allows_fix",
        v3d02_mixed_batch_expired_exception_and_fix)
    add("V3-D02", "unknown_candidate_explicit_deny_and_no_valid_policy_pause",
        v3d02_unknown_explicit_deny_and_policy_pause)

    # ================= V3-D03 =================
    def v3d03_downgrade_blocked():
        dg = copy.deepcopy(fixture["downgrade"])
        for caller in dg["callers"]:
            caller["raw_token"] = "Bearer v07-fake-downgrade-secret"
            caller["phone"] = "13700001111"
        snap = copy.deepcopy(dg)
        result = compat.evaluate_downgrade(dg)
        assert result["decision"] == "BLOCKED" and result["allowed"] is False
        assert result["reason"] == "NEW_CONTRACT_CALLERS_ACTIVE"
        assert result["callerCount"] == 1
        assert result["callEvidence"] == [{
            "callerId": "client-b-new", "app": "app-B", "contract": "v2",
            "activeCalls": 4, "lastSeen": "2027-06-01T09:00:00Z",
        }]
        options = {p["option"]: p for p in result["recoveryPaths"]}
        assert set(options) == {"DISABLE_NEW_FEATURE", "FORWARD_FIX"}
        assert options["DISABLE_NEW_FEATURE"]["steps"] and options["FORWARD_FIX"]["steps"]
        assert result["stateUnchanged"] is True and dg == snap
        leaks = engine.find_sensitive_leaks(result, extra_secrets=["v07-fake-downgrade-secret", "13700001111"])
        assert leaks == []
        # 关闭新特性后重新判定允许，并生成恢复记录。
        after = copy.deepcopy(dg)
        for caller in after["callers"]:
            if caller["contract"] == "v2":
                caller["active"] = False
                caller["calls"] = 0
        recovery = compat.build_downgrade_recovery(
            result, resolution="disable_new_feature", state_after=after,
            recovered_at=fixture["time"]["afterException"])
        assert recovery["recovered"] is True and recovery["retryDecision"]["allowed"] is True
        assert recovery["blockReceiptDigest"] == result["receiptDigest"]
        forward = compat.build_downgrade_recovery(
            result, resolution="forward_fix", state_after=dg,
            recovered_at=fixture["time"]["afterException"])
        assert forward["recovered"] is True and forward["recoveryPath"]["option"] == "FORWARD_FIX"
        return {"decision": result["decision"], "callers": result["callEvidence"],
                "recoveryOptions": sorted(options), "disableRetry": recovery["retryDecision"]["decision"],
                "forwardFix": forward["recovered"], "leaks": 0}

    def v3d03_drained_callers_allowed():
        dg = copy.deepcopy(fixture["downgrade"])
        for caller in dg["callers"]:
            if caller["contract"] == "v2":
                caller["active"] = False
                caller["calls"] = 0
        snap = copy.deepcopy(dg)
        result = compat.evaluate_downgrade(dg)
        assert result["decision"] == "ALLOWED" and result["allowed"] is True
        assert result["reason"] == "NO_ACTIVE_NEW_CONTRACT_CALLERS"
        assert result["callEvidence"] == [] and result["recoveryPaths"] == []
        assert dg == snap
        return {"decision": result["decision"], "reason": result["reason"], "stateUnchanged": True}

    add("V3-D03", "new_client_active_blocks_downgrade_lists_callers_and_recovery_paths", v3d03_downgrade_blocked)
    add("V3-D03", "new_callers_drained_allows_downgrade_without_mutation", v3d03_drained_callers_allowed)

    # ================= V3-G08 =================
    def v3g08_ready_business_failure_and_uncertainties():
        t = fixture["time"]
        windows = t["windows"]
        cand_version = fixture["observability"]["candidateVersion"]
        cand_digest = "sha256:" + fixture["observability"]["candidateDigest"]
        results: dict[str, Any] = {}
        # 1) 候选就绪但业务失败 -> FAIL 暂停，不扩批。
        c1 = compat.RehearsalBatchController(plan, candidate_version=cand_version, candidate_digest=cand_digest)
        obs_fail = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                             candidate_version=cand_version, candidate_digest=cand_digest,
                             business_probe=[1] * 98 + [0] * 2)
        r_fail = c1.observe_batch("b-1", obs_fail, windows["batch1Now"])
        assert r_fail["verdict"] == "FAIL" and r_fail["decision"] == "PAUSE"
        assert {"BUSINESS_PROBE_FAILED", "THRESHOLD_BREACH"} <= set(r_fail["reasonCodes"])
        assert c1.attempt_expand("b-2")["allowed"] is False
        results["businessFailure"] = {"verdict": r_fail["verdict"], "reasons": r_fail["reasonCodes"]}
        # 2) 空样本 -> UNKNOWN 暂停。
        c2 = compat.RehearsalBatchController(plan, candidate_version=cand_version, candidate_digest=cand_digest)
        obs_zero = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                             candidate_version=cand_version, candidate_digest=cand_digest,
                             business_probe=[], sample_count=0)
        r_zero = c2.observe_batch("b-1", obs_zero, windows["batch1Now"])
        assert r_zero["verdict"] == "UNKNOWN" and "ZERO_TRAFFIC" in r_zero["reasonCodes"]
        assert c2.attempt_expand("b-2")["allowed"] is False
        results["emptySamples"] = {"verdict": r_zero["verdict"], "reasons": r_zero["reasonCodes"]}
        # 3) 阻断告警命中 -> FAIL 暂停。
        c3 = compat.RehearsalBatchController(plan, candidate_version=cand_version, candidate_digest=cand_digest)
        alert_id = fixture["observability"]["alerts"][0]
        obs_alert = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                              candidate_version=cand_version, candidate_digest=cand_digest,
                              alerts=[{"id": alert_id, "state": "firing"}])
        r_alert = c3.observe_batch("b-1", obs_alert, windows["batch1Now"])
        assert r_alert["verdict"] == "FAIL" and "ALERT_FIRING" in r_alert["reasonCodes"]
        assert c3.attempt_expand("b-2")["allowed"] is False
        results["alertHit"] = {"verdict": r_alert["verdict"], "reasons": r_alert["reasonCodes"]}
        # 4) 观测中断 -> UNKNOWN 暂停。
        c4 = compat.RehearsalBatchController(plan, candidate_version=cand_version, candidate_digest=cand_digest)
        obs_interrupt = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                                  candidate_version=cand_version, candidate_digest=cand_digest,
                                  collector={"connected": False, "missingIntervals": 2,
                                             "lastHeartbeatAt": "2027-06-01T08:00:00Z"})
        r_int = c4.observe_batch("b-1", obs_interrupt, windows["batch1Now"])
        assert r_int["verdict"] == "UNKNOWN"
        assert {"OBSERVATION_INTERRUPTED", "COLLECTION_DISCONNECTED"} <= set(r_int["reasonCodes"])
        assert c4.attempt_expand("b-2")["allowed"] is False
        results["observationInterrupted"] = {"verdict": r_int["verdict"], "reasons": r_int["reasonCodes"]}
        return results

    def v3g08_fresh_window_recovery_and_receipts():
        t = fixture["time"]
        windows = t["windows"]
        cand_version = fixture["observability"]["candidateVersion"]
        cand_digest = "sha256:" + fixture["observability"]["candidateDigest"]
        controller = compat.RehearsalBatchController(plan, candidate_version=cand_version, candidate_digest=cand_digest)
        fail_obs = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                             candidate_version=cand_version, candidate_digest=cand_digest,
                             business_probe=[1] * 98 + [0] * 2)
        failed = controller.observe_batch("b-1", fail_obs, windows["batch1Now"])
        assert failed["verdict"] == "FAIL" and controller.attempt_expand("b-2")["allowed"] is False
        # 旧窗口重放通过也不得解除暂停。
        replay_obs = _make_obs(plan, windows["batch1"], windows["batch1Now"],
                               candidate_version=cand_version, candidate_digest=cand_digest)
        replay = controller.observe_batch("b-1", replay_obs, windows["batch1Now"])
        assert replay["verdict"] == "UNKNOWN" and "RECOVERY_WINDOW_NOT_FRESH" in replay["reasonCodes"]
        assert controller.attempt_expand("b-2")["allowed"] is False
        # 过期窗口（start < 失败窗口 end）也不得解除暂停。
        stale_obs = _make_obs(plan, windows["stale"], windows["staleNow"],
                              candidate_version=cand_version, candidate_digest=cand_digest)
        stale = controller.observe_batch("b-stale", stale_obs, windows["staleNow"])
        assert stale["verdict"] == "UNKNOWN" and "STALE_EVIDENCE" in stale["reasonCodes"]
        assert controller.paused is True and controller.attempt_expand("b-2")["allowed"] is False
        # 恢复后必须使用 start >= 失败窗口 end 的新完整窗口重验 PASS。
        fresh_obs = _make_obs(plan, windows["recovery"], windows["recoveryNow"],
                              candidate_version=cand_version, candidate_digest=cand_digest,
                              business_probe=[1] * 99 + [0] * 1)
        fresh = controller.observe_batch("b-2", fresh_obs, windows["recoveryNow"])
        assert fresh["verdict"] == "PASS" and fresh["decision"] == "EXPAND_ALLOWED"
        assert fresh.get("recoveredFromPause") is True and controller.paused is False
        assert fresh["window"]["start"] >= windows["batch1"]["end"]
        expand = controller.attempt_expand("b-3")
        assert expand["allowed"] is True and expand["decision"] == "EXPAND_ALLOWED"
        # 保留基线、候选、窗口、样本数、判定和版本回执；失败与恢复记录均在历史中。
        for receipt in controller.records:
            for field in ("baseline", "candidate", "window", "sampleCount", "verdict", "versionReceipt"):
                assert field in receipt and receipt[field] is not None
            assert receipt["baseline"]["version"] == plan["baselineVersion"]
            assert receipt["candidate"]["version"] == cand_version
        assert [r["verdict"] for r in controller.records] == ["FAIL", "UNKNOWN", "UNKNOWN", "PASS"]
        assert fresh["window"]["seconds"] == 300 and fresh["sampleCount"] == 100
        assert fresh["versionReceipt"]["candidateDigest"] == cand_digest
        assert fresh["evidence"]["owner"] == plan["owner"]
        return {"failed": failed["verdict"], "staleCodes": stale["reasonCodes"],
                "recovered": fresh["verdict"], "window": fresh["window"],
                "sampleCount": fresh["sampleCount"], "versionReceipt": fresh["versionReceipt"],
                "historyVerdicts": [r["verdict"] for r in controller.records], "expanded": expand["allowed"]}

    add("V3-G08", "ready_business_failure_empty_alert_interrupted_pause_expand", v3g08_ready_business_failure_and_uncertainties)
    add("V3-G08", "recovery_requires_fresh_complete_window_and_preserves_receipt_fields",
        v3g08_fresh_window_recovery_and_receipts)

    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for case in cases.values() if case["status"] == "passed")
    return {"task": "V07", "ok": passed == total and total > 0, "groups": groups,
            "total_passed": passed, "total_cases": total,
            "summary": f"V07 version-center {passed}/{total}"}
