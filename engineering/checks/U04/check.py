#!/usr/bin/env python3
"""U04 表单与标准操作区检查器：运行真实组件交互测试并校验校验聚焦、防连点、无权与恢复规则。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS = ROOT / "foundation" / "web" / "components"
FILES = ["HHForm.tsx", "HHStatus.tsx", "HHConfirmDiff.tsx", "HHUpload.tsx", "formModel.ts", "components.css", "STATE-MATRIX.md"]


def read(name):
    path = COMPONENTS / name
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    vitest = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u04-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        proc = subprocess.run(
            ["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
            cwd=str(COMPONENTS),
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
    for group, prefix in (("AC01", "ac01"), ("AC02", "ac02")):
        if not any(key.lower().startswith(prefix) for key in groups[group]):
            add(group, prefix + "-tests-not-run", False, "not run")

    form = read("HHForm.tsx")
    status = read("HHStatus.tsx")
    diff = read("HHConfirmDiff.tsx")
    upload = read("HHUpload.tsx")
    model = read("formModel.ts")
    css = read("components.css")
    matrix = read("STATE-MATRIX.md")
    all_source = "\n".join(read(name) for name in FILES if name.endswith((".tsx", ".ts")))

    # AC01：错误定位字段、提交防连点、取消零写、失败保留合法输入、状态矩阵
    add("AC01", "antd-controls-reused",
        "from 'antd'" in form and "Input" in form and "Button" in form and "from 'antd'" in upload
        and "from 'antd'" in diff and "from 'antd'" in status,
        "复用 Ant Design 6 基础控件封装 HHForm/HHConfirmDiff/HHUpload/HHStatus")
    add("AC01", "invalid-field-focus-and-error",
        "validateFields" in form and "firstErrorField" in form and ".focus?.()" in form
        and "aria-invalid" in form and "role=\"alert\"" in form and "firstErrorField" in model,
        "校验失败逐字段提示并自动聚焦首个无效字段")
    add("AC01", "double-submit-busy-lock",
        "busyRef" in form and "busyRef.current" in form and "busyRef.current = true" in form
        and "loading={busy}" in form and "disabled={blocked}" in form and "disabled={busy}" in form,
        "同步忙碌锁保证双击只产生一次提交意图")
    add("AC01", "cancel-zero-write-and-failure-keeps-input",
        "const handleCancel" in form and "onCancel();" in form and "handleCancel" in form
        and "clearSensitiveValues" in form and "MAX_ERROR_LENGTH = 200" in model and "normalizeError" in model,
        "取消只调用 onCancel 不发送请求；失败保留合法输入且错误裁剪到 200 字")
    add("AC01", "state-matrix-document",
        all(token in matrix for token in ["HHForm", "HHStatus", "HHConfirmDiff", "HHUpload", "idle", "invalid", "submitting",
                                          "rejected", "unauthorized", "conflict", "cancelled", "interrupted", "disabled",
                                          "1440×900", "1280×720", "390×844", "不自行签收"]),
        "交付组件状态矩阵，覆盖三视口、拒绝与恢复路径")

    # AC02：无权控件不发请求、敏感字段清理、上传中断可恢复、版本冲突反馈、状态区隐藏无权正文
    add("AC02", "unauthorized-controls-do-not-trigger-request",
        "authorized = true" in form and "!authorized" in form and "controlsDisabled" in form
        and "if (disabled) return;" in upload,
        "无权/禁用时控件禁用且处理函数提前返回，不触发请求")
    add("AC02", "rejection-clears-sensitive-values",
        "sensitive?: boolean" in model and "isSensitiveRejection" in model and "clearSensitiveValues" in model
        and "isSensitiveRejection(failure)" in form and "clearSensitiveValues(fields" in form,
        "禁止/会话失效/拒绝时仅清空敏感字段，保留合法非敏感输入")
    add("AC02", "upload-interrupt-recover-without-direct-storage",
        "UPLOAD_INTERRUPTED_MESSAGE" in upload and "onRetry(file.id)" in upload and "onSelect(file)" in upload
        and "XMLHttpRequest" not in all_source and "fetch(" not in all_source and "https://" not in upload
        and "presigned" not in all_source.lower() and "disabled={disabled}" in upload,
        "上传仅走同源回调、不直连对象存储；中断/失败可重试且禁用时不触发")
    add("AC02", "confirm-diff-reason-and-conflict-guard",
        "REASON_REQUIRED_MESSAGE" in diff and "canConfirmChanges" in diff and "hasConflict" in model
        and "onClick={onCancel}" in diff and "const handleConfirm" in diff
        and "520px" in css and "min-height: 64px" in css and "busyRef" in diff,
        "原因必填、阻塞或冲突不可提交、取消零写、防连点；宽 520 页脚 64")
    add("AC02", "conflict-feedback-recoverable-and-status-hides-body",
        "CONFLICT_MESSAGE" in form and "onReload" in form and "conflict" in form
        and "if (phase === 'unauthorized')" in status and "无权访问，已隐藏正文内容。" in status
        and "phase === 'ready'" in status and "requestId" in status and "onRetry" in status,
        "版本冲突给出反馈并可重新加载；HHStatus 无权时不渲染正文，错误展示请求号并可重试")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U04",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U04 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
