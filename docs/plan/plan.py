"""Read the Markdown task cards. No network, subprocess, or cluster operations."""
import argparse
import os
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RULE_VERSION = "hh-governance/3.3.5"
MILESTONES = tuple(f"V0.{n}" for n in range(1, 10)) + ("V1.0",)
ACTIVE = {"执行中", "等待验证", "验证通过", "等待评审", "阻塞", "失败", "退回", "重新验证"}
PROTECTED = (
    "engineering/governance/", "engineering/ci/", "engineering/verify.py",
    "engineering/verification/", "engineering/k8s/bootstrap/", "engineering/k8s/entry/",
    "engineering/k8s/identity/", "platform/identity/", "platform/gateway/",
    "foundation/java/security-api/", "foundation/java/security-starter/",
    "foundation/java/authorization/", "foundation/java/field-policy/",
    "foundation/java/hh-auth-bff-starter/", "foundation/web/auth-sdk/",
    "foundation/web/permissions/", "release/policies/", "AGENTS.md", "build/web/rules/",
    "engineering/cli/deploy/", "engineering/cli/resource-sync/", "engineering/cli/themes/",
    "engineering/k8s/migrations/", "engineering/k8s/release/", "engineering/k8s/recovery/",
)
LOCKED = ("docs/plan/", ".archive/", ".git/", ".hh-evidence/", "engineering/visual/baselines/")
GATES = ("F10", "K10", "P14", "U11", "S10", "M07", "R07", "D07")
# Owners remain unique. A second execution or a release-level evidence check
# must appear in the relevant task's own results, separately from its AC rows.
RECHECK = {
    "P11": "A11",
    "H12": "E01 E02 E03 E04",
    "P14": "E01 E02 E03 E04 E05 A01 A02 A03 A04 A05 A06 A08 A09 A10 A11 B05 B06 D04 D05 G04",
    "U06": "A10",
    "U11": "A10 G02 G03",
    "S04": "B06",
    "S10": "A09 A12 B04 B06",
    "R07": "A01 A02 A03 A04 A05 A06 A07 G01 G05 G06 G07",
    "V07": "D01 D02 D03 G08",
}
HEAD = re.compile(r"^## ([A-Z]\d\d) (.+)$", re.M)
STUDIO = frozenset(f"W{i:02}" for i in range(1, 63))
STUDIO_GATE = "W28"


def require(condition, error):
    if not condition:
        raise ValueError(error)


# These boundaries are required even if the graph remains acyclic after an edit.
AUTH_PREREQUISITES = {
    "H01": "P01 F08 K09", "H02": "H01", "H03": "H02", "H04": "H01",
    "H05": "H03 F08", "H06": "H04 H05 P04", "H07": "H06 H04",
    "P02": "P01 P04 H07 K09", "P15": "P02 P04 K09 K10",
    "H08": "H05 H07", "H09": "H07 P02", "H10": "H07 P06",
    "P10": "H05", "P13": "H08 H09 H10 P05 P10",
    "P16": "P12 P13", "H11": "P16 H08 H09 P10",
    "H12": "H11 P12 P13 P16 P11 U06", "P14": "H12",
}
PROTOCOL_OWNERS = ("H04", "H04", "H06", "H07", "H07", "H09", "H10", "P16", "P16")


def check_authentication(cards, ancestry):
    for key, deps in AUTH_PREREQUISITES.items():
        require(key in cards and set(deps.split()) <= set(cards[key]["requires"]),
                f"{key} 认证链前置不完整")
    for n in range(1, 13):
        key = f"H{n:02}"
        require(cards[key]["risk"] == "R3" and cards[key]["stage"] == 3,
                f"{key} 认证任务必须独立安全复核")
    require(all(owner in ancestry["H12"] for owner in PROTOCOL_OWNERS),
            "协议实现未进入独立验收")
    require("H12" in ancestry["D07"] and "V07" in ancestry["D07"],
            "交付缺少认证或模块化单体验收")


def check_contracts(cards, design, database, spec, matrix):
    """Guard V3.2 single-runtime assembly, migration owners and public authentication contract."""
    runtime = re.findall(r"^\| (hh-[a-z-]+) \| ([^|]+) \| 单一后端工作负载 \|", design, re.M)
    require(runtime == [("hh-server", "platform-server")], "标准部署必须只有一个后端")
    records = re.findall(r"^\| ([a-z]+) \| [^|]+ \| (platform-[a-z]+) \| ([a-z]+) \|", design, re.M)
    modules = set("iam basic file message workflow open ops release".split())
    expected = {(name, "platform-release" if name == "release" else "platform-server", name)
                for name in modules}
    require(len(records) == 8 and set(records) == expected, "模块归属或数据域不完整")
    apps = re.findall(r"^\| ([A-Z]+) \| /[^|]+\| [^|]+\| ([a-z、]+) \|", design, re.M)
    require(len(apps) == 7 and dict(apps) == dict(IAM="iam", BASIC="basic", COMMON="file、message",
            WORKFLOW="workflow", OPEN="open", OPS="ops", RELEASE="release"), "管理平台归属不完整")
    parent = validate(cards)
    require({"F04", "F12", "K09", "V07", "D08"} <= parent["D07"],
            "单体交付缺少装配、模块隔离或拆分演练")
    for n, key in enumerate(PROTOCOL_OWNERS, 1):
        ref = f"OI{n:02}"
        require(f"| {ref} {key} |" in design, f"{ref} 端点责任缺失")
        for check in (key, "H12", "D07"):
            require(ref in cards[check]["required_checks"] and any(
                f"[TASK-{check}]" in row and "TEST-" + ref in row for row in matrix.splitlines()
            ), f"{check} 缺失 {ref} 证据映射")
    tables = {4: "H01", 5: "H02", 17: "P02", 18: "P02", 20: "P13", 21: "H10",
              22: "P16", 59: "H03", 60: "H06", 61: "H05", 62: "H04", 63: "H08",
              64: "H09", 65: "H02", 66: "H02", 67: "H03", 68: "H05", 69: "H08"}
    for number, owner in tables.items():
        ref = f"DB-{number:03}"
        lines = [line for line in database.splitlines() if line.startswith("| " + ref + " |")]
        require(len(lines) == 1 and re.findall(r"\| ([A-Z]\d\d) \|", lines[0]) == [owner],
                f"{ref} 迁移责任错误")
        require(any(ref in line and f"[TASK-{owner}]" in line for line in matrix.splitlines()),
                f"{ref} 主责未进入需求矩阵")
        require(any(p.startswith(("platform/identity/", "foundation/java/hh-auth-bff-starter/"))
                    and "/contracts/" not in p for p in cards[owner]["paths"]),
                f"{owner} 无实现目录")
    paths = spec["paths"]
    callback = paths["/v1/auth/callback"]["get"]
    require(any(q["name"] == "iss" and q["in"] == "query" and q["required"]
                for q in callback["parameters"]), "回调必须有 iss")
    require(paths["/v1/service-clients"]["post"]["tags"][0] == "H10", "机器身份归属")
    require(set(paths["/v1/themes"]) == {"get", "post"}, "主题必须支持发布和读回")
    for method, op in paths["/v1/themes"].items():
        body = op["requestBody"] if method == "post" else op["responses"]["200"]
        schema = body["content"]["application/json"]["schema"]
        props = schema["properties"]
        require({"fallback_mode", "login_mode"} <= set(schema["required"])
                and {"theme_version", "login_entry_url"} <= set(props)
                and set(props["login_mode"]["enum"]) == {"DEFAULT", "THEME", "CUSTOM"}
                and props["fallback_mode"]["enum"] == ["DEFAULT"], "主题模式字段或回退缺失")
        rules = {rule["if"]["properties"]["login_mode"]["const"]: rule["then"]["required"]
                 for rule in schema.get("allOf", []) if "login_mode" in rule["if"]["properties"]}
        require("theme_version" in rules.get("THEME", [])
                and "login_entry_url" in rules.get("CUSTOM", []), "主题条件约束缺失")


