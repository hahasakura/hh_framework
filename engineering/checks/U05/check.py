#!/usr/bin/env python3
"""U05 列表与详情模板检查器：运行真实 vitest 用例并校验共享 schema、状态分离、扩展注册与三视口截图。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = ROOT / "foundation" / "web" / "templates"
SCHEMA = ROOT / "foundation" / "web" / "schema"
SHOTS = TEMPLATES / "screenshots"
SHOT_NAMES = [
    ("templates-1440x900.svg", "1440", "900"),
    ("templates-1280x720.svg", "1280", "720"),
    ("templates-390x844.svg", "390", "844"),
]
SOURCE_NAMES = [
    TEMPLATES / "HHList.tsx",
    TEMPLATES / "HHDetail.tsx",
    TEMPLATES / "HHTreePane.tsx",
    TEMPLATES / "HHHistory.tsx",
    TEMPLATES / "componentRegistry.tsx",
    TEMPLATES / "examples.tsx",
    TEMPLATES / "index.ts",
    SCHEMA / "templateSchema.ts",
]


def read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def main():
    groups = {"AC01": {}, "AC02": {}}
    errors = []
    vitest = ROOT / "applications" / "sandbox-web" / "node_modules" / "vitest" / "vitest.mjs"
    out = ROOT / ".hh-tmp" / "u05-vitest.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    if not vitest.is_file():
        errors.append("missing vitest runner")
    else:
        proc = subprocess.run(
            ["node", str(vitest), "run", "--config", "vitest.config.ts", "--reporter=json", "--outputFile", str(out)],
            cwd=str(TEMPLATES),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        if proc.returncode != 0:
            tail = " ".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-12:])[:800]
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

    hh_list = read(TEMPLATES / "HHList.tsx")
    hh_detail = read(TEMPLATES / "HHDetail.tsx")
    tree = read(TEMPLATES / "HHTreePane.tsx")
    history = read(TEMPLATES / "HHHistory.tsx")
    registry = read(TEMPLATES / "componentRegistry.tsx")
    examples = read(TEMPLATES / "examples.tsx")
    schema = read(SCHEMA / "templateSchema.ts")
    css = read(TEMPLATES / "template.css")
    matrix = read(TEMPLATES / "STATE-MATRIX.md")
    all_source = "\n".join(read(path) for path in SOURCE_NAMES)

    # AC01：共享 schema、ProTable/ProDescriptions/HHForm、两个示例无业务 CSS、查询回第一页、三视口截图
    add("AC01", "shared-schema-list-form-detail",
        "from '../components/HHForm'" in hh_list and "toQueryFormFields" in hh_list
        and "ProDescriptions" in hh_detail and "from '../components/HHForm'" in hh_detail
        and "toFormFields" in hh_detail and "export function toFormFields" in schema
        and "export function toQueryFormFields" in schema
        and examples.count("fields={memberFields}") >= 2 and "fields={auditFields}" in examples,
        "同一份 TemplateField 通过 toQueryFormFields/toFormFields 同时驱动 HHList 查询表单、列表列与 HHDetail/HHForm")
    add("AC01", "protable-prodescriptions-wrapper",
        "ProTable" in hh_list and "pagination" in hh_list and "columns" in hh_list
        and "ProDescriptions" in hh_detail and "width={560}" in hh_detail and "padding: 20" in hh_detail
        and "unauthorizedFields" in hh_detail and "Set(unauthorizedFields)" in hh_detail,
        "基于 ProTable 生成查询/分页/列表，基于 ProDescriptions 生成宽 560 内边距 20 的详情")
    add("AC01", "query-change-resets-page-one",
        "queryWithFilters" in hh_list and "page: 1" in schema and "queryWithFilters" in schema
        and "resetQuery" in hh_list and "handleReset" in hh_list,
        "切换查询条件强制回到第一页，重置清空筛选并回到第一页")
    add("AC01", "two-examples-without-business-css",
        "OrganizationTemplateExample" in examples and "AuditTemplateExample" in examples
        and "memberFields" in examples and "auditFields" in examples
        and ".css" not in examples and "style={{" not in examples
        and "HHList" in examples and "HHDetail" in examples and "HHTreePane" in examples and "HHHistory" in examples,
        "组织与成员、审计中心两个示例仅使用模板内置样式，无业务 CSS/内联样式")
    add("AC01", "responsive-layout-tokens",
        all(token in css for token in [
            "--hh-list-toolbar-height, 48px", "--hh-list-row-height, 45px", "--hh-tree-width, 288px",
            "--hh-tree-row-height, 36px", "--hh-history-dot, 12px", "--hh-history-gap, 20px",
            "--hh-detail-width: 560px", "--hh-detail-padding: 20px", "overflow-x: hidden",
            "overflow-wrap: anywhere", "@media (max-width: 600px)", "width: 100vw !important",
        ]),
        "工具栏 48、表行 45、树宽 288/行 36、历史节点 12/行距 20、抽屉宽 560/内边距 20，窄屏不横向溢出")
    add("AC01", "tree-keyboard-and-history-readonly",
        "ArrowRight" in tree and "ArrowLeft" in tree and "Enter" in tree and "role=\"treeitem\"" in tree
        and "aria-expanded" in tree and "switchTreeSelection" in tree and "旧详情已清空" in tree
        and "sortHistory" in history and "onInspect" in history and "reverse" in history
        and "onDelete" not in history and "onEdit" not in history,
        "树支持键盘展开/收起与切换清旧详情；历史按服务端序列排序且只读")
    add("AC01", "state-matrix-document",
        all(token in matrix for token in ["HHList", "HHDetail", "HHTreePane", "HHHistory", "empty", "unauthorized", "error",
                                          "1440×900", "1280×720", "390×844", "不自行签收", "业务 CSS"]),
        "交付状态矩阵，覆盖三视口、空/无权/失败与不自行签收说明")
    shots_ok = True
    shot_detail = []
    for name, width, height in SHOT_NAMES:
        text = read(SHOTS / name)
        ok = (f'width="{width}"' in text and f'height="{height}"' in text and "viewBox=" in text
              and "候选页面状态截图" in text and "非视觉基准" in text and "待独立评审" in text
              and "空集合" in text and "无权" in text and "失败" in text)
        shot_detail.append(f"{name}={'ok' if ok else 'missing-or-invalid'}")
        shots_ok = shots_ok and ok
    add("AC01", "three-viewport-candidate-screenshots", shots_ok, ", ".join(shot_detail))

    # AC02：拒绝未注册组件/非法操作/错误字段类型；空无权失败三态分离；防连点与迟到响应
    add("AC02", "schema-type-and-component-registry-reject",
        "ALLOWED_FIELD_TYPES" in schema and "INVALID_FIELD_TYPE" in schema and "UNREGISTERED_COMPONENT" in schema
        and "validateTemplateFields" in schema and "assertValidTemplateConfig" in schema
        and "Map<string, RegisteredTemplateComponent>" in registry and "resolveTemplateComponent" in registry
        and "invalidFieldTypeCounterexample" in examples and "unregisteredComponentCounterexample" in examples,
        "错误字段类型与未注册组件在 schema/registry 层被拒绝，不渲染半配置页面")
    add("AC02", "illegal-action-id-rejected-and-double-click-locked",
        "ACTION_ID_PATTERN" in schema and "DEFAULT_ALLOWED_ACTION_IDS" in schema
        and "validateActions" in schema and "isAllowedActionId" in schema
        and "validateActions" in hh_list and "actionLocks" in hh_list and "rejected-actions" in hh_list
        and "illegalActionsCounterexample" in examples,
        "非法操作标识被白名单拒绝，合法操作按忙碌锁防同一帧双击")
    add("AC02", "empty-unauthorized-error-separated",
        "resolveListPhase" in schema and "resolveListPhase" in hh_list
        and "if (input.unauthorized) return 'unauthorized';" in schema
        and "if (input.error) return 'error';" in schema
        and "phase === 'unauthorized'" in hh_list and "phase=\"unauthorized\"" in hh_list
        and "phase=\"error\"" in hh_list and "phase=\"empty\"" in hh_list and "phase=\"loading\"" in hh_list
        and "normalizeError" in read(TEMPLATES.parent / "components" / "HHStatus.tsx"),
        "空集合、无权、失败三态由 resolveListPhase 分离；无权不渲染查询栏与行数据，失败显示请求号与重试")
    add("AC02", "late-request-discarded-and-sensitive-url-stripped",
        "createRequestGuard" in schema and "requestGuard" in hh_list and "accept(ticket" in hh_list
        and "SENSITIVE_FILTER_PATTERN" in schema and "sanitizeFilters" in schema
        and "buildQuerySearch" in schema and "readQueryFromSearch" in schema
        and "sensitive" in schema,
        "旧请求按序号丢弃；URL 只序列化非敏感筛选，敏感字段与未知键不入地址栏")
    add("AC02", "no-config-script-execution",
        "eval(" not in all_source and "new Function" not in all_source
        and "dangerouslySetInnerHTML" not in all_source and "<script" not in all_source.lower()
        and "window[" not in all_source,
        "模板与注册表不执行配置内脚本、不注入 HTML、不动态取全局函数")

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({
        "task": "U05",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": f"U05 {passed}/{total}",
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
