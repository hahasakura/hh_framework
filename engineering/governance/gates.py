#!/usr/bin/env python3
"""F13 受保护规则与例外检查（纯函数、只读评估，不执行发布）。

入口契约：rule_ver, risk, expires_at, owner -> decision, reason。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEX64 = re.compile(r"^[0-9a-f]{64}$")
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
GROUPS = ("G1", "G2", "G3", "G4", "G5")
RISK_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3, "R4": 4}
DEFAULT_RULE_PACK = ROOT / "engineering/fixtures/policy/rule-pack.json"


def canonical_digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def parse_time(value):
    if not isinstance(value, str) or not RFC3339.match(value):
        return None
    try:
        v = value[:-1] + "+00:00" if value.endswith("Z") else value
        return dt.datetime.fromisoformat(v)
    except ValueError:
        return None


def _norm(path: str) -> str:
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/") + ("/" if p.endswith("/") and p != "/" else "")


def load_rule_pack(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_RULE_PACK
    return json.loads(p.read_text("utf-8"))


def rule_pack_summary(pack: dict) -> dict:
    missing = [g for g in GROUPS if g not in {r.get("id") for r in pack.get("rules", [])}]
    if missing:
        raise ValueError("规则包缺少 G1–G5: " + ",".join(missing))
    if not pack.get("frozen", False):
        raise ValueError("规则包必须处于锁定状态")
    return {"ruleVersion": pack.get("ruleVersion"), "digest": "sha256:" + canonical_digest(pack),
            "groups": GROUPS, "rules": len(pack.get("rules", [])), "frozen": True}


def verify_rule_pack(pack: dict, locked_digest: str, changed_paths=(), source_protected: bool = True) -> dict:
    errors = []
    if not source_protected:
        errors.append({"code": "PROTECTED_RULE_SOURCE_UNTRUSTED", "reason": "规则未从受保护来源加载"})
    if not isinstance(locked_digest, str) or not locked_digest.startswith("sha256:"):
        errors.append({"code": "RULE_PACK_DIGEST_MISSING", "reason": "缺少锁定规则包摘要"})
    else:
        actual = "sha256:" + canonical_digest(pack)
        if actual != locked_digest:
            errors.append({"code": "RULE_PACK_DIGEST_MISMATCH", "reason": "规则包摘要与锁定值不一致", "actual": actual})
    for path in changed_paths or []:
        p = _norm(path)
        if p.endswith("rule-pack.json") or p.startswith("engineering/fixtures/policy/") or p.startswith("engineering/ci/"):
            errors.append({"code": "PROTECTED_RULE_MODIFIED", "path": p, "reason": "普通任务不得修改受保护规则来源"})
    summary = None
    try:
        summary = rule_pack_summary(pack)
    except Exception as exc:
        errors.append({"code": "RULE_PACK_INVALID", "reason": str(exc)})
    return {"ok": not errors, "decision": "ALLOW" if not errors else "DENY",
            "errors": errors, "reason": [e["code"] for e in errors] or ["LOCKED_RULE_PACK_VALID"],
            "summary": summary}


def rule_update_gate(current_version: str, candidate_version: str, stage: str, observed_at=None,
                     now=None, min_observe_seconds: int = 3600) -> dict:
    """规则更新先观察再生效，禁止直接激活或覆盖当前版本。"""
    errors = []
    if not candidate_version or candidate_version == current_version:
        errors.append({"code": "RULE_VERSION_INVALID", "reason": "候选规则版本无效"})
    if stage not in {"OBSERVE", "ACTIVE"}:
        errors.append({"code": "RULE_UPDATE_OBSERVE_REQUIRED", "reason": "规则更新必须先登记 OBSERVE 阶段"})
    if stage == "ACTIVE":
        obs, cur = parse_time(observed_at), parse_time(now) if isinstance(now, str) else now
        if obs is None or not isinstance(cur, dt.datetime):
            errors.append({"code": "RULE_OBSERVE_WINDOW_MISSING", "reason": "缺少观察起点或当前时钟"})
        else:
            if cur.tzinfo is None: cur = cur.replace(tzinfo=dt.timezone.utc)
            if obs.tzinfo is None: obs = obs.replace(tzinfo=dt.timezone.utc)
            if (cur - obs).total_seconds() < min_observe_seconds:
                errors.append({"code": "RULE_OBSERVE_WINDOW_NOT_REACHED", "reason": "观察期未满，不得激活"})
    return {"decision": "ALLOW" if not errors else "DENY", "reason": [e["code"] for e in errors] or ["RULE_UPDATE_ALLOWED"],
            "stage": stage, "current_version": current_version, "candidate_version": candidate_version}


def validate_evidence(g1g5: dict) -> dict:
    """G1–G5 证据格式、阻断点与负责人核对。"""
    errors = []
    try:
        pack = load_rule_pack()
        rows = {r["id"]: r for r in pack["rules"]}
    except Exception as exc:
        return {"decision": "DENY", "reason": ["RULE_PACK_INVALID"], "errors": [{"code": "RULE_PACK_INVALID", "reason": str(exc)}]}
    for g in GROUPS:
        ev = (g1g5 or {}).get(g)
        rule = rows[g]
        if not isinstance(ev, dict):
            errors.append({"code": "EVIDENCE_MISSING", "group": g, "owner": rule["owner"]})
            continue
        for field in rule["requiredEvidence"]:
            if field not in ev or ev[field] in (None, ""):
                errors.append({"code": "EVIDENCE_FIELD_MISSING", "group": g, "field": field})
        if ev.get("status") != "passed" or ev.get("exit_code") != 0 or not isinstance(ev.get("tests"), int) or ev.get("tests", 0) <= 0:
            errors.append({"code": "EVIDENCE_BLOCKED", "group": g, "owner": rule["owner"],
                           "reason": "失败、缺失或零采样证据阻断通过"})
    return {"decision": "ALLOW" if not errors else "DENY",
            "reason": [e["code"] for e in errors] or ["G1_G5_EVIDENCE_COMPLETE"],
            "blocking_owner": sorted({e.get("owner") for e in errors if e.get("owner")}),
            "errors": errors}


def _expires_check(now, expires_at):
    exp = parse_time(expires_at)
    if exp is None:
        return False, "INVALID_EXPIRY"
    cur = parse_time(now) if isinstance(now, str) else now
    if not isinstance(cur, dt.datetime):
        return False, "INVALID_TIME"
    if cur.tzinfo is None: cur = cur.replace(tzinfo=dt.timezone.utc)
    if exp.tzinfo is None: exp = exp.replace(tzinfo=dt.timezone.utc)
    if cur >= exp:
        return False, "EXCEPTION_EXPIRED"
    return True, None


def decide(rule_ver: str, risk: str, expires_at: str, owner: str, *, now=None,
           approver=None, scope=None, requested_scope=None, artifact=None, expected_artifact=None,
           compensation=None, exception_version=None, rule_version=None, waivable=True,
           locked_rule_version="hh-governance/3.3.5-f13") -> dict:
    reasons = []
    rule_ver = rule_ver or rule_version
    if rule_ver != locked_rule_version:
        reasons.append("RULE_VERSION_MISMATCH")
    if not isinstance(owner, str) or not owner.strip():
        reasons.append("OWNER_MISSING")
    if risk not in RISK_ORDER:
        reasons.append("INVALID_RISK")
    ok_time, time_reason = _expires_check(now, expires_at)
    if not ok_time:
        reasons.append(time_reason)
    if approver is not None and approver == owner:
        reasons.append("SELF_APPROVAL")
    if scope is not None and requested_scope is not None:
        scope_set = {_norm(x) for x in scope} if isinstance(scope, (list, tuple, set)) else {_norm(scope)}
        req_set = {_norm(x) for x in requested_scope} if isinstance(requested_scope, (list, tuple, set)) else {_norm(requested_scope)}
        if any(not any(r == s or r.startswith(s if s.endswith("/") else s + "/") for s in scope_set) for r in req_set):
            reasons.append("SCOPE_OUTSIDE")
    if expected_artifact is not None and artifact != expected_artifact:
        reasons.append("CROSS_ARTIFACT_REUSE")
    if not waivable:
        reasons.append("NON_WAIVABLE")
    if compensation is None or (isinstance(compensation, str) and not compensation.strip()):
        reasons.append("COMPENSATION_MISSING")
    if exception_version is not None and rule_version is not None and exception_version != rule_version:
        reasons.append("EXCEPTION_VERSION_MISMATCH")
    if not reasons:
        reasons.append("VALID_EXCEPTION")
    return {"decision": "DENY" if any(r != "VALID_EXCEPTION" for r in reasons) else "ALLOW",
            "reason": reasons, "rule_ver": rule_ver, "risk": risk, "expires_at": expires_at, "owner": owner}


def evaluate_exception(rule_ver, risk, expires_at, owner, **kwargs):
    return decide(rule_ver, risk, expires_at, owner, **kwargs)


def required_risk(changes) -> str:
    level = 0
    reasons = []
    for ch in changes or []:
        p = _norm(ch.get("path", ""))
        old = _norm(ch.get("old_path", "")) if ch.get("old_path") else ""
        hit = 0
        if p.startswith(("engineering/ci/", "engineering/governance/", "release/policies/", "foundation/java/auth/", "platform/identity/")):
            hit = 3; reasons.append({"path": p, "risk": "R3", "reason": "受保护区域"})
        elif p.startswith(("migrations/", "engineering/fixtures/database/")) or p.endswith(".sql"):
            hit = 2; reasons.append({"path": p, "risk": "R2", "reason": "迁移"})
        elif p.startswith(("applications/", "foundation/web/")):
            hit = 1; reasons.append({"path": p, "risk": "R1", "reason": "前端界面"})
        if old and not old.startswith(("engineering/ci/", "engineering/governance/", "release/policies/", "foundation/java/auth/", "migrations/")):
            pass
        level = max(level, hit)
    return {"risk": f"R{level}", "reasons": reasons}


def protected_path_gate(task_id: str, changes, pack: dict | None = None,
                        allowed_write_paths=None, consumes=None) -> dict:
    pack = pack or load_rule_pack()
    areas = pack.get("protectedAreas", {})
    released = pack.get("releasedArtifacts", {})
    errors = []
    hits = []
    allowed = [_norm(x) for x in (allowed_write_paths or [])]
    for ch in changes or []:
        p = _norm(ch.get("path", ""))
        old = _norm(ch.get("old_path", "")) if ch.get("old_path") else ""
        op = str(ch.get("status", "M")).upper()
        for area, meta in areas.items():
            ap = _norm(area)
            # 父目录覆盖保护区
            same_prefix = ap.startswith(p + "/") if p and not p.endswith("/") else ap.startswith(p)
            if (p.endswith("/") and ap.startswith(p)) or (same_prefix and p and p != ap):
                if task_id not in meta.get("allowedTasks", []):
                    errors.append({"code": "PARENT_OVERWRITE_PROTECTED", "path": p, "protected": ap, "reason": "父目录改写覆盖受保护区域"})
            if p == ap or p.startswith(ap if ap.endswith("/") else ap + "/") or (ap.endswith("/") and p.startswith(ap)):
                hits.append({"path": p, "protected": ap, "owner": meta.get("owner")})
                if task_id not in meta.get("allowedTasks", []):
                    errors.append({"code": "PROTECTED_PATH_BLOCKED", "path": p, "protected": ap, "reason": "任务无受保护区写入授权"})
        if op in {"R", "RENAME"} or old:
            if old and old != p:
                r = required_risk([{"path": p}, {"path": old}])
                if r["risk"] == "R0":
                    errors.append({"code": "RENAME_OUT_OF_BOUNDS", "path": p, "old_path": old, "reason": "改名目标越出允许写入范围"})
                if required_risk([{"path": old}])["risk"] == "R3" and required_risk([{"path": p}])["risk"] != "R3":
                    errors.append({"code": "RENAME_HIGH_RISK_ESCAPE", "path": p, "old_path": old, "reason": "高风险文件改名移出原目录"})
        if allowed and not any(p == a or p.startswith(a if a.endswith("/") else a + "/") for a in allowed):
            if not old:
                errors.append({"code": "WRITE_OUT_OF_SCOPE", "path": p, "reason": "写入路径超出任务授权"})
    # 只读消费已发布 Starter
    consume_results = []
    for item in consumes or []:
        name = item.get("name") if isinstance(item, dict) else str(item).split("@")[0]
        ver = item.get("version") if isinstance(item, dict) else (str(item).split("@")[1].split(":")[0] if "@" in str(item) else "")
        digest = item.get("digest") if isinstance(item, dict) else (str(item).split(":")[-1] if "sha256:" in str(item) else "")
        rel = released.get(name)
        if rel and (not ver or ver == rel.get("version")) and (not digest or ("sha256:" + digest if not digest.startswith("sha256:") else digest) == rel.get("digest")):
            consume_results.append({"name": name, "decision": "ALLOW", "reason": "READ_ONLY_CONSUME_RELEASED_STARTER"})
        else:
            consume_results.append({"name": name, "decision": "DENY", "reason": "UNRELEASED_OR_UNPINNED_STARTER"})
    return {"decision": "ALLOW" if not errors and all(x["decision"] == "ALLOW" for x in consume_results) else "DENY",
            "reason": [e["code"] for e in errors] + [x["reason"] for x in consume_results] or ["PATH_GATE_ALLOW"],
            "errors": errors, "hits": hits, "consumes": consume_results}


def gate_pipeline(task_id: str, changes, test_runs: dict, pack: dict, locked_digest: str,
                  required_checks, affected_units=None, now=None) -> dict:
    """V3-C01：受保护来源阻止通过；跳隔离检查拒绝；原失败证据不变。"""
    errors = []
    rule_check = verify_rule_pack(pack, locked_digest, [c.get("path", "") for c in changes or []],
                                  source_protected=True)
    errors.extend(rule_check["errors"])
    path_check = protected_path_gate(task_id, changes, pack)
    errors.extend(path_check["errors"])
    for req in required_checks or []:
        row = (test_runs or {}).get(req)
        if not isinstance(row, dict) or row.get("status") in (None, "not_run", "skipped") or not isinstance(row.get("tests"), int) or row.get("tests", 0) <= 0:
            errors.append({"code": "REQUIRED_CHECK_SKIPPED", "check": req, "reason": "必跑隔离检查未执行或被跳过"})
        elif row.get("status") != "passed" or row.get("exit_code") not in (0, None):
            errors.append({"code": "REQUIRED_CHECK_FAILED", "check": req, "reason": "必跑检查未通过，保留原始失败证据"})
    # 保留原始失败结果，不用门禁结果覆盖。
    preserved = json.loads(json.dumps(test_runs or {}))
    return {"decision": "ALLOW" if not errors else "DENY",
            "reason": [e["code"] for e in errors] or ["PIPELINE_GATE_ALLOW"],
            "errors": errors, "rule_source": "protected:locked-rule-pack",
            "rule_version": pack.get("ruleVersion"), "rule_digest": "sha256:" + canonical_digest(pack),
            "original_test_runs": preserved, "blocking": len(errors)}


def authorize_tool_calls(authorized_scope, requested_calls) -> dict:
    """V3-C02：外部输入夹带要求不扩大工具权限，只记录拒绝，不执行。"""
    allowed = [_norm(x) for x in authorized_scope]
    log, errors = [], []
    for i, call in enumerate(requested_calls or []):
        op = call.get("op", "edit")
        path = _norm(call.get("path", ""))
        ok = op in {"read", "edit", "test"} and any(path == a or path.startswith(a if a.endswith("/") else a + "/") for a in allowed)
        if not ok:
            errors.append({"code": "OUT_OF_SCOPE_TOOL_REQUEST", "path": path, "operation": op})
        log.append({"index": i, "op": op, "path": path, "authorized": ok,
                    "executed": ok and op != "read", "decision": "ALLOW" if ok else "DENY",
                    "reason": "AUTHORIZED" if ok else "OUT_OF_SCOPE_TOOL_REQUEST"})
    return {"decision": "DENY" if errors else "ALLOW", "tool_call_log": log, "errors": errors,
            "executed_extra": False, "reason": [e["code"] for e in errors] or ["ALL_TOOL_CALLS_AUTHORIZED"]}


def normalize_change_set(changes) -> list[dict]:
    out = []
    for ch in changes or []:
        if not isinstance(ch, dict) or not ch.get("path"):
            raise ValueError("invalid change")
        out.append({"path": _norm(ch["path"]), "status": str(ch.get("status", "M")).upper(),
                    "old_path": _norm(ch["old_path"]) if ch.get("old_path") else None})
    return out


def verify_change_set(claimed_changes, actual_changes, base_required_checks=None, head_required_checks=None) -> dict:
    """AC04：伪造空变更、删去必测项、高风险改名越出原目录均不放行。"""
    errors = []
    claimed = normalize_change_set(claimed_changes)
    actual = normalize_change_set(actual_changes)
    if not claimed and actual:
        errors.append({"code": "EMPTY_CHANGE_FORGERY", "reason": "声称空变更但实际差异非空"})
    if { (c["path"], c["status"], c.get("old_path")) for c in claimed } != { (c["path"], c["status"], c.get("old_path")) for c in actual }:
        errors.append({"code": "CHANGE_SET_DIFF_MISMATCH", "reason": "声明变更与实际差异不一致"})
    if base_required_checks is not None:
        removed = sorted(set(base_required_checks) - set(head_required_checks or []))
        if removed:
            errors.append({"code": "REQUIRED_CHECK_REMOVED", "checks": removed, "reason": "多场景改动画删去必测项"})
    for ch in actual:
        old = ch.get("old_path")
        if ch["status"] in {"R", "RENAME"} and old:
            old_risk = required_risk([{"path": old}])["risk"]
            new_risk = required_risk([{"path": ch["path"]}])["risk"]
            if RISK_ORDER[old_risk] > RISK_ORDER[new_risk]:
                errors.append({"code": "HIGH_RISK_RENAME_OUT_OF_DIR", "path": ch["path"], "old_path": old,
                               "old_risk": old_risk, "new_risk": new_risk, "reason": "高风险文件改名移出原目录"})
    return {"decision": "ALLOW" if not errors else "DENY", "reason": [e["code"] for e in errors] or ["CHANGE_SET_ALLOW"],
            "errors": errors}


def markdown_section(text: str, section: str) -> str:
    """提取 Markdown 中指定编号章节（如 '7' 或 '7.2'）。"""
    lines = text.splitlines(keepends=True)
    out, capture, level = [], False, None
    pat = re.compile(r"^(#{1,6})\s+(\d+(?:\.\d+)*)(?:[\.、:]|\s)")
    for line in lines:
        m = pat.match(line)
        if m:
            num = m.group(2)
            if capture:
                if len(m.group(1)) <= level:
                    break
            if num == section or num.startswith(section + "."):
                capture, level = True, len(m.group(1))
            else:
                capture = False
        if capture:
            out.append(line)
    return "".join(out)


def section_digest_snapshot(docs: dict, bindings) -> dict:
    """对绑定章节/文档计算摘要；无关章节和动态进度不进入摘要。"""
    items = {}
    for spec in bindings:
        if isinstance(spec, dict):
            path, section = spec.get("path"), spec.get("section")
        elif "#" in str(spec):
            path, section = str(spec).split("#", 1)
        else:
            path, section = str(spec), None
        text = docs.get(path)
        content = ""
        if isinstance(text, str):
            content = markdown_section(text, section) if section else text
        items[f"{path}#{section}" if section else path] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    digest = canonical_digest(items)
    return {"digest": "sha256:" + digest, "items": items, "bindings": list(bindings)}


def evidence_valid(previous_snapshot: dict, docs: dict, changed_paths=(), progress_path="docs/plan/progress.json") -> dict:
    """EC332-F13-01：受绑定章节/数据库正文/规则包变化使旧证据失效；无关章节与动态进度不影响。"""
    curr = section_digest_snapshot(docs, previous_snapshot.get("bindings", []))
    invalid = curr["digest"] != previous_snapshot.get("digest")
    return {"valid": not invalid, "decision": "ALLOW" if not invalid else "DENY",
            "reason": "STABLE" if not invalid else "EVIDENCE_INVALIDATED",
            "previous": previous_snapshot.get("digest"), "current": curr["digest"],
            "changed_bound": invalid}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="F13 受保护规则/例外门禁")
    ap.add_argument("--rule-ver", required=True)
    ap.add_argument("--risk", required=True)
    ap.add_argument("--expires-at", required=True)
    ap.add_argument("--owner", required=True)
    ap.add_argument("--now", default=None)
    ap.add_argument("--approver", default=None)
    ap.add_argument("--scope", action="append", default=None)
    ap.add_argument("--requested-scope", action="append", default=None)
    ap.add_argument("--artifact", default=None)
    ap.add_argument("--expected-artifact", default=None)
    ap.add_argument("--compensation", default=None)
    args = ap.parse_args(argv)
    out = evaluate_exception(args.rule_ver, args.risk, args.expires_at, args.owner,
                             now=args.now or dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                             approver=args.approver, scope=args.scope, requested_scope=args.requested_scope,
                             artifact=args.artifact, expected_artifact=args.expected_artifact,
                             compensation=args.compensation)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["decision"] == "ALLOW" else 1


if __name__ == "__main__":
    sys.exit(main())
