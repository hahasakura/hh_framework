#!/usr/bin/env python3
"""整改卡共享集成测试执行器：清理旧报告、真实调用 Maven 单方法集成测试并校验退出码/计数/跳过/新鲜度。"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[2]
MODULE = "platform/identity/integration"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.integration.IdentityChainTest.xml"
ENV_KEYS = [
    "HH_RM_MIGRATOR_JDBC_URL", "HH_RM_MIGRATOR_USER", "HH_RM_MIGRATOR_PASSWORD",
    "HH_RM_RUNTIME_JDBC_URL", "HH_RM_RUNTIME_USER", "HH_RM_RUNTIME_PASSWORD",
]
DEPENDENCY_MODULES = [
    "platform/identity/tokens",
    "platform/identity/refresh",
    "platform/identity/authorization-code",
    "platform/identity/directory",
    "platform/identity/catalog",
    "platform/identity/pools",
    "platform/gateway",
    "foundation/java/hh-auth-bff-starter",
]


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
        result[f"HH_RM_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_RM_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_RM_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_test_method(method: str, timeout: int = 1200):
    """运行单个集成测试方法并校验报告新鲜度、测试数=1、失败/错误/跳过=0、方法名匹配。"""
    env = os.environ.copy()
    forward = None
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_RM_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [[str(wrapper), "-B", "-q", "-N", "install"]]
        for module in DEPENDENCY_MODULES:
            cmds.append([str(wrapper), "-B", "-q", "-f", f"{module}/pom.xml", "-DskipTests", "install"])
        cmds.append([str(wrapper), "-B", "-q", "-f", f"{MODULE}/pom.xml", "verify",
                     f"-Dtest=IdentityChainTest#{method}"])
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=timeout)
            if proc.returncode != 0:
                tail = ((proc.stdout or "")[-2500:] + (proc.stderr or "")[-800:])
                raise AssertionError(f"command failed rc={proc.returncode}: {' '.join(cmd)} | {tail}")
        if not SUREFIRE.is_file() or SUREFIRE.stat().st_mtime + 1.0 < started:
            raise AssertionError(f"missing or stale surefire report {SUREFIRE}")
        root = ET.parse(SUREFIRE).getroot()
        total = int(root.attrib.get("tests", "0"))
        failures = int(root.attrib.get("failures", "0"))
        errors = int(root.attrib.get("errors", "0"))
        skipped = int(root.attrib.get("skipped", "0"))
        if total != 1 or failures or errors or skipped:
            raise AssertionError(f"java tests total={total} failures={failures} errors={errors} skipped={skipped}")
        names = [tc.attrib.get("name", "").split("(")[0] for tc in root.findall("testcase")]
        if method not in names:
            raise AssertionError(f"method not executed: expected {method}, got {names}")
        return {"method": method, "tests": total, "passed": total, "failures": failures, "errors": errors,
                "skipped": skipped, "fresh": True}
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:
                forward.kill()
