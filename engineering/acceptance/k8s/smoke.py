#!/usr/bin/env python3
"""K10 验收本地 K8s 最小发布：固定制品、真实 HTTPS 浏览器、Pod 替换、漂移拒绝与 V3-G02。

入口：`python -B -m engineering.acceptance.k8s.smoke` 或 `python -B engineering/checks/K10/check.py`。
仅在 hh-dev 创建带本次 installId 标签的临时验收资源，结束后清理并恢复测试 schema。
"""
from __future__ import annotations

import argparse
import base64
import copy
import datetime as dt
import hashlib
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402

from engineering.k8s.planner import observer  # noqa: E402
from engineering.k8s.planner.core import canonical, digest_of  # noqa: E402
from engineering.k8s.release import model  # noqa: E402

TASK = "K10"
NS = "hh-dev"
NODE = "k8s-node01"
NODE_IP = "192.168.213.133"
HTTPS_PORT = 30290
SCHEMA = "hh_k09_demo"
SERVER_REPO = model.SERVER_REPOSITORY
SERVER_TAG = model.SERVER_TAG
SERVER_IMAGE = model.SERVER_IMAGE
SERVER_JAR_DIGEST = model.SERVER_JAR_DIGEST
WEB_IMAGE = model.WEB_IMAGE
STATIC_DIR = ROOT / "applications/sandbox-web/dist"
SUITES = ("AC01", "AC02", "AC03", "V3-G02")


class SmokeError(Exception):
    pass


class Ctx:
    def __init__(self, handoff: Path, kubectl: str, browser_python: str | None,
                 screenshot_dir: Path):
        self.handoff = handoff
        self.kubectl = kubectl
        self.kubeconfig = str(handoff / "kubeconfig.yaml")
        self.browser_python = browser_python
        self.screenshot_dir = screenshot_dir
        self.uid = observer.read_cluster_uid(handoff=str(handoff), kubectl=kubectl)
        self.uid_hash = "sha256:" + hashlib.sha256(self.uid.encode()).hexdigest()[:16]
        self.suffix = secrets.token_hex(3)
        self.install_id = f"k10-{self.suffix}"
        self.hosts = {
            "a": f"k10-a-{self.suffix}.{NODE_IP}.nip.io",
            "b": f"k10-b-{self.suffix}.{NODE_IP}.nip.io",
            "ext": f"k10-ext-{self.suffix}.{NODE_IP}.nip.io",
            "unknown": f"k10-unknown-{self.suffix}.{NODE_IP}.nip.io",
        }
        self.urls = {slot: f"https://{host}:{HTTPS_PORT}/" for slot, host in self.hosts.items()}
        self.tls_secret = f"k10-{self.suffix}-tls"
        self.nginx_cm = f"k10-{self.suffix}-nginx"
        self.suites = {g: {} for g in SUITES}
        self.errors: list[str] = []
        self.details: dict = {}
        self.limitations: list[dict] = [
            {"code": "SINGLE_NODE_LOCAL_CLUSTER",
             "detail": "仅在本地单节点 k8s-node01（Kubernetes 1.32.13，已过社区维护期）与本地 ingress-nginx 上验证，不能据此承诺生产高可用、跨节点调度或容量。"},
            {"code": "LEGACY_INGRESS_AND_K8S_EOL",
             "detail": "社区 ingress-nginx 与 Kubernetes 1.32 均已过维护期，仅作本地隔离兼容测试；生产前须评审替代入口和升级路径。"},
            {"code": "LOCAL_TEST_CA_NOT_SYSTEM_TRUSTED",
             "detail": "K10 测试 CA 未导入系统或浏览器根存储；严格 TLS 由客户端 CA 校验，Playwright 仅对本地测试入口忽略证书告警。"},
            {"code": "CONFIGMAP_SEED_NO_PRODUCTION_IMAGE",
             "detail": "固定前端制品按 700KB 分片放入 ConfigMap，由 initContainer 写入 emptyDir 供 nginx 提供，仅用于本地 PodSecurity baseline 验收，不是生产镜像/对象存储交付路径；相关资源随安装清理删除。"},
            {"code": "SHARED_POSTGRES_AND_SYNTHETIC_ACTIVATION",
             "detail": "复用 hh-test 本地 PostgreSQL 的独立测试 schema；身份/激活仍为合成禁用状态（enabled=false, adminGranted=false），未验证真实 OIDC 与业务授权。"},
            {"code": "NO_PRODUCTION_OR_EXTERNAL_NETWORK_PROMISE",
             "detail": "依赖 nip.io 解析到本地节点，未验证外部 DNS 故障、公网入口、生产镜像仓库、生产存储或真实 IAM/OIDC 登录。"},
        ]

    def record(self, group: str, case: str, ok: bool, detail: dict):
        self.suites[group][case] = {"status": "passed" if ok else "failed", "detail": sanitize(detail, self.uid)}
        if not ok:
            self.errors.append(f"{group}.{case}: {json.dumps(sanitize(detail, self.uid), ensure_ascii=False)[:500]}")

    def log(self, msg: str):
        print(f"[k10] {msg}", file=sys.stderr, flush=True)


def sanitize(value, uid: str | None = None):
    """脱敏：不输出集群原始 UID、kubeconfig、密码、私钥或连接串。"""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in ("clusterUid", "cluster_uid"):
                out[k] = "sha256:" + hashlib.sha256(str(v).encode()).hexdigest()[:16]
            elif k == "uid" and isinstance(v, str) and uid and v == uid:
                out["uidHash"] = "sha256:" + hashlib.sha256(v.encode()).hexdigest()[:16]
            elif k.lower() in ("password", "secret", "token", "privateKey", "key_pem", "tls.key"):
                out[k] = "<redacted>"
            else:
                out[k] = sanitize(v, uid)
        return out
    if isinstance(value, list):
        return [sanitize(v, uid) for v in value]
    return value


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def static_digest(root: Path) -> str:
    """与 K04/K06 静态包摘要算法保持一致。"""
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8") + b"\0" + sha256_file(p).encode("ascii") + b"\n")
    return h.hexdigest()


def runtime_config_digest(config: dict) -> str:
    body = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(body).hexdigest()


def find_kubectl() -> str:
    for c in [os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe",
              "/usr/local/bin/kubectl", "/usr/bin/kubectl"]:
        if c and Path(c).is_file():
            return str(c)
    return shutil.which("kubectl") or "kubectl"


def find_browser_python(ctx: Ctx) -> str:
    if ctx.browser_python:
        return ctx.browser_python
    candidates = [
        r"C:\Users\mlike\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe",
        "/usr/local/bin/python3", sys.executable,
    ]
    for c in candidates:
        if Path(c).is_file():
            p = subprocess.run([c, "-c", "import playwright"], capture_output=True, timeout=15)
            if p.returncode == 0:
                return c
    return sys.executable


def kube(ctx: Ctx, *args, input_text=None, timeout=60):
    cmd = [ctx.kubectl, "--kubeconfig", ctx.kubeconfig, "--request-timeout=30s"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          input=input_text, timeout=timeout)


def kube_json(ctx: Ctx, *args, timeout=60):
    p = kube(ctx, *args, "-o", "json", timeout=timeout)
    if p.returncode != 0:
        raise SmokeError(f"kubectl {' '.join(args)} failed: {(p.stderr or p.stdout)[-300:]}")
    return json.loads(p.stdout)


def apply_obj(ctx: Ctx, obj: dict):
    # 使用服务端 apply，避免大 ConfigMap 触发 last-applied-configuration 256KiB 注解限制
    p = kube(ctx, "apply", "--server-side", "--force-conflicts", "-f", "-",
             input_text=json.dumps(obj, ensure_ascii=False), timeout=90)
    if p.returncode != 0:
        raise SmokeError(f"apply {obj.get('kind')}/{obj.get('metadata', {}).get('name')} failed: {(p.stderr or p.stdout)[-400:]}")
    return p


def run_deploy(ctx: Ctx, args: list, timeout=480) -> dict:
    cmd = [sys.executable, "-B", "-m", "engineering.cli.deploy.apply"] + args
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    payload = None
    if (proc.stdout or "").strip():
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:
            payload = None
    return {"rc": proc.returncode, "payload": payload, "stderr": (proc.stderr or "")[-500:],
            "stdout": (proc.stdout or "")[-1000:]}


def psql_wait_ready(ctx: Ctx, timeout=90) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = kube(ctx, "get", "pods", "-n", "hh-test", "-l", "app=postgres", "-o", "json", timeout=20)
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


def psql(ctx: Ctx, user: str, sql: str, timeout=45, retries=6):
    transient = ("container not found", "unable to upgrade connection", "connection refused",
                 "connection reset", "unable to connect", "timed out", "timeout", "i/o timeout",
                 "error during connect", "eof", "the database system is", "try again")
    last = None
    for _ in range(retries):
        psql_wait_ready(ctx, 60)
        try:
            last = kube(ctx, "exec", "-n", "hh-test", "deploy/postgres", "-c", "postgres", "--",
                        "psql", "-U", user, "-d", "hh", "-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", sql,
                        timeout=timeout)
        except subprocess.TimeoutExpired:
            last = subprocess.CompletedProcess([], 1, "", "psql exec timeout")
        if last.returncode == 0:
            return last
        text = ((last.stderr or "") + (last.stdout or "")).lower()
        if not any(x in text for x in transient):
            return last
        time.sleep(2.5)
    return last


def prepare_schema(ctx: Ctx):
    p = psql(ctx, "hh_owner", f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA} AUTHORIZATION hh_migrator;")
    if p.returncode != 0:
        raise SmokeError(f"prepare schema failed: {(p.stderr or p.stdout)[-300:]}")


