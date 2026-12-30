"""hh init-app: render an independent offline workspace/app from templates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import common as c

OWNER = "应用维护人"
TEMPLATES = c.FRAMEWORK_ROOT / "engineering/templates/app"


def _template(name: str, app_id: str, module_id: str) -> bytes:
    text = (TEMPLATES / name).read_text("utf8")
    return text.replace("{{app_id}}", app_id).replace("{{module_id}}", module_id).encode("utf8")


def _build_outputs(root: Path, app_id: str, module_id: str, delivery: str) -> dict[str, bytes]:
    if not __import__("re").fullmatch(r"[a-z][a-z0-9-]{0,47}", app_id):
        raise c.CliError("INVALID_APP_ID", "appId 必须是小写字母数字连字符且以字母开头", exit_code=2)
    if not __import__("re").fullmatch(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)+", module_id):
        raise c.CliError("INVALID_MODULE_ID", "moduleId 格式非法", exit_code=2)
    if delivery not in ("ui", "api"):
        raise c.CliError("INVALID_DELIVERY", "delivery 只能是 ui 或 api", exit_code=2)
    app_rel = f"apps/{app_id}/"
    schema_source = c.FRAMEWORK_ROOT / c.v.RUNTIME_CONFIG_SCHEMA
    if not schema_source.is_file():
        raise c.CliError("MISSING_FRAMEWORK_SCHEMA", "缺少 F05 公开运行配置 Schema", exit_code=2)
    runtime_bytes = schema_source.read_bytes()
    runtime_digest = c.sha256_bytes(runtime_bytes)
    contract_bytes = _template("app-contract.json.tmpl", app_id, module_id)
    contract_digest = c.sha256_bytes(contract_bytes)
    source_bytes = _template("src_index.ts.tmpl", app_id, module_id)
    test_bytes = _template("empty.test.ts.tmpl", app_id, module_id)
    cap_id = f"{module_id}.runtime"
    action_id = f"{module_id}.read"
    resources = []
    if delivery == "ui":
        resources = [
            {"resourceId": f"{app_id}.menu", "type": "MENU", "parentId": None, "title": f"{app_id} 菜单"},
            {"resourceId": f"{app_id}.page", "type": "PAGE", "parentId": f"{app_id}.menu", "title": f"{app_id} 首页"},
            {"resourceId": f"{app_id}.feature", "type": "FEATURE", "parentId": f"{app_id}.page",
             "title": "基础入口", "actionId": [action_id]},
        ]
    action = {
        "actionId": action_id, "capabilityId": cap_id, "kind": "READ_ONLY",
        "primary": True, "source": f"{app_rel}src/index.ts", "interfaceId": f"{app_id}.health",
    }
    if delivery == "ui":
        action["resourceId"] = f"{app_id}.feature"
    module = {
        "schemaVersion": "1.0", "moduleId": module_id, "semver": "1.0.0", "owner": OWNER,
        "description": f"由 hh init-app 生成的{delivery} 交付应用",
        "paths": [app_rel],
        "sources": [f"{app_rel}src/index.ts", f"{app_rel}tests/empty.test.ts"],
        "capabilities": [{
            "id": cap_id, "version": "1.0.0", "owner": OWNER,
            "delivery": {"API": True, "SDK": False, "STARTER": False, "UI": delivery == "ui", "SERVER": True},
            "contract": {"kind": "JSON_SCHEMA", "ref": f"{app_rel}app-contract.json", "version": "1.0.0", "digest": contract_digest},
            "authorization": {"actions": ["app.read"], "dataScope": "TENANT"},
            "errors": [{"code": "UNAVAILABLE", "retryable": True}],
            "idempotency": {"mode": "READ_ONLY", "semantics": "初始只读入口不产生副作用"},
            "timeoutMs": 1000, "optionalDependencies": [],
            "compatibilitySamples": [{"name": "init-health-v1", "contractVersion": "1.0.0",
                                       "request": {"method": "GET", "path": "/health"},
                                       "response": {"status": 200}}],
            "health": {"type": "HTTP_PROBE", "target": "/health", "condition": "status == 200"},
        }],
        "resources": resources,
        "interfaces": [{
            "interfaceId": f"{app_id}.health", "classification": "PUBLIC_PROTOCOL", "protocol": "HTTP",
            "method": "GET", "path": "/health", "operationId": "getHealth",
            "capabilityId": cap_id, "source": f"{app_rel}src/index.ts",
        }],
        "actions": [action],
        "writableDirs": [app_rel],
        "artifacts": [{"name": f"{app_id}-package", "kind": "STATIC" if delivery == "ui" else "PACKAGE",
                       "ref": f"{app_rel}app-contract.json", "digest": contract_digest}],
        "tests": [{"testId": "APP-INIT-001", "kind": "UNIT", "ref": f"{app_rel}tests/empty.test.ts"}],
    }
    platform = {
        "schemaVersion": "1.0", "appId": app_id, "displayName": f"{app_id} 示例应用", "owner": OWNER,
        "ruleVersion": "hh-governance/3.3.5", "targetBaseline": {"version": "0.1.0", "profile": "dev"},
        "products": [{"id": "hh", "name": "HH Framework"}],
        "entries": [{"entryId": "web" if delivery == "ui" else "api", "type": "WEB" if delivery == "ui" else "API",
                     "path": "/" if delivery == "ui" else "/health", "loginMode": "DEFAULT"}],
        "capabilities": [{"id": cap_id, "version": "1.0.0", "required": True}],
        "iam": {"mode": "DEFAULT", "tenantIsolation": "TENANT", "actions": ["app.read"]},
        "contracts": [{"id": f"{app_id}.contract", "kind": "JSON_SCHEMA", "ref": f"{app_rel}app-contract.json",
                       "version": "1.0.0", "digest": contract_digest}],
        "config": {"runtimeConfig": {"schemaRef": c.v.RUNTIME_CONFIG_SCHEMA,
                                      "schemaId": c.v.RUNTIME_CONFIG_ID,
                                      "schemaVersion": "1.0", "digest": runtime_digest}},
        "deployment": {"workload": f"{app_id}-server", "replicas": 1, "strategy": "ROLLING",
                       "configVersion": "2027.01.01-A"},
        "tests": [{"testId": "APP-INIT-001", "kind": "UNIT", "ref": f"{app_rel}tests/empty.test.ts"}],
        "writableDirs": [app_rel],
        "artifacts": [{"name": f"{app_id}-package", "kind": "STATIC" if delivery == "ui" else "PACKAGE",
                       "ref": f"{app_rel}app-contract.json", "digest": contract_digest}],
    }
    workspace = {
        "schemaVersion": "1.0", "workspaceId": app_id, "owner": OWNER,
        "framework": {"name": "hh-framework", "version": "0.1.0"},
        "template": {"id": "ant-design-pro", "version": "6.0.3"},
        "apps": [{"appId": app_id, "manifest": f"{app_rel}platform.yaml"}],
        "modules": [{"moduleId": module_id, "manifest": f"{app_rel}hh-module.json"}],
        "inputs": [f"{app_rel}platform.yaml", f"{app_rel}hh-module.json"],
        "allowedWritePaths": [app_rel, "generated/", "workspace.lock.json"],
    }
    import yaml
    def yaml_bytes(data) -> bytes:
        return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode("utf8")
    outputs = {
        f"{app_rel}src/index.ts": source_bytes,
        f"{app_rel}tests/empty.test.ts": test_bytes,
        f"{app_rel}app-contract.json": contract_bytes,
        f"{app_rel}hh-module.json": c.canonical_json(module),
        f"{app_rel}platform.yaml": yaml_bytes(platform),
        "workspace.yaml": yaml_bytes(workspace),
        c.v.RUNTIME_CONFIG_SCHEMA: runtime_bytes,
    }
    return outputs


def run(args: argparse.Namespace) -> tuple[int, dict]:
    root = c.resolve_root(args.root)
    workspace_arg = "workspace.yaml"
    existing_ws = root / workspace_arg
    # Derive moduleId from an existing workspace when repeating init-app without repeating flags.
    module_id = args.module_id
    if args.module_id is None:
        module_id = f"{args.app_id.replace('-', '.')}.app"
    outputs = _build_outputs(root, args.app_id, module_id, args.delivery)
    if existing_ws.is_file():
        try:
            existing = c.v.load_structured(existing_ws)
        except Exception as exc:  # noqa: BLE001
            raise c.CliError("WORKSPACE_CONFLICT", f"已有 workspace.yaml 无法解析：{exc}", exit_code=3) from exc
        if isinstance(existing, dict):
            ws_apps = existing.get("apps") or []
            ws_mods = existing.get("modules") or []
            if any(a.get("appId") == args.app_id for a in ws_apps if isinstance(a, dict)):
                # Repeat init-app for an existing app: only safe when rendered bytes are identical.
                declared_mods = [m.get("moduleId") for m in ws_mods if isinstance(m, dict)]
                if len(declared_mods) != 1 or not isinstance(declared_mods[0], str):
                    raise c.CliError("APP_EXISTS", f"应用 {args.app_id} 已存在且工作区结构不同", exit_code=3)
                module_id = args.module_id or declared_mods[0]
                outputs = _build_outputs(root, args.app_id, module_id, args.delivery)
    planned = c.plan_file_changes(root, outputs, ["apps/", "foundation/", "workspace.yaml", "generated/", "workspace.lock.json"])
    # For init-app reuse the generated workspace's own allowedWritePaths, not a permissive list.
    parsed_ws = c.v.load_structured(root / "workspace.yaml") if (root / "workspace.yaml").is_file() else None
    if parsed_ws is not None:
        allowed = parsed_ws.get("allowedWritePaths") or []
        # existing workspace may not yet allow foundation copy if conflicting; only check new app paths.
        planned = c.plan_file_changes(root, outputs, allowed + ["workspace.yaml", "foundation/"])
    c.apply_file_changes(root, outputs, planned)
    return 0, {
        "command": "init-app", "ok": True, "appId": args.app_id, "moduleId": module_id,
        "workspace": "workspace.yaml", "changed": bool(planned["pending"]),
        "files": sorted(outputs), "written": planned["pending"], "unchanged": planned["unchanged"],
    }