# V3.3 直接交接必须保留，即使删边后仍可经另一条路径抵达。
ENGINEERING_INPUTS = {
    "F08": "F06", "F09": "F08", "K02": "F05", "P04": "F12",
    "U03": "P04", "U07": "P10", "R06": "U11", "D06": "S08",
}
ENGINEERING_CASES = {
    "V3-G01": ("F10", "R07"),
    "V3-G02": ("K10", "U11"),
    "V3-G03": ("U07", "U11"),
    "V3-G04": ("H12", "P14"),
    "V3-G05": ("P14", "R07"),
    "V3-G06": ("S10", "R07"),
    "V3-G07": ("R06", "R07"),
    "V3-G08": ("V06", "V07"),
}


def check_engineering(cards):
    for key, dep in ENGINEERING_INPUTS.items():
        require(dep in cards[key]["requires"], f"{key} 缺少工程交接 {dep}")
    for code, (owner, review) in ENGINEERING_CASES.items():
        require(any(case["id"] == code for case in cards[owner]["cases"]),
                f"{code} 主责错误")
        for key in (owner, review, "D07"):
            require(cards[key]["required_checks"].count(code) == 1, f"{key} 缺失或重复 {code}")


def referenced_contract(spec, operation):
    """Resolve local JSON pointers and effective security without expanding cycles."""
    pending = [operation]
    resolved = {}
    security = operation.get("security", spec.get("security", []))
    pending.extend({"$ref": "#/components/securitySchemes/" +
                    name.replace("~", "~0").replace("/", "~1")}
                   for requirement in security for name in requirement)
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            pending.extend(node.values())
            if "$ref" not in node:
                continue
            ref = node["$ref"]
            require(isinstance(ref, str) and ref.startswith("#/components/"),
                    f"只接受本地组件引用 {ref}")
            if ref in resolved:
                continue
            target = spec
            for part in ref[2:].split("/"):
                require(not re.search(r"~(?![01])", part), f"非法组件指针 {ref}")
                part = part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, list):
                    require(re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(target),
                            f"组件下标无效 {ref}")
                    target = target[int(part)]
                else:
                    require(isinstance(target, dict) and part in target, f"缺少组件 {ref}")
                    target = target[part]
            require(isinstance(target, (dict, bool)), f"组件类型无效 {ref}")
            resolved[ref] = target
            pending.append(target)
    return security, resolved


def unique_rows(text, pattern):
    rows = re.findall(pattern, text, re.M)
    require(len(dict(rows)) == len(rows), "正文编号重复 "+pattern)
    return dict(rows)


def chapters(text):
    """Index headings, keeping nested content up to the next peer or parent."""
    result = {}
    marks = list(re.finditer(r"^(#{2,4}) +(.+)$", text, re.M))
    for i, mark in enumerate(marks):
        end = next((m.start() for m in marks[i+1:] if len(m[1]) <= len(mark[1])), len(text))
        result.setdefault(mark[2], []).append(text[mark.start():end].strip())
    return result


def chapter(index, title):
    matches = [body for name, bodies in index.items()
               if name == title or name.startswith(title+" ") for body in bodies]
    require(len(matches) == 1 and "\n" in matches[0], f"章节缺失、重复或空白 {title}")
    return matches[0]


def platform_sections(index, source):
    selected = {}
    for line in source.splitlines():
        if not line.startswith("- docs/platform-v3.md "):
            continue
        ref = line.split(".md ", 1)[1]
        if ref == "第 1–4 节及 5.1–5.3 的认证约束":
            names = ["1.", "2.", "3.", "4.", "5.1", "5.2", "HH IAM 平台边界与交付", "5.3"]
        elif ref == "§7 状态与发布判断":
            names = ["状态与发布判断"]
        elif ref == "§5 的 5.1–5.3":
            names = ["5.1", "5.2", "HH IAM 平台边界与交付", "5.3"]
        else:
            match = re.fullmatch(r"§5 的 (5\.\d+)", ref)
            require(match, "未知架构引用 "+line)
            names = [match[1]]
        selected.update({name: chapter(index, name) for name in names})
    return selected


def studio_binder(docs):
    """Bind each Studio task to its product sections, engineering rules and test rows."""
    prd = chapters((docs / "01-产品需求/HH-Deploy-Studio-PRD.md").read_text("utf-8"))
    design = chapters((docs / "03-系统架构/HH-Deploy-Studio-技术架构设计.md").read_text("utf-8"))
    qa = (docs / "07-测试与验收/HH-Deploy-Studio-验收矩阵.md").read_text("utf-8")
    rows = unique_rows(qa, r"^\| (SV\d\d) \| (.+)$")
    require(set(rows) == {f"SV{i:02}" for i in range(1, 96)}, "Studio 场景目录不完整")
    work = unique_rows((docs / "06-执行计划/HH-Deploy-Studio-开发任务拆分.md").read_text("utf-8"),
                       r"^\| (W\d\d) (.+)$")
    require(set(work) == STUDIO, "Studio 工作项不完整")
    covered = set()

    def bind(key, data, req, source):
        require(req == f"REQ-{108 + int(key[1:]):03}", key+" 需求编号错误")
        hds = re.findall(r"HDS-\d\d", source)
        sv = re.findall(r"SV\d\d", source)
        topics = re.findall(r"架构第(\d+)节", source)
        require(hds and sv and topics and len(sv) == len(set(sv)), key+" 来源缺失或重复")
        require(all(i in rows for i in sv), key+" 引用未知场景")
        assigned = [a[:4] for a in data["studio_checks"] if a.startswith("SV")]
        require(sv == assigned, key+" 第 4 节与执行计划的场景不一致")
        covered.update(sv)
        data["studio"] = dict(work=work[key], requirements={i: chapter(prd, i) for i in hds},
                              architecture={i: chapter(design, i+".") for i in topics},
                              scenarios={i: rows[i] for i in sv})
        if key == STUDIO_GATE:
            data["studio"]["integration"] = chapter(chapters(qa), "8.")
    return bind, covered, set(rows)


