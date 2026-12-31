#!/usr/bin/env python3
"""U06 登录 SDK 与页面授权检查器：运行真实会话与授权组件测试并校验关键安全约束。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
AUTH_SDK = ROOT / "foundation" / "web" / "auth-sdk"
PERMISSIONS = ROOT / "foundation" / "web" / "permissions"
TMP = ROOT / ".hh-tmp"
VITEST = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"


def read(base, name):
    path = base / name
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def run_vitest(cwd, out_name):
    out = TMP / out_name
    if out.exists():
        out.unlink()
    if not VITEST.is_file():
        return None, "missing vitest runner"
    proc = subprocess.run(
        ["node", str(VITEST), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if proc.returncode != 0:
        tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-8:])[:500]
        return (out if out.is_file() else None), "vitest exit=" + str(proc.returncode) + ": " + tail
    if not out.is_file():
        return None, "missing vitest json"
    return out, None


def collect(out):
    tests = {}
    if not out or not out.is_file():
        return tests
    data = json.loads(out.read_text(encoding="utf-8"))
    for suite in data.get("testResults", []):
        for case in suite.get("assertionResults", []):
            title = case.get("title", "")
            if title:
                tests[title] = case.get("status") == "passed"
    return tests


def main():
    groups = {key: {} for key in ("AC01", "AC02", "AC03", "AC04", "AC05", "V3-A04", "V3-A10")}
    errors = []
    TMP.mkdir(exist_ok=True)

    tests = {}
    for base, out_name in ((AUTH_SDK, "u06-auth-vitest.json"), (PERMISSIONS, "u06-perm-vitest.json")):
        out, err = run_vitest(base, out_name)
        if err:
            errors.append(base.name + ": " + err)
        tests.update(collect(out))

    def add(group, name, ok, detail):
        groups[group][name] = {"status": "passed" if ok else "failed", "detail": detail}

    prefix_map = {
        "ac01": "AC01",
        "ac02": "AC02",
        "ac03": "AC03",
        "ac04": "AC04",
        "ac05": "AC05",
        "v3a04": "V3-A04",
        "v3a10": "V3-A10",
    }
    for title, passed in tests.items():
        short = title.strip().split(" ", 1)[0].lower()
        group = prefix_map.get(short)
        if group:
            add(group, title, passed, title)
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02"), ("AC03", "ac03"), ("AC04", "ac04"),
                          ("AC05", "ac05"), ("V3-A04", "v3a04"), ("V3-A10", "v3a10")):
        if not any(key.lower().startswith(prefix + " ") for key in groups[group]):
            add(group, prefix + "-tests-not-run", False, "not run")

    session = read(AUTH_SDK, "session.ts")
    guard = read(PERMISSIONS, "HHPageGuard.tsx")
    gate = read(PERMISSIONS, "HHActionGate.tsx")
    model = read(PERMISSIONS, "model.ts")
    sources = "\n".join([session, guard, gate, model])

    # 静态安全约束：SDK 不直接读写浏览器存储、不携带授权头、不刷新令牌
    forbidden = ["document.cookie", "localStorage.setItem", "sessionStorage.setItem", "refresh_token",
                 "refreshToken", "Authorization", "/token", "oauth/token"]
    leaked = [token for token in forbidden if token in sources]
    add("AC02", "sdk-avoids-browser-cookie-and-token-storage", not leaked, "禁止项：" + (", ".join(leaked) or "无"))

    # AC01：切换租户清空旧状态、迟到响应丢弃、记录级拒绝反馈
    add("AC01", "tenant-switch-clears-state-and-late-response",
        "switchTenant" in session and "bumpEpoch" in session and "stale: true" in session
        and "isFresh" in session and "role=\"alert\"" in gate and "checkRecordAction" in gate,
        "切换租户递增代次、旧响应标记 stale、记录级拒绝给出反馈")
    add("AC01", "guard-reuses-hhstatus-without-second-ui",
        "from '../components/HHStatus'" in guard and "from 'antd'" in gate and "HHStatus" in guard,
        "页面守卫复用 HHStatus（CMP-003）与 antd 控件，不新建第二套 UI")

    # AC03：过期/失权清理敏感值，不刷新令牌、不重复提交
    add("AC03", "expiry-and-denial-clear-sensitive-state",
        "onSensitiveCleared" in session and "clearSensitive" in session
        and "status === 401" in session and "status === 403" in session
        and "SESSION_EXPIRED_MESSAGE" in session and "DUPLICATE_SUBMIT" in session,
        "401/403 清理内存敏感态并回调页面清理，重复提交被忙碌锁拒绝")

    # AC04：上下文过期提示刷新，绝不自动换租户重提
    add("AC04", "expired-context-prompts-refresh-never-auto-retries",
        "CONTEXT_EXPIRED_MESSAGE" in session and "CONTEXT_REQUIRED_MESSAGE" in session
        and "now() >= Date.parse(context.expiresAt)" in session and "CONTEXT_EXPIRED" in session
        and "PAGE_EXPIRED_MESSAGE" in guard and "刷新页面" in guard and "WRITE_UNKNOWN_MESSAGE" in session,
        "过期上下文作废并提示刷新，未知写入只查证不自动重试")

    # AC05：入口或配置版本切换不复用旧上下文；非法跳转目标拒绝
    add("AC05", "config-change-and-redirect-validation",
        "onConfigChanged" in session and "validateAuthRedirect" in session and "isValidConfigVersion" in session
        and "AUTH_REDIRECT_REJECTED" in session and "isSameOriginSitePath" in session
        and "MAX_AUTH_REDIRECT_ATTEMPTS" in model and "planAuthRedirect" in model,
        "配置版本或入口变化清空旧上下文；外域、协议相对地址与无效版本被拒")

    # V3-A04：同源凭据与 CSRF 写入矩阵
    add("V3-A04", "same-origin-credentials-and-csrf-guards",
        "credentials: 'same-origin'" in session and "X-CSRF-Token" in session
        and "Idempotency-Key" in session and "X-HH-Context" in session
        and "ORIGIN_MISMATCH" in session and "CSRF_MISSING" in session,
        "同源凭据、CSRF 校验值、幂等键与来源校验均在 SDK 内强制")

    # V3-A10：标签页上下文代次隔离与旧响应丢弃
    add("V3-A10", "context-epoch-and-stale-guard",
        "isFresh" in session and "myEpoch" in session and "channels" in session
        and "isContextCurrent" in session and "context = null" in session,
        "每标签维护请求序号与上下文代次，旧上下文与迟到响应一律丢弃")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U06",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U06 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
