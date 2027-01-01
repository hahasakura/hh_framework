#!/usr/bin/env python3
"""H12 独立验收自研认证与升级恢复。

真实 PostgreSQL + 真实 IAM 模块测试 + 独立协议契约/脱敏/性能复核。
不伪造任何证据：数据库不可用时直接失败，不以模拟代替。
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPORT_PATH = ROOT / ".hh-tmp" / "H12" / "acceptance-report.json"

PG_VERSION_WINDOWS = "16.4"
PG_VERSION_LINUX = "16.4.0"
PG_PORT = int(os.environ.get("HH_H12_PG_PORT", "55432"))
PG_DIR = ROOT / ".hh-tmp" / "h12-pg"


def _pg_artifact() -> tuple[str, str]:
    """返回当前平台的便携 PostgreSQL Maven 制品坐标（Windows/Linux x64）。"""
    if os.name == "nt":
        return ("embedded-postgres-binaries-windows-amd64", PG_VERSION_WINDOWS)
    machine = os.uname().machine.lower()
    if machine in ("x86_64", "amd64"):
        return ("embedded-postgres-binaries-linux-amd64", PG_VERSION_LINUX)
    raise RuntimeError(f"不支持的 Linux 架构: {machine}（可设置 HH_H12_MIGRATOR_JDBC_URL 指向已有 PostgreSQL）")

ENV_PREFIXES = ["H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08", "H09", "P03", "P04", "RM"]

# 真实模块与测试数量（模块测试数量下限，防止用例被删除或静默跳过）
MODULES = {
    "keys": {"pom": "platform/identity/keys/pom.xml", "tests": 12},
    "authorization-code": {"pom": "platform/identity/authorization-code/pom.xml", "tests": 10},
    "tokens": {"pom": "platform/identity/tokens/pom.xml", "tests": 13},
    "refresh": {"pom": "platform/identity/refresh/pom.xml", "tests": 9},
    "service-accounts": {"pom": "platform/identity/service-accounts/pom.xml", "tests": 4},
    "session": {"pom": "platform/identity/session/pom.xml", "tests": 6},
    "bootstrap": {"pom": "platform/identity/bootstrap/pom.xml", "tests": 4},
    "account-web": {"pom": "platform/identity/account-web/pom.xml", "tests": 3},
    "factors": {"pom": "platform/identity/factors/pom.xml", "tests": 7},
    "credentials": {"pom": "platform/identity/credentials/pom.xml", "tests": 13},
    "accounts": {"pom": "platform/identity/accounts/pom.xml", "tests": 12},
    "sso": {"pom": "platform/identity/sso/pom.xml", "tests": 12},
    "integration": {"pom": "platform/identity/integration/pom.xml", "tests": 23},
    "gateway": {"pom": "platform/gateway/pom.xml", "tests": 10},
}

# 集成模块依赖的本地模块（与 engineering/checks/_it_runner.py 保持一致）
INTEGRATION_DEPS = [
    "platform/identity/tokens",
    "platform/identity/refresh",
    "platform/identity/authorization-code",
    "platform/identity/directory",
    "platform/identity/catalog",
    "platform/identity/pools",
    "platform/gateway",
    "foundation/java/hh-auth-bff-starter",
]

REQUIRED_GROUPS = [
    "AC01", "AC02", "AC03", "AC04", "V3-E05", "V3-G04",
    "V3-E01", "V3-E02", "V3-E03", "V3-E04",
    "OI01", "OI02", "OI03", "OI04", "OI05", "OI06", "OI07", "OI08", "OI09",
]

# OI 协议矩阵（与契约正文对齐；独立核对方不引用实现代码路径）
OI_MATRIX = {
    "OI01": ("GET", "/.well-known/openid-configuration", "anonymous"),
    "OI02": ("GET", "/oauth2/jwks", "anonymous"),
    "OI03": ("GET", "/oauth2/authorize", "registered-client"),
    "OI04": ("POST", "/oauth2/token", "client-authenticated"),
    "OI05": ("GET", "/oauth2/userinfo", "bearer-access-token"),
    "OI06": ("POST", "/oauth2/token", "confidential-client"),
    "OI07": ("POST", "/oauth2/token", "service-client"),
    "OI08": ("POST", "/oauth2/revoke", "client-authenticated"),
    "OI09": ("POST", "/oauth2/end-session", "trusted-session+csrf"),
}


def log(message: str) -> None:
    """把进度写到 stderr，保证 stdout 最终只输出一份 JSON。"""
    print(f"[H12] {message}", file=sys.stderr, flush=True)


def mvn_cmd(*args: str) -> list[str]:
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    if os.name == "nt":
        return ["cmd", "/c", str(wrapper), *args]
    return [str(wrapper), *args]


def run_cmd(cmd: list[str], env: dict[str, str], timeout: int = 1200) -> dict:
    started = time.time()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                          encoding="utf8", errors="replace", timeout=timeout)
    elapsed = round(time.time() - started, 3)
    tail = ((proc.stdout or "") + (proc.stderr or ""))[-1800:]
    return {"rc": proc.returncode, "elapsed": elapsed, "tail": tail, "command": " ".join(cmd)}


# ---------------------------------------------------------------- PostgreSQL

def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.8):
            return True
    except OSError:
        return False


def _download_portable_pg() -> Path:
    """下载可移植 PostgreSQL 二进制（仅用于验收真实数据库，不进入仓库）。"""
    PG_DIR.mkdir(parents=True, exist_ok=True)
    pgsql = PG_DIR / "pgsql"
    pg_exe = pgsql / "bin" / ("postgres.exe" if os.name == "nt" else "postgres")
    if pg_exe.is_file():
        return pgsql
    artifact, version = _pg_artifact()
    url = (f"https://repo1.maven.org/maven2/io/zonky/test/postgres/{artifact}/{version}/"
           f"{artifact}-{version}.jar")
    jar = PG_DIR / "pg-binaries.jar"
    if not jar.is_file():
        log(f"下载 PostgreSQL 可移植二进制（{artifact} {version}，首次约 22MB）")
        with urllib.request.urlopen(url, timeout=180) as resp, jar.open("wb") as out:
            shutil.copyfileobj(resp, out)
    unpack_dir = PG_DIR / "unpacked"
    if unpack_dir.exists():
        shutil.rmtree(unpack_dir, ignore_errors=True)
    with zipfile.ZipFile(jar) as zf:
        zf.extractall(unpack_dir)
    txz = next(unpack_dir.glob("*.txz"), None)
    if txz is None:
        raise RuntimeError("PostgreSQL 二进制归档缺失")
    pgsql.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-xf", str(txz), "-C", str(pgsql)], check=True, timeout=180)
    if not pg_exe.is_file():
        raise RuntimeError(f"PostgreSQL 可执行文件缺失: {pg_exe}")
    if os.name != "nt":
        for exe_file in (pgsql / "bin").iterdir():
            if exe_file.is_file():
                exe_file.chmod(exe_file.stat().st_mode | 0o111)
    return pgsql


def ensure_postgres() -> dict:
    """准备真实 PostgreSQL：优先使用已配置 JDBC 环境；否则本地启动便携实例。"""
    existing_url = os.environ.get("HH_H12_MIGRATOR_JDBC_URL")
    if existing_url:
        return {
            "url": existing_url,
            "user": os.environ.get("HH_H12_MIGRATOR_USER") or "postgres",
            "password": os.environ.get("HH_H12_MIGRATOR_PASSWORD") or "postgres",
            "proc": None,
            "source": "env",
        }
    pgsql = _download_portable_pg()
    bindir = pgsql / "bin"
    exe = (lambda name: str(bindir / (name + ".exe"))) if os.name == "nt" else (lambda name: str(bindir / name))
    data = PG_DIR / "data"
    proc = None
    if not _port_open(PG_PORT):
        if not (data / "PG_VERSION").is_file():
            data.mkdir(parents=True, exist_ok=True)
            init = subprocess.run([exe("initdb"), "-D", str(data), "-U", "postgres", "-A", "trust",
                                   "-E", "UTF8", "--locale=C"], capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=180)
            if init.returncode != 0:
                raise RuntimeError(f"initdb 失败: {init.stderr[-500:]}")
        log_path = PG_DIR / "postgres.log"
        log_file = log_path.open("ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        proc = subprocess.Popen([exe("postgres"), "-D", str(data), "-p", str(PG_PORT), "-h", "127.0.0.1"],
                                stdout=log_file, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=flags)
        deadline = time.time() + 40
        while not _port_open(PG_PORT):
            if proc.poll() is not None:
                raise RuntimeError(f"PostgreSQL 启动失败: {log_path.read_text(errors='replace')[-800:]}")
            if time.time() > deadline:
                proc.terminate()
                raise RuntimeError("PostgreSQL 启动超时")
            time.sleep(0.4)
        log("本地可移植 PostgreSQL 已启动 127.0.0.1:%d" % PG_PORT)
    return {
        "url": f"jdbc:postgresql://127.0.0.1:{PG_PORT}/postgres",
        "user": "postgres",
        "password": "postgres",
        "proc": proc,
        "source": "local-portable",
    }


def build_test_env(pg: dict) -> dict[str, str]:
    env = dict(os.environ)
    for prefix in ENV_PREFIXES:
        env[f"HH_{prefix}_MIGRATOR_JDBC_URL"] = pg["url"]
        env[f"HH_{prefix}_MIGRATOR_USER"] = pg["user"]
        env[f"HH_{prefix}_MIGRATOR_PASSWORD"] = pg["password"]
        env[f"HH_{prefix}_RUNTIME_JDBC_URL"] = pg["url"]
        env[f"HH_{prefix}_RUNTIME_USER"] = pg["user"]
        env[f"HH_{prefix}_RUNTIME_PASSWORD"] = pg["password"]
        env[f"HH_{prefix}_ROOT"] = str(ROOT)
    return env


# ---------------------------------------------------------------- Maven tests

def install_dependencies(env: dict[str, str]) -> list[dict]:
    """安装父 POM 与集成模块依赖（真实构建，不跳过测试模块以外的任何校验）。"""
    logs = []
    steps = [("parent", ("-B", "-q", "-N", "install"))]
    for module in INTEGRATION_DEPS:
        steps.append((module, ("-B", "-q", "-f", f"{module}/pom.xml", "-DskipTests", "install")))
    for name, args in steps:
        result = run_cmd(mvn_cmd(*args), env, timeout=600)
        logs.append({"step": name, "rc": result["rc"], "elapsed": result["elapsed"],
                     "tail": "" if result["rc"] == 0 else result["tail"]})
        if result["rc"] != 0:
            raise RuntimeError(f"安装依赖失败 {name}: {result['tail'][-600:]}")
    return logs


def parse_surefire(module_dir: Path, started: float) -> dict:
    report_dir = module_dir / "target" / "surefire-reports"
    cases: dict[str, dict] = {}
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    fresh = False
    if report_dir.is_dir():
        for xml in sorted(report_dir.glob("TEST-*.xml")):
            if xml.stat().st_mtime + 2.0 < started:
                continue
            fresh = True
            root = ET.parse(xml).getroot()
            for key in totals:
                totals[key] += int(root.attrib.get(key, "0"))
            for case in root.findall("testcase"):
                name = case.attrib.get("name", "").split("(")[0]
                failed = case.find("failure") is not None or case.find("error") is not None or case.find("skipped") is not None
                cases[name] = {
                    "passed": not failed,
                    "classname": case.attrib.get("classname", ""),
                    "time": round(float(case.attrib.get("time", "0") or 0), 3),
                }
    return {"cases": cases, "totals": totals, "fresh": fresh}


def run_module(module_id: str, env: dict[str, str]) -> dict:
    meta = MODULES[module_id]
    module_dir = (ROOT / meta["pom"]).parent
    report_dir = module_dir / "target" / "surefire-reports"
    if report_dir.exists():
        shutil.rmtree(report_dir, ignore_errors=True)
    started = time.time()
    result = run_cmd(mvn_cmd("-B", "-q", "-f", meta["pom"], "verify"), env, timeout=1200)
    parsed = parse_surefire(module_dir, started)
    totals = parsed["totals"]
    errors = []
    if result["rc"] != 0:
        errors.append(f"{module_id}: mvn exit={result['rc']}: {result['tail'][-500:]}")
    if not parsed["fresh"] or totals["tests"] == 0:
        errors.append(f"{module_id}: 缺少本次真实测试报告")
    if totals["failures"] or totals["errors"] or totals["skipped"]:
        errors.append(f"{module_id}: failures={totals['failures']} errors={totals['errors']} skipped={totals['skipped']}")
    if totals["tests"] < meta["tests"]:
        errors.append(f"{module_id}: 测试数 {totals['tests']} 低于期望 {meta['tests']}")
    log(f"模块 {module_id}: rc={result['rc']} cases={totals['tests']} elapsed={result['elapsed']}s")
    return {
        "module": module_id, "rc": result["rc"], "elapsed": result["elapsed"],
        "totals": totals, "fresh": parsed["fresh"], "cases": parsed["cases"], "errors": errors,
    }


# ---------------------------------------------------------------- 独立契约复核

def load_identity_contract() -> dict:
    return json.loads((ROOT / "platform/identity/contracts/identity.openapi.json").read_text(encoding="utf8"))


def independent_contract_checks() -> dict:
    """独立读取公开契约正文，核对 OI 协议矩阵、内部路由、登录模式与审计事件。"""
    doc = load_identity_contract()
    docs_openapi = json.loads((ROOT / "docs/03-系统架构/openapi.json").read_text(encoding="utf8"))
    matrix = doc.get("x-hh-protocol-matrix") or {}
    paths = doc.get("paths") or {}
    contract_java = (ROOT / "platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java").read_text(encoding="utf8")
    java_tuples = {}
    for match in re.finditer(
            r'out\.put\("(OI0\d)", new ProtocolEndpoint\("OI0\d", "(GET|POST)", "([^"]+)", "([^"]+)"',
            contract_java):
        java_tuples[match.group(1)] = (match.group(2), match.group(3), match.group(4))

    oi_ok = {}
    for oi, expected in OI_MATRIX.items():
        entry = matrix.get(oi) or {}
        path_doc = paths.get(expected[1]) or {}
        ok = (
            entry.get("method") == expected[0]
            and entry.get("path") == expected[1]
            and entry.get("access") == expected[2]
            and expected[0].lower() in path_doc
            and java_tuples.get(oi) == expected
        )
        oi_ok[oi] = ok

    internal_hits = []
    for source_name, source in (("identity.openapi.json", doc), ("docs/03-系统架构/openapi.json", docs_openapi)):
        for path in (source.get("paths") or {}):
            lowered = path.lower()
            if "internal" in lowered or "/_" in lowered or lowered.startswith("/internal"):
                internal_hits.append(f"{source_name}:{path}")

    login_modes = doc.get("x-hh-login-modes") or {}
    login_modes_ok = (
        set(login_modes) == {"DEFAULT", "THEME", "CUSTOM"}
        and all(mode.get("credential_owner") == "IAM"
                and mode.get("trusted_form") is True
                and mode.get("executable_script_allowed") is False
                for mode in login_modes.values())
    )
    client_kinds_ok = doc.get("x-hh-client-kinds") == ["BFF", "PUBLIC", "SERVICE"]

    audit_types = set(doc.get("x-hh-auth-audit-event-types") or [])
    audit_ok = {"LOGIN_FAILED", "TOKEN_REFRESH_REUSED", "LOGOUT_LOCAL", "LOGOUT_EXTENDED", "TOKEN_EXCHANGED",
                "TOKEN_REFRESHED"} <= audit_types

    # 独立脱敏静态扫描：身份模块真实主源码不得直接向控制台打印（避免秘密外泄）
    console_hits = []
    for java in (ROOT / "platform/identity").glob("*/src/main/**/*.java"):
        text = java.read_text(encoding="utf8", errors="replace")
        for marker in ("System.out.", "System.err.", "printStackTrace"):
            if marker in text:
                console_hits.append(f"{java.relative_to(ROOT)}:{marker}")

    # 无外置认证产品依赖：bootstrap 与身份模块 POM 不得引入外部 IdP/认证服务器
    external_idp = []
    for pom in list((ROOT / "platform/identity").glob("*/pom.xml")) + [ROOT / "platform/identity/pom.xml"]:
        if not pom.is_file():
            continue
        text = pom.read_text(encoding="utf8", errors="replace").lower()
        for keyword in ("keycloak", "shibboleth", "auth0", "okta", "oauth2-server", "spring-security-oauth"):
            if keyword in text:
                external_idp.append(f"{pom.relative_to(ROOT)}:{keyword}")

    # 公开契约无内部路由，同时网关源码必须显式拒绝内部路径与伪造来源头
    guard_src = (ROOT / "platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java").read_text(encoding="utf8")
    guard_ok = ("INTERNAL_PATH_FORBIDDEN" in guard_src and "FORGED_INTERNAL_IDENTITY" in guard_src
                and "/internal" in guard_src)

    pom_text = (ROOT / "pom.xml").read_text(encoding="utf8")
    version_match = re.search(r"<version>([^<]+)</version>", pom_text)
    project_version = version_match.group(1) if version_match else ""
    return {
        "oi": oi_ok,
        "no_internal_route": not internal_hits,
        "internal_hits": internal_hits,
        "login_modes_ok": login_modes_ok,
        "login_modes": sorted(login_modes),
        "client_kinds_ok": client_kinds_ok,
        "audit_events_ok": audit_ok,
        "console_hits": console_hits,
        "external_idp": external_idp,
        "gateway_guard_ok": guard_ok,
        "project_version": project_version,
    }


# ---------------------------------------------------------------- 性能分位数

STAGE_BUDGETS_MS = {
    "login": 2000.0,
    "code_exchange": 500.0,
    "refresh": 500.0,
    "authorize": 100.0,
    "session_query": 200.0,
}


def percentile(samples: list[float], pct: float) -> float:
    """最近秩分位数（样本为毫秒）。"""
    ordered = sorted(samples)
    if not ordered:
        return float("nan")
    rank = max(1, int(round(pct / 100.0 * len(ordered) + 0.4999)))
    return ordered[min(rank, len(ordered)) - 1]


def run_latency_probe(env: dict[str, str], pg: dict) -> dict:
    """调用真实模块执行分段性能探针（Java），返回每阶段样本与分位数。"""
    probe_report = ROOT / ".hh-tmp" / "H12" / "latency-probe.json"
    probe_report.parent.mkdir(parents=True, exist_ok=True)
    if probe_report.exists():
        probe_report.unlink()
    env = dict(env)
    env["HH_H12_LATENCY_REPORT"] = str(probe_report)
    env["HH_H12_MIGRATOR_JDBC_URL"] = pg["url"]
    env["HH_H12_MIGRATOR_USER"] = pg["user"]
    env["HH_H12_MIGRATOR_PASSWORD"] = pg["password"]
    env["HH_H12_ROOT"] = str(ROOT)
    driver = HERE / "latency_probe.py"
    result = run_cmd([sys.executable, "-B", str(driver)], env, timeout=600)
    if result["rc"] != 0 or not probe_report.is_file():
        raise RuntimeError(f"延迟探针失败 rc={result['rc']}: {result['tail'][-800:]}")
    return json.loads(probe_report.read_text(encoding="utf8"))


def build_latency_cases(probe: dict | None) -> dict:
    if not probe or not probe.get("stages"):
        return {"stage_latency_probe_unavailable": {"status": "failed", "detail": "缺少真实模块延迟探针结果"}}
    cases = {}
    for stage, budget in STAGE_BUDGETS_MS.items():
        data = probe["stages"].get(stage)
        if not data or not data.get("samples_ms"):
            cases[f"{stage}_p95_within_budget"] = {"status": "failed", "detail": "缺阶段样本"}
            continue
        samples = [float(x) for x in data["samples_ms"]]
        p50 = percentile(samples, 50)
        p95 = percentile(samples, 95)
        p99 = percentile(samples, 99)
        threshold = float(data.get("budget_ms", budget))
        ok = p95 <= threshold
        cases[f"{stage}_p95_within_budget"] = {
            "status": "passed" if ok else "failed",
            "detail": {"samples": len(samples), "p50_ms": round(p50, 2), "p95_ms": round(p95, 2),
                       "p99_ms": round(p99, 2), "budget_ms": threshold, "warmup": data.get("warmup", 0)},
        }
    return cases


# ---------------------------------------------------------------- 分组映射

def build_groups(module_results: dict, independent: dict, latency_cases: dict) -> tuple[dict, list[str]]:
    groups: dict[str, dict] = {key: {} for key in REQUIRED_GROUPS}
    errors: list[str] = []

    def passed(mod: str, method: str) -> bool:
        module = module_results.get(mod)
        if not module:
            return False
        case = module["cases"].get(method)
        return bool(case and case["passed"] and module["rc"] == 0 and module["fresh"])

    def add(group: str, alias: str, mod: str, method: str) -> None:
        ok = passed(mod, method)
        groups[group][alias] = {
            "status": "passed" if ok else "failed",
            "detail": {"module": mod, "method": method,
                       "elapsed_s": module_results.get(mod, {}).get("cases", {}).get(method, {}).get("time")},
        }
        if not ok:
            errors.append(f"{group}.{alias}: {mod}#{method} 未通过")

    def add_condition(group: str, alias: str, ok: bool, detail=None) -> None:
        groups[group][alias] = {"status": "passed" if ok else "failed", "detail": detail}
        if not ok:
            errors.append(f"{group}.{alias}: {detail}")

    # ---- AC01 · V3-E05 空环境首位账号、MFA、激活、关闭引导、恢复不重授
    for alias, mod, method in [
        ("bootstrap_single_activation_no_second_admin", "bootstrap",
         "ac04V3D05ConcurrentActivationOnceExpiredReplayUpgradeNoSecondAdminBootstrapClosedNoReusableCredential"),
        ("bootstrap_mfa_challenge_replay_expiry_and_step_up", "bootstrap",
         "ac01MfaExpiredReplayStepUpShiftEndAndInternalServiceOps"),
        ("first_admin_restricted_once_per_pool", "accounts", "ac01FirstAdminRestrictedOncePerPool"),
        ("local_principal_created_without_directory", "accounts", "ac01DirectoryUnavailableStillCreatesLocalPrincipal"),
        ("credential_initial_grant_binds_single_use", "credentials", "ac01InitialGrantBindsPoolPrincipalPurposeAndSingleUse"),
        ("credential_initial_grant_expired_cross_purpose", "credentials", "ac01ExpiredAndCrossPurposeInitialGrantRejected"),
        ("factors_bootstrap_enroll_verify_without_bypass", "factors", "ac01BootstrapEnrollVerifyBindFactorsWithoutSelfBypass"),
        ("factors_challenge_binding_and_replay", "factors", "ac01ReplayAndConcurrentConfirmationOnlyOneSucceeds"),
        ("interrupted_recovery_no_duplicate_grant", "integration", "it12UnknownResultReconciliationNoDuplicateIssuance"),
        ("restart_recovery_shared_state", "integration", "it15RestartRecoveryWithSharedPostgresState"),
    ]:
        add("AC01", alias, mod, method)
    add_condition("AC01", "no_external_idp_dependency", not independent["external_idp"], independent["external_idp"])
    for group in ("V3-E05",):
        add(group, "activation_single_admin_bootstrap_closed", "bootstrap",
            "ac04V3D05ConcurrentActivationOnceExpiredReplayUpgradeNoSecondAdminBootstrapClosedNoReusableCredential")
        add(group, "mfa_activation_flow_real_module", "bootstrap",
            "ac01MfaExpiredReplayStepUpShiftEndAndInternalServiceOps")
        add(group, "first_admin_once_per_pool", "accounts", "ac01FirstAdminRestrictedOncePerPool")
        add(group, "initial_credential_single_use", "credentials", "ac01InitialGrantBindsPoolPrincipalPurposeAndSingleUse")
        add(group, "bootstrap_factor_enroll", "factors", "ac01BootstrapEnrollVerifyBindFactorsWithoutSelfBypass")
        add(group, "interrupted_recovery_no_duplicate_authorization", "integration",
            "it12UnknownResultReconciliationNoDuplicateIssuance")
        add(group, "restart_recovery_no_regrant", "integration", "it15RestartRecoveryWithSharedPostgresState")
        add_condition(group, "no_external_idp_dependency", not independent["external_idp"], independent["external_idp"])

    # ---- AC02 独立客户端与两 BFF：双池发现、签发、续期、注销、错误返回及脱敏
    for alias, mod, method in [
        ("discovery_only_delivered_capabilities", "keys", "ac03DiscoveryOnlyAdvertisesDeliveredCapabilities"),
        ("authorization_code_bound_exchanged_once", "authorization-code", "ac01AuthorizationCodeBindsAndExchangesOnce"),
        ("concurrent_exchange_only_one_succeeds", "authorization-code", "ac01ConcurrentExchangeOnlyOneSucceeds"),
        ("pkce_s256_required", "authorization-code", "ac01PkceS256RequiredPlainAndMissingRejected"),
        ("independent_client_exchange_verify_tenant_isolation", "tokens",
         "v3e03IndependentClientDiscoveryExchangeVerifyAndTenantIsolation"),
        ("independent_verifier_rejects_tampered_wrong_key", "tokens",
         "ac01IndependentVerifierRejectsTamperedSignatureWrongKeyAndSubstitutes"),
        ("token_expiry_audience_nonce_subject", "tokens", "ac01ExpiryAudienceNonceAndSubjectConsistency"),
        ("refresh_two_replicas_single_new_generation", "refresh",
         "ac01TwoReplicasConcurrentRotationOnlyOneNewGeneration"),
        ("refresh_reuse_revokes_whole_family", "refresh", "ac02ConfirmedReuseRevokesWholeFamilyOthersUnaffected"),
        ("bff_login_renewal_logout_full_chain", "integration", "it06BffLoginRenewalLogoutFullChain"),
        ("two_replicas_renewal_real_issuer_gateway", "integration",
         "it11TwoReplicasConcurrentRenewalWithRealIssuerAndGateway"),
        ("bff_session_vault_restart_unknown_result", "integration",
         "it22BffSessionAndVaultPersistAcrossRestartAndUnknownResultReconcilesSafely"),
        ("logout_local_sso_all_devices_scope", "session", "ac01LocalSsoAndAllDevicesRespectScopeAndPoolBoundary"),
        ("token_errors_no_partial_credentials", "tokens", "ac02InvalidClientAndCodeRejectionsReturnNoPartialCredentials"),
        ("token_errors_and_logs_redacted", "tokens", "ac02OldCodeCannotReplayAndErrorsAndLogsRedacted"),
        ("authcode_events_redacted_stage_trace", "authorization-code", "ac02EventsRedactedStageTrace"),
        ("authcode_redirect_error_only_error_state_iss", "authorization-code",
         "ac02RedirectErrorsCarryOnlyErrorStateIss"),
    ]:
        add("AC02", alias, mod, method)
    add_condition("AC02", "independent_login_modes_defined", independent["login_modes_ok"],
                  sorted(independent.get("login_modes", [])))
    add_condition("AC02", "independent_client_kinds_defined", independent["client_kinds_ok"], None)
    add_condition("AC02", "independent_source_console_redaction_scan", not independent["console_hits"],
                  independent["console_hits"][:5])

    # ---- AC03 滚动升级、旧会话兼容、密钥恢复、端口不可用、拒绝审计、性能分位数
    for alias, mod, method in [
        ("upgrade_empty_db_and_legacy_rows", "accounts", "ac03EmptyDatabaseMigrateAndUpgradeKeepsLegacyRows"),
        ("upgrade_transparent_hash_keeps_version", "credentials", "ac03TransparentHashUpgradeKeepsVersion"),
        ("old_token_compatibility_fail_closed_new_accepted", "integration",
         "it16IssuedTokenCompatibilityFailsClosedForLegacyAndAcceptsNew"),
        ("restart_recovery_state_persisted", "integration", "it15RestartRecoveryWithSharedPostgresState"),
        ("sso_restart_does_not_resurrect_revoked", "sso", "ac02RestartDoesNotResurrectAndRevokedStaysDenied"),
        ("key_recovery_validates_reference_and_public_key", "keys",
         "ac02RecoveryValidatesReferenceVersionAndPublicKey"),
        ("missing_or_expired_key_stops_signing", "keys", "ac02MissingOrExpiredKeyStopsSigningUntilRecovered"),
        ("emergency_revoke_stops_signing_then_recover", "keys", "ac01EmergencyRevokeStopsSigningAndRecoveryWithNewKey"),
        ("module_port_unavailable_fail_closed", "gateway", "ac05AuthorityAndStateStoreUnavailableFailClosed"),
        ("signing_failure_no_partial_credentials", "tokens", "ac02SigningFailureReturnsNoPartialCredentials"),
        ("refresh_storage_failure_rollback_retry", "refresh", "ac03StorageInterruptionRollsBackAndRetryIssuesOnce"),
        ("deny_audit_and_unregistered_callback_rejected", "session",
         "ac03RejectsUnregisteredCallbacksInvalidNotificationsAndLateNotificationsKeepNewLogin"),
        ("deny_audit_recent_verification_required", "account-web",
         "ac02PasswordAndFactorChangesRequireRecentVerificationInvalidateSessionsAndAudit"),
    ]:
        add("AC03", alias, mod, method)
    for name, value in latency_cases.items():
        groups["AC03"][name] = value
        if value["status"] != "passed":
            errors.append(f"AC03.{name}: {value['detail']}")
    if independent.get("project_version"):
        add_condition("AC03", "version_recorded", True, {"version": independent["project_version"]})
    else:
        add_condition("AC03", "version_recorded", False, "缺少版本")

    # ---- AC04 · V3-G04 用户/机器/匿名身份、受众范围、撤销、公开契约无内部路由
    for alias, mod, method in [
        ("gateway_token_validation_matrix_and_rejections", "gateway",
         "ac02TokenValidationMatrixJwksRotationAndRejections"),
        ("forged_tenant_cross_client_internal_path_rejected", "gateway",
         "ac03ForgedTenantHeaderCrossClientInternalPathAndDisabledMemberRejected"),
        ("path_ambiguity_internal_and_identity_mix_rejected", "gateway",
         "ac05PathAmbiguityInternalPathsForgedSourceHeaderAndIdentityMixRejected"),
        ("machine_registered_action_audience_scope", "service-accounts",
         "ac03RegisteredActionAllowedAndAudienceScopeDisableUserCredentialRejected"),
        ("machine_confidential_only_and_scope_minimal", "service-accounts",
         "ac01OnlyConfidentialMachineClientGetsRegisteredScopeServiceToken"),
        ("machine_rotate_disable_cross_replica", "service-accounts",
         "ac02RotationAndDisableTakeEffectAcrossReplicasAndRejectOldCredentialsAndWrongAudience"),
        ("user_scope_claims_not_returned", "tokens", "ac03UnregisteredScopeClaimsNotReturned"),
        ("disabled_subject_or_dead_session_denied", "tokens",
         "ac03DisabledSubjectOrDeadSessionCannotObtainNewTokens"),
        ("revocation_port_idempotent", "tokens", "oi05RevocationPortInvalidatesTokensAndIsIdempotent"),
        ("session_scope_and_pool_boundary", "session", "ac01LocalSsoAndAllDevicesRespectScopeAndPoolBoundary"),
    ]:
        add("AC04", alias, mod, method)
    add_condition("AC04", "public_contracts_have_no_internal_route", independent["no_internal_route"],
                  independent.get("internal_hits", [])[:5])
    add_condition("AC04", "gateway_source_rejects_internal_identity_and_path", independent["gateway_guard_ok"], None)
    add_condition("AC04", "auth_audit_event_types_defined", independent["audit_events_ok"], None)
    for group in ("V3-G04",):
        for alias in list(groups["AC04"].keys()):
            groups[group][alias] = dict(groups["AC04"][alias])

    # ---- V3-E01..E04 复核
    for alias, mod, method in [
        ("credential_initial_grant_single_use", "credentials", "ac01InitialGrantBindsPoolPrincipalPurposeAndSingleUse"),
        ("credential_expired_cross_purpose_rejected", "credentials", "ac01ExpiredAndCrossPurposeInitialGrantRejected"),
        ("password_change_updates_version_invalidates_old", "credentials", "ac01PasswordChangeUpdatesVersionAndInvalidatesOldPassword"),
        ("password_lock_across_replicas", "credentials", "ac02CrossReplicaFailuresAccumulateAndLock"),
        ("restricted_flow_before_initial_and_after_reset", "credentials", "ac03BeforeInitialAndAfterResetOnlyRestrictedFlow"),
        ("forced_change_restricts_business_access", "credentials", "ac03ForcedChangeRestrictsBusinessAccessUntilSelfChange"),
        ("audit_outbox_storage_no_credentials", "credentials", "ac03AuditOutboxAndStorageContainNoCredentials"),
    ]:
        add("V3-E01", alias, mod, method)
    for alias, mod, method in [
        ("two_replicas_rotation_verify_consistent", "keys", "ac01TwoReplicasRotationVerifyConsistent"),
        ("emergency_revoke_then_recover_new_key", "keys", "ac01EmergencyRevokeStopsSigningAndRecoveryWithNewKey"),
        ("recovery_validates_reference_version_public_key", "keys", "ac02RecoveryValidatesReferenceVersionAndPublicKey"),
        ("discovery_delivered_capabilities_only", "keys", "ac03DiscoveryOnlyAdvertisesDeliveredCapabilities"),
        ("jwks_public_fields_only", "keys", "ac03JwksContainsOnlyPublicFieldsNoPrivateMaterial"),
        ("jwks_cache_window_and_revocation_invalidation", "keys", "ac03JwksCacheWindowAndImmediateRevocationInvalidation"),
    ]:
        add("V3-E02", alias, mod, method)
    for alias, mod, method in [
        ("independent_client_discovery_exchange_verify", "tokens",
         "v3e03IndependentClientDiscoveryExchangeVerifyAndTenantIsolation"),
        ("independent_verifier_rejects_tampered_signature", "tokens",
         "ac01IndependentVerifierRejectsTamperedSignatureWrongKeyAndSubstitutes"),
        ("expiry_audience_nonce_subject_consistency", "tokens", "ac01ExpiryAudienceNonceAndSubjectConsistency"),
        ("userinfo_scope_claims_and_errors", "tokens", "oi05UserInfoScopeClaimsAndErrorStatuses"),
    ]:
        add("V3-E03", alias, mod, method)
    for alias, mod, method in [
        ("personal_security_center_matrix_and_audits", "account-web",
         "v3e04PersonalSecurityCenterMatrixDeniesUnauthorizedAndLinksAudits"),
        ("own_devices_only_and_forged_subject_denied", "account-web",
         "ac01NormalUserOnlyReadsOwnDevicesAndRecordsForgedSubjectAndCrossPoolDenied"),
        ("password_factor_change_requires_recent_verification", "account-web",
         "ac02PasswordAndFactorChangesRequireRecentVerificationInvalidateSessionsAndAudit"),
    ]:
        add("V3-E04", alias, mod, method)

    # ---- OI01..OI09 协议一致性（真实模块测试 + 独立契约矩阵）
    oi_tests = {
        "OI01": [("discovery_delivered_capabilities", "keys", "ac03DiscoveryOnlyAdvertisesDeliveredCapabilities")],
        "OI02": [
            ("jwks_public_fields_only", "keys", "ac03JwksContainsOnlyPublicFieldsNoPrivateMaterial"),
            ("unknown_kid_no_other_pool_fallback", "keys", "ac03UnknownKidNoFallbackToOtherPool"),
            ("jwks_cache_window_revocation_invalidation", "keys", "ac03JwksCacheWindowAndImmediateRevocationInvalidation"),
        ],
        "OI03": [
            ("authorize_success_response_and_default_form", "authorization-code", "oi03AuthorizeSuccessResponseAndDefaultForm"),
            ("authorize_error_stages_and_pool_binding", "authorization-code", "oi03ErrorStagesAndPoolBindingRecorded"),
            ("invalid_redirect_local_reject_no_redirect", "authorization-code", "ac02InvalidRedirectLocalRejectNoRedirect"),
            ("redirect_errors_only_error_state_iss", "authorization-code", "ac02RedirectErrorsCarryOnlyErrorStateIss"),
        ],
        "OI04": [
            ("token_endpoint_both_client_auth_methods", "tokens",
             "oi04TokenEndpointIssuesTokensAndSupportsBothClientAuthMethods"),
            ("grant_and_parameter_error_matrix", "tokens", "oi04GrantAndParameterErrorMatrix"),
            ("no_partial_credentials_on_rejection", "tokens",
             "ac02InvalidClientAndCodeRejectionsReturnNoPartialCredentials"),
        ],
        "OI05": [
            ("userinfo_scope_claims_and_error_statuses", "tokens", "oi05UserInfoScopeClaimsAndErrorStatuses"),
            ("expiry_audience_nonce_subject_consistency", "tokens", "ac01ExpiryAudienceNonceAndSubjectConsistency"),
        ],
        "OI06": [
            ("token_endpoint_refresh_matrix_redaction", "refresh",
             "oi06TokenEndpointClientBindingErrorMatrixConcurrencyAndRedaction"),
            ("two_replicas_single_new_generation", "refresh", "ac01TwoReplicasConcurrentRotationOnlyOneNewGeneration"),
            ("reuse_revokes_whole_family", "refresh", "ac02ConfirmedReuseRevokesWholeFamilyOthersUnaffected"),
            ("unknown_response_reconciles_without_duplicate", "refresh",
             "ac03UnknownResponseReconcilesWithoutDuplicateIssuance"),
        ],
        "OI07": [
            ("client_credentials_minimal_scope_audit", "service-accounts",
             "oi07TokenEndpointClientCredentialsMinimalScopeAndSanitizedAudit"),
            ("only_confidential_machine_client", "service-accounts",
             "ac01OnlyConfidentialMachineClientGetsRegisteredScopeServiceToken"),
            ("rotate_disable_cross_replica", "service-accounts",
             "ac02RotationAndDisableTakeEffectAcrossReplicasAndRejectOldCredentialsAndWrongAudience"),
        ],
        "OI08": [
            ("oauth_revoke_idempotent_no_liveness_leak", "session",
             "oi08OAuthRevokeIsIdempotentRejectsBadClientAndDoesNotLeakLiveness"),
        ],
        "OI09": [
            ("end_session_confirmation_csrf_callback_dedupe", "session",
             "oi09EndSessionEnforcesConfirmationCsrfRegisteredCallbackAndDedupesNotifications"),
            ("unregistered_callback_rejected", "session",
             "ac03RejectsUnregisteredCallbacksInvalidNotificationsAndLateNotificationsKeepNewLogin"),
        ],
    }
    for oi in ("OI01", "OI02", "OI03", "OI04", "OI05", "OI06", "OI07", "OI08", "OI09"):
        for alias, mod, method in oi_tests[oi]:
            add(oi, alias, mod, method)
        add_condition(oi, "public_contract_matrix_and_java_contract_match", independent["oi"].get(oi) is True,
                      {"oi": oi, "expected": OI_MATRIX[oi]})

    return groups, errors


def main() -> int:
    started = time.time()
    errors: list[str] = []
    pg = None
    module_results: dict = {}
    install_logs: list[dict] = []
    independent = independent_contract_checks()
    latency_cases: dict = {}
    try:
        pg = ensure_postgres()
        env = build_test_env(pg)
        log(f"PostgreSQL 就绪（{pg['source']}）")
        install_logs = install_dependencies(env)
        workers = int(os.environ.get("HH_H12_WORKERS", "3"))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(run_module, mid, env): mid for mid in MODULES}
            for future in concurrent.futures.as_completed(futures):
                mid = futures[future]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{mid}: {type(exc).__name__}: {exc}")
                    continue
                module_results[mid] = result
                errors.extend(result["errors"])
        try:
            probe = run_latency_probe(env, pg)
            latency_cases = build_latency_cases(probe)
        except Exception as exc:  # noqa: BLE001
            latency_cases = {"stage_latency_probe_unavailable": {"status": "failed",
                                                                 "detail": f"{type(exc).__name__}: {exc}"}}
            log(f"延迟探针失败: {exc}")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"acceptance setup failed: {type(exc).__name__}: {exc}")
        log(f"setup failed: {exc}")
    finally:
        # 仅停止本进程启动的可移植 PostgreSQL
        if pg and pg.get("proc") is not None:
            try:
                pg["proc"].terminate()
                pg["proc"].wait(timeout=10)
            except Exception:  # noqa: BLE001
                pass

    groups, group_errors = build_groups(module_results, independent, latency_cases)
    errors.extend(group_errors)
    total_cases = sum(len(v) for v in groups.values())
    total_passed = sum(1 for g in groups.values() for c in g.values() if c["status"] == "passed")
    ok = not errors and total_cases > 0 and total_cases == total_passed
    report = {
        "task": "H12",
        "ok": ok,
        "groups": groups,
        "total_passed": total_passed,
        "total_cases": total_cases,
        "errors": errors,
        "summary": f"H12 {total_passed}/{total_cases}",
        "evidence": {
            "postgres": {"source": pg["source"] if pg else None, "url": pg["url"] if pg else None},
            "modules": {mid: {"rc": r["rc"], "elapsed": r["elapsed"], "cases": r["totals"]["tests"]}
                        for mid, r in sorted(module_results.items())},
            "install": install_logs,
            "independent": {k: v for k, v in independent.items() if k != "oi"},
            "latency_cases": latency_cases,
            "seconds": round(time.time() - started, 3),
        },
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