def source_binder(docs, spec, operations, api, db, domain):
    arch = docs / "03-系统架构"
    prd = (docs / "prd.md").read_text("utf-8")
    prd_sections = chapters(prd)
    requirements = unique_rows(prd, r"^\| (FR-\d{2}|H\d{2}) \| (.+)$")
    features = chapters((docs / "01-产品需求" / "功能清单.md").read_text("utf-8"))
    platform = chapters((docs / "platform-v3.md").read_text("utf-8"))
    design = chapters((arch / "系统架构设计.md").read_text("utf-8"))
    modular = chapters((arch / "V3.2模块化单体与认证契约.md").read_text("utf-8"))
    revision = (arch / "V3.3.5正式冻结基线候选.md").read_text("utf-8")
    decisions = unique_rows((docs / "00-项目总览" / "技术决策记录.md").read_text("utf-8"),
                            r"^\| (ADR-\d+) \| (.+)$")
    tactical = chapter(chapters(domain), "战术实现")
    api_parts = chapters(api)
    common = chapter(api_parts, "总则")
    models = unique_rows(chapter(api_parts, "共享结构"), r"^\| ([A-Za-z]\w*) \| (.+)$")
    index = unique_rows(chapter(api_parts, "调用表"), r"^\| (API-\d{3}) \| (.+)$")
    require(index.keys() == operations.keys(), "API 调用表与操作不一致")
    dependencies = {oid: referenced_contract(spec, op) for oid, (_, _, op) in operations.items()}
    studio, covered, expected_sv = studio_binder(docs)
    require(len(operations) == sum(len(m) for m in spec["paths"].values()), "重复操作编号")

    def bind(key, data, text):
        source = data["sources"]
        row = data["tests"][0]
        req, fr = [x.strip() for x in row.split("|")[1:3]]
        if key in STUDIO:
            studio(key, data, req, source)
            require(fr == "、".join(data["studio"]["requirements"]), key+" 需求来源不一致")
            data["requirement"] = (fr, chapter(features, req))
            data["governance"] = revision
            return
        require(fr in requirements and (not fr.startswith("H") or
                (key == fr and requirements[fr].startswith(req+" |"))), key+" 缺少 PRD "+fr)
        for ref in re.findall(r"^- docs/prd\.md (.+)$", source, re.M):
            match = re.fullmatch(r"§([\d.]+) (FR-\d+)", ref)
            require(match and match[2] == fr and "| "+fr+" |" in chapter(prd_sections, match[1]),
                    key+" PRD 与矩阵不一致")
        data["governance"] = revision
        data["requirement"] = (fr, requirements[fr], chapter(features, req))
        data["platform"] = platform_sections(platform, source)
        if "系统架构设计.md" in source:
            data["system"] = [chapter(design, name) for name in
                              ("HH IAM 平台边界与交付", "登录页面职责与验收")]
        if "V3.2模块化单体与认证契约.md" in source:
            titles = ["首期部署", "模块清单", "六个运行平台与独立发布治理"]
            if key.startswith(("H", "P")) or key in {"D07", "F09", "K09", "U03", "U06", "U07"}:
                titles += ["身份领域与唯一写入方", "OIDC 协议矩阵", "管理与个人安全命令"]
            titles += ["配置、观测与恢复验收", "固定验收环境与责任"]
            data["modular"] = {title: chapter(modular, title) for title in titles}
        if "技术决策记录.md" in source:
            require(all(f"ADR-{i:02}" in decisions for i in range(1, 5)), "缺少 ADR-01 至 ADR-04")
            data["decisions"] = [decisions[f"ADR-{i:02}"] for i in range(1, 5)]
        if "领域驱动设计.md" in source:
            data["tactical"] = tactical
        if "数据库设计.md" in source or "DB-" in text:
            data["db_common"] = db.split("| 编号 |", 1)[0]
        ids = set(re.findall(r"API-\d{3}", text + "\n" + row))
        if ids or "API接口契约.md" in source:
            data["api_common"] = common
            data["api_components"] = {}
            data["models"] = {}
            for oid in sorted(ids):
                require(oid in dependencies and oid in data, key+" 缺少操作正文 "+oid)
                data["api_components"][oid] = (index[oid], dependencies[oid])
                words = re.findall(r"\b[A-Z]\w*\b", data[oid][1])
                while words:
                    word = words.pop()
                    if word in models and word not in data["models"]:
                        data["models"][word] = models[word]
                        words.extend(re.findall(r"\b[A-Z]\w*\b", models[word]))
    return bind, covered, expected_sv


