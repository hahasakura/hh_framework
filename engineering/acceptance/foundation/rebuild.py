"""F10 本地框架包构建与客户工作区重建引擎（验收工具，离线只读为主）。

- 六单元（contracts/framework/governance/release/server/ui）最小可消费制品：版本、输入摘要、制品摘要与入口回执；
- 确定性版本锁 `build/distribution/foundation-package.json`（无时间戳，可独立复算）；
- 装配门禁：缺少已发布依赖、必要能力被移除、摘要失配、缺少真实数据库迁移记录时拒绝并报告来源；
- 客户工作区重建：仅通过只读的 hh-cli（init-app/compose/check）在全新目录按同一锁复现；
- F01–F09 证据索引：汇总前置任务卡本地证据。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CLI = ROOT / "engineering/cli/main.py"
PACKAGE_PATH = Path("build/distribution/foundation-package.json")
UNIT_ORDER = ("contracts", "framework", "governance", "release", "server", "ui")
UNIT_MODES = {
    "contracts": "maven-jar",
    "framework": "maven-jar",
    "server": "maven-jar",
    "governance": "governance-entry",
    "ui": "web-workspace",
    "release": "minimal-contract-sample",
}
# 构建产物、临时目录、探索原型（docs/ui）与归档不进入输入摘要
EXCLUDED_PARTS = {"target", "node_modules", "dist", "__pycache__", ".git", ".hh-tmp", ".playwright-cli"}
EXCLUDED_PREFIXES = ("build/distribution/", "docs/ui/", ".archive/")
BUILD_TIMEOUT = 900


# ---------- 通用摘要工具 ----------

def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return "sha256:" + checksum.hexdigest()


def digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(raw.encode("utf-8"))


def canonical_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


# ---------- 六单元登记与版本 ----------

def load_units(root: Path = ROOT) -> dict[str, dict]:
    base = root / "build/units"
    index = json.loads((base / "units.json").read_text("utf-8"))
    units = {}
    for key in UNIT_ORDER:
        units[key] = json.loads((base / index["units"][key]).read_text("utf-8"))
    return units


def _root_pom_version(root: Path) -> str:
    text = (root / "pom.xml").read_text("utf-8")
    match = re.search(r"<artifactId>hh-parent</artifactId>\s*<version>([^<]+)</version>", text)
    if not match:
        raise ValueError("POM_VERSION_MISSING")
    return match.group(1).strip()


def unit_version(root: Path, key: str) -> str:
    """从各单元真实版本源读取版本号。"""
    if key == "ui":
        return json.loads((root / "package.json").read_text("utf-8"))["version"]
    if key == "governance":
        text = (root / "docs/plan/plan.py").read_text("utf-8")
        match = re.search(r'RULE_VERSION\s*=\s*"hh-governance/([^"]+)"', text)
        if not match:
            raise ValueError("GOVERNANCE_RULE_VERSION_MISSING")
        return match.group(1)
    # contracts / framework / server / release 共用 hh-parent 版本
    return _root_pom_version(root)


def _iter_unit_files(root: Path, unit: dict):
    """按单元登记路径枚举输入文件；遍历时直接剪枝，避免进入 node_modules/原型/构建产物目录。"""
    for entry in unit["paths"]:
        base = root / entry.rstrip("/")
        if base.is_file() and not base.is_symlink():
            yield base
            continue
        if not base.is_dir():
            continue
        for current, dirs, files in os.walk(base, topdown=True):
            current_path = Path(current)
            rel_dir = current_path.relative_to(root).as_posix().rstrip("/") + "/"
            dirs[:] = sorted(d for d in dirs
                             if d not in EXCLUDED_PARTS
                             and not any((rel_dir + d + "/").startswith(p) for p in EXCLUDED_PREFIXES))
            for name in sorted(files):
                path = current_path / name
                rel = path.relative_to(root).as_posix()
                if path.is_symlink() or not path.is_file():
                    continue
                if any(rel.startswith(p) for p in EXCLUDED_PREFIXES):
                    continue
                yield path


def collect_inputs(root: Path, unit: dict, overlay: dict[str, bytes] | None = None):
    """汇总单元输入清单摘要；overlay 提供不改动真实文件的“单单元内部修改”模拟。"""
    manifest: dict[str, str] = {}
    overlay = overlay or {}
    for path in _iter_unit_files(root, unit):
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(part in EXCLUDED_PARTS for part in parts[:-1]):
            continue
        manifest[rel] = sha256_bytes(overlay[rel]) if rel in overlay else sha256_file(path)
    for rel, content in overlay.items():
        if rel not in manifest and not any(rel.startswith(prefix) for prefix in EXCLUDED_PREFIXES):
            manifest[rel] = sha256_bytes(content)
    return digest(manifest), len(manifest)


def pack_unit(root: Path, key: str, units: dict[str, dict], overlay: dict[str, bytes] | None = None) -> dict:
    """生成单元的最小可消费制品描述（确定性，不含时间戳）。"""
    unit = units[key]
    version = unit_version(root, key)
    inputs_digest, file_count = collect_inputs(root, unit, overlay)
    entry = unit["entry"]
    descriptor = {
        "unitId": unit["unit_id"],
        "produces": sorted(unit["produces"]),
        "version": version,
        "mode": UNIT_MODES[key],
        "inputsDigest": inputs_digest,
    }
    return {
        "key": key,
        "unitId": unit["unit_id"],
        "version": version,
        "entry": entry,
        "entryAvailable": (root / entry).is_file(),
        "mode": UNIT_MODES[key],
        "produces": sorted(unit["produces"]),
        "consumes": sorted(unit["consumes"]),
        "inputsDigest": inputs_digest,
        "inputFiles": file_count,
        "artifactDigest": digest(descriptor),
    }


def build_package(root: Path = ROOT, overlay: dict[str, bytes] | None = None,
                  overlay_unit: str | None = None) -> dict:
    """构建六单元框架包清单；overlay_unit 存在时仅该单元的输入被替换。"""
    units = load_units(root)
    packed = []
    for key in UNIT_ORDER:
        unit_overlay = overlay if overlay_unit in (None, key) else None
        packed.append(pack_unit(root, key, units, unit_overlay))
    package = {
        "schemaVersion": "1.0",
        "package": "hh-framework-foundation",
        "packageVersion": _root_pom_version(root),
        "ruleVersion": "hh-governance/" + unit_version(root, "governance"),
        "units": packed,
    }
    package["frameworkDigest"] = digest({
        "packageVersion": package["packageVersion"],
        "units": [{"unitId": u["unitId"], "version": u["version"], "artifactDigest": u["artifactDigest"]}
                  for u in packed],
    })
    return package


def write_package(root: Path = ROOT) -> Path:
    target = root / PACKAGE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(canonical_json(build_package(root)), encoding="utf-8")
    return target


# ---------- 装配门禁 ----------

def verify_package(root: Path, package_doc: dict | None = None) -> list[dict]:
    """对比已记录版本锁与当前源码：任一单元版本/输入/制品摘要或整体摘要漂移都拒绝。"""
    expected = build_package(root)
    doc = package_doc if package_doc is not None else json.loads((root / PACKAGE_PATH).read_text("utf-8"))
    errors: list[dict] = []
    doc_units = {u.get("unitId"): u for u in doc.get("units", []) if isinstance(u, dict)}
    for unit in expected["units"]:
        got = doc_units.pop(unit["unitId"], None)
        if got is None:
            errors.append({"code": "CAPABILITY_MISSING", "unit": unit["unitId"],
                           "detail": f"版本锁缺少单元 {unit['unitId']}，其产物 {unit['produces']} 缺失"})
            continue
        for field in ("version", "inputsDigest", "artifactDigest", "mode", "entry"):
            if got.get(field) != unit[field]:
                errors.append({"code": "ARTIFACT_DIGEST_MISMATCH" if field == "artifactDigest" else "FRAMEWORK_LOCK_MISMATCH",
                               "unit": unit["unitId"], "field": field,
                               "expected": unit[field], "actual": got.get(field),
                               "source": "foundation-package.json"})
    for extra in doc_units:
        errors.append({"code": "UNKNOWN_UNIT", "unit": extra, "detail": "版本锁包含未登记单元"})
    doc_framework_digest = digest({
        "packageVersion": doc.get("packageVersion"),
        "units": [{"unitId": u.get("unitId"), "version": u.get("version"), "artifactDigest": u.get("artifactDigest")}
                  for u in doc.get("units", [])],
    })
    if doc.get("frameworkDigest") != doc_framework_digest:
        errors.append({"code": "FRAMEWORK_DIGEST_MISMATCH", "detail": "锁内单元摘要与 frameworkDigest 不一致",
                       "expected": doc_framework_digest, "actual": doc.get("frameworkDigest"),
                       "source": "foundation-package.json"})
    if doc.get("frameworkDigest") != expected["frameworkDigest"]:
        errors.append({"code": "FRAMEWORK_DIGEST_MISMATCH",
                       "expected": expected["frameworkDigest"], "actual": doc.get("frameworkDigest"),
                       "source": "foundation-package.json"})
    return errors


def assemble(package_doc: dict, expected_digests: dict[str, str] | None = None,
             required_products: set[str] | None = None) -> list[dict]:
    """装配检查：报告缺失能力及其消费方/分发位置、重复产物与摘要冲突来源。"""
    errors: list[dict] = []
    units = package_doc.get("units", [])
    products: dict[str, str] = {}
    consumers: dict[str, tuple[str, str]] = {}
    for unit in units:
        for product in unit.get("produces", []):
            if product in products:
                errors.append({"code": "DUPLICATE_PRODUCT", "product": product,
                               "units": [products[product], unit["unitId"]]})
            products[product] = unit["unitId"]
        for dep in unit.get("consumes", []):
            consumers.setdefault(dep, (unit["unitId"], unit.get("entry", "")))
    for unit in units:
        for dep in unit.get("consumes", []):
            if dep not in products:
                consumer, source = consumers[dep]
                errors.append({"code": "CAPABILITY_MISSING", "product": dep,
                               "consumer": consumer, "source": source,
                               "detail": f"单元 {consumer} 依赖的产物 {dep} 未在装配清单中"})
    if required_products is not None:
        for product in sorted(required_products - set(products)):
            if any(e.get("code") == "CAPABILITY_MISSING" and e.get("product") == product for e in errors):
                continue
            consumer, source = consumers.get(product, ("distribution", "build/units/units.json"))
            errors.append({"code": "CAPABILITY_MISSING", "product": product,
                           "consumer": consumer, "source": source,
                           "detail": f"登记产物 {product} 未在装配清单中（分发单元 build/units/units.json#distribution）"})
    if expected_digests is not None:
        for unit in units:
            want = expected_digests.get(unit["unitId"])
            if want is not None and unit.get("artifactDigest") != want:
                errors.append({"code": "ARTIFACT_DIGEST_MISMATCH", "unit": unit["unitId"],
                               "expected": want, "actual": unit.get("artifactDigest"),
                               "source": unit.get("entry", "")})
    return errors


def declared_products(root: Path = ROOT) -> set[str]:
    """build/units 登记的全部应产物，作为装配完备性的基线。"""
    return {product for unit in load_units(root).values() for product in unit["produces"]}


def check_build_dependencies(unit_key: str, published_products: set[str]) -> list[dict]:
    """构建某单元前核对已发布依赖；缺失时明确失败并列出缺失产物。"""
    units = load_units()
    unit = units[unit_key]
    missing = [product for product in unit["consumes"] if product not in published_products]
    if not missing:
        return []
    return [{"code": "MISSING_PUBLISHED_DEPENDENCY", "unit": unit["unit_id"], "entry": unit["entry"],
             "missing": missing}]


def published_products(package_doc: dict) -> set[str]:
    return {product for unit in package_doc.get("units", []) for product in unit.get("produces", [])}


def migration_receipt(root: Path = ROOT) -> dict | None:
    """读取 H01 真实数据库迁移证据作为 F10 装配放行的迁移记录。"""
    folder = root / ".hh-evidence/H01"
    try:
        result = json.loads((folder / "result.json").read_text("utf-8-sig"))
        tests = json.loads((folder / "tests.json").read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None
    if result.get("task") != "H01" or result.get("mode") != "local-only":
        return None
    checks = result.get("checks") or {}
    ac01 = checks.get("AC01") or {}
    suites = tests.get("suites") or {}
    cases = (suites.get("AC01") or {}).get("cases") or {}
    if ac01.get("status") != "passed" or ac01.get("exit_code") != 0:
        return None
    required = {"ac01_empty_database_migrate_and_initialize_pools",
                "ac01_old_database_upgrade_matches_empty_database"}
    if not required <= {name for name, state in cases.items() if state == "passed"}:
        return None
    return {
        "task": "H01",
        "runId": result.get("run_id", ""),
        "revision": result.get("revision", ""),
        "suite": "AC01",
        "passedCases": sum(1 for state in cases.values() if state == "passed"),
        "database": "PostgreSQL 16.16 (local hh-test)",
    }


def acceptance_gate(root: Path, package_doc: dict | None = None,
                    expected_digests: dict[str, str] | None = None,
                    migration: dict | None = None) -> list[dict]:
    """F10 装配放行门禁：版本锁校验 + 能力装配 + 真实数据库迁移记录，缺一不可。"""
    errors = verify_package(root, package_doc)
    doc = package_doc if package_doc is not None else json.loads((root / PACKAGE_PATH).read_text("utf-8"))
    errors += assemble(doc, expected_digests, required_products=declared_products(root))
    if not migration:
        errors.append({"code": "MIGRATION_RECEIPT_MISSING",
                       "detail": "缺少真实数据库迁移记录（H01 AC01 空库迁移与升级用例），不得通过"})
    return errors


# ---------- 六单元构建入口真实执行 ----------

def _wrapper(root: Path) -> Path:
    return root / ("mvnw.cmd" if os.name == "nt" else "mvnw")


def _run(cmd: list[str], root: Path, timeout: int = BUILD_TIMEOUT) -> tuple[int, str]:
    run = ["cmd", "/c", *cmd] if os.name == "nt" else cmd
    proc = subprocess.run(run, cwd=str(root), capture_output=True, text=True,
                          encoding="utf8", errors="replace", timeout=timeout)
    tail = ((proc.stdout or "")[-600:] + (proc.stderr or "")[-300:]).strip()
    return proc.returncode, tail


def _dist_digest(folder: Path) -> tuple[str, int]:
    files = sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink())
    manifest = {p.relative_to(folder).as_posix(): sha256_file(p) for p in files}
    return digest(manifest), len(files)


def run_entry(root: Path, key: str) -> dict:
    """执行单元的真实构建入口并返回回执；release 尚未交付入口时按最小契约样例打包。"""
    version = unit_version(root, key)
    wrapper = str(_wrapper(root))
    tail = ""
    receipt: dict = {"key": key, "entry": load_units(root)[key]["entry"], "mode": UNIT_MODES[key]}
    if key == "contracts":
        command = [wrapper, "-B", "-q", "-f", "contracts/pom.xml", "package", "-DskipTests"]
        code, tail = _run(command, root)
        jar = root / f"contracts/target/hh-contracts-{version}.jar"
        receipt.update(command=" ".join(command), exitCode=code,
                       artifacts=[{"path": "contracts/target/hh-contracts-%s.jar" % version,
                                   "digest": sha256_file(jar), "size": jar.stat().st_size}] if jar.is_file() else [])
    elif key == "framework":
        command = [wrapper, "-B", "-q", "-DskipTests", "-Dmaven.test.skip=true", "install"]
        code, tail = _run(command, root)
        artifacts = []
        for rel, name in (("foundation/java/core/target/hh-core-%s.jar" % version, "hh-core"),
                          ("foundation/java/observability/target/hh-observability-starter-%s.jar" % version, "hh-observability-starter")):
            path = root / rel
            if path.is_file():
                artifacts.append({"path": rel, "digest": sha256_file(path), "size": path.stat().st_size, "product": name})
        receipt.update(command=" ".join(command), exitCode=code, artifacts=artifacts)
    elif key == "server":
        command = [wrapper, "-B", "-q", "-f", "platform/runtime/boot/pom.xml", "package", "-DskipTests"]
        code, tail = _run(command, root)
        jar = root / f"platform/runtime/boot/target/hh-server-{version}.jar"
        receipt.update(command=" ".join(command), exitCode=code,
                       artifacts=[{"path": "platform/runtime/boot/target/hh-server-%s.jar" % version,
                                   "digest": sha256_file(jar), "size": jar.stat().st_size}] if jar.is_file() else [])
    elif key == "governance":
        command = [sys.executable, "-B", "engineering/verify.py", "--help"]
        code, tail = _run(command, root, timeout=60)
        tool = root / "engineering/verify.py"
        receipt.update(command=" ".join(command[:3]), exitCode=code,
                       artifacts=[{"path": "engineering/verify.py", "digest": sha256_file(tool),
                                   "size": tool.stat().st_size, "product": "hh-checks"}])
    elif key == "ui":
        # pnpm build 会刷新已跟踪的生成文件 .umi-production/appData.json，构建后恢复原字节以保证输入摘要稳定
        mutable = root / "applications/sandbox-web/src/.umi-production/appData.json"
        saved = mutable.read_bytes() if mutable.is_file() else None
        command = ["pnpm", "-r", "build"]
        try:
            code, tail = _run(command, root, timeout=600)
        finally:
            if saved is not None and mutable.is_file() and mutable.read_bytes() != saved:
                mutable.write_bytes(saved)
        artifacts = []
        for rel in ("applications/sandbox-web/dist", "foundation/web/core/dist"):
            folder = root / rel
            if folder.is_dir():
                art_digest, count = _dist_digest(folder)
                artifacts.append({"path": rel, "digest": art_digest, "files": count})
        receipt.update(command=" ".join(command), exitCode=code, artifacts=artifacts)
    elif key == "release":
        unit = load_units(root)[key]
        sample = {"unitId": unit["unit_id"], "version": version,
                  "products": sorted(unit["produces"]), "consumes": sorted(unit["consumes"]),
                  "note": "release/pom.xml 尚未交付（V0.9 D01/D02 范围），以最小契约样例验证打包"}
        receipt.update(entryAvailable=False, exitCode=None, artifacts=[
            {"path": "build/distribution/sample/hh-release-lib-%s.sample.json" % version,
             "digest": digest(sample), "size": len(canonical_json(sample).encode("utf-8"))}],
            sample=sample)
    else:  # pragma: no cover - 防御未知单元
        raise ValueError(f"unknown unit {key}")
    receipt["tail"] = tail[-200:]
    return receipt


# ---------- 客户工作区（只通过只读 CLI） ----------

def yaml_python() -> str:
    """选择同时具备 PyYAML 与 jsonschema 的解释器运行 hh-cli 校验器。"""
    candidates = [os.environ.get("HH_F10_PYTHON"), sys.executable,
                  r"E:\Programs\Python\Python311\python.exe"]
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        probe = subprocess.run([candidate, "-c", "import yaml, jsonschema"], capture_output=True, timeout=30)
        if probe.returncode == 0:
            return candidate
    raise RuntimeError("YAML_PYTHON_UNAVAILABLE")


def run_cli(*args: str) -> tuple[int, dict]:
    command = [yaml_python(), "-B", str(CLI), *args]
    proc = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, encoding="utf8",
                          errors="replace", timeout=120, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("CLI 无 JSON 输出: " + (proc.stderr or "")[-300:])
    return proc.returncode, json.loads(lines[-1])


def workspace_digest(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha256_file(p)
            for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()}


def create_customer_workspace(dest: Path, app_id: str = "sample-app") -> dict:
    """在全新目录经 hh-cli 生成应用、组合清单与锁，并只读检查。"""
    dest.mkdir(parents=True, exist_ok=True)
    code_init, init = run_cli("init-app", "--root", str(dest), "--app-id", app_id, "--delivery", "ui")
    if code_init != 0 or not init.get("ok"):
        raise RuntimeError(f"init-app 失败: {init}")
    code_compose, compose = run_cli("compose", "--root", str(dest))
    if code_compose != 0 or not compose.get("ok"):
        raise RuntimeError(f"compose 失败: {compose}")
    code_check, checked = run_cli("check", "--root", str(dest))
    if code_check != 0 or not checked.get("ok"):
        raise RuntimeError(f"check 失败: {checked}")
    return {"init": init, "compose": compose, "check": checked,
            "lockDigest": compose.get("lockDigest", ""),
            "files": workspace_digest(dest)}


# ---------- 证据索引 ----------

EVIDENCE_TASKS = ("F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "F09")


def evidence_index(root: Path = ROOT) -> list[dict]:
    """汇总 F01–F09 本地证据摘要，作为 F10 交付物的一部分。"""
    index = []
    for task in EVIDENCE_TASKS:
        folder = root / ".hh-evidence" / task
        try:
            result = json.loads((folder / "result.json").read_text("utf-8-sig"))
            tests = json.loads((folder / "tests.json").read_text("utf-8-sig"))
        except (OSError, ValueError):
            index.append({"task": task, "present": False})
            continue
        checks = result.get("checks") or {}
        index.append({
            "task": task,
            "present": True,
            "revision": result.get("revision", ""),
            "runId": result.get("run_id", ""),
            "mode": result.get("mode", ""),
            "checks": {key: row.get("tests") for key, row in sorted(checks.items())},
            "suites": sorted((tests.get("suites") or {}).keys()),
        })
    return index


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    if "--write" in sys.argv[1:]:
        print(write_package(ROOT))
    else:
        print(canonical_json(build_package(ROOT)))
