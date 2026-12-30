#!/usr/bin/env python3
"""F09 本地与 CI 同入口：base, head, affected_units[] -> G1-G5 检查清单。

只读解析改动与受控规则，不执行发布、不写业务数据。规则源必须位于任务分支
之外；任务分支内新增同名规则或规则源缺失一律失败。
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except Exception:  # pragma: no cover - PyYAML is preinstalled in target env
    yaml = None

HEX64 = re.compile(r"^[0-9a-f]{64}$")
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
MIGRATION = re.compile(r"(^|/)migrations/[^/]+\.sql$", re.I)
PROTECTED = (".git/", ".hh-evidence/", ".hh-tmp/", "docs/plan/", "docs/07-测试与验收/基线/")
GROUPS = ("G1", "G2", "G3", "G4", "G5")
ALLOWED_CLASSIFICATIONS = {"USER_OPERATION", "PUBLIC_PROTOCOL", "SERVICE_CALL", "INTERNAL_CAPABILITY", "ADMIN_OPERATION"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
STATUS_STATES = {"PROCESSING", "UNKNOWN", "APPLIED", "FAILED", "EXPIRED"}


def err(code: str, path: str, message: str, **extra) -> dict:
    out = {"code": code, "path": path, "message": message}
    out.update(extra)
    return out


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text("utf-8"))


def read_yaml(path: Path, default=None):
    if not path.is_file() or yaml is None:
        return default
    return yaml.safe_load(path.read_text("utf-8"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_changes(raw) -> list[dict]:
    if not isinstance(raw, list):
        raise ValueError("changes 必须为数组")
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].strip():
            raise ValueError(f"changes[{i}].path 缺失")
        raw_path = item["path"].replace("\\", "/")
        if raw_path.startswith("/") or ".." in Path(raw_path).parts:
            raise ValueError(f"changes[{i}].path 非法: {raw_path}")
        p = raw_path[2:] if raw_path.startswith("./") else raw_path
        if not p:
            raise ValueError(f"changes[{i}].path 非法: {raw_path}")
        out.append({"path": p, "status": str(item.get("status", "M")).upper(),
                    "applied": bool(item.get("applied", True))})
    return out


def load_rules(root: Path, rules_root: str | None, changes: list[dict]) -> tuple[dict | None, list[dict]]:
    base = Path(rules_root) if rules_root else root / "build/ci"
    if not base.is_absolute():
        base = (root / base).resolve()
    rule_file = base / "approved-rules.json"
    errors = []
    # 任务分支改动规则源或其同名规则：拒绝使用分支内规则。
    for ch in changes:
        p = ch["path"]
        rel = (root / p).resolve()
        if rel == rule_file.resolve() or base.resolve() in rel.parents or Path(p).name == "approved-rules.json":
            errors.append(err("RULES_FROM_TASK_BRANCH", p, "规则必须从任务分支之外的批准版本加载，分支内同名规则无效"))
    if not rule_file.is_file():
        errors.append(err("RULES_SOURCE_MISSING", str(rule_file.relative_to(root) if rule_file.is_relative_to(root) else rule_file),
                          "受控规则源缺失"))
        return None, errors
    try:
        rules = json.loads(rule_file.read_text("utf-8"))
    except Exception as exc:
        errors.append(err("RULES_SOURCE_INVALID", str(rule_file), f"规则源不是合法 JSON: {exc}"))
        return None, errors
    if not isinstance(rules, dict) or not rules.get("ruleVersion") or not isinstance(rules.get("rules"), list):
        errors.append(err("RULES_SOURCE_INVALID", str(rule_file), "规则源缺少 ruleVersion 或 rules"))
        return None, errors
    return rules, errors


def load_units(root: Path):
    path = root / "build/units/units.json"
    if not path.is_file():
        return None
    try:
        import importlib
        # 使用仓库受控只读图，不执行单元入口。
        spec = importlib.util.spec_from_file_location("hh_build_units_registry", root / "build/units/registry.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.load(root)
    except Exception:
        return None


def expand_units(root: Path, changes: list[dict], affected_units: list[str]) -> tuple[list[str], list[dict]]:
    errors, units = [], set(x for x in affected_units if x)
    graph = load_units(root)
    if graph:
        unit_owners = {}
        for u in graph["units"].values():
            for prefix in u["paths"]:
                unit_owners[prefix.rstrip("/")] = u["unit_id"]
        for ch in changes:
            p = ch["path"]
            hits = [(len(prefix), uid) for prefix, uid in unit_owners.items()
                    if p == prefix or p.startswith(prefix + "/")]
            if hits:
                units.add(max(hits)[1])
            elif not p.startswith(PROTECTED):
                errors.append(err("OUT_OF_BOUNDS_WRITE", p, "改动路径不属于任何构建单元"))
        products = {}
        for u in graph["units"].values():
            for product in u["produces"]:
                products[product] = u["unit_id"]
        # 先解析真实变更，再按消费关系展开受影响单元。
        changed = True
        while changed:
            changed = False
            for u in graph["units"].values():
                producers = {products[p] for p in u["consumes"]}
                if u["unit_id"] not in units and producers & units:
                    units.add(u["unit_id"])
                    changed = True
    else:
        default_prefixes = ("engineering/", "applications/", "platform/", "foundation/", "contracts/", "build/", "migrations/", "docs/")
        default_files = {"platform.yaml", "hh-module.json", "openapi.json"}
        for ch in changes:
            p = ch["path"]
            if p.startswith(PROTECTED) or not (p.startswith(default_prefixes) or p in default_files):
                errors.append(err("OUT_OF_BOUNDS_WRITE", p, "改动路径不在显式允许的写入范围内"))
        if not units and changes:
            units.add("fixture-unit")
    return sorted(units), errors


def required_checks_for(rules: dict, changes: list[dict]) -> tuple[list[str], list[str]]:
    required, matched = set(), set()
    for rule in rules.get("rules", []):
        prefixes = rule.get("prefixes", [])
        for ch in changes:
            p = ch["path"]
            if any(prefix == "*" or p == prefix.rstrip("/") or p.startswith(prefix.rstrip("/") + "/")
                   or fnmatch.fnmatch(p, prefix) for prefix in prefixes):
                required.update(rule.get("requiredChecks", []))
                matched.add(rule.get("id", "?"))
    return sorted(required), sorted(matched)


def _existing(root: Path, rel: str) -> bool:
    p = (root / rel).resolve()
    try:
        return p.is_file() and p.is_relative_to(root.resolve())
    except Exception:
        return False


def inspect_manifests_and_contracts(root: Path, changes: list[dict]) -> tuple[list[dict], list[dict]]:
    """比对清单、前端动作/路由、接口声明、OpenAPI、审计与迁移。"""
    findings = {g: [] for g in GROUPS}

    def add(group, code, path, message, **extra):
        findings[group].append(err(code, path, message, **extra))

    platform = read_yaml(root / "platform.yaml")
    if isinstance(platform, dict):
        for i, contract in enumerate(platform.get("contracts") or []):
            ref = (contract or {}).get("ref", "")
            where = f"platform.yaml:contracts[{i}].ref"
            if not ref:
                add("G3", "MANIFEST_REFERENCE_MISSING", where, "平台契约缺少 ref")
            elif ref.startswith("applications/"):
                add("G3", "PLATFORM_REFERENCES_APP_PRIVATE", where, "平台声明不得引用应用私有类或私有实现")
            elif not _existing(root, ref):
                add("G3", "MANIFEST_REFERENCE_MISSING", where, f"引用的受控来源不存在: {ref}")

    module = read_json(root / "hh-module.json")
    openapi = read_json(root / "openapi.json")
    if isinstance(module, dict):
        resources = module.get("resources") or []
        actions = module.get("actions") or []
        interfaces = module.get("interfaces") or []
        action_ids = {a.get("actionId") for a in actions if isinstance(a, dict)}
        referenced_actions = set()
        for r in resources:
            if isinstance(r, dict):
                refs = r.get("actionId", [])
                if isinstance(refs, str):
                    refs = [refs]
                for ref in refs:
                    referenced_actions.add(ref)
                    if ref not in action_ids:
                        add("G1", "MANIFEST_REFERENCE_MISSING", f"hh-module.json:resources[{r.get('resourceId','?')}].actionId",
                            f"资源引用了不存在的动作: {ref}")
        for i, action in enumerate(actions):
            if not isinstance(action, dict):
                continue
            aid = action.get("actionId", f"actions[{i}]")
            if aid not in referenced_actions:
                add("G3", "ORPHAN_ACTION", f"hh-module.json:actions[{i}].actionId", f"孤立按钮/动作未被资源引用: {aid}", action_id=aid)
            if action.get("kind") == "SIDE_EFFECT":
                audit = action.get("audit") or {}
                if not (audit.get("mode") in {"REQUIRED", "WRITE"} and audit.get("owner") and audit.get("resource")):
                    add("G4", "WRITE_AUDIT_MISSING", f"hh-module.json:actions[{i}].audit", f"写操作缺少完整审计声明: {aid}", action_id=aid)

        paths = (openapi or {}).get("paths", {}) if isinstance(openapi, dict) else {}
        for i, iface in enumerate(interfaces):
            if not isinstance(iface, dict):
                continue
            iid = iface.get("interfaceId", f"interfaces[{i}]")
            cls = iface.get("classification")
            where = f"hh-module.json:interfaces[{i}]"
            if cls not in ALLOWED_CLASSIFICATIONS:
                add("G1", "UNCLASSIFIED_INTERFACE", where + ".classification", f"接口未分类或分类非法: {iid}", interface_id=iid)
            method = str(iface.get("method", "")).upper()
            path = iface.get("path", "")
            if cls == "INTERNAL_CAPABILITY" and path in paths:
                add("G1", "INTERNAL_PATH_IN_PUBLIC_CONTRACT", where + ".path", f"内部路径混入公开 OpenAPI: {path}", interface_id=iid)
            if method and path:
                op = paths.get(path) or {}
                if path and path not in paths:
                    if cls != "INTERNAL_CAPABILITY":
                        add("G1", "METHOD_MISMATCH", where + ".path", f"接口路径未出现在 OpenAPI: {path}", interface_id=iid)
                elif method.lower() not in op:
                    add("G1", "METHOD_MISMATCH", where + ".method", f"接口方法错配: {method} {path}", interface_id=iid)
                else:
                    opid = (op.get(method.lower()) or {}).get("operationId")
                    if iface.get("operationId") and opid != iface["operationId"]:
                        add("G1", "METHOD_MISMATCH", where + ".operationId", f"operationId 错配: {iface['operationId']} != {opid}", interface_id=iid)
            # 写接口必须有对应写动作与审计声明。
            if method in WRITE_METHODS:
                linked = [a for a in actions if isinstance(a, dict) and a.get("interfaceId") == iid]
                if not linked:
                    add("G4", "WRITE_AUDIT_MISSING", where + ".method", f"写接口缺少动作与审计声明: {iid}", interface_id=iid)
                else:
                    for action in linked:
                        audit = action.get("audit") or {}
                        if action.get("kind") != "SIDE_EFFECT" or not (audit.get("mode") in {"REQUIRED", "WRITE"} and audit.get("owner") and audit.get("resource")):
                            add("G4", "WRITE_AUDIT_MISSING", where + ".method", f"写接口动作缺少审计: {action.get('actionId')}", interface_id=iid)
        # OpenAPI 写方法若没有清单接口归类，拒绝。
        if isinstance(openapi, dict):
            declared = {(str(i.get("method", "")).upper(), i.get("path")) for i in interfaces if isinstance(i, dict)}
            for p, ops in paths.items():
                for method in (ops or {}):
                    if str(method).upper() in WRITE_METHODS and (str(method).upper(), p) not in declared:
                        add("G1", "UNCLASSIFIED_INTERFACE", f"openapi.json:paths[{p}].{method}", f"OpenAPI 写接口未分类到清单: {method.upper()} {p}")

    # 迁移归属：新迁移允许，修改/删除已存在迁移一律拒绝。
    for ch in changes:
        p = ch["path"]
        if MIGRATION.search(p) and ch["status"] in {"M", "D"}:
            add("G2", "OLD_MIGRATION_MODIFIED", p, "禁止修改或删除旧迁移；已落库迁移只能向前修复")
    return findings[ "G1" ] + findings["G2"] + findings["G3"] + findings["G4"], []


def evaluate(root: Path, changes: list[dict], affected_units: list[str] | None = None,
             executed_checks: list[str] | None = None, rules_root: str | None = None) -> dict:
    root = Path(root).resolve()
    try:
        changes = normalize_changes(changes)
    except ValueError as exc:
        return {"ok": False, "error": "INVALID_INPUT", "message": str(exc), "groups": {g: [] for g in GROUPS},
                "errors": [err("INVALID_INPUT", "changes", str(exc))], "required_checks": [], "affected_units": []}
    rules, rule_errors = load_rules(root, rules_root, changes)
    units, unit_errors = expand_units(root, changes, affected_units or [])
    errors = rule_errors + unit_errors
    required, matched = ([], [])
    if rules is not None:
        required, matched = required_checks_for(rules, changes)
        executed = set(executed_checks or [])
        missing = sorted(set(required) - executed)
        if missing:
            errors.append(err("REQUIRED_CHECK_SKIPPED", "executed_checks",
                              "跳过必跑检查: " + ",".join(missing), missing=missing))
    contract_errors, _ = inspect_manifests_and_contracts(root, changes)
    errors.extend(contract_errors)
    group_map = {g: [] for g in GROUPS}
    for e in errors:
        # 归属组：清单/契约错误已在 code 前缀推导，默认归入路径对应的检查组。
        group = "G5"
        code = e["code"]
        if code in {"UNCLASSIFIED_INTERFACE", "METHOD_MISMATCH", "INTERNAL_PATH_IN_PUBLIC_CONTRACT", "MANIFEST_REFERENCE_MISSING"}:
            group = "G3" if code == "MANIFEST_REFERENCE_MISSING" and e["path"].startswith("platform.yaml") else "G1"
        elif code in {"OLD_MIGRATION_MODIFIED"}:
            group = "G2"
        elif code in {"PLATFORM_REFERENCES_APP_PRIVATE", "ORPHAN_ACTION"}:
            group = "G3"
        elif code in {"WRITE_AUDIT_MISSING"}:
            group = "G4"
        elif code == "OUT_OF_BOUNDS_WRITE":
            group = "G4"
        group_map[group].append(e)
    # 根据改动路径把命中规则以清单条目形式写入各组。
    hits_by_group = {g: [] for g in GROUPS}
    if rules:
        for rule in rules.get("rules", []):
            for ch in changes:
                p = ch["path"]
                if any(prefix == "*" or p == prefix.rstrip("/") or p.startswith(prefix.rstrip("/") + "/")
                       or fnmatch.fnmatch(p, prefix) for prefix in rule.get("prefixes", [])):
                    hits_by_group.setdefault(rule.get("group", "G5"), []).append(
                        {"rule": rule.get("id"), "path": p, "checks": rule.get("requiredChecks", [])})
    return {
        "task": "F09",
        "rule_version": rules.get("ruleVersion") if rules else None,
        "rule_source": rules.get("source") if rules else None,
        "matched_rules": matched,
        "changes": changes,
        "affected_units": units,
        "required_checks": required,
        "executed_checks": sorted(set(executed_checks or [])),
        "groups": {g: {"hits": hits_by_group[g], "errors": group_map[g]} for g in GROUPS},
        "errors": errors,
        "ok": not errors,
    }


# ---------- EC331 / EC332 contract helpers (pure, usable by checks and tests) ----------

def validate_evidence_summary(result: dict, tests: dict) -> list[dict]:
    errors = []
    if not isinstance(result, dict):
        return [err("SUMMARY_FORMAT_INVALID", "result.json", "结果必须为对象")]
    for field in ("task", "definition", "revision", "rule_version", "run_id"):
        if not isinstance(result.get(field), str) or not result[field].strip():
            errors.append(err("SUMMARY_FORMAT_INVALID", f"result.json:{field}", f"缺少字段 {field}"))
    for field in ("definition", "revision"):
        if isinstance(result.get(field), str) and not HEX64.match(result[field]):
            errors.append(err("DIGEST_FORMAT_INVALID", f"result.json:{field}", "摘要必须为 64 位小写十六进制"))
    checks = result.get("checks")
    if not isinstance(checks, dict) or not checks:
        errors.append(err("SUMMARY_FORMAT_INVALID", "result.json:checks", "checks 不能为空"))
    else:
        for name, row in checks.items():
            if not isinstance(row, dict) or row.get("status") not in {"passed", "failed"}:
                errors.append(err("INVALID_CHECK_STATUS", f"result.json:checks.{name}.status", "检查状态只能为 passed/failed"))
            if not isinstance(row.get("tests"), int) or row.get("tests", 0) <= 0:
                errors.append(err("EMPTY_TEST_COUNT", f"result.json:checks.{name}.tests", "用例数必须为正整数"))
    if not isinstance(tests, dict) or not isinstance(tests.get("suites"), dict):
        errors.append(err("SUMMARY_FORMAT_INVALID", "tests.json:suites", "缺少 suites"))
    else:
        for group, suite in tests["suites"].items():
            cases = suite.get("cases") if isinstance(suite, dict) else None
            if not isinstance(cases, dict) or not cases:
                errors.append(err("TEST_CASE_MISSING", f"tests.json:suites.{group}.cases", "缺少完整测试编号或场景用例"))
                continue
            for case, value in cases.items():
                if not re.match(r"^[A-Za-z0-9_.:-]+$", str(case)) or not isinstance(value, dict) or not value.get("status"):
                    errors.append(err("TEST_CASE_INCOMPLETE", f"tests.json:suites.{group}.cases.{case}", "测试编号或状态不完整"))
    return errors


def parse_time(value: str):
    if not isinstance(value, str) or not RFC3339.match(value):
        return None
    try:
        v = value[:-1] + "+00:00" if value.endswith("Z") else value
        return dt.datetime.fromisoformat(v)
    except ValueError:
        return None


def validate_change_intent(entries, removed, expires_at, now):
    errors = []
    entries = entries if isinstance(entries, list) else []
    removed = removed if isinstance(removed, list) else []
    total = len(entries) + len(removed)
    if total == 0:
        errors.append(err("EMPTY_CHANGE_SET", "entries", "entries 与 removed 必须至少一项", total=0))
    if total > 100:
        errors.append(err("CHANGE_LIMIT_EXCEEDED", "entries", "单意图 entries 与 removed 合计不得超过 100 项", total=total))
    seen = {}
    for i, item in enumerate(entries):
        rid = item.get("resource_id") if isinstance(item, dict) else None
        if not rid:
            errors.append(err("INVALID_RESOURCE", f"entries[{i}].resource_id", "缺少 resource_id"))
            continue
        if rid in seen:
            errors.append(err("DUPLICATE_ITEM", f"entries[{i}].resource_id", f"资源重复: {rid}", resource_id=rid))
        seen[rid] = f"entries[{i}]"
    removed_seen = {}
    for i, item in enumerate(removed):
        rid = item.get("resource_id") if isinstance(item, dict) else item
        if not rid:
            errors.append(err("INVALID_RESOURCE", f"removed[{i}].resource_id", "缺少 resource_id"))
            continue
        if rid in removed_seen:
            errors.append(err("DUPLICATE_ITEM", f"removed[{i}].resource_id", f"删除项重复: {rid}", resource_id=rid))
        if rid in seen:
            errors.append(err("OVERLAP_ITEM", f"removed[{i}].resource_id", f"entries 与 removed 存在交集: {rid}", resource_id=rid))
        removed_seen[rid] = f"removed[{i}]"
    exp = parse_time(expires_at)
    if exp is None:
        errors.append(err("INVALID_EXPIRY", "expires_at", "到期时间必须为带时区的 RFC3339", expires_at=expires_at))
    else:
        n = parse_time(now) if isinstance(now, str) else now
        if not isinstance(n, dt.datetime):
            errors.append(err("INVALID_TIME", "now", "比较时间非法"))
        else:
            if n.tzinfo is None:
                n = n.replace(tzinfo=dt.timezone.utc)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=dt.timezone.utc)
            if exp <= n:
                errors.append(err("EXPIRED", "expires_at", "预览凭证已过期", expires_at=expires_at))
    return errors


def _role_diff_sets(request: dict):
    add, rem = set(), set()
    for item in request.get("binding_changes") or []:
        if not isinstance(item, dict):
            continue
        rid = item.get("resource_id")
        op = str(item.get("operation", "")).upper()
        if rid:
            (add if op in {"ADD", "REAUTHORIZE"} else rem).add(rid)
    return add, rem


def validate_role_flow(request: dict, preview: dict | None = None, apply: dict | None = None, now=None) -> list[dict]:
    errors = []
    if not isinstance(request, dict):
        return [err("INVALID_INPUT", "request", "请求必须为对象")]
    role = request.get("role") or {}
    if role.get("version") != request.get("expected_version"):
        errors.append(err("VERSION_MISMATCH", "role.version", "role.version 必须等于 expected_version", expected=request.get("expected_version"), actual=role.get("version")))
    mode = request.get("mode")
    if mode not in {"PREVIEW", "APPLY"}:
        errors.append(err("INVALID_MODE", "mode", "mode 只能为 PREVIEW/APPLY"))
    if preview is not None:
        if preview.get("mode") != "PREVIEW":
            errors.append(err("PREVIEW_MODE_MISMATCH", "preview.mode", "PREVIEW 响应必须返回 PREVIEW"))
        if not preview.get("preview_ref"):
            errors.append(err("PREVIEW_FIELD_MISSING", "preview.preview_ref", "预览缺少 preview_ref"))
        if preview.get("role_id") != role.get("role_id") or preview.get("version") != role.get("version"):
            errors.append(err("PREVIEW_IDENTITY_MISMATCH", "preview.role_id", "PREVIEW 必须返回同一角色和版本"))
        exp = parse_time(preview.get("expires_at"))
        if exp is None:
            errors.append(err("INVALID_EXPIRY", "preview.expires_at", "预览到期时间格式非法"))
        else:
            n = parse_time(now) if isinstance(now, str) else now
            if isinstance(n, dt.datetime):
                if n.tzinfo is None: n = n.replace(tzinfo=dt.timezone.utc)
                if exp.tzinfo is None: exp = exp.replace(tzinfo=dt.timezone.utc)
                if exp <= n:
                    errors.append(err("PREVIEW_EXPIRED", "preview.expires_at", "预览凭证已过期，不得 APPLY"))
        add, rem = _role_diff_sets(request)
        cols = {}
        for field in ("added", "reauthorized", "removed", "blocked"):
            vals = preview.get(field)
            if not isinstance(vals, list):
                errors.append(err("PREVIEW_FIELD_MISSING", f"preview.{field}", f"PREVIEW 缺少 {field} 集合"))
                vals = []
            if len(vals) != len(set(vals)):
                errors.append(err("PREVIEW_COVERAGE_DUPLICATE", f"preview.{field}", f"{field} 存在重复资源"))
            for v in vals:
                if v in cols:
                    errors.append(err("PREVIEW_COVERAGE_DUPLICATE", f"preview.{field}", f"资源跨集合重复: {v}"))
                cols[v] = field
        expected = add | rem
        actual = set(cols)
        if expected != actual:
            errors.append(err("PREVIEW_COVERAGE_MISMATCH", "preview.added", "每个资源必须恰好进入一个操作集合或 blocked",
                              missing=sorted(expected - actual), extra=sorted(actual - expected)))
        for rid in add:
            if rid in cols and cols[rid] not in {"added", "reauthorized", "blocked"}:
                errors.append(err("PREVIEW_COVERAGE_MISCLASSIFIED", "preview", f"新增资源被错分到 {cols[rid]}: {rid}"))
        for rid in rem:
            if rid in cols and cols[rid] not in {"removed", "blocked"}:
                errors.append(err("PREVIEW_COVERAGE_MISCLASSIFIED", "preview", f"删除资源被错分到 {cols[rid]}: {rid}"))
        if preview.get("blocked") and (apply is not None or request.get("mode") == "APPLY"):
            errors.append(err("BLOCKED_APPLY", "preview.blocked", "存在阻断项时禁止提交 APPLY"))
    if apply is not None:
        if apply.get("mode") != "APPLY":
            errors.append(err("APPLY_MODE_MISMATCH", "apply.mode", "APPLY 响应 mode 错误"))
        if "preview_ref" in apply and apply.get("preview_ref"):
            errors.append(err("APPLY_HAS_PREVIEW_REF", "apply.preview_ref", "成功后禁止返回可复用预览引用"))
    return errors


def validate_lookup_status(obj: dict) -> list[dict]:
    errors = []
    if not isinstance(obj, dict):
        return [err("INVALID_STATUS", "result", "查证结果必须为对象")]
    status = obj.get("status")
    if status not in STATUS_STATES:
        return [err("INVALID_STATUS", "status", "仅接受 PROCESSING/UNKNOWN/APPLIED/FAILED/EXPIRED")]
    has_ref = bool(obj.get("result_ref"))
    has_reason = bool(obj.get("reason_code"))
    if status == "APPLIED":
        if not has_ref:
            errors.append(err("STATUS_FIELD_MISSING", "result_ref", "APPLIED 必须返回 result_ref"))
        if "reason_code" in obj and obj.get("reason_code") not in (None, ""):
            errors.append(err("STATUS_FIELD_FORBIDDEN", "reason_code", "APPLIED 禁止返回 reason_code"))
    elif status == "FAILED":
        if not has_reason:
            errors.append(err("STATUS_FIELD_MISSING", "reason_code", "FAILED 必须返回 reason_code"))
        if "result_ref" in obj and obj.get("result_ref") not in (None, ""):
            errors.append(err("STATUS_FIELD_FORBIDDEN", "result_ref", "FAILED 禁止返回 result_ref"))
    else:
        if "result_ref" in obj and obj.get("result_ref") not in (None, ""):
            errors.append(err("STATUS_FIELD_FORBIDDEN", "result_ref", f"{status} 禁止返回 result_ref"))
        if "reason_code" in obj and obj.get("reason_code") not in (None, ""):
            errors.append(err("STATUS_FIELD_FORBIDDEN", "reason_code", f"{status} 禁止返回 reason_code"))
    return errors


def render_summary(report: dict) -> str:
    lines = [f"F09 CI 摘要 | rule={report.get('rule_version')} | ok={report.get('ok')}",
             f"changes={len(report.get('changes', []))} units={','.join(report.get('affected_units', []))}",
             f"required={','.join(report.get('required_checks', []))} errors={len(report.get('errors', []))}"]
    for g in GROUPS:
        grp = report.get("groups", {}).get(g, {})
        lines.append(f"{g}: hits={len(grp.get('hits', []))} errors={len(grp.get('errors', []))}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="F09 本地与 CI 同入口改动评估")
    ap.add_argument("--root", default=".")
    ap.add_argument("--changes", required=True, help="changes JSON 文件路径（base/head/affected_units 输入）")
    ap.add_argument("--affected-units", default="", help="逗号分隔的显式受影响单元")
    ap.add_argument("--executed-checks", default="", help="逗号分隔的已执行检查编号")
    ap.add_argument("--rules-root", default=None)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        raw = json.loads(Path(args.changes).read_text("utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("changes", raw.get("diff", []))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "INVALID_INPUT", "message": f"无法读取 changes: {exc}"}, ensure_ascii=False))
        return 2
    units = [u.strip() for u in args.affected_units.split(",") if u.strip()]
    executed = [c.strip() for c in args.executed_checks.split(",") if c.strip()]
    report = evaluate(root, raw, units, executed, args.rules_root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