def bind_revision(cards, docs):
    """Bind task-specific requirements and referenced contracts before signing."""
    arch = docs / "03-系统架构"
    revision = (arch / "V3.3.1工程一致性修订.md").read_text("utf-8")
    topics = dict(re.findall(r"^## (.+?)\n([\s\S]*?)(?=^## |\Z)", revision, re.M))
    rows = re.findall(r"^\| ([A-Z]\d\d) \| (.+?) \| (.+?) \|$", revision, re.M)
    expected = set("P04 P05 P06 P07 U07 P14 F05 F06 F08 X01 F04 F12 P10 D01 D03 V06 D06 F09 F13 D07".split())
    require(len(rows) == len(expected) and {k for k, _, _ in rows} == expected, "EC331 任务不完整")
    spec = parse_json((arch / "openapi.json").read_text("utf-8"))
    operations = {op["operationId"]: (path, method, op) for path, methods in spec["paths"].items()
                  for method, op in methods.items()}
    api = (arch / "API接口契约.md").read_text("utf-8")
    sections = dict(re.findall(r"^## (API-\d+) ([\s\S]*?)(?=^## |\Z)", api, re.M))
    base = (arch / "V3.3工程能力增强.md").read_text("utf-8")
    design = dict(re.findall(r"^## (.+?)\n([\s\S]*?)(?=^## |\Z)", base, re.M))
    inputs = {k: {} for k in cards}
    db = (arch / "数据库设计.md").read_text("utf-8")
    tables = dict(re.findall(r"^\| (DB-\d+) \| (.+)$", db, re.M))
    domain = (arch / "领域驱动设计.md").read_text("utf-8")
    contexts = dict(re.findall(r"^\| (BC-\d+) (.+)$", domain, re.M))
    rules = (docs / "08-Agent执行规范" / "Agent总执行规范.md").read_text("utf-8")
    for name, body in design.items():
        if name == "验收入口":
            continue
        for key in re.findall(r"\b[A-Z]\d\d\b", next((line for line in base.splitlines()
                             if line.startswith("| "+name+" |")), "")):
            inputs[key][name] = body
    for key, topic, check in rows:
        require(topic in topics, key+" 未登记专题")
        inputs[key][topic] = topics[topic]
        if key == "F06":
            inputs[key]["计划"] = topics["可靠性与交付"]
        cards[key]["revision_check"] = check
        cards[key]["required_checks"].append("EC331")
    freeze = (arch / "V3.3.2架构冻结候选.md").read_text("utf-8")
    topics = dict(re.findall(r"^## (.+?)\n([\s\S]*?)(?=^## |\Z)", freeze, re.M))
    rows = re.findall(r"^\| ([A-Z]\d\d) \| (.+?) \| (.+?) \|$", freeze, re.M)
    expected = set("F02 F09 F13 P04 P05 P06 P07 P08 P09 P10 P14 U07 U08 S08 M05 R08 D01 D03 V06 D06 D07".split())
    require(len(rows) == len(expected) and {k for k, _, _ in rows} == expected, "EC332 任务不完整")
    update = (arch / "V3.3.3架构冻结修订.md").read_text("utf-8")
    revised = dict(re.findall(r"^## (.+?)\n([\s\S]*?)(?=^## |\Z)", update, re.M))
    qa = docs / "07-测试与验收"
    matrix = (qa / "需求追踪矩阵.md").read_text("utf-8")
    tests = (qa / "测试用例.md").read_text("utf-8")
    sections_by_req = dict(re.findall(
        r"^## (?:TEST|REQ)-(\d{3}) ([\s\S]*?)(?=^## |^### REQ-\d+ · TASK-|\Z)", tests, re.M))
    vectors = "\n".join((qa / (name+".md")).read_text("utf-8") for name in
                        ("测试用例", "API测试规范", "UI视觉验收规范", "前后端联调规范"))
    test_rows = re.findall(r"^\| (TEST-[A-Z0-9-]+) \| (.+)$", vectors, re.M)
    by_id = dict(test_rows)
    require(len(by_id) == len(test_rows), "测试编号重复")
    for row in matrix.splitlines():
        if not row.startswith("| REQ-"):
            continue
        key = re.search(r"\[TASK-([A-Z]\d\d)\]", row)[1]
        ids = re.findall(r"TEST-[A-Z0-9-]+", row)
        require(len(ids) == len(set(ids)) and all(i in by_id for i in ids), key+" 测试缺失或重复")
        number = row.split("|")[1].strip().removeprefix("REQ-")
        require(number in sections_by_req, key+" 缺少测试正文")
        inputs[key]["tests"] = (row, sections_by_req[number], {i: by_id[i] for i in ids})
    require(all("tests" in data for data in inputs.values()), "缺少任务测试定义")
    counts = {"P04": 3, "P05": 4, "F02": 2, "F09": 2, "U08": 2}
    revision4 = (arch / "V3.3.4冻结前一致性修订.md").read_text("utf-8")
    policy, inventory = revision4.split("## 必测场景")
    scenarios = {}
    role_flow = (qa / "前后端联调规范.md").read_text("utf-8").split("## API-027 角色授权联调")
    require(len(role_flow) == 2, "缺少角色联调输入")
    for owner in ("P05", "U08", "F09"):
        inputs[owner]["role_flow"] = role_flow[1]
    for code, names in re.findall(r"^\| (EC332-[A-Z]\d\d-\d\d) \| (.*?) \|$", inventory, re.M):
        ids = names.split()
        require(code not in scenarios and ids and len(ids) == len(set(ids)), code+" 场景缺失或重复")
        scenarios[code] = ids
    require(set(scenarios) == {i[5:] for i in by_id if i.startswith("TEST-EC332-")}, "专项场景登记不完整")
    for key, topic, assertion in rows:
        related = {topic, "治理"}
        if key in "F09 P04 P05 P06 U07 U08 D07".split():
            related.update(("授权", "契约"))
        if key in ("F02", "D03", "V06"):
            related.add("契约")
        inputs[key]["freeze"] = {name: (topics[name], revised[name]) for name in sorted(related)}
        codes = [f"EC332-{key}-{i:02}" for i in range(1, counts.get(key, 1)+1)]
        actual = [i[5:] for i in inputs[key]["tests"][2] if i.startswith("TEST-EC332-")]
        require(actual == codes and all(by_id["TEST-"+i].startswith("TASK-"+key+" | ")
                                        for i in codes), key+" 专项验收与任务不符")
        cards[key]["required_checks"].extend(codes)
        cards[key]["freeze_check"] = assertion
        cards[key]["required_checks"].append("EC332")
    for owner in sorted(expected - {"D07"}):
        cards["D07"]["required_checks"].extend(
            code for code in cards[owner]["required_checks"] if code.startswith("EC332-"))
    ancestry = validate(cards)
    require(expected - {"D07"} <= ancestry["D07"], "D07 缺少专项上游")
    for task, deps in {"P07": "P05", "P08": "P07", "P09": "P08", "U08": "P09",
                       "S08": "P09", "M05": "P09", "R08": "P09", "D03": "D01",
                       "V06": "D03 D02", "D07": "V06 D06 D05"}.items():
        require(set(deps.split()) <= ancestry[task], task+" 缺少冻结前置")
    db_notes = [line for line in db.splitlines() if "DB-" in line and not line.startswith("|")]
    def sections_for(path, prefix):
        return dict(re.findall(r"^## (" + prefix + r"-\d+) ([\s\S]*?)(?=^## |\Z)",
                               (docs / path).read_text("utf-8"), re.M))

    page_defs = sections_for("02-UI设计规范/页面详细设计.md", "PAGE")
    component_defs = sections_for("05-前端开发/组件接口契约.md", "CMP")
    guides = {side: (docs / path).read_text("utf-8") for side, path in (
        ("前端任务包", "05-前端开发/API调用规范.md"), ("后端任务包", "04-后端开发/接口实现规范.md"))}
    bind_sources, covered, expected_sv = source_binder(docs, spec, operations, api, db, domain)
    for pack in docs.glob("*开发/*任务包/TASK-*.md"):
        key = pack.stem[5:]
        text = pack.read_text("utf-8-sig")
        normalized, count = re.subn(r"(定义摘要为 `)[0-9a-f]{64}(`)", r"\1<definition>\2", text)
        require(count == 1, key+" 摘要占位不唯一")
        cards[key]["scenario_ids"] = {i: scenarios[i] for i in cards[key]["required_checks"] if i in scenarios}
        inputs[key]["revision4"] = policy
        inputs[key]["guide"] = guides[pack.parent.name]
        if pack.parent.name == "前端任务包":
            refs = inputs[key]["tests"][0] + "\n" + text
            for token in set(re.findall(r"(?:PAGE|CMP)-\d{3}", refs)):
                inputs[key][token] = (page_defs if token.startswith("PAGE") else component_defs)[token]
        inputs[key]["pack"] = normalized
        inputs[key]["rules"] = rules
        if key == "D07":
            inputs[key]["release_checks"] = {i: body for i, body in by_id.items()
                                              if i.startswith("TEST-EC332-")}
        inputs[key]["contract"] = text.split("## 8.")[1].split("## 9.")[0]
        for code in set(re.findall(r"(?:DB|BC)-\d{3}", text)):
            if code.startswith("DB-"):
                inputs[key][code+"-notes"] = [line for line in db_notes if code in line]
            inputs[key][code] = (tables if code.startswith("DB") else contexts)[code]
        inputs[key]["sources"] = text.split("## 4.")[1].split("## 5.")[0]
        for oid in set(re.findall(r"API-\d{3}", text + "\n" + inputs[key]["tests"][0])):
            require(oid in operations and oid in sections, key+" 缺少操作 "+oid)
            inputs[key][oid] = (operations[oid], sections[oid])
        if key in STUDIO:
            inputs[key]["studio_checks"] = cards[key]["acceptance"]
        bind_sources(key, inputs[key], text)
    require(covered == expected_sv, "Studio 场景未全部分配")
    for key, card in cards.items():
        require("sources" in inputs[key], key+" 缺失任务包")
        card["context_digest"] = digest(inputs[key])
        card["definition"] = digest({k: v for k, v in card.items() if k != "definition"})


