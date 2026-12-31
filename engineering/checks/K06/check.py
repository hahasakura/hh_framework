#!/usr/bin/env python3
"""K06 验证数据库与文件持久化：独立 PostgreSQL/文件卷、受控重建、独立临时目标恢复与失败反例。"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VOLUMES = ROOT / "engineering/k8s/data/volumes.yaml"
NS = "hh-test"
SC = "hh-local-retain"
NODE = "k8s-node01"
DB_PVC = "hh-postgres-data"
DB_PV = "hh-test-postgres-pv"
FILES_PVC = "hh-files-data"
FILES_PV = "hh-test-files-pv"
PG_DEPLOY = "postgres"
FILES_POD = "hh-k06-files"
RESTORE_POD_PREFIX = "hh-k06-restore-"
CLEANUP_POD_PREFIX = "hh-k06-cleanup-"
UNBOUND_DEPLOY = "hh-k06-unbound"
UNBOUND_PVC = "hh-k06-unbound-pvc"
READONLY_DEPLOY = "hh-k06-readonly"
BUSYBOX = "docker.m.daocloud.io/library/busybox:1.36"
POSTGRES_IMAGE = "docker.m.daocloud.io/library/postgres:16"
SAMPLE_SCHEMA = "hh_k06_samples"
SAMPLE_TABLE = "sample_records"
SAMPLE_ROWS = [
    ("k06-001", "tenant-synthetic-a", "sample-payload-0001"),
    ("k06-002", "tenant-synthetic-a", "sample-payload-0002"),
    ("k06-003", "tenant-synthetic-b", "sample-payload-0003"),
    ("k06-004", "tenant-synthetic-b", "sample-payload-0004"),
    ("k06-005", "tenant-synthetic-c", "sample-payload-0005"),
]
SAMPLE_FILES = {
    "k06-samples/manifest.json": json.dumps(
        {"task": "K06", "sample": "synthetic", "files": ["records.csv", "notes.txt"]}, ensure_ascii=False) + "\n",
    "k06-samples/records.csv": "id,tenant,payload\n" + "".join(",".join(r) + "\n" for r in SAMPLE_ROWS),
    "k06-samples/notes.txt": "HH Framework K06 synthetic attachment sample.\nsecond deterministic line.\n",
}
QTY_RE = re.compile(r"^([1-9][0-9]*)(Mi|Gi)$")
suites = {"AC01": {}, "AC02": {}}
errors_out = []
TEST_PVS = []
TEST_PVCS = []
TEST_PODS = []
TEST_DEPLOYMENTS = []


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), shutil.which("kubectl"),
              r"C:\Users\mlike\.local\bin\kubectl.exe", "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return str(c)
    return "kubectl"


class Kube:
    def __init__(self, handoff: str, kubectl: str):
        self.kubeconfig = str(Path(handoff) / "kubeconfig.yaml")
        self.kubectl = kubectl

    def run(self, args, timeout=60, input_text=None, request_timeout="20s"):
        cmd = [self.kubectl, "--kubeconfig", self.kubeconfig, f"--request-timeout={request_timeout}"] + args
        if input_text is not None:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, input=input_text.encode("utf-8"))
            return subprocess.CompletedProcess(p.args, p.returncode,
                                               p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"))
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)

    def json(self, args, timeout=60):
        p = self.run(args + ["-o", "json"], timeout=timeout)
        if p.returncode != 0:
            raise RuntimeError(((p.stderr or p.stdout) or "")[-300:])
        return json.loads(p.stdout)


def load_config():
    text = VOLUMES.read_text(encoding="utf-8")
    marker = "volumes.json: |"
    if marker not in text:
        raise RuntimeError("VOLUMES_JSON_BLOCK_MISSING")
    lines = []
    for line in text.split(marker, 1)[1].splitlines():
        if line.strip() == "":
            lines.append("")
            continue
        if line.startswith("    "):
            lines.append(line[4:])
        else:
            break
    return json.loads("\n".join(lines).strip())


def parse_qty(s):
    if not isinstance(s, str):
        return None
    m = QTY_RE.match(s)
    if not m:
        return None
    value, unit = int(m.group(1)), m.group(2)
    return value * (1024 if unit == "Gi" else 1)


def validate_config(cfg, storage_classes=None):
    errs = []

    def err(code, location):
        errs.append({"code": code, "location": location})

    if not isinstance(cfg, dict) or cfg.get("schemaVersion") != "1.0":
        err("SCHEMA_INVALID", "schemaVersion")
        return errs
    entry = cfg.get("entry") or {}
    for k in ("storage_class", "db_size", "file_size"):
        if k not in entry:
            err("SCHEMA_INVALID", "entry." + k)
    if entry.get("storage_class") != SC:
        err("STORAGE_CLASS_NOT_ALLOWED", "entry.storage_class")
    dbq = parse_qty(entry.get("db_size"))
    fq = parse_qty(entry.get("file_size"))
    if dbq is None:
        err("INVALID_QUANTITY", "entry.db_size")
    if fq is None:
        err("INVALID_QUANTITY", "entry.file_size")
    if storage_classes is not None and entry.get("storage_class") not in storage_classes:
        err("STORAGE_CLASS_MISSING", "entry.storage_class")
    pol = cfg.get("policy") or {}
    if pol.get("provisioner") != "kubernetes.io/no-provisioner":
        err("PROVISIONER_NOT_LOCAL_STATIC", "policy.provisioner")
    if pol.get("reclaimPolicy") != "Retain":
        err("RECLAIM_NOT_RETAIN", "policy.reclaimPolicy")
    if pol.get("volumeBindingMode") != "WaitForFirstConsumer":
        err("BINDING_MODE_MISMATCH", "policy.volumeBindingMode")
    if pol.get("allowedNamespace") != NS:
        err("FOREIGN_DATA_FORBIDDEN", "policy.allowedNamespace")
    if pol.get("node") != NODE:
        err("NODE_NOT_APPROVED", "policy.node")
    vols = cfg.get("volumes") or {}
    for kind in ("database", "files"):
        v = vols.get(kind) or {}
        if not v:
            err("SCHEMA_INVALID", "volumes." + kind)
            continue
        pvc, pv, hp = v.get("pvc", ""), v.get("pv", ""), v.get("hostPath", "")
        if (not re.match(r"^hh-[a-z0-9-]+$", pvc) or not re.match(r"^hh-[a-z0-9-]+$", pv)
                or not hp.startswith("/var/lib/hh-framework/hh-test/")):
            err("FOREIGN_DATA_FORBIDDEN", "volumes." + kind)
        if v.get("storageClass") != entry.get("storage_class"):
            err("STORAGE_CLASS_NOT_ALLOWED", f"volumes.{kind}.storageClass")
        if v.get("reclaimPolicy") != "Retain":
            err("RECLAIM_NOT_RETAIN", f"volumes.{kind}.reclaimPolicy")
        mnt = v.get("mountPath", "")
        if not isinstance(mnt, str) or not mnt.startswith("/") or ".." in mnt:
            err("SCHEMA_INVALID", f"volumes.{kind}.mountPath")
        if parse_qty(v.get("size")) is None:
            err("INVALID_QUANTITY", f"volumes.{kind}.size")
    db, fl = vols.get("database") or {}, vols.get("files") or {}
    if db and fl:
        if db.get("pvc") == fl.get("pvc") or db.get("pv") == fl.get("pv") \
                or (db.get("hostPath") or "").rstrip("/") == (fl.get("hostPath") or "").rstrip("/") \
                or db.get("mountPath") == fl.get("mountPath"):
            err("VOLUME_NOT_DISTINCT", "volumes")
        for a, b in [(db.get("hostPath") or "", fl.get("hostPath") or "")]:
            a2, b2 = a.rstrip("/") + "/", b.rstrip("/") + "/"
            if b2.startswith(a2) or a2.startswith(b2):
                err("VOLUME_NOT_DISTINCT", "volumes.hostPath")
    if dbq is not None and db.get("size") != entry.get("db_size"):
        err("SIZE_MISMATCH", "volumes.database.size")
    if fq is not None and fl.get("size") != entry.get("file_size"):
        err("SIZE_MISMATCH", "volumes.files.size")
    rp = cfg.get("restorePoint") or {}
    if rp.get("onMissingTarget") != "abort-without-deleting-volumes" or rp.get("deleteSourceOnFailure") is not False:
        err("RESTORE_POLICY_UNSAFE", "restorePoint")
    if rp.get("namespace") != NS:
        err("FOREIGN_DATA_FORBIDDEN", "restorePoint.namespace")
    for k, prefix in (("pvPrefix", "hh-k06-restore-pv-"), ("pvcPrefix", "hh-k06-restore-"),
                      ("podPrefix", "hh-k06-restore-")):
        if rp.get(k) != prefix:
            err("SCHEMA_INVALID", "restorePoint." + k)
    if not str(rp.get("hostPathPrefix", "")).startswith("/var/lib/hh-framework/hh-test/restore/"):
        err("FOREIGN_DATA_FORBIDDEN", "restorePoint.hostPathPrefix")
    if parse_qty(rp.get("size")) is None:
        err("INVALID_QUANTITY", "restorePoint.size")
    ret = cfg.get("retention") or {}
    if ret.get("reclaimPolicy") != "Retain" or ret.get("keepOnPodReplacement") is not True \
            or ret.get("keepWhenRestoreTargetMissing") is not True or ret.get("deleteSourceOnRestoreFailure") is not False:
        err("RECLAIM_NOT_RETAIN", "retention")
    ext = cfg.get("externalAlternative") or {}
    if ext.get("enabled") is not False:
        err("EXTERNAL_OPTION_REQUIRES_REVIEW", "externalAlternative.enabled")
    return errs


def plan_restore(cfg, target_available):
    if not target_available:
        return {"action": "abort", "error": "MISSING_RESTORE_TARGET", "deleteVolumes": []}
    rp = cfg.get("restorePoint") or {}
    return {"action": "restore", "target": {"namespace": rp.get("namespace"), "pvc": rp.get("pvcPrefix")},
            "deleteVolumes": []}


def is_framework(obj):
    labels = (obj.get("metadata") or {}).get("labels") or {}
    ns = (obj.get("metadata") or {}).get("namespace", "")
    name = (obj.get("metadata") or {}).get("name", "")
    return labels.get("app.kubernetes.io/part-of") == "hh-framework" \
        or labels.get("hh-framework/owner") == "platform" or (ns in ("hh-dev", NS) and name.startswith("hh-"))


def fp(obj):
    keep = {"uid": obj["metadata"].get("uid"), "spec": obj.get("spec", {}),
            "phase": (obj.get("status") or {}).get("phase")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def snapshot_foreign(kube):
    out = {}
    for pv in kube.json(["get", "pv"])["items"]:
        if is_framework(pv):
            continue
        out["pv/" + pv["metadata"]["name"]] = fp(pv)
    for pvc in kube.json(["get", "pvc", "-A"])["items"]:
        if is_framework(pvc):
            continue
        out[f"pvc/{pvc['metadata']['namespace']}/{pvc['metadata']['name']}"] = fp(pvc)
    return out


def apply_obj(kube, obj, kind="apply"):
    p = kube.run([kind, "-f", "-"], input_text=json.dumps(obj, ensure_ascii=False))
    return p


def wait_until(fn, timeout, interval=2.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = fn()
            if last:
                return last
        except Exception as exc:  # transient during creation
            last = None
        time.sleep(interval)
    return None


def pod_ready(pod):
    conds = {c.get("type"): c.get("status") for c in (pod.get("status") or {}).get("conditions", [])}
    return pod.get("status", {}).get("phase") == "Running" and conds.get("Ready") == "True"


def get_pods(kube, label):
    return kube.json(["get", "pods", "-n", NS, "-l", label])["items"]


def pod_events(kube, pod_name):
    items = kube.json(["get", "events", "-n", NS])["items"]
    out = []
    for e in items:
        io = e.get("involvedObject") or {}
        if io.get("kind") == "Pod" and io.get("name", "").startswith(pod_name):
            out.append({"pod": io.get("name"), "reason": e.get("reason"), "type": e.get("type"),
                        "message": (e.get("message") or "")[:500], "count": e.get("count")})
    return out


def exec_sh(kube, pod, script, container="files", input_text=None, timeout=30):
    args = ["exec"]
    if input_text is not None:
        args.append("-i")
    args += ["-n", NS, pod, "-c", container, "--", "sh", "-c", script]
    return kube.run(args, timeout=timeout, input_text=input_text)


def psql(kube, pod, sql=None, container="postgres", input_text=None, timeout=60):
    args = ["exec"]
    if input_text is not None:
        args.append("-i")
    args += ["-n", NS, pod, "-c", container, "--", "psql", "-U", "hh_owner", "-d", "hh",
             "-v", "ON_ERROR_STOP=1", "-q", "-At"]
    if input_text is not None:
        args += ["-f", "-"]
        return kube.run(args, timeout=timeout, input_text=input_text)
    args += ["-c", sql]
    return kube.run(args, timeout=timeout)


def db_state(kube, pod):
    sql = (f"SELECT id || '|' || tenant || '|' || payload FROM {SAMPLE_SCHEMA}.{SAMPLE_TABLE} ORDER BY id;")
    p = psql(kube, pod, sql)
    if p.returncode != 0:
        raise RuntimeError("psql query failed: " + (p.stderr or p.stdout)[-200:])
    rows = [ln for ln in p.stdout.splitlines() if ln != ""]
    return {"count": len(rows), "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest()}


def write_db_samples(kube, pod):
    values = ",".join("('%s','%s','%s')" % r for r in SAMPLE_ROWS)
    sql = (f"DROP SCHEMA IF EXISTS {SAMPLE_SCHEMA} CASCADE; "
           f"CREATE SCHEMA {SAMPLE_SCHEMA}; "
           f"CREATE TABLE {SAMPLE_SCHEMA}.{SAMPLE_TABLE} (id text PRIMARY KEY, tenant text NOT NULL, payload text NOT NULL); "
           f"INSERT INTO {SAMPLE_SCHEMA}.{SAMPLE_TABLE}(id,tenant,payload) VALUES {values};")
    p = psql(kube, pod, sql)
    if p.returncode != 0:
        raise RuntimeError("psql write failed: " + (p.stderr or p.stdout)[-300:])
    return db_state(kube, pod)


def files_pod_manifest(mount_path):
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": FILES_POD, "namespace": NS,
                     "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                "hh-framework/owner": "platform",
                                "hh.local/component": "k06-files-probe"}},
        "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": NODE},
                 "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                 "terminationGracePeriodSeconds": 1,
                 "containers": [{"name": "files", "image": BUSYBOX, "imagePullPolicy": "IfNotPresent",
                                 "command": ["sleep", "3600"],
                                 "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                               "limits": {"cpu": "100m", "memory": "64Mi"}},
                                 "volumeMounts": [{"name": "files-data", "mountPath": mount_path}]}],
                 "volumes": [{"name": "files-data", "persistentVolumeClaim": {"claimName": FILES_PVC}}]},
    }


def wait_pod_ready(kube, name, label=None, timeout=90):
    def check():
        try:
            p = kube.json(["get", "pod", name, "-n", NS])
            return p if pod_ready(p) else None
        except Exception:
            return None
    return wait_until(check, timeout)


def write_sample_files(kube, pod, mount_path):
    parent = mount_path.rstrip("/") + "/k06-samples"
    for rel, content in SAMPLE_FILES.items():
        target = mount_path.rstrip("/") + "/" + rel
        blob = base64.b64encode(content.encode("utf-8")).decode("ascii")
        p = exec_sh(kube, pod, f"mkdir -p '{parent}' && echo '{blob}' | base64 -d > '{target}'")
        if p.returncode != 0:
            raise RuntimeError("file write failed: " + rel)
    return read_sample_files(kube, pod, mount_path)


def read_sample_files(kube, pod, mount_path):
    rels = sorted(SAMPLE_FILES.keys())
    script = f"cd '{mount_path.rstrip('/')}' && sha256sum " + " ".join(rels)
    p = exec_sh(kube, pod, script)
    if p.returncode != 0:
        raise RuntimeError("sha256sum failed: " + (p.stderr or p.stdout)[-200:])
    out = {}
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[1].lstrip("./")] = parts[0]
    return out


def expected_file_digests():
    return {rel: hashlib.sha256(content.encode()).hexdigest() for rel, content in SAMPLE_FILES.items()}


def make_pv(name, pvc_name, size, host_path, component):
    return {
        "apiVersion": "v1", "kind": "PersistentVolume",
        "metadata": {"name": name, "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                                "hh-framework/owner": "platform",
                                                "hh.local/component": component}},
        "spec": {"capacity": {"storage": size}, "accessModes": ["ReadWriteOnce"],
                 "persistentVolumeReclaimPolicy": "Retain", "storageClassName": SC, "volumeMode": "Filesystem",
                 "hostPath": {"path": host_path, "type": "DirectoryOrCreate"},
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
        "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": SC, "volumeName": pv_name,
                 "resources": {"requests": {"storage": size}}},
    }


def restore_pod_manifest(name, pvc_name):
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": name, "namespace": NS,
                     "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                "hh-framework/owner": "platform",
                                "hh.local/component": "k06-restore-target"}},
        "spec": {"restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": NODE},
                 "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                 "terminationGracePeriodSeconds": 1,
                 "initContainers": [{"name": "fix-perms", "image": BUSYBOX, "imagePullPolicy": "IfNotPresent",
                                     "command": ["sh", "-c", "chown -R 999:999 /var/lib/postgresql/data && chmod 700 /var/lib/postgresql/data"],
                                     "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                                   "limits": {"cpu": "100m", "memory": "64Mi"}},
                                     "volumeMounts": [{"name": "data", "mountPath": "/var/lib/postgresql/data"}]}],
                 "containers": [{"name": "postgres", "image": POSTGRES_IMAGE, "imagePullPolicy": "IfNotPresent",
                                 "envFrom": [{"secretRef": {"name": "hh-postgres-bootstrap"}}],
                                 "ports": [{"containerPort": 5432, "name": "postgres"}],
                                 "readinessProbe": {"exec": {"command": ["pg_isready", "-U", "hh_owner", "-d", "hh", "-h", "127.0.0.1"]},
                                                    "initialDelaySeconds": 2, "periodSeconds": 3, "failureThreshold": 3, "timeoutSeconds": 5},
                                 "resources": {"requests": {"cpu": "100m", "memory": "128Mi"},
                                               "limits": {"cpu": "500m", "memory": "384Mi"}},
                                 "volumeMounts": [{"name": "data", "mountPath": "/var/lib/postgresql/data"}]}],
                 "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": pvc_name}}]},
    }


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


def cleanup_tracked(kube):
    for name in list(TEST_DEPLOYMENTS) + list(TEST_PODS):
        kind = "deployment" if name in TEST_DEPLOYMENTS else "pod"
        delete_k8s(kube, kind, name, NS, timeout=30)
    for name in list(TEST_PVCS):
        delete_k8s(kube, "pvc", name, NS, timeout=30)
    for name in list(TEST_PVS):
        delete_k8s(kube, "pv", name, timeout=30)
    TEST_DEPLOYMENTS.clear(); TEST_PODS.clear(); TEST_PVCS.clear(); TEST_PVS.clear()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    if not args.handoff:
        print(json.dumps({"task": "K06", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}, ensure_ascii=False))
        return 2
    kubectl = args.kubectl or find_kubectl()
    kube = Kube(args.handoff, kubectl)
    cfg = load_config()
    suffix = "k06-" + secrets.token_hex(3)
    rv_pv = f"hh-k06-restore-pv-{suffix}"
    rv_pvc = f"hh-k06-restore-{suffix}"
    rv_pod = f"hh-k06-restore-{suffix}"
    rv_dir = f"/var/lib/hh-framework/hh-test/restore/{suffix}"
    cl_pod = f"hh-k06-cleanup-{suffix}"
    source_before = {}
    foreign_before = {}
    created_restore = False
    restore_cleaned = False
    restore_cleanup_ok = False
    try:
        foreign_before = snapshot_foreign(kube)
        for name in (DB_PVC, FILES_PVC):
            pvc = kube.json(["get", "pvc", name, "-n", NS])
            pv = kube.json(["get", "pv", pvc["spec"].get("volumeName", "")]) if pvc["spec"].get("volumeName") else None
            source_before[name] = {"pvc_uid": pvc["metadata"]["uid"], "pvc_phase": (pvc.get("status") or {}).get("phase"),
                                   "pv_name": pvc["spec"].get("volumeName"),
                                   "pv_uid": pv["metadata"]["uid"] if pv else None}

        # ---------- AC01: 配置、独立卷、写入、受控重建、独立临时恢复 ----------
        scs = {i["metadata"]["name"]: i for i in kube.json(["get", "storageclass"])["items"]}
        errs = validate_config(cfg, scs)
        ap_cm = kube.run(["apply", "-f", str(VOLUMES)])
        readback_ok = False
        if ap_cm.returncode == 0:
            cm = kube.json(["get", "configmap", "hh-data-volume-table", "-n", NS])
            readback_ok = json.loads(cm["data"]["volumes.json"]) == json.loads(json.dumps(cfg))
        record("AC01", "volumes-config-valid", not errs and ap_cm.returncode == 0 and readback_ok,
               {"errors": errs, "applied_exit": ap_cm.returncode, "readback_equal": readback_ok,
                "entry": cfg.get("entry"), "externalAlternativeEnabled": (cfg.get("externalAlternative") or {}).get("enabled")})

        sc_obj = scs.get(SC)
        sc_ok = bool(sc_obj) and sc_obj.get("provisioner") == "kubernetes.io/no-provisioner" \
            and sc_obj.get("reclaimPolicy") == "Retain" \
            and sc_obj.get("volumeBindingMode") == "WaitForFirstConsumer"
        record("AC01", "storage-class-capability", sc_ok,
               {"storageClass": SC, "exists": bool(sc_obj),
                "provisioner": (sc_obj or {}).get("provisioner"), "reclaimPolicy": (sc_obj or {}).get("reclaimPolicy"),
                "volumeBindingMode": (sc_obj or {}).get("volumeBindingMode"),
                "runtimeClassName": (sc_obj or {}).get("provisioner")})

        # 2. live volume claims / PVs match config & isolation
        vols = cfg["volumes"]
        vol_checks = {}
        vol_ok = True
        seen_pvc, seen_pv, seen_hp = set(), set(), set()
        for kind in ("database", "files"):
            v = vols[kind]
            pvc = kube.json(["get", "pvc", v["pvc"], "-n", NS])
            pv = kube.json(["get", "pv", v["pv"]])
            pvc_lab = pvc["metadata"].get("labels") or {}
            pv_lab = pv["metadata"].get("labels") or {}
            na = pv["spec"].get("nodeAffinity", {}).get("required", {}).get("nodeSelectorTerms", [{}])[0] \
                .get("matchExpressions", [{}])[0].get("values", [])
            hp = pv["spec"].get("hostPath", {}).get("path")
            checks = {
                "pvc_bound": (pvc.get("status") or {}).get("phase") == "Bound" and pvc["spec"].get("volumeName") == v["pv"],
                "pvc_size": pvc["spec"]["resources"]["requests"]["storage"] == v["size"],
                "pvc_sc": pvc["spec"].get("storageClassName") == v["storageClass"],
                "pvc_labels": pvc_lab.get("app.kubernetes.io/part-of") == "hh-framework" and pvc_lab.get("hh-framework/owner") == "platform",
                "pv_claim_ref": pv["spec"].get("claimRef", {}).get("namespace") == NS and pv["spec"].get("claimRef", {}).get("name") == v["pvc"],
                "pv_capacity": pv["spec"].get("capacity", {}).get("storage") == v["size"],
                "pv_reclaim": pv["spec"].get("persistentVolumeReclaimPolicy") == "Retain",
                "pv_sc": pv["spec"].get("storageClassName") == v["storageClass"],
                "pv_hostpath": hp == v["hostPath"],
                "pv_node": NODE in na,
                "pv_labels": pv_lab.get("app.kubernetes.io/part-of") == "hh-framework" and pv_lab.get("hh-framework/owner") == "platform",
                "mount_distinct": v.get("mountPath") not in ("", None),
            }
            vol_checks[kind] = {"pvc": v["pvc"], "pv": v["pv"], "hostPath": hp, "checks": checks}
            vol_ok = vol_ok and all(checks.values())
            seen_pvc.add(v["pvc"]); seen_pv.add(v["pv"]); seen_hp.add(v["hostPath"].rstrip("/"))
        distinct_ok = len(seen_pvc) == 2 and len(seen_pv) == 2 and len(seen_hp) == 2 \
            and vols["database"].get("mountPath") != vols["files"].get("mountPath")
        record("AC01", "isolated-claims-bound", vol_ok and distinct_ok,
               {"volumes": vol_checks, "distinct": distinct_ok})

        # 3. write synthetic rows to database
        pg_pods = wait_until(lambda: [p for p in get_pods(kube, "app=postgres") if pod_ready(p)], 60)
        if not pg_pods:
            raise RuntimeError("postgres pod not ready before sample write")
        pg_pod = pg_pods[0]["metadata"]["name"]
        db_before = write_db_samples(kube, pg_pod)
        record("AC01", "database-sample-written", db_before["count"] == len(SAMPLE_ROWS),
               {"pod": pg_pod.split("-")[-1], "rows": db_before["count"], "sha256": db_before["sha256"]})

        # 4. helper pod mounts files volume & writes sample files
        fman = files_pod_manifest(vols["files"]["mountPath"])
        delete_k8s(kube, "pod", FILES_POD, NS, timeout=30)
        wait_gone(kube, "pod", FILES_POD, NS, 30)
        apf = apply_obj(kube, fman, "apply")
        if apf.returncode != 0:
            raise RuntimeError("files pod apply failed: " + (apf.stderr or "")[-200:])
        TEST_PODS.append(FILES_POD)
        fpod = wait_pod_ready(kube, FILES_POD, timeout=90)
        if not fpod:
            raise RuntimeError("files helper pod not ready")
        file_digests = write_sample_files(kube, FILES_POD, vols["files"]["mountPath"])
        exp_digests = expected_file_digests()
        record("AC01", "files-sample-written", file_digests == exp_digests,
               {"files": sorted(file_digests.keys()), "digests": file_digests, "match_local": file_digests == exp_digests})
        files_uid_1 = fpod["metadata"]["uid"]

        # 5. controlled rebuild of database workload
        old_uid = pg_pods[0]["metadata"]["uid"]
        rs = kube.run(["rollout", "restart", f"deployment/{PG_DEPLOY}", "-n", NS], timeout=30)
        rstat = kube.run(["rollout", "status", f"deployment/{PG_DEPLOY}", "-n", NS, "--timeout=180s"],
                         timeout=200, request_timeout="200s")
        new_pod = wait_until(lambda: [p for p in get_pods(kube, "app=postgres")
                                      if p["metadata"]["uid"] != old_uid and pod_ready(p)], 120)
        rebuilt = bool(new_pod) and rs.returncode == 0 and rstat.returncode == 0
        pg_new = new_pod[0] if new_pod else None
        claims = []
        if pg_new:
            for vol in pg_new["spec"].get("volumes", []):
                c = (vol.get("persistentVolumeClaim") or {}).get("claimName")
                if c:
                    claims.append(c)
        record("AC01", "database-workload-rebuilt", rebuilt and DB_PVC in claims,
               {"restart_exit": rs.returncode, "rollout_status_exit": rstat.returncode,
                "new_pod_uid_changed": bool(pg_new and pg_new["metadata"]["uid"] != old_uid),
                "node": pg_new["spec"].get("nodeName") if pg_new else None, "claims": claims})
        pg_pod = pg_new["metadata"]["name"] if pg_new else pg_pod
        db_after = db_state(kube, pg_pod)
        record("AC01", "database-data-after-rebuild", db_after == db_before,
               {"before": db_before, "after": db_after})

        # 6. controlled rebuild of files helper pod
        delete_k8s(kube, "pod", FILES_POD, NS, timeout=30)
        wait_gone(kube, "pod", FILES_POD, NS, 30)
        apf2 = apply_obj(kube, fman, "apply")
        fpod2 = wait_pod_ready(kube, FILES_POD, timeout=90) if apf2.returncode == 0 else None
        files_uid_2 = fpod2["metadata"]["uid"] if fpod2 else None
        record("AC01", "files-pod-rebuilt", bool(fpod2) and files_uid_2 != files_uid_1,
               {"recreated": apf2.returncode == 0, "pod_uid_changed": bool(files_uid_2 and files_uid_2 != files_uid_1),
                "node": fpod2["spec"].get("nodeName") if fpod2 else None})
        if not fpod2:
            raise RuntimeError("files helper pod not ready after rebuild")
        fd2 = read_sample_files(kube, FILES_POD, vols["files"]["mountPath"])
        record("AC01", "files-data-after-rebuild", fd2 == exp_digests,
               {"after": fd2, "expected": exp_digests})

        # 7. restore to independent temporary target
        exists_pv = kube.run(["get", "pv", rv_pv]).returncode == 0
        exists_pvc = kube.run(["get", "pvc", rv_pvc, "-n", NS]).returncode == 0
        if exists_pv or exists_pvc:
            raise RuntimeError("restore target name collision")
        rp_cfg = cfg["restorePoint"]
        pv_m = make_pv(rv_pv, rv_pvc, rp_cfg["size"], rv_dir, "k06-restore-target")
        pvc_m = make_pvc(rv_pvc, rv_pv, rp_cfg["size"], "k06-restore-target")
        a1 = apply_obj(kube, pv_m, "create")
        TEST_PVS.append(rv_pv)
        a2 = apply_obj(kube, pvc_m, "create")
        TEST_PVCS.append(rv_pvc)
        bound = wait_until(lambda: kube.json(["get", "pvc", rv_pvc, "-n", NS]).get("status", {}).get("phase") == "Bound", 40)
        rpod_ap = apply_obj(kube, restore_pod_manifest(rv_pod, rv_pvc), "create")
        TEST_PODS.append(rv_pod)
        created_restore = True
        rpod = wait_pod_ready(kube, rv_pod, timeout=120) if rpod_ap.returncode == 0 else None
        rpvc_obj = kube.json(["get", "pvc", rv_pvc, "-n", NS])
        target_distinct = rpvc_obj["metadata"]["uid"] != source_before[DB_PVC]["pvc_uid"] \
            and rv_dir != vols["database"]["hostPath"] and rv_dir != vols["files"]["hostPath"]
        record("AC01", "restore-target-independent-ready", bool(bound) and bool(rpod) and rpod_ap.returncode == 0 and target_distinct,
               {"pv_create_exit": a1.returncode, "pvc_create_exit": a2.returncode, "pod_create_exit": rpod_ap.returncode,
                "pvc_bound": bool(bound), "pod_ready": bool(rpod),
                "distinct_from_source": target_distinct, "target_hostPath_is_separate": rv_dir != vols["database"]["hostPath"]})
        if not rpod:
            raise RuntimeError("restore pod not ready")
        dump = kube.run(["exec", "-n", NS, pg_pod, "-c", "postgres", "--", "pg_dump", "-U", "hh_owner", "-d", "hh",
                         "--no-owner", "--no-privileges"], timeout=60)
        restore_in = psql(kube, rv_pod, input_text=dump.stdout, timeout=120) if dump.returncode == 0 else None
        restored = db_state(kube, rv_pod) if restore_in and restore_in.returncode == 0 else None
        record("AC01", "restore-data-verified-on-independent-target",
               dump.returncode == 0 and restore_in is not None and restore_in.returncode == 0
               and restored == db_before and f"{SAMPLE_SCHEMA}" in dump.stdout,
               {"pg_dump_exit": dump.returncode, "psql_restore_exit": restore_in.returncode if restore_in else None,
                "source": db_before, "restored": restored,
                "schema_present_in_dump": f"{SAMPLE_SCHEMA}" in dump.stdout})

        # source unchanged after restore
        src_pvc = kube.json(["get", "pvc", DB_PVC, "-n", NS])
        src_pv = kube.json(["get", "pv", DB_PV])
        src_state = db_state(kube, pg_pod)
        src_ok = src_pvc["metadata"]["uid"] == source_before[DB_PVC]["pvc_uid"] \
            and src_pv["metadata"]["uid"] == source_before[DB_PVC]["pv_uid"] \
            and src_pvc.get("status", {}).get("phase") == "Bound" and src_state == db_before
        record("AC01", "source-volume-unchanged-after-restore", src_ok,
               {"pvc_uid_same": src_pvc["metadata"]["uid"] == source_before[DB_PVC]["pvc_uid"],
                "pv_uid_same": src_pv["metadata"]["uid"] == source_before[DB_PVC]["pv_uid"],
                "source_state": src_state})

        # cleanup independent restore target (empty its dedicated data dir from inside, then remove K8s objects)
        clean_script = ('rm -rf /var/lib/postgresql/data/* /var/lib/postgresql/data/.[!.]* /var/lib/postgresql/data/..?* 2>/dev/null; '
                        'ls -A /var/lib/postgresql/data')
        cl = kube.run(["exec", "-n", NS, rv_pod, "-c", "postgres", "--", "sh", "-c", clean_script], timeout=40)
        dir_empty = cl.returncode == 0 and cl.stdout.strip() == ""
        delete_k8s(kube, "pod", rv_pod, NS, timeout=40)
        wait_gone(kube, "pod", rv_pod, NS, 30)
        if rv_pod in TEST_PODS: TEST_PODS.remove(rv_pod)
        delete_k8s(kube, "pvc", rv_pvc, NS, timeout=40)
        wait_gone(kube, "pvc", rv_pvc, NS, 30)
        if rv_pvc in TEST_PVCS: TEST_PVCS.remove(rv_pvc)
        delete_k8s(kube, "pv", rv_pv, timeout=40)
        wait_gone(kube, "pv", rv_pv, None, 30)
        if rv_pv in TEST_PVS: TEST_PVS.remove(rv_pv)
        gone = (kube.run(["get", "pv", rv_pv]).returncode != 0
                and kube.run(["get", "pvc", rv_pvc, "-n", NS]).returncode != 0
                and kube.run(["get", "pod", rv_pod, "-n", NS]).returncode != 0)
        restore_cleaned = gone and dir_empty
        record("AC01", "restore-target-cleaned", gone and dir_empty,
               {"objects_removed": gone, "hostpath_content_cleaned": dir_empty,
                "source_pvc_present": kube.run(["get", "pvc", DB_PVC, "-n", NS]).returncode == 0})

        # ---------- AC02: 拒绝与边界反例 ----------
        # static rejections (config mutation fixtures)
        c1 = copy.deepcopy(cfg); c1["volumes"]["files"]["pvc"] = "data-mysql-0"
        e1 = [e["code"] for e in validate_config(c1)]
        c1b = copy.deepcopy(cfg); c1b["policy"]["allowedNamespace"] = "ai-devops-dev"
        e1b = [e["code"] for e in validate_config(c1b)]
        record("AC02", "foreign-pvc-or-namespace-rejected",
               "FOREIGN_DATA_FORBIDDEN" in e1 and "FOREIGN_DATA_FORBIDDEN" in e1b,
               {"foreign_pvc_codes": e1, "foreign_namespace_codes": e1b})
        c2 = copy.deepcopy(cfg); c2["entry"]["storage_class"] = "ai-devops-local-retain"
        c2["volumes"]["database"]["storageClass"] = "ai-devops-local-retain"
        e2 = [e["code"] for e in validate_config(c2)]
        record("AC02", "storage-class-not-allowed-rejected", "STORAGE_CLASS_NOT_ALLOWED" in e2, {"codes": e2})
        c3 = copy.deepcopy(cfg); c3["policy"]["reclaimPolicy"] = "Delete"; c3["volumes"]["database"]["reclaimPolicy"] = "Delete"
        e3 = [e["code"] for e in validate_config(c3)]
        record("AC02", "reclaim-delete-rejected", "RECLAIM_NOT_RETAIN" in e3, {"codes": e3})
        c4 = copy.deepcopy(cfg); c4["entry"]["db_size"] = "10Gi"
        e4 = [e["code"] for e in validate_config(c4)]
        record("AC02", "size-mismatch-rejected", "SIZE_MISMATCH" in e4, {"codes": e4})

        # restore target missing -> abort, never delete volumes
        pr = plan_restore(cfg, False)
        src_pvc_now = kube.json(["get", "pvc", DB_PVC, "-n", NS])
        record("AC02", "missing-restore-target-preserves-volume",
               pr.get("action") == "abort" and pr.get("error") == "MISSING_RESTORE_TARGET" and pr.get("deleteVolumes") == []
               and src_pvc_now["metadata"]["uid"] == source_before[DB_PVC]["pvc_uid"]
               and src_pvc_now.get("status", {}).get("phase") == "Bound",
               {"plan": pr, "source_pvc_present_bound": src_pvc_now.get("status", {}).get("phase") == "Bound"})

        # live negative 1: unbound PVC -> pod not ready, event retained
        delete_k8s(kube, "deployment", UNBOUND_DEPLOY, NS, timeout=30)
        delete_k8s(kube, "pvc", UNBOUND_PVC, NS, timeout=30)
        upvc = make_pvc(UNBOUND_PVC, "", "1Gi", "k06-negative")
        upvc["spec"].pop("volumeName", None)
        udep = {
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": UNBOUND_DEPLOY, "namespace": NS,
                         "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh-framework/owner": "platform",
                                    "hh.local/component": "k06-negative"}},
            "spec": {"replicas": 1, "selector": {"matchLabels": {"app": UNBOUND_DEPLOY}},
                     "template": {"metadata": {"labels": {"app": UNBOUND_DEPLOY, "app.kubernetes.io/part-of": "hh-framework",
                                                          "hh.local/component": "k06-negative"}},
                                  "spec": {"nodeSelector": {"kubernetes.io/hostname": NODE},
                                           "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                                           "terminationGracePeriodSeconds": 1,
                                           "containers": [{"name": "wait", "image": BUSYBOX, "imagePullPolicy": "IfNotPresent",
                                                           "command": ["sleep", "300"],
                                                           "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                                                         "limits": {"cpu": "100m", "memory": "64Mi"}},
                                                           "volumeMounts": [{"name": "data", "mountPath": "/data"}]}],
                                           "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": UNBOUND_PVC}}]}}},
        }
        apply_obj(kube, upvc, "create"); TEST_PVCS.append(UNBOUND_PVC)
        apply_obj(kube, udep, "create"); TEST_DEPLOYMENTS.append(UNBOUND_DEPLOY)
        upod_events = wait_until(lambda: [e for e in pod_events(kube, "hh-k06-unbound-")
                                          if e.get("reason") == "FailedScheduling"
                                          and any(x in (e.get("message") or "").lower() for x in ("persistentvolumeclaim", "unbound", "volume"))], 35) or []
        urstat = kube.run(["rollout", "status", f"deployment/{UNBOUND_DEPLOY}", "-n", NS, "--timeout=10s"],
                          timeout=25, request_timeout="30s")
        udep_now = kube.json(["get", "deployment", UNBOUND_DEPLOY, "-n", NS])
        upods = get_pods(kube, f"app={UNBOUND_DEPLOY}")
        uready = (udep_now.get("status") or {}).get("readyReplicas", 0) or 0
        u_pod_ready = any(pod_ready(p) for p in upods)
        record("AC02", "unbound-pvc-not-ready",
               urstat.returncode != 0 and uready == 0 and not u_pod_ready,
               {"rollout_status_exit": urstat.returncode, "readyReplicas": uready,
                "pod_ready": u_pod_ready, "pods": [(p["metadata"]["name"].split("-")[-1], p.get("status", {}).get("phase")) for p in upods]})
        record("AC02", "unbound-pvc-event-retained", bool(upod_events),
               {"events": upod_events[:3]})
        delete_k8s(kube, "deployment", UNBOUND_DEPLOY, NS, timeout=40)
        wait_until(lambda: not get_pods(kube, f"app={UNBOUND_DEPLOY}"), 30, interval=1)
        if UNBOUND_DEPLOY in TEST_DEPLOYMENTS: TEST_DEPLOYMENTS.remove(UNBOUND_DEPLOY)
        delete_k8s(kube, "pvc", UNBOUND_PVC, NS, timeout=30)
        wait_gone(kube, "pvc", UNBOUND_PVC, NS, 30)
        if UNBOUND_PVC in TEST_PVCS: TEST_PVCS.remove(UNBOUND_PVC)

        # live negative 2: read-only storage -> readiness fails, event retained, no file written
        delete_k8s(kube, "deployment", READONLY_DEPLOY, NS, timeout=30)
        rdep = {
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": READONLY_DEPLOY, "namespace": NS,
                         "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh-framework/owner": "platform",
                                    "hh.local/component": "k06-negative"}},
            "spec": {"replicas": 1, "selector": {"matchLabels": {"app": READONLY_DEPLOY}},
                     "template": {"metadata": {"labels": {"app": READONLY_DEPLOY, "app.kubernetes.io/part-of": "hh-framework",
                                                          "hh.local/component": "k06-negative"}},
                                  "spec": {"nodeSelector": {"kubernetes.io/hostname": NODE},
                                           "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                                           "terminationGracePeriodSeconds": 1,
                                           "containers": [{"name": "ro", "image": BUSYBOX, "imagePullPolicy": "IfNotPresent",
                                                           "command": ["sleep", "300"],
                                                           "readinessProbe": {"exec": {"command": ["sh", "-c", "touch /data/.k06-write-probe"]},
                                                                              "initialDelaySeconds": 1, "periodSeconds": 2,
                                                                              "failureThreshold": 1, "successThreshold": 1,
                                                                              "timeoutSeconds": 2},
                                                           "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                                                         "limits": {"cpu": "100m", "memory": "64Mi"}},
                                                           "volumeMounts": [{"name": "files-data", "mountPath": "/data", "readOnly": True}]}],
                                           "volumes": [{"name": "files-data", "persistentVolumeClaim": {"claimName": FILES_PVC, "readOnly": True}}]}}},
        }
        apply_obj(kube, rdep, "create"); TEST_DEPLOYMENTS.append(READONLY_DEPLOY)
        ro_events = wait_until(lambda: [e for e in pod_events(kube, "hh-k06-readonly-")
                                        if e.get("reason") == "Unhealthy"
                                        and "readiness probe failed" in (e.get("message") or "").lower()], 40) or []
        rorstat = kube.run(["rollout", "status", f"deployment/{READONLY_DEPLOY}", "-n", NS, "--timeout=10s"],
                           timeout=25, request_timeout="30s")
        rdep_now = kube.json(["get", "deployment", READONLY_DEPLOY, "-n", NS])
        rpods = get_pods(kube, f"app={READONLY_DEPLOY}")
        rready = (rdep_now.get("status") or {}).get("readyReplicas", 0) or 0
        r_container_ready = any(c.get("ready") for p in rpods for c in (p.get("status") or {}).get("containerStatuses", []))
        probe_file = exec_sh(kube, FILES_POD, f"if [ -e '{vols['files']['mountPath'].rstrip('/')}/.k06-write-probe' ]; then echo present; else echo absent; fi")
        probe_absent = probe_file.returncode == 0 and probe_file.stdout.strip() == "absent"
        record("AC02", "unwritable-storage-not-ready",
               rorstat.returncode != 0 and rready == 0 and not r_container_ready and probe_absent,
               {"rollout_status_exit": rorstat.returncode, "readyReplicas": rready,
                "container_ready": r_container_ready, "probe_file_absent": probe_absent})
        record("AC02", "unwritable-storage-event-retained", bool(ro_events),
               {"events": ro_events[:3]})
        delete_k8s(kube, "deployment", READONLY_DEPLOY, NS, timeout=40)
        wait_until(lambda: not get_pods(kube, f"app={READONLY_DEPLOY}"), 30, interval=1)
        if READONLY_DEPLOY in TEST_DEPLOYMENTS: TEST_DEPLOYMENTS.remove(READONLY_DEPLOY)

        # remove files helper pod before residual check
        delete_k8s(kube, "pod", FILES_POD, NS, timeout=30)
        wait_gone(kube, "pod", FILES_POD, NS, 30)
        if FILES_POD in TEST_PODS: TEST_PODS.remove(FILES_POD)

        # foreign storage untouched (identity + spec fingerprint for objects present both before and after)
        foreign_after = snapshot_foreign(kube)
        common = set(foreign_before) & set(foreign_after)
        changed = sorted(k for k in common if foreign_before[k] != foreign_after[k])
        added = sorted(set(foreign_after) - set(foreign_before))
        removed = sorted(set(foreign_before) - set(foreign_after))
        record("AC02", "foreign-storage-untouched", not changed,
               {"compared_common_objects": len(common), "changed": changed,
                "concurrent_external_added": added, "concurrent_external_removed": removed})

        # no residual K06 resources, only hh-test modified
        res_pods = [p["metadata"]["name"] for p in kube.json(["get", "pods", "-n", NS])["items"]
                    if p["metadata"]["name"].startswith(("hh-k06-", "hh-k06-unbound", "hh-k06-readonly"))]
        res_deps = [d["metadata"]["name"] for d in kube.json(["get", "deployment", "-n", NS])["items"]
                    if d["metadata"]["name"].startswith(("hh-k06-", "hh-k06-unbound", "hh-k06-readonly"))]
        res_pvcs = [c["metadata"]["name"] for c in kube.json(["get", "pvc", "-n", NS])["items"]
                    if c["metadata"]["name"].startswith(("hh-k06-", "hh-k06-unbound"))]
        res_pvs = [v["metadata"]["name"] for v in kube.json(["get", "pv"])["items"]
                   if v["metadata"]["name"].startswith("hh-k06-")]
        src_final = kube.json(["get", "pvc", DB_PVC, "-n", NS])
        record("AC02", "test-resources-cleaned", not (res_pods or res_deps or res_pvcs or res_pvs)
               and src_final["metadata"]["uid"] == source_before[DB_PVC]["pvc_uid"],
               {"residual_pods": res_pods, "residual_deployments": res_deps, "residual_pvcs": res_pvcs,
                "residual_pvs": res_pvs, "source_pvc_uid_same": src_final["metadata"]["uid"] == source_before[DB_PVC]["pvc_uid"]})
    except Exception as exc:
        record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1200:]})
    finally:
        try:
            cleanup_tracked(kube)
        except Exception:
            pass
    out = {"task": "K06", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"K06 passed={out['total_passed']} errors={len(errors_out)}", file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
