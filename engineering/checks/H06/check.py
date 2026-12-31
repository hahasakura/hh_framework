#!/usr/bin/env python3
"""H06 实现认证表单与授权码协议：真实 PostgreSQL 集成测试与源码约束复核。"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[3]
CODE_JAVA = ROOT / "platform/identity/authorization-code/src/main/java/hh/authorizationcode/application/AuthorizationCode.java"
MIG_V1 = ROOT / "platform/identity/authorization-code/src/main/resources/db/migration/authcode/V1__auth_code.sql"
SUREFIRE = ROOT / "platform/identity/authorization-code/target/surefire-reports/TEST-hh.authorizationcode.application.AuthorizationCodeIntegrationTest.xml"
ENV_KEYS = [
    "HH_H06_MIGRATOR_JDBC_URL", "HH_H06_MIGRATOR_USER", "HH_H06_MIGRATOR_PASSWORD",
    "HH_H06_RUNTIME_JDBC_URL", "HH_H06_RUNTIME_USER", "HH_H06_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01AuthorizationCodeBindsAndExchangesOnce",
    "ac01ConcurrentExchangeOnlyOneSucceeds",
    "ac01ExpiredCodeAndWrongClientRedirectVerifierNoNewGrant",
    "ac01PkceS256RequiredPlainAndMissingRejected",
    "ac01ExpiredRequestAndDeniedLoginNoCode",
    "ac02InvalidRedirectLocalRejectNoRedirect",
    "ac02RedirectErrorsCarryOnlyErrorStateIss",
    "ac02EventsRedactedStageTrace",
    "oi03AuthorizeSuccessResponseAndDefaultForm",
    "oi03ErrorStagesAndPoolBindingRecorded",
}
REQUIRED = ("AC01", "AC02", "OI03")
groups: dict[str, dict[str, dict]] = {g: {} for g in REQUIRED}
errors: list[str] = []


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:500]}")


def check(group: str, case: str, fn):
    try:
        detail = fn()
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"})
    else:
        record(group, case, True, detail)


def _kubectl() -> str:
    for candidate in (os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    found = shutil.which("kubectl")
    if found:
        return found
    raise RuntimeError("kubectl unavailable for local K8s PostgreSQL")


def _decode_secret_url(kubectl: str, kubeconfig: str, name: str) -> str:
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    proc = subprocess.run([kubectl, "get", "secret", name, "-n", "hh-test", "-o", "json"],
                          capture_output=True, text=True, encoding="utf8", timeout=30, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"cannot read secret {name}")
    secret = json.loads(proc.stdout)
    return base64.b64decode(secret["data"]["DATABASE_URL"]).decode("utf8")


def _setup_k8s_env():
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
    result = {}
    for prefix, secret_name in (("MIGRATOR", "hh-db-migrator"), ("RUNTIME", "hh-db-runtime")):
        parsed = urlparse(_decode_secret_url(kubectl, kubeconfig, secret_name))
        result[f"HH_H06_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H06_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H06_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H06_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", "platform/identity/authorization-code/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-1800:] + (proc.stderr or "")[-500:])})
            expect(proc.returncode == 0, f"command failed rc={proc.returncode}: {' '.join(cmd)} | {logs[-1]['tail']}")
        expect(SUREFIRE.is_file() and SUREFIRE.stat().st_mtime + 1.0 >= started, f"missing or stale surefire report {SUREFIRE}")
        root = ET.parse(SUREFIRE).getroot()
        total = int(root.attrib.get("tests", "0"))
        failures = int(root.attrib.get("failures", "0"))
        errors_count = int(root.attrib.get("errors", "0"))
        skipped = int(root.attrib.get("skipped", "0"))
        expect(total == len(EXPECTED) and failures == 0 and errors_count == 0 and skipped == 0,
               f"java tests total={total} failures={failures} errors={errors_count} skipped={skipped}")
        cases = {}
        for tc in root.findall("testcase"):
            name = tc.attrib.get("name", "").split("(")[0]
            failed = tc.find("failure") is not None or tc.find("error") is not None or tc.find("skipped") is not None
            cases[name] = "failed" if failed else "passed"
        missing = sorted(EXPECTED - set(cases))
        failed = sorted(n for n in EXPECTED if cases.get(n) != "passed")
        expect(not missing and not failed, f"coverage missing={missing} failed={failed}")
        return {"tests": total, "cases": cases, "logs": logs}
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:
                forward.kill()


def main() -> int:
    src = CODE_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_database_tests_execute", False, {"error": str(exc)[:600]})
    else:
        record("AC01", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "OI03" if name.startswith("oi03") else "AC0" + name[3]
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_source_binding_pkce_atomic_consume():
        for token in ("sha256Hex(code)", "code_hash", "VERIFIER", "S256", "FOR UPDATE", "consumed_at IS NULL",
                      "CODE_REPLAY", "CODE_EXPIRED", "CLIENT_MISMATCH", "REDIRECT_MISMATCH", "PKCE_FAILED",
                      "redirectSuccess", "iss", "nonce"):
            expect(token in src, f"AuthorizationCode.java missing {token}")
        for token in ("CREATE TABLE auth_code", "code_hash text PRIMARY KEY", "code_challenge_method",
                      "CHECK (status IN ('ACTIVE', 'CONSUMED', 'EXPIRED'))", "consumed_at"):
            expect(token in v1, f"V1 missing {token}")
        return {"atomicConsume": True, "s256": True}
    check("AC01", "source_binding_pkce_and_atomic_single_consume", ac01_source_binding_pkce_atomic_consume)

    def ac02_source_local_reject_redirect_error_and_redacted_events():
        for token in ("INVALID_REDIRECT_URI", "INVALID_CLIENT", "redirectError", "unsupported_response_type",
                      "invalid_scope", "!\"S256\".equals(req.codeChallengeMethod())", "ACCESS_DENIED",
                      "REQUEST_LOCAL", "authorize_event", "insertEvent", "defaultForm", "escapeHtml"):
            expect(token in src, f"AuthorizationCode.java missing {token}")
        start = src.find("private static String redirectError(")
        end = src.find("private static String enc(")
        body = src[start:end]
        expect(body.count("error=") == 1 and body.count("state=") == 1 and body.count("iss=") == 1
               and "code=" not in body, "redirect error must carry only error, state, iss")
        # 事件表不保存登录标识/密码/授权码/verifier 列（列名精确匹配，避免 error_code 误报）
        for forbidden in ("login_identifier", "password", "code", "verifier", "login"):
            expect(re.search(rf"(?<![a-z_]){forbidden}\s+text", v1, re.IGNORECASE) is None,
                   f"V1 must not store secret column: {forbidden}")
        return {"localReject": True, "errorOnlyThree": True, "redactedEvents": True}
    check("AC02", "source_local_reject_error_shape_and_redacted_stage_events",
          ac02_source_local_reject_redirect_error_and_redacted_events)

    def oi03_source_form_and_response():
        for token in ("action=\\\"/oauth2/authorize\\\"", "request_ref", "type=\\\"password\\\"", "type=\\\"hidden\\\"",
                      "issuer"):
            expect(token in src, f"AuthorizationCode.java missing {token}")
        return {"defaultForm": True, "responseIssuer": True}
    check("OI03", "source_trusted_default_form_and_registered_issuer", oi03_source_form_and_response)

    # OI03 专项：授权响应、一次消费与错误阶段由真实库用例派生
    jc = java_summary["cases"] if java_summary else {}
    for case, needed in (("authorize-success-code-state-iss-and-default-form",
                          ["oi03AuthorizeSuccessResponseAndDefaultForm", "ac01AuthorizationCodeBindsAndExchangesOnce"]),
                         ("local-reject-redirect-error-shape-and-stage-differences",
                          ["ac02InvalidRedirectLocalRejectNoRedirect", "ac02RedirectErrorsCarryOnlyErrorStateIss",
                           "oi03ErrorStagesAndPoolBindingRecorded", "ac02EventsRedactedStageTrace"])):
        states = {name: jc.get(name) for name in needed}
        record("OI03", case, all(v == "passed" for v in states.values()), {"surefire": states})

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H06", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
