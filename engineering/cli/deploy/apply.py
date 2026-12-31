#!/usr/bin/env python3
"""K09 部署 CLI：apply（install/resume/upgrade，锁+步骤回执+断点恢复）与 verify（部署核验）。"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.k8s.planner import observer  # noqa: E402
from engineering.k8s.planner.core import canonical, digest_of  # noqa: E402
from engineering.k8s.release import model  # noqa: E402

TASK = "K09"
SCHEMA_VERSION = "1.0"
REJECT_CODES = {
    "INVALID_PLAN", "PLAN_DIGEST_MISMATCH", "PLAN_EXPIRED", "TARGET_DRIFT", "NAMESPACE_NOT_ALLOWED",
    "PROTECTED_NAMESPACE", "ARGO_CD_APPLICATION_DETECTED", "FOREIGN_RESOURCE_EXISTS",
    "ALREADY_INSTALLED_USE_UPGRADE", "INSTALL_IN_PROGRESS_USE_RESUME", "OLD_PLAN_DIGEST_REJECTED",
    "PLAN_STALE", "NO_INSTALLATION", "NOT_INSTALLED", "PLAN_UNCHANGED", "IMAGE_MISMATCH", "LOCK_HELD",
}


class DeployError(Exception):
    def __init__(self, code: str, detail=None):
        super().__init__(code)
        self.code = code
        self.detail = detail


class Interrupted(Exception):
    def __init__(self, fault: str):
        super().__init__(fault)
        self.fault = fault


def log(msg):
    print(f"[k09] {msg}", file=sys.stderr, flush=True)


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe",
              "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return c
    return shutil.which("kubectl") or "kubectl"


class Kube:
    def __init__(self, handoff: str | None, kubectl: str | None):
        self.handoff = handoff
        self.kubectl = kubectl or find_kubectl()
        self.kubeconfig = str(Path(handoff) / "kubeconfig.yaml") if handoff else None
        if not self.kubeconfig or not Path(self.kubeconfig).is_file():
            raise DeployError("KUBECONFIG_MISSING", "HH_K8S_HANDOFF or --handoff required")

    def run(self, args, timeout=60, input_text=None, request_timeout="30s"):
        cmd = [self.kubectl, "--kubeconfig", self.kubeconfig, f"--request-timeout={request_timeout}"] + args
        if input_text is not None:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, input=input_text.encode("utf-8"))
            return subprocess.CompletedProcess(p.args, p.returncode,
                                               p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"))
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)

    def json(self, args, timeout=60):
        p = self.run(args + ["-o", "json"], timeout=timeout)
        if p.returncode != 0:
            raise DeployError("KUBECTL_READ_FAILED", (p.stderr or p.stdout or "")[-200:])
        return json.loads(p.stdout)

    def live(self, kind, name, namespace):
        p = self.run(["get", kind, name, "-n", namespace, "-o", "json"])
        return json.loads(p.stdout) if p.returncode == 0 else None


def state_cm(install_id): return f"hh-release-state-{install_id}"
def lock_cm(install_id): return f"hh-release-lock-{install_id}"
def activation_cm(install_id): return f"hh-activation-{install_id}"


def get_state(kube, ns, install_id):
    cm = kube.live("configmap", state_cm(install_id), ns)
    if not cm:
        return None
    return json.loads(cm["data"]["state.json"])


def save_state(kube, ns, install_id, state):
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": state_cm(install_id), "namespace": ns,
                       "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh-framework/owner": "platform",
                                  "hh.local/component": "release-state", "hh.local/release": install_id}},
          "data": {"state.json": canonical(state)}}
    p = kube.run(["create", "-f", "-"], input_text=json.dumps(cm))
    if p.returncode != 0:
        live = kube.live("configmap", state_cm(install_id), ns)
        if not live:
            raise DeployError("STATE_SAVE_FAILED", (p.stderr or "")[-200:])
        cm["metadata"]["resourceVersion"] = live["metadata"]["resourceVersion"]
        p2 = kube.run(["replace", "-f", "-"], input_text=json.dumps(cm))
        if p2.returncode != 0:
            raise DeployError("STATE_SAVE_FAILED", (p2.stderr or "")[-200:])


def acquire_lock(kube, ns, install_id, holder, ttl):
    now = time.time()
    body = {"installId": install_id, "holder": holder, "acquiredAt": round(now, 3),
            "expiresAt": round(now + ttl, 3), "ttlSeconds": ttl}
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": lock_cm(install_id), "namespace": ns,
                       "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh-framework/owner": "platform",
                                  "hh.local/component": "release-lock", "hh.local/release": install_id}},
          "data": {"lock.json": canonical(body)}}
    p = kube.run(["create", "-f", "-"], input_text=json.dumps(cm))
    if p.returncode == 0:
        return {"acquired": True, "holder": holder, "ttlSeconds": ttl, "takeover": False, "released": False}
    live = kube.live("configmap", lock_cm(install_id), ns)
    if not live:
        raise DeployError("LOCK_FAILED", (p.stderr or "")[-200:])
    try:
        lock = json.loads(live["data"]["lock.json"])
    except Exception:
        lock = {}
    if now < float(lock.get("expiresAt", 0)):
        return {"acquired": False, "holder": holder, "heldBy": lock.get("holder"), "expiresAt": lock.get("expiresAt"),
                "ttlSeconds": ttl, "released": False}
    cm["metadata"]["resourceVersion"] = live["metadata"]["resourceVersion"]
    p2 = kube.run(["replace", "-f", "-"], input_text=json.dumps(cm))
    if p2.returncode == 0:
        return {"acquired": True, "holder": holder, "ttlSeconds": ttl, "takeover": True,
                "claimedFrom": lock.get("holder"), "released": False}
    return {"acquired": False, "holder": holder, "heldBy": lock.get("holder"), "ttlSeconds": ttl, "released": False}


def release_lock(kube, ns, install_id):
    kube.run(["delete", "configmap", lock_cm(install_id), "-n", ns, "--ignore-not-found=true", "--timeout=20s"])


def apply_object(kube, obj, namespace):
    last = None
    for _ in range(3):
        p = kube.run(["apply", "-f", "-"], input_text=json.dumps(obj, ensure_ascii=False))
        if p.returncode == 0:
            return
        last = p
        text = ((p.stderr or "") + (p.stdout or "")).lower()
        if not any(x in text for x in ("the object has been modified", "timeout", "timed out", "connection refused",
                                       "unable to upgrade connection", "eof", "try again", "too many requests")):
            break
        time.sleep(1.5)
    raise DeployError("APPLY_FAILED", {"object": obj.get("kind") + "/" + obj.get("metadata", {}).get("name", ""),
                                       "output": ((last.stderr if last else "") or (last.stdout if last else ""))[-300:]})


def capture_resources(kube, ns, plan):
    n = model.names(plan)
    backup = {}
    for kind, name in (("Deployment", n["server_deploy"]), ("Deployment", n["web_deploy"]),
                       ("ConfigMap", n["config"]), ("ConfigMap", n["page"]),
                       ("ConfigMap", n["routes"]), ("Service", n["server_service"]),
                       ("Service", n["web_service"])):
        live = kube.live(kind, name, ns)
        if live:
            backup[f"{kind}/{name}"] = live
    return backup


def restore_resources(kube, ns, backup):
    restored = []
    # 先恢复配置与 Service，再恢复 Deployment，避免回退新建的 Pod 挂载到过渡态配置
    ordered = sorted(backup.items(), key=lambda kv: (1 if kv[0].startswith("Deployment/") else 0, kv[0]))
    for key, saved in ordered:
        kind, name = key.split("/", 1)
        cur = kube.live(kind, name, ns)
        if not cur:
            continue
        obj = copy.deepcopy(saved)
        obj["metadata"]["resourceVersion"] = cur["metadata"]["resourceVersion"]
        for field in ("managedFields", "creationTimestamp", "generation", "selfLink"):
            obj["metadata"].pop(field, None)
        obj.pop("status", None)
        p = kube.run(["replace", "-f", "-"], input_text=json.dumps(obj, ensure_ascii=False))
        if p.returncode != 0:
            kube.run(["apply", "-f", "-"], input_text=json.dumps(saved, ensure_ascii=False))
        restored.append(key)
    # 回退后等待旧实例恢复就绪，避免紧接着的 verify 读到过渡态 Pod 或滞后的 Deployment 状态
    for key, saved in backup.items():
        if not key.startswith("Deployment/"):
            continue
        name = key.split("/", 1)[1]
        kube.run(["rollout", "status", f"deployment/{name}", "-n", ns, "--timeout=180s"],
                 timeout=200, request_timeout="190s")
        selector = ((saved.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
        replicas = int((saved.get("spec") or {}).get("replicas") or 1)
        label_sel = ",".join(f"{k}={v}" for k, v in selector.items())
        deadline = time.time() + 120
        while label_sel and time.time() < deadline:
            try:
                dep = kube.live("Deployment", name, ns) or {}
                meta = dep.get("metadata") or {}
                st = dep.get("status") or {}
                fresh = int(st.get("observedGeneration") or 0) >= int(meta.get("generation") or 0)
                status_ok = (fresh and int(st.get("updatedReplicas") or 0) == replicas
                             and int(st.get("readyReplicas") or 0) == replicas
                             and int(st.get("availableReplicas") or 0) == replicas
                             and int(st.get("replicas") or 0) == replicas)
                items = kube.json(["get", "pods", "-n", ns, "-l", label_sel]).get("items", [])
            except Exception:
                status_ok, items = False, []
            terminating = [p for p in items if (p.get("metadata") or {}).get("deletionTimestamp")]
            ready = [p for p in items if not (p.get("metadata") or {}).get("deletionTimestamp")
                     and any(c.get("type") == "Ready" and c.get("status") == "True"
                             for c in (p.get("status") or {}).get("conditions", []))]
            if status_ok and not terminating and len(ready) == replicas:
                break
            time.sleep(2)
    return restored


TRANSIENT_DB_ERRORS = ("container not found", "unable to upgrade connection", "connection refused",
                       "connection reset", "unable to connect", "timed out", "timeout", "i/o timeout",
                       "error during connect", "eof", "the database system is", "try again")


def wait_postgres_ready(kube, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = kube.run(["get", "pods", "-n", "hh-test", "-l", "app=postgres", "-o", "json"], timeout=20)
        if p.returncode == 0:
            try:
                for pod in json.loads(p.stdout).get("items", []):
                    st = pod.get("status") or {}
                    if st.get("phase") == "Running" and any(
                            c.get("type") == "Ready" and c.get("status") == "True" for c in st.get("conditions", [])):
                        return True
            except Exception:
                pass
        time.sleep(2)
    return False


def psql_migrator(kube, sql, timeout=45):
    last = None
    for _ in range(8):
        wait_postgres_ready(kube, 60)
        try:
            last = kube.run(["exec", "-n", "hh-test", "deploy/postgres", "-c", "postgres", "--",
                             "psql", "-U", "hh_migrator", "-d", "hh", "-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", sql],
                            timeout=timeout)
        except subprocess.TimeoutExpired:
            last = subprocess.CompletedProcess([], 1, "", "psql exec timeout")
        if last.returncode == 0:
            return last
        text = ((last.stderr or "") + (last.stdout or "")).lower()
        if not any(x in text for x in TRANSIENT_DB_ERRORS):
            return last
        time.sleep(3)
    return last


def migration_manifest(kube):
    p = psql_migrator(kube, "SELECT coalesce(string_agg(version||':'||checksum, ',' ORDER BY version), '') "
                            "FROM hh_k09_demo.release_migrations;")
    if p.returncode != 0:
        raise DeployError("MIGRATION_FAILED", (p.stderr or p.stdout or "")[-200:])
    return p.stdout.strip()


def step_migrate(kube, plan):
    ensure = psql_migrator(kube, "CREATE TABLE IF NOT EXISTS hh_k09_demo.release_migrations ("
                                 "version text PRIMARY KEY, script text NOT NULL, checksum text NOT NULL, "
                                 "applied_at timestamptz NOT NULL DEFAULT now());")
    if ensure.returncode != 0:
        raise DeployError("MIGRATION_FAILED", (ensure.stderr or "")[-200:])
    applied, already = [], []
    for item in sorted(plan["release"]["migrations"], key=lambda x: [int(p) for p in x["version"].split(".")]):
        v, script, checksum = item["version"], item["script"], item["checksum"]
        cur = psql_migrator(kube, f"SELECT coalesce((SELECT checksum FROM hh_k09_demo.release_migrations "
                                  f"WHERE version='{v}'), '');")
        existing = cur.stdout.strip()
        if existing and existing != checksum:
            raise DeployError("MIGRATION_CHECKSUM_CONFLICT", {"version": v})
        if existing:
            already.append(v)
            continue
        ins = psql_migrator(kube, f"INSERT INTO hh_k09_demo.release_migrations(version,script,checksum) "
                                  f"VALUES ('{v}','{script}','{checksum}') ON CONFLICT (version) DO NOTHING RETURNING version;")
        if ins.returncode != 0:
            raise DeployError("MIGRATION_FAILED", (ins.stderr or "")[-200:])
        (applied if ins.stdout.strip() == v else already).append(v)
    manifest = migration_manifest(kube)
    return {"applied": applied, "alreadyApplied": already, "manifest": manifest,
            "manifestDigest": digest_of(manifest), "totalVersions": len(plan["release"]["migrations"])}


def step_config(kube, plan):
    ns = plan["target"]["namespace"]
    n = model.names(plan)
    res = model.render_resources(plan)
    for cm in res["configmaps"]:
        apply_object(kube, cm, ns)
    live = kube.live("configmap", n["config"], ns)
    data = (live or {}).get("data") or {}
    expected = model.config_data(plan)
    expected_digest = plan["release"]["config"]["expectedDigest"]
    if data != expected or data.get("config-version") != str(plan["release"]["config"]["version"]) \
            or digest_of(data) != expected_digest:
        raise DeployError("CONFIG_VERSION_MISMATCH", {
            "deployedConfigVersion": data.get("config-version"),
            "declaredConfigVersion": str(plan["release"]["config"]["version"]),
            "actualDigest": digest_of(data), "expectedDigest": expected_digest})
    return {"configVersion": data.get("config-version"), "configDigest": digest_of(data),
            "expectedDigest": expected_digest, "configMap": n["config"]}


def step_workloads(kube, plan, readiness_timeout):
    ns = plan["target"]["namespace"]
    n = model.names(plan)
    res = model.render_resources(plan)
    for svc in res["services"]:
        apply_object(kube, svc, ns)
    for dep in res["deployments"]:
        apply_object(kube, dep, ns)
    for dep_name, expect in ((n["web_deploy"], 1), (n["server_deploy"], int(plan["release"]["replicas"]))):
        p = kube.run(["rollout", "status", f"deployment/{dep_name}", "-n", ns, f"--timeout={readiness_timeout}s"],
                     timeout=readiness_timeout + 20, request_timeout=f"{readiness_timeout + 10}s")
        if p.returncode != 0:
            raise DeployError("READINESS_TIMEOUT", {"deployment": dep_name, "timeoutSeconds": readiness_timeout,
                                                    "output": (p.stderr or p.stdout or "")[-300:]})
    live = kube.json(["get", "deployment", n["server_deploy"], "-n", ns])
    ready = int((live.get("status") or {}).get("readyReplicas") or 0)
    return {"webReady": 1, "serverReady": ready, "readinessTimeoutSeconds": readiness_timeout}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Forward:
    def __init__(self, kube, ns, service, remote_port):
        self.kube, self.ns, self.service, self.remote = kube, ns, service, remote_port
        self.port = free_port()
        self.proc = None

    def __enter__(self):
        self.proc = subprocess.Popen([self.kube.kubectl, "--kubeconfig", self.kube.kubeconfig, "-n", self.ns,
                                      "port-forward", f"svc/{self.service}", f"{self.port}:{self.remote}",
                                      "--address", "127.0.0.1"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                    return self
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.3)
        raise DeployError("PORT_FORWARD_FAILED", self.service)

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()


def http_get(port, path, headers=None, timeout=8):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def step_verify(kube, plan, require_traffic=False):
    ns = plan["target"]["namespace"]
    n = model.names(plan)
    rel = plan["release"]
    probe_ref = rel["config"]["probeRef"]
    server_live = kube.live("Deployment", n["server_deploy"], ns)
    web_live = kube.live("Deployment", n["web_deploy"], ns)
    if not server_live or not web_live:
        raise DeployError("WORKLOAD_MISSING", {"server": bool(server_live), "web": bool(web_live)})
    s_status = server_live.get("status") or {}
    s_spec = server_live.get("spec") or {}
    w_status = web_live.get("status") or {}
    instances = int(s_status.get("readyReplicas") or 0)
    if s_spec.get("replicas") != int(rel["replicas"]) or instances != int(rel["replicas"]) \
            or int(s_status.get("availableReplicas") or 0) != int(rel["replicas"]) \
            or s_status.get("observedGeneration", 0) < (server_live.get("metadata") or {}).get("generation", 0):
        raise DeployError("INSTANCE_MISMATCH", {"expectedReplicas": int(rel["replicas"]), "readyReplicas": instances,
                                                "availableReplicas": s_status.get("availableReplicas")})
    if int(w_status.get("readyReplicas") or 0) < 1:
        raise DeployError("INSTANCE_MISMATCH", {"web": "not-ready"})
    pods = kube.json(["get", "pods", "-n", ns, "-l", f"app={n['server_deploy']}"])["items"]
    ready_pods = [p for p in pods if any(c.get("type") == "Ready" and c.get("status") == "True"
                                         for c in (p.get("status") or {}).get("conditions", []))]
    expected_image = rel["image"]["repository"] + ":" + rel["image"]["tag"]
    bad_images = []
    server_labels = (server_live.get("metadata") or {}).get("labels") or {}
    if server_labels.get("hh.local/plan-digest") != model.plan_label(plan):
        raise DeployError("INSTANCE_MISMATCH", {"deployment_plan_digest": server_labels.get("hh.local/plan-digest")})
    for pod in ready_pods:
        for c in ((pod.get("spec") or {}).get("containers") or []):
            if c.get("image") != expected_image:
                bad_images.append(c.get("image"))
    if bad_images:
        raise DeployError("IMAGE_MISMATCH", {"expectedImage": expected_image, "badImages": bad_images})
    cfg_live = kube.live("configmap", n["config"], ns)
    cfg_data = (cfg_live or {}).get("data") or {}
    modules = json.loads(cfg_data.get("modules.json") or "{}").get("enabled", [])
    if modules != sorted(rel["modules"]) or cfg_data.get("config-version") != str(rel["config"]["version"]):
        raise DeployError("CONFIG_MISMATCH", {"modules": modules, "configVersion": cfg_data.get("config-version")})
    headers = {"X-Probe-Ref": probe_ref}
    with Forward(kube, ns, n["server_service"], 8080) as fwd:
        try:
            st, body = http_get(fwd.port, "/v1/version", headers)
            version_doc = json.loads(body)
            st_ready, body_ready = http_get(fwd.port, "/v1/health/ready", headers)
            ready_doc = json.loads(body_ready)
            st_live, body_live = http_get(fwd.port, "/v1/health/live", headers)
            live_doc = json.loads(body_live)
        except Exception as exc:
            raise DeployError("BUSINESS_PROBE_FAILED", type(exc).__name__)
    if version_doc.get("version") != str(rel["version"]):
        raise DeployError("BUSINESS_READBACK_MISMATCH", {"field": "version", "expected": str(rel["version"]),
                                                         "actual": version_doc.get("version")})
    actual_digest = str(version_doc.get("digest") or "")
    if not actual_digest.startswith("sha256:"):
        actual_digest = "sha256:" + actual_digest
    if actual_digest != rel["image"]["digest"]:
        raise DeployError("IMAGE_MISMATCH", {"field": "runtimeDigest", "expected": rel["image"]["digest"],
                                             "actual": actual_digest})
    if st_ready != 200 or ready_doc.get("status") != "READY" or st_live != 200 or live_doc.get("status") != "UP":
        raise DeployError("BUSINESS_READBACK_MISMATCH", {"ready": ready_doc, "live": live_doc})
    with Forward(kube, ns, n["web_service"], 80) as fwd:
        try:
            st_page, page = http_get(fwd.port, "/")
        except Exception as exc:
            raise DeployError("BUSINESS_PROBE_FAILED", type(exc).__name__)
    for marker in ("entry=k09-sandbox", f"version={rel['version']}", f"config={rel['config']['version']}",
                   f"plan={str(plan['planDigest'])[:19]}"):
        if st_page != 200 or marker not in page:
            raise DeployError("BUSINESS_READBACK_MISMATCH", {"pageStatus": st_page, "missingMarker": marker})
    manifest = migration_manifest(kube)
    expected_manifest = ",".join(f"{m['version']}:{m['checksum']}"
                                 for m in sorted(rel["migrations"], key=lambda x: [int(p) for p in x["version"].split(".")]))
    if manifest != expected_manifest:
        raise DeployError("MIGRATION_MISMATCH", {"expected": expected_manifest, "actual": manifest})
    if require_traffic:
        routes = kube.live("configmap", n["routes"], ns)
        active = json.loads((routes or {}).get("data", {}).get("routes.json") or "{}").get("activePlanDigest")
        if active != plan["planDigest"]:
            raise DeployError("ROUTE_MISMATCH", {"activePlanDigest": active, "planDigest": plan["planDigest"]})
    return {"verified": True, "instances": instances, "version": version_doc.get("version"),
            "runtimeDigest": actual_digest, "image": expected_image,
            "pageStatus": st_page, "readyStatus": ready_doc.get("status"), "liveStatus": live_doc.get("status"),
            "modules": modules, "configVersion": cfg_data.get("config-version"),
            "migrationManifest": manifest, "migrationDigest": digest_of(manifest),
            "configDigest": digest_of(cfg_data), "routeChecked": require_traffic}


def step_open_traffic(kube, plan):
    ns = plan["target"]["namespace"]
    n = model.names(plan)
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": n["routes"], "namespace": ns,
                       "labels": model.labels(plan, "routes", "hh-release-routes")},
          "data": {"routes.json": model.routes_data(plan)}}
    apply_object(kube, cm, ns)
    live = kube.live("configmap", n["routes"], ns)
    actual = (live or {}).get("data", {}).get("routes.json")
    if actual != model.routes_data(plan):
        raise DeployError("ROUTE_READBACK_MISMATCH", None)
    return {"trafficOpened": True, "activePlanDigest": plan["planDigest"],
            "activeVersion": str(plan["release"]["version"]), "routeCount": 2}


def step_activate_first(kube, plan):
    ns = plan["target"]["namespace"]
    existing = kube.live("configmap", activation_cm(plan["installId"]), ns)
    if existing:
        return {"activated": False, "already": True, "installId": plan["installId"],
                "planDigest": (json.loads(existing["data"]["activation.json"]) or {}).get("planDigest"),
                "enabled": False, "adminGranted": False}
    rec = model.activation_record(plan)
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": activation_cm(plan["installId"]), "namespace": ns,
                       "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh-framework/owner": "platform",
                                  "hh.local/component": "release-activation", "hh.local/release": plan["installId"]}},
          "data": {"activation.json": canonical(rec)}}
    apply_object(kube, cm, ns)
    return {"activated": True, "installId": plan["installId"], "planDigest": plan["planDigest"],
            "enabled": False, "adapter": "synthetic", "adminGranted": False}


def build_receipt(plan, state):
    steps = state.get("steps") or {}
    mig = (steps.get("migrate") or {}).get("receipt") or {}
    cfg = (steps.get("config") or {}).get("receipt") or {}
    ver = (steps.get("verify") or {}).get("receipt") or {}
    act = (steps.get("activate-first") or {}).get("receipt") or {}
    rel = plan["release"]
    return {
        "planDigest": plan["planDigest"], "installId": plan["installId"],
        "staticDigest": digest_of({"image": rel["image"], "version": rel["version"], "page": rel["page"]}),
        "configDigest": cfg.get("configDigest") or model.config_digest(plan),
        "modulesDigest": digest_of(sorted(rel["modules"])),
        "migrationDigest": mig.get("manifestDigest") or digest_of(migration_manifest_from_plan(plan)),
        "runtimeDigest": ver.get("runtimeDigest"),
        "version": ver.get("version"), "instances": ver.get("instances"),
        "modules": sorted(rel["modules"]), "migrations": [m["version"] for m in rel["migrations"]],
        "verified": bool(ver.get("verified")), "routeActivePlanDigest": plan["planDigest"],
        "activation": {"enabled": False, "adminGranted": False,
                       "firstActivation": bool(act.get("activated")) and plan.get("installId") is not None,
                       "boundPlanDigest": act.get("planDigest")},
    }


def migration_manifest_from_plan(plan):
    return ",".join(f"{m['version']}:{m['checksum']}"
                    for m in sorted(plan["release"]["migrations"],
                                    key=lambda x: [int(p) for p in x["version"].split(".")]))


class Runner:
    def __init__(self, args, plan, kube):
        self.args, self.plan, self.kube = args, plan, kube
        self.ns = plan["target"]["namespace"]
        self.install_id = plan["installId"]

    def preflight(self):
        a, plan, kube = self.args, self.plan, self.kube
        shape = model.validate_plan_shape(plan)
        if shape:
            raise DeployError("INVALID_PLAN", shape)
        computed = model.plan_digest(plan)
        if plan.get("planDigest") != computed or computed != a.expected_digest:
            raise DeployError("PLAN_DIGEST_MISMATCH", {"declared": plan.get("planDigest"), "computed": computed,
                                                       "expected": a.expected_digest})
        expires = plan.get("expiresAt")
        if expires:
            try:
                exp = dt.datetime.fromisoformat(expires.replace("Z", "+00:00"))
                if dt.datetime.now(dt.timezone.utc) > exp:
                    raise DeployError("PLAN_EXPIRED", {"expiresAt": expires})
            except DeployError:
                raise
            except Exception:
                raise DeployError("INVALID_PLAN", {"location": "expiresAt"})
        live_uid = observer.read_cluster_uid(handoff=kube.handoff, kubectl=kube.kubectl)
        if live_uid != plan["target"]["clusterUid"] or live_uid != a.target_uid:
            raise DeployError("TARGET_DRIFT", {"targetMatch": False})
        if self.ns in model.NS_PROTECTED:
            raise DeployError("PROTECTED_NAMESPACE", {"namespace": self.ns})
        if self.ns not in model.NS_ALLOWED or plan["target"]["namespace"] != a.namespace:
            raise DeployError("NAMESPACE_NOT_ALLOWED", {"namespace": a.namespace})
        for item in plan["release"]["migrations"]:
            if not re.match(r"^[0-9]+(\.[0-9]+)*$", str(item.get("version", ""))) \
                    or not re.match(r"^[A-Za-z0-9_.-]+$", str(item.get("script", ""))) \
                    or not re.match(r"^sha256:[0-9a-f]{64}$", str(item.get("checksum", ""))):
                raise DeployError("INVALID_PLAN", {"location": "release.migrations"})
        # ownership / Argo CD guard: existing resource with our planned names must belong to this release
        n = model.names(plan)
        planned = [("ConfigMap", n["page"]), ("ConfigMap", n["config"]), ("Deployment", n["web_deploy"]),
                   ("Deployment", n["server_deploy"]), ("Service", n["web_service"]), ("Service", n["server_service"])]
        foreign, argo = [], []
        for kind, name in planned:
            live = kube.live(kind, name, self.ns)
            if not live:
                continue
            labels = (live.get("metadata") or {}).get("labels") or {}
            if labels.get("argocd.argoproj.io/instance") or (live.get("metadata") or {}).get("annotations", {}).get("argocd.argoproj.io/tracking-id"):
                argo.append(f"{kind}/{name}")
            elif labels.get("hh.local/release") != self.install_id:
                foreign.append(f"{kind}/{name}")
        if argo:
            raise DeployError("ARGO_CD_APPLICATION_DETECTED", {"resources": argo})
        if foreign:
            raise DeployError("FOREIGN_RESOURCE_EXISTS", {"resources": foreign})
        prev = get_state(kube, self.ns, self.install_id)
        intent = a.intent
        if intent == "install":
            if prev is None:
                return {"action": "proceed", "previous": None, "planDigest": computed}
            if prev.get("status") == "complete" and prev.get("planDigest") == computed:
                return {"action": "noop", "previous": prev, "reason": "ALREADY_INSTALLED_SAME_PLAN"}
            if prev.get("status") == "in_progress" and prev.get("planDigest") == computed:
                raise DeployError("INSTALL_IN_PROGRESS_USE_RESUME", {"installId": self.install_id})
            raise DeployError("ALREADY_INSTALLED_USE_UPGRADE", {"installedPlanDigest": prev.get("planDigest")})
        if prev is None:
            raise DeployError("NO_INSTALLATION" if intent == "resume" else "NOT_INSTALLED", {"installId": self.install_id})
        if computed in (prev.get("appliedDigests") or []) and computed != prev.get("planDigest"):
            raise DeployError("OLD_PLAN_DIGEST_REJECTED", {"planDigest": computed})
        if intent == "resume":
            if prev.get("planDigest") != computed:
                raise DeployError("PLAN_STALE", {"statePlanDigest": prev.get("planDigest"), "planDigest": computed})
            if prev.get("status") == "complete":
                return {"action": "noop", "previous": prev, "reason": "ALREADY_COMPLETE"}
            return {"action": "proceed", "previous": prev, "planDigest": computed}
        # upgrade
        if prev.get("status") != "complete":
            raise DeployError("NOT_INSTALLED", {"stateStatus": prev.get("status")})
        if prev.get("planDigest") == computed:
            raise DeployError("PLAN_UNCHANGED", None)
        old_img = (prev.get("release") or {}).get("image") or {}
        old_actual = (prev.get("receipt") or {}).get("runtimeDigest")
        new_img = plan["release"]["image"]
        if old_img.get("tag") == new_img.get("tag") and old_actual and old_actual != new_img.get("digest"):
            raise DeployError("IMAGE_MISMATCH", {"declaredDigest": new_img.get("digest"), "deployedRuntimeDigest": old_actual})
        return {"action": "proceed", "previous": prev, "planDigest": computed}

    def run(self, decision):
        a, plan, kube, ns = self.args, self.plan, self.kube, self.ns
        intent = a.intent
        if decision["action"] == "noop":
            prev = decision["previous"]
            return 0, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": True, "intent": intent,
                       "uid": plan["target"]["clusterUid"], "digest": plan["planDigest"],
                       "changed": False, "alreadyInstalled": intent == "install", "alreadyComplete": True,
                       "steps": [], "lock": {"acquired": False, "released": False}, "verified": True,
                       "reason": decision["reason"], "receipt": prev.get("receipt")}
        prev = decision.get("previous")
        holder = f"{intent}-{secrets.token_hex(4)}"
        lock = acquire_lock(kube, ns, self.install_id, holder, a.lock_ttl)
        if not lock["acquired"]:
            return 4, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": intent, "code": "LOCK_HELD",
                       "uid": plan["target"]["clusterUid"], "digest": plan["planDigest"], "lock": lock,
                       "steps": [], "verified": False}
        backup = capture_resources(kube, ns, plan) if prev is not None or intent == "upgrade" else {}
        if intent == "upgrade":
            state = {"schemaVersion": SCHEMA_VERSION, "installId": self.install_id,
                     "clusterUid": plan["target"]["clusterUid"], "namespace": ns,
                     "planDigest": plan["planDigest"], "intent": intent, "status": "in_progress",
                     "steps": {}, "release": plan["release"], "receipt": None,
                     "appliedDigests": sorted(set((prev.get("appliedDigests") or []) + [plan["planDigest"]])),
                     "activated": bool(prev.get("activated")), "previousPlanDigest": prev.get("planDigest")}
        elif intent == "resume":
            state = copy.deepcopy(prev)
            state["intent"] = "resume"
            state["status"] = "in_progress"
            state["lockHolder"] = holder
        else:
            state = {"schemaVersion": SCHEMA_VERSION, "installId": self.install_id,
                     "clusterUid": plan["target"]["clusterUid"], "namespace": ns,
                     "planDigest": plan["planDigest"], "intent": intent, "status": "in_progress",
                     "steps": {}, "release": plan["release"], "receipt": None,
                     "appliedDigests": [plan["planDigest"]], "activated": False, "lockHolder": holder}
        out_steps = []
        order = ["migrate", "config", "workloads", "verify", "open-traffic", "activate-first", "receipt"]
        if intent == "upgrade":
            order = ["migrate", "config", "workloads", "verify", "open-traffic", "receipt"]
        try:
            save_state(kube, ns, self.install_id, state)
            for name in order:
                saved = (state.get("steps") or {}).get(name) or {}
                if intent == "resume" and saved.get("status") == "done" and name != "receipt":
                    out_steps.append({"name": name, "status": "skipped", "receipt": saved.get("receipt")})
                    continue
                if name == "migrate":
                    receipt = step_migrate(kube, plan)
                elif name == "config":
                    receipt = step_config(kube, plan)
                elif name == "workloads":
                    receipt = step_workloads(kube, plan, a.readiness_timeout)
                elif name == "verify":
                    receipt = step_verify(kube, plan, require_traffic=False)
                elif name == "open-traffic":
                    receipt = step_open_traffic(kube, plan)
                elif name == "activate-first":
                    receipt = step_activate_first(kube, plan)
                else:
                    receipt = build_receipt(plan, state)
                    state["steps"][name] = {"status": "done", "receipt": receipt}
                    state["status"] = "complete"
                    state["activated"] = True
                    state["receipt"] = receipt
                    save_state(kube, ns, self.install_id, state)
                    out_steps.append({"name": name, "status": "done", "receipt": receipt})
                    break
                state.setdefault("steps", {})[name] = {"status": "done", "receipt": receipt}
                state["lockHolder"] = holder
                save_state(kube, ns, self.install_id, state)
                out_steps.append({"name": name, "status": "done", "receipt": receipt})
                if a.fault_inject == "after-migrate" and name == "migrate":
                    raise Interrupted("after-migrate")
                if a.fault_inject == "after-start" and name == "workloads":
                    raise Interrupted("after-start")
            if intent == "upgrade":
                act = kube.live("configmap", activation_cm(self.install_id), ns)
                out_steps.append({"name": "activate-first", "status": "skipped-upgrade",
                                  "receipt": {"reason": "UPGRADE_DOES_NOT_REENTER_FIRST_ACTIVATION",
                                              "activationPreserved": bool(act), "adminGranted": False}})
            v = (state.get("steps") or {}).get("verify", {}).get("receipt") or {}
            verified = bool(v.get("verified")) and state.get("status") == "complete"
            release_lock(kube, ns, self.install_id)
            lock["released"] = True
            return 0, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": True, "intent": intent,
                       "uid": plan["target"]["clusterUid"], "digest": plan["planDigest"], "changed": True,
                       "steps": out_steps, "lock": lock, "verified": verified,
                       "receipt": state.get("receipt")}
        except Interrupted as intr:
            # simulate crash: keep lock & saved progress state
            return 66, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": intent,
                        "code": "INTERRUPTED", "fault": intr.fault, "uid": plan["target"]["clusterUid"],
                        "digest": plan["planDigest"], "steps": out_steps, "lock": lock,
                        "stateSaved": True, "verified": False}
        except DeployError as exc:
            if intent == "upgrade" and prev is not None:
                restored = restore_resources(kube, ns, backup)
                save_state(kube, ns, self.install_id, prev)
            elif intent == "resume" and prev is not None:
                # keep progress state so next resume continues; resources mutated in this attempt are idempotent
                pass
            release_lock(kube, ns, self.install_id)
            lock["released"] = True
            return (4 if exc.code in REJECT_CODES else 5), {
                "schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": intent,
                "code": exc.code, "detail": exc.detail, "uid": plan["target"]["clusterUid"],
                "digest": plan["planDigest"], "steps": out_steps, "lock": lock, "verified": False,
                "preservedPrevious": bool(prev is not None and intent == "upgrade")}


def load_plan(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_apply(args):
    plan = load_plan(args.plan)
    kube = Kube(args.handoff, args.kubectl)
    runner = Runner(args, plan, kube)
    try:
        decision = runner.preflight()
    except DeployError as exc:
        return (4 if exc.code in REJECT_CODES else 5), {
            "schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": args.intent,
            "code": exc.code, "detail": exc.detail, "uid": args.target_uid, "digest": plan.get("planDigest"),
            "steps": [], "lock": {"acquired": False, "released": False}, "verified": False}
    return runner.run(decision)


def cmd_verify(args):
    plan = load_plan(args.plan)
    kube = Kube(args.handoff, args.kubectl)
    ns = plan.get("target", {}).get("namespace")
    computed = model.plan_digest(plan)
    if plan.get("planDigest") != computed or computed != args.expected_digest:
        return 4, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": "verify",
                   "code": "PLAN_DIGEST_MISMATCH", "uid": args.target_uid, "digest": plan.get("planDigest"),
                   "steps": [], "verified": False}
    live_uid = observer.read_cluster_uid(handoff=kube.handoff, kubectl=kube.kubectl)
    if live_uid != plan["target"]["clusterUid"] or live_uid != args.target_uid:
        return 4, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": "verify",
                   "code": "TARGET_DRIFT", "uid": args.target_uid, "digest": plan["planDigest"],
                   "steps": [], "verified": False}
    state = get_state(kube, ns, plan["installId"])
    if not state or state.get("status") != "complete" or state.get("planDigest") != plan["planDigest"]:
        return 4, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": "verify",
                   "code": "VERIFY_STATE_MISMATCH", "uid": args.target_uid, "digest": plan["planDigest"],
                   "steps": [], "verified": False}
    try:
        receipt = step_verify(kube, plan, require_traffic=True)
    except DeployError as exc:
        return (4 if exc.code in REJECT_CODES else 5), {
            "schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "intent": "verify", "code": exc.code,
            "detail": exc.detail, "uid": args.target_uid, "digest": plan["planDigest"],
            "steps": [{"name": "verify", "status": "failed"}], "locked": False, "verified": False}
    return 0, {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": True, "intent": "verify",
               "uid": args.target_uid, "digest": plan["planDigest"],
               "steps": [{"name": "verify", "status": "done", "receipt": receipt}],
               "lock": {"acquired": False, "released": False}, "verified": True, "receipt": state.get("receipt"),
               "verify": receipt}


def build_parser():
    ap = argparse.ArgumentParser(prog="hh-cli deploy")
    sub = ap.add_subparsers(dest="command", required=True)
    a = sub.add_parser("apply", help="install/resume/upgrade 本地发布")
    a.add_argument("--intent", choices=["install", "resume", "upgrade"], required=True)
    a.add_argument("--plan", required=True)
    a.add_argument("--expected-digest", required=True)
    a.add_argument("--target-uid", required=True)
    a.add_argument("--namespace", required=True)
    a.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    a.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    a.add_argument("--lock-ttl", type=float, default=60.0)
    a.add_argument("--readiness-timeout", type=int, default=120)
    a.add_argument("--fault-inject", choices=["after-migrate", "after-start"], default=None)
    v = sub.add_parser("verify", help="独立部署核验")
    v.add_argument("--plan", required=True)
    v.add_argument("--expected-digest", required=True)
    v.add_argument("--target-uid", required=True)
    v.add_argument("--namespace")
    v.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    v.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        code, payload = cmd_apply(args) if args.command == "apply" else cmd_verify(args)
    except Exception as exc:  # noqa: BLE001
        payload = {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": False, "code": "INTERNAL_ERROR",
                   "detail": type(exc).__name__ + ":" + str(exc)[:200], "verified": False}
        code = 1
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