def read_cards(folder=HERE):
    cards = {}
    for number in range(1, 11):
        path = folder / f"{number:02}.md"
        if not path.exists():
            raise ValueError(f"缺少计划分组 {path.name}")
        source = path.read_text(encoding="utf-8")
        headings = list(HEAD.finditer(source))
        require(headings, f"{path.name} 没有任务")
        for i, match in enumerate(headings):
            key, title = match.groups()
            end = headings[i + 1].start() if i + 1 < len(headings) else len(source)
            body = source[match.start():end].strip()
            require(key not in cards, f"{key} 重复")
            fields = {}
            for label in ("前置", "治理", "可写", "执行与交付", "验证入口", "交付证据"):
                lines = re.findall(r"^\*\*" + label + r"\*\* (.+)$", body, re.M)
                require(len(lines) == 1, f"{key} 缺失或重复字段 {label}")
                fields[label] = lines[0]
            tests = re.findall(r"^- \[ \] (.+)$", body, re.M)
            require(len(tests) >= 2, f"{key} 至少两个验收条件")
            deps = [] if fields["前置"] == "无" else fields["前置"].split()
            require(len(set(deps)) == len(deps), f"{key} 前置重复")
            review = fields["治理"].split(" · ")
            require(len(review) == 3 and review[0] in {"R1", "R2", "R3"} and all(review),
                    f"{key} 需标明风险、决策角色与复核角色")
            require(review[1] != review[2], f"{key} 决策与复核需区分")
            if key not in ("F01", "K01"):
                require(f"engineering/verify.py {key}" in fields["验证入口"], f"{key} 检查编号不符")
            cards[key] = dict(id=key, title=title, stage=number, requires=deps,
                              risk=review[0], owner=review[1], reviewer=review[2],
                              scope=fields["可写"], work=fields["执行与交付"],
                              acceptance=tests, verify=fields["验证入口"],
                              evidence=fields["交付证据"], body=body, cases=[])
    ancestry = validate(cards)
    check_authentication(cards, ancestry)
    owners = {}
    casebook = (folder / "v3-acceptance.md").read_text(encoding="utf-8")
    for line in casebook.splitlines():
        if not line.startswith("| V3-"):
            continue
        parts = [item.strip() for item in line.strip("|").split("|")]
        require(len(parts) == 5 and all(parts), f"无效验收行 {line}")
        case, key, scenario, expected, evidence = parts
        require(case not in owners and key in cards and cards[key]["stage"] <= 8,
                f"{case} 重复或引用的主线任务不存在")
        require(case in " ".join(cards[key]["acceptance"]), f"{case} 未纳入 {key} 的验收条件")
        owners[case] = key
        cards[key]["cases"].append(dict(id=case, scenario=scenario, expected=expected,
                                        evidence=evidence))
    required = {f"V3-{group}{n:02}" for group, size in {"A": 12, "B": 6, "C": 4, "D": 5, "E": 6, "G": 8}.items()
                for n in range(1, size + 1)}
    require(owners.keys() == required, f"V3 验收编号差异 {sorted(owners.keys() ^ required)}")
    for key, card in cards.items():
        recheck = ["V3-" + suffix for suffix in RECHECK.get(key, "").split()]
        card["recheck"] = sorted(owners) if key == "D07" else recheck
        for case in card["recheck"]:
            require(owners.get(case) in ancestry[key], f"{key} 尚不能复核 {case}")
    assign_versions(folder, cards, ancestry)
    require("F05" in cards["F06"]["requires"], "F06 缺少 F05 配置契约")
    check_engineering(cards)
    bind_revision(cards, folder.parent)
    return cards


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def relative_path(value):
    path = value.replace("\\", "/").removesuffix("/")
    parts = path.split("/")
    require(path and not PureWindowsPath(path).drive and ":" not in path
            and all(p and p not in (".", "..") and p == p.rstrip(" .") for p in parts),
            "必须使用无跳转的仓库相对路径")
    return path


def within(path, rule):
    path, rule = path.casefold(), rule.casefold()
    return path == rule.rstrip("/") or (rule.endswith("/") and path.startswith(rule))


def check_path(card, value, root=ROOT):
    """Preflight only. Actual writes still require workspace and CI authorization."""
    path = relative_path(value)
    require(not any(within(path, rule) for rule in LOCKED), "独立保护区域")
    require(any(within(path, rule) for rule in card["paths"]), "不在本卡范围")
    require(card["risk"] == "R3" or not any(within(path, rule) for rule in PROTECTED),
            "路径最低风险为 R3")
    candidate = root / path
    require(candidate.resolve() == candidate.absolute(), "禁止符号链接或目录联接")
    return path


def assign_versions(folder, cards, ancestry):
    names = []
    cumulative = set()
    for line in (folder / "milestones.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| V"):
            continue
        parts = [x.strip() for x in line.strip("|").split("|")]
        require(len(parts) == 4 and all(parts), f"里程碑列错误 {line}")
        version, ids, demo, proof = parts
        names.append(version)
        for key in ids.split():
            require(key in cards and cards[key]["stage"] < 9 and "milestone" not in cards[key],
                    f"{version} 的任务重复、非主线或不存在 {key}")
            cards[key].update(milestone=version, demo=demo, release_evidence=proof)
            cumulative.add(key)
        gate = ids.split()[-1]
        missing = cumulative - ancestry[gate] - {gate}
        require(not missing, f"{version} 汇总任务 {gate} 未覆盖 {sorted(missing)}")
        cards[gate]["release_gate"] = True
    require(tuple(names) == MILESTONES, "里程碑必须从 V0.1 到 V1.0 依次登记")
    for key, card in cards.items():
        if card["stage"] == 9:
            card["milestone"] = "选做"
        if card["stage"] == 10:
            card["milestone"] = "Studio"
        require("milestone" in card, f"{key} 未分配里程碑")
    order = MILESTONES + ("选做", "Studio")
    protected = PROTECTED + tuple(
        p for c in cards.values() if c["risk"] == "R3"
        for p in re.findall(r"`([^`]+)`", c["scope"])
    )
    for key, card in cards.items():
        for dep in card["requires"]:
            require(order.index(cards[dep]["milestone"]) <= order.index(card["milestone"]),
                    f"{key} 依赖后续版本 {dep}")
        paths = re.findall(r"`([^`]+)`", card["scope"])
        require(paths and "、".join(f"`{p}`" for p in paths) == card["scope"], f"{key} 路径格式错误")
        own = f"engineering/checks/{key}/"
        for path in paths:
            rel = relative_path(path)
            rules = LOCKED if card["risk"] == "R3" else LOCKED + protected
            require(not any(within(rel, p) or within(p.rstrip("/"), path) for p in rules),
                    f"{key} 的目录触及受保护区域 {path}")
            require(not within(rel, "engineering/checks/") or within(rel, own),
                    f"{key} 不能改其他任务的检查器")
            require(path == rel or path == rel + "/", f"{key} 的范围请使用正斜杠")
        if key not in ("F01", "K01"):
            paths.append(own)
        card["paths"] = list(dict.fromkeys(paths))
        card["rule_version"] = RULE_VERSION
        card["required_checks"] = [f"AC{n:02}" for n in range(1, len(card["acceptance"])+1)]
        card["required_checks"] += [case["id"] for case in card["cases"]]
        card["required_checks"] += card["recheck"]
        card["required_checks"] += [
            f"OI{n:02}" for n, owner in enumerate(PROTOCOL_OWNERS, 1)
            if key in (owner, "H12", "D07")
        ]
        card["definition"] = digest(card)


