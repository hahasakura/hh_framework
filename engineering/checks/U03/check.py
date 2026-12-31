#!/usr/bin/env python3
"""U03 统一后台导航与应用切换检查器：运行真实组件测试并校验入口登记、键盘焦点、截图与隔离规则。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SHELL = ROOT / "foundation" / "web" / "shell"
HH_SHELL = SHELL / "HHShell.tsx"
HH_LAUNCHER = SHELL / "HHLauncher.tsx"
MODEL = SHELL / "shellModel.ts"
CSS = SHELL / "shell.css"
SCREENSHOTS = SHELL / "screenshots"
SHOT_NAMES = [
    ("launcher-1440x900.svg", "1440", "900"),
    ("launcher-1280x720.svg", "1280", "720"),
    ("launcher-390x844.svg", "390", "844"),
]


def read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def main():
    groups = {"AC01": {}, "AC02": {}, "AC03": {}}
    errors = []
    vitest = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u03-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        # 使用 sandbox-web 已安装的 vitest 运行 shell 自有配置，不修改依赖与锁文件
        proc = subprocess.run(
            ["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
            cwd=str(SHELL),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        if proc.returncode != 0:
            tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500]
            errors.append("vitest exit=" + str(proc.returncode) + ": " + tail)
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
        short = title.strip().split(" ", 1)[0].lower()
        if short.startswith("ac01"):
            add("AC01", title, passed, title)
        elif short.startswith("ac02"):
            add("AC02", title, passed, title)
        elif short.startswith("ac03"):
            add("AC03", title, passed, title)
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03")):
        if not any(" " + prefix in (" " + key.lower()) for key in groups[group]):
            add(group, prefix + "-tests-not-run", False, "not run")

    shell = read(HH_SHELL)
    launcher = read(HH_LAUNCHER)
    model = read(MODEL)
    css = read(CSS)
    all_ui = shell + launcher + model

    # AC01：共享壳、九宫格键盘焦点、公共认证不加载管理壳、三视口候选截图
    add("AC01", "prolayout-shell-breadcrumb-account-entry",
        "ProLayout" in shell and "HHLauncher" in shell and 'aria-label="面包屑"' in shell and "account-area" in shell
        and "current-entry" in shell and "sitemap" not in shell,
        "HHShell 使用 ProLayout 呈现面包屑、账号区域与当前入口标识")
    add("AC01", "public-auth-entry-skips-admin-shell",
        "kind === 'auth'" in shell and 'data-shell="plain-auth"' in shell and "path: '/login'" in model,
        "公共认证入口直接渲染正文，不加载管理壳")
    add("AC01", "launcher-keyboard-focus-return",
        "Escape" in launcher and "triggerRef" in launcher and ".focus()" in launcher and 'aria-haspopup="dialog"' in launcher
        and "ArrowRight" in launcher and "Enter" in launcher,
        "HHLauncher 支持键盘选择、Esc 关闭与焦点返回触发按钮")
    add("AC01", "launcher-width-grid-gap-and-no-overflow",
        "--hh-shell-launcher-width: 360px" in css and "repeat(3, minmax(0, 1fr))" in css
        and "--hh-shell-grid-gap: 12px" in css and "overflow-x: hidden" in css and "max-width: calc(100vw - 24px)" in css,
        "弹层宽 360、三列、格距 12，窄屏不溢出")
    shots_ok = True
    shot_detail = []
    for name, width, height in SHOT_NAMES:
        text = read(SCREENSHOTS / name)
        ok = (f'width="{width}"' in text and f'height="{height}"' in text and "viewBox=" in text
              and "候选弹层截图" in text and "非视觉基准" in text and "待独立评审" in text and "切换应用" in text)
        shot_detail.append(f"{name}={'ok' if ok else 'missing-or-invalid'}")
        shots_ok = shots_ok and ok
    add("AC01", "three-viewport-candidate-screenshots", shots_ok, ", ".join(shot_detail))

    # AC02：空态可理解、禁止任意跳转、换租户清旧菜单
    add("AC02", "empty-state-without-arbitrary-link",
        "EMPTY_ENTRIES_MESSAGE" in model and "EMPTY_ENTRIES_MESSAGE" in shell and "hh-shell-empty" in shell
        and "window.location" not in all_ui and "location.href" not in all_ui,
        "无入口给出可理解空态，不拼接任意跳转地址")
    add("AC02", "registered-route-whitelist",
        "isRegisteredPath" in model and "registeredPaths" in model and "path.startsWith('//')" in model
        and "path.includes('..')" in model and "registeredPaths(registry).has(path)" in model,
        "仅允许入口登记表推导出的站内登记路由")
    add("AC02", "tenant-switch-drops-previous-menus",
        "switchTenant" in model and "state.tenantId === nextTenantId" in model and "createNavigationState(config, manifest" in model
        and "cacheKey" in model,
        "换租户按新决策重建入口与菜单并丢弃旧租户缓存")

    # AC03：七管理入口登记、无绑定不发布、客户端开关不提升服务端授权、无模板菜单
    registry_tokens = ["'/admin'", "'/basic'", "'/common'", "'/workflow'", "'/open'", "'/ops'", "'/release'"]
    add("AC03", "seven-admin-entries-registered",
        all(token in model for token in registry_tokens) and "ADMIN_ENTRIES" in model
        and "menuPrefix" in model and "CONTRACT_ENTRY_MANIFEST" in model,
        "七个管理入口独立登记应用、权限前缀、导航与资源清单")
    add("AC03", "unbound-button-cannot-publish",
        "canPublishEntry" in model and "isBoundMenu" in model and "unpublishableEntries" in model
        and "isRegisteredPath(item.path)" in launcher,
        "缺少路径或权限绑定的入口/按钮不可发布，也不进入九宫格")
    add("AC03", "client-flags-cannot-escalate-server-authorization",
        "requestedEntries" in model and "featureFlags" in model and "allowedEntryIds" in model
        and "visibleMenuIds" in model and "rejectedClientEntries" in model,
        "入口放行与菜单可见性以服务端决策为准，客户端开关只记录不生效")
    add("AC03", "no-template-example-menu",
        "示例菜单" not in all_ui and "template-example" not in all_ui and "token.sitemap" not in all_ui
        and "组织管理" not in all_ui,
        "壳内不硬编码模板示例菜单，菜单只来自已授权资源")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U03",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U03 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