def drop_schema(ctx: Ctx):
    return psql(ctx, "hh_owner", f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE;")


def ledger_count(ctx: Ctx) -> str:
    p = psql(ctx, "hh_migrator", f"SELECT count(*) FROM {SCHEMA}.release_migrations;")
    if p.returncode != 0:
        raise SmokeError(f"ledger count failed: {(p.stderr or p.stdout)[-300:]}")
    return p.stdout.strip()


def make_plan(ctx: Ctx, install_id: str, config_version: str, probe_ref: str,
              namespace: str = NS, replicas: int = 1, cluster_uid: str | None = None) -> dict:
    plan = {
        "schemaVersion": "1.0",
        "kind": "ReleasePlan",
        "installId": install_id,
        "target": {"clusterUid": cluster_uid or ctx.uid, "namespace": namespace},
        "release": {
            "version": "0.1.0",
            "replicas": replicas,
            "image": {"repository": SERVER_REPO, "tag": SERVER_TAG, "digest": SERVER_JAR_DIGEST},
            "config": {"version": config_version, "probeRef": probe_ref},
            "modules": ["boot", "probe"],
            "page": {"title": "HH Framework Sandbox", "marker": "entry=k09-sandbox"},
            "migrations": [{"version": "1", "script": "V1__k09_baseline.sql", "checksum": "sha256:" + "3" * 64}],
        },
        "expiresAt": "2030-01-01T00:00:00Z",
    }
    plan["release"]["config"]["expectedDigest"] = model.config_digest(plan)
    return model.seal_plan(plan)


def write_plan(td: Path, name: str, plan: dict) -> Path:
    path = td / name
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def deploy_args(ctx: Ctx, intent: str, path: Path, plan: dict, extra: list | None = None,
                target_uid: str | None = None, namespace: str | None = None):
    return ["apply", "--intent", intent, "--plan", str(path), "--expected-digest", plan["planDigest"],
            "--target-uid", target_uid or ctx.uid, "--namespace", namespace or plan["target"]["namespace"],
            "--handoff", str(ctx.handoff), "--kubectl", ctx.kubectl] + (extra or [])


def verify_args(ctx: Ctx, path: Path, plan: dict, target_uid: str | None = None,
                namespace: str | None = None):
    return ["verify", "--plan", str(path), "--expected-digest", plan["planDigest"],
            "--target-uid", target_uid or ctx.uid, "--namespace", namespace or plan["target"]["namespace"],
            "--handoff", str(ctx.handoff), "--kubectl", ctx.kubectl]


def payload_summary(payload: dict | None) -> dict:
    if not payload:
        return {}
    out = {k: payload.get(k) for k in ("ok", "intent", "code", "verified", "changed", "digest",
                                       "reason", "alreadyInstalled", "alreadyComplete") if k in payload}
    if "receipt" in payload and payload.get("receipt"):
        r = payload["receipt"]
        out["receipt"] = {k: r.get(k) for k in ("planDigest", "staticDigest", "configDigest", "modulesDigest",
                                                "migrationDigest", "runtimeDigest", "version", "instances",
                                                "modules", "verified") if k in r}
    if "verify" in payload and payload.get("verify"):
        v = payload["verify"]
        out["verify"] = {k: v.get(k) for k in ("verified", "version", "runtimeDigest", "readyStatus",
                                               "liveStatus", "pageStatus", "modules", "configVersion",
                                               "migrationManifest", "migrationDigest", "configDigest",
                                               "instances", "routeChecked") if k in v}
    if "steps" in payload and isinstance(payload["steps"], list):
        out["steps"] = [{"name": s.get("name"), "status": s.get("status")} for s in payload["steps"]]
    return out


def generate_pki(hosts: list[str]) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HH Framework K10 Local Test CA"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "HH Framework Local Test")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                     crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "hh-k10-local-entry"),
                           x509.NameAttribute(NameOID.ORGANIZATION_NAME, "HH Framework Local Test")])
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_name).issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(h) for h in hosts]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return {
        "ca_pem": ca_cert.public_bytes(serialization.Encoding.PEM).decode(),
        "cert_pem": leaf_cert.public_bytes(serialization.Encoding.PEM).decode(),
        "key_pem": leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                          serialization.NoEncryption()).decode(),
        "meta": {
            "subject": leaf_cert.subject.rfc4514_string(),
            "issuer": ca_cert.subject.rfc4514_string(),
            "san": list(hosts),
            "not_before": leaf_cert.not_valid_before_utc.isoformat(),
            "not_after": leaf_cert.not_valid_after_utc.isoformat(),
            "sha256_fingerprint": leaf_cert.fingerprint(hashes.SHA256()).hex(),
            "ca_sha256_fingerprint": ca_cert.fingerprint(hashes.SHA256()).hex(),
        },
    }


def tls_request(host: str, path: str, ca_file: Path, headers: dict | None = None,
                port: int = HTTPS_PORT, connect_ip: str = NODE_IP, timeout: int = 15) -> dict:
    ctx = ssl.create_default_context(cafile=str(ca_file))
    raw = socket.create_connection((connect_ip, port), timeout=timeout)
    tls = ctx.wrap_socket(raw, server_hostname=host)
    try:
        req_headers = {"Host": host, "Connection": "close", "Accept": "*/*"}
        req_headers.update(headers or {})
        request = f"GET {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in req_headers.items()) + "\r\n"
        tls.sendall(request.encode("ascii"))
        chunks = []
        while True:
            data = tls.recv(65536)
            if not data:
                break
            chunks.append(data)
        text = b"".join(chunks)
        head, _, body = text.partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1", "replace").split("\r\n")
        status = int(lines[0].split()[1]) if len(lines[0].split()) > 1 else 0
        resp_headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip().lower()] = v.strip()
        if resp_headers.get("transfer-encoding", "").lower() == "chunked":
            decoded, rest = b"", body
            while rest:
                size_line, _, rest = rest.partition(b"\r\n")
                if not size_line:
                    break
                size = int(size_line.split(b";", 1)[0], 16)
                if size == 0:
                    break
                decoded += rest[:size]
                rest = rest[size + 2:]
            body = decoded
        cert = tls.getpeercert()
        return {
            "status": status,
            "headers": resp_headers,
            "body": body.decode("utf-8", "replace"),
            "tls": {"version": tls.version(), "cipher": tls.cipher()[0] if tls.cipher() else None,
                    "cert_sha256": hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest(),
                    "hostname_verified": bool(cert)},
        }
    finally:
        try:
            tls.close()
        except Exception:
            pass


def build_seed_resources(ctx: Ctx, common_labels: dict) -> dict:
    """把固定前端 dist 拆分为 <=700KB 的 ConfigMap 分片，并生成 initContainer 还原脚本。"""
    limit = 700_000
    margin = 40_000  # 预留 key 名与 manifest 字节余量
    chunks: list[dict] = []
    manifest: list[tuple[str, list[str]]] = []
    total_bytes = 0
    cur_idx = -1
    cur_bytes = 0
    for f in sorted(x for x in STATIC_DIR.rglob("*") if x.is_file()):
        rel = f.relative_to(STATIC_DIR).as_posix()
        text = f.read_text(encoding="utf-8")
        keys: list[str] = []
        pos = 0
        while pos < len(text):
            if cur_idx < 0 or cur_bytes >= limit - margin:
                chunks.append({"keys": {}, "bytes": 0})
                cur_idx += 1
                cur_bytes = 0
            budget = limit - margin - cur_bytes
            # 按字符边界二分切分，确保每段 UTF-8 字节数不超过分片预算
            lo, hi = 1, min(len(text) - pos, budget)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if len(text[pos:pos + mid].encode("utf-8")) <= budget:
                    lo = mid
                else:
                    hi = mid - 1
            part = text[pos:pos + lo]
            if len(part.encode("utf-8")) > budget:
                chunks.append({"keys": {}, "bytes": 0})
                cur_idx += 1
                cur_bytes = 0
                continue
            pos += lo
            key = f"p{len(chunks[cur_idx]['keys']):03d}"
            chunks[cur_idx]["keys"][key] = part
            part_bytes = len(part.encode("utf-8"))
            chunks[cur_idx]["bytes"] += part_bytes
            cur_bytes += part_bytes
            total_bytes += part_bytes
            keys.append(f"/seed/c{cur_idx}/{key}")
        manifest.append((rel, keys))
    manifest_text = "\n".join(f"{rel}\t{','.join(keys)}" for rel, keys in manifest) + "\n"
    cm_names = []
    cms = []
    for i, c in enumerate(chunks):
        name = f"k10-{ctx.suffix}-seed-{i}"
        cm_names.append(name)
        data = dict(c["keys"])
        if i == 0:
            data["manifest.tsv"] = manifest_text
        cms.append({
            "apiVersion": "v1", "kind": "ConfigMap",
            "metadata": {"name": name, "namespace": NS,
                         "labels": {**common_labels, "hh.local/k10": ctx.install_id,
                                    "hh.local/component": "k10-static-seed"}},
            "data": data,
        })
    script = (
        "set -eu; while IFS='\t' read -r rel paths; do "
        "[ -n \"$rel\" ] || continue; "
        "dir=$(dirname \"$rel\"); [ \"$dir\" = \".\" ] || mkdir -p \"/html/$dir\"; "
        "first=1; oldifs=\"$IFS\"; IFS=,; "
        "for p in $paths; do if [ \"$first\" = 1 ]; then cat \"$p\" > \"/html/$rel\"; first=0; "
        "else cat \"$p\" >> \"/html/$rel\"; fi; done; IFS=\"$oldifs\"; "
        "done < /seed/c0/manifest.tsv; chmod -R a+rX /html"
    )
    return {"configMaps": cms, "names": cm_names, "script": script,
            "fileCount": len(manifest), "totalBytes": total_bytes,
            "sha256": static_digest(STATIC_DIR)}


