#!/usr/bin/env python3
"""F12 验证包、数据和事务边界本地复核入口。

分三层取证：
1. 静态边界扫描（真实仓库 + 夹具）：模块依赖/环、公开端口、内部包、启动入口、领域层依赖、表归属与跨域 SQL/外键；
2. 真实编译运行夹具（javac/java）：公开端口正例可调用、私有实体跨模块导入编译失败；
3. Java 套件（ArchUnit 包规则 + 真实 PostgreSQL 双角色双 schema 隔离）与 EC331 真实 Budgets 故障注入。
数据库引导口令只在内存中用于创建一次性测试角色，不写日志、不写证据。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import boundary_test as bt  # noqa: E402

REQUIRED = ("AC01", "AC02", "AC03", "V3-B01", "EC331")
ENV_KEYS = ["HH_F12_ADMIN_JDBC_URL", "HH_F12_ADMIN_USER", "HH_F12_ADMIN_PASSWORD"]
WORKSPACES = ("good", "bad-cycle", "bad-private", "bad-internal", "bad-leak", "bad-adapter",
              "bad-second-entry", "bad-domain", "bad-domain-dialect", "bad-write", "bad-migrations")
EXPECTED_STDOUT = "OK beta(alpha:entity:order-1)"

# Java 用例方法名 -> (证据分组, 用例名)，一个方法可同时支撑多个验收项
JAVA_CASES = {
    "ac01PublicPortLayeredArchitectureSatisfied": [("AC01", "layered_architecture_public_port_satisfied")],
    "ac01CyclicModuleDependencyDetected": [("AC01", "archunit_cyclic_dependency_detected")],
    "ac01SecondStartupEntryDetected": [("AC01", "archunit_second_entry_detected"),
                                       ("AC03", "archunit_second_entry_blocked")],
    "ac03InternalPackageAccessDetected": [("AC03", "archunit_internal_package_access_detected")],
    "ac03CrossModuleEntityImportDetected": [("AC03", "archunit_cross_module_entity_detected")],
    "ac03DomainSpringImportDetected": [("AC03", "archunit_domain_spring_import_detected")],
    "ac03DomainJdbcImportDetected": [("AC03", "archunit_domain_jdbc_import_detected")],
    "ac03DomainHttpDtoImportDetected": [("AC03", "archunit_domain_http_dto_import_detected")],
    "ac03DomainCrossContextImportDetected": [("AC03", "archunit_domain_cross_context_import_detected")],
    "ac03PortLeaksInternalTypeDetected": [("AC03", "archunit_port_leaks_internal_detected")],
    "ac03RemoteAdapterLeaksInternalTypeDetected": [("AC03", "archunit_remote_adapter_leaks_internal_detected")],
    "ac01CallerRollbackKeepsCommittedFactAndOutboxPending": [("AC01", "caller_rollback_keeps_committed_fact_and_pending_outbox")],
    "ac02OwnSchemaReadWriteAllowed": [("AC02", "own_schema_read_write_allowed")],
    "ac02CrossSchemaReadDenied": [("AC02", "cross_schema_read_denied"), ("V3-B01", "cross_schema_read_denied")],
    "ac02CrossSchemaWriteDenied": [("AC02", "cross_schema_write_denied")],
    "ac02CrossDomainForeignKeyDenied": [("AC02", "cross_domain_foreign_key_denied")],
    "ac02SharedTransactionCannotCrossDomains": [("AC02", "shared_transaction_cannot_cross_domains")],
    "ac02SharedAccountNotIsolationEvidence": [("AC02", "shared_account_not_isolation_evidence")],
    "ac03RuntimeDdlDenied": [("AC03", "runtime_ddl_denied")],
    "v3b01PrivateTableDirectReadDenied": [("V3-B01", "private_table_direct_read_denied")],
}

groups: dict[str, dict[str, dict]] = {name: {} for name in REQUIRED}
errors: list[str] = []


def record(group: str, case: str, ok: bool, detail=None) -> None:
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:300]}")


def check(group: str, case: str, fn) -> None:
    try:
        detail = fn()
        record(group, case, True, detail)
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # pragma: no cover - 诊断字段
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"[:300]})
    else:
        return


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _kubectl() -> str:
    for candidate in (os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    found = shutil.which("kubectl")
    if found:
        return found
    raise RuntimeError("kubectl unavailable for local K8s PostgreSQL")


def _secret(kubectl: str, kubeconfig: str, name: str) -> dict[str, str]:
    """读取 hh-test 命名空间 Secret，只在内存解码，不输出值。"""
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    proc = subprocess.run([kubectl, "get", "secret", name, "-n", "hh-test", "-o", "json"],
                          capture_output=True, text=True, encoding="utf8", timeout=30, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"cannot read secret {name}")
    data = json.loads(proc.stdout).get("data", {})
    return {key: base64.b64decode(value).decode("utf8") for key, value in data.items()}


def _setup_admin_env():
    """建立到本地 svc/postgres 的临时端口转发并生成管理员连接环境变量（仅内存）。"""
    kubeconfig = os.environ.get("KUBECONFIG")
    if not kubeconfig or not Path(kubeconfig).is_file():
        kubeconfig = r"E:\wp\ai_code\k8s_stu\k8s-credentials-handoff\kubeconfig.yaml"
    if not Path(kubeconfig).is_file():
        raise RuntimeError("K8s kubeconfig unavailable")
    kubectl = _kubectl()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    forward = subprocess.Popen([kubectl, "port-forward", "-n", "hh-test", "svc/postgres", f"{port}:5432"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + 20
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            if time.time() > deadline:
                forward.terminate()
                raise RuntimeError("postgres port-forward timeout")
            time.sleep(0.4)
    try:
        bootstrap = _secret(kubectl, kubeconfig, "hh-postgres-bootstrap")
        user = bootstrap["POSTGRES_USER"]
        password = bootstrap["POSTGRES_PASSWORD"]
        database = bootstrap["POSTGRES_DB"]
    except Exception:
        forward.terminate()
        raise
    admin = {
        "HH_F12_ADMIN_JDBC_URL": f"jdbc:postgresql://127.0.0.1:{port}/{database}",
        "HH_F12_ADMIN_USER": user,
        "HH_F12_ADMIN_PASSWORD": password,
    }
    return admin, forward


def _codes(report: dict) -> set[str]:
    return bt.violation_codes(report)


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="f12-check-"))
    forward = None
    try:
        # 1) 真实仓库边界门禁
        real = bt.analyze_real()

        # 2) 夹具静态扫描
        reports = {name: bt.analyze_workspace(name) for name in WORKSPACES}

        # 3) 真实编译与运行夹具
        good_rc, good_diag = bt.compile_workspace("good", work / "good")
        good_run = bt.run_class("boot.Main", work / "good") if good_rc == 0 else (None, "", "")
        private_rc, private_diag = bt.compile_workspace("bad-private", work / "bad-private")

        # 4) 装配校验（EC331）
        limits = bt.parse_budgets_limits()
        good_wiring = bt.validate_wiring(bt.WIRING / "good-wiring.json", limits)
        shared_wiring = bt.validate_wiring(bt.WIRING / "shared-wiring.json", limits)

        # 5) EC331 真实 Budgets 故障注入探针
        probe = {"ok": False, "cases": {}}
        probe_error = None
        try:
            probe = bt.run_ec331_probe(work)
        except Exception as exc:
            probe_error = f"{type(exc).__name__}: {exc}"[:300]

        # 6) Java 套件：ArchUnit 包规则 + 真实 PostgreSQL 双角色隔离
        java_cases: dict[str, str] = {}
        java_error = None
        try:
            env = os.environ.copy()
            if not all(env.get(key) for key in ENV_KEYS):
                extra, forward = _setup_admin_env()
                env.update(extra)
            java_cases = bt.run_java_boundary_suite(env)["cases"]
        except Exception as exc:
            java_error = str(exc)[-500:]
        finally:
            if forward is not None:
                forward.terminate()
                try:
                    forward.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    forward.kill()

        # ---------- AC01 ----------
        def ac01_public_port_call():
            expect(good_rc == 0, f"正例夹具编译失败: {good_diag[:2]}")
            rc, out, err = good_run
            expect(rc == 0 and out == EXPECTED_STDOUT, f"正例运行不符 rc={rc} out={out!r} err={err!r}")
            return {"stdout": out, "compileRc": good_rc}
        check("AC01", "public_port_call_executes_ok", ac01_public_port_call)

        def ac01_private_import_compile():
            expect(private_rc != 0, "私有实体导入未被编译期拒绝")
            joined = " ".join(private_diag)
            expect("not public" in joined or "cannot be accessed" in joined,
                   f"编译诊断不符预期: {private_diag[:1]}")
            return {"compileRc": private_rc, "diagnostic": private_diag[0][:200] if private_diag else ""}
        check("AC01", "private_package_import_compile_fails", ac01_private_import_compile)

        def ac01_cycle_gate():
            codes = _codes(reports["bad-cycle"])
            expect("MODULE_DEPENDENCY_CYCLE" in codes, f"未检出轨: {sorted(codes)}")
            detail = [v["detail"] for v in reports["bad-cycle"]["violations"] if v["code"] == "MODULE_DEPENDENCY_CYCLE"]
            return {"cycle": detail[0] if detail else ""}
        check("AC01", "cyclic_dependency_gate_fails", ac01_cycle_gate)

        def ac01_second_entry_gate():
            codes = _codes(reports["bad-second-entry"])
            expect("SECOND_ENTRY_POINT" in codes, f"未检出第二启动入口: {sorted(codes)}")
            return {"entries": reports["bad-second-entry"]["entries"]}
        check("AC01", "second_entry_gate_fails", ac01_second_entry_gate)

        def ac01_real_gate():
            expect(not real["violations"], f"真实仓库存在违规: {real['violations']}")
            expect(len(real["entries"]) == 1, f"真实仓库启动入口数={len(real['entries'])}")

            # 回归：直接平台模块与两层平台模块均须进入扫描，未知归属和未声明依赖仍拒绝。
            expected_owners = {
                "hh.grants.domain": "iam", "hh.policy.domain": "iam",
                "hh.diagnostics.infrastructure": "iam", "hh.serviceaccounts.application": "iam",
                "hh.fieldpolicy.domain": "field-policy", "hh.audit.infrastructure": "ops",
                "hh.gateway.interfaces": "open", "hh.numbering.domain": "basic",
                "hh.jobs.domain": "ops", "hh.bootstrap.application": "iam",
                "hh.integration": "identity-integration",
                "hh.file.domain": "file",
                "hh.session.domain": "iam", "hh.themes.infrastructure": "iam", "hh.accountweb.application": "iam",
            }
            for package, owner in expected_owners.items():
                expect(bt._real_unit_of(package)[0] == owner, f"包归属回归: {package} -> {owner}")

            layout = work / "real-layout"
            unknown_path = "platform/unknown-module/src/main/java/Unknown.java"
            crossing_path = "platform/numbering/src/main/java/Numbering.java"
            snippets = {
                "platform/runtime/boot/src/main/java/Boot.java":
                    "package hh.boot;\n@SpringBootApplication\nclass Boot {}\n",
                "platform/identity/grants/src/main/java/Grant.java":
                    "package hh.grants.domain;\nclass Grant {}\n",
                unknown_path: "package hh.unregistered.domain;\nclass Unknown {}\n",
                crossing_path: "package hh.numbering.domain;\nimport hh.grants.domain.Grant;\nclass Numbering {}\n",
            }
            for rel, source in snippets.items():
                path = layout / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            scanned = {p.relative_to(layout).as_posix() for p in bt._real_main_java_files(layout)}
            expect(scanned == set(snippets), f"真实扫描布局遗漏: {sorted(set(snippets) - scanned)}")
            fixture = bt.analyze_real(layout)
            actual = {(item["code"], item["file"]) for item in fixture["violations"]}
            expected = {("UNKNOWN_PACKAGE_UNIT", unknown_path),
                        ("UNDECLARED_MODULE_DEPENDENCY", crossing_path)}
            expect(actual == expected, f"真实扫描反例未严格拒绝: {fixture['violations']}")
            return {"edges": real["edges"], "entries": real["entries"], "modules": real["modules"],
                    "layoutRegression": {"scanned": len(scanned), "rejected": len(actual)}}
        check("AC01", "real_workspace_boundary_gate_clean", ac01_real_gate)

        # ---------- AC02 ----------
        check("AC02", "private_entity_import_compile_blocked", ac01_private_import_compile)

        def ac02_cross_write_gate():
            codes = _codes(reports["bad-write"])
            expect("CROSS_MODULE_WRITE" in codes, f"未检出跨模块 SQL 写入: {sorted(codes)}")
            detail = [v["detail"] for v in reports["bad-write"]["violations"] if v["code"] == "CROSS_MODULE_WRITE"]
            return {"violation": detail[0] if detail else ""}
        check("AC02", "cross_module_sql_write_gate_fails", ac02_cross_write_gate)

        def ac02_cross_fk_gate():
            codes = _codes(reports["bad-migrations"])
            expect("CROSS_DOMAIN_FOREIGN_KEY" in codes, f"未检出跨域外键: {sorted(codes)}")
            return {"codes": sorted(codes)}
        check("AC02", "cross_domain_foreign_key_gate_fails", ac02_cross_fk_gate)

        def ac02_table_owner_gate():
            codes = _codes(reports["bad-migrations"])
            expect("MIGRATION_TABLE_CONFLICT" in codes, f"未检出双所有者建表: {sorted(codes)}")
            expect(set(reports["bad-migrations"]["tables"]) >= {"alpha_fact", "shared_fact"}, "夹具表登记缺失")
            return {"tables": reports["bad-migrations"]["tables"]}
        check("AC02", "migration_table_single_owner_gate_fails", ac02_table_owner_gate)

        # ---------- AC03 ----------
        def ac03_good_gate():
            expect(not reports["good"]["violations"], f"正例夹具存在违规: {reports['good']['violations']}")
            return {"edges": reports["good"]["edges"], "tables": reports["good"]["tables"]}
        check("AC03", "public_port_positive_gate_clean", ac03_good_gate)

        def ac03_internal_access_gate():
            codes = _codes(reports["bad-internal"])
            expect("CROSS_MODULE_INTERNAL_ACCESS" in codes, f"未检出内部包访问: {sorted(codes)}")
            return {"codes": sorted(codes)}
        check("AC03", "internal_package_access_gate_fails", ac03_internal_access_gate)

        def ac03_entity_import_gate():
            violations = [v for v in reports["bad-internal"]["violations"] if v["code"] == "CROSS_MODULE_INTERNAL_ACCESS"]
            expect(violations and "AlphaEntity" in json.dumps(violations, ensure_ascii=False), "未定位跨模块实体")
            return {"violation": violations[0]["detail"]}
        check("AC03", "cross_module_entity_import_gate_fails", ac03_entity_import_gate)

        def ac03_private_table_sql_gate():
            codes = _codes(reports["bad-write"])
            expect("CROSS_MODULE_WRITE" in codes, f"未检出私有表写入: {sorted(codes)}")
            return {"codes": sorted(codes)}
        check("AC03", "private_table_sql_write_gate_fails", ac03_private_table_sql_gate)

        def ac03_dialect_gate():
            codes = _codes(reports["bad-domain-dialect"])
            expect("DOMAIN_IMPORTS_JDBC_DIALECT" in codes, f"未检出领域层 JDBC 方言依赖: {sorted(codes)}")
            return {"codes": sorted(codes)}
        check("AC03", "domain_jdbc_dialect_gate_fails", ac03_dialect_gate)

        def ac03_domain_four_rules():
            codes = _codes(reports["bad-domain"])
            expected = {"DOMAIN_IMPORTS_SPRING", "DOMAIN_IMPORTS_JDBC", "DOMAIN_IMPORTS_HTTP_DTO",
                        "DOMAIN_IMPORTS_OTHER_CONTEXT"}
            missing = expected - codes
            expect(not missing, f"领域层规则漏检: {sorted(missing)}")
            return {"codes": sorted(codes)}
        check("AC03", "domain_layer_imports_gate_fails", ac03_domain_four_rules)

        def ac03_second_entry_gate():
            codes = _codes(reports["bad-second-entry"])
            expect("SECOND_ENTRY_POINT" in codes, f"未检出第二启动入口: {sorted(codes)}")
            return {"entries": reports["bad-second-entry"]["entries"]}
        check("AC03", "second_startup_entry_gate_fails", ac03_second_entry_gate)

        # ---------- V3-B01 ----------
        check("V3-B01", "private_entity_import_compile_blocked", ac01_private_import_compile)

        # ---------- EC331 ----------
        def ec331_probe_case(name: str):
            def run_case():
                expect(probe_error is None, f"探针失败: {probe_error}")
                row = probe.get("cases", {}).get(name)
                expect(row is not None, f"探针缺少用例 {name}")
                expect(row.get("status") == "passed", f"用例 {name} 失败: {row.get('detail')}")
                return row.get("detail")
            return run_case
        for case_name in ("export_saturation_preserves_iam_reservation",
                          "governance_saturation_preserves_iam_reservation",
                          "combined_saturation_preserves_iam_reservation",
                          "export_fault_and_timeout_preserve_iam",
                          "governance_fault_and_timeout_preserve_iam",
                          "invalid_budget_allocation_rejected"):
            check("EC331", case_name, ec331_probe_case(case_name))

        def ec331_wiring_good():
            expect(not good_wiring, f"正例装配失败: {good_wiring}")
            expect(set(limits) == {"iam", "export", "file", "job", "sse", "governance"}, f"Budgets 限额不符: {sorted(limits)}")
            return {"limits": limits}
        check("EC331", "good_wiring_matches_real_budgets", ec331_wiring_good)

        def ec331_wiring_shared():
            shared = [v for v in shared_wiring if v["code"] == "SHARED_EXECUTOR_WIRING"]
            expect(len(shared) == 2, f"错误共享装配未被拒绝: {shared_wiring}")
            return {"violations": shared}
        check("EC331", "shared_executor_wiring_rejected", ec331_wiring_shared)

        # 4) 归并 Java 套件结果（缺失或失败一律记为失败）
        for method, targets in JAVA_CASES.items():
            status = java_cases.get(method)
            ok = status == "passed"
            detail = {"surefire": status} if java_error is None else {"error": java_error}
            for group, case in targets:
                record(group, case, ok and java_error is None, detail)
    finally:
        if forward is not None:
            try:
                forward.terminate()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(work, ignore_errors=True)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for item in g.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {
        "task": "F12",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
