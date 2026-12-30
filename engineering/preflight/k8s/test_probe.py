#!/usr/bin/env python3
"""K01 probe.py 离线与受控在线只读测试。"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe  # noqa: E402

UID = "sample-cluster-uid-0001"
NOW = "2026-12-30T00:00:00Z"
SECRET_SENTINEL = "MYSQL_ROOT_PASSWORD_SUPER_SECRET_VALUE"


class FakeRunner:
    def __init__(self, uid=UID, available=True, version_rc=0, cert_expiry="2027-10-09T14:15:51Z", create_allowed=False):
        self.uid = uid
        self.available_flag = available
        self.version_rc = version_rc
        self.cert_expiry = cert_expiry
        self.create_allowed = create_allowed
        self.calls = []

    def available(self):
        return self.available_flag

    def run(self, args):
        self.calls.append(list(args))
        if "config" in args and "view" in args:
            return 0, json.dumps({"users": [{"user": {"client-certificate-data": "not-a-real-cert"}}]}), ""
        if "get" in args and "namespace" in args and "kube-system" in args:
            return 0, self.uid, ""
        if "version" in args and "--client" in args:
            return 0, json.dumps({"clientVersion": {"gitVersion": "v1.32.13"}}), ""
        if "get" in args and "--raw" in args and "/version" in args:
            if self.version_rc != 0:
                return self.version_rc, "", "connection refused"
            return 0, json.dumps({"gitVersion": "v1.32.13"}), ""
        if "get" in args and "nodes" in args:
            return 0, json.dumps({"items": [{
                "metadata": {"name": "node-a"},
                "status": {"conditions": [{"type": "Ready", "status": "True"}],
                           "capacity": {"cpu": "8", "memory": "16Gi", "pods": "110"},
                           "nodeInfo": {"kubeletVersion": "v1.32.13", "containerRuntimeVersion": "containerd://1.7"}}}]}), ""
        if "get" in args and "namespaces" in args:
            return 0, json.dumps({"items": [{"metadata": {"name": n}} for n in ("default", "hh-test", "ingress-nginx")]}), ""
        if "get" in args and "storageclasses" in args:
            return 0, json.dumps({"items": [{"metadata": {"name": "local-path"}, "provisioner": "rancher.io/local-path"}]}), ""
        if "get" in args and "ingressclasses" in args:
            return 0, json.dumps({"items": [{"metadata": {"name": "nginx"}, "spec": {"controller": "k8s.io/ingress-nginx"}}]}), ""
        if "get" in args and any("deployments" in x for x in args):
            return 0, json.dumps({"items": [{"kind": "Deployment", "metadata": {"name": "ingress-nginx-controller"},
                                              "spec": {"template": {"spec": {"containers": [{"image": "registry.k8s.io/ingress-nginx/controller:v1.9"}]}}},
                                              "status": {"readyReplicas": 1}}]}), ""
        if "auth" in args and "can-i" in args:
            if "create" in args:
                return 0, "yes" if self.create_allowed else "no", ""
            return 0, "yes", ""
        return 1, "", "unexpected call"


def fake_handoff(tmp: Path, uid=UID, cert="2027-10-09T14:15:51+00:00"):
    (tmp / "cluster-info.json").write_text(json.dumps({
        "exported_at": "2026-11-17T22:44:17+08:00",
        "cluster_uid": uid,
        "api_server": "https://192.0.2.10:6443",
        "client_certificate_expires_at": cert,
        "all_namespace_names": ["default", "hh-test", "ingress-nginx"],
        "secret_index": [{"name": "db-secret", "namespace": "hh-test", "keys": ["DATABASE_URL", "MYSQL_ROOT_PASSWORD"]}],
        "nodes": [{"name": "node-a", "ready": "True", "kubelet_version": "v1.32.13"}],
        "services": [{"namespace": "hh-test", "name": "postgres", "type": "ClusterIP"}]
    }), "utf-8")
    kc = tmp / "kubeconfig.yaml"
    kc.write_text("apiVersion: v1\nclusters:\n- name: fake\n  cluster:\n    server: https://192.0.2.10:6443\nusers:\n- name: fake\n  user:\n    token: " + SECRET_SENTINEL + "\n", "utf-8")
    return tmp, kc


class OfflineTests(unittest.TestCase):
    def test_offline_sample_passes_and_is_sanitized(self):
        out = probe.offline_probe(now=NOW)
        self.assertEqual(out["decision"], "PASS")
        self.assertFalse(out["observed"]["online"])
        self.assertEqual(out["observed"]["api_reachable"], "unknown")
        self.assertNotIn("api_server", json.dumps(out))
        self.assertNotIn("secret_index", json.dumps(out))

    def test_offline_target_mismatch_rejected(self):
        out = probe.offline_probe(now=NOW, expected_uid="other-cluster")
        self.assertEqual(out["decision"], "STOP")
        self.assertIn("UID_MISMATCH", out["unknown"])

    def test_offline_expired_credential_rejected(self):
        out = probe.offline_probe(now="2028-01-01T00:00:00Z")
        self.assertEqual(out["decision"], "STOP")
        self.assertIn("CREDENTIAL_EXPIRED", out["unknown"])

    def test_offline_missing_snapshot_rejected(self):
        with self.assertRaises(Exception):
            probe.offline_probe(Path("Z:/definitely/missing.json"), now=NOW)

    def test_sanitize_snapshot_strips_credentials_and_secret_details(self):
        snap = probe.sanitize_snapshot({"cluster_uid": UID, "api_server": "https://x", "secret_index": [{"keys": ["TOKEN"]}],
                                        "services": [{"namespace": "hh-test", "name": "s", "type": "ClusterIP", "clusterIP": "10.0.0.1"}]})
        self.assertNotIn("api_server", snap)
        self.assertNotIn("secret_index", snap)
        self.assertNotIn("clusterIP", snap["services"][0])
        self.assertEqual(snap["secret_count"], 1)

    def test_cert_helper_does_not_expose_key_or_config(self):
        fake = FakeRunner()
        expiry, err = probe.cert_expiry_from_kubeconfig(fake, "ignored-not-a-path")
        self.assertIsNone(expiry)
        self.assertEqual(err, "CLIENT_CERT_PARSE_FAILED")
        self.assertNotIn("not-a-real-cert", json.dumps({"expiry": expiry, "err": err}))


class OnlineTests(unittest.TestCase):
    def run_probe(self, runner, tmp, expected=UID, now=NOW):
        with unittest.mock.patch.object(probe, "cert_expiry_from_kubeconfig", return_value=("2027-10-09T14:15:51Z", None)):
            return probe.read_only_probe(tmp, tmp / "kubeconfig.yaml", expected, "hh-test", runner=runner, now=now)

    def test_read_only_valid_target_and_capabilities(self):
        r = FakeRunner()
        with tempfile.TemporaryDirectory() as td:
            tmp, kc = fake_handoff(Path(td))
            out = self.run_probe(r, tmp)
            self.assertEqual(out["decision"], "PASS")
            self.assertTrue(out["confirmed"]["online"])
            self.assertTrue(out["observed"]["target_match"])
            self.assertEqual(out["observed"]["version"], "v1.32.13")
            self.assertEqual(out["observed"]["nodes"][0]["capacity"]["cpu"], "8")
            self.assertEqual(out["observed"]["storage_classes"][0]["name"], "local-path")
            self.assertEqual(out["observed"]["ingress_classes"][0]["controller"], "k8s.io/ingress-nginx")
            self.assertTrue(out["observed"]["namespace_target_exists"])
            self.assertTrue(any(g["code"] == "IMAGE_DELIVERY_UNVERIFIED" for g in out["gaps"]))
            # 在线只执行读取/can-i，无写操作；不输出配置或 Secret 内容
            for call in r.calls:
                self.assertNotIn("create", [x for x in call if x == "create"] if "auth" not in call else [])
            dumped = json.dumps(out)
            for banned in (SECRET_SENTINEL, "https://", "api_server", "MYSQL_ROOT_PASSWORD", "DATABASE_URL", "token"):
                self.assertNotIn(banned, dumped)

    def test_uid_mismatch_snapshot_stops_without_api_calls(self):
        r = FakeRunner()
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td), uid="another-cluster")
            out = self.run_probe(r, tmp, expected=UID)
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("UID_MISMATCH", out["unknown"])
            self.assertEqual(r.calls, [])
            self.assertFalse(out["confirmed"]["online"])

    def test_uid_mismatch_online_stops_before_other_queries(self):
        r = FakeRunner(uid="different-online-uid")
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp)
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("UID_MISMATCH", out["unknown"])
            # 只允许身份查询，不得继续 API/节点/Secret 查询
            self.assertEqual(len(r.calls), 1)
            self.assertIn("namespaces" if False else "namespace", r.calls[0])

    def test_expired_credential_stops_before_api(self):
        r = FakeRunner()
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp, now="2028-01-01T00:00:00Z")
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("CREDENTIAL_EXPIRED", out["unknown"])
            self.assertFalse(any("/version" in c for c in r.calls))

    def test_api_unreachable_stops_without_fallback(self):
        r = FakeRunner(version_rc=1)
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp)
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("API_UNREACHABLE", out["unknown"])
            self.assertFalse(out["confirmed"]["online"])
            self.assertNotIn("https://", json.dumps(out))

    def test_missing_tool_stops_before_any_call(self):
        r = FakeRunner(available=False)
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp)
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("TOOL_MISSING", out["unknown"])
            self.assertEqual(r.calls, [])

    def test_missing_explicit_target_stops(self):
        r = FakeRunner()
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp, expected="")
            self.assertEqual(out["decision"], "STOP")
            self.assertIn("TARGET_MISSING", out["unknown"])
            self.assertEqual(r.calls, [])

    def test_cli_requires_explicit_online_targets(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = probe.main(["--read-only"])
        self.assertEqual(rc, 1)
        self.assertIn("TARGET_MISSING", buf.getvalue())

    def test_create_permission_flagged_as_readonly_gap_not_escalation(self):
        r = FakeRunner(create_allowed=True)
        with tempfile.TemporaryDirectory() as td:
            tmp, _ = fake_handoff(Path(td))
            out = self.run_probe(r, tmp)
            self.assertEqual(out["decision"], "PASS")
            self.assertIn("DEDICATED_READONLY_IDENTITY_UNVERIFIED", out["unknown"])
            self.assertFalse(any(c[:1] == ["create"] for c in r.calls))


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()