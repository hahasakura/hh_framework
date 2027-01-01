#!/usr/bin/env python3
"""编译并运行 H12 分段性能探针（真实 IAM 模块 + 真实 PostgreSQL）。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT / ".hh-tmp" / "H12"
SOURCE = HERE / "java" / "StageLatencyProbe.java"


def mvn_cmd(*args: str) -> list[str]:
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    if os.name == "nt":
        return ["cmd", "/c", str(wrapper), *args]
    return [str(wrapper), *args]


def run(cmd: list[str], timeout: int = 600) -> None:
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf8",
                          errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"命令失败 rc={proc.returncode}: {' '.join(cmd)}\n"
                           f"{(proc.stdout or '')[-1500:]}\n{(proc.stderr or '')[-1500:]}")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    classpath_file = OUT / "integration-classpath.txt"
    run(mvn_cmd("-B", "-q", "-f", "platform/identity/integration/pom.xml",
                "dependency:build-classpath", f"-Dmdep.outputFile={classpath_file.as_posix()}"))
    parts = []
    # 优先使用刚构建的真实模块编译输出，避免命中过期的本地仓库制品
    for pattern in ("platform/identity/*/target/classes", "platform/gateway/target/classes"):
        for directory in sorted(ROOT.glob(pattern)):
            if directory.is_dir():
                parts.append(str(directory))
    parts.append(classpath_file.read_text(encoding="utf8").strip())
    classpath = os.pathsep.join(p for p in parts if p)
    classes = OUT / "probe-classes"
    if classes.exists():
        shutil.rmtree(classes, ignore_errors=True)
    classes.mkdir(parents=True, exist_ok=True)
    # 与 Maven 构建保持同一 JDK（JAVA_HOME 优先），避免 PATH 上的旧版 javac 读到高版本 class
    java_home = os.environ.get("JAVA_HOME", "")
    javac = str(Path(java_home) / "bin" / ("javac.exe" if os.name == "nt" else "javac")) if java_home else ""
    java = str(Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java")) if java_home else ""
    if not javac or not Path(javac).exists():
        javac = shutil.which("javac")
        java = shutil.which("java")
    if not javac or not java:
        raise RuntimeError("缺少 javac/java，无法运行分段性能探针")
    run([javac, "-encoding", "UTF-8", "-cp", classpath, "-d", str(classes), str(SOURCE)])
    env = dict(os.environ)
    run([java, "-cp", str(classes) + os.pathsep + classpath,
         "hh.acceptance.auth.StageLatencyProbe"], timeout=600)
    return 0


if __name__ == "__main__":
    sys.exit(main())
