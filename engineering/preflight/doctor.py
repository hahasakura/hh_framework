"""F01: read-only offline inventory. Never run project wrappers or package shims."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]

# Fixed read-only version commands. No shell fragments, no downloads.
COMMANDS = {
    "git": ("--version",),
    "java": ("-version",),
    "javac": ("-version",),
    "node": ("--version",),
    "pnpm": ("--version",),
    "python": ("--version",),
    "kubectl": ("version", "--client"),
    "helm": ("version", "--short"),
    "docker": ("--version",),
    "podman": ("--version",),
    "buildah": ("--version",),
}

GROUPS = {
    "kubectl": "cluster",
    "helm": "cluster",
    "docker": "image",
    "podman": "image",
    "buildah": "image",
}

# Only the leading whitelisted version token may leave this module.
PREFIX = {
    "git": r"git version ",
    "java": r'(?:openjdk|java) version "',
    "javac": r"javac ",
    "python": r"Python ",
    "node": r"v",
    "pnpm": r"",
    "kubectl": r"Client Version: v",
    "helm": r"v",
    "docker": r"Docker version ",
    "podman": r"podman version ",
    "buildah": r"buildah version ",
}

VERSION_TAIL = r'([0-9]{1,4}(?:\.[0-9]{1,5}){0,3})(?=$|[,\s"+\-_]|\.(?:windows|vfs)\.)'

# Candidate baseline minimums / ranges.
TARGET = {
    "java": (21, 0),
    "javac": (21, 0),
    "node": (22, 0),
    "python": (3, 10),
}
EXACT_MAJOR = {"java": 21, "javac": 21}

CANDIDATES = {
    "jdk": 21,
    "backend": "Spring Boot + Spring JDBC JdbcClient",
    "database": "PostgreSQL + Flyway",
    "identity": "HH-IAM",
    "issuers": {"A": ["P"], "B": ["P", "Q"]},
    "frontend": "React 19 + Ant Design Pro v6",
    "node_min": 22,
    "spec_version": "V3.3.5",
    "milestone": "V0.1",
}
ASSUMPTIONS = ["P/Q", "dedicated-db", "isolated-namespace"]


def local_pnpm(path):
    """Accept only a directly installed pnpm package entry, never Corepack or unknown shims."""
    try:
        target = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    lowered = str(target).replace("\\", "/").lower()
    parts = [part.lower() for part in target.parts]
    return (target.is_file()
            and parts[-3:] == ["pnpm", "bin", "pnpm.cjs"]
            and "corepack" not in lowered)


def probe(name, finder=shutil.which, runner=subprocess.run):
    group = GROUPS.get(name, "offline")

    def row(status, reason, version=None):
        return {
            "name": name,
            "group": group,
            "required": group != "image",
            "status": status,
            "version": version,
            "reason": reason,
        }

    try:
        path = finder(name)
        if not path:
            return row("missing", "not_found")
        if name == "pnpm" and not local_pnpm(path):
            return row("unverified", "proxy_or_unknown")
        if Path(path).suffix.lower() in (".cmd", ".bat"):
            return row("unverified", "shell_wrapper")
        # Pass a minimal environment and deny Corepack/kubeconfig side effects.
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT"}}
        env.update(
            COREPACK_ENABLE_NETWORK="0",
            KUBECONFIG=os.devnull,
            HELM_NO_PLUGINS="1",
            PYTHONNOUSERSITE="1",
        )
        result = runner(
            [path, *COMMANDS[name]],
            shell=False,
            timeout=5,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return row("timeout", "deadline")
    except OSError:
        return row("unverified", "not_executable")

    if result.returncode:
        return row("unverified", "nonzero_exit")

    # Versions such as `java -version` are written to stderr in a known shape.
    match = re.search(
        "^" + PREFIX[name] + VERSION_TAIL,
        result.stdout + "\n" + result.stderr,
        re.M | re.I,
    )
    if not match:
        return row("unverified", "unknown_format")

    version = match[1]
    actual = tuple(map(int, (version.split(".") + ["0"])[:2]))
    if name in EXACT_MAJOR:
        mismatch = actual[0] != EXACT_MAJOR[name]
    elif name in TARGET:
        mismatch = actual < TARGET[name]
    else:
        mismatch = False
    if mismatch:
        return row("incompatible", "baseline_mismatch", version)
    return row("found", "version_only", version)


def collect(root=ROOT, finder=shutil.which, runner=subprocess.run):
    wrapper = root / ".mvn" / "wrapper"
    presence = [
        ("repository", (root / ".git").exists()),
        ("mvnw", (root / "mvnw").is_file()),
        ("mvnw.cmd", (root / "mvnw.cmd").is_file()),
        ("wrapper.properties", (wrapper / "maven-wrapper.properties").is_file()),
    ]
    tools = []
    for name, ok in presence:
        tools.append({
            "name": name,
            "group": "offline",
            "required": True,
            "status": "found" if ok else "missing",
            "version": None,
            "reason": "presence_only" if ok else "not_found",
        })
    tools.extend(probe(name, finder, runner) for name in COMMANDS)

    gaps = []
    for item in tools:
        if not item["required"] or item["status"] == "found":
            continue
        gap = "K01" if item["group"] == "cluster" else item["name"]
        if gap not in gaps:
            gaps.append(gap)
    if not any(t["group"] == "image" and t["status"] == "found" for t in tools):
        gaps.append("image-builder")

    return {
        "schema": 1,
        "tools": tools,
        "gaps": gaps,
        "candidates": dict(CANDIDATES),
        "assumptions": list(ASSUMPTIONS),
    }


def render(report):
    lines = []
    for t in report["tools"]:
        need = "必需" if t["required"] else "任选其一"
        lines.append(
            f"{t['group']} {t['name']} {need} {t['version'] or '-'} "
            f"{t['status']} ({t['reason']})"
        )
    lines.append("缺口 " + (", ".join(report["gaps"]) or "无"))
    c = report["candidates"]
    lines.append(
        f"基线 JDK={c['jdk']} 后端={c['backend']} 数据库={c['database']} "
        f"认证={c['identity']} A={','.join(c['issuers']['A'])} "
        f"B={','.join(c['issuers']['B'])} 前端={c['frontend']} "
        f"Node>={c['node_min']} 规范={c['spec_version']} 里程碑={c['milestone']}"
    )
    lines.append("假设 " + ", ".join(report["assumptions"]))
    return json.dumps(report, ensure_ascii=False), "\n".join(lines)


def main(args):
    if args != ["--offline"]:
        print("用法 doctor.py --offline", file=sys.stderr)
        return 2
    try:
        data, summary = render(collect())
        print(summary, file=sys.stderr)
        print(data)
        return 0
    except Exception:
        print("离线报告生成失败", file=sys.stderr)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))