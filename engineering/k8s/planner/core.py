"""K08 部署计划核心：规范化、安全校验、差异与稳定摘要（纯函数，无 I/O 副作用）。"""
from __future__ import annotations

import copy
import hashlib
import json
import re

SCHEMA_VERSION = "1.0"
TASK = "K08"

DEFAULT_POLICY = {
    "schemaVersion": "1.0",
    "task": "K08",
    "allowedNamespaces": ["hh-dev", "hh-test"],
    "protectedNamespaces": [
        "kube-system", "kube-public", "kube-node-lease", "default", "argocd",
        "ingress-nginx", "shared-infra", "kubesphere-system", "kubernetes-dashboard",
    ],
    "readOnlyVerbs": ["get"],
    "forbiddenWriteVerbs": [
        "apply", "create", "delete", "patch", "replace", "edit", "rollout", "scale",
        "set", "label", "annotate", "exec", "cp", "run", "expose", "drain", "cordon",
    ],
    "sensitiveKeyPattern": "(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential|authorization)",
    "unverifiedOffline": [
        "clusterFingerprint:observed-from-supplied-snapshot",
        "liveClusterState:not-queried",
        "imageDigests:not-verified-in-registry",
        "rbacEffective:not-live-verified",
        "routeReachability:not-live-verified",
        "migrationHistory:not-live-verified",
        "writeAuthorization:not-verified",
    ],
    "unverifiedReadonly": [
        "imageDigests:not-verified-in-registry",
        "rbacEffective:not-enforced-probe",
        "routeReachability:not-live-verified",
        "migrationHistory:not-live-verified",
        "writeAuthorization:not-verified",
        "mutation:not-performed",
    ],
}

