#!/usr/bin/env python3
"""K08 实现部署计划与目标校验：离线确定性/摘要敏感性、只读对照、拒绝反例与无写入验证。"""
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
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PLANNER = ROOT / "engineering/k8s/planner"
FIX = PLANNER / "fixtures"
POLICY = FIX / "policy.json"
DESIRED = FIX / "desired-hh-test.json"
OBSERVED = FIX / "observed-hh-test.json"
LIVE_TEMPLATE = FIX / "desired-live-hh-test.json"
BASE_UID = "11111111-1111-1111-1111-111111111111"
CATEGORIES = {"clusterFingerprint", "namespace", "resources", "images", "config", "migrations", "permissions", "routes"}
suites = {"AC01": {}, "AC02": {}}
errors_out = []
RUNS = []
FIXTURE_HASHES = {}


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def log(msg):
    print(f"[k08] {msg}", file=sys.stderr, flush=True)


def find_kubectl():
    for c in [os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe",
              "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return str(c)
    return "kubectl"


def load(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(directory: Path, name: str, obj) -> str:
    p = Path(directory) / name
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(p)


def sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_cli(args, env=None, timeout=90):
    cmd = [sys.executable, "-B", "-m", "engineering.cli.plan.plan"] + list(args)
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)
    payload = None
    text = (proc.stdout or "").strip()
    if text:
        try:
            payload = json.loads(text.splitlines()[-1])
        except Exception:
            payload = None
    if isinstance(payload, dict):
        RUNS.append({"rc": proc.returncode, "ok": payload.get("ok"), "code": payload.get("code"),
                     "writeOperations": payload.get("writeOperations")})
    return {"rc": proc.returncode, "payload": payload, "stdout": proc.stdout or "", "stderr": proc.stderr or ""}


def offline_args(desired, observed, uid, namespace, policy=POLICY):
    return ["--mode", "offline", "--desired", str(desired), "--observed", str(observed),
            "--target-uid", uid, "--namespace", namespace, "--policy", str(policy)]


def live_fingerprint(kubectl: str, kubeconfig: str) -> dict:
    out = {}
    for res in ("deployments", "services", "configmaps", "ingresses", "roles", "rolebindings"):
        proc = subprocess.run([kubectl, "--kubeconfig", kubeconfig, "--request-timeout=20s",
                               "get", res, "-n", "hh-test", "-o", "json"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
        if proc.returncode != 0:
            raise RuntimeError("live get failed for " + res)
        for item in json.loads(proc.stdout).get("items", []):
            key = f"{res}/{item['metadata']['name']}"
            payload = {"uid": item["metadata"].get("uid"),
                       "resourceVersion": item["metadata"].get("resourceVersion"),
                       "spec": item.get("spec"), "labels": item["metadata"].get("labels")}
            out[key] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                                  ensure_ascii=False).encode()).hexdigest()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    kubectl = args.kubectl or find_kubectl()
    handoff = args.handoff
    for p in (POLICY, DESIRED, OBSERVED, LIVE_TEMPLATE):
        FIXTURE_HASHES[str(p)] = sha_file(p)
    base_d, base_o = load(DESIRED), load(OBSERVED)
    policy = load(POLICY)
    cluster_before = None
    kubeconfig = str(Path(handoff) / "kubeconfig.yaml") if handoff else None
    base_digest = None
    try:
        if kubeconfig and Path(kubeconfig).is_file():
            cluster_before = live_fingerprint(kubectl, kubeconfig)

        # ---------- AC01 ----------
        log("offline deterministic plan")
        with tempfile.TemporaryDirectory(prefix="hh-k08-") as td:
            td = Path(td)
            r1 = run_cli(offline_args(DESIRED, OBSERVED, BASE_UID, "hh-test"))
            r2 = run_cli(offline_args(DESIRED, OBSERVED, BASE_UID, "hh-test"))
            p1, p2 = r1["payload"], r2["payload"]
            base_digest = p1.get("digest") if isinstance(p1, dict) else None
            cat_sizes = {k: (len(v) if isinstance(v, list) else v) for k, v in (p1.get("diff") or {}).items()} if p1 else {}
            ok1 = r1["rc"] == 0 and r2["rc"] == 0 and p1 and p2 and p1 == p2 \
                and p1.get("ok") is True and p1.get("mode") == "offline" and p1.get("writeOperations") == 0 \
                and isinstance(base_digest, str) and base_digest.startswith("sha256:") and len(base_digest) == 71 \
                and set(p1.get("diff", {})) == CATEGORIES \
                and p1["diff"]["clusterFingerprint"].get("match") is True \
                and p1["diff"]["namespace"].get("match") is True \
                and all(isinstance(p1["diff"].get(k), list) and len(p1["diff"][k]) >= 1
                        for k in ("resources", "images", "config", "migrations", "permissions", "routes")) \
                and p1.get("affectedResources") == [
                    {"kind": "ConfigMap", "name": "hh-server-runtime", "operation": "change"},
                    {"kind": "Deployment", "name": "hh-server", "operation": "change"},
                    {"kind": "Service", "name": "hh-server", "operation": "add"}]
            record("AC01", "offline-deterministic-plan-digest", bool(ok1),
                   {"replay_equal": p1 == p2, "exit_codes": [r1["rc"], r2["rc"]], "digest": base_digest,
                    "category_sizes": {k: (len(v) if isinstance(v, list) else ("match" if v.get("match") else "mismatch"))
                                       for k, v in (p1.get("diff") or {}).items()} if p1 else {},
                    "affected_resources": p1.get("affectedResources") if p1 else None})

            # image change -> digest changes
            d2 = copy.deepcopy(base_d)
            for res in d2["resources"]:
                if res["kind"] == "Deployment" and res["name"] == "hh-server":
                    res["image"] = "registry.local/hh/hh-server:0.1.1"
                    res["digest"] = "sha256:" + "d" * 64
            di = write_json(td, "desired-image.json", d2)
            ri = run_cli(offline_args(di, OBSERVED, BASE_UID, "hh-test"))
            pi = ri["payload"] or {}
            ok_img = ri["rc"] == 0 and pi.get("ok") is True and pi.get("digest") != base_digest \
                and any(x.get("resource") == "Deployment/hh-server" and x.get("desiredImage") == "registry.local/hh/hh-server:0.1.1"
                        for x in pi.get("diff", {}).get("images", []))
            record("AC01", "digest-changes-on-image-change", ok_img,
                   {"base_digest": base_digest, "changed_digest": pi.get("digest"),
                    "image_diff": pi.get("diff", {}).get("images")})

            # namespace change -> digest changes (hh-dev is allowed)
            dn, on = copy.deepcopy(base_d), copy.deepcopy(base_o)
            dn["target"]["namespace"] = "hh-dev"
            on["target"]["namespace"] = "hh-dev"
            dnp, onp = write_json(td, "desired-ns.json", dn), write_json(td, "observed-ns.json", on)
            rn = run_cli(offline_args(dnp, onp, BASE_UID, "hh-dev"))
            pn = rn["payload"] or {}
            ok_ns = rn["rc"] == 0 and pn.get("ok") is True and pn.get("digest") != base_digest \
                and pn.get("namespace") == "hh-dev" and pn.get("diff", {}).get("namespace", {}).get("target") == "hh-dev"
            record("AC01", "digest-changes-on-namespace-change", ok_ns,
                   {"base_digest": base_digest, "changed_digest": pn.get("digest"),
                    "namespace_diff": pn.get("diff", {}).get("namespace")})

            # resource change -> digest changes
            dr = copy.deepcopy(base_d)
            for res in dr["resources"]:
                if res["kind"] == "Deployment" and res["name"] == "hh-server":
                    res["replicas"] = 2
                    res["resources"]["limits"]["cpu"] = "600m"
            drp = write_json(td, "desired-res.json", dr)
            rr = run_cli(offline_args(drp, OBSERVED, BASE_UID, "hh-test"))
            pr = rr["payload"] or {}
            res_change = [x for x in pr.get("diff", {}).get("resources", []) if x.get("resource") == "Deployment/hh-server"]
            ok_res = rr["rc"] == 0 and pr.get("ok") is True and pr.get("digest") != base_digest and bool(res_change) \
                and any(c.get("field") == "replicas" for c in res_change[0].get("changes", []))
            record("AC01", "digest-changes-on-resource-change", ok_res,
                   {"base_digest": base_digest, "changed_digest": pr.get("digest"),
                    "resource_changes": res_change})

            # offline unverified explicit & no I/O
            plan_unverified = p1.get("unverified") if p1 else None
            child = (
                "import contextlib, io, json, socket, subprocess, sys\n"
                "def boom(*a, **k):\n    raise AssertionError('IO_FORBIDDEN')\n"
                "socket.socket = boom\nsubprocess.run = boom\nsubprocess.Popen = boom\n"
                "from engineering.cli.plan import plan\n"
                "buf = io.StringIO()\n"
                "with contextlib.redirect_stdout(buf):\n    code = plan.main(sys.argv[1:])\n"
                "data = json.loads(buf.getvalue())\n"
                "print('NO_IO_OK' if code == 0 and data.get('ok') is True else 'NO_IO_FAIL')\n"
                "sys.exit(0 if code == 0 and data.get('ok') is True else 1)\n")
            env = os.environ.copy()
            env.pop("HH_K8S_HANDOFF", None)
            env.pop("HH_KUBECTL", None)
            noio = subprocess.run([sys.executable, "-B", "-c", child] + offline_args(DESIRED, OBSERVED, BASE_UID, "hh-test"),
                                  cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=60, env=env)
            required_unverified = {"liveClusterState:not-queried", "imageDigests:not-verified-in-registry",
                                   "rbacEffective:not-live-verified", "routeReachability:not-live-verified",
                                   "migrationHistory:not-live-verified", "writeAuthorization:not-verified"}
            ok_unv = plan_unverified == policy.get("unverifiedOffline") and required_unverified.issubset(set(plan_unverified or [])) \
                and noio.returncode == 0 and "NO_IO_OK" in (noio.stdout or "")
            record("AC01", "offline-unverified-explicit-and-no-io", ok_unv,
                   {"unverified": plan_unverified, "no_io_child_exit": noio.returncode,
                    "no_io_marker": "NO_IO_OK" in (noio.stdout or "")})

        # readonly live comparison (skipped/failed if no handoff)
        if not (handoff and Path(str(Path(handoff) / "kubeconfig.yaml")).is_file()):
            record("AC01", "readonly-live-deterministic", False, {"error": "HH_K8S_HANDOFF_NOT_SET"})
        else:
            log("readonly live comparison")
            from engineering.k8s.planner import observer
            live_uid = observer.read_cluster_uid(handoff=handoff, kubectl=kubectl)
            uid_hash = "sha256:" + hashlib.sha256(live_uid.encode()).hexdigest()[:16]
            with tempfile.TemporaryDirectory(prefix="hh-k08-live-") as td:
                desired_text = LIVE_TEMPLATE.read_text(encoding="utf-8").replace("__TARGET_UID__", live_uid)
                desired_live = Path(td) / "desired-live.json"
                desired_live.write_text(desired_text, encoding="utf-8")
                live_args = ["--mode", "readonly", "--desired", str(desired_live), "--target-uid", live_uid,
                             "--namespace", "hh-test", "--policy", str(POLICY), "--handoff", str(handoff),
                             "--kubectl", kubectl]
                lr1 = run_cli(live_args)
                lr2 = run_cli(live_args)
                lp1, lp2 = lr1["payload"], lr2["payload"]
                live_ok = lr1["rc"] == 0 and lr2["rc"] == 0 and lp1 and lp2 and lp1.get("ok") is True \
                    and lp1 == lp2 and lp1.get("mode") == "readonly" and lp1.get("targetUid") == live_uid \
                    and lp1.get("clusterFingerprint", {}).get("match") is True \
                    and lp1.get("unverified") == policy.get("unverifiedReadonly") \
                    and lp1.get("writeOperations") == 0 and set(lp1.get("diff", {})) == CATEGORIES \
                    and any(x.get("resource") == "Deployment/postgres" for x in lp1.get("diff", {}).get("resources", [])) \
                    and any(x.get("resource") == "Deployment/postgres" for x in lp1.get("diff", {}).get("images", []))
                record("AC01", "readonly-live-deterministic", bool(live_ok),
                       {"target_uid_hash": uid_hash, "replay_equal": lp1 == lp2, "exit_codes": [lr1["rc"], lr2["rc"]],
                        "digest": (lp1 or {}).get("digest"),
                        "category_sizes": {k: (len(v) if isinstance(v, list) else "match")
                                           for k, v in ((lp1 or {}).get("diff") or {}).items()},
                        "unverified": (lp1 or {}).get("unverified"),
                        "resource_diff_sample": [x for x in (lp1 or {}).get("diff", {}).get("resources", [])
                                                 if x.get("resource") == "Deployment/postgres"]})

        # ---------- AC02 ----------
        with tempfile.TemporaryDirectory(prefix="hh-k08-neg-") as td:
            td = Path(td)
            # 1. target drift
            o_drift = copy.deepcopy(base_o)
            o_drift["target"]["clusterUid"] = "22222222-2222-2222-2222-222222222222"
            odp = write_json(td, "observed-drift.json", o_drift)
            rd1 = run_cli(offline_args(DESIRED, odp, BASE_UID, "hh-test"))
            rd2 = run_cli(offline_args(DESIRED, OBSERVED, "33333333-3333-3333-3333-333333333333", "hh-test"))
            pd1, pd2 = rd1["payload"] or {}, rd2["payload"] or {}
            locs1 = {e.get("location") for e in pd1.get("errors", [])}
            ok_drift = rd1["rc"] == 3 and rd2["rc"] == 3 and pd1.get("code") == "TARGET_DRIFT" and pd2.get("code") == "TARGET_DRIFT" \
                and "observed.target.clusterUid" in locs1 and pd1.get("digest") is None and pd2.get("digest") is None \
                and pd1.get("writeOperations") == 0 and pd2.get("writeOperations") == 0
            record("AC02", "target-drift-rejected", ok_drift,
                   {"observed_drift": {"rc": rd1["rc"], "code": pd1.get("code"), "locations": sorted(x for x in locs1 if x)},
                    "arg_drift": {"rc": rd2["rc"], "code": pd2.get("code"),
                                  "locations": sorted({e.get("location") for e in pd2.get("errors", []) if e.get("location")})},
                    "digest_null": pd1.get("digest") is None})

            # 2. protected / disallowed / mismatched namespace
            dp, op_ = copy.deepcopy(base_d), copy.deepcopy(base_o)
            dp["target"]["namespace"] = "kube-system"; op_["target"]["namespace"] = "kube-system"
            dpp, opp = write_json(td, "desired-protected.json", dp), write_json(td, "observed-protected.json", op_)
            rp = run_cli(offline_args(dpp, opp, BASE_UID, "kube-system"))
            rprot = rp["payload"] or {}
            dn2, on2 = copy.deepcopy(base_d), copy.deepcopy(base_o)
            dn2["target"]["namespace"] = "hh-other"; on2["target"]["namespace"] = "hh-other"
            rno = run_cli(offline_args(write_json(td, "desired-other.json", dn2), write_json(td, "observed-other.json", on2), BASE_UID, "hh-other"))
            pno = rno["payload"] or {}
            rmis = run_cli(offline_args(DESIRED, OBSERVED, BASE_UID, "hh-dev"))
            pmis = rmis["payload"] or {}
            ok_ns = rp["rc"] == 3 and rprot.get("code") == "PROTECTED_NAMESPACE" \
                and rno["rc"] == 3 and pno.get("code") == "NAMESPACE_NOT_ALLOWED" \
                and rmis["rc"] == 3 and pmis.get("code") == "NAMESPACE_MISMATCH"
            record("AC02", "protected-namespace-and-target-policy-rejected", ok_ns,
                   {"protected": {"rc": rp["rc"], "code": rprot.get("code")},
                    "not_allowed": {"rc": rno["rc"], "code": pno.get("code")},
                    "mismatch": {"rc": rmis["rc"], "code": pmis.get("code")}})

            # 3. undeclared deletion & declared deletion positive
            o_del = copy.deepcopy(base_o)
            o_del["resources"].append({
                "kind": "Deployment", "name": "hh-legacy-entry",
                "labels": {"app.kubernetes.io/instance": "hh-local-test", "app.kubernetes.io/part-of": "hh-framework"},
                "image": "registry.local/hh/hh-server:0.0.1", "digest": "sha256:" + "e" * 64, "replicas": 1,
                "resources": {"requests": {"cpu": "100m", "memory": "256Mi"}, "limits": {"cpu": "500m", "memory": "512Mi"}}})
            odp = write_json(td, "observed-deletion.json", o_del)
            rud = run_cli(offline_args(DESIRED, odp, BASE_UID, "hh-test"))
            pud = rud["payload"] or {}
            ud_locs = [e.get("location") for e in pud.get("errors", [])]
            d_del = copy.deepcopy(base_d)
            d_del["deletions"] = [{"kind": "Deployment", "name": "hh-legacy-entry"}]
            ddp = write_json(td, "desired-declared-delete.json", d_del)
            rdd = run_cli(offline_args(ddp, odp, BASE_UID, "hh-test"))
            pdd = rdd["payload"] or {}
            delete_entry = [x for x in pdd.get("diff", {}).get("resources", []) if x.get("resource") == "Deployment/hh-legacy-entry"]
            ok_del = rud["rc"] == 3 and pud.get("code") == "UNDECLARED_DELETION" \
                and "observed.resources[Deployment/hh-legacy-entry]" in ud_locs and pud.get("digest") is None \
                and rdd["rc"] == 0 and pdd.get("ok") is True \
                and delete_entry == [{"op": "delete", "resource": "Deployment/hh-legacy-entry", "declared": True}]
            record("AC02", "undeclared-deletion-rejected", ok_del,
                   {"undeclared": {"rc": rud["rc"], "code": pud.get("code"), "locations": ud_locs, "digest": pud.get("digest")},
                    "declared_positive": {"rc": rdd["rc"], "ok": pdd.get("ok"), "delete_entry": delete_entry}})

            # 4. sensitive values rejected and never echoed
            s1, s2, s3 = "HHK08SentinelPwd9271", "HHK08ConnectionSecret9271", "HHK08ApiToken9271"
            ds = copy.deepcopy(base_d); ds["config"]["dbPassword"] = s1; ds["config"]["apiToken"] = s3
            os_ = copy.deepcopy(base_o); os_["config"]["connection"] = f"postgresql://hh_app:{s2}@postgres:5432/hh"
            rs = run_cli(offline_args(write_json(td, "desired-sensitive.json", ds), write_json(td, "observed-sensitive.json", os_), BASE_UID, "hh-test"))
            ps = rs["payload"] or {}
            leaked = any(x in (rs["stdout"] + "\n" + rs["stderr"]) for x in (s1, s2, s3))
            s_locs = {e.get("location") for e in ps.get("errors", [])}
            ok_sens = rs["rc"] == 3 and ps.get("code") == "SENSITIVE_VALUE_DETECTED" and not leaked \
                and "desired.config.dbPassword" in s_locs and "desired.config.apiToken" in s_locs \
                and "observed.config.connection" in s_locs and ps.get("digest") is None and ps.get("writeOperations") == 0
            record("AC02", "sensitive-value-rejected", ok_sens,
                   {"rc": rs["rc"], "code": ps.get("code"), "locations": sorted(x for x in s_locs if x),
                    "value_echoed": leaked, "digest": ps.get("digest")})

        # 5. no write behavior: forbidden verbs + unchanged cluster/fixtures + all payloads writeOperations 0
        from engineering.k8s.planner import observer as obs_mod
        blocked = []
        for verb in ("apply", "delete", "patch", "create", "scale"):
            try:
                obs_mod._get_json("kubectl-not-found", str(Path(handoff or ".") / "kubeconfig.yaml"), [verb, "x"])
                blocked.append({"verb": verb, "blocked": False})
            except obs_mod.ObserverError as exc:
                blocked.append({"verb": verb, "blocked": exc.code == "WRITE_VERB_FORBIDDEN"})
            except Exception as exc:
                blocked.append({"verb": verb, "blocked": False, "error": type(exc).__name__})
        fixtures_unchanged = all(sha_file(Path(p)) == h for p, h in FIXTURE_HASHES.items())
        cluster_after = live_fingerprint(kubectl, kubeconfig) if (kubeconfig and Path(kubeconfig).is_file()) else None
        cluster_equal = cluster_before is not None and cluster_after is not None and cluster_before == cluster_after
        writes_zero = all(r.get("writeOperations", 0) == 0 for r in RUNS) and len(RUNS) >= 10
        ok_nowrite = all(b["blocked"] for b in blocked) and fixtures_unchanged and cluster_equal and writes_zero
        record("AC02", "plan-has-no-write-behavior", bool(ok_nowrite),
               {"forbidden_write_verbs": blocked, "fixtures_unchanged": fixtures_unchanged,
                "cluster_resource_fingerprints_equal": cluster_equal,
                "checked_objects": len(cluster_before or {}), "all_runs_writeOperations_zero": writes_zero,
                "runs_checked": len(RUNS)})

        # 6. readonly target drift rejected
        if not (handoff and Path(str(Path(handoff) / "kubeconfig.yaml")).is_file()):
            record("AC02", "readonly-target-drift-rejected", False, {"error": "HH_K8S_HANDOFF_NOT_SET"})
        else:
            from engineering.k8s.planner import observer
            live_uid = observer.read_cluster_uid(handoff=handoff, kubectl=kubectl)
            with tempfile.TemporaryDirectory(prefix="hh-k08-rdrift-") as td:
                desired_live = Path(td) / "desired-live.json"
                desired_live.write_text(LIVE_TEMPLATE.read_text(encoding="utf-8").replace("__TARGET_UID__", live_uid), encoding="utf-8")
                wrong = "44444444-4444-4444-4444-444444444444"
                before = live_fingerprint(kubectl, kubeconfig)
                rrd = run_cli(["--mode", "readonly", "--desired", str(desired_live), "--target-uid", wrong,
                               "--namespace", "hh-test", "--policy", str(POLICY), "--handoff", str(handoff),
                               "--kubectl", kubectl])
                after = live_fingerprint(kubectl, kubeconfig)
                prd = rrd["payload"] or {}
                ok_rd = rrd["rc"] == 3 and prd.get("code") == "TARGET_DRIFT" and prd.get("digest") is None \
                    and before == after
                record("AC02", "readonly-target-drift-rejected", ok_rd,
                       {"rc": rrd["rc"], "code": prd.get("code"),
                        "locations": sorted({e.get("location") for e in prd.get("errors", []) if e.get("location")}),
                        "cluster_unchanged": before == after, "writeOperations": prd.get("writeOperations")})
    except Exception as exc:
        record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1200:]})
    out = {"task": "K08", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"K08 passed={out['total_passed']} errors={len(errors_out)}", file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
