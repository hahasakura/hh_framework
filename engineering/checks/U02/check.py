#!/usr/bin/env python3
"""U02 设计变量与主题检查器：运行真实 Vitest 合同测试并校验主题契约。"""
import json, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
TOKENS_DIR = ROOT / "foundation" / "web" / "tokens"
TOKENS = TOKENS_DIR / "tokens.ts"
THEME = ROOT / "foundation" / "web" / "theme" / "theme.ts"
def main():
    groups = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors = []
    vitest = ROOT / "foundation" / "web" / "core" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u02-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists(): out.unlink()
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        proc = subprocess.run(["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
                              cwd=str(TOKENS_DIR), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            errors.append("vitest exit=" + str(proc.returncode) + ": " + " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500])
        if not out.is_file() and proc.returncode == 0:
            errors.append("missing vitest json")
    tests = {}
    if out.is_file():
        data = json.loads(out.read_text(encoding="utf-8"))
        for suite in data.get("testResults", []):
            for case in suite.get("assertionResults", []):
                tests[case.get("title", "")] = case.get("status") == "passed"
    def add(group, name, ok, detail):
        groups[group][name] = {"status": "passed" if ok else "failed", "detail": detail}
    for title, passed in tests.items():
        short = title.split(" ")[0]
        if title.startswith("ac01"): add("AC01", short, passed, title)
        if title.startswith("ac02"): add("AC02", short, passed, title)
        if title.startswith("ac03"): add("AC03", short, passed, title)
    for g, prefix in [("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03")]:
        if not any(k.startswith(prefix) for k in groups[g]):
            add(g, prefix, False, "not run")
    tokens = TOKENS.read_text(encoding="utf-8") if TOKENS.is_file() else ""
    theme = THEME.read_text(encoding="utf-8") if THEME.is_file() else ""
    add("AC01", "branding-fields-vs-invariant-fields", "BRANDING_FIELDS" in tokens and "INVARIANT_FIELDS" in tokens and "switchBrandTheme" in theme, "brand switch only branding/colors")
    add("AC02", "pro-theme-and-chinese-feedback", "staticFeedback" in theme and "zh-CN" in theme and "确认删除" in theme and "createTheme" in theme, "shared theme/locale/static feedback")
    add("AC03", "token-rejections-and-default-restore", "REMOTE_SCRIPT_FORBIDDEN" in tokens and "MISSING_REQUIRED_TOKEN" in tokens and "UNKNOWN_TOKEN" in tokens and "restoreDefaultTheme" in theme, "reject unknown/remote/missing and restore")
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({"task": "U02", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"U02 {passed}/{total}"}, ensure_ascii=False))
    return 0 if ok else 1
if __name__ == "__main__":
    sys.exit(main())