def validate(cards):
    ancestry = {}
    def visit(key, trail):
        require(key in cards, f"无对应任务 {key}")
        require(key not in trail, "循环依赖 " + " → ".join(trail + [key]))
        if key not in ancestry:
            deps = set(cards[key]["requires"])
            result = deps.copy()
            for dep in deps:
                result.update(visit(dep, trail + [key]))
            ancestry[key] = result
        return ancestry[key]
    for key, card in cards.items():
        parents = visit(key, [])
        require(key == "F01" or "F01" in parents, f"{key} 未连接起点")
        if card["stage"] <= 8:
            require(all(cards[p]["stage"] <= 8 for p in parents), f"{key} 主线依赖选做任务")
            gate = GATES[card["stage"] - 1]
            require(key == gate or key in visit(gate, []), f"{key} 未纳入 {gate}")
            require(key == "D07" or key in visit("D07", []), f"{key} 未纳入发布验收")
        else:
            require("D07" in parents, f"{key} 需在主线后执行")
    require({k for k, c in cards.items() if c["stage"] == 10} == STUDIO, "Studio 任务组不完整")
    require(STUDIO - {STUDIO_GATE} <= ancestry[STUDIO_GATE], "W28 未覆盖全部 Studio 工作项")
    for key, prerequisites in {
        "W05": {"X03"}, "W12": {"X04"}, "W15": {"X05"}, "W23": {"X06"},
        "W27": {"X02"}, "W19": {"W31", "W33", "W54"}, "W34": {"W48", "W33"},
        "W35": {"W19", "W34", "W55"}, "W36": {"W35"},
        "W61": {"W19", "W31", "W54", "W55"}, "W62": {"W36", "W56", "W60", "W61"},
    }.items():
        require(prerequisites <= ancestry[key], key+" 缺少 Studio 安全或交付前置")
    return ancestry


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def parse_json(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "JSON 包含重复字段或用例编号")
        return obj
    return json.loads(text, object_pairs_hook=unique)


def read_evidence(directory, key, filename):
    path = directory / key / filename
    require(path.resolve() == path.absolute() and path.is_file(), f"{key} 缺少本地证据 {filename}")
    require(0 < path.stat().st_size <= 4 * 1024 * 1024, f"{filename} 为空或超出摘要限制")
    text = path.read_text(encoding="utf-8-sig")
    require(nonempty(text), f"{filename} 为空")
    return text


def expected(card, verified):
    require(set(card["requires"]) <= verified.keys(), "前置任务未签收或需重验")
    return dict(task=card["id"], definition=card["definition"], rule_version=RULE_VERSION,
                upstream={k: verified[k] for k in card["requires"]})


# Public verification material is provisioned outside the checkout by administrators.
TRUST = Path("C:/ProgramData/HHFramework/authority.pub" if os.name == "nt"
             else "/etc/hh-framework/authority.pub")


def attest(directory, key, purpose, payload):
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ValueError("验签环境缺少 cryptography，不能放行") from exc
    require(TRUST.is_file() and TRUST.resolve() == TRUST.absolute(), "缺少受控验签公钥")
    public = Ed25519PublicKey.from_public_bytes(bytes.fromhex(TRUST.read_text("ascii").strip()))
    signature = bytes.fromhex(read_evidence(directory, key, purpose + ".sig").strip())
    try:
        public.verify(signature, digest(["hh_framework", RULE_VERSION, key, purpose, payload]).encode("ascii"))
    except InvalidSignature as exc:
        raise ValueError(f"{key} {purpose} 签名无效") from exc


def snapshot(root, card, sources):
    require(isinstance(sources, list) and sources and all(nonempty(p) for p in sources),
            "必须列出实际交付文件")
    require(len({p.casefold() for p in sources}) == len(sources), "重复文件")
    manifest = {}
    for name in sources:
        require(check_path(card, name, root) == name, "请使用规范路径")
        path = root / name
        if not path.exists():
            manifest[name] = None  # deletion must be confirmed against the trusted diff
            continue
        require(path.is_file(), "只能登记文件")
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
        manifest[name] = checksum.hexdigest()
    require(any(manifest.values()), "快照缺少实存文件")
    return digest(manifest)


def identity(value):
    require(nonempty(value) and re.fullmatch(r"[a-z0-9][a-z0-9._@-]{0,127}", value),
            "须使用统一身份源的规范主体 ID")
    return value


class Verified(dict):
    """Keep the actual signed inputs alongside the approval digests for this pass."""
    def __init__(self):
        super().__init__()
        self.records = {}


BATCH_TASKS = {"V06", "V07", "D05", "D06", "D07"}


def release_fields(card, verified):
    if card["id"] not in BATCH_TASKS:
        return {}
    require("D03" in verified and "D03" in verified.records, "缺少有效发行锁")
    lock = verified.records["D03"]["manifest"]
    fields = dict(release_manifest_digest=lock)
    if card["id"] == "D07":
        sources = {}
        for code in card["scenario_ids"]:
            owner = code.split("-")[1]
            if owner == "D07":
                continue
            require(owner in verified and owner in verified.records, code+" 上游未签收")
            record = verified.records[owner]
            require(code in record["suites"], code+" 缺少源专项")
            sources[code] = dict(source_task=owner, source_check=code,
                                 source_definition_digest=record["definition"],
                                 source_approval_digest=verified[owner],
                                 source_evidence_digest=record["proof"],
                                 source_suite_digest=record["suites"][code],
                                 release_manifest_digest=lock)
        fields["release_sources"] = sources
    return fields


def check_release(directory, card, verified, result, run):
    key = card["id"]
    fields = release_fields(card, verified)
    if key == "D03":
        path = directory / key / "release.lock"
        require(path.resolve() == path.absolute() and path.is_file()
                and 0 < path.stat().st_size <= 4194304, "缺少发行锁或大小非法")
        fields["release_manifest_digest"] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name, value in fields.items():
        require(result.get(name) == value, key+" 批次或专项来源不符 "+name)
    if fields:
        require(run.get("release_manifest_digest") == fields["release_manifest_digest"], key+" 实测批次不符")


def check_scenarios(card, name, cases):
    require(set(card["scenario_ids"].get(name, [])) <= cases.keys(), name+" 必测场景缺失")


def template(card, verified):
    result = expected(card, verified)
    result.update(release_fields(card, verified))
    if card["id"] == "D03":
        result["release_manifest_digest"] = ""
    claim = card.get("claim") or {}
    result.update(executor=claim.get("executor", ""), claim_id=claim.get("claim_id", ""), revision="", sources=[], run_id="", environment="", checks={
        name: dict(command="", status="not_run", exit_code=None, tests=0)
        for name in card["required_checks"]
    })
    return result


