"""F12 验证包、数据和事务边界：边界规则引擎、夹具编译、真实数据库隔离与 EC331 装配检查。

本模块供 `engineering/checks/F12/check.py` 调用，只做本地验证：
- 包引用图与规则（模块依赖、公开端口、内部包、循环、启动入口、领域层依赖、表归属与跨域 SQL/外键）；
- 真实 javac 编译夹具验证公开端口正例与私有类型反例；
- 调用 `foundation/java/database/boundary` 的 ArchUnit 与真实 PostgreSQL 双角色双 schema 隔离用例；
- 用真实 JDK 编译运行 `hh.core.Budgets` 故障注入探针（EC331）。
不修改源码、不写进度登记、不接触生产环境。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIXTURES = ROOT / "engineering/fixtures/boundaries"
WORKSPACES = FIXTURES / "workspaces"
WIRING = FIXTURES / "wiring"
BUDGETS_JAVA = ROOT / "foundation/java/core/src/main/java/hh/core/Budgets.java"
BOUNDARY_MODULE = "foundation/java/database/boundary"

# ---------- Java 源文件解析 ----------

PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][\w.]*)\s*;", re.M)
IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z_][\w.]*(?:\.\*)?)\s*;", re.M)
MAIN_RE = re.compile(r"public\s+static\s+void\s+main\s*\(")
TYPE_RE = re.compile(r"\b(?:class|interface|record|enum)\s+([A-Z][A-Za-z0-9_]*)")
CREATE_TABLE_RE = re.compile(r"(?i)\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?([a-z_][a-z0-9_]*)")
REFERENCES_RE = re.compile(r"(?i)\breferences\s+(?:([a-z_][a-z0-9_]*)\.)?([a-z_][a-z0-9_]*)")
SQL_WRITE_RE = re.compile(r"(?is)\b(?:insert\s+into|update|delete\s+from)\s+([a-z_][a-z0-9_]*)")
SQL_READ_RE = re.compile(r"(?is)\bselect\b[^;]*?\bfrom\s+([a-z_][a-z0-9_]*)")
STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


@dataclass(frozen=True)
class JavaSource:
    path: Path
    rel: str
    module: str
    package: str
    imports: tuple[str, ...]
    source: str


def _parse_java(path: Path, rel: str, module: str, text: str) -> JavaSource:
    pkg = PACKAGE_RE.search(text)
    return JavaSource(path, rel, module, pkg.group(1) if pkg else "",
                      tuple(IMPORT_RE.findall(text)), text)


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", " ", text)


def _signature_text(text: str) -> str:
    """取出类声明层的文本（花括号深度 0 与 1），用于判断公开签名是否泄露内部类型。

    深度 1 是类体中的字段/方法声明头（方法体在深度 2 及以下，不参与判断），
    因此方法体内的内部实现依赖不会误报，只有签名（返回/参数/字段/继承）会命中。
    """
    clean = _strip_comments(text)
    match = re.search(r"\b(?:public\s+|final\s+|abstract\s+|sealed\s+)*(?:class|interface|record|enum)\b", clean)
    if not match:
        return ""
    body = clean[match.start():]
    depth = 0
    out = []
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth <= 1:
            out.append(ch)
    return "".join(out)


def _is_domain(package: str) -> bool:
    return ".domain" in package or package.endswith(".domain") or ".domain." in package


def scan_workspace(name: str):
    """读取夹具工作区，返回 (meta, files)。"""
    base = WORKSPACES / name
    meta = json.loads((base / "modules.json").read_text(encoding="utf-8"))
    files = []
    for m in meta["modules"]:
        root = base / m["root"]
        for path in sorted(root.rglob("*.java")):
            text = path.read_text(encoding="utf-8")
            files.append(_parse_java(path, path.relative_to(base).as_posix(), m["id"], text))
    return meta, files


def _module_of_import(meta, fqn: str):
    for m in meta["modules"]:
        base = m["base"]
        if fqn == base or fqn.startswith(base + "."):
            return m
    return None


def _cycle(graph: dict[str, set[str]]) -> list[str]:
    """返回依赖环路径（含首尾同名节点），无环返回空列表。"""
    color: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str):
        color[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in graph:
                continue
            if color.get(nxt, 0) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if color.get(nxt, 0) == 0:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        color[node] = 2
        return None

    for node in sorted(graph):
        if color.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return []


DOMAIN_IMPORT_RULES = (
    ("DOMAIN_IMPORTS_SPRING", lambda imp: imp.startswith("org.springframework.")),
    ("DOMAIN_IMPORTS_JDBC", lambda imp: imp.startswith("java.sql.") or imp.startswith("javax.sql.")),
    ("DOMAIN_IMPORTS_JDBC_DIALECT",
     lambda imp: imp.startswith("hh.database.api.") or imp.endswith("PostgresDialect")),
    ("DOMAIN_IMPORTS_PERSISTENCE",
     lambda imp: imp.startswith("jakarta.persistence.") or imp.startswith("javax.persistence.")),
    ("DOMAIN_IMPORTS_HTTP_DTO", lambda imp: ".web.dto." in imp or imp.endswith(".dto") or ".dto." in imp),
)
HTTP_CLIENT_IMPORTS = ("java.net.http.", "org.springframework.web.client.", "org.springframework.web.reactive.function.client.")


def analyze_workspace(name: str) -> dict:
    """对夹具工作区运行包引用图与边界规则，返回违规、依赖边与表归属。"""
    meta, files = scan_workspace(name)
    modules = {m["id"]: m for m in meta["modules"]}
    violations: list[dict] = []
    edges: set[tuple[str, str]] = set()

    def add(code: str, module: str, file: str, detail) -> None:
        violations.append({"code": code, "module": module, "file": file, "detail": detail})

    # 各模块内部（非端口包）类型名，用于检测公开端口/适配器签名是否泄露内部类型
    internal_types: dict[str, set[str]] = {}
    for m in meta["modules"]:
        port = m.get("port")
        names = set()
        for f in files:
            if f.module != m["id"]:
                continue
            if port and (f.package == port or f.package.startswith(port + ".")):
                continue
            names.update(TYPE_RE.findall(_strip_comments(f.source)))
        internal_types[m["id"]] = names

    for f in files:
        for imp in f.imports:
            target = _module_of_import(meta, imp)
            if target is None or target["id"] == f.module:
                continue
            edges.add((f.module, target["id"]))
            if target["id"] not in modules[f.module].get("allows", []):
                add("UNDECLARED_MODULE_DEPENDENCY", f.module, f.rel,
                    f"导入 {imp} 但未在 allows 中声明依赖 {target['id']}")
            port = target.get("port")
            if not port or not (imp == port or imp.startswith(port + ".")):
                add("CROSS_MODULE_INTERNAL_ACCESS", f.module, f.rel,
                    f"导入 {imp} 不在 {target['id']} 公开端口 {port} 内")
        # 领域层依赖
        if _is_domain(f.package):
            for imp in f.imports:
                matched = False
                for code, test in DOMAIN_IMPORT_RULES:
                    if test(imp):
                        add(code, f.module, f.rel, f"领域层包 {f.package} 引用 {imp}")
                        matched = True
                        break
                if matched:
                    continue
                target = _module_of_import(meta, imp)
                if target is not None and target["id"] != f.module:
                    add("DOMAIN_IMPORTS_OTHER_CONTEXT", f.module, f.rel,
                        f"领域层直接引用 {target['id']} 的 {imp}")
        # 公开端口与远程适配器签名泄露内部类型
        module_meta = modules[f.module]
        port = module_meta.get("port")
        sig = _signature_text(f.source)
        own_types = set(TYPE_RE.findall(_strip_comments(f.source)))
        leaked = sorted(t for t in internal_types[f.module] - own_types
                        if re.search(r"\b" + re.escape(t) + r"\b", sig))
        if leaked:
            if port and (f.package == port or f.package.startswith(port + ".")):
                add("PORT_LEAKS_INTERNAL_IMPLEMENTATION", f.module, f.rel,
                    f"公开端口 {f.package} 的签名暴露内部类型 {leaked}")
            elif ".adapter." in f.package or f.package.endswith(".adapter"):
                add("REMOTE_ADAPTER_LEAKS_INTERNAL", f.module, f.rel,
                    f"适配器 {f.package} 的公开签名暴露内部类型 {leaked}")
        # 禁止经回环 HTTP 绕过本地端口
        for imp in f.imports:
            if imp.startswith(HTTP_CLIENT_IMPORTS) or "HttpURLConnection" in f.source:
                add("LOOPBACK_HTTP_CALL", f.module, f.rel, f"模块直接引用 HTTP 客户端 {imp}")
                break

    # 模块依赖环（声明 allows + 观察到的实际依赖）
    declared = {m["id"]: set(m.get("allows", [])) for m in meta["modules"]}
    for src, dst in edges:
        declared[src].add(dst)
    cycle = _cycle(declared)
    if cycle:
        add("MODULE_DEPENDENCY_CYCLE", cycle[0], "", " -> ".join(cycle))

    # 启动入口数量
    entries = [f for f in files
               if "@SpringBootApplication" in f.source or "SpringApplication.run(" in f.source
               or MAIN_RE.search(_strip_comments(f.source))]
    if len(entries) > 1:
        add("SECOND_ENTRY_POINT", "", "", [f"{f.rel}" for f in entries])

    # 迁移与表归属
    owners: dict[str, set[str]] = {}
    refs: list[tuple[str, str, str | None, str]] = []
    for m in meta["modules"]:
        mig_dir = WORKSPACES / name / m["root"] / "migrations"
        if not mig_dir.is_dir():
            continue
        for sql_path in sorted(mig_dir.glob("*.sql")):
            sql = sql_path.read_text(encoding="utf-8")
            for table in CREATE_TABLE_RE.findall(sql):
                owners.setdefault(table.lower(), set()).add(m["id"])
            for schema, table in REFERENCES_RE.findall(sql):
                refs.append((m["id"], table.lower(), schema.lower() if schema else None, sql_path.name))
    for table, mods in sorted(owners.items()):
        if len(mods) > 1:
            add("MIGRATION_TABLE_CONFLICT", ",".join(sorted(mods)), "", f"表 {table} 被多个所有者声明")
    for module_id, table, schema, fname in refs:
        table_owners = owners.get(table, set())
        if (schema and any(schema != o for o in table_owners)) or (table_owners and module_id not in table_owners):
            add("CROSS_DOMAIN_FOREIGN_KEY", module_id, fname,
                f"外键引用 {schema + '.' if schema else ''}{table}，其所有者 {sorted(table_owners)}")

    # Java 字符串里的跨模块 SQL 写入/读取
    for f in files:
        for literal in STRING_RE.findall(f.source):
            tables_written = {t.lower() for t in SQL_WRITE_RE.findall(literal)}
            tables_read = {t.lower() for t in SQL_READ_RE.findall(literal)}
            for table in sorted(tables_written | tables_read):
                table_owners = owners.get(table)
                if table_owners and f.module not in table_owners and len(table_owners) == 1:
                    if table in tables_written:
                        add("CROSS_MODULE_WRITE", f.module, f.rel,
                            f"SQL 写入表 {table}，所有者 {sorted(table_owners)}")
                    else:
                        add("CROSS_MODULE_SQL_READ", f.module, f.rel,
                            f"SQL 读取表 {table}，所有者 {sorted(table_owners)}")

    return {
        "workspace": name,
        "modules": sorted(modules),
        "edges": sorted([list(e) for e in edges]),
        "entries": [f.rel for f in entries],
        "tables": {t: sorted(ms) for t, ms in sorted(owners.items())},
        "violations": violations,
    }


def violation_codes(report: dict) -> set[str]:
    return {item["code"] for item in report["violations"]}


# ---------- 真实仓库边界扫描 ----------

REAL_UNITS = (
    # (unit, package prefixes, allowed dependencies)
    ("boot", ("hh.boot",), ("contracts", "core", "observability")),
    ("contracts", ("hh.contracts",), ("security-api",)),
    ("security-api", ("hh.security",), ()),
    ("core", ("hh.core",), ()),
    ("observability", ("hh.observability",), ()),
    ("database-api", ("hh.database",), ()),
    ("events", ("hh.events",), ()),
    # 身份域各子模块的包统一归属 iam 单元（对应 build/units/units.json 的 iam 模块）
    ("iam", (
        "hh.pools", "hh.accounts", "hh.keys", "hh.credentials", "hh.sso", "hh.directory",
        "hh.catalog", "hh.authorizationcode", "hh.tokens", "hh.factors", "hh.refresh",
        # P05 角色授予、H10 服务账号、P07 策略决策、P09 撤权诊断、P13 安装激活、P16 会话退出、P12 登录主题、H11 本人安全中心子模块
        "hh.grants", "hh.serviceaccounts", "hh.policy", "hh.diagnostics", "hh.bootstrap", "hh.session", "hh.themes", "hh.accountweb",
    ), ()),
    # 字段策略基础库（foundation/java/field-policy）独立成单元
    ("field-policy", ("hh.fieldpolicy",), ()),
    # 业务模块归属与 build/units/units.json 一致，不增加跨单元依赖。
    ("ops", ("hh.audit", "hh.jobs"), ()),
    ("open", ("hh.gateway",), ()),
    # S03 编号、S01 数据字典与 S02 分层参数同属基础能力单元，不增加跨单元依赖。
    ("basic", ("hh.numbering", "hh.dictionary", "hh.settings"), ()),
    # 文件服务与数据交换模块（platform/file、platform/data-transfer）归属与 build/units/units.json 的 file 一致
    ("file", ("hh.file", "hh.export", "hh.imports"), ()),
    # 身份链路集成装配模块（platform/identity/integration）显式声明可依赖的单元
    ("identity-integration", ("hh.integration",), ("iam", "open", "auth-bff-starter")),
    # M02 消息模板与站内信（platform/messaging）归属独立消息单元，与 build/units/units.json 的 message 模块一致
    ("message", ("hh.messaging",), ()),
    # M04 版本化审批定义（platform/approval/definition）及 M05/M06 审批运行时与集成工作台归属工作流审批单元
    ("workflow", ("hh.definition", "hh.runtime", "hh.approval"), ()),
    # M03 实时通知入口（platform/realtime）归属独立实时通知单元
    ("realtime", ("hh.realtime",), ()),
    # 同源 BFF 启动器（foundation/java/hh-auth-bff-starter）独立成单元
    ("auth-bff-starter", ("hh.hhauthbffstarter",), ()),
    # R03 发布的 Java 接入包（foundation/java/platform-sdk）只依赖 JDK，独立成单元且不依赖内部单元
    ("platform-sdk", ("hh.platformsdk",), ()),
    # X06 AI 知识检索授权边界（platform/ai）独立成单元，不依赖内部单元
    ("ai-retrieval", ("hh.ai",), ()),
)

# 允许直接引用 HTTP 客户端的单元：BFF Starter 需访问外部 OIDC issuer，不属于模块间回环调用
HTTP_CLIENT_ALLOWED_UNITS = {"auth-bff-starter"}


def _real_unit_of(package: str):
    for unit, prefixes, allowed in REAL_UNITS:
        for prefix in prefixes:
            if package == prefix or package.startswith(prefix + "."):
                return unit, allowed
    return None, ()


def _real_main_java_files(root: Path = ROOT):
    bases = [root / "contracts/src/main/java"]
    bases += sorted((root / "foundation/java").glob("*/src/main/java"))
    # 平台既有直接模块（如 audit/gateway/numbering），也有 identity/runtime 等子模块。
    bases += sorted((root / "platform").glob("*/src/main/java"))
    bases += sorted((root / "platform").glob("*/*/src/main/java"))
    for base in bases:
        if base.is_dir():
            yield from sorted(base.rglob("*.java"))


def analyze_real(root: Path = ROOT) -> dict:
    """扫描真实仓库的生产 Java 源码与迁移，验证当前边界无违规。"""
    violations: list[dict] = []
    edges: set[tuple[str, str]] = set()
    entries: list[str] = []
    files = []
    for path in _real_main_java_files(root):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        parsed = _parse_java(path, rel, "", text)
        unit, allowed = _real_unit_of(parsed.package)
        if unit is None:
            violations.append({"code": "UNKNOWN_PACKAGE_UNIT", "module": "", "file": rel,
                               "detail": f"包 {parsed.package} 未归属任何单元"})
            continue
        parsed = JavaSource(parsed.path, rel, unit, parsed.package, parsed.imports, parsed.source)
        files.append(parsed)
        for imp in parsed.imports:
            if not imp.startswith("hh."):
                continue
            target, _ = _real_unit_of(imp)
            if target is None or target == unit:
                continue
            edges.add((unit, target))
            if target not in allowed:
                violations.append({"code": "UNDECLARED_MODULE_DEPENDENCY", "module": unit, "file": rel,
                                   "detail": f"单元 {unit} 导入 {imp}（单元 {target} 未在允许依赖内）"})
        if "@SpringBootApplication" in text or "SpringApplication.run(" in text:
            entries.append(rel)
        if unit not in HTTP_CLIENT_ALLOWED_UNITS:
            for imp in parsed.imports:
                if imp.startswith(HTTP_CLIENT_IMPORTS) or "HttpURLConnection" in text:
                    violations.append({"code": "LOOPBACK_HTTP_CALL", "module": unit, "file": rel,
                                       "detail": f"模块直接引用 HTTP 客户端 {imp}"})
                    break
        if _is_domain(parsed.package):
            for imp in parsed.imports:
                for code, test in DOMAIN_IMPORT_RULES:
                    if test(imp):
                        violations.append({"code": code, "module": unit, "file": rel,
                                           "detail": f"领域层包 {parsed.package} 引用 {imp}"})
                        break

    graph = {unit: set(allowed) for unit, _, allowed in REAL_UNITS}
    for src, dst in edges:
        graph[src].add(dst)
    cycle = _cycle(graph)
    if cycle:
        violations.append({"code": "MODULE_DEPENDENCY_CYCLE", "module": cycle[0], "file": "",
                           "detail": " -> ".join(cycle)})
    if len(entries) != 1:
        violations.append({"code": "SECOND_ENTRY_POINT", "module": "", "file": "",
                           "detail": entries})

    # 真实迁移：路径中的模块名取 platform 下的第一段（platform/identity -> iam）
    owners: dict[str, set[str]] = {}
    refs = []
    for sql_path in sorted((root / "platform").glob("*/**/src/main/resources/db/migration/**/*.sql")):
        rel = sql_path.relative_to(root).as_posix()
        module = rel.split("/")[1]
        sql = sql_path.read_text(encoding="utf-8")
        for table in CREATE_TABLE_RE.findall(sql):
            owners.setdefault(table.lower(), set()).add(module)
        for schema, table in REFERENCES_RE.findall(sql):
            refs.append((module, table.lower(), schema.lower() if schema else None, rel))
    for table, mods in sorted(owners.items()):
        if len(mods) > 1:
            violations.append({"code": "MIGRATION_TABLE_CONFLICT", "module": ",".join(sorted(mods)),
                               "file": "", "detail": f"表 {table} 被多个所有者声明"})
    for module, table, schema, rel in refs:
        table_owners = owners.get(table, set())
        if (schema and any(schema != o for o in table_owners)) or (table_owners and module not in table_owners):
            violations.append({"code": "CROSS_DOMAIN_FOREIGN_KEY", "module": module, "file": rel,
                               "detail": f"外键引用 {schema + '.' if schema else ''}{table}"})

    return {"workspace": "real", "modules": sorted({unit for unit, _, _ in REAL_UNITS}),
            "edges": sorted([list(e) for e in edges]), "entries": entries,
            "tables": {t: sorted(ms) for t, ms in sorted(owners.items())}, "violations": violations}


# ---------- 夹具编译与运行（真实 javac / java） ----------

def _tool(name: str) -> str:
    home = os.environ.get("JAVA_HOME")
    if home:
        candidate = Path(home) / "bin" / (name + (".exe" if os.name == "nt" else ""))
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(f"JDK {name} unavailable")


def javac(sources: list[Path | str], out_dir: Path, classpath: str | None = None):
    """编译 Java 源文件，英文诊断便于稳定断言。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [_tool("javac"), "-J-Duser.language=en", "-J-Duser.country=US", "-encoding", "UTF-8",
           "-d", str(out_dir)]
    if classpath:
        cmd += ["-cp", classpath]
    cmd += [str(s) for s in sources]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf8", errors="replace", timeout=180)
    diagnostics = [line for line in (proc.stdout + proc.stderr).splitlines() if line.strip()][:8]
    return proc.returncode, diagnostics


