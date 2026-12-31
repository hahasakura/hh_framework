#!/usr/bin/env python3
"""U01 两类布局样板检查器：运行真实 TypeScript 模型测试并校验布局契约、候选截图与取舍记录。"""
import json, os, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
DESIGN = ROOT / "foundation" / "web" / "design"
TSX = DESIGN / "src" / "HHBrandFrame.tsx"
CSS = DESIGN / "src" / "HHBrandFrame.css"
MODEL = DESIGN / "src" / "layoutModel.ts"
DOC = ROOT / "docs" / "design" / "U01-layout-tradeoffs.md"
SHOTS = ROOT / "docs" / "design" / "screenshots"
def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    vitest = ROOT / "foundation" / "web" / "core" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u01-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists(): out.unlink()
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        proc = subprocess.run(["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
                              cwd=str(DESIGN), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            errors.append("vitest exit=" + str(proc.returncode) + ": " + " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500])
        if not out.is_file() and proc.returncode == 0:
            errors.append("missing vitest json")
    tests = {}
    if out.is_file():
        data = json.loads(out.read_text(encoding="utf-8"))
        for suite in data.get("testResults", []):
            for case in suite.get("assertionResults", []):
                title = case.get("title", "")
                tests[title] = case.get("status") == "passed"
    def add(group, name, ok, detail):
        groups[group][name] = {"status": "passed" if ok else "failed", "detail": detail}
    for title, passed in tests.items():
        short = title.split(" ")[0]
        if title.startswith("ac01"): add("AC01", short, passed, title)
        if title.startswith("ac02"): add("AC02", short, passed, title)
    if not any(k.startswith("ac01") for k in groups["AC01"]):
        add("AC01", "ac01ThreeViewportsKeyboardReachableAndNoHorizontalOverflow", False, "not run")
    if not any(k.startswith("ac02") for k in groups["AC02"]):
        add("AC02", "ac02LongOrgNameEmptyListLongErrorAndDoubleClickStatesSafe", False, "not run")
    tsx = TSX.read_text(encoding="utf-8") if TSX.is_file() else ""
    css = CSS.read_text(encoding="utf-8") if CSS.is_file() else ""
    model = MODEL.read_text(encoding="utf-8") if MODEL.is_file() else ""
    doc = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""
    add("AC01", "prolayout-page-container-used", "ProLayout" in tsx and "PageContainer" in tsx, "tsx imports and renders ProLayout/PageContainer")
    add("AC01", "hosted-auth-form-by-trusted-endpoint", 'data-auth-form-origin="trusted"' in tsx and "iframe" in tsx, "trusted auth form slot")
    add("AC01", "responsive-layout-rules", "focus-visible" in css and "max-width: 1023px" in css and "overflow-x: hidden" in css and "clamp(" in css, "css focus/responsive/no-overflow")
    add("AC01", "three-viewport-samples", all((SHOTS / f"candidate-{w}.svg").is_file() for w in ["1440x900", "1280x720", "390x844"]), "candidate svg samples")
    add("AC02", "long-org-error-wrap-rules", "overflow-wrap: anywhere" in css and "MAX_ERROR_LENGTH = 200" in model and "overflow-wrap: anywhere" in css, "wrap/error clamp")
    add("AC02", "states-empty-unauthorized-double-click", "unauthorized" in model and "state.saving" in tsx and "暂无数据" in tsx and "返回" in tsx, "states and actions")
    add("AC02", "tradeoff-record-and-candidate-label", "候选截图" in doc and "非确认基线" in doc and "1440×900" in doc and "390×844" in doc, "docs/design tradeoff record")
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({"task": "U01", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
                      "errors": errors, "summary": f"U01 {passed}/{total}"}, ensure_ascii=False))
    return 0 if ok else 1
if __name__ == "__main__":
    sys.exit(main())
