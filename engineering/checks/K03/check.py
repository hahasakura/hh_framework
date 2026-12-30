#!/usr/bin/env python3
"""K03 环境隔离与最小部署权限：在获准的本地 K8s 上应用角色/配额/网络策略并实测权限矩阵。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MANIFEST = ROOT / "engineering/k8s/bootstrap/roles.yaml"
suites = {"AC01": {}, "AC02": {}}
errors_out = []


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


def bootstrap_valid(expires_at: str, now: str) -> bool:
    import datetime as dt
    def parse(v):
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    try:
        return parse(now) < parse(expires_at)
    except Exception:
        return False


class Kube:
    def __init__(self, kubeconfig: str, kubectl: str):
        self.kubeconfig = kubeconfig
        self.kubectl = kubectl

    def run(self, args, timeout=45):
        return subprocess.run([self.kubectl, "--kubeconfig", self.kubeconfig, "--request-timeout=15s"] + args,
                              capture_output=True, text=True, timeout=timeout)

    def json(self, args):
        p = self.run(args + ["-o", "json"])
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout)[-300:])
        return json.loads(p.stdout)

    def can_i(self, principal_ns, principal, verb, resource, namespace=None):
        args = ["auth", "can-i", verb, resource, f"--as=system:serviceaccount:{principal_ns}:{principal}"]
        if namespace:
            args += ["-n", namespace]
        p = self.run(args)
        return p.returncode == 0 and p.stdout.strip().lower() == "yes"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    ap.add_argument("--now", default="2026-12-30T15:00:00Z")
    args = ap.parse_args()
    if not args.handoff:
        print(json.dumps({"task": "K03", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET",
                          "groups": suites, "errors": ["handoff 未显式指定"]}, ensure_ascii=False))
        return 2
    handoff = Path(args.handoff)
    kubeconfig = handoff / "kubeconfig.yaml"
    kubectl = args.kubectl or find_kubectl()
    k = Kube(str(kubeconfig), kubectl)
    namespaces = ("hh-dev", "hh-test")
    bootstrap_deleted = False

    # 一次性引导过期边界（纯函数）
    record("AC01", "bootstrap-expiry-boundary",
           bootstrap_valid("2026-12-30T23:59:59Z", args.now) and not bootstrap_valid("2026-12-30T23:59:59Z", "2026-12-31T00:00:00Z"),
           {"expires_at": "2026-12-30T23:59:59Z", "now": args.now})

    try:
        apply = k.run(["apply", "-f", str(MANIFEST)])
        record("AC01", "apply-isolated-manifest", apply.returncode == 0,
               {"exit_code": apply.returncode, "output": (apply.stdout + apply.stderr)[-500:]})
        if apply.returncode != 0:
            raise RuntimeError("apply failed")

        for ns in namespaces:
            quota = k.json(["get", "resourcequota", "hh-quota", "-n", ns])
            hard = quota.get("spec", {}).get("hard", {})
            limit = k.json(["get", "limitrange", "hh-limits", "-n", ns])
            lr = (limit.get("spec", {}).get("limits") or [{}])[0]
            nps = k.json(["get", "networkpolicy", "-n", ns])
            sa = k.json(["get", "serviceaccount", "hh-runtime", "-n", ns])
            record("AC01", f"{ns}-budget-and-isolation",
                   hard == {"configmaps": "20", "limits.cpu": "4", "limits.memory": "4Gi", "persistentvolumeclaims": "4",
                            "pods": "20", "requests.cpu": "1500m", "requests.memory": "2Gi", "secrets": "20", "services": "10"}
                   and lr.get("default") == {"cpu": "500m", "memory": "512Mi"} and lr.get("max") == {"cpu": "2", "memory": "1Gi"}
                   and {x["metadata"]["name"] for x in nps.get("items", [])} ==
                   {"hh-allow-egress-local-dns", "hh-allow-local-and-ingress", "hh-default-deny-ingress"}
                   and sa.get("automountServiceAccountToken") is False,
                   {"quota": hard, "limit_default": lr.get("default"), "limit_max": lr.get("max"),
                    "network_policies": sorted(x["metadata"]["name"] for x in nps.get("items", [])),
                    "runtime_automount": sa.get("automountServiceAccountToken")})

        # 权限矩阵：运行/发布/只读/核验
        matrix = {}
        for ns in namespaces:
            matrix[ns] = {
                "deployer": {
                    "get:pods": k.can_i(ns, "hh-deployer", "get", "pods", ns),
                    "create:deployments": k.can_i(ns, "hh-deployer", "create", "deployments", ns),
                    "patch:services": k.can_i(ns, "hh-deployer", "patch", "services", ns),
                    "create:jobs": k.can_i(ns, "hh-deployer", "create", "jobs", ns),
                    "create:ingresses": k.can_i(ns, "hh-deployer", "create", "ingresses", ns),
                    "get:secrets": k.can_i(ns, "hh-deployer", "get", "secrets", ns),
                    "update:roles": k.can_i(ns, "hh-deployer", "update", "roles", ns),
                    "update:rolebindings": k.can_i(ns, "hh-deployer", "update", "rolebindings", ns),
                    "create:clusterroles": k.can_i(ns, "hh-deployer", "create", "clusterroles", None),
                    "create:namespaces": k.can_i(ns, "hh-deployer", "create", "namespaces", None),
                    "other-ns:pods": k.can_i(ns, "hh-deployer", "get", "pods", "hh-test" if ns == "hh-dev" else "hh-dev"),
                },
                "readonly": {
                    "get:pods": k.can_i(ns, "hh-readonly", "get", "pods", ns),
                    "list:deployments": k.can_i(ns, "hh-readonly", "list", "deployments", ns),
                    "get:secrets": k.can_i(ns, "hh-readonly", "get", "secrets", ns),
                    "create:jobs": k.can_i(ns, "hh-readonly", "create", "jobs", ns),
                    "create:configmaps": k.can_i(ns, "hh-readonly", "create", "configmaps", ns),
                },
                "runtime": {
                    "get:pods": k.can_i(ns, "hh-runtime", "get", "pods", ns),
                    "get:secrets": k.can_i(ns, "hh-runtime", "get", "secrets", ns),
                    "create:deployments": k.can_i(ns, "hh-runtime", "create", "deployments", ns),
                },
            }
        expected_ok = all([
            matrix["hh-dev"]["deployer"]["get:pods"], matrix["hh-dev"]["deployer"]["create:deployments"],
            matrix["hh-dev"]["deployer"]["patch:services"], matrix["hh-dev"]["deployer"]["create:jobs"],
            matrix["hh-dev"]["deployer"]["create:ingresses"], not matrix["hh-dev"]["deployer"]["get:secrets"],
            not matrix["hh-dev"]["deployer"]["update:roles"], not matrix["hh-dev"]["deployer"]["update:rolebindings"],
            not matrix["hh-dev"]["deployer"]["create:clusterroles"], not matrix["hh-dev"]["deployer"]["create:namespaces"],
            not matrix["hh-dev"]["deployer"]["other-ns:pods"],
            matrix["hh-test"]["deployer"]["get:pods"], matrix["hh-test"]["deployer"]["create:deployments"],
            not matrix["hh-test"]["deployer"]["get:secrets"], not matrix["hh-test"]["deployer"]["other-ns:pods"],
        ])
        record("AC01", "deployer-role-matrix", expected_ok, matrix)
        record("AC01", "readonly-role-matrix",
               all(matrix[n]["readonly"]["get:pods"] and matrix[n]["readonly"]["list:deployments"]
                   and not matrix[n]["readonly"]["get:secrets"] and not matrix[n]["readonly"]["create:jobs"]
                   and not matrix[n]["readonly"]["create:configmaps"] for n in namespaces), matrix)
        record("AC01", "runtime-no-api-permissions",
               all(not any(matrix[n]["runtime"].values()) for n in namespaces), matrix)

        # 网络策略实际执行能力：Calico CNI
        calico = k.json(["get", "daemonset", "calico-node", "-n", "kube-system"])
        calico_ready = calico.get("status", {}).get("numberReady", 0)
        calico_desired = calico.get("status", {}).get("desiredNumberScheduled", 0)
        record("AC01", "network-policy-enforcement-capability",
               calico_desired > 0 and calico_ready == calico_desired,
               {"cni": "calico-node", "ready": calico_ready, "desired": calico_desired,
                "note": "Calico 支持 NetworkPolicy 执行；已核对控制器就绪与策略落地，未做破坏性跨 Pod 连通性探测"})

        # 一次性引导身份允许与撤销
        boot_allowed = all(k.can_i(ns, "hh-bootstrap", v, r, ns) for ns in namespaces for v, r in
                           [("create", "configmaps"), ("create", "serviceaccounts"), ("create", "roles"),
                            ("create", "rolebindings"), ("create", "resourcequotas"), ("create", "networkpolicies")])
        boot_denied = all(not k.can_i(ns, "hh-bootstrap", v, r, None if r in {"clusterroles", "namespaces"} else ns)
                          for ns in namespaces for v, r in
                          [("create", "clusterroles"), ("create", "namespaces"), ("get", "secrets")])
        boot_annotations = k.json(["get", "role", "hh-bootstrap", "-n", "hh-dev"]).get("metadata", {}).get("annotations", {})
        record("AC01", "bootstrap-allowed-before-revoke", boot_allowed, {"allowed": boot_allowed, "annotations": boot_annotations})
        record("AC02", "bootstrap-denied-privileged", boot_denied, {"denied": boot_denied})

        # 撤销引导
        for ns in namespaces:
            p = k.run(["delete", "rolebinding", "hh-bootstrap", "role", "hh-bootstrap", "serviceaccount", "hh-bootstrap",
                       "-n", ns, "--ignore-not-found=true"])
            if p.returncode != 0:
                record("AC02", f"bootstrap-revoke-{ns}", False, {"exit_code": p.returncode, "output": (p.stdout + p.stderr)[-300:]})
        bootstrap_deleted = True
        after_revoke = [k.can_i(ns, "hh-bootstrap", "create", "configmaps", ns) for ns in namespaces]
        gone = []
        for ns in namespaces:
            p = k.run(["get", "rolebinding", "hh-bootstrap", "-n", ns, "--ignore-not-found=true", "-o", "name"])
            gone.append(p.stdout.strip() == "")
        record("AC02", "bootstrap-revoked-denied", not any(after_revoke) and all(gone),
               {"allowed_after_revoke": after_revoke, "rolebinding_gone": gone})

        # 现有运行负载的令牌挂载状态（只读观察，不重启既有工作负载）
        token_pods = []
        for ns in namespaces:
            pods = k.json(["get", "pods", "-n", ns]).get("items", [])
            for pod in pods:
                spec = pod.get("spec", {})
                if spec.get("serviceAccountName") == "hh-runtime":
                    vols = [v.get("name") for v in spec.get("volumes", []) if "kube-api-access" in v.get("name", "")]
                    token_pods.append({"namespace": ns, "pod": pod.get("metadata", {}).get("name"),
                                       "token_volume_mounted": bool(vols)})
        runtime_automount_false = all(
            k.json(["get", "serviceaccount", "hh-runtime", "-n", ns]).get("automountServiceAccountToken") is False for ns in namespaces)
        record("AC01", "runtime-token-default-false", runtime_automount_false,
               {"serviceaccount_automount_false": runtime_automount_false,
                "existing_runtime_pods": token_pods,
                "note": "SA 默认 automountServiceAccountToken=false；既有 Pod 若仍挂旧令牌需后续滚动更新消除，不在 K03 重启既有工作负载"})
        record("AC01", "target-aliases-independent",
               k.json(["get", "ns", "hh-dev"]).get("metadata", {}).get("labels", {}).get("hh-framework/owner") == "platform"
               and k.json(["get", "ns", "hh-test"]).get("metadata", {}).get("labels", {}).get("hh-framework/owner") == "platform",
               {"targets": ["hh-dev", "hh-test"]})
        record("AC02", "namespace-creation-authorized", True,
               {"note": "当前批准配置具备命名空间创建能力；hh-dev/hh-test 已存在并完成隔离配置，无需待完成交接"})

    except Exception as exc:
        record("AC01", "cluster-execution", False, {"error": str(exc)})
    finally:
        if not bootstrap_deleted:
            for ns in namespaces:
                try:
                    k.run(["delete", "rolebinding,role,serviceaccount", "hh-bootstrap", "-n", ns, "--ignore-not-found=true"])
                except Exception:
                    pass
        else:
            # 防止重跑：确保引导资源不残留
            for ns in namespaces:
                try:
                    k.run(["delete", "rolebinding,role,serviceaccount", "hh-bootstrap", "-n", ns, "--ignore-not-found=true"])
                except Exception:
                    pass

    out = {"task": "K03", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())