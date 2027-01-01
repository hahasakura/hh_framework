#!/usr/bin/env python3
"""U08 角色与数据授权工作台检查器：运行真实 Vitest/React 用例并核对交付物。"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WEB_DIR = ROOT / "platform" / "identity" / "web"
ROLES = WEB_DIR / "roles"
DIAGNOSTICS = WEB_DIR / "diagnostics"
REQUIRED = [
    ROLES / "HHGrantMatrix.tsx",
    ROLES / "model.ts",
    ROLES / "index.ts",
    ROLES / "vitest.config.ts",
    ROLES / "tests" / "setup.ts",
    ROLES / "tests" / "u08.test.tsx",
    DIAGNOSTICS / "DiagnosticsPage.tsx",
    DIAGNOSTICS / "index.ts",
]
REQUIRED_GROUPS = ["AC01", "AC02", "EC332-U08-01", "EC332-U08-02", "EC332"]
SCENARIOS_01 = ["diff", "impact", "readback", "conflict", "stale-unchecked"]
SCENARIOS_02 = ["candidate", "history", "preview", "apply", "lookup"]
API_PATHS = [
    "/v1/session", "/v1/resources", "/v1/results", "/v1/roles", "/v1/roles/save",
    "/v1/grants", "/v1/policies/save", "/v1/permissions/me", "/v1/diagnostics",
    "/v1/groups", "/v1/policies",
]


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict] = {group: {} for group in REQUIRED_GROUPS}
    errors: list[str] = []
    vitest = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u08-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    missing = [str(path.relative_to(ROOT)) for path in REQUIRED if not path.is_file()]
    add(groups, "AC01", "AC01-deliverables-present", not missing,
        "交付页面、模型与测试齐全" if not missing else "缺少：" + ", ".join(missing))
    if missing:
        errors.append("missing deliverables")
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        proc = subprocess.run(
            ["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
            cwd=str(ROLES),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        if proc.returncode != 0:
            tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-12:])[:800]
            errors.append(f"vitest exit={proc.returncode}: {tail}")
        if not out.is_file() and proc.returncode == 0:
            errors.append("missing vitest json")

    if out.is_file():
        data = json.loads(out.read_text(encoding="utf-8"))
        for suite in data.get("testResults", []):
            for case in suite.get("assertionResults", []):
                title = str(case.get("title", "")).strip()
                passed = case.get("status") == "passed"
                lower = title.lower()
                if lower.startswith("ec332-u08-01 "):
                    parts = title.split()
                    name = parts[1] if len(parts) > 1 else "unknown-case"
                    add(groups, "EC332-U08-01", name, passed, title)
                elif lower.startswith("ec332-u08-02 "):
                    parts = title.split()
                    name = parts[1] if len(parts) > 1 else "unknown-case"
                    add(groups, "EC332-U08-02", name, passed, title)
                elif lower.startswith("ec332 "):
                    add(groups, "EC332", title, passed, title)
                elif lower.startswith(("ac01", "ac02")):
                    add(groups, lower[:4].upper(), title, passed, title)

    # 交付物静态核对：复用 HH 模板组件、不绕过同源 BFF、无内联样式与硬编码颜色
    matrix_text = (ROLES / "HHGrantMatrix.tsx").read_text(encoding="utf-8") if (ROLES / "HHGrantMatrix.tsx").is_file() else ""
    diagnostics_text = (DIAGNOSTICS / "DiagnosticsPage.tsx").read_text(encoding="utf-8") if (DIAGNOSTICS / "DiagnosticsPage.tsx").is_file() else ""
    model_text = (ROLES / "model.ts").read_text(encoding="utf-8") if (ROLES / "model.ts").is_file() else ""
    all_text = matrix_text + diagnostics_text + model_text
    add(groups, "AC01", "AC01-reuses-hh-templates-and-components",
        all(token in matrix_text for token in ["HHList", "HHConfirmDiff", "HHForm", "HHStatus", "HHDetail"])
        and all(token in diagnostics_text for token in ["HHForm", "HHStatus"]),
        "页面复用 HHList/HHConfirmDiff/HHForm/HHStatus/HHDetail，诊断页复用 HHForm/HHStatus")
    add(groups, "AC01", "AC01-same-origin-bff-without-inline-style",
        all(path in model_text for path in API_PATHS)
        and "fetch(" not in all_text and "axios" not in all_text and "XMLHttpRequest" not in all_text
        and "style={{" not in all_text,
        "模型登记公开契约路径，页面不直连网络、不写内联样式")
    add(groups, "AC01", "AC01-no-hardcoded-color-constant",
        re.search(r"#[0-9a-fA-F]{3,8}\b|(?:rgb|rgba|hsl|hsla)\s*\(", all_text) is None,
        "页面与模型未出现硬编码颜色常量")
    add(groups, "AC02", "AC02-switch-guard-version-and-ceiling",
        "requestRoleSwitch" in model_text and "requestRoleSwitch" in matrix_text
        and "VERSION_CONFLICT" in model_text and "CEILING" in model_text
        and "禁止扩大授权范围" in model_text,
        "模型与页面包含未保存切角色确认、版本冲突与授权上限校验")

    for group in REQUIRED_GROUPS:
        if not groups[group]:
            add(groups, group, group + "-tests-not-run", False, "not run")
    for name in SCENARIOS_01:
        if name not in groups["EC332-U08-01"]:
            add(groups, "EC332-U08-01", name, False, "必测场景缺失")
    for name in SCENARIOS_02:
        if name not in groups["EC332-U08-02"]:
            add(groups, "EC332-U08-02", name, False, "必测场景缺失")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U08",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U08 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
