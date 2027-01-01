#!/usr/bin/env python3
"""U09 样式和组件约束检查器：运行真实 Node TypeScript 规则用例并核对交付物。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
UI_DIR = ROOT / "engineering" / "governance" / "ui"
CI_DIR = ROOT / "engineering" / "ci" / "ui"
RULES_DIR = ROOT / "build" / "web" / "rules"


def add(groups: dict, group: str, name: str, ok: bool, detail: str) -> None:
    groups.setdefault(group, {})[name] = {"status": "passed" if ok else "failed", "detail": detail}


def main() -> int:
    groups: dict[str, dict] = {"AC01": {}, "AC02": {}}
    errors: list[str] = []
    test_script = UI_DIR / "rules.test.ts"
    if not test_script.is_file():
        errors.append("missing rules.test.ts")
    else:
        try:
            proc = subprocess.run(
                ["node", str(test_script)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"rules test runner unavailable: {exc}")
            proc = None
        if proc is not None:
            if proc.returncode != 0:
                tail = " ".join(((proc.stderr or "") + (proc.stdout or "")).splitlines()[-6:])[:600]
                errors.append(f"rules.test.ts exit={proc.returncode}: {tail}")
            try:
                payload = json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                errors.append(f"rules.test.ts 输出不是合法 JSON: {exc}")
                payload = {}
            for group, cases in (payload.get("groups") or {}).items():
                if group not in groups or not isinstance(cases, dict):
                    continue
                for name, row in cases.items():
                    if isinstance(row, dict) and isinstance(row.get("status"), str):
                        groups[group][name] = {
                            "status": row["status"],
                            "detail": str(row.get("detail", "")),
                        }

    # 交付物与五份反例必须实际存在，不能以空规则或缺失样本放行。
    required = [
        UI_DIR / "rules.ts",
        UI_DIR / "cli.ts",
        UI_DIR / "rules.test.ts",
        CI_DIR / "check_ui_constraints.py",
        RULES_DIR / "ui-policy.json",
        RULES_DIR / "ui-baseline.json",
        RULES_DIR / "ui-extensions.json",
        RULES_DIR / "README.md",
        UI_DIR / "fixtures" / "legal" / "framework-wrapper.tsx",
        UI_DIR / "fixtures" / "legal" / "standard-page.tsx",
        UI_DIR / "fixtures" / "legal" / "registered-extension.tsx",
        UI_DIR / "fixtures" / "invalid" / "hardcoded-color.tsx",
        UI_DIR / "fixtures" / "invalid" / "global-style.css",
        UI_DIR / "fixtures" / "invalid" / "bypass-template.tsx",
        UI_DIR / "fixtures" / "invalid" / "extra-ui-library.tsx",
        UI_DIR / "fixtures" / "invalid" / "unlisted-control.tsx",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    add(groups, "AC01", "AC01-deliverables-and-fixtures-present", not missing,
        "交付物与合法/反例样本齐全" if not missing else "缺少：" + ", ".join(missing))
    readme = (RULES_DIR / "README.md").read_text(encoding="utf-8") if (RULES_DIR / "README.md").is_file() else ""
    codes = ["EXTRA_UI_LIBRARY", "BYPASS_HH_TEMPLATE", "HARDCODED_VISUAL_CONSTANT",
             "GLOBAL_STYLE_OVERRIDE", "BASELINE_MODIFIED", "BASELINE_MISSING"]
    add(groups, "AC01", "AC01-rule-codes-documented", all(code in readme for code in codes),
        "README 说明阻断码与替代做法" if all(code in readme for code in codes) else "README 缺少阻断码说明")
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        if not any(key.lower().startswith(prefix) for key in groups[group]):
            add(groups, group, prefix + "-tests-not-run", False, "not run")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U09",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U09 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