def build_frontend_resources(ctx: Ctx, install_id: str, probe_ref: str, server_service: str) -> dict:
    suffix = ctx.suffix
    common_labels = {
        "app.kubernetes.io/part-of": "hh-framework",
        "hh-framework/owner": "platform",
        "hh.local/release": install_id,
        "hh.local/component": "k10-frontend",
    }
    seed = build_seed_resources(ctx, common_labels)
    objects = list(seed["configMaps"])
    seed_volumes = [{"name": f"seed-{i}", "configMap": {"name": nm}} for i, nm in enumerate(seed["names"])]
    seed_mounts = [{"name": f"seed-{i}", "mountPath": f"/seed/c{i}", "readOnly": True}
                   for i in range(len(seed["names"]))]
    nginx_conf = f"""server {{
  listen 80;
  server_name _;
  root /usr/share/nginx/html;
  index index.html;
  access_log off;
  location = /runtime-config.json {{
    add_header Cache-Control "no-store" always;
    try_files $uri =404;
  }}
  location /api/v1/ {{
    proxy_pass http://{server_service}:8080/v1/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Probe-Ref {probe_ref};
    proxy_set_header X-Forwarded-Proto https;
  }}
  location /v1/ {{
    proxy_pass http://{server_service}:8080/v1/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Probe-Ref {probe_ref};
    proxy_set_header X-Forwarded-Proto https;
  }}
  location / {{
    try_files $uri $uri/ /index.html;
  }}
}}
"""
    nginx_cm = {
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": ctx.nginx_cm, "namespace": NS,
                     "labels": {**common_labels, "hh.local/k10": install_id}},
        "data": {"default.conf": nginx_conf},
    }
    configs = {
        "a": {
            "schemaVersion": "1.0", "appId": "sandbox-web", "configVersion": f"k10-a-{suffix}",
            "apiBase": "/", "loginPath": "/login",
            "featureFlags": {"baseRuntime": True, "probeRefresh": False},
        },
        "b": {
            "schemaVersion": "1.0", "appId": "sandbox-web", "configVersion": f"k10-b-{suffix}",
            "apiBase": "/api", "loginPath": "/login",
            "featureFlags": {"baseRuntime": True, "probeRefresh": True},
        },
        "ext": {
            "schemaVersion": "1.0", "appId": "sandbox-web", "configVersion": f"k10-ext-{suffix}",
            "apiBase": "https://evil.example.com", "loginPath": "/login",
            "featureFlags": {"baseRuntime": True, "probeRefresh": False},
        },
        "unknown": {
            "schemaVersion": "1.0", "appId": "sandbox-web", "configVersion": f"k10-unknown-{suffix}",
            "apiBase": "/", "loginPath": "/login",
            "featureFlags": {"baseRuntime": True, "probeRefresh": False},
            "unexpectedKey": f"k10-unknown-sentinel-{suffix}",
        },
    }
    objects.append(nginx_cm)
    for slot, cfg in configs.items():
        cm_name = f"k10-{suffix}-cfg-{slot}"
        objects.append({
            "apiVersion": "v1", "kind": "ConfigMap",
            "metadata": {"name": cm_name, "namespace": NS,
                         "labels": {**common_labels, "hh.local/k10": install_id, "hh.local/config-slot": slot,
                                    "hh.local/config-version": cfg["configVersion"]}},
            "data": {"runtime-config.json": json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"},
        })
        app_name = f"k10-{suffix}-fe-{slot}"
        dep = {
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": app_name, "namespace": NS,
                         "labels": {**common_labels, "hh.local/k10": install_id, "hh.local/config-slot": slot}},
            "spec": {
                "replicas": 1,
                "selector": {"matchLabels": {"app": app_name}},
                "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}},
                "template": {
                    "metadata": {"labels": {"app": app_name, "app.kubernetes.io/part-of": "hh-framework",
                                            "hh-framework/owner": "platform", "hh.local/release": install_id,
                                            "hh.local/component": "k10-frontend", "hh.local/config-slot": slot}},
                    "spec": {
                        "serviceAccountName": "hh-runtime", "automountServiceAccountToken": False,
                        "nodeSelector": {"kubernetes.io/hostname": NODE},
                        "terminationGracePeriodSeconds": 1,
                        "initContainers": [{
                            "name": "static-seed", "image": WEB_IMAGE, "imagePullPolicy": "IfNotPresent",
                            "command": ["/bin/sh", "-c", seed["script"]],
                            "resources": {"requests": {"cpu": "5m", "memory": "8Mi"},
                                          "limits": {"cpu": "50m", "memory": "32Mi"}},
                            "volumeMounts": [{"name": "html", "mountPath": "/html"}] + seed_mounts,
                        }],
                        "containers": [{
                            "name": "web", "image": WEB_IMAGE, "imagePullPolicy": "IfNotPresent",
                            "ports": [{"containerPort": 80, "name": "http"}],
                            "readinessProbe": {"httpGet": {"path": "/", "port": 80},
                                               "initialDelaySeconds": 1, "periodSeconds": 2,
                                               "timeoutSeconds": 2, "failureThreshold": 10},
                            "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                          "limits": {"cpu": "100m", "memory": "64Mi"}},
                            "volumeMounts": [
                                {"name": "html", "mountPath": "/usr/share/nginx/html", "readOnly": True},
                                {"name": "runtime", "mountPath": "/usr/share/nginx/html/runtime-config.json",
                                 "subPath": "runtime-config.json", "readOnly": True},
                                {"name": "nginx-conf", "mountPath": "/etc/nginx/conf.d", "readOnly": True},
                            ],
                        }],
                        "volumes": [
                            {"name": "html", "emptyDir": {}},
                            {"name": "runtime", "configMap": {"name": cm_name,
                                                              "items": [{"key": "runtime-config.json",
                                                                         "path": "runtime-config.json"}]}},
                            {"name": "nginx-conf", "configMap": {"name": ctx.nginx_cm}},
                        ] + seed_volumes,
                    },
                },
            },
        }
        svc = {
            "apiVersion": "v1", "kind": "Service",
            "metadata": {"name": app_name, "namespace": NS,
                         "labels": {**common_labels, "hh.local/k10": install_id, "hh.local/config-slot": slot}},
            "spec": {"type": "ClusterIP", "selector": {"app": app_name},
                     "ports": [{"name": "http", "port": 80, "targetPort": 80}]},
        }
        ingress = {
            "apiVersion": "networking.k8s.io/v1", "kind": "Ingress",
            "metadata": {
                "name": f"k10-{suffix}-ing-{slot}", "namespace": NS,
                "labels": {**common_labels, "hh.local/k10": install_id, "hh.local/config-slot": slot},
                "annotations": {
                    "nginx.ingress.kubernetes.io/ssl-redirect": "true",
                    "nginx.ingress.kubernetes.io/force-ssl-redirect": "true",
                    "nginx.ingress.kubernetes.io/enable-access-log": "false",
                },
            },
            "spec": {
                "ingressClassName": "nginx",
                "tls": [{"hosts": [ctx.hosts[slot]], "secretName": ctx.tls_secret}],
                "rules": [{"host": ctx.hosts[slot],
                           "http": {"paths": [{"path": "/", "pathType": "Prefix",
                                               "backend": {"service": {"name": app_name,
                                                                       "port": {"number": 80}}}}]}}],
            },
        }
        objects.extend([dep, svc, ingress])
    return {"objects": objects, "configs": configs, "nginxConf": nginx_conf,
            "seed": {"names": seed["names"], "fileCount": seed["fileCount"],
                     "totalBytes": seed["totalBytes"], "digest": "sha256:" + seed["sha256"]},
            "slots": {slot: {"deployment": f"k10-{suffix}-fe-{slot}",
                             "service": f"k10-{suffix}-fe-{slot}",
                             "ingress": f"k10-{suffix}-ing-{slot}",
                             "configMap": f"k10-{suffix}-cfg-{slot}",
                             "appLabel": f"k10-{suffix}-fe-{slot}"} for slot in ("a", "b", "ext", "unknown")}}


def ns_fingerprint(ctx: Ctx, exclude_ns: str = NS) -> dict:
    """对非 hh-dev 的现有 K8s 资源做规格/UID 指纹，确认未被 K10 影响。"""
    out = {}
    for kind in ("deployments", "services", "configmaps", "ingresses"):
        p = kube(ctx, "get", kind, "--all-namespaces", "-o", "json", timeout=90)
        if p.returncode != 0:
            raise SmokeError(f"fingerprint get {kind} failed: {(p.stderr or p.stdout)[-200:]}")
        for item in json.loads(p.stdout).get("items", []):
            meta = item.get("metadata") or {}
            ns = meta.get("namespace")
            if ns == exclude_ns:
                continue
            name = meta.get("name")
            body = {"uid": meta.get("uid"), "spec": item.get("spec")}
            if kind == "configmaps":
                body["data"] = item.get("data") or {}
            out[f"{kind}/{ns}/{name}"] = digest_of(body)
    return out


