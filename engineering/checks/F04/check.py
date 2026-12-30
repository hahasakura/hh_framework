"""F04 real checks: Maven wrapper verify, standalone JAR probes and local fixtures."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[3]
JAR = ROOT / "platform/runtime/boot/target/hh-server-0.1.0.jar"
POM = ROOT / "build/java/target/effective-pom.xml"
PROBE = "fixture-probe-secret-value"
FAKE = "fake-private-token"
JAVA_NAME = "java.exe" if os.name == "nt" else "java"


def java():
    home = os.environ.get("JAVA_HOME", "")
    candidate = Path(home) / "bin" / JAVA_NAME if home else None
    if candidate and candidate.is_file():
        return str(candidate)
    found = shutil.which("java")
    if not found:
        raise RuntimeError("java missing")
    return found


def mvnw(*args, offline=False, timeout=600):
    command = [str(ROOT / "mvnw.cmd") if os.name == "nt" else str(ROOT / "mvnw"), "-B"]
    if offline:
        command.append("-o")
    command.extend(args)
    if os.name == "nt":
        command = ["cmd", "/c", *command]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf8", errors="replace", timeout=timeout)


def snapshot(folder):
    result = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        result[path.relative_to(folder).as_posix()] = digest
    return result


def call(port, method, path, headers=(), body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path)
        for key, value in headers:
            conn.putheader(key, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        data = response.read().decode("utf8", "replace")
        pairs = list(response.getheaders())
        return response.status, data, pairs, pairs
    finally:
        conn.close()


def header(pairs, name):
    values = [v for k, v in pairs if k.lower() == name.lower()]
    return values


class Server:
    def __init__(self, jar, cwd, *args):
        self.log_dir = Path(tempfile.mkdtemp(prefix="hh-f04-log-"))
        self.log = self.log_dir / "server.log"
        command = [java(), "-jar", str(jar), "--server.port=0",
                   "--server.address=127.0.0.1", f"--hh.probe={PROBE}", *args]
        self.stream = open(self.log, "w", encoding="utf8")
        self.proc = subprocess.Popen(command, cwd=cwd, stdout=self.stream,
                                     stderr=subprocess.STDOUT)
        self.port = None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                break
            text = self.log.read_text("utf8", "replace")
            match = re.search(r"Tomcat started on port (\d+)", text)
            if match:
                self.port = int(match.group(1))
                break
            time.sleep(0.2)
        if self.port is None:
            tail = self.log.read_text("utf8", "replace")[-500:]
            self.close()
            raise AssertionError("server did not start: " + tail)

    def text(self):
        return self.log.read_text("utf8", "replace")

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        self.stream.close()
        shutil.rmtree(self.log_dir, ignore_errors=True)


def parse_surefire():
    report = ROOT / "platform/runtime/boot/target/surefire-reports/TEST-hh.boot.ShellTest.xml"
    if not report.is_file():
        raise AssertionError("missing surefire report")
    tree = ET.parse(report)
    suite = tree.getroot()
    cases = {}
    for case in suite.findall("testcase"):
        name = (case.get("name") or "").split("(", 1)[0]
        bad = bool(case.findall("failure") or case.findall("error") or case.findall("skipped"))
        cases[name] = "failed" if bad else "passed"
    if int(suite.get("tests", "0")) != len(cases) or int(suite.get("failures", "0")) or \
            int(suite.get("errors", "0")) or int(suite.get("skipped", "0")):
        raise AssertionError("maven test failure")
    return cases


def java_sources(module):
    base = ROOT / module
    return sorted(base.rglob("*.java")) if base.exists() else []


def boundary():
    contracts = [p for p in java_sources("contracts/src/main") if "test" not in p.parts]
    core = [p for p in java_sources("foundation/java/core/src/main")]
    observability = [p for p in java_sources("foundation/java/observability/src/main")]
    boot = [p for p in java_sources("platform/runtime/boot/src/main")]
    if not (contracts and core and observability and boot):
        raise AssertionError("empty module source")
    for path in contracts + core:
        imports = [line.strip() for line in path.read_text("utf8").splitlines()
                   if line.strip().startswith("import hh.")]
        if imports:
            raise AssertionError(f"unexpected internal import {path}: {imports}")
    allowed_observability = {"import hh.contracts.", "import hh.core."}
    for path in observability:
        imports = [line.strip() for line in path.read_text("utf8").splitlines()
                   if line.strip().startswith("import hh.")]
        if not set(imports) <= allowed_observability:
            raise AssertionError(f"unexpected observability import {path}: {imports}")
    allowed_boot = ("import hh.contracts.", "import hh.core.", "import hh.observability.")
    mains = []
    for path in boot:
        lines = [line.strip() for line in path.read_text("utf8").splitlines()]
        for line in lines:
            if line.startswith("import hh.") and not line.startswith(allowed_boot):
                raise AssertionError(f"private module import {path}: {line}")
            if line.startswith("package hh.") and not line.startswith("package hh.boot"):
                raise AssertionError(f"boot package {path}: {line}")
        if any("static void main(" in line for line in lines):
            mains.append(path.name)
    if mains != ["Bootstrap.java"]:
        raise AssertionError(f"entry points {mains}")
    with zipfile.ZipFile(JAR) as jar:
        names = set(jar.namelist())
    classes = sorted(n for n in names if n.startswith("BOOT-INF/classes/hh/") and n.endswith(".class"))
    if not classes or any(not n.startswith("BOOT-INF/classes/hh/boot/") for n in classes):
        raise AssertionError(f"unexpected boot classes {classes}")
    nested = sorted(Path(n).name for n in names
                    if n.startswith("BOOT-INF/lib/hh-") and n.endswith(".jar"))
    expected = ["hh-contracts-0.1.0.jar", "hh-core-0.1.0.jar", "hh-observability-starter-0.1.0.jar"]
    if nested != expected:
        raise AssertionError(f"nested modules {nested}")
    if not names & {"org/springframework/boot/loader/launch/JarLauncher.class"}:
        raise AssertionError("no executable launcher")


def run(context):
    if context.get("root") != ROOT:
        raise AssertionError("invalid root")
    groups = {name: {} for name in ("AC01", "AC02", "AC03", "EC331")}
    build = mvnw("verify")
    if build.returncode != 0 or not JAR.is_file():
        raise AssertionError("mvnw verify failed: " + build.stdout[-800:] + build.stderr[-800:])
    groups["AC01"]["maven_verify"] = "passed"
    surefire = parse_surefire()
    required_tests = {
        "AC01_probes": ("AC01", "maven_ac01_probes"),
        "AC02_dependency": ("AC02", "maven_ac02_dependency"),
        "AC02_access": ("AC02", "maven_ac02_access"),
        "AC03_failure": ("AC03", "maven_ac03_failure"),
        "EC331_capacity": ("EC331", "maven_ec331_capacity"),
        "EC331_saturation": ("EC331", "maven_ec331_saturation"),
        "EC331_timeoutAndContext": ("EC331", "maven_ec331_timeout_context"),
    }
    for test, (group, name) in required_tests.items():
        if surefire.get(test) != "passed":
            raise AssertionError(f"missing maven case {test}")
        groups[group][name] = "passed"

    effective = mvnw("help:effective-pom", "-Doutput=build/java/target/effective-pom.xml", offline=True)
    if effective.returncode != 0 or not POM.is_file():
        raise AssertionError("effective pom failed")
    ns = {"m": "http://maven.apache.org/POM/4.0.0"}
    pom = ET.parse(POM).getroot()
    projects = pom.findall("m:project", ns)
    if len(projects) != 5 or projects[0].findtext("m:parent/m:version", namespaces=ns) != "3.5.13":
        raise AssertionError("effective pom projects")
    if projects[0].findtext("m:properties/m:java.version", namespaces=ns) != "21":
        raise AssertionError("effective pom java version")
    versions = {e.text for e in pom.findall(".//m:plugin/m:version", ns) if e.text}
    for needed in ("3.14.1", "3.5.5", "3.5.13"):
        if needed not in versions:
            raise AssertionError(f"plugin version missing {needed}")
    groups["AC01"]["build_record"] = "passed"

    boundary()
    groups["AC01"]["jar_boundary"] = "passed"
    digest = hashlib.sha256(JAR.read_bytes()).hexdigest()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        copied = root / "hh-server.jar"
        shutil.copy2(JAR, copied)
        initial = snapshot(root)
        server = Server(copied, root)
        try:
            ok_bodies = {}
            for path, key, expected in (("/v1/health/live", "status", "UP"),
                                        ("/v1/health/ready", "status", "READY")):
                status, body, pairs, _ = call(server.port, "GET", path, [
                    ("X-Probe-Ref", PROBE), ("Authorization", f"Bearer {FAKE}")])
                parsed = json.loads(body)
                if status != 200 or parsed != {key: expected, "request_id": parsed["request_id"]}:
                    raise AssertionError(f"probe {path}: {status} {body}")
                ids = header(pairs, "X-Request-Id")
                traces = header(pairs, "X-Trace-Id")
                if ids != [parsed["request_id"]] or len(traces) != 1:
                    raise AssertionError(f"headers {path}")
                if header(pairs, "Cache-Control") != ["no-store"]:
                    raise AssertionError("cache header")
                ok_bodies[path] = (parsed, traces[0])
            status, body, pairs, _ = call(server.port, "GET", "/v1/version", [
                ("X-Probe-Ref", PROBE), ("Authorization", f"Bearer {FAKE}")])
            version = json.loads(body)
            if status != 200 or version.get("version") != "0.1.0" or version.get("digest") != digest:
                raise AssertionError(f"version {status} {body} digest={digest}")
            if header(pairs, "X-Request-Id") != [version["request_id"]]:
                raise AssertionError("version header")
            log = server.text()
            for path, (parsed, trace) in ok_bodies.items():
                if not any(parsed["request_id"] in line and trace in line and "result=OK" in line
                           and "module=boot" in line and "durationUs=" in line
                           for line in log.splitlines()):
                    raise AssertionError(f"log correlation {path}")
            if not any(version["request_id"] in line and "result=OK" in line
                       for line in log.splitlines()):
                raise AssertionError("version log")
            groups["AC01"]["standalone_probes"] = "passed"
            groups["AC01"]["version_digest"] = "passed"

            # AC02 rejections, stable codes, rerun and fixture immutability
            before_reject = snapshot(root)
            invalid_cases = [
                ("query", "GET", "/v1/health/live?token=" + FAKE, [("X-Probe-Ref", PROBE)], None, 400, "INVALID_INPUT"),
                ("method", "POST", "/v1/health/live", [("X-Probe-Ref", PROBE)], b"{}", 400, "INVALID_INPUT"),
                ("missing-probe", "GET", "/v1/health/live", [], None, 403, "DENIED"),
                ("wrong-probe", "GET", "/v1/health/live", [("X-Probe-Ref", "wrong-value")], None, 403, "DENIED"),
                ("duplicate-probe", "GET", "/v1/health/live", [("X-Probe-Ref", PROBE), ("X-Probe-Ref", PROBE)], None, 403, "DENIED"),
                ("unknown-path", "GET", "/v1/unknown", [("X-Probe-Ref", PROBE)], None, 404, "NOT_VISIBLE"),
            ]
            for name, method, path, headers, payload, want_status, want_code in invalid_cases:
                status, body, pairs, _ = call(server.port, method, path, headers, payload)
                parsed = json.loads(body)
                if status != want_status or parsed.get("code") != want_code or \
                        set(parsed) != {"code", "request_id", "message", "retryable"} or \
                        parsed.get("message") != want_code or parsed.get("retryable") is not False:
                    raise AssertionError(f"invalid {name}: {status} {body}")
                text = body + server.text()
                for secret in (PROBE, FAKE, "Exception", "at hh."):
                    if secret in text:
                        raise AssertionError(f"leak {name}: {secret}")
                groups["AC02"].setdefault("reject_codes", "passed")
            # rerun identical invalid input: same stable code, distinct request id, no writes
            def repeat():
                status, body, pairs, _ = call(server.port, "GET", "/v1/health/live?token=fixture",
                                              [("X-Probe-Ref", PROBE)])
                parsed = json.loads(body)
                if status != 400 or parsed.get("code") != "INVALID_INPUT":
                    raise AssertionError("repeat code")
                return parsed["request_id"], header(pairs, "X-Trace-Id")[0]
            first_id, first_trace = repeat()
            second_id, _ = repeat()
            if first_id == second_id or snapshot(root) != before_reject or before_reject != initial:
                raise AssertionError("rerun or fixture writes")
            # AC03 failed request localized by trace with reason and redacted logs
            lines = [line for line in server.text().splitlines() if first_trace in line]
            if len(lines) != 1 or first_id not in lines[0] or "result=INVALID_INPUT" not in lines[0] \
                    or "module=boot" not in lines[0]:
                raise AssertionError(f"trace correlation {lines}")
            full = server.text()
            for secret in (PROBE, FAKE, "Bearer", "Exception", "at hh.", "fixture-probe"):
                if secret in full:
                    raise AssertionError(f"log leak {secret}")
            groups["AC02"]["reject_rerun"] = "passed"
            groups["AC03"]["trace_failure"] = "passed"
            groups["AC03"]["log_redaction"] = "passed"
            if snapshot(root) != initial:
                raise AssertionError("fixture changed")
            groups["AC02"]["empty_fixture"] = "passed"
        finally:
            server.close()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        copied = root / "hh-server.jar"
        shutil.copy2(JAR, copied)
        server = Server(copied, root, "--hh.dependency-ready=false")
        try:
            status, body, pairs, _ = call(server.port, "GET", "/v1/health/ready", [("X-Probe-Ref", PROBE)])
            parsed = json.loads(body)
            if status != 503 or parsed.get("code") != "UNAVAILABLE" or parsed.get("retryable") is not True:
                raise AssertionError(f"not ready {status} {body}")
            status, body, _, _ = call(server.port, "GET", "/v1/health/live", [("X-Probe-Ref", PROBE)])
            if status != 200 or json.loads(body).get("status") != "UP":
                raise AssertionError(f"live affected {status} {body}")
            status, body, _, _ = call(server.port, "GET", "/v1/version", [("X-Probe-Ref", PROBE)])
            if status != 200:
                raise AssertionError(f"version affected {status}")
            groups["AC02"]["dependency_not_ready"] = "passed"
        finally:
            server.close()
    return groups


if __name__ == "__main__":
    print(json.dumps(run({"root": ROOT})))