def run_class(class_name: str, out_dir: Path, timeout: int = 60):
    proc = subprocess.run([_tool("java"), "-cp", str(out_dir), class_name], capture_output=True,
                          text=True, encoding="utf8", errors="replace", timeout=timeout)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()[-400:]


def compile_workspace(name: str, out_dir: Path):
    _, files = scan_workspace(name)
    return javac([f.path for f in files], out_dir)


# ---------- EC331：装配校验与真实 Budgets 故障注入 ----------

LIMIT_RE = re.compile(r'"(\w+)"\s*,\s*new\s+Limit\((\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)')


def parse_budgets_limits() -> dict[str, dict]:
    """从真实 hh.core.Budgets 解析各执行器限额，作为装配校验的基线。"""
    text = BUDGETS_JAVA.read_text(encoding="utf-8")
    limits = {}
    for name, threads, queue, connections, deadline in LIMIT_RE.findall(text):
        limits[name] = {"threads": int(threads), "queue": int(queue),
                        "connections": int(connections), "deadlineMs": int(deadline)}
    return limits


def validate_wiring(path: Path, limits: dict[str, dict]) -> list[dict]:
    """校验执行器装配：每个工作负载独占线程池，IAM 预留不被共享且连接预算不超限。"""
    spec = json.loads(path.read_text(encoding="utf-8"))
    violations: list[dict] = []
    execs = spec.get("executors", [])
    pools: dict[str, str] = {}
    workloads: dict[str, dict] = {}
    for item in execs:
        name = item.get("workload")
        pool = item.get("pool")
        if name in workloads:
            violations.append({"code": "DUPLICATE_WORKLOAD", "workload": name})
        workloads[name] = item
        if pool in pools:
            violations.append({"code": "SHARED_EXECUTOR_WIRING", "workload": name,
                               "detail": f"工作负载 {name} 与 {pools[pool]} 共用线程池 {pool}"})
        else:
            pools[pool] = name
        if any(int(item.get(k, 0)) < 1 for k in ("threads", "queue", "connections", "deadlineMs")):
            violations.append({"code": "INVALID_EXECUTOR_LIMIT", "workload": name})
    if set(workloads) != set(limits):
        violations.append({"code": "WIRING_WORKLOAD_MISMATCH",
                           "detail": f"装配工作负载 {sorted(workloads)} 与真实 Budgets {sorted(limits)} 不一致"})
    for name, limit in limits.items():
        item = workloads.get(name)
        if not item:
            continue
        for key, expected in limit.items():
            if int(item.get(key, -1)) != expected:
                violations.append({"code": "WIRING_MISMATCH", "workload": name,
                                   "detail": f"{key}={item.get(key)} 与真实 Budgets {expected} 不符"})
    iam = workloads.get("iam")
    if not iam or int(iam.get("threads", 0)) != limits.get("iam", {}).get("threads", -1) \
            or int(iam.get("connections", 0)) != limits.get("iam", {}).get("connections", -1):
        violations.append({"code": "IAM_RESERVATION_WIRING_INVALID", "detail": "IAM 预留线程/连接与真实配置不符"})
    try:
        required = int(spec["replicas"]) * sum(int(e["connections"]) for e in execs) + int(spec["operationsReserve"])
        if required > int(spec["totalConnections"]):
            violations.append({"code": "CONNECTION_BUDGET_EXCEEDED", "detail": f"{required} > {spec['totalConnections']}"})
    except (KeyError, ValueError, TypeError):
        violations.append({"code": "INVALID_WIRING_SPEC"})
    return violations


