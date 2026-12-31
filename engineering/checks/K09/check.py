#!/usr/bin/env python3
"""K09 首次安装、断点恢复与部署核验：真实发布 hh-dev 最小页面/后端、锁、回执、中断续跑与反例。"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.k8s.planner import observer  # noqa: E402
from engineering.k8s.planner.core import canonical, digest_of  # noqa: E402
from engineering.k8s.release import model  # noqa: E402

NS = "hh-dev"
SCHEMA = "hh_k09_demo"
suites = {"AC01": {}, "AC02": {}, "AC03": {}, "AC04": {}, "V3-D04": {}}
errors_out = []
KUBECTL = None
KUBECONFIG = None
HANDOFF = None
UID = None


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def log(msg):
    print(f"[k09] {msg}", file=sys.stderr, flush=True)


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe",
              "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return c
    return "kubectl"


def kube(*args, input_text=None, timeout=60):
    cmd = [KUBECTL, "--kubeconfig", KUBECONFIG, "--request-timeout=30s"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          input=input_text, timeout=timeout)


def kube_json(*args):
    p = kube(*args, "-o", "json")
    return json.loads(p.stdout) if p.returncode == 0 else None


def run_deploy(args, timeout=420):
    cmd = [sys.executable, "-B", "-m", "engineering.cli.deploy.apply"] + list(args)
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    payload = None
    if (proc.stdout or "").strip():
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:
            payload = None
    return {"rc": proc.returncode, "payload": payload, "stderr": (proc.stderr or "")[-400:],
            "stdout": (proc.stdout or "")[-800:]}


def popen_deploy(args):
    cmd = [sys.executable, "-B", "-m", "engineering.cli.deploy.apply"] + list(args)
    return subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")


def parse_proc(proc, timeout=420):
    out, err = proc.communicate(timeout=timeout)
    payload = None
    if (out or "").strip():
        try:
            payload = json.loads(out.strip().splitlines()[-1])
        except Exception:
            payload = None
    return {"rc": proc.returncode, "payload": payload, "stderr": (err or "")[-400:]}


def deploy_args(intent, path, plan, extra=None):
    return ["apply", "--intent", intent, "--plan", str(path), "--expected-digest", plan["planDigest"],
            "--target-uid", UID, "--namespace", NS, "--handoff", HANDOFF, "--kubectl", KUBECTL] + (extra or [])


def verify_args(path, plan):
    return ["verify", "--plan", str(path), "--expected-digest", plan["planDigest"], "--target-uid", UID,
            "--namespace", NS, "--handoff", HANDOFF, "--kubectl", KUBECTL]


def make_plan(install_id, version="0.1.0", config_version="v1", probe_ref=None, replicas=2,
              modules=("boot", "probe"), digest=None, migrations=None, expires="2030-01-01T00:00:00Z",
              expected_digest_override=None):
    probe_ref = probe_ref or ("k09-probe-" + install_id[-6:])
    migs = migrations or [{"version": "1", "script": "V1__k09_baseline.sql", "checksum": "sha256:" + "3" * 64}]
    plan = {
        "schemaVersion": "1.0", "kind": "ReleasePlan", "installId": install_id,
        "target": {"clusterUid": UID, "namespace": NS},
        "release": {
            "version": version, "replicas": replicas,
            "image": {"repository": model.SERVER_REPOSITORY, "tag": model.SERVER_TAG,
                      "digest": digest or model.SERVER_JAR_DIGEST},
            "config": {"version": config_version, "probeRef": probe_ref},
            "modules": list(modules), "page": {"title": "HH Framework Sandbox", "marker": "entry=k09-sandbox"},
            "migrations": migs,
        },
        "expiresAt": expires,
    }
    plan["release"]["config"]["expectedDigest"] = expected_digest_override or model.config_digest(plan)
    return model.seal_plan(plan)


def write_plan(td, name, plan):
    path = Path(td) / name
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def get_state(install_id):
    cm = kube_json("get", "configmap", f"hh-release-state-{install_id}", "-n", NS)
    return json.loads(cm["data"]["state.json"]) if cm else None


TRANSIENT_DB_ERRORS = ("container not found", "unable to upgrade connection", "connection refused",
                       "connection reset", "unable to connect", "timed out", "timeout", "i/o timeout",
                       "error during connect", "eof", "the database system is", "try again")


def wait_postgres_ready(timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = kube("get", "pods", "-n", "hh-test", "-l", "app=postgres", "-o", "json", timeout=20)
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


def psql_owner(sql):
    last = None
    for _ in range(8):
        wait_postgres_ready(60)
        try:
            last = kube("exec", "-n", "hh-test", "deploy/postgres", "-c", "postgres", "--", "psql", "-U", "hh_owner",
                        "-d", "hh", "-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", sql, timeout=45)
        except subprocess.TimeoutExpired:
            last = subprocess.CompletedProcess([], 1, "", "psql exec timeout")
        if last.returncode == 0:
            return last
        text = ((last.stderr or "") + (last.stdout or "")).lower()
        if not any(x in text for x in TRANSIENT_DB_ERRORS):
            return last
        time.sleep(3)
    return last


def psql_migrator(sql):
    last = None
    for _ in range(8):
        wait_postgres_ready(60)
        try:
            last = kube("exec", "-n", "hh-test", "deploy/postgres", "-c", "postgres", "--", "psql", "-U", "hh_migrator",
                        "-d", "hh", "-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", sql, timeout=45)
        except subprocess.TimeoutExpired:
            last = subprocess.CompletedProcess([], 1, "", "psql exec timeout")
        if last.returncode == 0:
            return last
        text = ((last.stderr or "") + (last.stdout or "")).lower()
        if not any(x in text for x in TRANSIENT_DB_ERRORS):
            return last
        time.sleep(3)
    return last


def ledger_rows():
    p = psql_migrator("SELECT count(*) FROM hh_k09_demo.release_migrations;")
    return p.stdout.strip() if p.returncode == 0 else "ERROR:" + (p.stderr or "")[-80:]


def snapshot_plan(plan):
    n = model.names(plan)
    names = {
        "ConfigMap": [n["page"], n["config"], n["routes"], f"hh-release-state-{plan['installId']}",
                      f"hh-activation-{plan['installId']}"],
        "Deployment": [n["web_deploy"], n["server_deploy"]],
        "Service": [n["web_service"], n["server_service"]],
    }
    out = {}
    for kind, items in names.items():
        for name in items:
            live = kube_json("get", kind.lower(), name, "-n", NS)
            if live:
                meta = live["metadata"]
                out[f"{kind}/{name}"] = hashlib.sha256(canonical({
                    "uid": meta.get("uid"), "rv": meta.get("resourceVersion"),
                    "labels": meta.get("labels"), "spec": live.get("spec"), "data": live.get("data")}).encode()).hexdigest()
    return out


def server_pods(plan):
    n = model.names(plan)
    items = (kube_json("get", "pods", "-n", NS, "-l", f"app={n['server_deploy']}") or {}).get("items", [])
    return [p for p in items if p.get("status", {}).get("phase") == "Running"
            and any(c.get("type") == "Ready" and c.get("status") == "True" for c in p.get("status", {}).get("conditions", []))]


def wait_server_ready(plan, expect=2, timeout=220):
    deadline = time.time() + timeout
    while time.time() < deadline:
        pods = server_pods(plan)
        dep = kube_json("get", "deployment", model.names(plan)["server_deploy"], "-n", NS)
        ready = int(((dep or {}).get("status") or {}).get("readyReplicas") or 0)
        if len(pods) >= expect and ready >= expect:
            return pods
        time.sleep(3)
    return []


def route_active(plan):
    cm = kube_json("get", "configmap", model.names(plan)["routes"], "-n", NS)
    if not cm:
        return None
    try:
        return json.loads(cm["data"]["routes.json"]).get("activePlanDigest")
    except Exception:
        return None


def activation_record(plan):
    cm = kube_json("get", "configmap", f"hh-activation-{plan['installId']}", "-n", NS)
    return json.loads(cm["data"]["activation.json"]) if cm else None


def cleanup_install(install_id):
    for kind in ("deployment", "service"):
        for suffix in ("web", "server"):
            kube("delete", kind, f"hh-{install_id}-{suffix}", "-n", NS, "--ignore-not-found=true",
                 "--grace-period=1", "--timeout=30s", timeout=45)
    for cm in (f"hh-{install_id}-page", f"hh-{install_id}-config", f"hh-{install_id}-routes",
               f"hh-release-state-{install_id}", f"hh-release-lock-{install_id}", f"hh-activation-{install_id}"):
        kube("delete", "configmap", cm, "-n", NS, "--ignore-not-found=true", "--timeout=20s", timeout=30)


def main():
    global KUBECTL, KUBECONFIG, HANDOFF, UID
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    HANDOFF = args.handoff
    KUBECTL = args.kubectl or find_kubectl()
    if not HANDOFF or not (Path(HANDOFF) / "kubeconfig.yaml").is_file():
        print(json.dumps({"task": "K09", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}))
        return 2
    KUBECONFIG = str(Path(HANDOFF) / "kubeconfig.yaml")
    UID = observer.read_cluster_uid(handoff=HANDOFF, kubectl=KUBECTL)
    uid_hash = "sha256:" + hashlib.sha256(UID.encode()).hexdigest()[:16]
    sfx = secrets.token_hex(3)
    main_id = f"k09-main-{sfx}"
    exp_id = f"k09-exp-{sfx}"
    tam_id = f"k09-tam-{sfx}"
    argo_id = f"k09-argo-{sfx}"
    is_id = f"k09-start-{sfx}"
    inter_id = f"k09-conc-{sfx}"
    cleanup_ids = [main_id, exp_id, tam_id, argo_id, is_id, inter_id]
    try:
        log("prepare schema and plans")
        wait_postgres_ready(90)
        p_prepare = psql_owner(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA} AUTHORIZATION hh_migrator;")
        if p_prepare.returncode != 0:
            raise RuntimeError("schema prepare failed: " + ((p_prepare.stderr or p_prepare.stdout or "")[-300:]))
        with tempfile.TemporaryDirectory(prefix="hh-k09-") as td:
            td = Path(td)
            plan_a = make_plan(main_id, "0.1.0", "v1")
            path_a = write_plan(td, "plan-a.json", plan_a)

            # ---------- install main A: interrupt after migrate then resume (AC03 + AC01) ----------
            log("install A interrupted after-migrate")
            before_pods = set()
            r_int1 = run_deploy(deploy_args("install", path_a, plan_a,
                                            ["--fault-inject", "after-migrate", "--lock-ttl", "0", "--readiness-timeout", "300"]))
            p_int1 = r_int1["payload"] or {}
            state_mid = get_state(main_id)
            ledger_after_fault = ledger_rows()
            lock_exists = kube("get", "configmap", f"hh-release-lock-{main_id}", "-n", NS).returncode == 0
            dep_absent = kube_json("get", "deployment", model.names(plan_a)["server_deploy"], "-n", NS) is None

            log("resume A")
            r_res = run_deploy(deploy_args("resume", path_a, plan_a, ["--lock-ttl", "0", "--readiness-timeout", "300"]), timeout=420)
            p_res = r_res["payload"] or {}
            state_a = get_state(main_id)
            ledger_after_resume = ledger_rows()
            lock_gone = kube("get", "configmap", f"hh-release-lock-{main_id}", "-n", NS).returncode != 0
            step_names_res = [s.get("name") for s in p_res.get("steps", [])]
            step_status = {s.get("name"): s.get("status") for s in p_res.get("steps", [])}
            act_a = activation_record(plan_a)

            record("V3-D04", "interrupt-after-migrate-then-resume", r_int1["rc"] == 66 and p_int1.get("code") == "INTERRUPTED"
                   and p_int1.get("fault") == "after-migrate" and p_int1.get("stateSaved") is True
                   and state_mid and state_mid.get("status") == "in_progress"
                   and set((state_mid.get("steps") or {}).keys()) == {"migrate"} and dep_absent and lock_exists
                   and ledger_after_fault == "1"
                   and r_res["rc"] == 0 and p_res.get("ok") is True and p_res.get("verified") is True
                   and state_a and state_a.get("status") == "complete" and state_a.get("planDigest") == plan_a["planDigest"]
                   and step_status.get("migrate") == "skipped"
                   and all(step_status.get(s) == "done" for s in ("config", "workloads", "verify", "open-traffic", "activate-first", "receipt"))
                   and ledger_after_resume == "1" and lock_gone,
                   {"fault": {"rc": r_int1["rc"], "code": p_int1.get("code"), "fault": p_int1.get("fault"),
                              "stateSaved": p_int1.get("stateSaved"), "stateStatus": (state_mid or {}).get("status"),
                              "stateSteps": sorted(((state_mid or {}).get("steps") or {}).keys()),
                              "ledgerRows": ledger_after_fault, "lockRetained": lock_exists, "workloadsAbsent": dep_absent},
                    "resume": {"rc": r_res["rc"], "steps": step_status, "ledgerRows": ledger_after_resume,
                               "lockReleased": lock_gone, "stateStatus": (state_a or {}).get("status")}})

            dep_srv = kube_json("get", "deployment", model.names(plan_a)["server_deploy"], "-n", NS)
            ready_pods = server_pods(plan_a)
            receipt_a = (state_a or {}).get("receipt") or {}
            ac01_install_ok = r_res["rc"] == 0 and state_a and state_a.get("status") == "complete" \
                and int(((dep_srv or {}).get("status") or {}).get("readyReplicas") or 0) == 2 \
                and len(ready_pods) == 2 and all(
                    c.get("image") == f"{model.SERVER_REPOSITORY}:{model.SERVER_TAG}"
                    for p in ready_pods for c in p["spec"]["containers"]) \
                and receipt_a.get("verified") is True and receipt_a.get("runtimeDigest") == model.SERVER_JAR_DIGEST \
                and receipt_a.get("version") == "0.1.0" and receipt_a.get("modules") == ["boot", "probe"] \
                and receipt_a.get("activation", {}).get("adminGranted") is False \
                and act_a and act_a.get("enabled") is False and act_a.get("adminGranted") is False \
                and route_active(plan_a) == plan_a["planDigest"]
            record("AC01", "minimal-release-installed", bool(ac01_install_ok),
                   {"readyReplicas": ((dep_srv or {}).get("status") or {}).get("readyReplicas"),
                    "podCount": len(ready_pods), "image": f"{model.SERVER_REPOSITORY}:{model.SERVER_TAG}",
                    "receipt": {k: receipt_a.get(k) for k in ("planDigest", "staticDigest", "configDigest",
                                                               "modulesDigest", "migrationDigest", "runtimeDigest",
                                                               "version", "instances", "modules", "migrations", "verified")},
                    "activation": act_a, "routeActiveMatch": route_active(plan_a) == plan_a["planDigest"]})

            log("verify A")
            r_ver = run_deploy(verify_args(path_a, plan_a))
            p_ver = r_ver["payload"] or {}
            v_receipt = (p_ver.get("verify") or {})
            record("AC01", "service-responses-verified", r_ver["rc"] == 0 and p_ver.get("ok") is True
                   and p_ver.get("verified") is True and v_receipt.get("instances") == 2
                   and v_receipt.get("version") == "0.1.0" and v_receipt.get("runtimeDigest") == model.SERVER_JAR_DIGEST
                   and v_receipt.get("readyStatus") == "READY" and v_receipt.get("liveStatus") == "UP"
                   and v_receipt.get("pageStatus") == 200 and v_receipt.get("modules") == ["boot", "probe"],
                   {"rc": r_ver["rc"], "verified": p_ver.get("verified"), "verify": v_receipt})

            log("repeat apply A")
            snap_before = snapshot_plan(plan_a)
            r_again = run_deploy(deploy_args("install", path_a, plan_a))
            p_again = r_again["payload"] or {}
            snap_after = snapshot_plan(plan_a)
            record("AC01", "repeat-apply-no-extra-changes", r_again["rc"] == 0 and p_again.get("ok") is True
                   and p_again.get("changed") is False and p_again.get("alreadyInstalled") is True
                   and p_again.get("steps") == [] and snap_before == snap_after and len(snap_before) >= 8,
                   {"rc": r_again["rc"], "changed": p_again.get("changed"), "steps": p_again.get("steps"),
                    "snapshotEqual": snap_before == snap_after, "objectsCompared": len(snap_before),
                    "reason": p_again.get("reason")})

            log("replica recovery")
            pods_before = server_pods(plan_a)
            old_uids = sorted(p["metadata"]["uid"] for p in pods_before)
            pod_names = [p["metadata"]["name"] for p in pods_before]
            kube("delete", "pod", *pod_names, "-n", NS, "--grace-period=1", "--timeout=30s", timeout=45)
            new_pods = wait_server_ready(plan_a, 2, timeout=240)
            new_uids = sorted(p["metadata"]["uid"] for p in new_pods)
            r_ver2 = run_deploy(verify_args(path_a, plan_a))
            p_ver2 = r_ver2["payload"] or {}
            record("AC01", "replica-recovery-consistent", len(new_pods) == 2 and set(new_uids) != set(old_uids)
                   and not (set(new_uids) & set(old_uids)) and r_ver2["rc"] == 0 and p_ver2.get("verified") is True
                   and ledger_rows() == "1" and v_receipt.get("modules") == ["boot", "probe"]
                   and act_a.get("adminGranted") is False,
                   {"oldPods": len(old_uids), "newPods": len(new_uids), "uidChanged": not (set(new_uids) & set(old_uids)),
                    "verifyRc": r_ver2["rc"], "ledgerRows": ledger_rows(), "modules": ["boot", "probe"],
                    "adminGranted": False})

            # ---------- AC02 ----------
            log("plan expired and digest mismatch")
            plan_exp = make_plan(exp_id, expires="2020-01-01T00:00:00Z")
            r_exp = run_deploy(deploy_args("install", write_plan(td, "plan-exp.json", plan_exp), plan_exp))
            p_exp = r_exp["payload"] or {}
            tampered = copy.deepcopy(plan_a)
            tampered["release"]["version"] = "9.9.9"
            r_tam = run_deploy(deploy_args("install", write_plan(td, "plan-tampered.json", tampered), tampered))
            p_tam = r_tam["payload"] or {}
            exp_state_absent = kube("get", "configmap", f"hh-release-state-{exp_id}", "-n", NS).returncode != 0
            tam_state_absent = kube("get", "configmap", f"hh-release-state-{tam_id}", "-n", NS).returncode != 0
            record("AC02", "plan-expired-and-digest-mismatch-rejected",
                   r_exp["rc"] == 4 and p_exp.get("code") == "PLAN_EXPIRED" and exp_state_absent
                   and r_tam["rc"] == 4 and p_tam.get("code") == "PLAN_DIGEST_MISMATCH" and tam_state_absent,
                   {"expired": {"rc": r_exp["rc"], "code": p_exp.get("code"), "stateAbsent": exp_state_absent},
                    "tampered": {"rc": r_tam["rc"], "code": p_tam.get("code"), "stateAbsent": tam_state_absent}})

            log("readiness timeout preserves old")
            pods_before = server_pods(plan_a)
            old_uids = sorted(p["metadata"]["uid"] for p in pods_before)
            plan_d = make_plan(main_id, "0.1.0", "v2-timeout")
            path_d = write_plan(td, "plan-d.json", plan_d)
            r_d = run_deploy(deploy_args("upgrade", path_d, plan_d, ["--readiness-timeout", "1"]))
            p_d = r_d["payload"] or {}
            pods_after_d = server_pods(plan_a)
            uids_after_d = sorted(p["metadata"]["uid"] for p in pods_after_d)
            state_after_d = get_state(main_id)
            dep_after_d = kube_json("get", "deployment", model.names(plan_a)["server_deploy"], "-n", NS)
            ann_after_d = ((dep_after_d or {}).get("spec", {}).get("template", {}).get("metadata", {}).get("annotations") or {}).get("hh.local/config-digest")
            r_ver_d = run_deploy(verify_args(path_a, plan_a))
            record("AC02", "readiness-timeout-preserves-old-instance",
                   r_d["rc"] == 5 and p_d.get("code") == "READINESS_TIMEOUT" and p_d.get("preservedPrevious") is True
                   and state_after_d and state_after_d.get("planDigest") == plan_a["planDigest"]
                   and state_after_d.get("status") == "complete" and uids_after_d == old_uids
                   and len(pods_after_d) == 2 and ann_after_d == plan_a["release"]["config"]["expectedDigest"]
                   and route_active(plan_a) == plan_a["planDigest"] and r_ver_d["rc"] == 0,
                   {"rc": r_d["rc"], "code": p_d.get("code"), "detail": p_d.get("detail"),
                    "statePlanDigestMatchOld": bool(state_after_d and state_after_d.get("planDigest") == plan_a["planDigest"]),
                    "oldPodsPreserved": uids_after_d == old_uids, "oldPodsReady": len(pods_after_d) == 2,
                    "configAnnotationRestored": ann_after_d == plan_a["release"]["config"]["expectedDigest"],
                    "routeActiveOld": route_active(plan_a) == plan_a["planDigest"], "verifyOldRc": r_ver_d["rc"]})

            log("image mismatch preserves old")
            plan_e = make_plan(main_id, "0.1.0", "v3-image", digest="sha256:" + "f" * 64)
            r_e = run_deploy(deploy_args("upgrade", write_plan(td, "plan-e.json", plan_e), plan_e))
            p_e = r_e["payload"] or {}
            pods_after_e = server_pods(plan_a)
            uids_after_e = sorted(p["metadata"]["uid"] for p in pods_after_e)
            state_after_e = get_state(main_id)
            r_ver_e = run_deploy(verify_args(path_a, plan_a))
            record("AC02", "image-mismatch-rejected-preserves-old-instance",
                   r_e["rc"] == 4 and p_e.get("code") == "IMAGE_MISMATCH" and uids_after_e == old_uids
                   and state_after_e and state_after_e.get("planDigest") == plan_a["planDigest"]
                   and route_active(plan_a) == plan_a["planDigest"] and r_ver_e["rc"] == 0,
                   {"rc": r_e["rc"], "code": p_e.get("code"), "detail": p_e.get("detail"),
                    "oldPodsPreserved": uids_after_e == old_uids,
                    "statePlanDigestOld": bool(state_after_e and state_after_e.get("planDigest") == plan_a["planDigest"]),
                    "verifyOldRc": r_ver_e["rc"]})

            log("argo cd existing application not taken over")
            plan_ar = make_plan(argo_id, "0.1.0", "v1")
            ar_names = model.names(plan_ar)
            dummy = {"apiVersion": "v1", "kind": "ConfigMap",
                     "metadata": {"name": ar_names["page"], "namespace": NS,
                                  "labels": {"argocd.argoproj.io/instance": "legacy-argocd-app"}},
                     "data": {"index.html": "legacy-argocd-content\n"}}
            kube("apply", "-f", "-", input_text=json.dumps(dummy))
            dummy_before = kube_json("get", "configmap", ar_names["page"], "-n", NS)
            r_ar = run_deploy(deploy_args("install", write_plan(td, "plan-argo.json", plan_ar), plan_ar))
            p_ar = r_ar["payload"] or {}
            dummy_after = kube_json("get", "configmap", ar_names["page"], "-n", NS)
            argo_state_absent = kube("get", "configmap", f"hh-release-state-{argo_id}", "-n", NS).returncode != 0
            argo_other_absent = kube("get", "deployment", ar_names["server_deploy"], "-n", NS).returncode != 0
            record("AC02", "argo-cd-application-not-taken-over",
                   r_ar["rc"] == 4 and p_ar.get("code") == "ARGO_CD_APPLICATION_DETECTED"
                   and dummy_before and dummy_after and dummy_before["metadata"]["uid"] == dummy_after["metadata"]["uid"]
                   and dummy_before["metadata"]["resourceVersion"] == dummy_after["metadata"]["resourceVersion"]
                   and dummy_before["data"] == dummy_after["data"] and argo_state_absent and argo_other_absent,
                   {"rc": r_ar["rc"], "code": p_ar.get("code"), "detail": p_ar.get("detail"),
                    "dummyUnchanged": dummy_before == dummy_after, "stateAbsent": argo_state_absent,
                    "otherResourcesAbsent": argo_other_absent})
            kube("delete", "configmap", ar_names["page"], "-n", NS, "--ignore-not-found=true")

            # ---------- AC03: interrupt after start, resume ----------
            log("install interrupted after-start")
            plan_s = make_plan(is_id, "0.1.0", "v1")
            path_s = write_plan(td, "plan-s.json", plan_s)
            r_int2 = run_deploy(deploy_args("install", path_s, plan_s,
                                            ["--fault-inject", "after-start", "--lock-ttl", "0", "--readiness-timeout", "300"]), timeout=420)
            p_int2 = r_int2["payload"] or {}
            state_mid2 = get_state(is_id)
            mid2_steps = set((state_mid2 or {}).get("steps", {}).keys())
            mid2_pods = server_pods(plan_s)
            ledger_mid2 = ledger_rows()
            r_res2 = run_deploy(deploy_args("resume", path_s, plan_s, ["--lock-ttl", "0", "--readiness-timeout", "300"]))
            p_res2 = r_res2["payload"] or {}
            state_s = get_state(is_id)
            step2 = {s.get("name"): s.get("status") for s in p_res2.get("steps", [])}
            r_ver_s = run_deploy(verify_args(path_s, plan_s))
            record("V3-D04", "interrupt-after-start-then-resume", r_int2["rc"] == 66 and p_int2.get("code") == "INTERRUPTED"
                   and p_int2.get("fault") == "after-start" and p_int2.get("stateSaved") is True
                   and state_mid2 and state_mid2.get("status") == "in_progress"
                   and mid2_steps == {"migrate", "config", "workloads"} and len(mid2_pods) == 2 and ledger_mid2 == "1"
                   and r_res2["rc"] == 0 and p_res2.get("ok") is True and p_res2.get("verified") is True
                   and state_s and state_s.get("status") == "complete"
                   and all(step2.get(s) == "skipped" for s in ("migrate", "config", "workloads"))
                   and all(step2.get(s) == "done" for s in ("verify", "open-traffic", "activate-first", "receipt"))
                   and ledger_rows() == "1" and r_ver_s["rc"] == 0,
                   {"fault": {"rc": r_int2["rc"], "code": p_int2.get("code"), "fault": p_int2.get("fault"),
                              "stateSteps": sorted(mid2_steps), "podsReady": len(mid2_pods), "ledgerRows": ledger_mid2},
                    "resume": {"rc": r_res2["rc"], "steps": step2, "ledgerRows": ledger_rows()},
                    "verifyRc": r_ver_s["rc"]})

            # ---------- AC03: concurrent install singleton ----------
            log("cleanup start install before concurrent test to free quota")
            cleanup_install(is_id)
            deadline = time.time() + 60
            while time.time() < deadline:
                aux = (kube_json("get", "pods", "-n", NS, "-l", f"hh.local/release={is_id}") or {}).get("items", [])
                if not aux:
                    break
                time.sleep(2)
            log("concurrent install")
            plan_i = make_plan(inter_id, "0.1.0", "v1")
            path_i = write_plan(td, "plan-i.json", plan_i)
            cli = deploy_args("install", path_i, plan_i, ["--lock-ttl", "60", "--readiness-timeout", "300"])
            p1 = popen_deploy(cli)
            time.sleep(0.4)
            p2 = popen_deploy(cli)
            res1 = parse_proc(p1, timeout=420)
            res2 = parse_proc(p2, timeout=420)
            pair = sorted([res1, res2], key=lambda r: r["rc"])
            loser = pair[0] if pair[0]["rc"] != 0 else pair[1]
            winner = [r for r in (res1, res2) if r["rc"] == 0]
            state_i = get_state(inter_id)
            record("V3-D04", "concurrent-install-single-advancer",
                   pair[0]["rc"] == 0 and pair[1]["rc"] == 4
                   and (loser.get("payload") or {}).get("code") == "LOCK_HELD"
                   and len(winner) == 1 and (winner[0].get("payload") or {}).get("ok") is True
                   and (winner[0].get("payload") or {}).get("changed") is True
                   and state_i and state_i.get("status") == "complete" and ledger_rows() == "1",
                   {"exitCodes": sorted([res1["rc"], res2["rc"]]),
                    "codes": [(res1.get("payload") or {}).get("code") or "OK", (res2.get("payload") or {}).get("code") or "OK"],
                    "winnerSteps": [s.get("name") for s in ((winner[0].get("payload") or {}).get("steps") or [])] if winner else [], "winnerCode": (winner[0].get("payload") or {}).get("code") if winner else "NO_WINNER", "winnerDetail": (winner[0].get("payload") or {}).get("detail") if winner else None, "loserDetail": (loser.get("payload") or {}).get("detail"),
                    "results": [{"rc": r["rc"], "code": ((r.get("payload") or {}).get("code") or "OK"),
                                 "detail": (r.get("payload") or {}).get("detail")} for r in (res1, res2)],
                    "stateStatus": (state_i or {}).get("status"), "ledgerRows": ledger_rows()})

            # ---------- AC03: stale/old digest & no re-activation ----------
            log("stale digest and activation guards")
            tampered_a = copy.deepcopy(plan_a)
            tampered_a["release"]["version"] = "0.1.1"
            r_g1 = run_deploy(deploy_args("resume", write_plan(td, "plan-a-tampered.json", tampered_a), tampered_a))
            plan_n = make_plan(main_id, "0.1.0", "v1-next")
            r_g2 = run_deploy(deploy_args("resume", write_plan(td, "plan-n.json", plan_n), plan_n))
            r_g3 = run_deploy(deploy_args("upgrade", path_a, plan_a))
            r_g4 = run_deploy(deploy_args("install", write_plan(td, "plan-n2.json", plan_n), plan_n))
            state_after_guards = get_state(main_id)
            act_after_guards = activation_record(plan_a)
            record("V3-D04", "digest-replan-and-no-reactivation",
                   r_g1["rc"] == 4 and (r_g1["payload"] or {}).get("code") == "PLAN_DIGEST_MISMATCH"
                   and r_g2["rc"] == 4 and (r_g2["payload"] or {}).get("code") == "PLAN_STALE"
                   and r_g3["rc"] == 4 and (r_g3["payload"] or {}).get("code") == "PLAN_UNCHANGED"
                   and r_g4["rc"] == 4 and (r_g4["payload"] or {}).get("code") == "ALREADY_INSTALLED_USE_UPGRADE"
                   and state_after_guards and state_after_guards.get("planDigest") == plan_a["planDigest"]
                   and act_after_guards and act_after_guards.get("planDigest") == plan_a["planDigest"]
                   and act_after_guards.get("adminGranted") is False and act_after_guards.get("enabled") is False,
                   {"codes": [((r_g1["payload"] or {}).get("code")), ((r_g2["payload"] or {}).get("code")),
                              ((r_g3["payload"] or {}).get("code")), ((r_g4["payload"] or {}).get("code"))],
                    "statePlanDigestOld": bool(state_after_guards and state_after_guards.get("planDigest") == plan_a["planDigest"]),
                    "activation": act_after_guards})

            # ---------- AC04: config mismatch blocks traffic, fix rerun no duplicate migration ----------
            log("cleanup auxiliary installs to free namespace quota")
            cleanup_install(is_id)
            cleanup_install(inter_id)
            for aux_id in (is_id, inter_id):
                deadline = time.time() + 60
                while time.time() < deadline:
                    aux = (kube_json("get", "pods", "-n", NS, "-l", f"hh.local/release={aux_id}") or {}).get("items", [])
                    if not aux:
                        break
                    time.sleep(2)
            log("config mismatch blocks traffic")
            plan_b_bad = make_plan(main_id, "0.1.0", "v2", expected_digest_override=plan_a["release"]["config"]["expectedDigest"])
            path_b_bad = write_plan(td, "plan-b-bad.json", plan_b_bad)
            r_b = run_deploy(deploy_args("upgrade", path_b_bad, plan_b_bad, ["--readiness-timeout", "300"]))
            p_b = r_b["payload"] or {}
            state_after_b = get_state(main_id)
            cfg_after_b = kube_json("get", "configmap", model.names(plan_a)["config"], "-n", NS)
            route_after_b = route_active(plan_a)
            r_ver_b = run_deploy(verify_args(path_a, plan_a))
            log("fixed upgrade B2")
            plan_b2 = make_plan(main_id, "0.1.0", "v2")
            path_b2 = write_plan(td, "plan-b2.json", plan_b2)
            r_b2 = run_deploy(deploy_args("upgrade", path_b2, plan_b2, ["--lock-ttl", "60", "--readiness-timeout", "300"]), timeout=420)
            p_b2 = r_b2["payload"] or {}
            state_b2 = get_state(main_id)
            step_b2 = {s.get("name"): s for s in (p_b2.get("steps") or [])}
            mig_b2 = (step_b2.get("migrate") or {}).get("receipt") or {}
            r_ver_b2 = run_deploy(verify_args(path_b2, plan_b2))
            r_replay_old = run_deploy(deploy_args("upgrade", path_a, plan_a))
            act_after_b2 = activation_record(plan_a)
            ok_cfg = r_b["rc"] == 5 and p_b.get("code") == "CONFIG_VERSION_MISMATCH" and p_b.get("preservedPrevious") is True \
                and state_after_b and state_after_b.get("planDigest") == plan_a["planDigest"] \
                and state_after_b.get("status") == "complete" \
                and (cfg_after_b or {}).get("data", {}).get("config-version") == "v1" \
                and route_after_b == plan_a["planDigest"] and r_ver_b["rc"] == 0 \
                and r_b2["rc"] == 0 and p_b2.get("ok") is True and p_b2.get("verified") is True \
                and state_b2 and state_b2.get("status") == "complete" and state_b2.get("planDigest") == plan_b2["planDigest"] \
                and mig_b2.get("applied") == [] and mig_b2.get("alreadyApplied") == ["1"] \
                and ledger_rows() == "1" and route_active(plan_b2) == plan_b2["planDigest"] \
                and r_ver_b2["rc"] == 0 and r_replay_old["rc"] == 4 \
                and (r_replay_old["payload"] or {}).get("code") == "OLD_PLAN_DIGEST_REJECTED" \
                and act_after_b2 and act_after_b2.get("planDigest") == plan_a["planDigest"] \
                and act_after_b2.get("adminGranted") is False
            record("AC04", "config-mismatch-blocks-traffic-and-fix-rerun",
                   bool(ok_cfg),
                   {"configMismatch": {"rc": r_b["rc"], "code": p_b.get("code"), "detail": p_b.get("detail"),
                                       "stateDigestOld": bool(state_after_b and state_after_b.get("planDigest") == plan_a["planDigest"]),
                                       "configVersionRestored": (cfg_after_b or {}).get("data", {}).get("config-version"),
                                       "routeActiveOld": route_after_b == plan_a["planDigest"],
                                       "verifyOldRc": r_ver_b["rc"]},
                    "fixedUpgrade": {"rc": r_b2["rc"], "code": p_b2.get("code"), "detail": p_b2.get("detail"), "verified": p_b2.get("verified"),
                                     "migrate": {"applied": mig_b2.get("applied"), "alreadyApplied": mig_b2.get("alreadyApplied")},
                                     "ledgerRows": ledger_rows(), "routeActiveNew": route_active(plan_b2) == plan_b2["planDigest"],
                                     "verifyNewRc": r_ver_b2["rc"],
                                     "replayOld": {"rc": r_replay_old["rc"], "code": (r_replay_old["payload"] or {}).get("code")}},
                    "activationStillBoundFirst": act_after_b2})

            # ---------- AC04: business readback mismatch blocks traffic, fix no duplicate migration ----------
            log("business readback mismatch blocks traffic")
            plan_c = make_plan(main_id, "9.9.9", "v2")
            path_c = write_plan(td, "plan-c.json", plan_c)
            pods_before_c = server_pods(plan_b2)
            uids_before_c = sorted(p["metadata"]["uid"] for p in pods_before_c)
            r_c = run_deploy(deploy_args("upgrade", path_c, plan_c, ["--readiness-timeout", "300"]), timeout=420)
            p_c = r_c["payload"] or {}
            state_after_c = get_state(main_id)
            route_after_c = route_active(plan_b2)
            cfg_after_c = kube_json("get", "configmap", model.names(plan_b2)["config"], "-n", NS)
            r_ver_c_old = run_deploy(verify_args(path_b2, plan_b2))
            log("fix upgrade C2")
            plan_c2 = make_plan(main_id, "0.1.0", "v3")
            path_c2 = write_plan(td, "plan-c2.json", plan_c2)
            r_c2 = run_deploy(deploy_args("upgrade", path_c2, plan_c2, ["--lock-ttl", "60", "--readiness-timeout", "300"]), timeout=420)
            p_c2 = r_c2["payload"] or {}
            state_c2 = get_state(main_id)
            step_c2 = {s.get("name"): s for s in (p_c2.get("steps") or [])}
            mig_c2 = (step_c2.get("migrate") or {}).get("receipt") or {}
            r_ver_c2 = run_deploy(verify_args(path_c2, plan_c2))
            ok_biz = r_c["rc"] == 5 and p_c.get("code") == "BUSINESS_READBACK_MISMATCH" and p_c.get("preservedPrevious") is True \
                and state_after_c and state_after_c.get("planDigest") == plan_b2["planDigest"] \
                and state_after_c.get("status") == "complete" \
                and route_after_c == plan_b2["planDigest"] \
                and (cfg_after_c or {}).get("data", {}).get("config-version") == "v2" \
                and r_ver_c_old["rc"] == 0 \
                and r_c2["rc"] == 0 and p_c2.get("ok") is True and p_c2.get("verified") is True \
                and state_c2 and state_c2.get("status") == "complete" and state_c2.get("planDigest") == plan_c2["planDigest"] \
                and mig_c2.get("applied") == [] and mig_c2.get("alreadyApplied") == ["1"] \
                and ledger_rows() == "1" and route_active(plan_c2) == plan_c2["planDigest"] \
                and r_ver_c2["rc"] == 0
            record("AC04", "business-readback-mismatch-blocks-traffic-and-fix-rerun",
                   bool(ok_biz),
                   {"mismatch": {"rc": r_c["rc"], "code": p_c.get("code"), "detail": p_c.get("detail"),
                                 "stateDigestOld": bool(state_after_c and state_after_c.get("planDigest") == plan_b2["planDigest"]),
                                 "routeActiveOld": route_after_c == plan_b2["planDigest"],
                                 "configVersionRestored": (cfg_after_c or {}).get("data", {}).get("config-version"),
                                 "verifyOldRc": r_ver_c_old["rc"]},
                    "fixedUpgrade": {"rc": r_c2["rc"], "code": p_c2.get("code"), "detail": p_c2.get("detail"), "verified": p_c2.get("verified"),
                                     "migrate": {"applied": mig_c2.get("applied"), "alreadyApplied": mig_c2.get("alreadyApplied")},
                                     "ledgerRows": ledger_rows(), "routeActiveNew": route_active(plan_c2) == plan_c2["planDigest"],
                                     "verifyNewRc": r_ver_c2["rc"]}})
    except Exception as exc:
        record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1200:]})
    finally:
        try:
            for iid in cleanup_ids:
                cleanup_install(iid)
            psql_owner(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE;")
        except Exception:
            pass
    out = {"task": "K09", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out, "targetUidHash": uid_hash}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"K09 passed={out['total_passed']} errors={len(errors_out)}", file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

