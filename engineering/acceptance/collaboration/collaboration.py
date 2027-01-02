#!/usr/bin/env python3
"""TASK-M07 验收消息与审批复用入口。

编排两类真实运行并产出可复核的结构化结果：
1. 独立运行：分别执行 M02/M03/M04/M05/M06 真实 Maven/JUnit 测试，解析 surefire 用例数；
2. 组合运行：编译并启动真实 JVM 夹具 `CollaborationProbe` 与 `MessagingOnlyProbe`。
   组合夹具只通过各上游模块公开入口组装（不复制领域规则、不建业务聚合），
   分两个独立 JVM 进程完成阶段一执行与阶段二重放，验证重新调度后的历史、未读与待办；
   MessagingOnlyProbe 的运行时类路径只包含 messaging 与 realtime，
   以真实“审批模块不可用/停用”验证站内信可独立工作。

合成样本：两级审批定义 v1/v2、两名审批人、调用方同名对象与同序号重复事件。
本入口只做本地复核，不修改 progress.json，不写入签名或正式验收结论。
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COLLAB_DIR = Path(__file__).resolve().parent
EXCLUDED_PARTS = {"target", "node_modules", "dist", "__pycache__", ".git", ".hh-tmp"}

MODULES = [
    {
        "id": "M02",
        "name": "messaging",
        "group": "AC02",
        "case": "independent-m02-messaging-tests",
        "pom": "platform/messaging/pom.xml",
        "classes": "platform/messaging/target/classes",
    },
    {
        "id": "M03",
        "name": "realtime",
        "group": "AC02",
        "case": "independent-m03-realtime-tests",
        "pom": "platform/realtime/pom.xml",
        "classes": "platform/realtime/target/classes",
    },
    {
        "id": "M04",
        "name": "definition",
        "group": "AC01",
        "case": "independent-m04-definition-tests",
        "pom": "platform/approval/definition/pom.xml",
        "classes": "platform/approval/definition/target/classes",
    },
    {
        "id": "M05",
        "name": "runtime",
        "group": "AC01",
        "case": "independent-m05-runtime-tests",
        "pom": "platform/approval/runtime/pom.xml",
        "classes": "platform/approval/runtime/target/classes",
    },
    {
        "id": "M06",
        "name": "approval-integration",
        "group": "AC02",
        "case": "independent-m06-approval-workbench-tests",
        "pom": "platform/approval/integration/pom.xml",
        "classes": "platform/approval/integration/target/classes",
    },
]

# 生产源码禁止出现行业表、行业状态/业务枚举，以及跨模块反向依赖
INDUSTRY_PATTERNS = [
    re.compile(r"订单|工单|发票|合同|库存|商品|物流|采购|会员卡"),
    re.compile(r"\b(?:t_order|order_item|sales_order|invoice_item|ticket_order)\b", re.I),
    re.compile(r"\b(?:OrderStatus|OrderState|InvoiceStatus|TicketStatus|ContractStatus|BusinessEnum)\b"),
]
STORAGE_PATTERNS = [
    re.compile(r"\b(?:jdbc|JdbcTemplate|@Table|@Entity|SELECT\s+.+\s+FROM)\b", re.I),
    re.compile(r"\b(?:tableName|table_name)\b", re.I),
]
MODULE_SCAN = [
    ("messaging", "platform/messaging/src/main/java", ("hh.approval", "hh.runtime", "hh.definition")),
    ("realtime", "platform/realtime/src/main/java", ("hh.approval", "hh.runtime", "hh.definition", "hh.messaging")),
    ("approval-definition", "platform/approval/definition/src/main/java", ("hh.messaging", "hh.realtime")),
    ("approval-runtime", "platform/approval/runtime/src/main/java", ("hh.messaging", "hh.realtime")),
    ("approval-integration", "platform/approval/integration/src/main/java", ("hh.messaging", "hh.realtime")),
]


def _jdk_tool(name: str) -> str:
    """优先使用 JAVA_HOME 下的 JDK 工具，保证与 Maven 使用同一 Java 21 运行时。"""
    filename = name + (".exe" if os.name == "nt" else "")
    home = os.environ.get("JAVA_HOME", "")
    if home:
        candidate = Path(home) / "bin" / filename
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"未找到 {name}，请配置 JAVA_HOME")


def _maven_command(pom: str) -> list[str]:
    if os.name == "nt":
        return ["cmd", "/c", "mvnw.cmd", "-B", "-q", "-f", pom, "clean", "test"]
    return ["./mvnw", "-B", "-q", "-f", pom, "clean", "test"]


def _command_text(argv: list[str]) -> str:
    return " ".join(argv)


def _ensure_dirs() -> None:
    for entry in ("engineering/acceptance/collaboration", "engineering/checks/M07"):
        (ROOT / entry).mkdir(parents=True, exist_ok=True)


def run_independent() -> dict:
    """分别运行 M02/M03/M04/M05/M06 的真实测试；任一失败、跳过用例或零用例都判不通过。"""
    results = []
    errors = []
    for mod in MODULES:
        pom = ROOT / mod["pom"]
        argv = _maven_command(mod["pom"])
        proc = subprocess.run(
            argv,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ),
        )
        surefire = pom.parent / "target" / "surefire-reports"
        tests = failures = errors_count = skipped = 0
        cases: list[str] = []
        if surefire.is_dir():
            for xml in sorted(surefire.glob("TEST-*.xml")):
                root = ET.parse(xml).getroot()
                tests += int(root.attrib.get("tests", "0"))
                failures += int(root.attrib.get("failures", "0"))
                errors_count += int(root.attrib.get("errors", "0"))
                skipped += int(root.attrib.get("skipped", "0"))
                for tc in root.findall("testcase"):
                    cases.append(tc.attrib.get("name", ""))
        ok = proc.returncode == 0 and tests > 0 and failures == 0 and errors_count == 0 and skipped == 0
        detail = f"exit={proc.returncode}; tests={tests}; failures={failures}; errors={errors_count}; skipped={skipped}"
        entry = {
            "id": mod["id"],
            "name": mod["name"],
            "pom": mod["pom"],
            "command": _command_text(argv),
            "exit_code": proc.returncode,
            "tests": tests,
            "failures": failures,
            "errors": errors_count,
            "skipped": skipped,
            "cases": cases,
            "ok": ok,
            "detail": detail,
        }
        results.append(entry)
        if not ok:
            tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-8:])[:600]
            errors.append(f"{mod['id']} 独立测试未通过: {detail}; {tail}")
    return {"ok": not errors and all(item["ok"] for item in results), "modules": results, "errors": errors}


def _java_check_lines(path: Path) -> tuple[dict, dict]:
    checks: dict[str, dict[str, dict]] = {}
    meta: dict[str, str] = {}
    if not path.is_file():
        return checks, meta
    for line in path.read_text("utf-8").splitlines():
        parts = line.split("\t")
        if not parts:
            continue
        if parts[0] == "CHECK" and len(parts) >= 5:
            group, name, status, detail = parts[1], parts[2], parts[3], "\t".join(parts[4:])
            checks.setdefault(group, {})[name] = {
                "status": "passed" if status == "passed" else "failed",
                "detail": detail,
            }
        elif parts[0] == "META" and len(parts) >= 3:
            meta[parts[1]] = parts[2]
    return checks, meta


def _run_process(argv: list[str], label: str, errors: list[str], timeout: int = 300) -> int:
    proc = subprocess.run(
        argv,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ),
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = " ".join(((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()[-12:])[:900]
        errors.append(f"{label} exit={proc.returncode}: {tail}")
    return proc.returncode


def run_combined() -> dict:
    """编译并运行真实 Java 夹具：phase1、独立 JVM phase2 重放与无审批模块的 messaging-only。"""
    errors: list[str] = []
    checks: dict[str, dict[str, dict]] = {"AC01": {}, "AC02": {}}
    meta: dict[str, str] = {}
    steps: list[dict] = []
    javac = _jdk_tool("javac")
    java = _jdk_tool("java")

    class_dirs = [str(ROOT / m["classes"]) for m in MODULES]
    missing = [path for path in class_dirs if not Path(path).is_dir()]
    if missing:
        errors.append("缺少上游编译产物: " + ", ".join(missing))

    with tempfile.TemporaryDirectory(prefix="hh-m07-") as tmp:
        tmp_path = Path(tmp)
        combined_classes = tmp_path / "combined-classes"
        messaging_classes = tmp_path / "messaging-classes"
        combined_classes.mkdir()
        messaging_classes.mkdir()

        combined_cp = os.pathsep.join(class_dirs)
        probe_src = COLLAB_DIR / "CollaborationProbe.java"
        compile_cmd = [javac, "-encoding", "UTF-8", "-d", str(combined_classes), "-cp", combined_cp, str(probe_src)]
        steps.append({"step": "compile-combined", "command": _command_text(compile_cmd)})
        compile_exit = _run_process(compile_cmd, "compile CollaborationProbe", errors)
        steps[-1]["exit_code"] = compile_exit

        messaging_cp = os.pathsep.join([class_dirs[0], class_dirs[1]])
        mes_src = COLLAB_DIR / "MessagingOnlyProbe.java"
        mes_compile_cmd = [javac, "-encoding", "UTF-8", "-d", str(messaging_classes), "-cp", messaging_cp, str(mes_src)]
        steps.append({"step": "compile-messaging-only", "command": _command_text(mes_compile_cmd)})
        mes_compile_exit = _run_process(mes_compile_cmd, "compile MessagingOnlyProbe", errors)
        steps[-1]["exit_code"] = mes_compile_exit

        prefix = tmp_path / "run"
        phase1_ok = phase2_ok = mes_ok = False
        if compile_exit == 0:
            phase1_cmd = [java, "-cp", combined_cp + os.pathsep + str(combined_classes), "CollaborationProbe", "combined", str(prefix)]
            steps.append({"step": "phase1-combined", "command": _command_text(phase1_cmd)})
            phase1_exit = _run_process(phase1_cmd, "CollaborationProbe phase1", errors)
            steps[-1]["exit_code"] = phase1_exit
            phase1_ok = phase1_exit == 0

            if phase1_ok:
                phase2_cmd = [java, "-cp", combined_cp + os.pathsep + str(combined_classes), "CollaborationProbe", "resume", str(prefix)]
                steps.append({"step": "phase2-resume-new-jvm", "command": _command_text(phase2_cmd)})
                phase2_exit = _run_process(phase2_cmd, "CollaborationProbe phase2", errors)
                steps[-1]["exit_code"] = phase2_exit
                phase2_ok = phase2_exit == 0
        if mes_compile_exit == 0:
            mes_out = tmp_path / "messaging.txt"
            mes_cmd = [java, "-cp", messaging_cp + os.pathsep + str(messaging_classes), "MessagingOnlyProbe", str(mes_out)]
            steps.append({"step": "messaging-only-no-approval-classpath", "command": _command_text(mes_cmd)})
            mes_exit = _run_process(mes_cmd, "MessagingOnlyProbe", errors)
            steps[-1]["exit_code"] = mes_exit
            mes_ok = mes_exit == 0

        for suffix in ("phase1", "phase2"):
            parsed_checks, parsed_meta = _java_check_lines(Path(str(prefix) + f".{suffix}.txt"))
            for group, cases in parsed_checks.items():
                checks.setdefault(group, {}).update(cases)
            if suffix == "phase1":
                meta.update(parsed_meta)
            else:
                for key in ("phase2Pid", "phase2InstanceA", "phase2InstanceB", "replayedCommands", "snapshotMatched"):
                    if key in parsed_meta:
                        meta[key] = parsed_meta[key]
        mes_checks, mes_meta = _java_check_lines(tmp_path / "messaging.txt")
        for group, cases in mes_checks.items():
            checks.setdefault(group, {}).update(cases)
        meta.update(mes_meta)

        # 跨进程证据：phase1/phase2 必须由不同 JVM 执行且重新生成的实例标识不同
        fresh_ok = False
        fresh_detail = "phase1/phase2 未完整执行"
        if phase1_ok and phase2_ok:
            try:
                p1_pid = meta.get("phase1Pid", "")
                p2_pid = meta.get("phase2Pid", "")
                p1_a = meta.get("phase1InstanceA", "")
                p2_a = meta.get("phase2InstanceA", "")
                fresh_ok = bool(p1_pid and p2_pid and p1_pid != p2_pid and p1_a and p2_a and p1_a != p2_a
                                and meta.get("snapshotMatched") == "true")
                fresh_detail = (
                    f"pid {p1_pid}->{p2_pid}; instanceA 重新生成={p1_a != p2_a}; "
                    f"snapshotMatched={meta.get('snapshotMatched')}; replayedCommands={meta.get('replayedCommands')}"
                )
            except Exception as exc:  # pragma: no cover - 仅作诊断信息
                fresh_detail = f"跨进程元数据解析失败: {exc}"
        if not fresh_ok:
            errors.append("K8s 重调度跨 JVM 回放校验未通过: " + fresh_detail)
        checks.setdefault("AC01", {})["ac01K8sRescheduleFreshProcessAndNewInstanceId"] = {
            "status": "passed" if fresh_ok else "failed",
            "detail": fresh_detail,
        }

        all_ok = (not errors and compile_exit == 0 and phase1_ok and phase2_ok and mes_ok
                  and all(case.get("status") == "passed"
                          for group in checks.values() for case in group.values()))
        return {
            "ok": all_ok,
            "errors": errors,
            "checks": checks,
            "meta": meta,
            "steps": steps,
        }


def run_static_checks() -> tuple[dict, dict, list[str]]:
    """契约编号存在性检查 + 无行业表/状态/枚举及无横向模块依赖检查。"""
    errors: list[str] = []
    checks: dict[str, dict[str, dict]] = {"AC01": {}, "AC02": {}}
    api_path = ROOT / "docs" / "03-系统架构" / "API接口契约.md"
    pages_path = ROOT / "docs" / "02-UI设计规范" / "页面详细设计.md"
    api_ids = ["API-059", "API-060", "API-061", "API-063", "API-064", "API-065", "API-066", "API-067"]
    page_ids = ["PAGE-020", "PAGE-022"]
    missing_contract: list[str] = []
    if api_path.is_file():
        api_text = api_path.read_text("utf-8", errors="replace")
        missing_contract += [item for item in api_ids if item not in api_text]
    else:
        missing_contract.append("API接口契约.md 缺失")
    if pages_path.is_file():
        pages_text = pages_path.read_text("utf-8", errors="replace")
        missing_contract += [item for item in page_ids if item not in pages_text]
    else:
        missing_contract.append("页面详细设计.md 缺失")
    checks["AC01"]["ac01ContractOperationsAndPagesPresent"] = {
        "status": "passed" if not missing_contract else "failed",
        "detail": "API-059/060/061/063-067 与 PAGE-020/022 均在契约文档中"
        if not missing_contract else "缺少: " + ", ".join(missing_contract),
    }
    if missing_contract:
        errors.append("契约编号缺失: " + ", ".join(missing_contract))

    scanned: list[str] = []
    violations: list[str] = []
    for module_name, rel_dir, forbidden_imports in MODULE_SCAN:
        base = ROOT / rel_dir
        if not base.is_dir():
            violations.append(f"{module_name}: 源码目录不存在 {rel_dir}")
            continue
        for path in sorted(base.rglob("*.java")):
            rel = path.relative_to(ROOT).as_posix()
            scanned.append(rel)
            text = path.read_text("utf-8", errors="replace")
            for pattern in INDUSTRY_PATTERNS + STORAGE_PATTERNS:
                if pattern.search(text):
                    violations.append(f"{rel}: 命中禁止依赖模式 {pattern.pattern}")
            for forbidden in forbidden_imports:
                if re.search(rf"^\s*import\s+{re.escape(forbidden)}(?:\.|\s*;)", text, re.M):
                    violations.append(f"{rel}: 存在跨模块逆向导入 {forbidden}")
        sql_files = sorted(base.rglob("*.sql"))
        for sql in sql_files:
            violations.append(f"{sql.relative_to(ROOT).as_posix()}: 禁止引入行业/业务 SQL")
    detail = (
        f"扫描 {len(scanned)} 个生产 Java 文件、5 个模块；无行业表/状态/业务枚举、无 SQL/JDBC、无横向模块导入"
        if not violations else "; ".join(violations[:12])
    )
    checks["AC02"]["ac02NoIndustryTableStateOrEnumDependency"] = {
        "status": "passed" if not violations else "failed",
        "detail": detail,
    }
    if violations:
        errors.append("AC02 依赖边界检查失败: " + "; ".join(violations[:8]))
    static_report = {"scanned_files": len(scanned), "violations": violations, "missing_contract": missing_contract}
    return checks, static_report, errors


def run_all() -> dict:
    """运行独立测试、静态边界检查与组合 JVM 夹具，汇总为 verify.py 可消费的检查信封。"""
    _ensure_dirs()
    checks: dict[str, dict[str, dict]] = {"AC01": {}, "AC02": {}}
    all_errors: list[str] = []

    independent = run_independent()
    all_errors.extend(independent.get("errors") or [])
    for mod in MODULES:
        entry = next((item for item in independent["modules"] if item["id"] == mod["id"]), None)
        if entry is None:
            checks[mod["group"]][mod["case"]] = {"status": "failed", "detail": "未执行"}
            continue
        checks[mod["group"]][mod["case"]] = {
            "status": "passed" if entry["ok"] else "failed",
            "detail": entry["detail"],
        }

    static_checks, static_report, static_errors = run_static_checks()
    all_errors.extend(static_errors)
    for group, cases in static_checks.items():
        checks.setdefault(group, {}).update(cases)

    combined = run_combined()
    all_errors.extend(combined.get("errors") or [])
    # 组合夹具失败时仍保留其已产出的用例，缺失用例由 check.py 的错误处理暴露
    for group, cases in combined.get("checks", {}).items():
        checks.setdefault(group, {}).update(cases)

    total_cases = sum(len(cases) for cases in checks.values())
    return {
        "task": "M07",
        "independent": independent,
        "static": static_report,
        "combined": combined,
        "checks": checks,
        "errors": all_errors,
        "total_cases": total_cases,
    }


def main() -> int:
    report = run_all()
    errors = list(report.get("errors") or [])
    for group in ("AC01", "AC02"):
        if not report.get("checks", {}).get(group):
            errors.append(f"检查组为空: {group}")
    total = sum(len(cases) for cases in report["checks"].values())
    passed = sum(1 for cases in report["checks"].values()
                 for item in cases.values() if item.get("status") == "passed")
    ok = not errors and total > 0 and total == passed
    print(json.dumps({"task": "M07", "ok": ok, "groups": report["checks"], "total_passed": passed,
                      "total_cases": total, "errors": errors, "independent": report["independent"],
                      "static": report["static"], "combined": report["combined"]}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
