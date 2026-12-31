#!/usr/bin/env python3
"""K07 实现独立迁移步骤：版本化 Job 执行 Flyway、历史表校验、单写互斥、失败阻断与权限边界。"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
JOB_YAML = ROOT / "engineering/k8s/migrations/job.yaml"
RUNNER_SRC = ROOT / "engineering/k8s/migrations/runner/Main.java"
SCRIPTS_DIR = ROOT / "engineering/k8s/migrations/scripts"
HH_DB_JAR = ROOT / "foundation/java/database/target/hh-database-0.1.0.jar"

NS = "hh-test"
NODE = "k8s-node01"
ALLOWED_IMAGE = "hh-framework/hh-server:0.1.0-k04-c67cb6de2751"
POSTGRES_IMAGE = "docker.m.daocloud.io/library/postgres:16"
CONTRACT_CM = "hh-migration-contract"
TEMPLATE_CM = "hh-migration-job-template"
GOOD_CM = "hh-k07-migrations-good"
BAD_CM = "hh-k07-migrations-bad"
TAMPER_CM = "hh-k07-migrations-tamper"
RUNTIME_PVC = "hh-k07-runtime"
RUNTIME_PV = "hh-k07-runtime-pv"
RUNTIME_DIR = "/var/lib/hh-framework/hh-test/migrator-runtime"
UPLOAD_POD = "hh-k07-runtime-upload"
SCHEMA_DEMO = "hh_k07_demo"
SCHEMA_CONCURRENT = "hh_k07_concurrent"
SCHEMA_BADCOPY = "hh_k07_badcopy"
SCHEMA_TIMEOUT = "hh_k07_timeout"
MIGRATOR_SECRET = "hh-db-migrator"
RUNTIME_SECRET = "hh-db-runtime"
RECEIPT_MARKER = "HH_MIGRATION_RECEIPT "
REQUIRED_RECEIPT_FIELDS = ["task", "status", "schema", "requestedVersion", "currentVersion", "applied",
                           "historyRows", "history", "failedVersion", "errorCode", "deadlineSeconds"]
PLACEHOLDERS = ["__JOB_NAME__", "__SCHEMA__", "__TARGET__", "__LOCATIONS__", "__DEADLINE_SECONDS__",
                "__SECRET_NAME__", "__RUNTIME_PVC__", "__MIGRATIONS_CM__"]
M2_DEPS = [
    "org/postgresql/postgresql/42.7.10/postgresql-42.7.10.jar",
    "org/flywaydb/flyway-core/11.7.2/flyway-core-11.7.2.jar",
    "org/flywaydb/flyway-database-postgresql/11.7.2/flyway-database-postgresql-11.7.2.jar",
    "com/fasterxml/jackson/dataformat/jackson-dataformat-toml/2.21.2/jackson-dataformat-toml-2.21.2.jar",
    "com/fasterxml/jackson/core/jackson-databind/2.21.2/jackson-databind-2.21.2.jar",
    "com/fasterxml/jackson/core/jackson-core/2.21.2/jackson-core-2.21.2.jar",
    "com/fasterxml/jackson/datatype/jackson-datatype-jsr310/2.21.2/jackson-datatype-jsr310-2.21.2.jar",
    "com/fasterxml/jackson/core/jackson-annotations/2.21/jackson-annotations-2.21.jar",
]
suites = {"AC01": {}, "AC02": {}}
errors_out = []
TEST_JOBS = []
TEST_PODS = []
TEST_PVCS = []
TEST_PVS = []


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def log(msg):
    print(f"[k07] {msg}", file=sys.stderr, flush=True)


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), shutil.which("kubectl"),
              r"C:\Users\mlike\.local\bin\kubectl.exe", "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return str(c)
    return "kubectl"


def find_javac():
    for base in [os.environ.get("HH_JAVA_HOME"), os.environ.get("JAVA_HOME"), r"E:\Programs\jdk-21"]:
        if base:
            exe = Path(base) / "bin" / ("javac.exe" if os.name == "nt" else "javac")
            if exe.is_file():
                return str(exe)
    raise RuntimeError("javac not found for JDK 21")


class Kube:
    def __init__(self, handoff: str, kubectl: str):
        self.kubeconfig = str(Path(handoff) / "kubeconfig.yaml")
        self.kubectl = kubectl

    def run(self, args, timeout=60, input_text=None, input_bytes=None, request_timeout="20s"):
        cmd = [self.kubectl, "--kubeconfig", self.kubeconfig, f"--request-timeout={request_timeout}"] + args
        if input_text is not None or input_bytes is not None:
            data = input_bytes if input_bytes is not None else input_text.encode("utf-8")
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, input=data)
            return subprocess.CompletedProcess(p.args, p.returncode,
                                               p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"))
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)

    def json(self, args, timeout=60):
        p = self.run(args + ["-o", "json"], timeout=timeout)
        if p.returncode != 0:
            raise RuntimeError(((p.stderr or p.stdout) or "")[-300:])
        return json.loads(p.stdout)


def apply_obj(kube, obj, mode="apply"):
    return kube.run([mode, "-f", "-"], input_text=json.dumps(obj, ensure_ascii=False))


def wait_until(fn, timeout, interval=1.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = fn()
            if value:
                return value
        except Exception:
            pass
        time.sleep(interval)
    return None


def delete_k8s(kube, kind, name, namespace=None, timeout=40):
    args = ["delete", kind, name, "--ignore-not-found=true", f"--timeout={timeout}s"]
    if namespace:
        args += ["-n", namespace]
    try:
        return kube.run(args, timeout=timeout + 15, request_timeout=f"{timeout + 5}s")
    except Exception:
        return None


def wait_gone(kube, kind, name, namespace=None, timeout=30):
    def gone():
        args = ["get", kind, name] + (["-n", namespace] if namespace else [])
        return kube.run(args).returncode != 0
    return wait_until(gone, timeout, interval=1)


# ---------- contract / template / receipt validation ----------

def validate_contract(cfg):
    errs = []

    def err(code, location):
        errs.append({"code": code, "location": location})

    if not isinstance(cfg, dict) or cfg.get("schemaVersion") != "1.0" or cfg.get("task") != "K07":
        err("SCHEMA_INVALID", "root")
        return errs
    entry = cfg.get("entry") or {}
    for k in ("target", "migration_ver", "deadline"):
        if k not in entry or entry.get(k) in (None, ""):
            err("INVALID_ENTRY", "entry." + k)
    if entry.get("target") != "hh-test/hh":
        err("FOREIGN_TARGET", "entry.target")
    ver = str(entry.get("migration_ver", ""))
    if not re.match(r"^[1-9][0-9]*(\.[0-9]+)*$", ver):
        err("INVALID_ENTRY", "entry.migration_ver")
    m = re.match(r"^([1-9][0-9]*)s$", str(entry.get("deadline", "")))
    secs = int(m.group(1)) if m else None
    if secs is None or not (1 <= secs <= 600):
        err("INVALID_DEADLINE", "entry.deadline")
    mig = cfg.get("migrations") or {}
    if mig.get("scriptLocation") != "/migrations":
        err("SCHEMA_INVALID", "migrations.scriptLocation")
    if str(mig.get("goodVersion")) != ver:
        err("INVALID_ENTRY", "migrations.goodVersion")
    if mig.get("badScript") != "V2__add_k07_item_note.sql":
        err("SCHEMA_INVALID", "migrations.badScript")
    rt = cfg.get("runtime") or {}
    if rt.get("image") != ALLOWED_IMAGE:
        err("IMAGE_NOT_ALLOWED", "runtime.image")
    if rt.get("imagePullPolicy") != "Never":
        err("IMAGE_NOT_ALLOWED", "runtime.imagePullPolicy")
    if rt.get("java") != "/opt/jre/bin/java" or rt.get("mainClass") != "hh.migrate.Main" \
            or rt.get("classpath") != "/runtime/classes:/runtime/lib/*":
        err("SCHEMA_INVALID", "runtime")
    job = cfg.get("job") or {}
    if job.get("namespace") != NS:
        err("FOREIGN_TARGET", "job.namespace")
    if not str(job.get("namePrefix", "")).startswith("hh-migrate-k07-"):
        err("SCHEMA_INVALID", "job.namePrefix")
    if job.get("serviceAccount") != "hh-runtime":
        err("PRIVILEGE_ESCALATION", "job.serviceAccount")
    if job.get("restartPolicy") != "Never":
        err("JOB_POLICY_WEAK", "job.restartPolicy")
    if job.get("backoffLimit") != 0:
        err("JOB_POLICY_WEAK", "job.backoffLimit")
    ads = job.get("activeDeadlineSeconds")
    if not isinstance(ads, int) or not (1 <= ads <= 600):
        err("INVALID_DEADLINE", "job.activeDeadlineSeconds")
    elif secs is not None and ads != secs:
        err("INVALID_DEADLINE", "job.activeDeadlineSeconds")
    if job.get("lock") != "flyway-postgres-advisory-lock":
        err("MUTEX_MISSING", "job.lock")
    priv = cfg.get("privileges") or {}
    if priv.get("migratorSecret") != MIGRATOR_SECRET or priv.get("runtimeSecret") != RUNTIME_SECRET:
        err("PRIVILEGE_ESCALATION", "privileges")
    if priv.get("runtimeCanMigrate") is not False:
        err("PRIVILEGE_ESCALATION", "privileges.runtimeCanMigrate")
    rc = cfg.get("receipt") or {}
    if rc.get("marker") != RECEIPT_MARKER:
        err("RECEIPT_CONTRACT_INVALID", "receipt.marker")
    if any(f not in (rc.get("requiredFields") or []) for f in REQUIRED_RECEIPT_FIELDS):
        err("RECEIPT_CONTRACT_INVALID", "receipt.requiredFields")
    rg = cfg.get("releaseGate") or {}
    if rg.get("allowOnlyStatus") != "succeeded" or rg.get("requireCurrentVersionEqualsRequested") is not True \
            or rg.get("requireHistoryAllSuccess") is not True or rg.get("onFailure") != "block-switch":
        err("RELEASE_GATE_UNSAFE", "releaseGate")
    return errs


def validate_template(tpl_text):
    errs = []
    for p in PLACEHOLDERS:
        if p not in tpl_text:
            errs.append({"code": "TEMPLATE_PLACEHOLDER_MISSING", "location": p})
    try:
        obj = json.loads(tpl_text)
    except Exception:
        errs.append({"code": "TEMPLATE_INVALID_JSON", "location": "job.json"})
        return errs
    if obj.get("kind") != "Job":
        errs.append({"code": "TEMPLATE_INVALID", "location": "kind"})
    spec = obj.get("spec") or {}
    if spec.get("backoffLimit") != 0:
        errs.append({"code": "JOB_POLICY_WEAK", "location": "spec.backoffLimit"})
    if "__DEADLINE_SECONDS__" not in json.dumps(spec.get("activeDeadlineSeconds")):
        errs.append({"code": "TEMPLATE_INVALID", "location": "spec.activeDeadlineSeconds"})
    pod = ((spec.get("template") or {}).get("spec") or {})
    if pod.get("serviceAccountName") != "hh-runtime" or pod.get("automountServiceAccountToken") is not False:
        errs.append({"code": "PRIVILEGE_ESCALATION", "location": "spec.template.spec.serviceAccountName"})
    return errs


def norm_version(v):
    if v is None:
        return ()
    parts = [int(x) for x in str(v).replace("_", ".").split(".") if x.isdigit()]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def validate_history(receipt):
    hist = receipt.get("history")
    if not isinstance(hist, list):
        return ["HISTORY_MISSING"]
    codes = []
    if receipt.get("historyRows") != len(hist):
        codes.append("HISTORY_COUNT_MISMATCH")
    seen = set()
    last_rank = 0
    for row in hist:
        version = row.get("version")
        if row.get("success") is not True:
            codes.append("HISTORY_ROW_NOT_SUCCESS")
        if version in (None, ""):
            codes.append("HISTORY_VERSION_MISSING")
        elif version in seen:
            codes.append("HISTORY_DUPLICATE_VERSION")
        seen.add(version)
        if not isinstance(row.get("checksum"), int):
            codes.append("HISTORY_CHECKSUM_MISSING")
        rank = row.get("installedRank")
        if not isinstance(rank, int) or rank <= last_rank:
            codes.append("HISTORY_RANK_INVALID")
        else:
            last_rank = rank
        if not str(row.get("script", "")).endswith(".sql"):
            codes.append("HISTORY_SCRIPT_MISSING")
    return codes


def release_gate(receipt):
    if not isinstance(receipt, dict):
        return {"allowed": False, "code": "RECEIPT_MISSING_BLOCKS_SWITCH", "reasons": ["RECEIPT_MISSING"]}
    reasons = []
    if receipt.get("status") != "succeeded":
        reasons.append("MIGRATION_NOT_SUCCEEDED")
    if receipt.get("errorCode") != "OK":
        reasons.append("ERROR_CODE_NOT_OK")
    if receipt.get("failedVersion") is not None:
        reasons.append("FAILED_VERSION_PRESENT")
    requested = receipt.get("requestedVersion")
    current = receipt.get("currentVersion")
    if current is None:
        reasons.append("CURRENT_VERSION_MISSING")
    elif str(requested) not in ("latest", "None") and norm_version(current) != norm_version(requested):
        reasons.append("CURRENT_VERSION_MISMATCH")
    hist = receipt.get("history") or []
    if any(row.get("success") is not True for row in hist):
        reasons.append("HISTORY_NOT_ALL_SUCCESS")
    if receipt.get("historyRows") != len(hist):
        reasons.append("HISTORY_COUNT_MISMATCH")
    return {"allowed": not reasons, "code": "ALLOW_SWITCH" if not reasons else "MIGRATION_NOT_VERIFIED_BLOCKS_SWITCH",
            "reasons": reasons, "requestedVersion": requested, "currentVersion": current}


def parse_receipt(logs_text):
    receipt = None
    for line in (logs_text or "").splitlines():
        text = line.strip()
        if text.startswith(RECEIPT_MARKER):
            try:
                receipt = json.loads(text[len(RECEIPT_MARKER):])
            except Exception:
                pass
    return receipt


def history_sig(receipt):
    return [(row.get("version"), row.get("script"), row.get("checksum"), row.get("success"))
            for row in ((receipt or {}).get("history") or [])]


# ---------- database / cluster helpers ----------

def psql_owner(kube, sql, timeout=60):
    return kube.run(["exec", "-n", NS, "deploy/postgres", "-c", "postgres", "--", "psql", "-U", "hh_owner", "-d", "hh",
                     "-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", sql], timeout=timeout)


def drop_k07_schemas(kube):
    p = psql_owner(kube, "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'hh_k07_%' ORDER BY 1;")
    names = [x.strip() for x in p.stdout.splitlines() if x.strip() and re.match(r"^hh_k07_[a-z0-9_]+$", x.strip())]
    for name in names:
        psql_owner(kube, f'DROP SCHEMA IF EXISTS "{name}" CASCADE;')
    return names


def create_schema(kube, schema):
    p1 = psql_owner(kube, f'DROP SCHEMA IF EXISTS "{schema}" CASCADE;')
    p2 = psql_owner(kube, f'CREATE SCHEMA "{schema}" AUTHORIZATION hh_migrator; '
                          f'GRANT USAGE ON SCHEMA "{schema}" TO hh_app; '
                          f'ALTER DEFAULT PRIVILEGES FOR ROLE hh_migrator IN SCHEMA "{schema}" GRANT SELECT ON TABLES TO hh_app;')
    if p1.returncode != 0 or p2.returncode != 0:
        raise RuntimeError("schema setup failed: " + (p2.stderr or p1.stderr)[-300:])


def make_pv(name, pvc_name, size, host_path, component):
    return {
        "apiVersion": "v1", "kind": "PersistentVolume",
        "metadata": {"name": name, "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                                "hh-framework/owner": "platform",
                                                "hh.local/component": component}},
        "spec": {"capacity": {"storage": size}, "accessModes": ["ReadWriteOnce"],
                 "persistentVolumeReclaimPolicy": "Retain", "storageClassName": "hh-local-retain",
                 "volumeMode": "Filesystem", "hostPath": {"path": host_path, "type": "DirectoryOrCreate"},
                 "nodeAffinity": {"required": {"nodeSelectorTerms": [
                     {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "In", "values": [NODE]}]}]}},
                 "claimRef": {"namespace": NS, "name": pvc_name}},
    }


def make_pvc(name, pv_name, size, component):
    return {
        "apiVersion": "v1", "kind": "PersistentVolumeClaim",
        "metadata": {"name": name, "namespace": NS,
                     "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                "hh-framework/owner": "platform", "hh.local/component": component}},
        "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "hh-local-retain", "volumeName": pv_name,
                 "resources": {"requests": {"storage": size}}},
    }


def build_runtime_tar():
    work = Path(tempfile.mkdtemp(prefix="hh-k07-build-"))
    try:
        classes = work / "classes"
        classes.mkdir()
        m2 = Path(os.environ.get("USERPROFILE") or Path.home()) / ".m2/repository"
        jars = [str(HH_DB_JAR)] + [str(m2 / rel) for rel in M2_DEPS]
        missing = [j for j in jars if not Path(j).is_file()]
        if missing:
            raise RuntimeError("missing runtime jars: " + ",".join(Path(m).name for m in missing))
        javac = find_javac()
        cp = os.pathsep.join(jars)
        proc = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(classes), "-cp", cp, str(RUNNER_SRC)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if proc.returncode != 0:
            raise RuntimeError("javac failed: " + (proc.stderr or proc.stdout)[-400:])
        if not (classes / "hh/migrate/Main.class").is_file():
            raise RuntimeError("Main.class missing after compile")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for f in sorted(classes.rglob("*")):
                if f.is_file():
                    rel = str(f.relative_to(classes)).replace("\\", "/")
                    tar.add(str(f), arcname="classes/" + rel)
            for jar in jars:
                tar.add(jar, arcname="lib/" + Path(jar).name)
        blob = buf.getvalue()
        return blob, {"javac": Path(javac).name, "classes": ["hh/migrate/Main.class"],
                      "jars": [Path(j).name for j in jars], "tar_sha256": hashlib.sha256(blob).hexdigest(),
                      "tar_bytes": len(blob)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def upload_pod_manifest():
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": UPLOAD_POD, "namespace": NS,
                     "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                "hh-framework/owner": "platform",
                                "hh.local/component": "k07-runtime-upload"}},
        "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": NODE},
                 "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                 "terminationGracePeriodSeconds": 1,
                 "containers": [{"name": "upload", "image": POSTGRES_IMAGE, "imagePullPolicy": "IfNotPresent",
                                 "command": ["sleep", "900"],
                                 "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                               "limits": {"cpu": "100m", "memory": "64Mi"}},
                                 "volumeMounts": [{"name": "runtime", "mountPath": "/runtime"}]}],
                 "volumes": [{"name": "runtime", "persistentVolumeClaim": {"claimName": RUNTIME_PVC}}]},
    }


def probe_pod_manifest(name, secret, script):
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": name, "namespace": NS,
                     "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                "hh-framework/owner": "platform",
                                "hh.local/component": "k07-runtime-probe"}},
        "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": NODE},
                 "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                 "terminationGracePeriodSeconds": 1,
                 "containers": [{"name": "probe", "image": POSTGRES_IMAGE, "imagePullPolicy": "IfNotPresent",
                                 "command": ["sh", "-c"], "args": [script],
                                 "envFrom": [{"secretRef": {"name": secret}}],
                                 "resources": {"requests": {"cpu": "10m", "memory": "32Mi"},
                                               "limits": {"cpu": "100m", "memory": "128Mi"}}}]},
    }


def run_probe_pod(kube, name, secret, script, timeout=90):
    delete_k8s(kube, "pod", name, NS, timeout=30)
    wait_gone(kube, "pod", name, NS, 20)
    ap = apply_obj(kube, probe_pod_manifest(name, secret, script), "create")
    TEST_PODS.append(name)
    if ap.returncode != 0:
        return {"phase": None, "logs": ap.stderr[-300:], "exit": None, "apply_exit": ap.returncode}

    def terminal():
        p = kube.json(["get", "pod", name, "-n", NS])
        phase = (p.get("status") or {}).get("phase")
        return phase if phase in ("Succeeded", "Failed") else None

    phase = wait_until(terminal, timeout)
    logs = kube.run(["logs", "-n", NS, name, "-c", "probe", "--tail=-1"], timeout=30)
    pod = kube.json(["get", "pod", name, "-n", NS])
    cs = (pod.get("status") or {}).get("containerStatuses") or []
    term = ((cs[0].get("state") or {}).get("terminated") if cs else None) or {}
    return {"phase": phase, "logs": logs.stdout or "", "exit": term.get("exitCode"), "apply_exit": ap.returncode}


def secret_identity(kube, name):
    s = kube.json(["get", "secret", name, "-n", NS])
    raw = base64.b64decode(s["data"]["DATABASE_URL"]).decode("utf-8")
    u = urlparse(raw)
    return {"user": u.username, "has_password": bool(u.password), "db": (u.path or "").lstrip("/"),
            "host": u.hostname, "port": u.port}


def render_job(tpl_text, values):
    text = tpl_text.replace('"__DEADLINE_SECONDS__"', str(int(values["DEADLINE_SECONDS"])), 1)
    for key, value in values.items():
        if key == "DEADLINE_SECONDS":
            text = text.replace("__DEADLINE_SECONDS__", str(int(value)))
            continue
        text = text.replace("__" + key + "__", str(value))
    return json.loads(text)


def job_status(kube, name):
    p = kube.run(["get", "job", name, "-n", NS, "-o", "json"])
    if p.returncode != 0:
        return None, None
    job = json.loads(p.stdout)
    status = job.get("status") or {}
    state = None
    for c in status.get("conditions") or []:
        if c.get("type") == "Complete" and c.get("status") == "True":
            state = "Complete"
        if c.get("type") == "Failed" and c.get("status") == "True":
            state = "Failed"
    return state, job


def start_job(kube, tpl_text, contract, name, schema, target, cm_name, deadline=None):
    seconds = int(deadline) if deadline else int(str(contract["entry"]["deadline"]).rstrip("s"))
    values = {"JOB_NAME": name, "SCHEMA": schema, "TARGET": target,
              "LOCATIONS": contract["migrations"]["scriptLocation"], "DEADLINE_SECONDS": seconds,
              "SECRET_NAME": contract["privileges"]["migratorSecret"], "RUNTIME_PVC": RUNTIME_PVC,
              "MIGRATIONS_CM": cm_name}
    job = render_job(tpl_text, values)
    ap = apply_obj(kube, job, "create")
    TEST_JOBS.append(name)
    return ap


def collect_job(kube, name, timeout=240):
    state = wait_until(lambda: job_status(kube, name)[0], timeout, interval=1.5)
    _, job = job_status(kube, name)
    logs = kube.run(["logs", "-n", NS, f"job/{name}", "--tail=-1"], timeout=30)
    receipt = parse_receipt(logs.stdout)
    pods = kube.json(["get", "pods", "-n", NS, "-l", f"job-name={name}"])["items"]
    pod_info = []
    for p in pods:
        cs = (p.get("status") or {}).get("containerStatuses") or []
        term = ((cs[0].get("state") or {}).get("terminated") if cs else None) or {}
        pod_info.append({"phase": (p.get("status") or {}).get("phase"),
                         "startTime": (p.get("status") or {}).get("startTime"),
                         "finishTime": (p.get("status") or {}).get("completionTime") or
                                       ((p.get("status") or {}).get("containerStatuses") or [{}])[0].get("state", {})
                                       .get("terminated", {}).get("finishedAt"),
                         "exitCode": term.get("exitCode"), "reason": term.get("reason")})
    status = (job or {}).get("status") or {}
    conds = [{"type": c.get("type"), "status": c.get("status"), "reason": c.get("reason")}
             for c in (status.get("conditions") or [])]
    return {"name": name, "state": state, "succeeded": int(status.get("succeeded") or 0),
            "failed": int(status.get("failed") or 0), "conditions": conds,
            "completionTime": status.get("completionTime"), "receipt": receipt, "pod": pod_info,
            "logs_rc": logs.returncode, "logs_tail": (logs.stdout or "")[-800:]}


def run_job(kube, tpl_text, contract, name, schema, target, cm_name, deadline=None, timeout=240):
    ap = start_job(kube, tpl_text, contract, name, schema, target, cm_name, deadline=deadline)
    if ap.returncode != 0:
        raise RuntimeError(f"job create failed {name}: {(ap.stderr or ap.stdout)[-300:]}")
    return collect_job(kube, name, timeout)


def receipt_ok_basic(receipt, schema, status, target):
    return isinstance(receipt, dict) and receipt.get("task") == "K07" and receipt.get("status") == status \
        and receipt.get("schema") == schema and str(receipt.get("requestedVersion")) == str(target) \
        and all(f in receipt for f in REQUIRED_RECEIPT_FIELDS)


def cleanup_jobs_and_pods(kube):
    for name in list(TEST_JOBS):
        delete_k8s(kube, "job", name, NS, timeout=30)
    TEST_JOBS.clear()
    for name in list(TEST_PODS):
        delete_k8s(kube, "pod", name, NS, timeout=30)
    TEST_PODS.clear()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    if not args.handoff:
        print(json.dumps({"task": "K07", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}, ensure_ascii=False))
        return 2
    kubectl = args.kubectl or find_kubectl()
    kube = Kube(args.handoff, kubectl)
    suffix = secrets.token_hex(3)
    upload_ready = False
    try:
        # ---------- prepare fixtures ----------
        log("prepare job.yaml contract/template")
        ap_yaml = kube.run(["apply", "-f", str(JOB_YAML)])
        cm_c = kube.json(["get", "configmap", CONTRACT_CM, "-n", NS])
        cm_t = kube.json(["get", "configmap", TEMPLATE_CM, "-n", NS])
        contract = json.loads(cm_c["data"]["contract.json"])
        tpl_text = cm_t["data"]["job.json"]
        c_errs = validate_contract(contract)
        t_errs = validate_template(tpl_text)
        record("AC01", "contract-and-template-valid", ap_yaml.returncode == 0 and not c_errs and not t_errs,
               {"apply_exit": ap_yaml.returncode, "contract_errors": c_errs, "template_errors": t_errs,
                "entry": contract.get("entry"), "configmaps": [CONTRACT_CM, TEMPLATE_CM]})
        if c_errs or t_errs:
            raise RuntimeError("invalid K07 contract/template")

        good_v1 = (SCRIPTS_DIR / "good/V1__create_k07_item.sql").read_text(encoding="utf-8")
        good_v2 = (SCRIPTS_DIR / "good/V2__add_k07_item_note.sql").read_text(encoding="utf-8")
        bad_v2 = (SCRIPTS_DIR / "bad/V2__add_k07_item_note.sql").read_text(encoding="utf-8")
        tamper_v1 = good_v1 + "\n-- tampered copy for checksum validation fixture\n"
        for cm_name, files in ((GOOD_CM, {"V1__create_k07_item.sql": good_v1, "V2__add_k07_item_note.sql": good_v2}),
                               (BAD_CM, {"V1__create_k07_item.sql": good_v1, "V2__add_k07_item_note.sql": bad_v2}),
                               (TAMPER_CM, {"V1__create_k07_item.sql": tamper_v1,
                                            "V2__add_k07_item_note.sql": good_v2})):
            cm = apply_obj(kube, {"apiVersion": "v1", "kind": "ConfigMap",
                                  "metadata": {"name": cm_name, "namespace": NS,
                                               "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                                          "hh-framework/owner": "platform",
                                                          "hh.local/component": "k07-migrations"}},
                                  "data": files})
            if cm.returncode != 0:
                raise RuntimeError(f"script configmap failed: {cm_name}")

        log("build and upload migrator runtime")
        blob, runtime_meta = build_runtime_tar()
        delete_k8s(kube, "pod", UPLOAD_POD, NS, timeout=20)
        delete_k8s(kube, "pvc", RUNTIME_PVC, NS, timeout=30)
        delete_k8s(kube, "pv", RUNTIME_PV, timeout=30)
        wait_gone(kube, "pvc", RUNTIME_PVC, NS, 20)
        wait_gone(kube, "pv", RUNTIME_PV, None, 20)
        pv_ap = apply_obj(kube, make_pv(RUNTIME_PV, RUNTIME_PVC, "1Gi", RUNTIME_DIR, "k07-runtime"), "create")
        TEST_PVS.append(RUNTIME_PV)
        pvc_ap = apply_obj(kube, make_pvc(RUNTIME_PVC, RUNTIME_PV, "1Gi", "k07-runtime"), "create")
        TEST_PVCS.append(RUNTIME_PVC)
        bound = wait_until(lambda: kube.json(["get", "pvc", RUNTIME_PVC, "-n", NS]).get("status", {}).get("phase") == "Bound", 40)
        up_ap = apply_obj(kube, upload_pod_manifest(), "create")
        TEST_PODS.append(UPLOAD_POD)
        upload_ready = bool(wait_until(lambda: (kube.json(["get", "pod", UPLOAD_POD, "-n", NS]).get("status") or {}).get("phase") == "Running", 60))
        up = kube.run(["exec", "-i", "-n", NS, UPLOAD_POD, "-c", "upload", "--", "sh", "-c",
                       "tar -xzf - -C /runtime && chmod -R a+rX /runtime && find /runtime -type f | wc -l && "
                       "ls /runtime/lib | wc -l && test -f /runtime/classes/hh/migrate/Main.class && echo RUNTIME_OK"],
                      input_bytes=blob, timeout=60)
        out_lines = [x.strip() for x in (up.stdout or "").splitlines() if x.strip()]
        runtime_ok = pv_ap.returncode == 0 and pvc_ap.returncode == 0 and bool(bound) and up_ap.returncode == 0 \
            and up.returncode == 0 and "RUNTIME_OK" in out_lines and len(runtime_meta["jars"]) == 9 \
            and "9" in out_lines
        record("AC01", "migrator-runtime-prepared", runtime_ok,
               {"pv_create_exit": pv_ap.returncode, "pvc_create_exit": pvc_ap.returncode, "pvc_bound": bool(bound),
                "upload_pod_running": upload_ready, "upload_exit": up.returncode, "output": out_lines[-8:],
                "meta": runtime_meta})
        if not runtime_ok:
            raise RuntimeError("migrator runtime upload failed: " + (up.stderr or "")[-200:])

        log("fresh K07 schemas")
        drop_k07_schemas(kube)
        create_schema(kube, SCHEMA_DEMO)

        # ---------- AC01 ----------
        log("demo migration job")
        res1 = run_job(kube, tpl_text, contract, f"hh-migrate-k07-demo-{suffix}", SCHEMA_DEMO, "2", GOOD_CM)
        r1 = res1["receipt"]
        ok1 = res1["state"] == "Complete" and res1["succeeded"] == 1 and receipt_ok_basic(r1, SCHEMA_DEMO, "succeeded", "2") \
            and r1.get("errorCode") == "OK" and r1.get("applied") == 2 and r1.get("historyRows") == 2 \
            and str(r1.get("currentVersion")) == "2" and r1.get("failedVersion") is None and not validate_history(r1)
        record("AC01", "migration-job-succeeded", ok1,
               {"job_state": res1["state"], "succeeded": res1["succeeded"], "failed": res1["failed"],
                "receipt": {k: r1.get(k) for k in ("status", "schema", "requestedVersion", "currentVersion", "applied",
                                                    "historyRows", "failedVersion", "errorCode", "deadlineSeconds")} if r1 else None,
                "history": history_sig(r1), "pod": res1["pod"]})
        if not ok1:
            raise RuntimeError("demo migration job did not succeed: " + json.dumps(res1.get("receipt") or res1.get("logs_tail"))[:400])

        def db_scalar(sql):
            p = psql_owner(kube, sql)
            return p.returncode, p.stdout.strip(), p.stderr.strip()[-200:]

        rc1, rows1, _ = db_scalar(f'SELECT count(*) FROM "{SCHEMA_DEMO}".hh_k07_item;')
        _, keys1, _ = db_scalar(f"SELECT coalesce(string_agg(business_key, ',' ORDER BY business_key), '') FROM \"{SCHEMA_DEMO}\".hh_k07_item;")
        _, cols1, _ = db_scalar(f"SELECT coalesce(string_agg(column_name, ',' ORDER BY ordinal_position), '') FROM information_schema.columns WHERE table_schema='{SCHEMA_DEMO}' AND table_name='hh_k07_item';")
        record("AC01", "migration-business-effect-applied",
               rc1 == 0 and rows1 == "2" and keys1 == "k07-seed-0001,k07-seed-0002" and "note" in cols1.split(","),
               {"row_count": rows1, "business_keys": keys1, "columns": cols1})

        log("rerun same version")
        res2 = run_job(kube, tpl_text, contract, f"hh-migrate-k07-repeat-{suffix}", SCHEMA_DEMO, "2", GOOD_CM)
        r2 = res2["receipt"]
        _, rows2, _ = db_scalar(f'SELECT count(*) FROM "{SCHEMA_DEMO}".hh_k07_item;')
        ok2 = res2["state"] == "Complete" and res2["succeeded"] == 1 and receipt_ok_basic(r2, SCHEMA_DEMO, "succeeded", "2") \
            and r2.get("applied") == 0 and r2.get("historyRows") == 2 and str(r2.get("currentVersion")) == "2" \
            and history_sig(r2) == history_sig(r1) and rows2 == "2" and not validate_history(r2)
        record("AC01", "same-version-rerun-not-duplicate", ok2,
               {"first_applied": r1.get("applied"), "second_applied": r2.get("applied") if r2 else None,
                "history_equal": history_sig(r2) == history_sig(r1), "row_count_after": rows2,
                "history": history_sig(r2)})

        _, hist_db, _ = db_scalar(f"SELECT coalesce(string_agg(version||':'||checksum::text||':'||success::text, ',' ORDER BY installed_rank), '') FROM \"{SCHEMA_DEMO}\".flyway_schema_history;")
        db_hist = []
        for part in [x for x in hist_db.split(",") if x]:
            v, cs, suc = part.split(":")
            db_hist.append({"version": v, "checksum": int(cs), "success": suc == "true"})
        rcpt_hist = [{"version": str(h.get("version")), "checksum": h.get("checksum"), "success": h.get("success")}
                     for h in (r2 or {}).get("history", [])]
        record("AC01", "history-table-checksum-stable",
               db_hist == rcpt_hist and len(db_hist) == 2 and [h["version"] for h in db_hist] == ["1", "2"] and all(h["success"] for h in db_hist),
               {"db_history": db_hist, "receipt_history": rcpt_hist})

        log("concurrent dual job")
        create_schema(kube, SCHEMA_CONCURRENT)
        name_a = f"hh-migrate-k07-conc-a-{suffix}"
        name_b = f"hh-migrate-k07-conc-b-{suffix}"
        ap_a = start_job(kube, tpl_text, contract, name_a, SCHEMA_CONCURRENT, "2", GOOD_CM)
        ap_b = start_job(kube, tpl_text, contract, name_b, SCHEMA_CONCURRENT, "2", GOOD_CM)
        res_a = collect_job(kube, name_a) if ap_a.returncode == 0 else None
        res_b = collect_job(kube, name_b) if ap_b.returncode == 0 else None
        ra = (res_a or {}).get("receipt")
        rb = (res_b or {}).get("receipt")
        applied = sorted([(ra or {}).get("applied"), (rb or {}).get("applied")]) if ra and rb else None
        _, rows_c, _ = db_scalar(f'SELECT count(*) FROM "{SCHEMA_CONCURRENT}".hh_k07_item;')
        conc_ok = ap_a.returncode == 0 and ap_b.returncode == 0 and res_a and res_b \
            and res_a["state"] == "Complete" and res_b["state"] == "Complete" \
            and receipt_ok_basic(ra, SCHEMA_CONCURRENT, "succeeded", "2") and receipt_ok_basic(rb, SCHEMA_CONCURRENT, "succeeded", "2") \
            and applied == [0, 2] and rows_c == "2" and ra.get("historyRows") == 2 and rb.get("historyRows") == 2 \
            and not validate_history(ra) and not validate_history(rb)
        record("AC01", "concurrent-dual-job-single-migration", bool(conc_ok),
               {"applied_by_job": {"a": (ra or {}).get("applied"), "b": (rb or {}).get("applied")},
                "states": {"a": (res_a or {}).get("state"), "b": (res_b or {}).get("state")},
                "history_rows": [ra.get("historyRows") if ra else None, rb.get("historyRows") if rb else None],
                "row_count": rows_c,
                "pod_start": {"a": ((res_a or {}).get("pod") or [{}])[0].get("startTime"),
                              "b": ((res_b or {}).get("pod") or [{}])[0].get("startTime")},
                "duration_ms": {"a": (ra or {}).get("durationMs"), "b": (rb or {}).get("durationMs")}})

        log("identity separation and runtime privilege denial")
        mig_id = secret_identity(kube, MIGRATOR_SECRET)
        run_id = secret_identity(kube, RUNTIME_SECRET)
        _, role_rows, _ = db_scalar("SELECT string_agg(rolname||':'||rolsuper::text||':'||rolcreaterole::text||':'||rolcreatedb::text, ',' ORDER BY rolname) FROM pg_roles WHERE rolname IN ('hh_migrator','hh_app');")
        _, priv_rows, _ = db_scalar("SELECT 'app_public_create='||has_schema_privilege('hh_app','public','CREATE')||',mig_public_create='||has_schema_privilege('hh_migrator','public','CREATE')||',mig_owns_demo='||pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='" + SCHEMA_DEMO + "';")
        ident_ok = mig_id["user"] == "hh_migrator" and run_id["user"] == "hh_app" and mig_id["user"] != run_id["user"] \
            and mig_id["has_password"] and run_id["has_password"] and "hh_migrator:false:false:false" in role_rows \
            and "hh_app:false:false:false" in role_rows and "app_public_create=false" in priv_rows \
            and "mig_public_create=true" in priv_rows
        record("AC01", "migrator-and-runtime-identities-separate", ident_ok,
               {"migrator_user": mig_id["user"], "runtime_user": run_id["user"], "same_db": mig_id["db"] == run_id["db"],
                "role_attributes": role_rows, "schema_privileges": priv_rows})

        denied_tbl = "hh_k07_denied_" + suffix
        deny_script = (
            'set +e\n'
            'psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "CREATE TABLE public.' + denied_tbl + '(id int)" > /tmp/k07_create.log 2>&1; echo "CREATE_EXIT=$?"\n'
            'psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "ALTER TABLE ' + SCHEMA_DEMO + '.hh_k07_item ADD COLUMN illegal_runtime_column int" > /tmp/k07_alter.log 2>&1; echo "ALTER_EXIT=$?"\n'
            'cat /tmp/k07_create.log /tmp/k07_alter.log\n'
            'exit 0\n')
        deny = run_probe_pod(kube, f"hh-k07-runtime-deny-{suffix}", RUNTIME_SECRET, deny_script, timeout=90)
        dlogs = deny["logs"]
        _, bad_col, _ = db_scalar(f"SELECT count(*) FROM information_schema.columns WHERE table_schema='{SCHEMA_DEMO}' AND table_name='hh_k07_item' AND column_name='illegal_runtime_column';")
        _, denied_exists, _ = db_scalar(f"SELECT to_regclass('public.{denied_tbl}') IS NULL;")
        deny_ok = deny["phase"] == "Succeeded" and "CREATE_EXIT=1" in dlogs and "ALTER_EXIT=1" in dlogs \
            and "permission denied" in dlogs.lower() and "must be owner of table" in dlogs.lower() \
            and bad_col == "0" and denied_exists == "t"
        record("AC01", "runtime-role-has-no-migration-privileges", deny_ok,
               {"phase": deny["phase"], "exit": deny["exit"], "marker_create": "CREATE_EXIT=1" in dlogs,
                "marker_alter": "ALTER_EXIT=1" in dlogs, "permission_denied": "permission denied" in dlogs.lower(),
                "must_be_owner": "must be owner of table" in dlogs.lower(),
                "illegal_column_count": bad_col, "denied_table_absent": denied_exists == "t"})

        # ---------- AC02 ----------
        log("bad copy migration")
        create_schema(kube, SCHEMA_BADCOPY)
        v1res = run_job(kube, tpl_text, contract, f"hh-migrate-k07-badcopy-v1-{suffix}", SCHEMA_BADCOPY, "1", GOOD_CM)
        rv1 = v1res["receipt"]
        badres = run_job(kube, tpl_text, contract, f"hh-migrate-k07-badcopy-bad-{suffix}", SCHEMA_BADCOPY, "2", BAD_CM)
        rb1 = badres["receipt"]
        bad_ok = v1res["state"] == "Complete" and receipt_ok_basic(rv1, SCHEMA_BADCOPY, "succeeded", "1") and rv1.get("applied") == 1 \
            and badres["state"] == "Failed" and badres["failed"] >= 1 and receipt_ok_basic(rb1, SCHEMA_BADCOPY, "failed", "2") \
            and rb1.get("errorCode") == "MIGRATION_FAILED" and str(rb1.get("failedVersion")) == "2" \
            and rb1.get("applied") == 0 and rb1.get("historyRows") == 1 and str(rb1.get("currentVersion")) == "1" \
            and any(pp.get("exitCode") == 1 for pp in badres["pod"])
        record("AC02", "bad-migration-job-failed", bad_ok,
               {"v1_state": v1res["state"], "v1_applied": rv1.get("applied") if rv1 else None,
                "bad_state": badres["state"], "bad_failed": badres["failed"],
                "conditions": badres["conditions"], "pod_exit": [pp.get("exitCode") for pp in badres["pod"]],
                "receipt": {k: rb1.get(k) for k in ("status", "schema", "requestedVersion", "currentVersion", "applied",
                                                    "historyRows", "failedVersion", "errorCode", "error")} if rb1 else None})

        _, bad_cols, _ = db_scalar(f"SELECT coalesce(string_agg(column_name, ',' ORDER BY ordinal_position), '') FROM information_schema.columns WHERE table_schema='{SCHEMA_BADCOPY}' AND table_name='hh_k07_item';")
        _, bad_rows, _ = db_scalar(f'SELECT count(*) FROM "{SCHEMA_BADCOPY}".hh_k07_item;')
        _, bad_hist, _ = db_scalar(f"SELECT coalesce(string_agg(version||':'||success::text, ',' ORDER BY installed_rank), '') FROM \"{SCHEMA_BADCOPY}\".flyway_schema_history;")
        rollback_ok = bad_cols == "id,business_key,payload" and bad_rows == "1" and bad_hist == "1:true"
        record("AC02", "bad-migration-rolled-back-no-partial", rollback_ok,
               {"columns": bad_cols, "row_count": bad_rows, "history": bad_hist})

        gate_bad = release_gate(rb1)
        gate_good = release_gate(r1)
        record("AC02", "release-gate-blocks-failed-switch",
               gate_bad["allowed"] is False and gate_bad["code"] == "MIGRATION_NOT_VERIFIED_BLOCKS_SWITCH"
               and gate_good["allowed"] is True and gate_good["code"] == "ALLOW_SWITCH",
               {"failed_receipt_gate": gate_bad, "succeeded_receipt_gate": gate_good})

        log("original instance readable after bad copy")
        read_script = (
            'COUNT=$(psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -At -c "SELECT count(*) FROM ' + SCHEMA_DEMO + '.hh_k07_item")\n'
            'COLS=$(psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -At -c "SELECT string_agg(column_name, \',\' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema=\'' + SCHEMA_DEMO + '\' AND table_name=\'hh_k07_item\'")\n'
            'echo "COUNT=$COUNT"\n'
            'echo "COLS=$COLS"\n')
        read = run_probe_pod(kube, f"hh-k07-runtime-read-{suffix}", RUNTIME_SECRET, read_script, timeout=90)
        rlogs = read["logs"]
        count_ok = "COUNT=2" in rlogs
        cols_ok = "COLS=id,business_key,payload,note" in rlogs
        _, demo_hist_after, _ = db_scalar(f"SELECT coalesce(string_agg(version||':'||success::text, ',' ORDER BY installed_rank), '') FROM \"{SCHEMA_DEMO}\".flyway_schema_history;")
        record("AC02", "original-instance-readable-after-bad-copy",
               read["phase"] == "Succeeded" and count_ok and cols_ok and demo_hist_after == "1:true,2:true",
               {"phase": read["phase"], "exit": read["exit"], "COUNT=2": count_ok, "expected_columns": cols_ok,
                "demo_history": demo_hist_after, "probe_logs_tail": rlogs[-300:]})

        log("checksum mismatch blocked")
        _, hist_before_tamper, _ = db_scalar(f"SELECT coalesce(string_agg(version||':'||checksum::text||':'||success::text, ',' ORDER BY installed_rank), '') FROM \"{SCHEMA_DEMO}\".flyway_schema_history;")
        tamres = run_job(kube, tpl_text, contract, f"hh-migrate-k07-tamper-{suffix}", SCHEMA_DEMO, "2", TAMPER_CM)
        rt1 = tamres["receipt"]
        _, hist_after_tamper, _ = db_scalar(f"SELECT coalesce(string_agg(version||':'||checksum::text||':'||success::text, ',' ORDER BY installed_rank), '') FROM \"{SCHEMA_DEMO}\".flyway_schema_history;")
        tamper_ok = tamres["state"] == "Failed" and receipt_ok_basic(rt1, SCHEMA_DEMO, "failed", "2") \
            and rt1.get("errorCode") == "CHECKSUM_MISMATCH" and str(rt1.get("failedVersion")) == "1" \
            and rt1.get("historyRows") == 2 and hist_before_tamper == hist_after_tamper \
            and release_gate(rt1)["allowed"] is False
        record("AC02", "checksum-mismatch-blocked", tamper_ok,
               {"state": tamres["state"], "receipt": {k: rt1.get(k) for k in ("status", "errorCode", "failedVersion", "currentVersion", "historyRows", "error")} if rt1 else None,
                "history_unchanged": hist_before_tamper == hist_after_tamper,
                "gate_allowed": release_gate(rt1)["allowed"] if rt1 else None})

        # static negative fixtures
        negatives = []
        c_missing = copy.deepcopy(contract); c_missing["entry"].pop("deadline", None)
        negatives.append(("missing_deadline", "INVALID_ENTRY", validate_contract(c_missing)))
        c_target = copy.deepcopy(contract); c_target["entry"]["target"] = "hh-test/other"
        negatives.append(("foreign_target", "FOREIGN_TARGET", validate_contract(c_target)))
        c_deadline = copy.deepcopy(contract); c_deadline["entry"]["deadline"] = "9999s"
        negatives.append(("deadline_out_of_range", "INVALID_DEADLINE", validate_contract(c_deadline)))
        c_priv = copy.deepcopy(contract); c_priv["privileges"]["runtimeCanMigrate"] = True
        negatives.append(("runtime_migrate_flag", "PRIVILEGE_ESCALATION", validate_contract(c_priv)))
        c_gate = copy.deepcopy(contract); c_gate["releaseGate"]["onFailure"] = "continue"
        negatives.append(("release_gate_continue", "RELEASE_GATE_UNSAFE", validate_contract(c_gate)))
        negatives.append(("template_missing_placeholder", "TEMPLATE_PLACEHOLDER_MISSING",
                          validate_template(tpl_text.replace("__SCHEMA__", "MISSING"))))
        neg_detail = {name: {"expected": exp, "codes": sorted({e["code"] for e in errs})} for name, exp, errs in negatives}
        record("AC02", "contract-negative-rejected",
               all(exp in {e["code"] for e in errs} for _, exp, errs in negatives), neg_detail)

        fake_hist = {"historyRows": 3, "history": [
            {"installedRank": 1, "version": "1", "script": "V1__a.sql", "checksum": 123, "success": True},
            {"installedRank": 2, "version": "1", "script": "V1__a.sql", "checksum": None, "success": False},
            {"installedRank": 2, "version": "2", "script": "V2__b.sql", "checksum": 456, "success": True}]}
        hist_codes = sorted(set(validate_history(fake_hist)))
        record("AC02", "history-validation-rejects-tampered",
               {"HISTORY_ROW_NOT_SUCCESS", "HISTORY_DUPLICATE_VERSION", "HISTORY_CHECKSUM_MISSING",
                "HISTORY_RANK_INVALID"}.issubset(set(hist_codes)), {"codes": hist_codes})

        log("deadline exceeded job")
        create_schema(kube, SCHEMA_TIMEOUT)
        timeout_res = run_job(kube, tpl_text, contract, f"hh-migrate-k07-timeout-{suffix}", SCHEMA_TIMEOUT, "2", GOOD_CM,
                              deadline=2, timeout=120)
        reasons = [c.get("reason") for c in timeout_res["conditions"] if c.get("reason")]
        _, timeout_table_absent, _ = db_scalar(f"SELECT to_regclass('{SCHEMA_TIMEOUT}.hh_k07_item') IS NULL;")
        _, timeout_hist_exists, _ = db_scalar(
            f"SELECT count(*) FROM pg_tables WHERE schemaname='{SCHEMA_TIMEOUT}' AND tablename='flyway_schema_history';")
        timeout_hist_count = "0"
        if timeout_hist_exists == "1":
            _, timeout_hist_count, _ = db_scalar(f'SELECT count(*) FROM "{SCHEMA_TIMEOUT}".flyway_schema_history;')
        timeout_ok = timeout_res["state"] == "Failed" and any("Deadline" in (r or "") for r in reasons) \
            and timeout_table_absent == "t" and timeout_hist_count == "0"
        record("AC02", "deadline-exceeded-no-partial-migration", timeout_ok,
               {"state": timeout_res["state"], "conditions": timeout_res["conditions"],
                "receipt_present": timeout_res["receipt"] is not None,
                "pod": timeout_res["pod"], "table_absent": timeout_table_absent == "t",
                "history_table_exists": timeout_hist_exists, "history_rows": timeout_hist_count,
                "logs_tail": timeout_res["logs_tail"][-300:]})

        log("cleanup K07 test resources")
        # stop jobs/pods, empty runtime dir, remove runtime PVC/PV and script configmaps, drop test schemas
        for name in list(TEST_JOBS):
            delete_k8s(kube, "job", name, NS, timeout=30)
        TEST_JOBS.clear()
        for name in list(TEST_PODS):
            if name == UPLOAD_POD:
                continue
            delete_k8s(kube, "pod", name, NS, timeout=30)
        TEST_PODS.clear()
        if upload_ready and kube.run(["get", "pod", UPLOAD_POD, "-n", NS]).returncode == 0:
            kube.run(["exec", "-n", NS, UPLOAD_POD, "-c", "upload", "--", "sh", "-c",
                      "rm -rf /runtime/* /runtime/.[!.]* /runtime/..?* 2>/dev/null; true"], timeout=30)
        delete_k8s(kube, "pod", UPLOAD_POD, NS, timeout=30)
        wait_gone(kube, "pod", UPLOAD_POD, NS, 20)
        delete_k8s(kube, "pvc", RUNTIME_PVC, NS, timeout=30)
        wait_gone(kube, "pvc", RUNTIME_PVC, NS, 20)
        delete_k8s(kube, "pv", RUNTIME_PV, timeout=30)
        wait_gone(kube, "pv", RUNTIME_PV, None, 20)
        for cm_name in (GOOD_CM, BAD_CM, TAMPER_CM):
            delete_k8s(kube, "configmap", cm_name, NS, timeout=20)
        dropped = drop_k07_schemas(kube)

        rem_jobs = [j["metadata"]["name"] for j in kube.json(["get", "job", "-n", NS])["items"]
                    if j["metadata"]["name"].startswith("hh-migrate-k07-")]
        rem_pods = [p["metadata"]["name"] for p in kube.json(["get", "pod", "-n", NS])["items"]
                    if p["metadata"]["name"].startswith(("hh-k07-", "hh-migrate-k07-"))]
        rem_pvcs = [c["metadata"]["name"] for c in kube.json(["get", "pvc", "-n", NS])["items"]
                    if c["metadata"]["name"] == RUNTIME_PVC]
        rem_pvs = [v["metadata"]["name"] for v in kube.json(["get", "pv"])["items"] if v["metadata"]["name"] == RUNTIME_PV]
        rem_cms = [c["metadata"]["name"] for c in kube.json(["get", "configmap", "-n", NS])["items"]
                   if c["metadata"]["name"] in (GOOD_CM, BAD_CM, TAMPER_CM)]
        _, rem_schemas, _ = db_scalar("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'hh_k07_%';")
        _, rem_public_tables, _ = db_scalar("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'hh_k07_%';")
        k06_p = psql_owner(kube, 'SELECT count(*) FROM hh_k06_samples.sample_records;')
        record("AC02", "k07-test-resources-cleaned",
               not (rem_jobs or rem_pods or rem_pvcs or rem_pvs or rem_cms) and rem_schemas == "0"
               and rem_public_tables == "0" and kube.run(["get", "configmap", CONTRACT_CM, "-n", NS]).returncode == 0
               and kube.run(["get", "configmap", TEMPLATE_CM, "-n", NS]).returncode == 0
               and k06_p.returncode == 0 and k06_p.stdout.strip() == "5",
               {"dropped_schemas": dropped, "residual_jobs": rem_jobs, "residual_pods": rem_pods,
                "residual_pvc": rem_pvcs, "residual_pv": rem_pvs, "residual_script_cms": rem_cms,
                "residual_k07_schemas": rem_schemas, "public_k07_tables": rem_public_tables,
                "contract_kept": True, "k06_sample_rows": k06_p.stdout.strip()})
    except Exception as exc:
        record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1200:]})
    finally:
        try:
            cleanup_jobs_and_pods(kube)
            delete_k8s(kube, "pod", UPLOAD_POD, NS, timeout=20)
            for name in (RUNTIME_PVC,):
                delete_k8s(kube, "pvc", name, NS, timeout=20)
            delete_k8s(kube, "pv", RUNTIME_PV, timeout=20)
        except Exception:
            pass
    out = {"task": "K07", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"K07 passed={out['total_passed']} errors={len(errors_out)}", file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
