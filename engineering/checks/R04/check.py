#!/usr/bin/env python3
"""TASK-R04 发布 Web 接入包检查器。

核对交付物与静态约束，在临时目录独立构建发布包/干净消费入口并运行真实 BFF、
真实 Chromium 三视口工作台与 Node SDK 契约测试；同时校验已提交的截图、依赖树与
验收报告清单。任何用例失败或证据缺失均非零退出。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SDK = ROOT / "foundation" / "web" / "platform-sdk"
FIXTURES = ROOT / "engineering" / "fixtures" / "web-consumer"
CHECK_DIR = ROOT / "engineering" / "checks" / "R04"
ARTIFACTS = CHECK_DIR / "artifacts"
WORKBENCH = CHECK_DIR / "workbench.py"
REQUIRED_VIEWPORTS = {"1440x900": (1440, 900), "1280x720": (1280, 720), "390x844": (390, 844)}
REQUIRED_STATES = ["A-anonymous", "A-ready", "A-denied", "A-empty", "A-error", "A-expired", "A-entry-error", "B-ready"]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def add(groups: dict[str, dict[str, dict[str, Any]]], group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": str(detail)[:1000]}


def validate_screenshot_list(items: list, base_dir: Path, label: str, groups: dict, errors: list[str]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            problems.append("non-dict")
            continue
        rel = str(entry.get("path") or "")
        path = base_dir / rel
        b64_path = base_dir / (rel + ".b64")
        if path.is_file():
            data = path.read_bytes()
        elif b64_path.is_file():
            b64_text = b64_path.read_text(encoding="ascii")
            if entry.get("b64Sha256") and hashlib.sha256(b64_text.encode("ascii")).hexdigest() != entry.get("b64Sha256"):
                problems.append(f"b64-digest-mismatch:{rel}")
            try:
                data = base64.b64decode(b64_text.strip(), validate=True)
            except Exception:
                problems.append(f"bad-b64:{rel}")
                continue
        else:
            problems.append(f"missing:{rel}")
            continue
        try:
            width, height = png_size(data)
        except ValueError:
            problems.append(f"not-png:{rel}")
            continue
        if hashlib.sha256(data).hexdigest() != entry.get("sha256") or len(data) != int(entry.get("bytes", -1)):
            problems.append(f"digest-bytes-mismatch:{rel}")
        if width != int(entry.get("width", -1)) or height != int(entry.get("height", -1)):
            problems.append(f"size-mismatch:{rel}")
        vp_id = str(entry.get("viewport") or "")
        expected = REQUIRED_VIEWPORTS.get(vp_id)
        if not expected or (width, height) != expected:
            problems.append(f"viewport-mismatch:{rel}:{width}x{height}")
        state = str(entry.get("state") or "")
        if state in REQUIRED_STATES:
            seen.add(f"{vp_id}:{state}")
        # 截图旁路标记：状态必须带对应 data-testid 语义的已知标签
        if state not in REQUIRED_STATES and state not in ("A-ready", "B-ready"):
            problems.append(f"unknown-state:{state}")
    for vp_id in REQUIRED_VIEWPORTS:
        for state in REQUIRED_STATES:
            if f"{vp_id}:{state}" not in seen:
                problems.append(f"missing-state:{vp_id}:{state}")
    add(groups, "AC01" if label == "fresh" else "AC02", f"R04-{label}-screenshots-manifest-verified",
        len(items) >= len(REQUIRED_STATES) * len(REQUIRED_VIEWPORTS) and not problems,
        f"screenshots={len(items)} problems={problems[:20]}")
    if problems:
        errors.append(f"{label} screenshots problems: {problems[:5]}")
    return problems


def validate_dependency_tree(tree: dict, label: str, groups: dict, errors: list[str]) -> None:
    problems: list[str] = []
    if tree.get("task") != "R04":
        problems.append("task")
    builds = tree.get("builds") if isinstance(tree.get("builds"), dict) else {}
    if set(builds) != {"A", "B", "C"}:
        problems.append(f"builds={sorted(builds)}")
    shared = str(tree.get("sharedPackageSha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", shared):
        problems.append("shared-package-hash")
    for key in ("A", "B", "C"):
        info = builds.get(key) if isinstance(builds.get(key), dict) else {}
        if info.get("packageSha256") != shared:
            problems.append(f"{key}:package-hash")
        if not info.get("appSha256") or int(info.get("appBytes") or 0) <= 0:
            problems.append(f"{key}:app-hash")
        react_dirs = info.get("reactRuntimeDirs") or []
        dom_dirs = info.get("reactDomRuntimeDirs") or []
        if len(react_dirs) != 1 or not str(react_dirs[0]).startswith(".pnpm/react@19.3.1"):
            problems.append(f"{key}:react-dirs={react_dirs}")
        if len(dom_dirs) != 1 or not str(dom_dirs[0]).startswith(".pnpm/react-dom@19.3.1"):
            problems.append(f"{key}:react-dom-dirs={dom_dirs}")
        if info.get("forbiddenInputs"):
            problems.append(f"{key}:forbidden={info.get('forbiddenInputs')[:3]}")
        if info.get("packageInputs") != ["node_modules/@hh/web-platform-sdk/dist/hh-platform-sdk.js"]:
            problems.append(f"{key}:package-inputs={info.get('packageInputs')}")
        pro_pkgs = [p for p in info.get("packages", []) if p.get("name") == "@ant-design/pro-components"]
        if len(pro_pkgs) != 1 or not (
            "@ant-design+pro-components@3." in pro_pkgs[0].get("pnpm", "")
            or "@ant-design/pro-components@3." in pro_pkgs[0].get("pnpm", "")
        ):
            problems.append(f"{key}:pro-components-version")
    sdk_info = tree.get("sdk") if isinstance(tree.get("sdk"), dict) else {}
    files = sdk_info.get("files") if isinstance(sdk_info.get("files"), dict) else {}
    if sdk_info.get("name") != "@hh/web-platform-sdk" or sdk_info.get("version") != "0.1.0":
        problems.append("sdk-meta")
    if "dist/hh-platform-sdk.js" not in files or "dist/hh-platform-sdk.css" not in files:
        problems.append("sdk-files")
    elif files["dist/hh-platform-sdk.js"].get("sha256") != shared:
        problems.append("sdk-hash-mismatch")
    add(groups, "AC01" if label == "fresh" else "AC03", f"R04-{label}-dependency-tree",
        not problems, "单份 React 19.3.1 运行时且无平台后台内部导入" if not problems else f"{problems[:12]}")
    if problems:
        errors.append(f"{label} dependency tree problems: {problems[:5]}")


def main() -> int:
    groups: dict[str, dict[str, dict[str, Any]]] = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors: list[str] = []

    # 1. 交付物齐全
    required_files = [
        SDK / "index.ts", SDK / "core.ts", SDK / "ui.tsx", SDK / "page.css",
        SDK / "package.json", SDK / "tsconfig.json", SDK / "README.md",
        FIXTURES / "config-a.json", FIXTURES / "config-b.json",
        FIXTURES / "entry-a.tsx", FIXTURES / "entry-b.tsx",
        FIXTURES / "build-sdk.mjs", FIXTURES / "build-clean.mjs", FIXTURES / "build-node-sdk.mjs",
        FIXTURES / "bff.py",
        CHECK_DIR / "sdk-node-test.mjs", WORKBENCH, CHECK_DIR / "check.py",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required_files if not path.is_file()]
    add(groups, "AC01", "R04-deliverables-present", not missing,
        "SDK/夹具/检查器文件齐全" if not missing else f"缺失={missing}")
    if missing:
        errors.append("missing deliverables")

    # 2. 静态约束：发布包源码不含前端存储写入、Cookie 写入或公开令牌读取
    sdk_sources = sorted([*SDK.glob("*.ts"), *SDK.glob("*.tsx")])
    joined = "\n".join(path.read_text(encoding="utf-8") for path in sdk_sources)
    storage_hits = re.findall(r"(?:localStorage|sessionStorage)\s*\.\s*(?:setItem|removeItem|clear)\b", joined)
    cookie_hits = re.findall(r"document\s*\.\s*cookie\s*=", joined)
    export_hits = re.findall(r"\b(?:getToken|getCsrf|readToken|readCsrf|export\s+\{[^}]*\b(?:token|csrf)\b)", joined)
    add(groups, "AC02", "R04-sdk-no-browser-secret-storage",
        not storage_hits and not cookie_hits, f"storage={storage_hits[:5]} cookie={cookie_hits[:5]}")
    add(groups, "AC02", "R04-sdk-no-public-token-accessor",
        not export_hits and "getResourceMap" in joined and "csrfValue" in joined,
        f"export_hits={export_hits[:5]}")
    if storage_hits or cookie_hits or export_hits:
        errors.append("SDK static security constraint failed")

    # 3. 独立公开配置与最小入口约束
    cfg_a = json.loads((FIXTURES / "config-a.json").read_text(encoding="utf-8"))
    cfg_b = json.loads((FIXTURES / "config-b.json").read_text(encoding="utf-8"))
    cfg_ok = (
        cfg_a.get("appId") == "app-a" and cfg_a.get("configVersion") == "cfg-a-1"
        and cfg_b.get("appId") == "app-b" and cfg_b.get("configVersion") == "cfg-b-1"
        and cfg_a.get("apiBase") == "/" == cfg_b.get("apiBase")
        and cfg_a.get("featureFlags", {}).get("probeRefresh") is True
        and cfg_b.get("featureFlags", {}).get("probeRefresh") is False
    )
    add(groups, "AC01", "R04-independent-public-runtime-configs", cfg_ok, f"A={cfg_a.get('appId')}/{cfg_a.get('configVersion')} B={cfg_b.get('appId')}/{cfg_b.get('configVersion')}")
    entry_a = (FIXTURES / "entry-a.tsx").read_text(encoding="utf-8")
    entry_b = (FIXTURES / "entry-b.tsx").read_text(encoding="utf-8")
    imports_a = re.findall(r"from\s+['\"]([^'\"]+)['\"]", entry_a)
    imports_b = re.findall(r"from\s+['\"]([^'\"]+)['\"]", entry_b)
    entry_ok = (
        imports_a == ["@hh/web-platform-sdk"] and imports_b == ["@hh/web-platform-sdk"]
        and "consumerId: 'A'" in entry_a and "consumerId: 'B'" in entry_b
        and "allowedIssuerOrigins" in entry_a and "hh-default" in entry_a and "hh-purple" in entry_b
        and "foundation/web" not in entry_a + entry_b and "applications/" not in entry_a + entry_b
    )
    add(groups, "AC03", "R04-minimal-entries-use-published-sdk-only", entry_ok, f"importsA={imports_a} importsB={imports_b}")

    pkg = json.loads((SDK / "package.json").read_text(encoding="utf-8"))
    peers = pkg.get("peerDependencies") or {}
    pkg_ok = (
        pkg.get("name") == "@hh/web-platform-sdk" and pkg.get("version") == "0.1.0"
        and "dist/hh-platform-sdk.js" in json.dumps(pkg.get("exports") or {})
        and peers.get("react", "").startswith("^19") and peers.get("react-dom", "").startswith("^19")
        and peers.get("antd", "").startswith("^6") and peers.get("@ant-design/pro-components", "").startswith("^3")
    )
    add(groups, "AC01", "R04-release-package-metadata", pkg_ok, f"peers={peers}")

    # 4. 已提交证据清单校验（截图、依赖树、验收报告）
    tracked_report_path = ARTIFACTS / "acceptance-report.json"
    tracked_tree_path = ARTIFACTS / "dependency-tree.json"
    tracked_manifest_path = ARTIFACTS / "screenshots" / "manifest.json"
    evidence_missing = [str(path.relative_to(ROOT)) for path in (tracked_report_path, tracked_tree_path, tracked_manifest_path) if not path.is_file()]
    add(groups, "AC02", "R04-tracked-evidence-present", not evidence_missing,
        "验收报告/依赖树/截图清单已提交" if not evidence_missing else f"缺失={evidence_missing}")
    if evidence_missing:
        errors.append("missing tracked evidence")
    else:
        tracked_report = json.loads(tracked_report_path.read_text(encoding="utf-8"))
        tracked_manifest = json.loads(tracked_manifest_path.read_text(encoding="utf-8"))
        tracked_tree = json.loads(tracked_tree_path.read_text(encoding="utf-8"))
        tracked_ok = (
            tracked_report.get("task") == "R04" and tracked_report.get("ok") is True
            and not tracked_report.get("errors")
            and len(tracked_report.get("cases") or []) >= 150
            and all(c.get("status") == "passed" for c in tracked_report.get("cases") or [])
        )
        add(groups, "AC02", "R04-tracked-acceptance-report", tracked_ok,
            f"ok={tracked_report.get('ok')} cases={len(tracked_report.get('cases') or [])} errors={tracked_report.get('errors')}")
        if not tracked_ok:
            errors.append("tracked acceptance report not ok")
        validate_dependency_tree(tracked_tree, "tracked", groups, errors)
        validate_screenshot_list(tracked_manifest.get("screenshots") or [], ARTIFACTS, "tracked", groups, errors)

    # 5. 真实工作台：独立构建 + 真实 BFF + Chromium + Node SDK 契约
    work_dir = Path(tempfile.mkdtemp(prefix="r04-check-"))
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(WORKBENCH), "--output", str(work_dir)],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
        )
        report_path = work_dir / "acceptance-report.json"
        tree_path = work_dir / "dependency-tree.json"
        if proc.returncode != 0 or not report_path.is_file() or not tree_path.is_file():
            add(groups, "AC01", "R04-workbench-run", False, f"rc={proc.returncode} stderr={proc.stderr[-600:]}")
            errors.append(f"workbench failed rc={proc.returncode}")
        else:
            report = json.loads(report_path.read_text(encoding="utf-8"))
            tree = json.loads(tree_path.read_text(encoding="utf-8"))
            runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
            runtime_ok = (
                report.get("task") == "R04" and report.get("ok") is True and not report.get("errors")
                and str(runtime.get("chromiumVersion") or "").startswith("146.")
                and runtime.get("mode") == "real-chromium"
            )
            add(groups, "AC01", "R04-workbench-real-chromium-runtime", runtime_ok,
                f"ok={report.get('ok')} chromium={runtime.get('chromiumVersion')} errors={report.get('errors')}")
            if not runtime_ok:
                errors.append("workbench real runtime invalid")
            viewports = report.get("viewports") if isinstance(report.get("viewports"), list) else []
            vp_by_id = {str(item.get("id")): item for item in viewports if isinstance(item, dict)}
            vp_ok = set(vp_by_id) == set(REQUIRED_VIEWPORTS) and all(
                int(vp_by_id[vid].get("width", 0)) == w and int(vp_by_id[vid].get("height", 0)) == h
                for vid, (w, h) in REQUIRED_VIEWPORTS.items()
            )
            add(groups, "AC01", "R04-workbench-three-viewports", vp_ok, f"viewports={sorted(vp_by_id)}")
            cases = report.get("cases") if isinstance(report.get("cases"), list) else []
            for item in cases:
                group = str(item.get("group") or "AC01")
                name = str(item.get("name") or "case")
                ok = item.get("status") == "passed"
                add(groups, group if group in groups else "AC01", f"browser-sdk:{name}", ok, str(item.get("detail") or ""))
                if not ok:
                    errors.append(f"workbench case failed: {name}")
            for group in ("AC01", "AC02", "AC03"):
                if not any(str(item.get("group")) == group for item in cases):
                    add(groups, group, "R04-workbench-group-present", False, "工作台缺少该组真实用例")
                    errors.append(f"workbench missing group {group}")
            add(groups, "AC01", "R04-workbench-cases-count", len(cases) >= 150, f"cases={len(cases)}")
            validate_dependency_tree(tree, "fresh", groups, errors)
            validate_screenshot_list(report.get("screenshots") or [], work_dir, "fresh", groups, errors)
            # 发布包内容与提交证据一致（SDK 构建确定性）
            if (ARTIFACTS / "dependency-tree.json").is_file():
                tracked = json.loads((ARTIFACTS / "dependency-tree.json").read_text(encoding="utf-8"))
                add(groups, "AC03", "R04-release-package-reproducible",
                    tracked.get("sharedPackageSha256") == tree.get("sharedPackageSha256"),
                    f"tracked={str(tracked.get('sharedPackageSha256'))[:12]} fresh={str(tree.get('sharedPackageSha256'))[:12]}")
    except subprocess.TimeoutExpired:
        add(groups, "AC01", "R04-workbench-run", False, "工作台超时")
        errors.append("workbench timeout")
    finally:
        import shutil
        shutil.rmtree(work_dir, ignore_errors=True)

    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for item in cases.values() if item.get("status") == "passed")
    ok = total > 0 and passed == total and not errors and all(groups.values())
    payload = {
        "task": "R04", "ok": ok, "groups": groups,
        "total_passed": passed, "total_cases": total, "errors": errors,
        "summary": f"R04 发布 Web 接入包：{passed}/{total} 用例通过",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
