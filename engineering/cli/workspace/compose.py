"""hh compose: deterministic offline resource/source manifests and workspace lock."""
from __future__ import annotations

import argparse
from pathlib import Path

from . import common as c


def _validate_workspace(root: Path, workspace_rel: str, lock_bytes: bytes | None = None):
    workspace = c.load_manifest(root, workspace_rel)
    ws_errors = c.v.validate_workspace(workspace, root).get("errors", [])
    if ws_errors:
        raise c.CliError("INVALID_WORKSPACE", "workspace.yaml 校验失败", ws_errors, exit_code=2)
    lock_doc = None
    bundle = c.v.validate_workspace_bundle(workspace, None, root)
    if bundle.get("errors"):
        raise c.CliError("INVALID_WORKSPACE", "工作区或清单校验失败", bundle["errors"][:20], exit_code=2)
    # Re-validate lock bytes in memory later after files exist; schema + digest fields are checked here.
    if lock_bytes is not None:
        lock_doc = c.parse_text(lock_bytes.decode("utf8"))
        lock_errors = c.v.schema_errors("workspace-lock", lock_doc)
        if lock_errors:
            raise c.CliError("INVALID_LOCK", "生成的工作区锁格式非法", lock_errors, exit_code=2)
    return workspace, bundle


def build_outputs(root: Path, workspace_rel: str = "workspace.yaml") -> tuple[dict, dict]:
    workspace = c.load_manifest(root, workspace_rel)
    ws_errors = c.v.validate_workspace(workspace, root).get("errors", [])
    if ws_errors:
        raise c.CliError("INVALID_WORKSPACE", "workspace.yaml 校验失败", ws_errors, exit_code=2)
    bundle = c.v.validate_workspace_bundle(workspace, None, root)
    if bundle.get("errors"):
        raise c.CliError("INVALID_WORKSPACE", "工作区或清单校验失败", bundle["errors"][:20], exit_code=2)
    workspace_id = workspace["workspaceId"]
    entries, routes, resources, dependencies, capabilities = [], [], [], [], []
    platforms, modules = [], []
    module_manifest_by_id = {mod["moduleId"]: mod["manifest"] for mod in workspace["modules"]}
    for app in workspace["apps"]:
        rel = app["manifest"]
        doc = c.load_manifest(root, rel)
        platforms.append((app["appId"], rel, doc))
        for entry in doc.get("entries") or []:
            entries.append({
                "appId": app["appId"], "entryId": entry["entryId"], "type": entry["type"],
                "path": entry["path"], "loginMode": entry.get("loginMode", "DEFAULT"),
                "manifest": rel, "source": rel,
            })
        for contract in doc.get("contracts") or []:
            capabilities.append({
                "kind": "contract", "id": contract["id"], "version": contract["version"],
                "appId": app["appId"], "moduleId": None, "manifest": rel, "source": contract["ref"],
            })
    for mod in workspace["modules"]:
        rel = mod["manifest"]
        doc = c.load_manifest(root, rel)
        modules.append((mod["moduleId"], rel, doc))
        for cap in doc.get("capabilities") or []:
            capabilities.append({
                "kind": "capability", "id": cap["id"], "version": cap["version"],
                "owner": cap["owner"], "moduleId": mod["moduleId"], "manifest": rel,
                "source": f"{rel}#capabilities[id={cap['id']}]",
            })
        for res in doc.get("resources") or []:
            resources.append({
                "moduleId": mod["moduleId"], "resourceId": res["resourceId"], "type": res["type"],
                "parentId": res.get("parentId"), "title": res.get("title", ""),
                "actionId": sorted(res.get("actionId") or []), "manifest": rel, "source": rel,
            })
        for interface in doc.get("interfaces") or []:
            if interface.get("protocol") != "HTTP":
                continue
            routes.append({
                "moduleId": mod["moduleId"], "interfaceId": interface["interfaceId"],
                "classification": interface["classification"], "method": interface["method"],
                "path": interface["path"], "operationId": interface.get("operationId", ""),
                "manifest": rel, "source": interface["source"],
            })
        for cap in doc.get("capabilities") or []:
            for dep in cap.get("optionalDependencies") or []:
                target = bundle.get("registry", {}).get(dep["id"], {})
                target_module = target.get("moduleId") if isinstance(target, dict) else None
                target_manifest = module_manifest_by_id.get(target_module, "") if target_module else ""
                dependencies.append({
                    "fromModule": mod["moduleId"], "toModule": target_module or "",
                    "capability": dep["id"], "version": dep["version"], "optional": True,
                    "manifest": rel, "source": f"{rel}#capabilities[id={cap['id']}].optionalDependencies[id={dep['id']}]",
                    "targetManifest": target_manifest,
                })
    entries.sort(key=lambda x: (x["appId"], x["entryId"]))
    routes.sort(key=lambda x: (x["moduleId"], x["method"], x["path"], x["interfaceId"]))
    resources.sort(key=lambda x: (x["moduleId"], x["resourceId"]))
    dependencies.sort(key=lambda x: (x["fromModule"], x["toModule"], x["capability"]))
    capabilities.sort(key=lambda x: (x["kind"], x["id"], x["moduleId"] or ""))

    source_index = []
    for item in entries:
        source_index.append({"kind": "entry", "id": f"{item['appId']}/{item['entryId']}", "owner": item["appId"],
                             "manifest": item["manifest"], "source": item["source"]})
    for item in routes:
        source_index.append({"kind": "route", "id": f"{item['method']} {item['path']}", "owner": item["moduleId"],
                             "manifest": item["manifest"], "source": item["source"]})
    for item in resources:
        source_index.append({"kind": "resource", "id": item["resourceId"], "owner": item["moduleId"],
                             "manifest": item["manifest"], "source": item["source"]})
    for item in dependencies:
        source_index.append({"kind": "dependency", "id": f"{item['fromModule']}->{item['toModule']}:{item['capability']}",
                             "owner": item["fromModule"], "manifest": item["manifest"], "source": item["source"]})
    for item in capabilities:
        source_index.append({"kind": item["kind"], "id": item["id"], "owner": item.get("moduleId") or item.get("appId") or "",
                             "manifest": item["manifest"], "source": item["source"]})
    source_index.sort(key=lambda x: (x["kind"], x["id"], x["owner"]))

    resource_manifest = {
        "schemaVersion": "1.0", "generatedBy": "hh-cli/compose@1.0", "workspaceId": workspace_id,
        "entries": entries, "routes": routes, "resources": resources,
        "dependencies": dependencies, "capabilities": capabilities,
    }
    source_doc = {
        "schemaVersion": "1.0", "generatedBy": "hh-cli/compose@1.0", "workspaceId": workspace_id,
        "sources": source_index,
    }
    runtime_ref = None
    for _, _, doc in platforms:
        ref = doc.get("config", {}).get("runtimeConfig")
        if runtime_ref is None:
            runtime_ref = ref
        elif ref != runtime_ref:
            raise c.CliError("RUNTIME_CONFIG_REF_MISMATCH", "应用间运行配置引用不一致", exit_code=2)
    if runtime_ref is None:
        raise c.CliError("RUNTIME_CONFIG_MISSING", "缺少 F05 运行配置引用", exit_code=2)
    framework = workspace["framework"]
    template = workspace["template"]
    inputs_lock = []
    for input_rel in sorted(set(workspace["inputs"])):
        input_path = (root / input_rel).resolve()
        if not input_path.is_file():
            raise c.CliError("MISSING_RESOURCE", f"显式输入不存在：{input_rel}", exit_code=2)
        inputs_lock.append({"path": input_rel, "digest": c.v.sha256_file(input_path)})
    modules_lock = []
    for module_id, rel, doc in sorted(modules, key=lambda x: x[0]):
        caps = sorted(cap["id"] for cap in doc.get("capabilities") or [])
        modules_lock.append({"moduleId": module_id, "semver": doc["semver"], "manifest": rel,
                             "digest": c.v.sha256_file(root / rel), "capabilities": caps})
    registry = bundle.get("registry", {})
    caps_lock = [{"id": cid, "version": info["version"], "owner": info["owner"], "moduleId": info["moduleId"]}
                 for cid, info in sorted(registry.items())]
    artifacts_by_name = {}
    for _, _, doc in platforms:
        for artifact in doc.get("artifacts") or []:
            artifacts_by_name[artifact["name"]] = artifact["digest"]
    if not caps_lock:
        raise c.CliError("CAPABILITY_MISSING", "没有可锁定的能力", exit_code=2)
    if not artifacts_by_name:
        raise c.CliError("ARTIFACT_MISSING", "没有可锁定的制品", exit_code=2)
    contracts_digest = c.sha256_bytes(c.canonical_json(sorted(
        (contract["id"], contract["version"], contract["digest"])
        for _, _, doc in platforms for contract in (doc.get("contracts") or [])
    )))
    lock = {
        "schemaVersion": "1.0", "workspaceId": workspace_id,
        "framework": {"name": "hh-framework", "version": framework["version"],
                      "digest": c.sha256_bytes(f"hh-framework:{framework['version']}".encode())},
        "template": {"id": template["id"], "version": template["version"],
                     "digest": c.sha256_bytes(f"template:{template['id']}@{template['version']}".encode())},
        "contracts": {"version": "1.0.0", "digest": contracts_digest},
        "inputs": inputs_lock, "modules": modules_lock, "capabilities": caps_lock,
        "runtimeConfig": runtime_ref,
        "artifacts": [{"name": name, "digest": artifacts_by_name[name]} for name in sorted(artifacts_by_name)],
    }
    outputs = {
        "generated/resource-manifest.json": c.canonical_json(resource_manifest),
        "generated/source-index.json": c.canonical_json(source_doc),
        "workspace.lock.json": c.canonical_json(lock),
    }
    report = {
        "workspaceId": workspace_id,
        "entries": entries, "routes": routes, "resources": resources,
        "dependencies": dependencies, "capabilities": capabilities,
        "lockDigest": c.sha256_bytes(outputs["workspace.lock.json"]),
    }
    return outputs, report


def run(args: argparse.Namespace) -> tuple[int, dict]:
    root = c.resolve_root(args.root)
    _, workspace_rel = c.resolve_workspace_file(root, args.workspace)
    workspace = c.load_manifest(root, workspace_rel)
    outputs, report = build_outputs(root, workspace_rel)
    allowed = workspace.get("allowedWritePaths") or []
    lock_path = root / "workspace.lock.json"
    if lock_path.is_file() and lock_path.read_bytes() != outputs["workspace.lock.json"]:
        raise c.CliError("STALE_LOCK", "已有 workspace.lock.json 与当前输入不符，拒绝覆盖", exit_code=3)
    planned = c.plan_file_changes(root, outputs, allowed)
    c.apply_file_changes(root, outputs, planned)
    return 0, {
        "command": "compose", "ok": True, "workspaceId": report["workspaceId"],
        "lockDigest": report["lockDigest"], "changed": bool(planned["pending"]),
        "written": planned["pending"], "unchanged": planned["unchanged"],
        "routes": len(report["routes"]), "entries": len(report["entries"]),
        "dependencies": len(report["dependencies"]),
    }