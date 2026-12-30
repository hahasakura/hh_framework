#!/usr/bin/env python3
"""K05 确定浏览器入口与 TLS：部署入口路由/测试后端，验证工作站与集群 DNS、HTTPS 与回调日志脱敏。"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ROUTES = ROOT / "engineering/k8s/entry/routes.yaml"
BACKENDS = ROOT / "engineering/k8s/entry/mock-backends.yaml"
NODE_IP = "192.168.213.133"
HTTPS_PORT = 30290
HTTP_PORT = 32254
NAMESPACE = "hh-test"
TLS_SECRET = "hh-entry-tls-k05"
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


def find_curl():
    for c in [os.environ.get("HH_CURL"), shutil.which("curl"), r"C:\Windows\System32\curl.exe", "/usr/bin/curl"]:
        if c and Path(c).is_file():
            return str(c)
    return "curl"


class Kube:
    def __init__(self, kubeconfig, kubectl):
        self.kubeconfig = kubeconfig
        self.kubectl = kubectl

    def run(self, args, timeout=45, input_text=None):
        return subprocess.run([self.kubectl, "--kubeconfig", self.kubeconfig, "--request-timeout=20s"] + args,
                              capture_output=True, text=True, timeout=timeout, input=input_text)

    def json(self, args):
        p = self.run(args + ["-o", "json"])
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout)[-300:])
        return json.loads(p.stdout)


def generate_pki(hosts):
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "HH Framework Local Test"),
                         x509.NameAttribute(NameOID.COMMON_NAME, "HH Framework Local Test CA")])
    ca_cert = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
               .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=30))
               .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, content_commitment=False,
                                            data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                            crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
               .sign(ca_key, hashes.SHA256()))
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "HH Framework Local Test"),
                           x509.NameAttribute(NameOID.COMMON_NAME, "hh-entry-k05.local")])
    leaf_cert = (x509.CertificateBuilder().subject_name(leaf_name).issuer_name(ca_name)
                 .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
                 .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=30))
                 .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                 .add_extension(x509.SubjectAlternativeName([x509.DNSName(h) for h in hosts]), critical=False)
                 .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
                 .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                 .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=True, content_commitment=False,
                                              data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                              crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                 .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                 .sign(ca_key, hashes.SHA256()))
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode()
    leaf_pem = leaf_cert.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                     serialization.NoEncryption()).decode()
    meta = {
        "subject": str(leaf_cert.subject.rfc4514_string()),
        "issuer": str(leaf_cert.issuer.rfc4514_string()),
        "san": list(hosts),
        "not_before": leaf_cert.not_valid_before_utc.isoformat(),
        "not_after": leaf_cert.not_valid_after_utc.isoformat(),
        "serial_hex": format(leaf_cert.serial_number, "X"),
        "sha256_fingerprint": leaf_cert.fingerprint(hashes.SHA256()).hex(),
        "ca_sha256_fingerprint": ca_cert.fingerprint(hashes.SHA256()).hex(),
    }
    return {"ca_pem": ca_pem, "cert_pem": leaf_pem, "key_pem": key_pem, "meta": meta, "hosts": list(hosts)}


def cert_covers(cert_hosts, host):
    for san in cert_hosts:
        if san == host:
            return True
        if san.startswith("*.") and host.endswith(san[1:]) and host.count(".") == san.count("."):
            return True
    return False


def validate_routes(route_table: dict, cert_meta: dict) -> list[dict]:
    errors = []
    if route_table.get("ingressImplementation") != "nginx":
        errors.append({"code": "UNSUPPORTED_INGRESS", "location": "ingressImplementation"})
    if route_table.get("diagnosticMode") == "port-forward" or route_table.get("portForward"):
        errors.append({"code": "PORT_FORWARD_DIAGNOSTIC_ONLY", "location": "diagnosticMode"})
    routes = route_table.get("routes") or []
    hosts, entries = set(), set()
    exp = None
    try:
        exp = dt.datetime.fromisoformat(cert_meta.get("not_after", "").replace("Z", "+00:00"))
        if exp <= dt.datetime.now(dt.timezone.utc):
            errors.append({"code": "CERT_EXPIRED", "location": "tls.not_after"})
    except Exception:
        errors.append({"code": "CERT_METADATA_INVALID", "location": "tls.not_after"})
    for i, r in enumerate(routes):
        host, entry = r.get("host", ""), r.get("entry_id", "")
        loc = f"routes[{i}]"
        if not host or host in hosts:
            errors.append({"code": "DOMAIN_CONFLICT", "location": loc + ".host", "host": host})
        hosts.add(host)
        if not entry or entry in entries:
            errors.append({"code": "ENTRY_ID_CONFLICT", "location": loc + ".entry_id"})
        entries.add(entry)
        if r.get("namespace") not in {"hh-dev", "hh-test"}:
            errors.append({"code": "NAMESPACE_NOT_ISOLATED", "location": loc + ".namespace"})
        if r.get("tls_ref") != route_table.get("tlsRef"):
            errors.append({"code": "TLS_REF_MISMATCH", "location": loc + ".tls_ref"})
        if not cert_covers(cert_meta.get("san", []), host):
            errors.append({"code": "CERT_HOSTNAME_MISMATCH", "location": loc + ".host"})
        for cb in ("loginCallback", "logoutCallback"):
            path = r.get(cb, "")
            if not path.startswith("/bff/") or "//" in path or "?" in path or "#" in path:
                errors.append({"code": "CALLBACK_NOT_SAME_ORIGIN", "location": loc + "." + cb})
        if r.get("sameOriginBff") is not True:
            errors.append({"code": "BFF_NOT_SAME_ORIGIN", "location": loc + ".sameOriginBff"})
        cookie = r.get("sessionCookie", "")
        if not all(x in cookie for x in ("__Host-", "Path=/", "Secure", "HttpOnly")):
            errors.append({"code": "SESSION_COOKIE_WEAK", "location": loc + ".sessionCookie"})
    logp = route_table.get("logPolicy", {})
    if logp.get("queryString") != "not_logged" or logp.get("credentials") != "never_logged":
        errors.append({"code": "LOG_POLICY_WEAK", "location": "logPolicy"})
    return errors


def tls_get(host, port, path, ca_file, timeout=10, connect_ip=None, sni_host=None, host_header=None):
    import ssl
    ctx = ssl.create_default_context(cafile=str(ca_file))
    raw = socket.create_connection((connect_ip or host, port), timeout=timeout)
    sock = ctx.wrap_socket(raw, server_hostname=sni_host or host)
    try:
        req = f"GET {path} HTTP/1.1\r\nHost: {host_header or host}\r\nConnection: close\r\n\r\n"
        sock.sendall(req.encode("ascii"))
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
        raw_resp = b"".join(chunks).decode("utf-8", errors="replace")
        head, _, body = raw_resp.partition("\r\n\r\n")
        lines = head.split("\r\n")
        code = int(lines[0].split()[1]) if lines and len(lines[0].split()) > 1 else 0
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        return {"status": code, "body": body.strip(), "headers": headers, "error": None}
    finally:
        try:
            sock.close()
        except Exception:
            pass


def plain_get(host, port, path, timeout=10, connect_ip=None, host_header=None):
    raw = socket.create_connection((connect_ip or host, port), timeout=timeout)
    try:
        req = f"GET {path} HTTP/1.1\r\nHost: {host_header or host}\r\nConnection: close\r\n\r\n"
        raw.sendall(req.encode("ascii"))
        chunks = []
        while True:
            data = raw.recv(65536)
            if not data:
                break
            chunks.append(data)
        text = b"".join(chunks).decode("utf-8", errors="replace")
        head = text.split("\r\n\r\n", 1)[0]
        lines = head.split("\r\n")
        code = int(lines[0].split()[1]) if lines and len(lines[0].split()) > 1 else 0
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        return {"status": code, "headers": headers, "error": None}
    finally:
        try:
            raw.close()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", default=os.environ.get("HH_K8S_HANDOFF"))
    ap.add_argument("--kubectl", default=os.environ.get("HH_KUBECTL"))
    args = ap.parse_args()
    if not args.handoff:
        print(json.dumps({"task": "K05", "ok": False, "error": "HH_K8S_HANDOFF_NOT_SET"}, ensure_ascii=False))
        return 2
    handoff = Path(args.handoff)
    kc = str(handoff / "kubeconfig.yaml")
    kubectl = args.kubectl or find_kubectl()
    curl_bin = find_curl()
    kube = Kube(kc, kubectl)
    with tempfile.TemporaryDirectory(prefix="hh-k05-") as td:
        td = Path(td)
        try:
            # 1. 生成专属测试证书并创建 TLS Secret（不输出私钥）
            hosts = ["auth.192.168.213.133.nip.io", "app-a.192.168.213.133.nip.io",
                     "app-b.192.168.213.133.nip.io", "admin.192.168.213.133.nip.io"]
            pki = generate_pki(hosts)
            cert_meta = pki["meta"]
            secret = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": TLS_SECRET, "namespace": NAMESPACE,
                      "labels": {"app.kubernetes.io/part-of": "hh-framework", "hh.local/component": "browser-entry"}},
                      "type": "kubernetes.io/tls", "data": {
                          "tls.crt": base64.b64encode(pki["cert_pem"].encode()).decode(),
                          "tls.key": base64.b64encode(pki["key_pem"].encode()).decode(),
                          "ca.crt": base64.b64encode(pki["ca_pem"].encode()).decode()}}
            sp = td / "secret.json"; sp.write_text(json.dumps(secret), "utf-8")
            ap = kube.run(["apply", "-f", str(sp)])
            record("AC01", "dedicated-test-tls-secret", ap.returncode == 0 and cert_meta["not_after"] > cert_meta["not_before"],
                   {"secret": TLS_SECRET, "exit_code": ap.returncode, "cert_metadata": cert_meta})
            ca_file = td / "ca.pem"; ca_file.write_text(pki["ca_pem"], "utf-8")
            wrong_file = td / "wrong-ca.pem"; wrong_file.write_text(generate_pki(["other.hh.local"])["ca_pem"], "utf-8")

            # 2. 应用测试后端与路由表
            ap1 = kube.run(["apply", "-f", str(BACKENDS)])
            ap2 = kube.run(["apply", "-f", str(ROUTES)])
            record("AC01", "routes-and-backends-applied", ap1.returncode == 0 and ap2.returncode == 0,
                   {"backends_exit": ap1.returncode, "routes_exit": ap2.returncode,
                    "backends_out": (ap1.stdout + ap1.stderr)[-300:], "routes_out": (ap2.stdout + ap2.stderr)[-300:]})
            wait = kube.run(["rollout", "status", "deployment", "-l", "app.kubernetes.io/part-of=hh-framework", "-n", NAMESPACE, "--timeout=120s"], timeout=130)
            # rollout status with -l may not support deployments selector; wait per deployment
            for d in ("hh-entry-auth", "hh-entry-app-a", "hh-entry-app-b", "hh-entry-admin"):
                p = kube.run(["wait", "--for=condition=available", f"deployment/{d}", "-n", NAMESPACE, "--timeout=120s"], timeout=130)
                if p.returncode != 0:
                    record("AC01", f"backend-{d}-ready", False, {"output": (p.stdout + p.stderr)[-300:]})
                    raise RuntimeError("backend not ready: " + d)
            record("AC01", "entry-backends-ready", True, {"deployments": ["hh-entry-auth", "hh-entry-app-a", "hh-entry-app-b", "hh-entry-admin"]})

            # 3. 读回实际路由表并校验
            cm = kube.json(["get", "configmap", "hh-entry-route-table", "-n", NAMESPACE])
            route_table = json.loads(cm["data"]["routes.json"])
            errs = validate_routes(route_table, cert_meta)
            record("AC01", "route-table-valid", not errs, {"errors": errs, "routes": len(route_table["routes"]),
                                                           "callbacks": len(route_table["callbacks"])})

            # 4. 工作站与集群 DNS
            wd = {}
            for h in hosts:
                try:
                    infos = socket.getaddrinfo(h, HTTPS_PORT, family=socket.AF_INET, type=socket.SOCK_STREAM)
                    ips = sorted({x[4][0] for x in infos}); wd[h] = ips
                except Exception as exc:
                    wd[h] = ["ERROR:" + type(exc).__name__]
            record("AC01", "workstation-dns-resolution", all(ips == [NODE_IP] for ips in wd.values()), {"resolved": wd, "expected": NODE_IP})
            podp = kube.json(["get", "pods", "-n", NAMESPACE, "-l", "app=hh-entry-auth"])
            podname = podp["items"][0]["metadata"]["name"]
            cd = {}
            for h in hosts:
                p = kube.run(["exec", "-n", NAMESPACE, podname, "--", "sh", "-c", f"getent hosts {h} | head -1"])
                cd[h] = p.stdout.strip()
            record("AC01", "cluster-dns-resolution",
                   all(x.startswith(NODE_IP + " ") for x in cd.values()), {"resolved": cd, "expected": NODE_IP})

            # 5. HTTPS 路由命中与证书信任（显式 CA 校验链和主机名，不使用忽略证书模式）
            expected = {"auth": "entry=auth-center", "app-a": "entry=app-a", "app-b": "entry=app-b", "admin": "entry=admin-console"}
            hit = {}
            for h in hosts:
                key = h.split(".")[0]
                try:
                    res = tls_get(h, HTTPS_PORT, "/", ca_file, connect_ip=NODE_IP)
                    hit[h] = {"status": res["status"], "body": res["body"], "error": None}
                    record("AC01", f"https-{key}", res["status"] == 200 and expected[key] in res["body"], hit[h])
                except Exception as exc:
                    hit[h] = {"status": 0, "body": "", "error": type(exc).__name__ + ":" + str(exc)[:150]}
                    record("AC01", f"https-{key}", False, hit[h])
            record("AC01", "cert-chain-and-hostname-verified", all(v["error"] is None for v in hit.values()),
                   {"client": "Python ssl.create_default_context(cafile=<CA>) + hostname check; no verify-disable",
                    "ca_fingerprint": cert_meta["ca_sha256_fingerprint"]})

            # 6. 未知主机不路由到应用（保持证书校验：认证宿主 SNI，但 HTTP Host 为未知主机）
            try:
                res = tls_get(hosts[0], HTTPS_PORT, "/", ca_file, connect_ip=NODE_IP,
                              sni_host=hosts[0], host_header=f"unknown.192.168.213.133.nip.io:{HTTPS_PORT}")
                code, content = res["status"], res["body"]
                not_app = code in {404, 421, 400, 502} and not any(x in content for x in expected.values())
                record("AC01", "unknown-host-not-routed", not_app,
                       {"http_code": code, "body_preview": content[:200]})
            except Exception as exc:
                record("AC01", "unknown-host-not-routed", False, {"error": type(exc).__name__ + ":" + str(exc)[:150]})

            # 7. HTTP 强制跳转 HTTPS
            try:
                res = plain_get(hosts[1], HTTP_PORT, "/", connect_ip=NODE_IP)
                loc = res["headers"].get("location", "")
                record("AC01", "http-redirects-to-https", res["status"] in {301, 308} and "https://" in loc,
                       {"status": res["status"], "location": loc})
            except Exception as exc:
                record("AC01", "http-redirects-to-https", False, {"error": type(exc).__name__ + ":" + str(exc)[:150]})

            # 8. 回调查询串/凭据不记录入口日志
            sentinel = "HHK05CALLBACKSENTINEL9f3c"
            try:
                res = tls_get(hosts[0], HTTPS_PORT, f"/bff/auth/callback?code={sentinel}&token={sentinel}", ca_file, connect_ip=NODE_IP)
                req_code = res["status"]
            except Exception:
                req_code = 0
            time.sleep(1)
            logs = kube.run(["logs", "-n", "ingress-nginx", "ds/ingress-nginx-controller", "--since=2m"])
            leaked = sentinel in logs.stdout
            record("AC01", "callback-query-and-credentials-not-logged", req_code != 0 and not leaked,
                   {"request_http_code": req_code, "sentinel_in_logs": leaked,
                    "log_annotation": "nginx.ingress.kubernetes.io/enable-access-log=false"})

            # 9. AC02 反例：错误证书、域名冲突、不支持入口、端口转发仅诊断
            bad_cert = {"san": ["only.hh.local"], "not_after": cert_meta["not_after"]}
            errs = validate_routes(route_table, bad_cert)
            record("AC02", "wrong-cert-hostname-rejected", any(x["code"] == "CERT_HOSTNAME_MISMATCH" for x in errs), {"errors": errs})
            try:
                tls_get(hosts[0], HTTPS_PORT, "/", wrong_file, connect_ip=NODE_IP)
                record("AC02", "wrong-ca-client-verification-fails", False, {"error": "unexpected trust success"})
            except Exception as exc:
                record("AC02", "wrong-ca-client-verification-fails", True,
                       {"error_type": type(exc).__name__, "detail": str(exc)[:200], "verify_disabled": False})
            try:
                host = "wrong.192.168.213.133.nip.io"
                tls_get(host, HTTPS_PORT, "/", ca_file, connect_ip=NODE_IP)
                record("AC02", "wrong-host-certificate-mismatch", False, {"error": "unexpected hostname match"})
            except Exception as exc:
                record("AC02", "wrong-host-certificate-mismatch", True,
                       {"error_type": type(exc).__name__, "detail": str(exc)[:200], "verify_disabled": False})
            conflict = json.loads(json.dumps(route_table)); conflict["routes"].append(dict(conflict["routes"][0]))
            errs = validate_routes(conflict, cert_meta)
            record("AC02", "domain-conflict-rejected", any(x["code"] == "DOMAIN_CONFLICT" for x in errs), {"errors": errs})
            unsupported = json.loads(json.dumps(route_table)); unsupported["ingressImplementation"] = "unsupported-ingress"
            errs = validate_routes(unsupported, cert_meta)
            record("AC02", "unsupported-ingress-rejected", any(x["code"] == "UNSUPPORTED_INGRESS" for x in errs), {"errors": errs})
            diag = json.loads(json.dumps(route_table)); diag["diagnosticMode"] = "port-forward"
            errs = validate_routes(diag, cert_meta)
            record("AC02", "port-forward-only-diagnostic-rejected", any(x["code"] == "PORT_FORWARD_DIAGNOSTIC_ONLY" for x in errs), {"errors": errs})
        except Exception as exc:
            import traceback
            record("AC01", "execution", False, {"error": str(exc)[:500], "trace": traceback.format_exc()[-1000:]})
    out = {"task": "K05", "ok": not errors_out, "groups": suites,
           "total_passed": sum(1 for g in suites for v in suites[g].values() if v["status"] == "passed"),
           "errors": errors_out}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())