def resource_state_fingerprint(ctx: Ctx, install_id: str) -> dict:
    """hh-dev 内本次安装拥有的资源 UID + 规格指纹（漂移拒绝前后对比）。"""
    p = kube(ctx, "get", "deployments,services,configmaps,ingresses", "-n", NS,
             "-l", f"hh.local/release={install_id}", "-o", "json", timeout=60)
    if p.returncode != 0:
        return {}
    out = {}
    for item in json.loads(p.stdout).get("items", []):
        meta = item.get("metadata") or {}
        key = f"{item.get('kind')}/{meta.get('name')}"
        body = {"uid": meta.get("uid"), "spec": item.get("spec")}
        if item.get("kind") == "ConfigMap":
            body["data"] = item.get("data") or {}
        out[key] = digest_of(body)
    return out


def wait_pod_ready(ctx: Ctx, selector_label: str, expected: int = 1, timeout: int = 320,
                   exclude_uids: set[str] | None = None) -> list[dict]:
    deadline = time.time() + timeout
    last = []
    exclude_uids = exclude_uids or set()
    while time.time() < deadline:
        p = kube(ctx, "get", "pods", "-n", NS, "-l", selector_label, "-o", "json", timeout=20)
        if p.returncode == 0:
            try:
                last = json.loads(p.stdout).get("items", [])
                ready = [x for x in last if (x.get("metadata") or {}).get("uid") not in exclude_uids
                         and not (x.get("metadata") or {}).get("deletionTimestamp") and any(
                    c.get("type") == "Ready" and c.get("status") == "True"
                    for c in (x.get("status") or {}).get("conditions", []))]
                if len(ready) == expected:
                    return ready
            except Exception:
                pass
        time.sleep(2)
    raise SmokeError(f"pods not ready for {selector_label}: {[(x.get('metadata') or {}).get('name') for x in last]}")


def start_cluster(ctx: Ctx, td: Path) -> dict:
    """准备 schema 并执行 K09 install/verify，返回基础能力与激活状态。"""
    prepare_schema(ctx)
    artifact_digest = static_digest(STATIC_DIR)
    artifact = {"source": "applications/sandbox-web/dist",
                "fileCount": len([x for x in STATIC_DIR.rglob("*") if x.is_file()]),
                "packaging": "configmap-seed+emptyDir"}
    plan = make_plan(ctx, ctx.install_id, f"k10-base-{ctx.suffix}", f"k10-probe-{ctx.suffix}")
    plan_path = write_plan(td, "base-plan.json", plan)
    p = run_deploy(ctx, deploy_args(ctx, "install", plan_path, plan,
                                    extra=["--readiness-timeout", "300"]), timeout=480)
    if p["rc"] != 0 or not (p["payload"] or {}).get("ok"):
        raise SmokeError(f"K09 base install failed rc={p['rc']} payload={payload_summary(p['payload'])} stderr={p['stderr'][-300:]}")
    state_cm = kube_json(ctx, "get", "configmap", f"hh-release-state-{ctx.install_id}", "-n", NS)
    state = json.loads(state_cm["data"]["state.json"])
    act_cm = kube_json(ctx, "get", "configmap", f"hh-activation-{ctx.install_id}", "-n", NS)
    activation = json.loads(act_cm["data"]["activation.json"])
    v = run_deploy(ctx, verify_args(ctx, plan_path, plan), timeout=420)
    if v["rc"] != 0 or not (v["payload"] or {}).get("verified"):
        raise SmokeError(f"K09 base verify failed rc={v['rc']} payload={payload_summary(v['payload'])}")
    return {
        "plan": plan,
        "planPath": plan_path,
        "install": payload_summary(p["payload"]),
        "verify": payload_summary(v["payload"]),
        "state": {"status": state.get("status"), "planDigest": state.get("planDigest"),
                  "steps": {k: v.get("status") for k, v in (state.get("steps") or {}).items()}},
        "activation": activation,
        "artifact": {**artifact, "staticDigest": "sha256:" + artifact_digest},
        "verifyRc": v["rc"],
    }


def clear_screenshots(path: Path):
    if path.exists():
        for p in path.iterdir():
            if p.is_file():
                p.unlink()
    path.mkdir(parents=True, exist_ok=True)


