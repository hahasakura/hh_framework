#!/usr/bin/env python3
"""K02 可离线渲染 Helm Chart 复核。"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHART = ROOT / "engineering/k8s/chart"
VALUES = ROOT / "engineering/k8s/values"
SCHEMA = ROOT / "foundation/web/core/schema/runtime-config.schema.json"

suites = {"AC01": {}, "AC02": {}, "AC03": {}}
errors_out = []


def record(group, case, ok, detail):
    suites[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors_out.append(f"{group}.{case}: {detail}")


def find_helm():
    candidates = [os.environ.get("HH_HELM"), shutil.which("helm"),
                  "/home/user/.local/tools/helm/helm", r"C:\Users\mlike\.local\bin\helm.exe"]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return "helm"


HELM = find_helm()


def run_helm(args, check=True):
    p = subprocess.run([HELM] + args, capture_output=True, text=True, timeout=60)
    if check and p.returncode != 0:
        raise RuntimeError(f"helm failed: {p.returncode}: {(p.stdout + p.stderr)[:500]}")
    return p


def docs_from_text(text):
    return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]


def render(values_file, namespace, release=None, extra=None):
    release = release or namespace
    p = run_helm(["template", release, str(CHART), "-f", str(values_file), "--namespace", namespace] + (extra or []))
    return p.stdout, docs_from_text(p.stdout)


def one(docs, kind, name=None):
    hits = [d for d in docs if d.get("kind") == kind and (name is None or d.get("metadata", {}).get("name") == name)]
    return hits[0] if hits else None


def all_resources(docs):
    return {(d.get("kind"), d.get("metadata", {}).get("name")): d for d in docs}


def canonical_config_digest(config: dict) -> str:
    raw = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def runtime_config_from(docs):
    cm = one(docs, "ConfigMap", "hh-runtime-config")
    return json.loads(cm["data"]["runtime-config.json"])


def static_manifest_from(docs):
    cm = one(docs, "ConfigMap", "hh-static-manifest")
    return json.loads(cm["data"]["static-manifest.json"])


def deep_update(base, patch):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_update(base[k], v)
        else:
            base[k] = v
    return base


def negative_render(label, mutation, expect_code):
    base = yaml.safe_load((VALUES / "hh-local-dev.yaml").read_text("utf-8"))
    # 与 Chart 默认值合并，便于覆盖嵌套字段
    defaults = yaml.safe_load((CHART / "values.yaml").read_text("utf-8"))
    merged = deep_update(copy.deepcopy(defaults), base)
    deep_update(merged, mutation)
    with tempfile.TemporaryDirectory(prefix="hh-k02-neg-") as td:
        vf = Path(td) / "values.yaml"
        vf.write_text(yaml.safe_dump(merged, allow_unicode=True), "utf-8")
        p = run_helm(["template", "hh-dev", str(CHART), "-f", str(vf), "--namespace", "hh-dev"], check=False)
        text = p.stdout + p.stderr
        ok = p.returncode != 0 and expect_code in text
        return ok, {"label": label, "exit_code": p.returncode, "expected_code": expect_code,
                    "matched": expect_code in text, "failure_excerpt": text[-400:] if p.returncode != 0 else ""}


def main():
    dev_values = VALUES / "hh-local-dev.yaml"
    test_values = VALUES / "hh-local-test.yaml"
    dev_text, dev_docs = render(dev_values, "hh-dev")
    test_text, test_docs = render(test_values, "hh-test")
    dev_text2, _ = render(dev_values, "hh-dev")
    test_text2, _ = render(test_values, "hh-test")

    # ---------- AC01 ----------
    lint_dev = run_helm(["lint", str(CHART), "-f", str(dev_values), "--namespace", "hh-dev"], check=False)
    lint_test = run_helm(["lint", str(CHART), "-f", str(test_values), "--namespace", "hh-test"], check=False)
    record("AC01", "helm-lint", lint_dev.returncode == 0 and lint_test.returncode == 0,
           {"dev": lint_dev.returncode, "test": lint_test.returncode,
            "stderr": (lint_dev.stdout + lint_dev.stderr)[-300:] if lint_dev.returncode else ""})
    record("AC01", "helm-template-two-envs", bool(dev_docs) and bool(test_docs), {"dev_docs": len(dev_docs), "test_docs": len(test_docs)})
    record("AC01", "two-renders-stable", dev_text == dev_text2 and test_text == test_text2,
           {"dev_stable": dev_text == dev_text2, "test_stable": test_text == test_text2})

    # 单一常驻后端工作负载与运行身份；迁移身份分离
    deployments = [d for d in dev_docs if d.get("kind") == "Deployment"]
    sa_runtime = one(dev_docs, "ServiceAccount", "hh-local-runtime")
    sa_migrator = one(dev_docs, "ServiceAccount", "hh-local-migrator")
    dep = one(dev_docs, "Deployment", "hh-server")
    pod_spec = dep["spec"]["template"]["spec"] if dep else {}
    ok = (len(deployments) == 1 and sa_runtime is not None and sa_migrator is not None
          and dep is not None and pod_spec.get("serviceAccountName") == "hh-local-runtime"
          and sa_runtime.get("metadata", {}).get("annotations", {}).get("hh.local/role") == "runtime"
          and sa_migrator.get("metadata", {}).get("annotations", {}).get("hh.local/role") == "migration"
          and not any(d.get("kind") == "Job" for d in dev_docs))
    record("AC01", "single-workload-and-identity", ok,
           {"deployments": len(deployments), "runtime_sa": sa_runtime is not None, "migrator_sa": sa_migrator is not None,
            "deployment_sa": pod_spec.get("serviceAccountName"), "default_jobs": sum(1 for d in dev_docs if d.get("kind") == "Job")})

    # 所有作用域、镜像、端口与探针均有来源
    values = deep_update(yaml.safe_load((CHART / "values.yaml").read_text("utf-8")), yaml.safe_load(dev_values.read_text("utf-8")))
    container = pod_spec.get("containers", [{}])[0] if dep else {}
    module_manifest = json.loads(one(dev_docs, "ConfigMap", "hh-module-manifest")["data"]["modules.json"])
    namespaces = {d.get("metadata", {}).get("namespace") for d in dev_docs if d.get("metadata", {}).get("namespace")}
    images = {c.get("image") for c in pod_spec.get("containers", [])}
    expected_image = f"{values['image']['repository']}:{values['image']['tag']}"
    ok = (namespaces == {"hh-dev"} and images == {expected_image} and container.get("ports", [{}])[0].get("containerPort") == values["service"]["port"]
          and container.get("livenessProbe", {}).get("httpGet", {}).get("path") == values["probes"]["liveness"]["path"]
          and container.get("readinessProbe", {}).get("httpGet", {}).get("path") == values["probes"]["readiness"]["path"]
          and module_manifest.get("enabled") == [] and module_manifest.get("readiness") == "/readyz"
          and module_manifest.get("migrationRoles") == values["migrations"]["moduleRoles"]
          and container.get("resources", {}).get("limits") == {"cpu": "500m", "memory": "512Mi"})
    record("AC01", "sources-inventory", ok,
           {"namespace": sorted(namespaces), "image": sorted(images), "port": container.get("ports"),
            "probes": [container.get("livenessProbe", {}).get("httpGet"), container.get("readinessProbe", {}).get("httpGet")],
            "modules_enabled": module_manifest.get("enabled"), "readiness": module_manifest.get("readiness")})
    service = one(dev_docs, "Service", "hh-server")
    record("AC01", "service-clusterip-only", service is not None and service.get("spec", {}).get("type") == "ClusterIP",
           {"service_type": service.get("spec", {}).get("type") if service else None})
    scoped = [d.get("kind") for d in dev_docs if d.get("kind") in {"ClusterRole", "ClusterRoleBinding", "Namespace", "CustomResourceDefinition", "PersistentVolume"}]
    record("AC01", "default-no-cluster-scoped-objects", not scoped and all(d.get("metadata", {}).get("namespace") for d in dev_docs),
           {"cluster_scoped_kinds": scoped})

    # ---------- AC02 ----------
    neg_cases = [
        ("missing-image-version", {"image": {"tag": "", "digest": ""}}, "IMAGE_VERSION_REQUIRED"),
        ("both-entry-options", {"ingress": {"enabled": True, "className": "nginx", "host": "a.local"},
                                "gateway": {"enabled": True, "className": "nginx", "host": "a.local"}}, "ENTRY_EXCLUSIVE"),
        ("plaintext-secret-ref-value", {"secretRefs": [{"name": "hh-db", "key": "DATABASE_URL", "env": "HH_DB", "value": "plain"}]}, "PLAINTEXT_SECRET_FORBIDDEN"),
        ("plaintext-top-level-secret", {"password": "plain-text"}, "PLAINTEXT_SECRET_FORBIDDEN"),
        ("global-admin-binding", {"globalAdmin": True}, "GLOBAL_BINDING_FORBIDDEN"),
        ("cluster-role-binding", {"rbac": {"createClusterRole": True}}, "GLOBAL_BINDING_FORBIDDEN"),
        ("unbounded-resources", {"resources": {"limits": {"cpu": "", "memory": ""}}}, "RESOURCE_LIMIT_REQUIRED"),
        ("missing-resource-requests", {"resources": {"requests": {"cpu": "", "memory": ""}}}, "RESOURCE_REQUEST_REQUIRED"),
        ("untargeted-cluster", {"target": {"clusterId": ""}}, "TARGET_REQUIRED"),
        ("untargeted-namespace", {"target": {"namespace": ""}}, "TARGET_REQUIRED"),
    ]
    for label, mutation, expect in neg_cases:
        ok, detail = negative_render(label, mutation, expect)
        record("AC02", label, ok, detail)
    # namespace 与 Release.Namespace 不一致
    base = yaml.safe_load((CHART / "values.yaml").read_text("utf-8"))
    dev = yaml.safe_load(dev_values.read_text("utf-8")); merged = deep_update(base, dev)
    with tempfile.TemporaryDirectory(prefix="hh-k02-neg-") as td:
        vf = Path(td) / "values.yaml"; vf.write_text(yaml.safe_dump(merged), "utf-8")
        p = run_helm(["template", "hh-dev", str(CHART), "-f", str(vf), "--namespace", "hh-other"], check=False)
        ok = p.returncode != 0 and "TARGET_NAMESPACE_MISMATCH" in (p.stdout + p.stderr)
        record("AC02", "namespace-mismatch", ok, {"exit_code": p.returncode, "excerpt": (p.stdout + p.stderr)[-300:]})

    # ---------- AC03 ----------
    dev_rc = runtime_config_from(dev_docs)
    test_rc = runtime_config_from(test_docs)
    schema = json.loads(SCHEMA.read_text("utf-8"))
    try:
        import jsonschema
        jsonschema.validate(dev_rc, schema); jsonschema.validate(test_rc, schema)
        schema_ok = True
    except Exception as exc:
        schema_ok = False
        record("AC03", "f05-schema-validation", False, {"error": str(exc)})
    if schema_ok:
        record("AC03", "f05-schema-validation", True, {"schema": schema.get("$id")})
    dev_static = static_manifest_from(dev_docs); test_static = static_manifest_from(test_docs)
    same_frontend = dev_static.get("frontendImage") == test_static.get("frontendImage") == f"{dev['frontend']['repository']}:{dev['frontend']['tag']}"
    record("AC03", "two-envs-same-frontend-image", same_frontend,
           {"dev": dev_static.get("frontendImage"), "test": test_static.get("frontendImage")})
    dev_digest = canonical_config_digest(dev_rc); test_digest = canonical_config_digest(test_rc)
    record("AC03", "config-digest-changes-with-allowed-fields", dev_digest != test_digest,
           {"dev": dev_digest, "test": test_digest, "dev_keys": sorted(dev_rc), "test_configVersion": test_rc.get("configVersion")})
    # 改变允许字段摘要变化；改变静态包字段不影响运行配置摘要
    base = yaml.safe_load((CHART / "values.yaml").read_text("utf-8")); merged = deep_update(base, dev)
    with tempfile.TemporaryDirectory(prefix="hh-k02-ac03-") as td:
        tmp = Path(td)
        def render_cfg(mutation):
            m = copy.deepcopy(merged); deep_update(m, mutation)
            vf = tmp / "v.yaml"; vf.write_text(yaml.safe_dump(m, allow_unicode=True), "utf-8")
            _, ds = render(vf, "hh-dev"); return canonical_config_digest(runtime_config_from(ds))
        changed_cfg = render_cfg({"runtimeConfig": {"configVersion": "dev-2"}})
        changed_static = render_cfg({"staticPackage": {"version": "0.1.0-dev-2"}})
        ok = changed_cfg != dev_digest and changed_static == dev_digest
        record("AC03", "digest-follows-allowed-field-only", ok,
               {"original": dev_digest, "changed_cfg": changed_cfg, "changed_static": changed_static})
    # 非法来源与内嵌秘密被拒
    neg_auth = [
        ("invalid-runtime-api-base", {"runtimeConfig": {"apiBase": "https://evil.example/api"}}, "RUNTIME_CONFIG_PATH_NOT_ALLOWED"),
        ("invalid-runtime-app", {"runtimeConfig": {"appId": "evil-app"}}, "RUNTIME_CONFIG_APP_NOT_ALLOWED"),
        ("invalid-runtime-flag", {"runtimeConfig": {"featureFlags": {"evilFlag": True}}}, "RUNTIME_CONFIG_FLAG_NOT_ALLOWED"),
        ("embedded-secret-in-config", {"runtimeConfig": {"configVersion": "secret-1"}}, "PLAINTEXT_SECRET_FORBIDDEN"),
    ]
    for label, mutation, expect in neg_auth:
        ok, detail = negative_render(label, mutation, expect)
        record("AC03", label, ok, detail)
    # 静态包、公开配置、私密引用分离
    runtime_cm = one(dev_docs, "ConfigMap", "hh-runtime-config")
    static_cm = one(dev_docs, "ConfigMap", "hh-static-manifest")
    raw_runtime = json.dumps(runtime_cm, ensure_ascii=False)
    envs = pod_spec.get("env", [])
    secret_envs = [e for e in envs if "valueFrom" in e]
    ok = (set(runtime_cm["data"].keys()) == {"runtime-config.json"} and set(static_cm["data"].keys()) == {"static-manifest.json"}
          and "DATABASE_URL" not in raw_runtime and "hh-db-runtime" not in raw_runtime
          and all("secretKeyRef" in e.get("valueFrom", {}) and "value" not in e for e in secret_envs)
          and not any("secret" in k.lower() for k in runtime_cm.get("data", {})))
    record("AC03", "public-static-private-separation", ok,
           {"runtime_keys": sorted(runtime_cm["data"]), "static_keys": sorted(static_cm["data"]),
            "secret_envs": [e.get("name") for e in secret_envs]})
    # 重跑稳定
    _, rerun_docs = render(dev_values, "hh-dev")
    record("AC03", "rerun-stable", canonical_config_digest(runtime_config_from(rerun_docs)) == dev_digest, {"digest": dev_digest})

    out = {"task": "K02", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
