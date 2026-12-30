#!/usr/bin/env python3
"""K01 只读核实本地集群。

- --offline：仅读取脱敏样本快照，不接触集群、不读取凭据文件。
- --read-only：显式传入交接目录、配置与预期集群 UID，仅通过受信任 kubectl 执行只读请求。
输出区分 snapshot / observed / gaps；不输出 Secret 内容、连接配置、kubeconfig 内容或地址。
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SAMPLE = HERE / "sample-snapshot.json"
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
BANNED_OUTPUT = ("DATABASE_URL", "MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD", "ANTHROPIC_API_KEY",
                 "DEVOPS_API_TOKEN", "client-key-data", "BEGIN PRIVATE KEY", "BEGIN RSA PRIVATE KEY",
                 "https://", "postgresql://", "api_server")
SNAPSHOT_FIELDS = ("exported_at", "cluster_uid", "client_certificate_expires_at",
                   "all_namespace_names", "nodes", "services", "secret_count")


def parse_time(value):
    if not isinstance(value, str) or not RFC3339.match(value):
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_now(now):
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if isinstance(now, dt.datetime):
        return now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)
    parsed = parse_time(now)
    return parsed


def sanitize_snapshot(raw: dict) -> dict:
    """只保留脱敏字段；绝不复制 api_server、secret_index 的键或任何凭据。"""
    out = {}
    for field in SNAPSHOT_FIELDS:
        if field in raw:
            if field == "services":
                out[field] = [{"namespace": s.get("namespace"), "name": s.get("name"), "type": s.get("type")}
                              for s in (raw.get(field) or []) if isinstance(s, dict)]
            elif field == "nodes":
                out[field] = [{"name": n.get("name"), "ready": n.get("ready"),
                               "kubelet_version": n.get("kubelet_version")}
                              for n in (raw.get(field) or []) if isinstance(n, dict)]
            else:
                out[field] = raw[field]
    if "secret_count" not in out:
        out["secret_count"] = len(raw.get("secret_index", []) or [])
    return out


def load_snapshot(path: Path) -> dict:
    raw = json.loads(Path(path).read_text("utf-8"))
    return sanitize_snapshot(raw)


def assert_safe_output(obj) -> None:
    text = json.dumps(obj, ensure_ascii=False)
    for token in BANNED_OUTPUT:
        if token and token in text:
            raise RuntimeError(f"output safety violation: {token}")


class Runner:
    """受控 kubectl 执行器；只执行参数列表，不经过 shell，不回显 stderr。"""

    def __init__(self, kubectl: str | None = None, timeout: int = 15):
        self.kubectl = kubectl
        self.timeout = timeout

    def available(self) -> bool:
        cmd = self.kubectl or shutil.which("kubectl")
        if not cmd:
            return False
        if os.path.sep in cmd or "/" in cmd or "\\" in cmd:
            return Path(cmd).is_file()
        return shutil.which(cmd) is not None

    def run(self, args: list[str]) -> tuple[int, str, str]:
        cmd = [self.kubectl or shutil.which("kubectl") or "kubectl"] + args
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
            return p.returncode, p.stdout, p.stderr
        except Exception as exc:
            return 124, "", type(exc).__name__


def _kubectl_base(kubeconfig: str) -> list[str]:
    return ["--kubeconfig", kubeconfig, "--request-timeout=10s"]


def classify_error(stderr: str) -> str:
    s = (stderr or "").lower()
    if "forbidden" in s:
        return "FORBIDDEN"
    if "unauthorized" in s or "certificate" in s or "expired" in s or "auth" in s:
        return "AUTH_FAILED"
    return "API_UNREACHABLE"


def cert_expiry_from_kubeconfig(runner: Runner, kubeconfig: str) -> tuple[str | None, str | None]:
    """仅读取客户端证书公钥部分到期时间，不读取/输出私钥或配置正文。"""
    rc, out, _ = runner.run(_kubectl_base(kubeconfig) + ["config", "view", "--raw", "-o", "json"])
    if rc != 0:
        return None, "KUBECONFIG_VIEW_FAILED"
    try:
        data = json.loads(out)
        users = data.get("users") or []
        cert_b64 = users[0]["user"].get("client-certificate-data") if users else None
        if not cert_b64:
            return None, "CLIENT_CERT_NOT_FOUND"
        pem = base64.b64decode(cert_b64)
        fd, tmp = tempfile.mkstemp(suffix=".crt")
        try:
            os.write(fd, pem)
            os.close(fd)
            info = ssl._ssl._test_decode_cert(tmp)
            expiry = dt.datetime.strptime(info["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
            return expiry.isoformat().replace("+00:00", "Z"), None
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    except Exception:
        return None, "CLIENT_CERT_PARSE_FAILED"


def offline_probe(snapshot_path: Path | None = None, now=None, expected_uid: str | None = None) -> dict:
    path = snapshot_path or DEFAULT_SAMPLE
    snapshot = load_snapshot(path)
    gaps = []
    now_dt = normalize_now(now)
    if expected_uid and snapshot.get("cluster_uid") != expected_uid:
        gaps.append({"code": "UID_MISMATCH", "stage": "offline", "message": "样本集群标识与预期目标不一致"})
    cert = parse_time(snapshot.get("client_certificate_expires_at"))
    if cert is None:
        gaps.append({"code": "CERT_EXPIRY_UNKNOWN", "stage": "offline", "message": "样本证书到期时间不可解析"})
    elif now_dt and cert <= now_dt:
        gaps.append({"code": "CREDENTIAL_EXPIRED", "stage": "offline", "message": "样本客户端证书已过期"})
    nodes = snapshot.get("nodes") or []
    if not nodes:
        gaps.append({"code": "NODES_UNVERIFIED", "stage": "offline", "message": "快照缺少节点信息"})
    observed = {"online": False, "api_reachable": "unknown", "version": "unknown",
                "certificate_expiry": snapshot.get("client_certificate_expires_at")}
    result = {"mode": "offline", "snapshot": snapshot, "observed": observed, "gaps": gaps,
              "decision": "PASS" if not gaps else "STOP",
              "confirmed": {"snapshot_fields": sorted(snapshot.keys()), "online": False},
              "unknown": [g["code"] for g in gaps] + ["online_api", "online_permissions"]}
    assert_safe_output(result)
    return result


def _read_json_kubectl(runner: Runner, base: list[str], args: list[str]):
    rc, out, err = runner.run(base + args)
    if rc != 0:
        return None, classify_error(err)
    try:
        return json.loads(out), None
    except Exception:
        return None, "RESPONSE_PARSE_FAILED"


def read_only_probe(handoff: Path, kubeconfig: Path, expected_uid: str, namespace: str = "hh-test",
                    kubectl: str | None = None, now=None, runner: Runner | None = None) -> dict:
    """仅只读请求。任何前置失败即停止，绝不回退其他身份或管理员配置。"""
    runner = runner or Runner(kubectl)
    now_dt = normalize_now(now)
    gaps, observed = [], {"online": True, "api_reachable": "unknown", "version": "unknown"}
    snapshot = {}
    try:
        snapshot_raw = json.loads((Path(handoff) / "cluster-info.json").read_text("utf-8"))
        snapshot = sanitize_snapshot(snapshot_raw)
    except Exception:
        gaps.append({"code": "SNAPSHOT_MISSING", "stage": "snapshot", "message": "交接快照缺失或不可读"})
        snapshot = {}
    if not runner.available():
        gaps.append({"code": "TOOL_MISSING", "stage": "preflight", "message": "kubectl 不可用，停止在线步骤"})
    if not expected_uid or not isinstance(expected_uid, str):
        gaps.append({"code": "TARGET_MISSING", "stage": "preflight", "message": "必须显式传入预期集群 UID"})
    if Path(kubeconfig).is_file() is False:
        gaps.append({"code": "CONFIG_MISSING", "stage": "preflight", "message": "显式配置不存在"})
    if gaps:
        result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                  "decision": "STOP", "confirmed": {"snapshot_fields": sorted(snapshot.keys()), "online": False},
                  "unknown": [g["code"] for g in gaps]}
        assert_safe_output(result)
        return result
    if snapshot.get("cluster_uid") != expected_uid:
        gaps.append({"code": "UID_MISMATCH", "stage": "target", "message": "交接快照集群 UID 与预期目标不一致"})
        result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                  "decision": "STOP", "confirmed": {"snapshot_fields": sorted(snapshot.keys()), "online": False},
                  "unknown": [g["code"] for g in gaps] + ["online_api", "online_permissions"]}
        assert_safe_output(result)
        return result

    base = _kubectl_base(str(kubeconfig))
    # 先以只读身份核对目标 UID（kube-system 命名空间 UID = 集群 UID）。
    rc, out, err = runner.run(base + ["get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}"])
    if rc != 0:
        gaps.append({"code": classify_error(err), "stage": "identity", "message": "无法读取集群身份，停止在线步骤"})
        result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                  "decision": "STOP", "confirmed": {"online": False}, "unknown": [g["code"] for g in gaps]}
        assert_safe_output(result)
        return result
    online_uid = out.strip()
    observed["cluster_uid"] = online_uid
    observed["target_match"] = online_uid == expected_uid
    if online_uid != expected_uid:
        gaps.append({"code": "UID_MISMATCH", "stage": "identity", "message": "在线集群 UID 与预期目标不一致"})
        result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                  "decision": "STOP", "confirmed": {"online": False}, "unknown": [g["code"] for g in gaps] + ["online_api", "online_permissions"]}
        assert_safe_output(result)
        return result

    # 证书有效期：优先在线解析客户端证书，快照有效期作为交接值分开记录。
    online_expiry, cert_err = cert_expiry_from_kubeconfig(runner, str(kubeconfig))
    observed["certificate_expiry"] = online_expiry
    observed["snapshot_certificate_expiry"] = snapshot.get("client_certificate_expires_at")
    if online_expiry is None:
        gaps.append({"code": "CERT_EXPIRY_UNKNOWN", "stage": "certificate", "message": "客户端证书有效期未能确认"})
        gaps.append({"code": cert_err or "CERT_EXPIRY_UNKNOWN", "stage": "certificate", "message": "证书解析失败"})
    else:
        exp = parse_time(online_expiry)
        if exp is None or (now_dt and exp <= now_dt):
            gaps.append({"code": "CREDENTIAL_EXPIRED", "stage": "certificate", "message": "客户端证书已过期，停止在线步骤"})
            result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                      "decision": "STOP", "confirmed": {"online": False}, "unknown": [g["code"] for g in gaps]}
            assert_safe_output(result)
            return result

    # API 连通性与版本
    version, err_code = _read_json_kubectl(runner, base, ["get", "--raw", "/version"])
    if version is None:
        gaps.append({"code": err_code or "API_UNREACHABLE", "stage": "api", "message": "API 不可达或无权限，停止在线步骤"})
        result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
                  "decision": "STOP", "confirmed": {"online": False}, "unknown": [g["code"] for g in gaps]}
        assert_safe_output(result)
        return result
    observed["api_reachable"] = True
    observed["version"] = version.get("gitVersion")
    rc_client, out_client, _ = runner.run(["version", "--client", "-o", "json"])
    try:
        observed["kubectl_client_version"] = json.loads(out_client or "{}").get("clientVersion", {}).get("gitVersion") if rc_client == 0 else "unknown"
    except Exception:
        observed["kubectl_client_version"] = "unknown"

    # 节点与可用容量（仅保留脱敏字段）
    nodes_doc, err_code = _read_json_kubectl(runner, base, ["get", "nodes", "-o", "json"])
    if nodes_doc is None:
        gaps.append({"code": err_code or "NODES_UNVERIFIED", "stage": "nodes", "message": "节点信息未验证"})
    else:
        nodes = []
        for n in nodes_doc.get("items", []):
            conds = {c.get("type"): c.get("status") for c in n.get("status", {}).get("conditions", [])}
            cap = n.get("status", {}).get("capacity", {})
            nodes.append({"name": n.get("metadata", {}).get("name"),
                          "ready": conds.get("Ready"), "kubelet_version": n.get("status", {}).get("nodeInfo", {}).get("kubeletVersion"),
                          "container_runtime": n.get("status", {}).get("nodeInfo", {}).get("containerRuntimeVersion"),
                          "capacity": {k: cap.get(k) for k in ("cpu", "memory", "pods") if k in cap}})
        observed["nodes"] = nodes

    ns_doc, err_code = _read_json_kubectl(runner, base, ["get", "namespaces", "-o", "json"])
    if ns_doc is None:
        gaps.append({"code": err_code or "NAMESPACES_UNVERIFIED", "stage": "namespaces", "message": "命名空间未验证"})
    else:
        names = sorted([x.get("metadata", {}).get("name") for x in ns_doc.get("items", [])])
        observed["namespaces"] = names
        observed["namespace_target_exists"] = namespace in names
        if namespace not in names:
            gaps.append({"code": "NAMESPACE_MISSING", "stage": "namespaces", "message": f"目标命名空间不存在: {namespace}"})
    observed["snapshot_namespaces_match"] = sorted(snapshot.get("all_namespace_names", [])) == observed.get("namespaces", [])

    sc_doc, err_code = _read_json_kubectl(runner, base, ["get", "storageclasses", "-o", "json"])
    if sc_doc is None:
        gaps.append({"code": err_code or "STORAGE_CLASSES_UNVERIFIED", "stage": "storage", "message": "StorageClass 未验证"})
    else:
        observed["storage_classes"] = [{"name": x.get("metadata", {}).get("name"), "provisioner": x.get("provisioner")}
                                       for x in sc_doc.get("items", [])]
        if not observed["storage_classes"]:
            gaps.append({"code": "STORAGE_CLASS_EMPTY", "stage": "storage", "message": "未发现 StorageClass"})

    ic_doc, err_code = _read_json_kubectl(runner, base, ["get", "ingressclasses", "-o", "json"])
    if ic_doc is None:
        gaps.append({"code": err_code or "INGRESS_CLASSES_UNVERIFIED", "stage": "ingress", "message": "IngressClass 未验证"})
    else:
        observed["ingress_classes"] = [{"name": x.get("metadata", {}).get("name"), "controller": x.get("spec", {}).get("controller")}
                                       for x in ic_doc.get("items", [])]
        if not observed["ingress_classes"]:
            gaps.append({"code": "INGRESS_CLASS_EMPTY", "stage": "ingress", "message": "未发现 IngressClass"})

    # 入口控制器实际工作负载（只读 deployments）
    dep_doc, err_code = _read_json_kubectl(runner, base, ["get", "deployments,daemonsets,statefulsets", "-n", "ingress-nginx", "-o", "json"])
    if dep_doc is None:
        gaps.append({"code": err_code or "INGRESS_WORKLOAD_UNVERIFIED", "stage": "ingress", "message": "入口控制器工作负载未验证"})
    else:
        observed["ingress_workloads"] = [{"name": d.get("metadata", {}).get("name"),
                                           "kind": d.get("kind"),
                                           "images": [c.get("image") for c in d.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])],
                                           "ready_replicas": d.get("status", {}).get("readyReplicas", d.get("status", {}).get("numberReady", 0))}
                                          for d in dep_doc.get("items", [])]
    if observed.get("snapshot_namespaces_match") is False:
        gaps.append({"code": "SNAPSHOT_NAMESPACE_DRIFT", "stage": "snapshot",
                     "message": "交接快照与在线命名空间列表存在差异，已分别记录快照与在线值"})

    # 必要权限（只问 can-i，不读取 Secret 内容）
    perms = {}
    for verb in ("get", "list"):
        for resource in ("pods", "services", "configmaps", "deployments", "storageclasses", "ingressclasses"):
            rc, out, err = runner.run(base + ["auth", "can-i", f"{verb}", resource, "-n", namespace])
            perms[f"{verb}:{resource}"] = (out.strip().lower() == "yes") if rc == 0 else False
    rc, out, err = runner.run(base + ["auth", "can-i", "create", "deployments", "-n", namespace])
    perms["create:deployments"] = (out.strip().lower() == "yes") if rc == 0 else False
    observed["permissions"] = perms
    if not all(v for k, v in perms.items() if k.startswith("get:")):
        gaps.append({"code": "PERMISSION_GAP", "stage": "permissions", "message": "部分只读权限未确认，缺口已记录"})
    if perms.get("create:deployments"):
        gaps.append({"code": "DEDICATED_READONLY_IDENTITY_UNVERIFIED", "stage": "permissions",
                     "message": "交接配置具备写权限；本次仅执行只读请求，专用只读身份未验证"})

    observed["image_delivery"] = {"node_runtimes": sorted({n.get("container_runtime") for n in observed.get("nodes", []) if n.get("container_runtime")}),
                                  "build_verified": False, "registry_pull_verified": False,
                                  "note": "镜像构建与仓库拉取未在 K01 只读范围验证"}
    gaps.append({"code": "IMAGE_DELIVERY_UNVERIFIED", "stage": "image", "message": "本机镜像构建与仓库拉取路径未验证"})
    gaps.append({"code": "SNAPSHOT_CAPACITY_UNVERIFIED", "stage": "snapshot", "message": "交接快照未包含可调度容量原始值，在线容量已记录"})

    core_ok = (observed.get("api_reachable") is True and observed.get("target_match") is True
               and online_expiry is not None and bool(observed.get("nodes"))
               and "namespaces" in observed and "storage_classes" in observed and "ingress_classes" in observed
               and any(v for k, v in observed.get("permissions", {}).items() if k.startswith("get:")))
    blocking = {"UID_MISMATCH", "CREDENTIAL_EXPIRED", "API_UNREACHABLE", "FORBIDDEN", "AUTH_FAILED", "TOOL_MISSING",
                "CONFIG_MISSING", "SNAPSHOT_MISSING", "TARGET_MISSING", "NAMESPACE_MISSING"}
    decision = "PASS" if core_ok and not any(g["code"] in blocking for g in gaps) else "STOP"
    result = {"mode": "read-only", "snapshot": snapshot, "observed": observed, "gaps": gaps,
              "decision": decision, "confirmed": {"online": core_ok,
                                                  "cluster_uid_match": observed.get("target_match"),
                                                  "certificate_validity": online_expiry is not None,
                                                  "api_reachable": observed.get("api_reachable"),
                                                  "capabilities": {k: k in observed for k in ("nodes", "namespaces", "storage_classes", "ingress_classes")}},
              "unknown": [g["code"] for g in gaps]}
    assert_safe_output(result)
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="K01 本地集群只读预检")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--offline", action="store_true", help="仅用脱敏样本离线预检")
    group.add_argument("--read-only", action="store_true", help="授权只读在线预检")
    ap.add_argument("--snapshot", default=None, help="离线脱敏快照路径")
    ap.add_argument("--handoff", default=None, help="显式交接目录")
    ap.add_argument("--kubeconfig", default=None, help="显式配置文件路径")
    ap.add_argument("--expected-uid", default=None, help="显式预期集群 UID")
    ap.add_argument("--namespace", default="hh-test")
    ap.add_argument("--kubectl", default=None)
    ap.add_argument("--now", default=None)
    args = ap.parse_args(argv)
    if args.offline:
        out = offline_probe(Path(args.snapshot) if args.snapshot else None, args.now, args.expected_uid)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["decision"] == "PASS" else 1
    if not args.handoff or not args.kubeconfig or not args.expected_uid:
        print(json.dumps({"mode": "read-only", "decision": "STOP", "gaps": [
            {"code": "TARGET_MISSING", "stage": "preflight", "message": "在线只读必须显式传入 --handoff --kubeconfig --expected-uid"}],
            "snapshot": {}, "observed": {}}, ensure_ascii=False, indent=2))
        return 1
    out = read_only_probe(Path(args.handoff), Path(args.kubeconfig), args.expected_uid, args.namespace,
                          args.kubectl, args.now)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["decision"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())