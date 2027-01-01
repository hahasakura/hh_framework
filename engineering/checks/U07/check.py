#!/usr/bin/env python3
"""U07 组织、应用接入与资源目录检查器：运行真实 Vitest/React 用例并核对交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WEB_DIR = ROOT / "platform" / "identity" / "web"
DIRECTORY = WEB_DIR / "directory"
PRODUCTS = WEB_DIR / "products"
REQUIRED = [
    DIRECTORY / "DirectoryPage.tsx",
    DIRECTORY / "model.ts",
    DIRECTORY / "index.ts",
    DIRECTORY / "vitest.config.ts",
    DIRECTORY / "tests" / "u07.test.tsx",
    PRODUCTS / "ProductsPage.tsx",
]
REQUIRED_GROUPS = ["AC01", "AC02", "AC03", "AC04", "AC05", "V3-G03", "EC331", "EC332", "EC332-U07-01"]
SCENARIOS = ["expiry", "processing", "unknown", "applied", "failed", "expired", "overflow"]


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict] = {group: {} for group in REQUIRED_GROUPS}
    errors: list[str] = []
    vitest = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u07-vitest.json"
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
            cwd=str(DIRECTORY),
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
                if lower.startswith("ec332-u07-01 "):
                    parts = title.split()
                    name = parts[1] if len(parts) > 1 else "unknown-case"
                    add(groups, "EC332-U07-01", name, passed, title)
                elif lower.startswith("ec332 "):
                    add(groups, "EC332", title, passed, title)
                elif lower.startswith("ec331 "):
                    add(groups, "EC331", title, passed, title)
                elif lower.startswith("v3-g03 "):
                    add(groups, "V3-G03", title, passed, title)
                elif lower.startswith(("ac01", "ac02", "ac03", "ac04", "ac05")):
                    add(groups, lower[:4].upper(), title, passed, title)

    # 交付物静态核对：页面必须复用 HH 组件、不直写认证引擎、不回显客户端机密
    directory_text = (DIRECTORY / "DirectoryPage.tsx").read_text(encoding="utf-8") if (DIRECTORY / "DirectoryPage.tsx").is_file() else ""
    product_text = (PRODUCTS / "ProductsPage.tsx").read_text(encoding="utf-8") if (PRODUCTS / "ProductsPage.tsx").is_file() else ""
    model_text = (DIRECTORY / "model.ts").read_text(encoding="utf-8") if (DIRECTORY / "model.ts").is_file() else ""
    all_text = directory_text + product_text + model_text
    add(groups, "AC01", "AC01-reuses-hh-components-and-four-paths",
        "from '../../../../foundation/web/components/HHForm'" in directory_text
        and "HHConfirmDiff" in directory_text and "HHStatus" in directory_text
        and all(token in directory_text for token in ["企业开通", "组织与成员", "应用接入", "资源目录"]),
        "DirectoryPage 复用 HHForm/HHConfirmDiff/HHStatus 并覆盖四条管理路径")
    add(groups, "AC02", "AC02-rejects-client-pool-superset",
        "validateClientPools" in model_text and "客户端不能选择应用未开通的用户池" in model_text
        and "previewBindingSync" in model_text,
        "客户端用户池必须是应用产品池子集，超集拒绝")
    add(groups, "AC03", "AC03-products-page-resets-selection",
        "setSelectedId('')" in product_text and "filterByProduct" in product_text and "已绑定接口" in product_text,
        "切换产品清空资源选择，资源详情展示绑定接口")
    add(groups, "AC04", "AC04-no-secret-echo-or-inline-style",
        "redactClient" in directory_text and "clientSecret" not in directory_text
        and "validateClientConfig" in model_text and "style={{" not in all_text,
        "页面使用 redactClient 去除机密字段，登录策略由模型拒绝非法配置")
    add(groups, "AC05", "AC05-preview-and-apply-audit",
        "createSyncPreview" in model_text and "validateSyncPreview" in model_text
        and "grantedRoleCount: 0" in model_text and "auditId" in model_text,
        "资源同步绑定预览摘要、版本、操作者和过期时间，成功不自动授权")

    for group in REQUIRED_GROUPS:
        if not groups[group]:
            add(groups, group, group + "-tests-not-run", False, "not run")
    for name in SCENARIOS:
        if name not in groups["EC332-U07-01"]:
            add(groups, "EC332-U07-01", name, False, "必测场景缺失")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U07",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U07 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
