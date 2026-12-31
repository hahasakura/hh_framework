#!/usr/bin/env python3
"""H07 签发身份和访问令牌并提供用户信息：真实 PostgreSQL 集成测试、独立客户端验签与源码约束复核。"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[3]
MODULE = "platform/identity/tokens"
TOKENS_JAVA = ROOT / MODULE / "src/main/java/hh/tokens/application/Tokens.java"
SIGNER_JAVA = ROOT / MODULE / "src/main/java/hh/tokens/application/RsaJwtSigner.java"
MIG_V1 = ROOT / MODULE / "src/main/resources/db/migration/tokens/V1__tokens.sql"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.tokens.application.TokensIntegrationTest.xml"
ENV_KEYS = [
    "HH_H07_MIGRATOR_JDBC_URL", "HH_H07_MIGRATOR_USER", "HH_H07_MIGRATOR_PASSWORD",
    "HH_H07_RUNTIME_JDBC_URL", "HH_H07_RUNTIME_USER", "HH_H07_RUNTIME_PASSWORD",
]
EXPECTED = {
    "ac01IndependentVerifierRejectsTamperedSignatureWrongKeyAndSubstitutes",
    "ac01AccessTokenCarriesTrustedPoolAndNoTenantClaim",
    "ac01ExpiryAudienceNonceAndSubjectConsistency",
    "ac02InvalidClientAndCodeRejectionsReturnNoPartialCredentials",
    "ac02SigningFailureReturnsNoPartialCredentials",
    "ac02OldCodeCannotReplayAndErrorsAndLogsRedacted",
    "ac03UnregisteredScopeClaimsNotReturned",
    "ac03DisabledSubjectOrDeadSessionCannotObtainNewTokens",
    "oi04TokenEndpointIssuesTokensAndSupportsBothClientAuthMethods",
    "oi04GrantAndParameterErrorMatrix",
    "oi05UserInfoScopeClaimsAndErrorStatuses",
    "oi05RevocationPortInvalidatesTokensAndIsIdempotent",
    "v3e03IndependentClientDiscoveryExchangeVerifyAndTenantIsolation",
}
REQUIRED = ("AC01", "AC02", "AC03", "V3-E03", "OI04", "OI05")
PREFIX_GROUP = {"ac01": "AC01", "ac02": "AC02", "ac03": "AC03", "oi04": "OI04", "oi05": "OI05", "v3e03": "V3-E03"}
groups: dict[str, dict[str, dict]] = {g: {} for g in REQUIRED}
errors: list[str] = []


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:500]}")


def check(group: str, case: str, fn):
    try:
        detail = fn()
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"})
    else:
        record(group, case, True, detail)


def _kubectl() -> str:
    for candidate in (os.environ.get("HH_KUBECTL"), r"C:\Users\mlike\.local\bin\kubectl.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    found = shutil.which("kubectl")
    if found:
        return found
    raise RuntimeError("kubectl unavailable for local K8s PostgreSQL")


def _decode_secret_url(kubectl: str, kubeconfig: str, name: str) -> str:
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    proc = subprocess.run([kubectl, "get", "secret", name, "-n", "hh-test", "-o", "json"],
                          capture_output=True, text=True, encoding="utf8", timeout=30, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"cannot read secret {name}")
    secret = json.loads(proc.stdout)
    return base64.b64decode(secret["data"]["DATABASE_URL"]).decode("utf8")


def _setup_k8s_env():
    kubeconfig = os.environ.get("KUBECONFIG")
    if not kubeconfig or not Path(kubeconfig).is_file():
        kubeconfig = r"E:\wp\ai_code\k8s_stu\k8s-credentials-handoff\kubeconfig.yaml"
    if not Path(kubeconfig).is_file():
        raise RuntimeError("K8s kubeconfig unavailable")
    kubectl = _kubectl()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig
    forward = subprocess.Popen([kubectl, "port-forward", "-n", "hh-test", "svc/postgres", f"{port}:5432"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + 20
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            if time.time() > deadline:
                forward.terminate()
                raise RuntimeError("postgres port-forward timeout")
            time.sleep(0.4)
    result = {}
    for prefix, secret_name in (("MIGRATOR", "hh-db-migrator"), ("RUNTIME", "hh-db-runtime")):
        parsed = urlparse(_decode_secret_url(kubectl, kubeconfig, secret_name))
        result[f"HH_H07_{prefix}_JDBC_URL"] = f"jdbc:postgresql://127.0.0.1:{port}{parsed.path}"
        result[f"HH_H07_{prefix}_USER"] = unquote(parsed.username or "")
        result[f"HH_H07_{prefix}_PASSWORD"] = unquote(parsed.password or "")
    return result, forward


def run_java_tests():
    env = os.environ.copy()
    forward = None
    logs = []
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    try:
        if not all(env.get(k) for k in ENV_KEYS):
            k8s_env, forward = _setup_k8s_env()
            env.update(k8s_env)
        env["HH_H07_ROOT"] = str(ROOT)
        wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        cmds = [
            [str(wrapper), "-B", "-q", "-N", "install"],
            [str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "verify"],
        ]
        if os.name == "nt":
            cmds = [["cmd", "/c", *c] for c in cmds]
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                                  encoding="utf8", errors="replace", timeout=900)
            logs.append({"command": " ".join(cmd), "rc": proc.returncode,
                         "tail": ((proc.stdout or "")[-2500:] + (proc.stderr or "")[-800:])})
            expect(proc.returncode == 0, f"command failed rc={proc.returncode}: {' '.join(cmd)} | {logs[-1]['tail']}")
        expect(SUREFIRE.is_file() and SUREFIRE.stat().st_mtime + 1.0 >= started, f"missing or stale surefire report {SUREFIRE}")
        root = ET.parse(SUREFIRE).getroot()
        total = int(root.attrib.get("tests", "0"))
        failures = int(root.attrib.get("failures", "0"))
        errors_count = int(root.attrib.get("errors", "0"))
        skipped = int(root.attrib.get("skipped", "0"))
        expect(total == len(EXPECTED) and failures == 0 and errors_count == 0 and skipped == 0,
               f"java tests total={total} failures={failures} errors={errors_count} skipped={skipped}")
        cases = {}
        for tc in root.findall("testcase"):
            name = tc.attrib.get("name", "").split("(")[0]
            failed = tc.find("failure") is not None or tc.find("error") is not None or tc.find("skipped") is not None
            cases[name] = "failed" if failed else "passed"
        missing = sorted(EXPECTED - set(cases))
        failed = sorted(n for n in EXPECTED if cases.get(n) != "passed")
        expect(not missing and not failed, f"coverage missing={missing} failed={failed}")
        return {"tests": total, "cases": cases, "logs": logs}
    finally:
        if forward is not None:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except Exception:
                forward.kill()


def main() -> int:
    src = TOKENS_JAVA.read_text(encoding="utf-8")
    signer_src = SIGNER_JAVA.read_text(encoding="utf-8")
    v1 = MIG_V1.read_text(encoding="utf-8") if MIG_V1.is_file() else ""

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("OI04", "java_real_database_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("OI04", "java_real_database_tests_execute", True,
               {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            prefix = re.match(r"^([a-z0-9]+)", name).group(1)
            group = PREFIX_GROUP[prefix]
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    def ac01_crypto_types_nonce_audience_expiry():
        for token in ("RS256", "at+jwt", "token_use", "nonce", "aud",
                      "ID_TOKEN_TTL", "ACCESS_TOKEN_TTL", "signer.verify(raw)", "WRONG_TOKEN_TYPE",
                      "CLAIM_POOL", "AccessTokenPort", "SCOPE_ESCALATION", "DUPLICATE_ISSUE"):
            expect(token in src, f"Tokens.java missing {token}")
        v2_path = ROOT / MODULE / "src/main/resources/db/migration/tokens/V2__oauth_issue_ref.sql"
        v2 = v2_path.read_text(encoding="utf-8") if v2_path.is_file() else ""
        for token in ("ADD COLUMN issue_ref", "CREATE UNIQUE INDEX oauth_token_issue_ref_idx",
                      "WHERE issue_ref IS NOT NULL AND status = 'ACTIVE'"):
            expect(token in v2, f"V2 tokens migration missing {token}")
        for token in ("RS256", "SHA256withRSA", "id_token+jwt", "at+jwt", "publicJwk", "\"kid\"", "\"typ\""):
            expect(token in signer_src, f"RsaJwtSigner.java missing {token}")
        expect("Signature" in signer_src and "verify(" in signer_src, "independent verification primitive missing")
        return {"rs256": True, "typeHeaders": ["id_token+jwt", "at+jwt"], "ttlSeconds": [300, 600]}
    check("AC01", "source_rs256_type_separation_nonce_audience_and_expiry", ac01_crypto_types_nonce_audience_expiry)

    def ac02_no_partial_credentials_and_redaction():
        for token in ("SIGN_FAILED", "PERSIST_FAILED", "connection.rollback()", "error(401, \"invalid_client\")",
                      "error(400, \"invalid_grant\")", "\"Client authentication failed\"",
                      "MessageDigest.isEqual", "sha256Hex(token)", "token_hash"):
                expect(token in src, f"Tokens.java missing {token}")
        for forbidden in ("password", "client_secret", "code_verifier", "access_token"):
            expect(re.search(rf"(?<![a-z_]){forbidden}\s+text", v1, re.IGNORECASE) is None,
                   f"V1 must not store secret column: {forbidden}")
        expect("token_hash text NOT NULL CHECK (length(token_hash) = 64)" in v1, "token hash column required")
        expect("exception" not in src.split("private static String description(")[1].split("}")[0].lower(),
               "error descriptions must be static")
        return {"noPartial": True, "hashOnly": True, "genericErrors": True}
    check("AC02", "source_no_partial_credentials_atomic_persist_and_redaction",
          ac02_no_partial_credentials_and_redaction)

    def ac03_scope_filter_and_subject_session_check():
        for token in ("normalizeScope(grant.scope(), client.registeredScopes())", "SUBJECT_DISABLED", "SESSION_INVALID",
                      "SCOPE_TOKEN", "new TreeSet<>()", "copyClaim(body, profile, \"name\")",
                      "copyClaim(body, profile, \"email\")"):
            expect(token in src, f"Tokens.java missing {token}")
        expect("\"roles\"" not in src, "roles must never be issued or returned")
        expect("contains(\"openid\")" in src, "userinfo must require openid scope")
        return {"intersection": True, "subjectCheck": True, "rolesAbsent": True}
    check("AC03", "source_registered_scope_intersection_and_subject_session_gate",
          ac03_scope_filter_and_subject_session_check)

    def v3e03_discovery_jwks_and_tenant_isolation():
        for token in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri",
                      "id_token_signing_alg_values_supported", "code_challenge_methods_supported",
                      "client_secret_basic", "client_secret_post", "resource_audience", "publicJwk(poolId)"):
            expect(token in src, f"Tokens.java missing discovery field {token}")
        for token in ("byIssuer", "\"keys\"", "publicJwk", "\"n\"", "\"e\""):
            expect(token in signer_src or token in src, f"discovery/jwks token missing: {token}")
        jc = java_summary["cases"] if java_summary else {}
        needed = ["v3e03IndependentClientDiscoveryExchangeVerifyAndTenantIsolation",
                  "ac01IndependentVerifierRejectsTamperedSignatureWrongKeyAndSubstitutes",
                  "oi05UserInfoScopeClaimsAndErrorStatuses"]
        states = {name: jc.get(name) for name in needed}
        expect(all(v == "passed" for v in states.values()), f"V3-E03 derived cases failed: {states}")
        return {"discovery": True, "jwks": True, "derived": states}
    check("V3-E03", "independent_client_discovery_exchange_verify_and_isolation",
          v3e03_discovery_jwks_and_tenant_isolation)

    def oi04_endpoint_form_and_client_auth():
        for token in ("grant_type", "authorization_code", "redirect_uri", "code_verifier", "invalid_client",
                      "invalid_grant", "unsupported_grant_type", "invalid_request", "invalid_scope",
                      "Basic ", "client_secret", "Bearer", "expires_in", "id_token"):
            expect(token in src, f"Tokens.java missing token endpoint token {token}")
        jc = java_summary["cases"] if java_summary else {}
        needed = ["oi04TokenEndpointIssuesTokensAndSupportsBothClientAuthMethods",
                  "oi04GrantAndParameterErrorMatrix",
                  "ac02InvalidClientAndCodeRejectionsReturnNoPartialCredentials",
                  "ac02OldCodeCannotReplayAndErrorsAndLogsRedacted"]
        states = {name: jc.get(name) for name in needed}
        expect(all(v == "passed" for v in states.values()), f"OI04 derived cases failed: {states}")
        return {"form": True, "derived": states}
    check("OI04", "token_endpoint_form_auth_errors_and_state_diff_evidence",
          oi04_endpoint_form_and_client_auth)

    def oi05_userinfo_and_revocation():
        for token in ("Bearer ", "invalid_token", "insufficient_scope", "INSUFFICIENT_SCOPE", "TOKEN_REVOKED",
                      "TOKEN_EXPIRED", "AUDIENCE_MISMATCH", "CLAIMS_RETURNED", "public RevocationResult revoke",
                      "SUBJECT_CLIENT", "REVOKED"):
            expect(token in src, f"Tokens.java missing userinfo/revoke token {token}")
        jc = java_summary["cases"] if java_summary else {}
        needed = ["oi05UserInfoScopeClaimsAndErrorStatuses", "oi05RevocationPortInvalidatesTokensAndIsIdempotent",
                  "ac01ExpiryAudienceNonceAndSubjectConsistency"]
        states = {name: jc.get(name) for name in needed}
        expect(all(v == "passed" for v in states.values()), f"OI05 derived cases failed: {states}")
        return {"userinfo": True, "revocation": True, "derived": states}
    check("OI05", "userinfo_scope_claims_status_401_403_and_revocation_port", oi05_userinfo_and_revocation)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "H07", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