def inspect_evidence(directory, card, verified, claim=None):
    key = card["id"]
    required = expected(card, verified)
    report = read_evidence(directory, key, "report.md")
    result = parse_json(read_evidence(directory, key, "result.json"))
    require(isinstance(result, dict), "结果必须为对象")
    for field, value in required.items():
        require(result.get(field) == value, f"{field} 与当前任务或上游签收不符")
    for field in ("executor", "revision", "environment"):
        require(nonempty(result.get(field)), f"结果缺少 {field}")
    checks = result.get("checks")
    require(isinstance(checks, dict) and set(card["required_checks"]) <= set(checks),
            "未覆盖所有验收条件与跨模块场景")
    for name, row in checks.items():
        require(isinstance(row, dict) and nonempty(row.get("command"))
                and row.get("status") == "passed" and type(row.get("exit_code")) is int
                and row["exit_code"] == 0 and type(row.get("tests")) is int and row["tests"] > 0,
                f"{name} 含失败、跳过、零用例或不完整的验证")
    identity(result["executor"])
    claim = claim or card.get("claim")
    require(claim and required["upstream"] == claim["upstream"] and result.get("claim_id") == claim["claim_id"]
            and result["executor"] == claim["executor"], "实测记录与当前领取不一致")
    require(nonempty(result.get("run_id")), "缺少运行编号")
    require(result["revision"] == snapshot(directory.parent, card, result.get("sources")),
            "交付文件与实测快照不符")
    raw = read_evidence(directory, key, "tests.json")
    run = parse_json(raw)
    require(isinstance(run, dict) and all(run.get(k) == result[k] for k in
            ("task", "executor", "revision", "run_id", "environment")), "测试运行与交付不匹配")
    suites = run.get("suites")
    require(isinstance(suites, dict) and suites.keys() == checks.keys(), "原始用例覆盖不一致")
    for name, row in checks.items():
        suite = suites[name]
        require(isinstance(suite, dict) and suite.get("command") == row["command"]
                and type(suite.get("exit_code")) is int and suite["exit_code"] == 0,
                f"{name} 执行命令或退出码不符")
        cases = suite.get("cases")
        require(isinstance(cases, dict) and len(cases) == row["tests"]
                and all(nonempty(k) and v == "passed" for k, v in cases.items()),
                f"{name} 实测用例不符")
        check_scenarios(card, name, cases)
    check_release(directory, card, verified, result, run)
    proof = digest([result, report, raw])
    attest(directory, key, "run", proof)
    if isinstance(verified, Verified):
        verified.records[key] = dict(definition=card["definition"], proof=proof,
                                     manifest=result.get("release_manifest_digest"),
                                     suites={name: digest(suites[name]) for name in card["scenario_ids"]})
    return proof, result["executor"]


def verify_signoff(entry, evidence, executor, risk):
    fields = {"digest", "owner", "reviewer", "accepted_at"}
    require(isinstance(entry, dict) and set(entry) == fields,
            "签收必须有证据摘要、决策人、复核人和时间，不能只登记路径")
    require(all(nonempty(v) for v in entry.values()) and entry["digest"] == evidence,
            "签收信息为空或证据已变更")
    owner, reviewer = (entry[k].strip().casefold() for k in ("owner", "reviewer"))
    require(executor.strip().casefold() not in (owner, reviewer), "执行人不能自批")
    require(risk == "R1" or owner != reviewer, "R2/R3 要求决策人与复核人不同")
    timestamp(entry["accepted_at"])


def timestamp(value):
    require(nonempty(value), "缺少时间")
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(when.tzinfo is not None and when <= datetime.now(timezone.utc), "时间须带时区且不能在未来")
    return when


MOVES = {
    "可开始": {"执行中"}, "执行中": {"等待验证", "阻塞", "失败"},
    "等待验证": {"验证通过", "阻塞", "失败"},
    "验证通过": {"等待评审", "退回", "重新验证"},
    "等待评审": {"已验收", "退回", "重新验证"},
    "已验收": {"重新验证"},
    **{state: {"执行中"} for state in ("阻塞", "失败", "退回", "重新验证")},
}


def replay(history, cards):
    require(isinstance(history, list), "缺少审计记录")
    active, signed, enabled, claims = {}, {}, [], {}
    previous, last = "", None
    for event in history:
        require(isinstance(event, dict) and set(event) == {
            "task", "actor", "at", "to", "reason", "executor", "entry", "previous"
        } and event["previous"] == previous and nonempty(event["reason"]), "审计链断裂或字段错误")
        identity(event["actor"])
        now = timestamp(event["at"])
        require(last is None or last <= now, "审计时间倒序")
        last, previous = now, digest(event)
        key, target, entry = event["task"], event["to"], event["entry"]
        require(nonempty(key) and key in cards and nonempty(target), "未知任务或状态")
        card = cards[key]
        if target == "启用":
            require(card["stage"] in (9, 10) and key not in enabled and entry is None
                    and event["executor"] is None and all(cards[d]["stage"] < 9 or d in enabled
                    for d in card["requires"]), "选做启用顺序错误")
            enabled.append(key)
            continue
        require(card["stage"] < 9 or key in enabled, "选做未启用")
        old = "已验收" if key in signed else active.get(key, {}).get("status", "可开始")
        require(target in MOVES[old], f"{key} 非法迁移 {old} → {target}")
        executor = identity(event["executor"])
        if target in {"执行中", "等待验证", "验证通过", "等待评审", "已验收"}:
            require(set(card["requires"]) <= signed.keys(), f"{key} 前置未签收")
        if target == "执行中":
            claims[key] = dict(executor=executor, claimed_at=event["at"], claim_id=previous,
                               upstream={d: digest(signed[d]) for d in card["requires"]})
        require(claims[key]["executor"] == executor, "非重开操作不能更换执行人")
        if target == "已验收":
            require(isinstance(entry, dict) and timestamp(claims[key]["claimed_at"])
                    <= timestamp(entry.get("accepted_at")) <= now, "签收时间与领取不符")
            signed[key] = entry
            del active[key]
        else:
            require(entry is None, "非签收事件不得携带签收信息")
            signed.pop(key, None)
            active[key] = dict(claims[key], status=target)
    return active, signed, enabled, claims


def approval_payload(card, entry, claim):
    return [card["owner"], card["reviewer"], claim, entry]


def read_progress(path, cards, directory=None):
    directory = directory or ROOT / ".hh-evidence"
    data = parse_json(path.read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict) and {"accepted", "enabled"} <= set(data)
            and set(data) <= {"accepted", "enabled", "active", "history"}, "进度文件格式错误")
    signed, enabled, active = data["accepted"], data["enabled"], data.get("active", {})
    require(isinstance(signed, dict) and isinstance(enabled, list) and isinstance(active, dict),
            "进度类型错误")
    a, b, c, claims = replay(data.get("history", []), cards)
    require((active, signed, enabled) == (a, b, c), "登记与审计历史不匹配")
    verified, invalid = Verified(), {}

    def resolve(key):
        if key not in signed or key in verified or key in invalid:
            return
        card = cards[key]
        for dep in card["requires"]:
            resolve(dep)
        try:
            evidence, executor = inspect_evidence(directory, card, verified, claims[key])
            verify_signoff(signed[key], evidence, executor, card["risk"])
            identity(signed[key]["owner"])
            identity(signed[key]["reviewer"])
            attest(directory, key, "approval", approval_payload(card, signed[key], claims[key]))
            verified[key] = digest(signed[key])
        except (OSError, ValueError, RuntimeError) as err:
            invalid[key] = str(err)

    for key in signed:
        resolve(key)
    for key, registration in active.items():
        status = registration["status"]
        if status in {"执行中", "等待验证"} and any(
                verified.get(d) != proof for d, proof in claims[key]["upstream"].items()):
            invalid[key] = "前置签收失效或变更，暂停并重新领取"
        if status in {"验证通过", "等待评审"}:
            try:
                inspect_evidence(directory, cards[key], verified, claims[key])
            except (OSError, ValueError, RuntimeError) as err:
                invalid[key] = str(err)
    for key, card in cards.items():
        missing = [k for k in card["requires"] if k not in verified]
        if key in invalid:
            status = "重新验证"
        elif key in verified:
            status = "已验收"
        elif card["stage"] >= 9 and key not in enabled:
            status = "未启用"
        elif missing:
            status = "等待 " + " ".join(missing)
        else:
            status = active[key]["status"] if key in active else "可开始"
        card.update(status=status, claim=claims.get(key), proof=verified.get(key), issue=invalid.get(key))
    return verified, invalid


