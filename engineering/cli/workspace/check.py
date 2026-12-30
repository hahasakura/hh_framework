"""hh check: read-only provenance and consistency report for a composed workspace."""
from __future__ import annotations

import argparse
from pathlib import Path

from . import common as c
from . import compose


def run(args: argparse.Namespace) -> tuple[int, dict]:
    root = c.resolve_root(args.root)
    _, workspace_rel = c.resolve_workspace_file(root, args.workspace)
    errors = []
    report = {"workspaceId": "", "entries": [], "routes": [], "dependencies": [], "sources": []}
    try:
        workspace = c.load_manifest(root, workspace_rel)
        report["workspaceId"] = workspace.get("workspaceId", "") if isinstance(workspace, dict) else ""
        outputs, composed = compose.build_outputs(root, workspace_rel)
        lock_doc = c.parse_text(outputs["workspace.lock.json"].decode("utf8"))
        # Lock is read from disk; missing or different lock/ generated files are errors, never overwrites.
        for rel in sorted(outputs):
            target = root / rel
            if not target.is_file():
                errors.append({"code": "GENERATED_FILE_MISSING", "path": rel, "message": f"缺少生成文件：{rel}"})
            elif target.read_bytes() != outputs[rel]:
                errors.append({"code": "GENERATED_FILE_MISMATCH", "path": rel,
                               "message": f"生成文件与当前输入不一致：{rel}"})
        lock_bytes = (root / "workspace.lock.json").read_bytes() if (root / "workspace.lock.json").is_file() else None
        if lock_bytes is not None:
            disk_lock = c.parse_text(lock_bytes.decode("utf8"))
            lock_errors = c.v.validate_lock(disk_lock, root).get("errors", [])
            if lock_errors:
                errors.extend(lock_errors)
            report["lockDigest"] = c.sha256_bytes(lock_bytes)
        source_doc = c.parse_text(outputs["generated/source-index.json"].decode("utf8")
                                  ) if "generated/source-index.json" in outputs else {"sources": []}
        report.update(entries=composed["entries"], routes=composed["routes"],
                      dependencies=composed["dependencies"], sources=source_doc.get("sources", []))
        # Provenance completeness: every route/entry/dependency must name a manifest and source.
        for kind in ("entries", "routes", "dependencies"):
            for index, item in enumerate(composed[kind]):
                if not item.get("manifest") or not item.get("source"):
                    errors.append({"code": "SOURCE_MISSING", "path": f"{kind}[{index}]",
                                   "message": f"{kind} 缺少来源定位"})
        # Verify explicit source files exist and routes/entries are present in source index.
        indexed = {(item["kind"], item["id"]) for item in report["sources"]}
        for entry in composed["entries"]:
            if ("entry", f"{entry['appId']}/{entry['entryId']}") not in indexed:
                errors.append({"code": "SOURCE_INDEX_MISSING", "path": "generated/source-index.json",
                               "message": f"入口未进入来源索引：{entry['entryId']}"})
        for route in composed["routes"]:
            if ("route", f"{route['method']} {route['path']}") not in indexed:
                errors.append({"code": "SOURCE_INDEX_MISSING", "path": "generated/source-index.json",
                               "message": f"路由未进入来源索引：{route['method']} {route['path']}"})
    except c.CliError as error:
        errors.append({"code": error.code, "path": "$", "message": error.message, "details": error.details})
    ok = not errors
    return (0 if ok else 1), {
        "command": "check", "ok": ok, "workspaceId": report.get("workspaceId", ""),
        "lockDigest": report.get("lockDigest", ""),
        "entries": report.get("entries", []), "routes": report.get("routes", []),
        "dependencies": report.get("dependencies", []), "sources": report.get("sources", []),
        "errors": errors,
    }