VALUE_PATTERNS = [
    ("credential-url", re.compile(r"(?i)[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("inline-credential", re.compile(r"(?i)(?:password|passwd|pwd|token|api[_-]?key)=[^&\s]{4,}")),
]


class PlanRejected(Exception):
    def __init__(self, code: str, errors=None):
        super().__init__(code)
        self.code = code
        self.errors = list(errors or [{"code": code}])


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_of(obj) -> str:
    return "sha256:" + sha256_hex(canonical(obj))


def load_policy(path=None) -> dict:
    if path is None:
        return copy.deepcopy(DEFAULT_POLICY)
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    merged = copy.deepcopy(DEFAULT_POLICY)
    merged.update(data)
    return merged


def scan_sensitive(doc, root_name: str, policy: dict) -> list[dict]:
    errors: list[dict] = []
    seen: set[tuple[str, str]] = set()
    key_re = re.compile(policy["sensitiveKeyPattern"])

    def add(location: str, reason: str):
        marker = (location, reason)
        if marker not in seen:
            seen.add(marker)
            errors.append({"code": "SENSITIVE_VALUE_DETECTED", "location": location, "reason": reason})

    def walk(node, path: str):
        if isinstance(node, dict):
            for key, value in node.items():
                here = f"{path}.{key}" if path else str(key)
                if isinstance(value, str) and value.strip() and key_re.search(str(key)):
                    add(here, "sensitive-key")
                walk(value, here)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]")
        elif isinstance(node, str):
            for reason, pattern in VALUE_PATTERNS:
                if pattern.search(node):
                    add(path, reason)

    walk(doc, root_name)
    return errors


def validate_shape(doc, label: str) -> list[dict]:
    errors: list[dict] = []

    def err(code, location):
        errors.append({"code": code, "location": f"{label}.{location}"})

    if not isinstance(doc, dict):
        err("INVALID_INPUT", "root")
        return errors
    if doc.get("schemaVersion") != SCHEMA_VERSION:
        err("INVALID_INPUT", "schemaVersion")
    target = doc.get("target")
    if not isinstance(target, dict) or not isinstance(target.get("clusterUid"), str) \
            or not isinstance(target.get("namespace"), str):
        err("INVALID_INPUT", "target")
    if label == "desired":
        selector = doc.get("selector")
        if not isinstance(selector, dict) or not isinstance(selector.get("labels"), dict) or not selector["labels"]:
            err("INVALID_INPUT", "selector.labels")
    for field, expect in (("resources", list), ("config", dict), ("migrations", list),
                          ("permissions", list), ("routes", list), ("deletions", list)):
        if field in doc and not isinstance(doc.get(field), expect):
            err("INVALID_INPUT", field)
    resources = doc.get("resources") or []
    if isinstance(resources, list):
        seen = set()
        for index, item in enumerate(resources):
            if not isinstance(item, dict) or not isinstance(item.get("kind"), str) \
                    or not isinstance(item.get("name"), str) or not item.get("kind") or not item.get("name"):
                err("INVALID_INPUT", f"resources[{index}]")
                continue
            key = f"{item['kind']}/{item['name']}"
            if key in seen:
                err("INVALID_INPUT", f"resources[{index}] duplicate {key}")
            seen.add(key)
    deletions = doc.get("deletions") or []
    if isinstance(deletions, list):
        for index, item in enumerate(deletions):
            if not isinstance(item, dict) or not isinstance(item.get("kind"), str) or not isinstance(item.get("name"), str):
                err("INVALID_INPUT", f"deletions[{index}]")
    return errors


def normalize_resources(res: dict) -> dict:
    out = {}
    for key in ("requests", "limits"):
        block = res.get(key) if isinstance(res, dict) else None
        if isinstance(block, dict):
            out[key] = {k: str(v) for k, v in sorted(block.items())}
    return out


def norm_resource(resource: dict, policy: dict) -> dict:
    kind = resource.get("kind")
    name = resource.get("name")
    fields: dict = {}
    if kind == "Deployment":
        fields["image"] = resource.get("image", "")
        fields["digest"] = resource.get("digest", "")
        fields["replicas"] = resource.get("replicas", 0)
        fields["resources"] = normalize_resources(resource.get("resources") or {})
    elif kind == "Service":
        fields["port"] = resource.get("port")
        fields["targetPort"] = resource.get("targetPort")
    elif kind == "ConfigMap":
        if "dataDigest" in resource:
            fields["dataDigest"] = resource.get("dataDigest")
        else:
            fields["dataDigest"] = digest_of(resource.get("data") or {})
    else:
        for key in sorted(resource):
            if key not in ("kind", "name", "labels"):
                fields[key] = resource[key]
    return {"kind": kind, "name": name,
            "labels": {str(k): str(v) for k, v in sorted((resource.get("labels") or {}).items())},
            "fields": fields}


def diff_fields(desired: dict, observed: dict, prefix: str = "") -> list[dict]:
    changes: list[dict] = []
    for key in sorted(set(desired) | set(observed)):
        left, right = desired.get(key), observed.get(key)
        field = prefix + key
        if isinstance(left, dict) and isinstance(right, dict):
            changes.extend(diff_fields(left, right, field + "."))
        elif canonical(left) != canonical(right):
            changes.append({"field": field,
                            "desired": left if not isinstance(left, (dict, list)) else canonical(left),
                            "observed": right if not isinstance(right, (dict, list)) else canonical(right)})
    return changes


def _resource_map(items: list, policy: dict, label: str) -> dict:
    out = {}
    for item in items or []:
        key = f"{item['kind']}/{item['name']}"
        if key in out:
            raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": f"{label} duplicate {key}"}])
        out[key] = norm_resource(item, policy)
    return out


def _digest_category(desired: dict, observed: dict, prefix: str) -> list[dict]:
    items = []
    for key in sorted(set(desired) | set(observed)):
        has_d, has_o = key in desired, key in observed
        left, right = desired.get(key), observed.get(key)
        if has_d and has_o and canonical(left) == canonical(right):
            continue
        op = "add" if has_d and not has_o else "delete" if has_o and not has_d else "change"
        entry = {"op": op, "key": key,
                 "desiredDigest": digest_of(left) if has_d else None,
                 "observedDigest": digest_of(right) if has_o else None}
        if has_d and has_o:
            if isinstance(left, dict) and isinstance(right, dict):
                fields = diff_fields(left, right, prefix)
                if fields:
                    entry["changes"] = fields
        items.append(entry)
    return items


def build_plan(desired: dict, observed: dict, target_uid: str, namespace: str,
               policy: dict | None = None, mode: str = "offline") -> dict:
    policy = copy.deepcopy(policy or DEFAULT_POLICY)
    if mode not in ("offline", "readonly"):
        raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": "mode"}])
    if not isinstance(target_uid, str) or not target_uid.strip():
        raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": "target_uid"}])
    shape = validate_shape(desired, "desired") + validate_shape(observed, "observed")
    if shape:
        raise PlanRejected("INVALID_INPUT", shape)
    sensitive = scan_sensitive(desired, "desired", policy) + scan_sensitive(observed, "observed", policy)
    if sensitive:
        raise PlanRejected("SENSITIVE_VALUE_DETECTED", sensitive)
    protected = set(policy.get("protectedNamespaces") or [])
    allowed = set(policy.get("allowedNamespaces") or [])
    if namespace in protected:
        raise PlanRejected("PROTECTED_NAMESPACE", [
            {"code": "PROTECTED_NAMESPACE", "location": "namespace", "namespace": namespace}])
    if namespace not in allowed:
        raise PlanRejected("NAMESPACE_NOT_ALLOWED", [
            {"code": "NAMESPACE_NOT_ALLOWED", "location": "namespace", "namespace": namespace}])
    if desired["target"].get("namespace") != namespace or observed["target"].get("namespace") != namespace:
        raise PlanRejected("NAMESPACE_MISMATCH", [
            {"code": "NAMESPACE_MISMATCH", "location": "desired.target.namespace"},
            {"code": "NAMESPACE_MISMATCH", "location": "observed.target.namespace"}])
    drift = []
    if desired["target"].get("clusterUid") != target_uid:
        drift.append({"code": "TARGET_DRIFT", "location": "desired.target.clusterUid"})
    if observed["target"].get("clusterUid") != target_uid:
        drift.append({"code": "TARGET_DRIFT", "location": "observed.target.clusterUid"})
    if drift:
        raise PlanRejected("TARGET_DRIFT", drift)

    selector = {str(k): str(v) for k, v in (desired.get("selector") or {}).get("labels", {}).items()}
    desired_res = _resource_map(desired.get("resources") or [], policy, "desired.resources")
    scoped_observed = {}
    for item in observed.get("resources") or []:
        labels = {str(k): str(v) for k, v in (item.get("labels") or {}).items()}
        if all(labels.get(k) == v for k, v in selector.items()):
            key = f"{item['kind']}/{item['name']}"
            if key in scoped_observed:
                raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": f"observed.resources duplicate {key}"}])
            scoped_observed[key] = norm_resource(item, policy)

    declared_deletions = {f"{item['kind']}/{item['name']}" for item in desired.get("deletions") or []}
    undeclared = [key for key in sorted(set(scoped_observed) - set(desired_res)) if key not in declared_deletions]
    if undeclared:
        raise PlanRejected("UNDECLARED_DELETION", [
            {"code": "UNDECLARED_DELETION", "location": f"observed.resources[{key}]"} for key in undeclared])

    resource_diff = []
    affected = []
    for key in sorted(set(desired_res) | set(scoped_observed)):
        has_d, has_o = key in desired_res, key in scoped_observed
        kind, name = key.split("/", 1)
        if has_d and not has_o:
            resource_diff.append({"op": "add", "resource": key, "desiredFields": desired_res[key]["fields"]})
            affected.append({"kind": kind, "name": name, "operation": "add"})
        elif has_o and not has_d:
            resource_diff.append({"op": "delete", "resource": key, "declared": True})
            affected.append({"kind": kind, "name": name, "operation": "delete"})
        else:
            changes = diff_fields(desired_res[key]["fields"], scoped_observed[key]["fields"])
            if changes:
                resource_diff.append({"op": "change", "resource": key, "changes": changes})
                affected.append({"kind": kind, "name": name, "operation": "change"})

    # image digest differences (derived from Deployment-like resources)
    def images_of(resmap):
        return {key: {"image": item["fields"].get("image", ""), "digest": item["fields"].get("digest", "")}
                for key, item in resmap.items() if "image" in item["fields"]}

    d_img, o_img = images_of(desired_res), images_of(scoped_observed)
    image_diff = []
    for key in sorted(set(d_img) | set(o_img)):
        left, right = d_img.get(key), o_img.get(key)
        if left is not None and right is not None and canonical(left) == canonical(right):
            continue
        op = "add" if right is None else "delete" if left is None else "change"
        image_diff.append({"op": op, "resource": key,
                           "desiredImage": (left or {}).get("image"),
                           "desiredDigest": (left or {}).get("digest"),
                           "observedImage": (right or {}).get("image"),
                           "observedDigest": (right or {}).get("digest")})

    config_diff = _digest_category(dict(desired.get("config") or {}), dict(observed.get("config") or {}), "")

    def by_key(items, key_fields, label):
        out = {}
        for item in items or []:
            key = "|".join(str(item.get(k, "")) for k in key_fields)
            if key in out:
                raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": f"{label} duplicate {key}"}])
            out[key] = {k: item.get(k) for k in item}
        return out

    mig_desired = by_key(desired.get("migrations") or [], ["version"], "desired.migrations")
    mig_observed = by_key(observed.get("migrations") or [], ["version"], "observed.migrations")
    migration_diff = _digest_category(mig_desired, mig_observed, "")

    def norm_permission(item):
        return {"kind": item.get("kind"), "name": item.get("name"), "subject": item.get("subject"),
                "verbs": sorted(str(x) for x in item.get("verbs") or []),
                "resources": sorted(str(x) for x in item.get("resources") or [])}

    def norm_route(item):
        return {"host": item.get("host"), "path": item.get("path"), "service": item.get("service"),
                "port": item.get("port"), "tls": bool(item.get("tls"))}

    def category(items, key_fields, label, norm):
        out = {}
        for item in items or []:
            item = norm(item)
            key = "|".join(str(item.get(k, "")) for k in key_fields)
            if key in out:
                raise PlanRejected("INVALID_INPUT", [{"code": "INVALID_INPUT", "location": f"{label} duplicate {key}"}])
            out[key] = item
        return out

    perm_desired = category(desired.get("permissions") or [], ["kind", "name", "subject"], "desired.permissions", norm_permission)
    perm_observed = category(observed.get("permissions") or [], ["kind", "name", "subject"], "observed.permissions", norm_permission)
    permission_diff = _digest_category(perm_desired, perm_observed, "")

    route_desired = category(desired.get("routes") or [], ["host", "path"], "desired.routes", norm_route)
    route_observed = category(observed.get("routes") or [], ["host", "path"], "observed.routes", norm_route)
    route_diff = _digest_category(route_desired, route_observed, "")

    fingerprint = {"targetUid": target_uid, "desiredClusterUid": desired["target"]["clusterUid"],
                   "observedClusterUid": observed["target"]["clusterUid"], "match": True}
    ns_diff = {"target": namespace, "desired": desired["target"]["namespace"],
               "observed": observed["target"]["namespace"], "match": True}
    diff = {"clusterFingerprint": fingerprint, "namespace": ns_diff, "resources": resource_diff,
            "images": image_diff, "config": config_diff, "migrations": migration_diff,
            "permissions": permission_diff, "routes": route_diff}
    unverified = list(policy["unverifiedOffline"] if mode == "offline" else policy["unverifiedReadonly"])
    digest_input = {"schemaVersion": SCHEMA_VERSION, "task": TASK, "mode": mode,
                    "targetUid": target_uid, "namespace": namespace, "clusterFingerprint": fingerprint,
                    "namespaceDiff": ns_diff, "affectedResources": affected, "diff": diff,
                    "unverified": unverified}
    return {"schemaVersion": SCHEMA_VERSION, "task": TASK, "ok": True, "mode": mode,
            "targetUid": target_uid, "namespace": namespace, "clusterFingerprint": fingerprint,
            "affectedResources": affected, "diff": diff, "unverified": unverified,
            "digest": digest_of(digest_input), "writeOperations": 0}
