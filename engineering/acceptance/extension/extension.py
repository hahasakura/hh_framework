#!/usr/bin/env python3
"""R06 验收新增通用能力的 Agent 工作流：测试模块样例动作全链路夹具。

在隔离副本上把 `engineering/fixtures/extension/module.json` 同步到外层样例应用的
契约、导航、清单、字段、页面、授权、审计、迁移账本与测试清单；注入 API 漏绑、
旧迁移改写、样式漂移以及 V3-G07 的四类缺陷，分别验证独立拦截、恢复后重建同步、
原角色无自动扩权，以及平台源码/框架版本/历史基准零变更。
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = ROOT / "engineering" / "fixtures" / "extension"
MANIFEST_PATH = FIXTURE_ROOT / "module.json"
SAMPLE_APP = FIXTURE_ROOT / "sample-app"
PAGE_UI = FIXTURE_ROOT / "ui" / "page.json"
STYLE_BASELINE = FIXTURE_ROOT / "ui" / "style-baseline.json"
SYNC_CLI = Path(__file__).resolve().parent / "sync_cli.py"
VALIDATOR_PATH = ROOT / "engineering" / "schemas" / "validator.py"

PUBLIC_CLASSIFICATIONS = {"PUBLIC_PROTOCOL", "USER_OPERATION", "OPEN_CAPABILITY"}
PROTECTED_DIRS = ("platform", "foundation", "release", "contracts")
PROTECTED_FILES = (
    "package.json",
    "pom.xml",
    "build/web/rules/ui-baseline.json",
    "build/web/rules/ui-policy.json",
    "build/web/rules/ui-extensions.json",
)
BASELINE_DIR = "docs/07-测试与验收/基线"
INDUSTRY_TERMS = ("订单", "客户", "患者", "学生", "员工", "财务", "库存", "商品", "合同", "病历", "供应商", "发票")
EXPECTED_RULE = {
    "binding": "API_BINDING_MISSING",
    "classification": "PUBLIC_CLASSIFICATION_MISSING",
    "audit": "AUDIT_DECLARATION_MISSING",
    "frontend": "FRONTEND_ACTION_MISSING",
    "migration": "OLD_MIGRATION_MODIFIED",
    "style": "STYLE_DRIFT",
}
SURFACE_FILES = {
    "contract": "contracts/openapi.json",
    "navigation": "navigation.json",
    "catalog": "catalog/modules.json",
    "fields": "fields.json",
    "entry": "pages/routes.json",
    "entry_manifest": "entry/manifest.json",
    "authorization": "auth/roles.json",
    "audit": "audit/declarations.json",
    "test": "tests/manifest.json",
    "migration": "migrations/ledger.json",
}


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def tree_digest(base: Path) -> dict[str, str]:
    """返回目录下所有文件的相对路径→摘要，用于零变更与读回比对。"""
    out: dict[str, str] = {}
    if not base.is_dir():
        return out
    for path in sorted(base.rglob("*")):
        if path.is_file() and not any(part in {"__pycache__", ".git", "target", "node_modules"}
                                      for part in path.relative_to(base).parts):
            out[path.relative_to(base).as_posix()] = sha256_file(path)
    return out


def tree_snapshot(base: Path) -> dict[str, bytes]:
    return {p.relative_to(base).as_posix(): p.read_bytes()
            for p in sorted(base.rglob("*")) if p.is_file()}


def resolve_fixture_file(fixture_root: Path, rel: str) -> Path:
    """清单内路径以仓库根为基准；在临时副本中按测试模块目录回退解析。"""
    direct = fixture_root / rel
    if direct.exists():
        return direct
    prefix = "engineering/fixtures/extension/"
    if rel.startswith(prefix):
        return fixture_root / rel[len(prefix):]
    return direct


def digest_value(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(raw)


# ---------------------------------------------------------------------------
# 清单校验与语义规则（每条规则独立命中）
# ---------------------------------------------------------------------------

def _load_validator():
    if not VALIDATOR_PATH.is_file():
        return None
    try:
        sys.path.insert(0, str(VALIDATOR_PATH.parent))
        spec = importlib.util.spec_from_file_location("hh_r06_validator", VALIDATOR_PATH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 - 缺少 yaml/jsonschema 时退回内置结构校验
        return None


def validate_schema(manifest: Any, root: Path) -> list[dict]:
    """调用真实清单校验器；依赖不可用时执行等价的必填结构校验并标注来源。"""
    validator = _load_validator()
    if validator is not None:
        return list(validator.validate_module(manifest, root).get("errors") or [])
    errors: list[dict] = []
    required = ("schemaVersion", "moduleId", "semver", "owner", "paths", "sources",
                "capabilities", "resources", "interfaces", "actions", "writableDirs", "artifacts", "tests")
    if not isinstance(manifest, dict):
        return [{"code": "SCHEMA_TYPE", "path": "$", "message": "清单必须是对象"}]
    for key in required:
        if key not in manifest:
            errors.append({"code": "SCHEMA_REQUIRED", "path": f"$.{key}", "message": f"缺少必填字段：{key}"})
    if manifest.get("schemaVersion") != "1.0":
        errors.append({"code": "UNSUPPORTED_SCHEMA_VERSION", "path": "$.schemaVersion", "message": "只接受 1.0"})
    return errors


def semantic_rules(manifest: dict, ui_page: dict, style_baseline: dict, fixture_root: Path) -> list[dict]:
    """执行 R06 语义规则；每个缺陷只产生对应规则的错误，便于验证独立拦截。"""
    errors: list[dict] = []
    interfaces = manifest.get("interfaces") if isinstance(manifest.get("interfaces"), list) else []
    actions = manifest.get("actions") if isinstance(manifest.get("actions"), list) else []
    resources = manifest.get("resources") if isinstance(manifest.get("resources"), list) else []
    iface_by_id = {i.get("interfaceId"): i for i in interfaces if isinstance(i, dict)}

    # 规则 1：动作必须绑定到同能力的公开 HTTP 接口（API 漏绑）。
    for action in actions:
        if not isinstance(action, dict):
            continue
        if action.get("kind") == "SIDE_EFFECT" or action.get("primary") is True:
            aid = action.get("actionId", "?")
            iid = action.get("interfaceId")
            iface = iface_by_id.get(iid) if isinstance(iid, str) else None
            if not iid or iface is None or iface.get("capabilityId") != action.get("capabilityId"):
                errors.append({
                    "code": EXPECTED_RULE["binding"],
                    "path": f"actions[{aid}].interfaceId",
                    "message": f"动作 {aid} 未绑定到本能力已声明接口：{iid}",
                })

    # 规则 2：对前端/调用方公开的接口必须声明公开分类。
    for iface in interfaces:
        if not isinstance(iface, dict):
            continue
        if iface.get("classification") not in PUBLIC_CLASSIFICATIONS:
            errors.append({
                "code": EXPECTED_RULE["classification"],
                "path": f"interfaces[{iface.get('interfaceId', '?')}].classification",
                "message": f"接口 {iface.get('interfaceId')} 缺少公开分类：{iface.get('classification')}",
            })

    # 规则 3：写动作必须声明审计策略。
    for action in actions:
        if not isinstance(action, dict) or action.get("kind") != "SIDE_EFFECT":
            continue
        audit = action.get("audit")
        ok = (isinstance(audit, dict) and audit.get("mode") in {"METADATA_ONLY", "ALLOWLIST", "CHANGE_DIFF"}
              and isinstance(audit.get("owner"), str) and audit.get("owner", "").strip()
              and isinstance(audit.get("resource"), str) and audit.get("resource", "").strip())
        if not ok:
            errors.append({
                "code": EXPECTED_RULE["audit"],
                "path": f"actions[{action.get('actionId', '?')}].audit",
                "message": f"写动作 {action.get('actionId')} 缺少完整审计声明",
            })

    # 规则 4：主动作必须出现在前端 FEATURE 资源动作清单中（删除前端动作）。
    feature_actions: set[str] = set()
    for resource in resources:
        if isinstance(resource, dict) and resource.get("type") == "FEATURE":
            feature_actions.update(a for a in (resource.get("actionId") or []) if isinstance(a, str))
    for action in actions:
        if isinstance(action, dict) and action.get("primary") is True:
            if action.get("actionId") not in feature_actions:
                errors.append({
                    "code": EXPECTED_RULE["frontend"],
                    "path": "resources[FEATURE].actionId",
                    "message": f"前端动作缺少主动作绑定：{action.get('actionId')}",
                })

    # 规则 5：已落库迁移脚本禁止改写（校验和必须与清单声明一致）。
    migrations = manifest.get("migrations") if isinstance(manifest.get("migrations"), dict) else {}
    for script in migrations.get("scripts") or []:
        if not isinstance(script, dict):
            continue
        rel = script.get("file")
        if not isinstance(rel, str):
            continue
        target = resolve_fixture_file(fixture_root, rel)
        if not target.is_file() or sha256_file(target) != script.get("checksum"):
            errors.append({
                "code": EXPECTED_RULE["migration"],
                "path": rel,
                "message": f"旧迁移 {script.get('version')} 内容与清单校验和不一致，已落库迁移只能向前修复",
            })

    # 规则 6：页面样式只能使用基线主题变量，禁止硬编码颜色（样式漂移）。
    style = ui_page.get("style") if isinstance(ui_page.get("style"), dict) else {}
    allowed_tokens = set(style_baseline.get("allowedTokens") or [])
    allowed_layouts = set(style_baseline.get("allowedLayouts") or [])
    tokens = style.get("tokens") if isinstance(style.get("tokens"), list) else []
    for token in tokens:
        if token not in allowed_tokens:
            errors.append({
                "code": EXPECTED_RULE["style"],
                "path": "ui/page.json#style.tokens",
                "message": f"样式变量漂移，未在基线登记：{token}",
            })
    if style.get("layout") not in allowed_layouts:
        errors.append({
            "code": EXPECTED_RULE["style"],
            "path": "ui/page.json#style.layout",
            "message": f"布局漂移，未在基线登记：{style.get('layout')}",
        })
    patterns = [re.compile(p) for p in (style_baseline.get("forbiddenPatterns") or [])]
    for key, value in style.items():
        texts = [str(v) for v in value] if isinstance(value, list) else [str(value)]
        for text in texts:
            if any(p.search(text) for p in patterns):
                errors.append({
                    "code": EXPECTED_RULE["style"],
                    "path": f"ui/page.json#style.{key}",
                    "message": f"样式出现硬编码视觉常量：{text}",
                })

    return errors


def validate_inputs(fixture_root: Path) -> tuple[dict | None, dict | None, dict | None, list[dict], str]:
    """校验清单结构、语义规则与页面/样式基线，返回 (manifest, ui_page, style, errors, validator)。"""
    manifest_path = resolve_fixture_file(fixture_root, "module.json")
    if manifest_path.is_file():
        manifest = load_json(manifest_path)
    else:
        manifest = None
    ui_page = load_json(resolve_fixture_file(fixture_root, "ui/page.json"))
    style_baseline = load_json(resolve_fixture_file(fixture_root, "ui/style-baseline.json"))
    if manifest is None:
        return None, ui_page, style_baseline, [{"code": "MANIFEST_MISSING", "path": "module.json",
                                               "message": "缺少模块清单"}], "none"
    errors = semantic_rules(manifest, ui_page, style_baseline, fixture_root)
    if errors:
        return manifest, ui_page, style_baseline, errors, "semantic-rules"
    schema_errors = validate_schema(manifest, ROOT)
    validator_name = "engineering/schemas/validator.py" if _load_validator() is not None else "builtin-fallback"
    if schema_errors:
        return manifest, ui_page, style_baseline, schema_errors, validator_name
    return manifest, ui_page, style_baseline, [], validator_name


# ---------------------------------------------------------------------------
# 清单同步：安装、撤回、重建
# ---------------------------------------------------------------------------

def _read(workspace: Path, rel: str) -> Any:
    return load_json(workspace / rel)


def _write(workspace: Path, rel: str, data: Any, backups: dict[str, str]) -> None:
    target = workspace / rel
    if rel not in backups:
        backups[rel] = target.read_bytes().decode("utf-8") if target.is_file() else ""
    dump_json(target, data)


def _routes(manifest: dict, ui_page: dict) -> list[str]:
    resources = manifest.get("resources") or []
    page_ids = {r.get("resourceId") for r in resources if isinstance(r, dict) and r.get("type") == "PAGE"}
    menu_ids = {r.get("resourceId") for r in resources if isinstance(r, dict) and r.get("type") == "MENU"}
    assert page_ids, "缺少 PAGE 资源"
    assert menu_ids, "缺少 MENU 资源"
    return sorted(page_ids)


def install(workspace: Path, fixture_root: Path) -> dict:
    """在独立副本上把样例动作同步到外层样例应用各交付面。"""
    manifest, ui_page, style_baseline, errors, validator_name = validate_inputs(fixture_root)
    if errors:
        return {"ok": False, "exit_code": 3, "action": "install", "rules": errors,
                "validator": validator_name, "workspace_changed": False}
    assert manifest is not None and ui_page is not None and style_baseline is not None
    module_id = manifest["moduleId"]
    state_dir = workspace / "modules" / module_id
    state_file = state_dir / "install.json"
    if state_file.is_file():
        # 已安装则先按原状态撤回再重建，保证重建可同步且无重复条目
        withdraw(workspace)

    backups: dict[str, str] = {}
    surfaces: list[str] = []
    changed: list[str] = []

    # 1) 契约：HTTP 接口写入 OpenAPI
    openapi = _read(workspace, SURFACE_FILES["contract"])
    for iface in manifest.get("interfaces") or []:
        if iface.get("protocol") != "HTTP":
            continue
        path = iface["path"]
        openapi.setdefault("paths", {}).setdefault(path, {})[iface["method"].lower()] = {
            "operationId": iface["operationId"],
            "x-hh-interface": iface["interfaceId"],
            "x-hh-classification": iface["classification"],
        }
    _write(workspace, SURFACE_FILES["contract"], openapi, backups)
    surfaces.append("contract")
    changed.append(SURFACE_FILES["contract"])

    # 2) 导航与菜单：MENU→PAGE 资源树写入导航
    nav = _read(workspace, SURFACE_FILES["navigation"])
    resources = manifest.get("resources") or []
    page_res = [r for r in resources if r.get("type") == "PAGE"]
    menu_res = [r for r in resources if r.get("type") == "MENU"]
    for menu in menu_res:
        children = [p["resourceId"] for p in page_res if p.get("parentId") == menu["resourceId"]]
        nav.setdefault("menus", []).append({"resourceId": menu["resourceId"], "title": menu.get("title", ""),
                                            "children": children})
    for page in page_res:
        route = ui_page.get("route") if page["resourceId"] == ui_page.get("pageId") else f"/{page['resourceId']}"
        nav.setdefault("pages", []).append({"resourceId": page["resourceId"], "title": page.get("title", ""),
                                            "route": route})
    _write(workspace, SURFACE_FILES["navigation"], nav, backups)
    surfaces.append("navigation")
    changed.append(SURFACE_FILES["navigation"])

    # 3) 清单目录：模块、能力与动作（默认不授权）
    catalog = _read(workspace, SURFACE_FILES["catalog"])
    catalog.setdefault("modules", []).append({
        "moduleId": module_id,
        "semver": manifest.get("semver"),
        "capabilities": [c.get("id") for c in manifest.get("capabilities") or []],
        "actions": [a.get("actionId") for a in manifest.get("actions") or []],
    })
    _write(workspace, SURFACE_FILES["catalog"], catalog, backups)
    surfaces.append("catalog")
    changed.append(SURFACE_FILES["catalog"])

    # 4) 字段：页面字段描述写入字段清单
    fields = _read(workspace, SURFACE_FILES["fields"])
    fields.setdefault("fields", {})[ui_page.get("pageId", "page.sample")] = copy.deepcopy(ui_page.get("fields") or [])
    _write(workspace, SURFACE_FILES["fields"], fields, backups)
    surfaces.append("fields")
    changed.append(SURFACE_FILES["fields"])

    # 5) 页面与实际入口：路由与入口清单
    routes = _read(workspace, SURFACE_FILES["entry"])
    routes.setdefault("routes", []).append({
        "entryId": "web",
        "path": ui_page.get("route"),
        "pageId": ui_page.get("pageId"),
        "title": ui_page.get("title"),
        "actions": [a.get("actionId") for a in manifest.get("actions") or [] if a.get("primary") is True],
    })
    _write(workspace, SURFACE_FILES["entry"], routes, backups)
    entry = _read(workspace, SURFACE_FILES["entry_manifest"])
    entry.setdefault("routes", []).append(ui_page.get("route"))
    _write(workspace, SURFACE_FILES["entry_manifest"], entry, backups)
    surfaces.append("entry")
    changed.extend([SURFACE_FILES["entry"], SURFACE_FILES["entry_manifest"]])

    # 6) 授权：新增动作进入目录但默认不授予，现有角色授权保持不变
    roles = _read(workspace, SURFACE_FILES["authorization"])
    for action in manifest.get("actions") or []:
        roles.setdefault("actionCatalog", []).append({"actionId": action.get("actionId"), "defaultGranted": False})
    _write(workspace, SURFACE_FILES["authorization"], roles, backups)
    surfaces.append("authorization")
    changed.append(SURFACE_FILES["authorization"])

    # 7) 审计声明：写动作的审计策略写入声明清单
    audit_doc = _read(workspace, SURFACE_FILES["audit"])
    for action in manifest.get("actions") or []:
        if action.get("kind") != "SIDE_EFFECT":
            continue
        policy = action.get("audit") or {}
        audit_doc.setdefault("declarations", []).append({
            "actionId": action.get("actionId"),
            "mode": policy.get("mode"),
            "owner": policy.get("owner"),
            "resource": policy.get("resource"),
            "fields": policy.get("fields") or [],
        })
    _write(workspace, SURFACE_FILES["audit"], audit_doc, backups)
    surfaces.append("audit")
    changed.append(SURFACE_FILES["audit"])

    # 8) 测试清单：登记样例动作测试
    tests_doc = _read(workspace, SURFACE_FILES["test"])
    for item in manifest.get("tests") or []:
        tests_doc.setdefault("tests", []).append({"testId": item.get("testId"), "kind": item.get("kind"),
                                                  "ref": item.get("ref")})
    _write(workspace, SURFACE_FILES["test"], tests_doc, backups)
    surfaces.append("test")
    changed.append(SURFACE_FILES["test"])

    # 9) 迁移账本：记录已落库迁移校验和
    ledger = _read(workspace, SURFACE_FILES["migration"])
    for script in (manifest.get("migrations") or {}).get("scripts") or []:
        ledger.setdefault("applied", []).append({"version": script.get("version"),
                                                 "checksum": script.get("checksum")})
    _write(workspace, SURFACE_FILES["migration"], ledger, backups)
    surfaces.append("migration")
    changed.append(SURFACE_FILES["migration"])

    # 影响集：按变更文件映射受影响交付面并逐面读回断言
    impact = sorted({rel for rel in changed})
    impacted_surfaces = sorted({name for name, rel in SURFACE_FILES.items() if rel in impact})
    readback = verify_surfaces(workspace, manifest, ui_page)

    state = {
        "moduleId": module_id,
        "semver": manifest.get("semver"),
        "manifestDigest": sha256_bytes(json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")),
        "uiDigest": sha256_bytes(json.dumps(ui_page, ensure_ascii=False, sort_keys=True).encode("utf-8")),
        "surfaces": surfaces,
        "impact": impact,
        "impactedSurfaces": impacted_surfaces,
        "backups": backups,
        "readback": readback,
    }
    state["outputsDigest"] = digest_value({k: state[k] for k in ("moduleId", "semver", "manifestDigest", "uiDigest", "surfaces")})
    dump_json(state_file, state)
    return {
        "ok": True,
        "exit_code": 0,
        "action": "install",
        "moduleId": module_id,
        "validator": validator_name,
        "outputsDigest": state["outputsDigest"],
        "manifestDigest": state["manifestDigest"],
        "surfaces": surfaces,
        "impact": impact,
        "impactedSurfaces": impacted_surfaces,
        "readback": readback,
        "changedFiles": sorted(set(changed)),
        "rules": [],
    }


def withdraw(workspace: Path) -> dict:
    """按安装状态撤回全部同步产物，恢复到安装前的基线状态。"""
    modules_dir = workspace / "modules"
    state_file = None
    if modules_dir.is_dir():
        for candidate in sorted(modules_dir.glob("*/install.json")):
            state_file = candidate
            break
    if state_file is None:
        return {"ok": True, "exit_code": 0, "action": "withdraw", "restored": [], "already_withdrawn": True}
    state = load_json(state_file)
    restored: list[str] = []
    for rel, original in (state.get("backups") or {}).items():
        target = workspace / rel
        if original == "":
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("w", encoding="utf-8", newline="") as handle:
                handle.write(original)
        restored.append(rel)
    for leftover in sorted(modules_dir.glob("*/"), reverse=True):
        shutil.rmtree(leftover, ignore_errors=True)
    try:
        modules_dir.rmdir()
    except OSError:
        pass
    return {"ok": True, "exit_code": 0, "action": "withdraw", "restored": sorted(restored)}


def check_only(fixture_root: Path) -> dict:
    """只读校验清单与规则，不写任何交付面。"""
    manifest, ui_page, style_baseline, errors, validator_name = validate_inputs(fixture_root)
    return {"ok": not errors, "exit_code": 0 if not errors else 3, "action": "check",
            "validator": validator_name, "rules": errors}


def verify_surfaces(workspace: Path, manifest: dict, ui_page: dict) -> dict[str, bool]:
    """按影响集逐面读回，确认样例动作真实写入各交付面。"""
    action_ids = [a.get("actionId") for a in manifest.get("actions") or []]
    primary = [a.get("actionId") for a in manifest.get("actions") or [] if a.get("primary") is True]
    interfaces = manifest.get("interfaces") or []
    module_id = manifest["moduleId"]

    openapi = _read(workspace, SURFACE_FILES["contract"])
    contract_ok = all(
        (openapi.get("paths", {}).get(i["path"], {}).get(i["method"].lower(), {}) or {}).get("operationId") == i["operationId"]
        for i in interfaces if i.get("protocol") == "HTTP"
    )

    nav = _read(workspace, SURFACE_FILES["navigation"])
    menu_ids = {m.get("resourceId") for m in nav.get("menus", [])}
    page_ids = {p.get("resourceId") for p in nav.get("pages", [])}
    menu_res = {r.get("resourceId") for r in manifest.get("resources") or [] if r.get("type") == "MENU"}
    page_res = {r.get("resourceId") for r in manifest.get("resources") or [] if r.get("type") == "PAGE"}
    navigation_ok = menu_res <= menu_ids and page_res <= page_ids and ui_page.get("route") in {p.get("route") for p in nav.get("pages", [])}

    catalog = _read(workspace, SURFACE_FILES["catalog"])
    catalog_ok = any(m.get("moduleId") == module_id and set(action_ids) <= set(m.get("actions") or [])
                     for m in catalog.get("modules", []))

    fields = _read(workspace, SURFACE_FILES["fields"])
    fields_ok = fields.get("fields", {}).get(ui_page.get("pageId")) == ui_page.get("fields")

    routes = _read(workspace, SURFACE_FILES["entry"])
    entry = _read(workspace, SURFACE_FILES["entry_manifest"])
    entry_ok = any(r.get("path") == ui_page.get("route") and set(primary) <= set(r.get("actions") or [])
                   for r in routes.get("routes", [])) and ui_page.get("route") in (entry.get("routes") or [])

    roles = _read(workspace, SURFACE_FILES["authorization"])
    catalog_actions = {a.get("actionId"): a.get("defaultGranted") for a in roles.get("actionCatalog", [])}
    authorization_ok = all(catalog_actions.get(aid) is False for aid in action_ids) and all(
        aid not in grant for role in roles.get("roles", []) for aid in action_ids for grant in role.get("grants", [])
    )

    audit_doc = _read(workspace, SURFACE_FILES["audit"])
    audit_ids = {d.get("actionId") for d in audit_doc.get("declarations", [])}
    audit_ok = all(a.get("actionId") in audit_ids for a in manifest.get("actions") or [] if a.get("kind") == "SIDE_EFFECT")

    tests_doc = _read(workspace, SURFACE_FILES["test"])
    test_ids = {t.get("testId") for t in tests_doc.get("tests", [])}
    test_ok = all(t.get("testId") in test_ids for t in manifest.get("tests") or [])

    ledger = _read(workspace, SURFACE_FILES["migration"])
    versions = {a.get("version") for a in ledger.get("applied", [])}
    migration_ok = all(s.get("version") in versions for s in (manifest.get("migrations") or {}).get("scripts") or [])

    return {
        "contract": contract_ok,
        "navigation": navigation_ok,
        "catalog": catalog_ok,
        "fields": fields_ok,
        "entry": entry_ok,
        "authorization": authorization_ok,
        "audit": audit_ok,
        "test": test_ok,
        "migration": migration_ok,
    }


# ---------------------------------------------------------------------------
# 反例注入与子进程执行（记录真实退出码）
# ---------------------------------------------------------------------------

def run_sync(workspace: Path, fixture_root: Path, action: str) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", str(SYNC_CLI), "--workspace", str(workspace),
         "--fixture-root", str(fixture_root), "--action", action],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env,
    )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    payload: dict = {}
    if lines:
        try:
            payload = json.loads(lines[-1])
        except json.JSONDecodeError:
            payload = {"raw": lines[-1]}
    return proc.returncode, payload


def copy_fixture(dest: Path) -> Path:
    """复制测试模块夹具到临时目录，保证反例注入不触碰仓库源码。"""
    target = dest / "engineering" / "fixtures" / "extension"
    shutil.copytree(FIXTURE_ROOT, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return target


def copy_workspace(dest: Path) -> Path:
    workspace = dest / "workspace"
    shutil.copytree(SAMPLE_APP, workspace)
    return workspace


def mutate_manifest(fixture: Path, mutator) -> Path:
    path = fixture / "module.json"
    data = load_json(path)
    mutator(data)
    dump_json(path, data)
    return path


def inject_binding(fixture: Path) -> str:
    def mutate(data: dict) -> None:
        for action in data["actions"]:
            if action.get("kind") == "SIDE_EFFECT":
                action.pop("interfaceId", None)
    return mutate_manifest(fixture, mutate).relative_to(fixture.parents[2]).as_posix()


def inject_classification(fixture: Path) -> str:
    def mutate(data: dict) -> None:
        for iface in data["interfaces"]:
            if iface["interfaceId"] == "http.sample.submit":
                iface["classification"] = "INTERNAL_CAPABILITY"
    return mutate_manifest(fixture, mutate).relative_to(fixture.parents[2]).as_posix()


def inject_audit(fixture: Path) -> str:
    def mutate(data: dict) -> None:
        for action in data["actions"]:
            if action.get("kind") == "SIDE_EFFECT":
                action.pop("audit", None)
    return mutate_manifest(fixture, mutate).relative_to(fixture.parents[2]).as_posix()


def inject_frontend(fixture: Path) -> str:
    def mutate(data: dict) -> None:
        for resource in data["resources"]:
            if resource.get("type") == "FEATURE":
                resource["actionId"] = [a for a in resource.get("actionId", []) if a != "sample.action.submit"]
    return mutate_manifest(fixture, mutate).relative_to(fixture.parents[2]).as_posix()


def inject_migration(fixture: Path) -> str:
    path = fixture / "migrations" / "V1__sample_action.sql"
    path.write_text(path.read_text(encoding="utf-8") + "-- 改写已落库迁移\n", encoding="utf-8")
    return "engineering/fixtures/extension/migrations/V1__sample_action.sql"


def inject_style(fixture: Path) -> str:
    path = fixture / "ui" / "page.json"
    page = load_json(path)
    page["style"]["tokens"] = ["#ff0000", "--hh-space-4"]
    dump_json(path, page)
    return "engineering/fixtures/extension/ui/page.json"


INJECTIONS = {
    "binding": inject_binding,
    "classification": inject_classification,
    "audit": inject_audit,
    "frontend": inject_frontend,
    "migration": inject_migration,
    "style": inject_style,
}


def run_injection(kind: str) -> dict:
    """在独立副本注入单一缺陷，返回退出码、命中规则、变更文件与读回结果。"""
    with tempfile.TemporaryDirectory(prefix=f"hh-r06-{kind}-") as td:
        base = Path(td)
        fixture = copy_fixture(base)
        workspace = copy_workspace(base)
        baseline = tree_snapshot(workspace)
        changed_file = INJECTIONS[kind](fixture)
        rc, payload = run_sync(workspace, fixture, "install")
        rules = payload.get("rules") or []
        codes = sorted({r.get("code") for r in rules if isinstance(r, dict)})
        paths = sorted({r.get("path") for r in rules if isinstance(r, dict)})
        after = tree_snapshot(workspace)
        return {
            "kind": kind,
            "exit_code": rc,
            "codes": codes,
            "rule_paths": paths,
            "changed_file": changed_file,
            "rules": rules,
            "workspace_unchanged": after == baseline,
            "ok": payload.get("ok") is False,
        }


# ---------------------------------------------------------------------------
# AC 用例
# ---------------------------------------------------------------------------

def _baseline_snapshot() -> dict[str, bytes]:
    return tree_snapshot(SAMPLE_APP)


def run_all() -> dict[str, dict[str, dict[str, str]]]:
    groups: dict[str, dict[str, dict[str, str]]] = {"AC01": {}, "AC02": {}, "AC03": {}, "V3-G07": {}}

    def add(group: str, name: str, ok: bool, detail: str) -> None:
        groups[group][name] = {"status": "passed" if ok else "failed", "detail": detail[:1000]}

    # 平台源码、框架版本、历史基准在全部场景前后的快照
    protected_before = {d: tree_digest(ROOT / d) for d in PROTECTED_DIRS}
    protected_before["baseline_dir"] = tree_digest(ROOT / BASELINE_DIR)
    protected_files_before = {f: sha256_file(ROOT / f) for f in PROTECTED_FILES if (ROOT / f).is_file()}
    package_before = load_json(ROOT / "package.json").get("version") if (ROOT / "package.json").is_file() else None

    # ---- AC01：合法增量安装、撤回、再装、默认无授权 ----
    with tempfile.TemporaryDirectory(prefix="hh-r06-ac01-") as td:
        base = Path(td)
        fixture = copy_fixture(base)
        workspace = copy_workspace(base)
        baseline = tree_snapshot(workspace)
        roles_baseline = copy.deepcopy(load_json(workspace / SURFACE_FILES["authorization"]))

        rc1, first = run_sync(workspace, fixture, "install")
        installed_snapshot = tree_snapshot(workspace)
        readback = first.get("readback") or {}
        surfaces_ok = bool(readback) and all(readback.values())
        expected_surfaces = {"contract", "navigation", "catalog", "fields", "entry", "authorization", "audit", "test", "migration"}
        impact_ok = expected_surfaces <= set(first.get("impactedSurfaces") or []) and bool(first.get("impact")) and first.get("validator") in {
            "engineering/schemas/validator.py", "builtin-fallback"}
        add("AC01", "ac01-valid-increment-install-surfaces", rc1 == 0 and first.get("ok") is True and surfaces_ok and impact_ok,
            f"exit={rc1} surfaces={readback} impact={first.get('impactedSurfaces')} validator={first.get('validator')}")

        rc2, withdrawn = run_sync(workspace, fixture, "withdraw")
        restored = tree_snapshot(workspace) == baseline
        add("AC01", "ac01-withdraw-restores-baseline", rc2 == 0 and withdrawn.get("ok") is True and restored,
            f"exit={rc2} restored={restored} files={len(withdrawn.get('restored') or [])}")

        rc3, second = run_sync(workspace, fixture, "install")
        reinstalled_snapshot = tree_snapshot(workspace)
        same_digest = first.get("outputsDigest") == second.get("outputsDigest")
        add("AC01", "ac01-reinstall-idempotent",
            rc3 == 0 and second.get("ok") is True and same_digest and reinstalled_snapshot == installed_snapshot,
            f"exit={rc3} digest={first.get('outputsDigest')} same={same_digest}")

        roles_after = load_json(workspace / SURFACE_FILES["authorization"])
        roles_unchanged = roles_after.get("roles") == roles_baseline.get("roles")
        new_actions = [a for a in roles_after.get("actionCatalog", []) if a.get("actionId", "").startswith("sample.action.")]
        default_deny = len(new_actions) == 2 and all(a.get("defaultGranted") is False for a in new_actions)
        add("AC01", "ac01-existing-roles-no-auto-grant",
            roles_unchanged and default_deny and all("sample.action." not in g for r in roles_after.get("roles", []) for g in r.get("grants", [])),
            f"roles_unchanged={roles_unchanged} default_deny={default_deny} new_actions={len(new_actions)}")

    # 三个反例独立拦截
    binding = run_injection("binding")
    migration = run_injection("migration")
    style = run_injection("style")
    add("AC01", "ac01-api-unbound-blocked",
        binding["exit_code"] == 3 and binding["codes"] == [EXPECTED_RULE["binding"]] and binding["workspace_unchanged"],
        f"exit={binding['exit_code']} codes={binding['codes']} unchanged={binding['workspace_unchanged']}")
    add("AC01", "ac01-old-migration-modified-blocked",
        migration["exit_code"] == 3 and migration["codes"] == [EXPECTED_RULE["migration"]] and migration["workspace_unchanged"],
        f"exit={migration['exit_code']} codes={migration['codes']} unchanged={migration['workspace_unchanged']}")
    add("AC01", "ac01-style-drift-blocked",
        style["exit_code"] == 3 and style["codes"] == [EXPECTED_RULE["style"]] and style["workspace_unchanged"],
        f"exit={style['exit_code']} codes={style['codes']} unchanged={style['workspace_unchanged']}")
    expected_sets = {EXPECTED_RULE["binding"], EXPECTED_RULE["migration"], EXPECTED_RULE["style"]}
    actual_sets = [set(x["codes"]) for x in (binding, migration, style)]
    independent = all(len(s) == 1 for s in actual_sets) and set().union(*actual_sets) == expected_sets
    add("AC01", "ac01-counterexamples-independent", independent,
        f"rules={[x['codes'] for x in (binding, migration, style)]}")

    # ---- AC02：平台源码、框架版本、历史基准零变更 ----
    protected_after = {d: tree_digest(ROOT / d) for d in PROTECTED_DIRS}
    protected_after["baseline_dir"] = tree_digest(ROOT / BASELINE_DIR)
    dirs_unchanged = all(protected_before[d] == protected_after[d] and protected_before[d] for d in PROTECTED_DIRS)
    add("AC02", "ac02-platform-sources-unchanged",
        dirs_unchanged and protected_before["baseline_dir"] == protected_after["baseline_dir"],
        "platform/foundation/release/contracts/baseline_dir 前后摘要一致，文件数=" +
        str({d: len(protected_before[d]) for d in (*PROTECTED_DIRS, "baseline_dir")}))
    protected_files_after = {f: sha256_file(ROOT / f) for f in PROTECTED_FILES if (ROOT / f).is_file()}
    package_after = load_json(ROOT / "package.json").get("version") if (ROOT / "package.json").is_file() else None
    add("AC02", "ac02-framework-version-unchanged",
        protected_files_before == protected_files_after and package_before == package_after and package_after is not None,
        f"package.version={package_after} 受保护文件={sorted(protected_files_before)}")
    baseline_doc = load_json(ROOT / "build/web/rules/ui-baseline.json")
    policy_digest_ok = baseline_doc.get("policyDigest") == sha256_file(ROOT / "build/web/rules/ui-policy.json")
    add("AC02", "ac02-historical-baselines-unchanged",
        protected_before["baseline_dir"] == protected_after["baseline_dir"] and policy_digest_ok,
        f"policyDigest_match={policy_digest_ok} baseline_files={len(protected_before['baseline_dir'])}")

    scan_files = [FIXTURE_ROOT / "src" / "api.py", FIXTURE_ROOT / "src" / "action.py", SYNC_CLI]
    internal_hits: list[str] = []
    for path in scan_files:
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?m)^\s*(?:from|import)\s+hh\.", text):
            internal_hits.append(path.name)
    # 验收脚本自身只检查是否引用底座内部实现包，不把规则文本当作命中
    if re.search(r"(?m)^\s*(?:from|import)\s+hh\.", Path(__file__).read_text(encoding="utf-8")):
        internal_hits.append(Path(__file__).name)
    for path in (FIXTURE_ROOT / "src").glob("*"):
        if path.is_file():
            fixture_text = path.read_text(encoding="utf-8")
            if "foundation/web/components" in fixture_text or "HHForm" in fixture_text:
                internal_hits.append(path.name)
    add("AC02", "ac02-no-internal-impl-copied", not internal_hits,
        "测试模块仅使用标准库与公开契约" if not internal_hits else f"命中：{internal_hits}")

    industry_hits: list[str] = []
    for path in [MANIFEST_PATH, FIXTURE_ROOT / "src" / "api.py", FIXTURE_ROOT / "src" / "action.py",
                 FIXTURE_ROOT / "ui" / "page.json", FIXTURE_ROOT / "contract" / "sample-action.json"]:
        text = path.read_text(encoding="utf-8")
        for term in INDUSTRY_TERMS:
            if term in text:
                industry_hits.append(f"{path.name}:{term}")
    add("AC02", "ac02-no-industry-entity", not industry_hits,
        "样例仅含通用动作与合成记录" if not industry_hits else f"命中：{industry_hits}")

    # ---- AC03：V3-G07 四类缺陷独立拦截与恢复同步 ----
    classification = run_injection("classification")
    audit = run_injection("audit")
    frontend = run_injection("frontend")
    add("AC03", "ac03-remove-binding-blocked",
        binding["exit_code"] == 3 and binding["codes"] == [EXPECTED_RULE["binding"]],
        f"exit={binding['exit_code']} codes={binding['codes']} path={binding['rule_paths']}")
    add("AC03", "ac03-remove-classification-blocked",
        classification["exit_code"] == 3 and classification["codes"] == [EXPECTED_RULE["classification"]],
        f"exit={classification['exit_code']} codes={classification['codes']} path={classification['rule_paths']}")
    add("AC03", "ac03-remove-audit-blocked",
        audit["exit_code"] == 3 and audit["codes"] == [EXPECTED_RULE["audit"]],
        f"exit={audit['exit_code']} codes={audit['codes']} path={audit['rule_paths']}")
    add("AC03", "ac03-remove-frontend-action-blocked",
        frontend["exit_code"] == 3 and frontend["codes"] == [EXPECTED_RULE["frontend"]],
        f"exit={frontend['exit_code']} codes={frontend['codes']} path={frontend['rule_paths']}")

    four = {"binding": binding, "classification": classification, "audit": audit, "frontend": frontend}
    four_independent = all(
        item["exit_code"] == 3 and item["codes"] == [EXPECTED_RULE[kind]] for kind, item in four.items()
    ) and len({EXPECTED_RULE[kind] for kind in four}) == 4
    add("AC03", "ac03-defects-independently-blocked", four_independent,
        "four_rules=" + json.dumps({k: v["codes"] for k, v in four.items()}, ensure_ascii=False))

    with tempfile.TemporaryDirectory(prefix="hh-r06-restore-") as td:
        base = Path(td)
        fixture = copy_fixture(base)
        workspace = copy_workspace(base)
        roles_before = copy.deepcopy(load_json(workspace / SURFACE_FILES["authorization"]))
        # 依次注入并恢复缺陷，验证恢复后重建可同步
        for kind in ("binding", "classification", "audit", "frontend"):
            broken_fixture = copy_fixture(base / f"broken-{kind}")
            INJECTIONS[kind](broken_fixture)
            rc_bad, _ = run_sync(workspace, broken_fixture, "install")
            if rc_bad != 3:
                add("AC03", "ac03-restore-rebuild-syncs", False, f"缺陷 {kind} 未拦截：exit={rc_bad}")
                break
        else:
            rc, restored_payload = run_sync(workspace, fixture, "install")
            roles_after = load_json(workspace / SURFACE_FILES["authorization"])
            add("AC03", "ac03-restore-rebuild-syncs",
                rc == 0 and restored_payload.get("ok") is True and all((restored_payload.get("readback") or {}).values()),
                f"exit={rc} readback={restored_payload.get('readback')}")
            add("AC03", "ac03-restore-no-new-role-grant",
                roles_after.get("roles") == roles_before.get("roles") and all(
                    a.get("defaultGranted") is False for a in roles_after.get("actionCatalog", [])
                    if a.get("actionId", "").startswith("sample.action.")),
                f"roles_unchanged={roles_after.get('roles') == roles_before.get('roles')}")

    # ---- V3-G07：变更文件、命中规则、反例退出码、资源读回 ----
    exit_codes = {kind: item["exit_code"] for kind, item in four.items()}
    add("V3-G07", "v3g07-four-defects-blocked-exit-codes",
        all(code == 3 for code in exit_codes.values()) and four_independent,
        f"exit_codes={exit_codes}")
    hits = {kind: {"changed_file": item["changed_file"], "rule": item["codes"], "path": item["rule_paths"]}
            for kind, item in four.items()}
    hit_ok = all(
        item["changed_file"] == "engineering/fixtures/extension/module.json"
        and item["codes"] == [EXPECTED_RULE[kind]] and item["rule_paths"]
        for kind, item in four.items()
    )
    add("V3-G07", "v3g07-changed-files-and-rule-hits", hit_ok, json.dumps(hits, ensure_ascii=False))
    add("V3-G07", "v3g07-resource-readback-unchanged",
        all(item["workspace_unchanged"] for item in four.values()),
        "blocked_readback=" + json.dumps({k: v["workspace_unchanged"] for k, v in four.items()}))
    with tempfile.TemporaryDirectory(prefix="hh-r06-v3g07-") as td:
        base = Path(td)
        fixture = copy_fixture(base)
        workspace = copy_workspace(base)
        roles_baseline = copy.deepcopy(load_json(workspace / SURFACE_FILES["authorization"]))
        rc, payload = run_sync(workspace, fixture, "install")
        readback = payload.get("readback") or {}
        roles_after = load_json(workspace / SURFACE_FILES["authorization"])
        surfaces = ("contract", "navigation", "catalog", "fields", "entry", "authorization", "audit", "test", "migration")
        add("V3-G07", "v3g07-correct-version-sync-default-deny",
            rc == 0 and payload.get("ok") is True and all(readback.get(s) is True for s in surfaces)
            and roles_after.get("roles") == roles_baseline.get("roles")
            and all(a.get("defaultGranted") is False for a in roles_after.get("actionCatalog", [])
                    if a.get("actionId", "").startswith("sample.action.")),
            f"exit={rc} readback={readback} roles_unchanged={roles_after.get('roles') == roles_baseline.get('roles')}")

    return groups


if __name__ == "__main__":
    print(json.dumps(run_all(), ensure_ascii=False, indent=2))