def print_versions(cards):
    cumulative = ready = 0
    for version in MILESTONES:
        group = [c for c in cards.values() if c["milestone"] == version]
        count = sum(c["status"] == "已验收" for c in group)
        cumulative += len(group)
        ready += count
        print(f"{version}  本版 {count}/{len(group)}  累计 {ready}/{cumulative}  {group[0]['demo']}")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["snapshot", "check", "ready", "prompt", "list", "json",
                                            "milestones", "scope", "template", "proof"])
    parser.add_argument("task", nargs="?", help="例如 F01")
    parser.add_argument("paths", nargs="*", help="scope 检查仓库相对路径，改名传入两端")
    parser.add_argument("--state", type=Path, default=HERE / "progress.json")
    args = parser.parse_args()
    cards = read_cards()
    verified, invalid = read_progress(args.state, cards)
    if args.action in ("snapshot", "scope", "template", "proof", "prompt"):
        key = (args.task or "").upper()
        require(key in cards, "请指定有效任务编号")
        card = cards[key]
    else:
        require(not args.task, "该命令无需任务编号")
    require(not args.paths or args.action in ("scope", "snapshot"), "仅 scope 和 snapshot 接受路径参数")
    if args.action == "check":
        require(not invalid, "\n".join(f"{k} 需重验。{v}" for k, v in invalid.items()))
        core = sum(c["stage"] <= 8 for c in cards.values())
        print(f"V3.3.5 结构与登记检查通过。主线 {core}，选做 {len(cards)-core-len(STUDIO)}，Studio {len(STUDIO)}，"
              f"里程碑 {len(MILESTONES)}，跨模块场景 {sum(len(c['cases']) for c in cards.values())}，"
              f"已核验登记 {len(verified)}。")
    elif args.action == "milestones":
        print_versions(cards)
    elif args.action == "snapshot":
        print(snapshot(ROOT, card, args.paths))
    elif args.action == "scope":
        require(args.paths, "请提供变更路径")
        for path in args.paths:
            try:
                check_path(card, path)
            except ValueError as err:
                raise ValueError(f"{key} 拒绝 {path}。{err}") from err
        print(f"{key} 路径预检通过，共 {len(args.paths)} 项。当前状态为{card['status']}，预检不授予写权限。")
    elif args.action in ("template", "proof"):
        require(card["status"] != "未启用", "请先按计划启用选做任务")
        if args.action == "template":
            print(json.dumps(template(card, verified), ensure_ascii=False, indent=2))
        else:
            evidence, _ = inspect_evidence(ROOT / ".hh-evidence", card, verified)
            print(evidence)
    elif args.action == "json":
        print(json.dumps([{k: v for k, v in c.items() if k != "body"} for c in cards.values()],
                         indent=2, ensure_ascii=False))
    elif args.action == "prompt":
        print(f"只处理 HH Framework 的 {key}，里程碑 {card['milestone']}，状态为{card['status']}。")
        packs = list(HERE.parent.glob(f"*/[前后]端任务包/TASK-{key}.md"))
        require(len(packs) == 1, "任务包缺失或重复")
        print(f"先读 AGENTS.md 和 {packs[0].relative_to(HERE.parents[1]).as_posix()}，"
              "仅加载第 4 节列明的上下文及直接上游报告结论。核对第 5 节范围，登记领取后才可实施。")
        if card["status"] == "可开始":
            print("尚未领取，禁止直接实施。")
        elif card["status"] != "执行中":
            print("仅供评审。当前不得自动执行，先核对状态、证据和授权。")
        if card["issue"]:
            print(card["issue"])
        if card["claim"]:
            print("领取登记", card["claim"]["executor"], card["claim"]["claimed_at"])
        for dep in card["requires"]:
            print(f"- {dep} {cards[dep]['title']} · {verified.get(dep, '尚无有效签收')}")
        print(f"\n任务来源 docs/plan/{card['stage']:02}.md\n")
        print(card["body"])
        if "freeze_check" in card:
            print("EC332", card["freeze_check"])
        if "revision_check" in card:
            print("EC331", card["revision_check"])
        for case in card["cases"]:
            print(f"\n{case['id']}  {case['scenario']}\n{case['expected']}\n证据需含{case['evidence']}。")
        if card.get("demo"):
            print(f"\n本版联调目标（不扩展单卡范围）　{card['demo']}")
        if card.get("release_gate"):
            print(f"汇总本版交付与恢复证据　{card['release_evidence']}")
        if card["recheck"]:
            print("按 docs/plan/v3-acceptance.md 逐项复验或核对本版证据　" + " ".join(card["recheck"]))
        print(f"规则 {RULE_VERSION}　定义 {card['definition']}")
        print(f"结果项按清单顺序及场景编号　{' '.join(card['required_checks'])}")
        print(f"最终决策角色为{card['owner']}，复核角色为{card['reviewer']}。")
        print("先核对授权工具、环境与实际路径。越界、风险升级或证据不足时停止受影响操作。")
        if card["risk"] == "R3":
            print("高影响项只在获准的隔离环境演练，决策与复核分离。")
        elif card["risk"] == "R2":
            print("先列出接口、数据、构建和使用方影响，准备兼容性变更与恢复说明。")
        print("只交付通用能力，使用合成样本。前端统一采用 React 19 + Ant Design Pro v6，"
              "配套 TypeScript（TSX）、Umi Max 4、antd 6、ProComponents 3 和 pnpm。"
              "原型与模板示例不作为验收基准。")
        print(f"用 python docs/plan/plan.py scope {key} <路径...> 检查变更路径，改名需检查两端。")
        print(f"按 template {key} 交付 .hh-evidence/{key}/ 下的 result.json、report.md、tests.json，"
              "由可信验证方出具 run.sig，独立签收后提供 approval.sig。")
        print("保留实测命令、退出码、证据、风险、未运行项与限制。不能改写历史迁移、正式基准或自行登记验收。")
    else:
        for card in cards.values():
            if args.action == "list" or card["status"] == "可开始":
                issue = f"　{card['issue']}" if card['issue'] else ""
                print(f"{card['id']}  {card['title']}  [{card['status']}]  "
                      f"{card['risk']} · {card['owner']} · {card['milestone']}{issue}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        run()
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
