"""K09 发布模型（纯函数）：计划摘要、资源清单、配置摘要、回执与迁移清单计算。"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engineering.k8s.planner.core import canonical, digest_of, DEFAULT_POLICY  # noqa: E402

SCHEMA_VERSION = "1.0"
TASK = "K09"
NS_ALLOWED = list(DEFAULT_POLICY["allowedNamespaces"])
NS_PROTECTED = list(DEFAULT_POLICY["protectedNamespaces"])
NODE = "k8s-node01"
WEB_IMAGE = "registry.cn-hangzhou.aliyuncs.com/acs/nginx:latest"
SERVER_REPOSITORY = "hh-framework/hh-server"
SERVER_TAG = "0.1.0-k04-c67cb6de2751"
SERVER_IMAGE = SERVER_REPOSITORY + ":" + SERVER_TAG
SERVER_JAR_DIGEST = "sha256:5a1541b61e24337c94b43b872562dba50b9f239c17e240a1d81070ab394ee73c"
INSTALL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,30}$")


def plan_digest(plan: dict) -> str:
    body = {k: v for k, v in plan.items() if k != "planDigest"}
    return digest_of(body)


def seal_plan(plan: dict) -> dict:
    out = copy.deepcopy(plan)
    out.pop("planDigest", None)
    out["planDigest"] = plan_digest(out)
    return out


def config_data(plan: dict) -> dict:
    cfg = plan["release"]["config"]
    return {
        "config-version": str(cfg["version"]),
        "probe-ref": str(cfg["probeRef"]),
        "modules.json": canonical({"enabled": sorted(plan["release"]["modules"])}),
        "runtime-config.json": canonical({
            "appId": "sandbox-web",
            "configVersion": str(cfg["version"]),
            "probeRef": str(cfg["probeRef"]),
        }),
    }


def config_digest(plan: dict) -> str:
    return digest_of(config_data(plan))


def page_html(plan: dict) -> str:
    rel = plan["release"]
    return ("<!doctype html><html><head><meta charset=\"utf-8\"><title>HH Framework Sandbox</title></head>"
            f"<body data-entry=\"k09-sandbox\"><h1>HH Framework Sandbox</h1>"
            f"<p>entry=k09-sandbox version={rel['version']} config={rel['config']['version']} "
            f"plan={str(plan['planDigest'])[:19]}</p></body></html>\n")


def names(plan: dict) -> dict:
    base = "hh-" + plan["installId"]
    return {
        "page": base + "-page",
        "config": base + "-config",
        "routes": base + "-routes",
        "web_deploy": base + "-web",
        "server_deploy": base + "-server",
        "web_service": base + "-web",
        "server_service": base + "-server",
    }


def plan_label(plan: dict) -> str:
    return str(plan["planDigest"]).replace("sha256:", "")[:16]


def labels(plan: dict, component: str, app: str) -> dict:
    return {
        "app": app,
        "app.kubernetes.io/part-of": "hh-framework",
        "hh-framework/owner": "platform",
        "hh.local/release": plan["installId"],
        "hh.local/component": component,
        "hh.local/plan-digest": plan_label(plan),
    }


def pod_labels(plan: dict, component: str, app: str) -> dict:
    return {
        "app": app,
        "app.kubernetes.io/part-of": "hh-framework",
        "hh-framework/owner": "platform",
        "hh.local/release": plan["installId"],
        "hh.local/component": component,
    }


def render_resources(plan: dict) -> dict:
    n = names(plan)
    ns = plan["target"]["namespace"]
    rel = plan["release"]
    server_app = n["server_deploy"]
    web_app = n["web_deploy"]
    probe_ref = rel["config"]["probeRef"]
    cfg_digest = config_digest(plan)
    page = {
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": n["page"], "namespace": ns, "labels": labels(plan, "page", "hh-release-page")},
        "data": {"index.html": page_html(plan)},
    }
    config = {
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": n["config"], "namespace": ns, "labels": labels(plan, "config", "hh-release-config")},
        "data": config_data(plan),
    }
    web_deploy = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": n["web_deploy"], "namespace": ns, "labels": labels(plan, "web", web_app)},
        "spec": {"replicas": 1, "selector": {"matchLabels": {"app": web_app}},
                 "template": {"metadata": {"labels": pod_labels(plan, "web", web_app),
                                           "annotations": {"hh.local/page-digest": digest_of(page_html(plan))}},
                              "spec": {"serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                                       "nodeSelector": {"kubernetes.io/hostname": NODE},
                                       "terminationGracePeriodSeconds": 1,
                                       "containers": [{
                                           "name": "web", "image": WEB_IMAGE, "imagePullPolicy": "IfNotPresent",
                                           "ports": [{"containerPort": 80, "name": "http"}],
                                           "readinessProbe": {"httpGet": {"path": "/", "port": 80},
                                                              "initialDelaySeconds": 1, "periodSeconds": 2,
                                                              "timeoutSeconds": 2, "failureThreshold": 10},
                                           "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                                         "limits": {"cpu": "100m", "memory": "64Mi"}},
                                           "volumeMounts": [{"name": "page", "mountPath": "/usr/share/nginx/html/index.html",
                                                             "subPath": "index.html", "readOnly": True}]}],
                                       "volumes": [{"name": "page", "configMap": {"name": n["page"]}}]}}},
    }
    server_deploy = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": n["server_deploy"], "namespace": ns, "labels": labels(plan, "server", server_app)},
        "spec": {"replicas": int(rel["replicas"]),
                 "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": "100%"}},
                 "selector": {"matchLabels": {"app": server_app}},
                 "template": {"metadata": {"labels": pod_labels(plan, "server", server_app),
                                           "annotations": {"hh.local/config-digest": cfg_digest}},
                              "spec": {"serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                                       "nodeSelector": {"kubernetes.io/hostname": NODE},
                                       "terminationGracePeriodSeconds": 1,
                                       "containers": [{
                                           "name": "server", "image": rel["image"]["repository"] + ":" + rel["image"]["tag"],
                                           "imagePullPolicy": "Never",
                                           "env": [{"name": "HH_PROBE", "value": probe_ref}],
                                           "ports": [{"containerPort": 8080, "name": "http"}],
                                           "readinessProbe": {"httpGet": {"path": "/v1/health/ready", "port": 8080,
                                                                           "httpHeaders": [{"name": "X-Probe-Ref", "value": probe_ref}]},
                                                              "initialDelaySeconds": 1, "periodSeconds": 2,
                                                              "timeoutSeconds": 2, "failureThreshold": 120},
                                           "resources": {"requests": {"cpu": "100m", "memory": "256Mi"},
                                                         "limits": {"cpu": "500m", "memory": "512Mi"}}}]}}},
    }
    web_service = {
        "apiVersion": "v1", "kind": "Service",
        "metadata": {"name": n["web_service"], "namespace": ns, "labels": labels(plan, "web", web_app)},
        "spec": {"type": "ClusterIP", "selector": {"app": web_app},
                 "ports": [{"name": "http", "port": 80, "targetPort": 80}]},
    }
    server_service = {
        "apiVersion": "v1", "kind": "Service",
        "metadata": {"name": n["server_service"], "namespace": ns, "labels": labels(plan, "server", server_app)},
        "spec": {"type": "ClusterIP", "selector": {"app": server_app},
                 "ports": [{"name": "http", "port": 8080, "targetPort": 8080}]},
    }
    return {"configmaps": [page, config], "deployments": [web_deploy, server_deploy],
            "services": [web_service, server_service]}


def routes_data(plan: dict) -> str:
    n = names(plan)
    return canonical({
        "activePlanDigest": plan["planDigest"],
        "activeVersion": str(plan["release"]["version"]),
        "routes": [
            {"host": "k09-sandbox.hh.local", "path": "/", "service": n["web_service"], "port": 80},
            {"host": "k09-sandbox.hh.local", "path": "/v1", "service": n["server_service"], "port": 8080},
        ],
    })


def activation_record(plan: dict) -> dict:
    return {"schemaVersion": "1.0", "installId": plan["installId"], "clusterUid": plan["target"]["clusterUid"],
            "namespace": plan["target"]["namespace"], "planDigest": plan["planDigest"],
            "enabled": False, "adapter": "synthetic", "adminGranted": False,
            "controlledEntry": "synthetic-disabled"}


def validate_plan_shape(plan: dict) -> list[dict]:
    errors = []

    def err(code, location):
        errors.append({"code": code, "location": location})

    if not isinstance(plan, dict) or plan.get("schemaVersion") != "1.0" or plan.get("kind") != "ReleasePlan":
        err("INVALID_PLAN", "root")
        return errors
    if not isinstance(plan.get("installId"), str) or not INSTALL_ID_RE.match(plan.get("installId", "")):
        err("INVALID_PLAN", "installId")
    target = plan.get("target") or {}
    if not target.get("clusterUid") or not target.get("namespace"):
        err("INVALID_PLAN", "target")
    rel = plan.get("release") or {}
    for key in ("version", "image", "config", "modules", "page", "migrations"):
        if key not in rel:
            err("INVALID_PLAN", "release." + key)
    if not isinstance(rel.get("replicas"), int) or not (1 <= rel.get("replicas", 0) <= 5):
        err("INVALID_PLAN", "release.replicas")
    image = rel.get("image") or {}
    if image.get("repository") != SERVER_REPOSITORY or image.get("tag") != SERVER_TAG:
        err("IMAGE_NOT_ALLOWED", "release.image")
    if not isinstance(image.get("digest"), str) or not image.get("digest", "").startswith("sha256:"):
        err("INVALID_PLAN", "release.image.digest")
    cfg = rel.get("config") or {}
    for key in ("version", "probeRef", "expectedDigest"):
        if not cfg.get(key):
            err("INVALID_PLAN", "release.config." + key)
    if not isinstance(rel.get("modules"), list) or not rel.get("modules"):
        err("INVALID_PLAN", "release.modules")
    migs = rel.get("migrations")
    if not isinstance(migs, list) or not migs:
        err("INVALID_PLAN", "release.migrations")
    else:
        seen = set()
        for i, item in enumerate(migs):
            if not isinstance(item, dict) or not item.get("version") or not item.get("checksum") or not item.get("script"):
                err("INVALID_PLAN", f"release.migrations[{i}]")
            elif item["version"] in seen:
                err("INVALID_PLAN", f"release.migrations[{i}] duplicate")
            else:
                seen.add(item["version"])
    return errors