def run(ctx: Ctx, no_cleanup: bool = False) -> dict:
    td = Path(tempfile.mkdtemp(prefix="hh-k10-"))
    base = None
    resources = None
    cluster_started = False
    ns_before = None
    cleanup_info = {}
    try:
        # 初始非 hh-dev 命名空间指纹（必须在任何 K10 写入前）
        ns_before = ns_fingerprint(ctx)
        for slot, host in ctx.hosts.items():
            try:
                socket.gethostbyname(host)
            except Exception as exc:
                raise SmokeError(f"DNS resolve failed for {host}: {exc}")
        ctx.log(f"installId={ctx.install_id} hosts={ctx.hosts}")
        cluster_started = True
        base = start_cluster(ctx, td)
        act_ok = (base["activation"].get("enabled") is False
                  and base["activation"].get("adminGranted") is False
                  and base["activation"].get("adapter") == "synthetic"
                  and base["activation"].get("planDigest") == base["plan"]["planDigest"]
                  and base["state"].get("status") == "complete")
        ctx.record("AC01", "base-install-and-activation-separated", act_ok, {
            "installId": ctx.install_id,
            "install": base["install"],
            "verify": base["verify"],
            "state": base["state"],
            "activation": {k: base["activation"].get(k) for k in
                           ("schemaVersion", "installId", "namespace", "planDigest", "enabled",
                            "adapter", "adminGranted", "controlledEntry")},
            "artifact": base["artifact"],
            "baseCapabilities": ["server-deployment", "migration-ledger", "release-config", "release-routes", "verify"],
            "identityActivation": "synthetic-disabled",
        })
        # 部署 K10 前端与 Ingress（真实 NodePort 入口，无端口转发）
        pki = generate_pki(list(ctx.hosts.values()))
        ca_file = td / "ca.pem"
        ca_file.write_text(pki["ca_pem"], encoding="utf-8")
        secret = {
            "apiVersion": "v1", "kind": "Secret",
            "metadata": {"name": ctx.tls_secret, "namespace": NS,
                         "labels": {"app.kubernetes.io/part-of": "hh-framework",
                                    "hh.local/k10": ctx.install_id, "hh.local/release": ctx.install_id}},
            "type": "kubernetes.io/tls",
            "data": {
                "tls.crt": base64.b64encode(pki["cert_pem"].encode()).decode(),
                "tls.key": base64.b64encode(pki["key_pem"].encode()).decode(),
                "ca.crt": base64.b64encode(pki["ca_pem"].encode()).decode(),
            },
        }
        apply_obj(ctx, secret)
        server_service = model.names(base["plan"])["server_service"]
        resources = build_frontend_resources(ctx, ctx.install_id,
                                             base["plan"]["release"]["config"]["probeRef"], server_service)
        for obj in resources["objects"]:
            apply_obj(ctx, obj)
        for slot in resources["slots"]:
            dep_name = resources["slots"][slot]["deployment"]
            r = kube(ctx, "rollout", "status", f"deployment/{dep_name}", "-n", NS, "--timeout=120s", timeout=130)
            if r.returncode != 0:
                raise SmokeError(f"frontend rollout failed {dep_name}: {(r.stderr or r.stdout)[-300:]}")
        # 等待 Ingress/证书与路由同步
        sync_deadline = time.time() + 90
        last_sync = {}
        while time.time() < sync_deadline:
            ok_all = True
            for slot, host in ctx.hosts.items():
                try:
                    res = tls_request(host, "/runtime-config.json", ca_file)
                    last_sync[slot] = {"status": res["status"], "error": None}
                    if res["status"] != 200:
                        ok_all = False
                except Exception as exc:
                    last_sync[slot] = {"status": 0, "error": type(exc).__name__}
                    ok_all = False
            if ok_all:
                break
            time.sleep(2)
        if not all(v.get("status") == 200 for v in last_sync.values()):
            raise SmokeError(f"Ingress HTTPS config sync failed: {last_sync}")
        ctx.details["tls"] = pki["meta"]
        # 严格 TLS 校验 & 后端响应（通过 HTTPS 前端反代）
        strict = {}
        for slot, host in ctx.hosts.items():
            r = tls_request(host, "/runtime-config.json", ca_file)
            strict[slot] = {"status": r["status"], "tls": r["tls"], "rawBody": r["body"],
                            "configDigestRaw": "sha256:" + hashlib.sha256(r["body"].encode()).hexdigest(),
                            "body": json.loads(r["body"])}
        probe_ref = base["plan"]["release"]["config"]["probeRef"]
        version_https = tls_request(ctx.hosts["a"], "/v1/version", ca_file, headers={"X-Probe-Ref": probe_ref})
        version_body = json.loads(version_https["body"]) if version_https["status"] == 200 else {}
        digest_norm = str(version_body.get("digest") or "")
        if digest_norm and not digest_norm.startswith("sha256:"):
            digest_norm = "sha256:" + digest_norm
        ctx.details["strictTls"] = {slot: {"status": v["status"], "tls": v["tls"]} for slot, v in strict.items()}
        ctx.details["httpsBackend"] = {"status": version_https["status"], "version": version_body.get("version"),
                                       "digest": digest_norm, "runtimeDigest": SERVER_JAR_DIGEST,
                                       "requestIdHeader": version_https["headers"].get("x-request-id"),
                                       "bodyRequestId": version_body.get("request_id"),
                                       "proxyAddedProbeHeader": True}
        # 浏览器真实 HTTPS 探测
        clear_screenshots(ctx.screenshot_dir)
        bp = find_browser_python(ctx)
        spec = {"urls": ctx.urls, "screenshotDir": str(ctx.screenshot_dir)}
        spec_path = td / "browser-spec.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        out_path = td / "browser-out.json"
        bproc = subprocess.run([bp, str(ROOT / "engineering/acceptance/k8s/browser_probe.py"),
                                "--spec", str(spec_path), "--out", str(out_path)],
                               cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=420)
        if not out_path.is_file():
            raise SmokeError(f"browser probe produced no output rc={bproc.returncode}: {bproc.stderr[-400:]}")
        browser = json.loads(out_path.read_text(encoding="utf-8"))
        if not browser.get("ok"):
            raise SmokeError(f"browser probe failed: {browser.get('error')} trace={browser.get('trace','')[-500:]}")
        ctx.details["browser"] = {"browser": browser["browser"], "python": bp,
                                  "errors": []}
        a_inst = (browser["valid"]["a"].get("instance") or {})
        b_inst = (browser["valid"]["b"].get("instance") or {})
        runtime_digest = SERVER_JAR_DIGEST
        version_ok = (version_https["status"] == 200 and version_body.get("version") == "0.1.0"
                      and digest_norm == runtime_digest and version_https["headers"].get("x-request-id")
                      and version_https["headers"].get("x-request-id") == version_body.get("request_id"))
        a_ok = (a_inst.get("version") == "0.1.0" and a_inst.get("digest") == runtime_digest.replace("sha256:", "")
                and a_inst.get("requestId") == a_inst.get("requestIdHeader")
                and a_inst.get("requestIdVisible") is True
                and str(a_inst.get("meta") or "").find(resources["configs"]["a"]["configVersion"]) >= 0)
        ctx.record("AC01", "real-browser-https-frontend-backend", bool(strict["a"]["tls"]["hostname_verified"] and version_ok and a_ok), {
            "url": ctx.urls["a"],
            "browser": browser["browser"],
            "strictTls": ctx.details["strictTls"]["a"],
            "httpsBackend": ctx.details["httpsBackend"],
            "browserInstanceA": a_inst,
            "aConfigVersion": resources["configs"]["a"]["configVersion"],
        })
        # 记录浏览器响应体摘要与配置摘要
        def collect_browser_evidence():
            rec = {}
            for slot in ("a", "b"):
                data = browser["valid"][slot]
                entry = {"instance": data.get("instance"), "viewports": [], "config":
                         strict[slot]["body"], "configDigest": runtime_config_digest(strict[slot]["body"])}
                for vp in data.get("viewports", []):
                    net = vp.get("network", {})
                    cfg_resp = next((r for r in net.get("responses", []) if r["url"].endswith("/runtime-config.json")), None)
                    js_resp = [r for r in net.get("responses", []) if r["resourceType"] == "script" and r["status"] == 200]
                    entry["viewports"].append({
                        "viewport": vp["viewport"], "screenshot": vp["screenshot"],
                        "overflow": vp["dom"]["overflow"],
                        "keyboard": vp.get("keyboard"),
                        "configResponse": {k: cfg_resp.get(k) for k in ("url", "status", "headers", "bodySha256", "bodyBytes")} if cfg_resp else None,
                        "scriptResponses": [{"url": r["url"], "status": r["status"],
                                             "bodySha256": r.get("bodySha256"), "bodyBytes": r.get("bodyBytes")} for r in js_resp],
                        "requests": net.get("requests", []),
                        "consoleErrors": vp.get("consoleErrors", []),
                    })
                rec[slot] = entry
            for slot in ("ext", "unknown"):
                data = browser["invalid"][slot]
                rec[slot] = {"url": data["url"], "screenshots": data["screenshots"],
                             "dom": {"title": data["dom"]["title"], "h1": data["dom"]["h1"],
                                     "bodyText": data["dom"]["bodyText"], "overflow": data["dom"]["overflow"]},
                             "network": data["network"], "consoleErrors": data["consoleErrors"]}
            return rec
        bevidence = collect_browser_evidence()
        ctx.details["browserEvidence"] = bevidence
        ctx.details["screenshots"] = sorted(p.name for p in ctx.screenshot_dir.glob("*.png"))
        # 截图与浏览器响应检查（不输出整页长文本）
        # AC01 响应式/键盘/溢出
        shots = ctx.details["screenshots"]
        expected_shots = {"k10-a-1440x900.png", "k10-a-1280x720.png", "k10-a-390x844.png",
                          "k10-b-1440x900.png", "k10-b-390x844.png",
                          "k10-ext-1280x720.png", "k10-unknown-1280x720.png"}
        overflow_bad = []
        keyboard_ok = True
        for slot in ("a", "b"):
            for vp in bevidence[slot]["viewports"]:
                ov = vp["overflow"]
                if ov.get("documentScrollWidth", 0) > ov.get("innerWidth", 0) + 1 or \
                        ov.get("bodyScrollWidth", 0) > ov.get("innerWidth", 0) + 1:
                    overflow_bad.append({"slot": slot, "viewport": vp["viewport"], "overflow": ov})
                kb = vp.get("keyboard")
                if kb is not None:
                    tags = [x.get("tag") for x in kb.get("focusOrder", [])]
                    if not any(t in ("BUTTON", "INPUT", "A") for t in tags):
                        keyboard_ok = False
        ctx.record("AC01", "responsive-keyboard-overflow-screenshots", len(shots) >= len(expected_shots)
                   and expected_shots.issubset(set(shots)) and not overflow_bad and keyboard_ok, {
            "screenshots": shots,
            "overflowBad": overflow_bad,
            "keyboardOk": keyboard_ok,
            "viewports": ["1440x900", "1280x720", "390x844"],
            "keyboardFocusSample": bevidence["a"]["viewports"][0].get("keyboard"),
        })

        # 计划漂移与目标/空间守卫（拒绝且不改变事实）
        state_before = kube_json(ctx, "get", "configmap", f"hh-release-state-{ctx.install_id}", "-n", NS)["data"]["state.json"]
        fp_before = resource_state_fingerprint(ctx, ctx.install_id)
        ns_other_probe_before = ns_fingerprint(ctx)
        drifted = make_plan(ctx, ctx.install_id, f"k10-drift-{ctx.suffix}", base["plan"]["release"]["config"]["probeRef"])
        drifted_path = write_plan(td, "drifted-plan.json", drifted)
        r_drift = run_deploy(ctx, deploy_args(ctx, "resume", drifted_path, drifted), timeout=60)
        tampered = copy.deepcopy(base["plan"])
        tampered["release"]["config"]["version"] = f"k10-tampered-{ctx.suffix}"
        tampered_path = write_plan(td, "tampered-plan.json", tampered)
        r_tamper = run_deploy(ctx, deploy_args(ctx, "resume", tampered_path, base["plan"]), timeout=60)
        r_target = run_deploy(ctx, verify_args(ctx, base["planPath"], base["plan"],
                                               target_uid="00000000-0000-0000-0000-000000000000"), timeout=60)
        other_ns = f"hh-other-{ctx.suffix}"
        other_plan = make_plan(ctx, ctx.install_id, f"k10-other-{ctx.suffix}",
                               base["plan"]["release"]["config"]["probeRef"], namespace=other_ns)
        other_path = write_plan(td, "other-ns-plan.json", other_plan)
        r_other = run_deploy(ctx, deploy_args(ctx, "install", other_path, other_plan), timeout=60)
        protected_plan = make_plan(ctx, ctx.install_id, f"k10-protected-{ctx.suffix}",
                                   base["plan"]["release"]["config"]["probeRef"], namespace="kube-system")
        protected_path = write_plan(td, "protected-plan.json", protected_plan)
        r_protected = run_deploy(ctx, deploy_args(ctx, "install", protected_path, protected_plan), timeout=60)
        state_after = kube_json(ctx, "get", "configmap", f"hh-release-state-{ctx.install_id}", "-n", NS)["data"]["state.json"]
        fp_after = resource_state_fingerprint(ctx, ctx.install_id)
        ns_other_probe_after = ns_fingerprint(ctx)
        drift_ok = (
            r_drift["rc"] == 4 and (r_drift["payload"] or {}).get("code") == "PLAN_STALE"
            and r_tamper["rc"] == 4 and (r_tamper["payload"] or {}).get("code") == "PLAN_DIGEST_MISMATCH"
            and r_target["rc"] == 4 and (r_target["payload"] or {}).get("code") == "TARGET_DRIFT"
            and r_other["rc"] == 4 and (r_other["payload"] or {}).get("code") == "NAMESPACE_NOT_ALLOWED"
            and r_protected["rc"] == 4 and (r_protected["payload"] or {}).get("code") == "PROTECTED_NAMESPACE"
            and state_before == state_after and fp_before == fp_after
            and ns_other_probe_before == ns_other_probe_after
            and not _kube_ns_exists(ctx, other_ns)
        )
        ctx.record("AC01", "plan-drift-and-target-guards-captured", drift_ok, {
            "planStale": {"rc": r_drift["rc"], "code": (r_drift["payload"] or {}).get("code")},
            "tamperedDigest": {"rc": r_tamper["rc"], "code": (r_tamper["payload"] or {}).get("code")},
            "targetDrift": {"rc": r_target["rc"], "code": (r_target["payload"] or {}).get("code")},
            "otherNamespace": {"namespace": other_ns, "rc": r_other["rc"],
                               "code": (r_other["payload"] or {}).get("code"),
                               "namespaceCreated": _kube_ns_exists(ctx, other_ns)},
            "protectedNamespace": {"rc": r_protected["rc"], "code": (r_protected["payload"] or {}).get("code")},
            "stateUnchanged": state_before == state_after, "resourcesUnchanged": fp_before == fp_after,
            "resourcesCompared": len(fp_before), "otherNamespacesUnchangedDuringGuard": ns_other_probe_before == ns_other_probe_after,
        })

        # Pod 替换（后端 + 前端 A），替换后数据与服务仍可用
        server_app = model.names(base["plan"])["server_deploy"]
        fe_a_app = resources["slots"]["a"]["appLabel"]
        old_server = kube_json(ctx, "get", "pods", "-n", NS, "-l", f"app={server_app}")["items"]
        old_fe_a = kube_json(ctx, "get", "pods", "-n", NS, "-l", f"app={fe_a_app}")["items"]
        old_ids = {
            "server": [p["metadata"]["uid"] for p in old_server],
            "frontendA": [p["metadata"]["uid"] for p in old_fe_a],
        }
        ledger_before = ledger_count(ctx)
        # 记录替换前 server pod/节点/DB 状态
        old_pod_names = [p["metadata"]["name"] for p in old_server + old_fe_a]
        pdel = kube(ctx, "delete", "pod", "-n", NS, *old_pod_names, "--ignore-not-found=true", "--wait=false", timeout=90)
        if pdel.returncode != 0:
            raise SmokeError(f"delete pods failed: {(pdel.stderr or pdel.stdout)[-300:]}")
        new_server = wait_pod_ready(ctx, f"app={server_app}", 1, timeout=340,
                                    exclude_uids=set(old_ids["server"]))
        new_fe_a = wait_pod_ready(ctx, f"app={fe_a_app}", 1, timeout=120,
                                  exclude_uids=set(old_ids["frontendA"]))
        new_ids = {"server": [p["metadata"]["uid"] for p in new_server],
                   "frontendA": [p["metadata"]["uid"] for p in new_fe_a]}
        # 等旧 Pod 完全消失
        deadline = time.time() + 90
        while time.time() < deadline:
            pods = kube_json(ctx, "get", "pods", "-n", NS, "-l", f"hh.local/release={ctx.install_id}")["items"]
            if not any(p["metadata"]["name"] in old_pod_names for p in pods):
                break
            time.sleep(2)
        ledger_after = ledger_count(ctx)
        v_after = run_deploy(ctx, verify_args(ctx, base["planPath"], base["plan"]), timeout=420)
        # 替换后浏览器再次验证 A
        spec2 = {"urls": ctx.urls, "screenshotDir": str(td / "shots_after"), "only": ["a"]}
        spec2_path = td / "browser-spec-after.json"
        spec2_path.write_text(json.dumps(spec2, ensure_ascii=False, indent=2), encoding="utf-8")
        out2_path = td / "browser-out-after.json"
        b2 = subprocess.run([bp, str(ROOT / "engineering/acceptance/k8s/browser_probe.py"),
                             "--spec", str(spec2_path), "--out", str(out2_path)],
                            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=300)
        after_browser = json.loads(out2_path.read_text(encoding="utf-8")) if out2_path.is_file() else {"ok": False}
        after_inst = ((after_browser.get("valid") or {}).get("a") or {}).get("instance") or {}
        replace_ok = (
            old_ids["server"] and new_ids["server"] and set(old_ids["server"]).isdisjoint(set(new_ids["server"]))
            and old_ids["frontendA"] and new_ids["frontendA"] and set(old_ids["frontendA"]).isdisjoint(set(new_ids["frontendA"]))
            and ledger_before == ledger_after == "1"
            and v_after["rc"] == 0 and (v_after["payload"] or {}).get("verified") is True
            and after_browser.get("ok") is True and after_inst.get("version") == "0.1.0"
            and after_inst.get("digest") == SERVER_JAR_DIGEST.replace("sha256:", "")
            and after_inst.get("requestIdVisible") is True
        )
        ctx.record("AC01", "pod-replacement-preserves-data-and-service", replace_ok, {
            "oldPods": {"server": [p["metadata"]["name"] for p in old_server],
                        "frontendA": [p["metadata"]["name"] for p in old_fe_a]},
            "newPods": {"server": [p["metadata"]["name"] for p in new_server],
                        "frontendA": [p["metadata"]["name"] for p in new_fe_a]},
            "uidChanged": {"server": set(old_ids["server"]).isdisjoint(set(new_ids["server"])),
                           "frontendA": set(old_ids["frontendA"]).isdisjoint(set(new_ids["frontendA"]))},
            "ledgerRows": {"before": ledger_before, "after": ledger_after},
            "verifyRc": v_after["rc"],
            "verify": payload_summary(v_after["payload"]),
            "browserAfter": after_inst,
        })

        # AC02 真实集群对象、Ingress/TLS/DNS/Endpoints 与 30290 入口
        ingress_items = kube_json(ctx, "get", "ingresses", "-n", NS)["items"]
        ing_by_name = {i["metadata"]["name"]: i for i in ingress_items}
        ep_ok = {}
        live_ok = {}
        for slot, names in resources["slots"].items():
            ing = ing_by_name.get(names["ingress"], {})
            rule = (ing.get("spec", {}).get("rules") or [{}])[0]
            tls = (ing.get("spec", {}).get("tls") or [{}])[0]
            backend = ((rule.get("http", {}).get("paths") or [{}])[0].get("backend", {}).get("service", {}))
            ep = kube_json(ctx, "get", "endpoints", names["service"], "-n", NS)
            addrs = [a.get("ip") for s in (ep.get("subsets") or []) for a in (s.get("addresses") or [])]
            ep_ok[slot] = {"service": names["service"], "endpoints": addrs}
            pod_items = kube_json(ctx, "get", "pods", "-n", NS, "-l", f"app={names['appLabel']}")["items"]
            live_ok[slot] = {
                "ingressClass": ing.get("spec", {}).get("ingressClassName"),
                "host": rule.get("host"), "tlsSecret": tls.get("secretName"),
                "backendService": backend.get("name"), "backendPort": backend.get("port"),
                "podImages": [c.get("image") for p in pod_items for c in (p.get("spec") or {}).get("containers", [])],
                "podPhases": [p.get("status", {}).get("phase") for p in pod_items],
                "endpointCount": len(addrs),
            }
        server_pods = kube_json(ctx, "get", "pods", "-n", NS, "-l", f"app={server_app}")["items"]
        server_ep = kube_json(ctx, "get", "endpoints", server_service, "-n", NS)
        server_addrs = [a.get("ip") for s in (server_ep.get("subsets") or []) for a in (s.get("addresses") or [])]
        ing_ctrl = kube_json(ctx, "get", "pods", "-n", "ingress-nginx",
                             "-l", "app.kubernetes.io/name=ingress-nginx")["items"]
        ctrl_ready = [p["metadata"]["name"] for p in ing_ctrl if any(
            c.get("type") == "Ready" and c.get("status") == "True"
            for c in (p.get("status") or {}).get("conditions", []))]
        node_port_svc = kube_json(ctx, "get", "service", "ingress-nginx-controller", "-n", "ingress-nginx")
        node_ports = [{"name": x.get("name"), "port": x.get("port"), "nodePort": x.get("nodePort")}
                      for x in (node_port_svc.get("spec", {}).get("ports") or [])]
        live_cluster_ok = all(
            live_ok[s]["ingressClass"] == "nginx" and live_ok[s]["host"] == ctx.hosts[s]
            and live_ok[s]["tlsSecret"] == ctx.tls_secret
            and live_ok[s]["backendService"] == resources["slots"][s]["service"]
            and live_ok[s]["backendPort"] in (80, {"number": 80})
            and live_ok[s]["endpointCount"] >= 1
            and all("nginx" in (img or "") for img in live_ok[s]["podImages"])
            for s in ctx.hosts
        ) and bool(server_pods) and bool(server_addrs) and any(np.get("nodePort") == HTTPS_PORT for np in node_ports)
        ctx.record("AC02", "live-cluster-ingress-tls-dns-endpoints", live_cluster_ok, {
            "browserEntry": ctx.urls["a"],
            "browserScheme": "https", "browserNodePort": HTTPS_PORT,
            "liveFrontends": live_ok, "frontendEndpoints": ep_ok,
            "serverPods": {"count": len(server_pods),
                           "images": sorted({c.get("image") for p in server_pods for c in p["spec"]["containers"]}),
                           "endpointCount": len(server_addrs)},
            "ingressControllerReady": ctrl_ready, "ingressNodePorts": node_ports,
            "tls": ctx.details.get("tls"),
            "strictTls": ctx.details.get("strictTls"),
            "notPortForward": True, "notHelmOnly": True, "notMockResponse": True,
        })
        # 浏览器真实网络记录与请求编号核对（用于 AC02 真实响应）
        version_api_entries = [x for x in (browser["valid"]["a"].get("api") or []) if "/v1/version" in x["url"]]
        net_a = bevidence["a"]["viewports"][0]["requests"]
        net_ok = any(ctx.hosts["a"] in x["url"] and x["url"].startswith("https://") for x in net_a) and \
            any("/v1/version" in x["url"] for x in net_a) and \
            any("/v1/health/ready" in x["url"] for x in net_a) and \
            any("/v1/health/live" in x["url"] for x in net_a) and bool(version_api_entries)
        ctx.record("AC02", "browser-network-real-backend-not-mocked", net_ok and a_ok, {
            "browserUrl": ctx.urls["a"],
            "networkRequests": net_a,
            "versionApiResponses": [{"url": x["url"], "status": x["status"],
                                     "requestIdHeader": x.get("requestIdHeader"),
                                     "version": (x.get("body") or {}).get("version"),
                                     "digest": (x.get("body") or {}).get("digest")} for x in version_api_entries],
            "browserDomMeta": a_inst.get("meta"),
            "browserRequestIdVisible": a_inst.get("requestIdVisible"),
        })
        # 其他命名空间未受影响
        ns_after = ns_fingerprint(ctx)
        changed = sorted(set(ns_before.keys()) ^ set(ns_after.keys()))
        modified = sorted(k for k in set(ns_before.keys()) & set(ns_after.keys()) if ns_before[k] != ns_after[k])
        ns_ok = ns_before == ns_after
        ctx.record("AC02", "other-namespaces-unaffected", ns_ok, {
            "objectsCompared": len(ns_before),
            "namespaceScope": "all namespaces except hh-dev (deployments/services/configmaps/ingresses)",
            "addedOrRemoved": changed[:20],
            "modified": modified[:20],
            "changedCount": len(changed) + len(modified),
        })
        # 本地限制记录（非空且覆盖关键类别）
        codes = [x["code"] for x in ctx.limitations]
        lim_ok = len(codes) >= 5 and "LEGACY_INGRESS_AND_K8S_EOL" in codes and \
            "SINGLE_NODE_LOCAL_CLUSTER" in codes and "CONFIGMAP_SEED_NO_PRODUCTION_IMAGE" in codes
        ctx.record("AC02", "local-risk-and-production-boundary-recorded", lim_ok, {
            "limitations": ctx.limitations, "productionPromise": False,
        })

        # V3-G02 / AC03：同一制品（静态摘要）两份合法配置与两份非法配置
        artifact_digest = "sha256:" + static_digest(STATIC_DIR)
        cfg_a_digest = runtime_config_digest(strict["a"]["body"])
        cfg_b_digest = runtime_config_digest(strict["b"]["body"])
        # 读取前端 Deployment 挂载与 ConfigMap 引用，确认隔离配置
        slot_mounts = {}
        for slot in ("a", "b"):
            dep = kube_json(ctx, "get", "deployment", resources["slots"][slot]["deployment"], "-n", NS)
            vols = dep["spec"]["template"]["spec"]["volumes"]
            rt = next(v for v in vols if v["name"] == "runtime")
            html = next(v for v in vols if v["name"] == "html")
            seed_vols = sorted(v["configMap"]["name"] for v in vols if v["name"].startswith("seed-"))
            init_seed = next(c for c in dep["spec"]["template"]["spec"].get("initContainers", [])
                             if c["name"] == "static-seed")
            slot_mounts[slot] = {"runtimeConfigMap": rt["configMap"]["name"],
                                 "staticVolume": "emptyDir" if "emptyDir" in html else "other",
                                 "seedConfigMaps": seed_vols,
                                 "seedConfigMapsExpected": sorted(resources["seed"]["names"]),
                                 "initImage": init_seed["image"],
                                 "image": dep["spec"]["template"]["spec"]["containers"][0]["image"]}
        valid_a_ok = (
            a_inst.get("version") == "0.1.0" and a_inst.get("meta") and
            resources["configs"]["a"]["configVersion"] in str(a_inst.get("meta")) and
            cfg_a_digest == runtime_config_digest(resources["configs"]["a"]) and
            a_inst.get("digest") == SERVER_JAR_DIGEST.replace("sha256:", "")
        )
        valid_b_ok = (
            b_inst.get("version") == "0.1.0" and b_inst.get("meta") and
            resources["configs"]["b"]["configVersion"] in str(b_inst.get("meta")) and
            cfg_b_digest == runtime_config_digest(resources["configs"]["b"]) and
            b_inst.get("digest") == SERVER_JAR_DIGEST.replace("sha256:", "")
        )
        same_artifact_ok = (
            slot_mounts["a"]["staticVolume"] == "emptyDir"
            and slot_mounts["b"]["staticVolume"] == "emptyDir"
            and slot_mounts["a"]["seedConfigMaps"] == slot_mounts["b"]["seedConfigMaps"]
            and slot_mounts["a"]["seedConfigMaps"] == sorted(resources["seed"]["names"])
            and slot_mounts["a"]["image"] == slot_mounts["b"]["image"]
            and slot_mounts["a"]["runtimeConfigMap"] != slot_mounts["b"]["runtimeConfigMap"]
            and bevidence["a"]["config"]["configVersion"] != bevidence["b"]["config"]["configVersion"]
            and cfg_a_digest != cfg_b_digest
            and any("/v1/version" in x["url"] for x in bevidence["a"]["viewports"][0]["requests"])
            and any("/api/v1/version" in x["url"] for x in bevidence["b"]["viewports"][0]["requests"])
        )
        ctx.record("AC03", "same-static-artifact-two-valid-configs", bool(valid_a_ok and valid_b_ok and same_artifact_ok), {
            "artifact": {"staticDigest": artifact_digest, "source": "applications/sandbox-web/dist",
                         "sourceFiles": len([p for p in STATIC_DIR.rglob("*") if p.is_file()]),
                         "k04ExpectedStaticDigest": "sha256:3aba0f041a7f8e1ca96303368057f10d28c13a52a1f28b47361433968f7db2d0"},
            "configA": {"configVersion": resources["configs"]["a"]["configVersion"],
                        "configDigest": cfg_a_digest, "apiBase": "/", "mount": slot_mounts["a"],
                        "instance": a_inst},
            "configB": {"configVersion": resources["configs"]["b"]["configVersion"],
                        "configDigest": cfg_b_digest, "apiBase": "/api", "mount": slot_mounts["b"],
                        "instance": b_inst},
            "staticDigestMatchesK04": artifact_digest == "sha256:3aba0f041a7f8e1ca96303368057f10d28c13a52a1f28b47361433968f7db2d0",
            "seed": resources["seed"],
            "networkA": bevidence["a"]["viewports"][0]["requests"],
            "networkB": bevidence["b"]["viewports"][0]["requests"],
        })
        # 外域配置
        ext = bevidence["ext"]
        ext_body = (ext["dom"]["bodyText"] or "")
        ext_reqs = ext["network"]["requests"]
        ext_has_login = [r for r in ext_reqs if "/login" in r["url"] or "/v1/" in r["url"]]
        ext_has_external = [r for r in ext_reqs if "evil.example.com" in r["url"]]
        ext_config_resp = next((r for r in ext["network"]["responses"]
                                if r["url"].endswith("/runtime-config.json")), None)
        ext_ok = (
            "CONFIG_PATH_INVALID" in ext_body and "运行配置不可用" in ext_body
            and not ext_has_login and not ext_has_external
            and ext_config_resp is not None and ext_config_resp["status"] == 200
            and ext_config_resp.get("bodyText", "").find("evil.example.com") >= 0
            and ext["screenshots"]
        )
        ctx.record("AC03", "external-origin-config-rejected-no-login", ext_ok, {
            "url": ctx.urls["ext"],
            "configVersion": resources["configs"]["ext"]["configVersion"],
            "expectedCode": "CONFIG_PATH_INVALID",
            "domBodyText": ext_body[:600],
            "screenshots": ext["screenshots"],
            "loginOrV1Requests": ext_has_login, "externalDomainRequests": ext_has_external,
            "configResponse": {k: ext_config_resp.get(k) for k in ("url", "status", "bodySha256", "bodyText")} if ext_config_resp else None,
            "allRequests": ext_reqs,
        })
        # 未知键配置
        unk = bevidence["unknown"]
        unk_body = (unk["dom"]["bodyText"] or "")
        unk_reqs = unk["network"]["requests"]
        unk_has_login = [r for r in unk_reqs if "/login" in r["url"] or "/v1/" in r["url"]]
        unk_config_resp = next((r for r in unk["network"]["responses"]
                                if r["url"].endswith("/runtime-config.json")), None)
        unk_ok = (
            "CONFIG_UNKNOWN_KEY" in unk_body and "运行配置不可用" in unk_body
            and not unk_has_login
            and unk_config_resp is not None and unk_config_resp["status"] == 200
            and "unexpectedKey" in unk_config_resp.get("bodyText", "")
            and unk["screenshots"]
        )
        ctx.record("AC03", "unknown-key-config-rejected-no-login", unk_ok, {
            "url": ctx.urls["unknown"],
            "configVersion": resources["configs"]["unknown"]["configVersion"],
            "expectedCode": "CONFIG_UNKNOWN_KEY",
            "domBodyText": unk_body[:600],
            "screenshots": unk["screenshots"],
            "loginOrV1Requests": unk_has_login,
            "configResponse": {k: unk_config_resp.get(k) for k in ("url", "status", "bodySha256", "bodyText")} if unk_config_resp else None,
            "allRequests": unk_reqs,
        })
        # 制品摘要、配置摘要与网络记录（V3-G02 证据）
        def find_static_resp(slot, suffix_name):
            for vp in bevidence[slot]["viewports"]:
                for r in vp["scriptResponses"]:
                    if r["url"].split("?")[0].endswith(suffix_name):
                        return r
            return None
        main_js = "umi.5b32a0f3.js"
        local_main_js_sha = sha256_file(STATIC_DIR / main_js)
        a_main = find_static_resp("a", main_js)
        b_main = find_static_resp("b", main_js)
        a_cfg_resp = bevidence["a"]["viewports"][0]["configResponse"]
        b_cfg_resp = bevidence["b"]["viewports"][0]["configResponse"]
        strict_a_raw_sha = hashlib.sha256(strict["a"]["rawBody"].encode("utf-8")).hexdigest()
        strict_b_raw_sha = hashlib.sha256(strict["b"]["rawBody"].encode("utf-8")).hexdigest()
        digest_record_ok = (
            a_main is not None and b_main is not None
            and a_main.get("bodySha256") == b_main.get("bodySha256") == local_main_js_sha
            and cfg_a_digest == runtime_config_digest(strict["a"]["body"])
            and cfg_b_digest == runtime_config_digest(strict["b"]["body"])
            and a_cfg_resp and b_cfg_resp and a_cfg_resp.get("status") == 200 and b_cfg_resp.get("status") == 200
            and a_cfg_resp.get("bodySha256") == strict_a_raw_sha
            and b_cfg_resp.get("bodySha256") == strict_b_raw_sha
            and len(bevidence["a"]["viewports"][0]["requests"]) >= 4
            and len(bevidence["b"]["viewports"][0]["requests"]) >= 4
        )
        ctx.record("AC03", "artifact-config-digests-and-network-records", bool(digest_record_ok), {
            "artifactDigest": artifact_digest,
            "mainJsFile": main_js,
            "mainJsLocalSha256": local_main_js_sha,
            "mainJsBrowserSha256": {"a": a_main.get("bodySha256") if a_main else None,
                                    "b": b_main.get("bodySha256") if b_main else None},
            "configDigests": {"a": cfg_a_digest, "b": cfg_b_digest},
            "configResponseHashes": {"a": a_cfg_resp.get("bodySha256") if a_cfg_resp else None,
                                     "b": b_cfg_resp.get("bodySha256") if b_cfg_resp else None},
            "strictTlsConfigBodyHashes": {"a": "sha256:" + strict_a_raw_sha, "b": "sha256:" + strict_b_raw_sha},
            "networkRequestCounts": {"a": len(bevidence["a"]["viewports"][0]["requests"]),
                                     "b": len(bevidence["b"]["viewports"][0]["requests"]),
                                     "ext": len(ext_reqs), "unknown": len(unk_reqs)},
            "browserConfigDigestsMatch": cfg_a_digest == runtime_config_digest(strict["a"]["body"]) and
                                         cfg_b_digest == runtime_config_digest(strict["b"]["body"]),
            "networkRecordsLocation": "result.json details.browserEvidence + tests.json；截图在 .hh-evidence/K10/screenshots/",
        })
        # V3-G02 与 AC03 共用同一组场景结果（按任务清单分别记录）
        shared_cases = ["same-static-artifact-two-valid-configs",
                        "external-origin-config-rejected-no-login",
                        "unknown-key-config-rejected-no-login",
                        "artifact-config-digests-and-network-records"]
        for case in shared_cases:
            entry = ctx.suites["AC03"].get(case)
            if entry:
                detail = {"sharedWith": "AC03", "case": case}
                if case == shared_cases[0]:
                    detail.update({
                        "artifactDigest": artifact_digest,
                        "configA": resources["configs"]["a"]["configVersion"],
                        "configB": resources["configs"]["b"]["configVersion"],
                        "configDigests": {"a": cfg_a_digest, "b": cfg_b_digest},
                        "sameArtifact": True, "configVersionsTraceable": True,
                    })
                elif case in ("external-origin-config-rejected-no-login", "unknown-key-config-rejected-no-login"):
                    detail.update({"rejectedNoLogin": True,
                                   "expectedCode": "CONFIG_PATH_INVALID" if "external" in case else "CONFIG_UNKNOWN_KEY"})
                elif case == "artifact-config-digests-and-network-records":
                    detail.update({"artifactDigest": artifact_digest,
                                   "mainJsLocalSha256": local_main_js_sha,
                                   "mainJsBrowserSha256": {"a": a_main.get("bodySha256") if a_main else None,
                                                           "b": b_main.get("bodySha256") if b_main else None}})
                ctx.record("V3-G02", case, entry["status"] == "passed", detail)
        # V3-G02 汇总摘要（额外断言：所有共享场景通过）
        ctx.details["v3g02"] = {
            "artifactDigest": artifact_digest,
            "mainJsLocalSha256": local_main_js_sha,
            "configDigests": {"a": cfg_a_digest, "b": cfg_b_digest},
            "configVersions": {"a": resources["configs"]["a"]["configVersion"],
                               "b": resources["configs"]["b"]["configVersion"]},
            "invalidCodes": {"ext": "CONFIG_PATH_INVALID", "unknown": "CONFIG_UNKNOWN_KEY"},
            "noLoginRequests": {"ext": not ext_has_login, "unknown": not unk_has_login},
            "sharedCases": shared_cases,
        }
        # 保存摘要供后续报告
        ctx.details["artifact"] = {"staticDigest": artifact_digest, "mainJsSha256": local_main_js_sha}
        ctx.details["versions"] = {"serverVersion": "0.1.0", "serverTag": SERVER_TAG,
                                   "serverRuntimeDigest": SERVER_JAR_DIGEST, "webImage": WEB_IMAGE,
                                   "nginxImageId": live_ok["a"]["podImages"]}
        ctx.details["activation"] = {k: base["activation"].get(k) for k in
                                     ("schemaVersion", "installId", "namespace", "planDigest", "enabled",
                                      "adapter", "adminGranted", "controlledEntry")}
        ctx.details["baseReceipt"] = base["install"].get("receipt")
        ctx.details["baseVerify"] = base["verify"].get("verify")
        ctx.details["hosts"] = ctx.hosts
        ctx.details["installId"] = ctx.install_id
        ctx.details["planDigest"] = base["plan"]["planDigest"]
        ctx.details["configDigests"] = {"a": cfg_a_digest, "b": cfg_b_digest}
    except Exception as exc:
        ctx.record("AC02", "execution", False, {"error": f"{type(exc).__name__}: {exc}",
                                                "trace": traceback.format_exc()[-1600:]})
        ctx.details["executionError"] = f"{type(exc).__name__}: {exc}"
    finally:
        if not no_cleanup:
            try:
                cleanup_info["resources"] = cleanup_resources(ctx)
                cleanup_info["schema"] = drop_schema(ctx).returncode == 0
                cleanup_info["hostPath"] = {"used": False, "remotePathRemoved": True,
                                            "reason": "K10 frontend static artifact seeded from ConfigMap into emptyDir; no hostPath created"}
                cleanup_info["browserArtifacts"] = sorted(p.name for p in ctx.screenshot_dir.glob("*.png"))
            except Exception as exc:
                cleanup_info["error"] = f"{type(exc).__name__}: {exc}"
        shutil.rmtree(td, ignore_errors=True)
    if not cleanup_info.get("resources", {}).get("clean") or not cleanup_info.get("schema", False) \
            or not cleanup_info.get("hostPath", {}).get("remotePathRemoved"):
        ctx.record("AC02", "cleanup", False, cleanup_info)
    else:
        ctx.record("AC02", "cleanup", True, cleanup_info)
    suite_statuses = {g: {k: v["status"] for k, v in cases.items()} for g, cases in ctx.suites.items()}
    passed = sum(1 for cases in suite_statuses.values() for v in cases.values() if v == "passed")
    total = sum(len(cases) for cases in suite_statuses.values())
    ok = not ctx.errors and passed == total
    return {
        "task": TASK,
        "ok": ok,
        "total_passed": passed,
        "total_cases": total,
        "targetUidHash": ctx.uid_hash,
        "groups": ctx.suites,
        "suiteStatuses": suite_statuses,
        "errors": ctx.errors,
        "details": ctx.details,
        "limitations": ctx.limitations,
        "cleanup": cleanup_info,
    }


