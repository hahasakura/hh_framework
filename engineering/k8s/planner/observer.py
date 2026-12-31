"""K08 只读集群观测器：只执行 kubectl get，永不调用写动词、不改动集群。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

SCHEMA_VERSION = "1.0"
ALLOWED_VERBS = {"get"}
FORBIDDEN = ["apply", "create", "delete", "patch", "replace", "edit", "rollout", "scale",
             "set", "label", "annotate", "exec", "cp", "run", "expose", "drain", "cordon"]


class ObserverError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code = code
        self.message = message


def find_kubectl(explicit: str | None = None) -> str:
    for candidate in [explicit, os.environ.get("HH_KUBECTL"), shutil.which("kubectl"),
                      r"C:\Users\mlike\.local\bin\kubectl.exe", "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return "kubectl"


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _get_json(kubectl: str, kubeconfig: str, args: list, timeout: int = 40) -> dict:
    if not args or args[0] not in ALLOWED_VERBS:
        raise ObserverError("WRITE_VERB_FORBIDDEN", "observer only allows kubectl get")
    if any(word in FORBIDDEN for word in args):
        raise ObserverError("WRITE_VERB_FORBIDDEN", "observer rejects write-like arguments")
    cmd = [kubectl, "--kubeconfig", kubeconfig, "--request-timeout=20s"] + args
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise ObserverError("READ_FAILED", (proc.stderr or proc.stdout or "")[-200:])
    try:
        return json.loads(proc.stdout)
    except Exception:
        raise ObserverError("READ_FAILED", "invalid json response")


def _normalize_resources(res: dict) -> dict:
    out = {}
    for key in ("requests", "limits"):
        block = res.get(key) if isinstance(res, dict) else None
        if isinstance(block, dict):
            out[key] = {k: str(v) for k, v in sorted(block.items())}
    return out


def _resolve_kubeconfig(handoff: str | None, kubeconfig: str | None) -> str:
    if kubeconfig:
        return kubeconfig
    if not handoff:
        raise ObserverError("HANDOFF_REQUIRED", "HH_K8S_HANDOFF or --handoff required for readonly mode")
    path = str(Path(handoff) / "kubeconfig.yaml")
    if not Path(path).is_file():
        raise ObserverError("KUBECONFIG_MISSING", "kubeconfig file missing")
    return path


def read_cluster_uid(handoff: str | None = None, kubectl: str | None = None,
                     kubeconfig: str | None = None) -> str:
    """只读读取集群指纹：kube-system 命名空间 UID。"""
    kubectl = find_kubectl(kubectl)
    kubeconfig = _resolve_kubeconfig(handoff, kubeconfig)
    return _get_json(kubectl, kubeconfig, ["get", "namespace", "kube-system", "-o", "json"])["metadata"]["uid"]


def collect_observed(handoff: str | None = None, namespace: str = "hh-test",
                     kubectl: str | None = None, kubeconfig: str | None = None) -> dict:
    kubectl = find_kubectl(kubectl)
    kubeconfig = _resolve_kubeconfig(handoff, kubeconfig)
    cluster_uid = read_cluster_uid(kubectl=kubectl, kubeconfig=kubeconfig)

    deployments = _get_json(kubectl, kubeconfig, ["get", "deployments", "-n", namespace, "-o", "json"]).get("items", [])
    services = _get_json(kubectl, kubeconfig, ["get", "services", "-n", namespace, "-o", "json"]).get("items", [])
    configmaps = _get_json(kubectl, kubeconfig, ["get", "configmaps", "-n", namespace, "-o", "json"]).get("items", [])
    ingresses = _get_json(kubectl, kubeconfig, ["get", "ingresses", "-n", namespace, "-o", "json"]).get("items", [])
    roles = _get_json(kubectl, kubeconfig, ["get", "roles", "-n", namespace, "-o", "json"]).get("items", [])
    bindings = _get_json(kubectl, kubeconfig, ["get", "rolebindings", "-n", namespace, "-o", "json"]).get("items", [])

    resources = []
    for item in deployments:
        containers = ((item.get("spec") or {}).get("template") or {}).get("spec", {}).get("containers", [])
        container = containers[0] if containers else {}
        resources.append({
            "kind": "Deployment", "name": item["metadata"]["name"],
            "labels": item["metadata"].get("labels") or {},
            "image": container.get("image", ""), "digest": "",
            "replicas": (item.get("spec") or {}).get("replicas", 0),
            "resources": _normalize_resources(container.get("resources") or {}),
        })
    for item in services:
        ports = (item.get("spec") or {}).get("ports") or []
        port = ports[0].get("port") if ports else None
        target = ports[0].get("targetPort", port) if ports else None
        resources.append({"kind": "Service", "name": item["metadata"]["name"],
                          "labels": item["metadata"].get("labels") or {},
                          "port": port, "targetPort": target})
    for item in configmaps:
        data = item.get("data") or {}
        data_digest = "sha256:" + hashlib.sha256(_canonical(data).encode("utf-8")).hexdigest()
        resources.append({"kind": "ConfigMap", "name": item["metadata"]["name"],
                          "labels": item["metadata"].get("labels") or {}, "dataDigest": data_digest})

    routes = []
    for item in ingresses:
        spec = item.get("spec") or {}
        has_tls = bool(spec.get("tls"))
        for rule in spec.get("rules") or []:
            host = rule.get("host")
            for path_item in ((rule.get("http") or {}).get("paths") or []):
                backend = (path_item.get("backend") or {}).get("service") or {}
                port_obj = backend.get("port") or {}
                routes.append({"host": host, "path": path_item.get("path", "/"),
                               "service": backend.get("name", ""),
                               "port": port_obj.get("number", port_obj.get("name")), "tls": has_tls})

    role_rules = {}
    for item in roles:
        verbs, res = set(), set()
        for rule in item.get("rules") or []:
            verbs.update(rule.get("verbs") or [])
            res.update(rule.get("apiGroups", []))
            res.update(rule.get("resources") or [])
        role_rules[item["metadata"]["name"]] = (sorted(verbs), sorted(res))
    permissions = []
    for binding in bindings:
        role_name = (binding.get("roleRef") or {}).get("name")
        if (binding.get("roleRef") or {}).get("kind") != "Role" or role_name not in role_rules:
            continue
        verbs, res = role_rules[role_name]
        for subject in binding.get("subjects") or []:
            if subject.get("kind") == "ServiceAccount":
                subject_name = f"ServiceAccount/{subject.get('namespace', namespace)}/{subject.get('name')}"
            else:
                subject_name = f"{subject.get('kind')}/{subject.get('name')}"
            permissions.append({"kind": "Role", "name": role_name, "subject": subject_name,
                                "verbs": verbs, "resources": res})

    return {"schemaVersion": SCHEMA_VERSION, "kind": "ObservedClusterState",
            "target": {"clusterUid": cluster_uid, "namespace": namespace},
            "source": "readonly-kubectl", "resources": resources, "config": {},
            "migrations": [], "permissions": permissions, "routes": routes}