def run_ec331_probe(work_dir: Path) -> dict:
    """用真实 JDK 编译 hh.core.Budgets 与探针，执行导出/治理故障注入。"""
    out = work_dir / "ec331"
    rc, diag = javac([BUDGETS_JAVA, HERE / "Ec331Probe.java"], out)
    if rc != 0:
        raise RuntimeError("EC331 探针编译失败: " + " | ".join(diag))
    proc = subprocess.run([_tool("java"), "-cp", str(out), "hh.f12.Ec331Probe"], capture_output=True,
                          text=True, encoding="utf8", errors="replace", timeout=180)
    if proc.returncode != 0:
        raise RuntimeError("EC331 探针运行失败: " + (proc.stdout + proc.stderr)[-400:])
    return json.loads(proc.stdout)


# ---------- foundation/java/database/boundary 的 Maven 用例 ----------

def run_java_boundary_suite(env: dict) -> dict:
    """运行 ArchUnit 包规则与真实 PostgreSQL 双角色隔离用例（surefire 报告聚合）。"""
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    run_env = os.environ.copy()
    run_env.update(env)
    run_env["HH_F12_ROOT"] = str(ROOT)
    reports = ROOT / BOUNDARY_MODULE / "target/surefire-reports"
    if reports.is_dir():
        shutil.rmtree(reports, ignore_errors=True)
    commands = [
        [str(wrapper), "-B", "-q", "-N", "install"],
        [str(wrapper), "-B", "-f", f"{BOUNDARY_MODULE}/pom.xml", "test"],
    ]
    logs = []
    for cmd in commands:
        run = ["cmd", "/c", *cmd] if os.name == "nt" else cmd
        proc = subprocess.run(run, cwd=str(ROOT), env=run_env, capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=1500)
        logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                     "tail": ((proc.stdout or "")[-1200:] + (proc.stderr or "")[-500:])})
        if proc.returncode != 0:
            raise RuntimeError(f"Java 边界用例失败 rc={proc.returncode}: {logs[-1]['command']} | {logs[-1]['tail']}")
    cases: dict[str, str] = {}
    for xml in sorted(reports.glob("TEST-*.xml")):
        tree = ET.parse(xml).getroot()
        for tc in tree.findall("testcase"):
            name = tc.attrib.get("name", "").split("(")[0]
            failed = (tc.find("failure") is not None or tc.find("error") is not None
                      or tc.find("skipped") is not None)
            cases[name] = "failed" if failed else "passed"
    return {"cases": cases, "logs": logs}


# ---------- 调试入口：python -B engineering/checks/F12/boundary_test.py ----------

if __name__ == "__main__":
    import sys
    sys.dont_write_bytecode = True
    result = {"real": analyze_real()}
    for ws in ("good", "bad-cycle", "bad-private", "bad-internal", "bad-leak", "bad-adapter",
               "bad-second-entry", "bad-domain", "bad-domain-dialect", "bad-write", "bad-migrations"):
        result[ws] = {"codes": sorted(violation_codes(analyze_workspace(ws))),
                      "violations": analyze_workspace(ws)["violations"]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