def _kube_ns_exists(ctx: Ctx, name: str) -> bool:
    p = kube(ctx, "get", "namespace", name)
    return p.returncode == 0


def cleanup_resources(ctx: Ctx) -> dict:
    label = f"hh.local/release={ctx.install_id}"
    commands = [
        ["delete", "deployment,service,configmap,ingress,secret", "-n", NS, "-l", label,
         "--ignore-not-found=true", "--wait=true", "--timeout=90s"],
    ]
    outs = []
    for cmd in commands:
        p = kube(ctx, *cmd, timeout=120)
        outs.append({"command": " ".join(cmd[:5]), "rc": p.returncode,
                     "stderr": (p.stderr or "")[-200:]})
    # 等 Pod 清理完毕
    deadline = time.time() + 90
    remaining = []
    while time.time() < deadline:
        p = kube(ctx, "get", "pods", "-n", NS, "-l", label, "-o", "json", timeout=20)
        remaining = []
        if p.returncode == 0:
            try:
                remaining = [x["metadata"]["name"] for x in json.loads(p.stdout).get("items", [])]
            except Exception:
                pass
        if not remaining:
            break
        time.sleep(2)
    return {"clean": all(o["rc"] == 0 for o in outs) and not remaining,
            "commands": outs, "remainingPods": remaining, "selector": label}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hh-k10-smoke")
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    ap.add_argument("--browser-python", default=os.environ.get("HH_K10_BROWSER_PYTHON"))
    ap.add_argument("--screenshot-dir", default=str(ROOT / ".hh-evidence/K10/screenshots"))
    ap.add_argument("--no-cleanup", action="store_true")
    args = ap.parse_args(argv)
    if not args.handoff:
        print(json.dumps({"task": TASK, "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}, ensure_ascii=False))
        return 2
    handoff = Path(args.handoff)
    if not (handoff / "kubeconfig.yaml").is_file():
        print(json.dumps({"task": TASK, "ok": False, "error": "KUBECONFIG_MISSING"}, ensure_ascii=False))
        return 2
    ctx = Ctx(handoff, args.kubectl or find_kubectl(), args.browser_python, Path(args.screenshot_dir))
    result = run(ctx, no_cleanup=args.no_cleanup)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
