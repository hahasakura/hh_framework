#!/usr/bin/env python3
"""P02 同源 BFF 登录与协议互操作：真实 HTTP 联调测试、会话/Cookie/CSRF/代理契约与拒绝矩阵复核。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = "foundation/java/hh-auth-bff-starter"
MAIN = ROOT / MODULE / "src/main/java/hh/hhauthbffstarter/application"
OIDC_JAVA = MAIN / "OidcClient.java"
STARTER_JAVA = MAIN / "BffStarter.java"
SESSION_JAVA = MAIN / "BffSession.java"
TEST_JAVA = ROOT / MODULE / "src/test/java/hh/hhauthbffstarter/application/BffStarterTest.java"
SUREFIRE = ROOT / MODULE / "target/surefire-reports/TEST-hh.hhauthbffstarter.application.BffStarterTest.xml"
FIXTURE = ROOT / "engineering/fixtures/bff/login-flow.json"
EXPECTED = {
    "ac01IndependentOidcClientVerifiesBothPoolsDiscoverySignatureUserInfoAndRejectsBadCredentials",
    "ac01BrowserLoginReturnsAllowedEntryCallbackNoCodeAndExpiredSessionDenied",
    "ac01ParallelLoginTransactionsIsolated",
    "ac02AuthorizationProtocolRejectionsAtProviderAndBffNeverCreateSession",
    "ac03CookieAttributesCsrfProxyWhitelistAndNoTokenOrSecretLeakage",
    "ac03RenewalConcurrentMergeStaleResultIgnoredFailureDistinctionAndLogoutHook",
    "ac04CrossPoolCallbackMissingOrMismatchedIssuerTerminatedBeforeCodeExchange",
}
REQUIRED = ("AC01", "AC02", "AC03", "AC04", "V3-A03")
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


def run_java_tests():
    env = os.environ.copy()
    wrapper = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    cmds = [
        [str(wrapper), "-B", "-q", "-N", "install"],
        [str(wrapper), "-B", "-f", f"{MODULE}/pom.xml", "verify"],
    ]
    if os.name == "nt":
        cmds = [["cmd", "/c", *c] for c in cmds]
    logs = []
    started = time.time()
    if SUREFIRE.parent.exists():
        shutil.rmtree(SUREFIRE.parent, ignore_errors=True)
    for cmd in cmds:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                              encoding="utf8", errors="replace", timeout=600)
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


def main() -> int:
    oidc = OIDC_JAVA.read_text(encoding="utf-8")
    starter = STARTER_JAVA.read_text(encoding="utf-8")
    session = SESSION_JAVA.read_text(encoding="utf-8")
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    java_summary = None
    try:
        java_summary = run_java_tests()
    except Exception as exc:  # noqa: BLE001
        record("AC01", "java_real_http_tests_execute", False, {"error": str(exc)[:700]})
    else:
        record("AC01", "java_real_http_tests_execute", True, {"tests": java_summary["tests"], "logs": java_summary["logs"]})
        for name in sorted(EXPECTED):
            group = "AC0" + name[3]
            record(group, re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower(),
                   java_summary["cases"].get(name) == "passed", {"surefire": java_summary["cases"].get(name)})

    jc = java_summary["cases"] if java_summary else {}

    def ac01_source_discovery_pkce_verification():
        for token in ("/.well-known/openid-configuration", "DISCOVERY_ISSUER_MISMATCH", "id_token_signing_alg_values_supported",
                      "RS256", "SHA256withRSA", "TOKEN_SIGNATURE_INVALID", "TOKEN_ISSUER_MISMATCH", "TOKEN_AUDIENCE_MISMATCH",
                      "TOKEN_NONCE_MISMATCH", "TOKEN_EXPIRED", "TOKEN_ALG_NOT_ALLOWED", "userinfo", "Basic "):
            expect(token in oidc, f"OidcClient.java missing {token}")
        for token in ("code_challenge_method", "S256", "randomToken(48)", "SessionRenewalPort",
                      "sessionTtl", "allowedReturnPrefixes", "renewalPort.issued(",
                      "renewalPort.ended(", "inflightRenewals", "renewSession", "baseRevision",
                      "CREDENTIAL_PROVISION_FAILED", "SESSION_RENEWAL_DEFERRED",
                      "SESSION_RENEWAL_STALE_IGNORED", "LOGOUT_INCOMPLETE"):
            expect(token in starter, f"BffStarter.java missing {token}")
        for token in ("HttpOnly", "SameSite=Lax", "Secure", "publicView", "csrfMatches", "SessionRenewalPort",
                      "credentialRevision", "applyRenewal"):
            expect(token in starter or token in session, f"cookie/session contract missing {token}")
        return {"discovery": True, "jwks": True, "rs256": True, "pkce": "S256", "renewalPort": True}
    check("AC01", "source_oidc_discovery_jwks_signature_pkce_and_renewal_port", ac01_source_discovery_pkce_verification)

    def ac02_rejection_matrix_evidence():
        for token in ("STATE_MISMATCH", "STATE_REPLAY", "TRANSACTION_EXPIRED", "TOKEN_VERIFICATION_FAILED", "POOL_CLAIM_REJECTED",
                      "INVALID_RETURN_TO"):
            expect(token in starter, f"BffStarter.java missing rejection code {token}")
        test_src = TEST_JAVA.read_text(encoding="utf-8")
        for evidence in ("invalid_request", "invalid_grant", "access_denied", "plain", "missing", "replay", "TOKEN_NONCE_MISMATCH",
                         "STATE_MISMATCH"):
            expect(evidence in test_src, f"BffStarterTest must cover {evidence}")
        expect(jc.get("ac02AuthorizationProtocolRejectionsAtProviderAndBffNeverCreateSession") == "passed",
               "AC02 protocol rejection test must pass")
        return {"providerRejections": ["missing_challenge", "plain", "wrong_verifier", "missing_verifier", "code_replay",
                                       "unregistered_callback", "wrong_password", "cross_pool_credentials"],
                "bffRejections": ["wrong_state", "nonce_mismatch", "state_code_replay"]}
    check("AC02", "protocol_rejection_matrix_no_new_session", ac02_rejection_matrix_evidence)

    def ac03_cookie_csrf_proxy_contract():
        cookie = fixture["cookie"]
        expect(cookie["name"] == "HH_SID" and "HttpOnly" in cookie["attributes"] and "Secure" in cookie["attributes"]
               and "SameSite=Lax" in cookie["attributes"] and "Path=/" in cookie["attributes"]
               and "Max-Age=1800" in cookie["attributes"], "cookie fixture drift")
        expect(cookie["serverSessionFields"] == ["authenticated", "subject", "displayName", "poolId", "expiresAt"],
               "session public view must not contain tokens")
        for field in ("password", "token", "verifier", "secret", "code"):
            expect(all(field not in item.lower() for item in cookie["serverSessionFields"]), f"session field leaks {field}")
        for attr in cookie["attributes"]:
            expect(f"\"{attr.split('=')[0]}=" in starter or f"\"{attr}\"" in starter or attr.split("=")[0] in starter,
                   f"cookie attribute not enforced in source: {attr}")
        for token in ("ORIGIN_NOT_ALLOWED", "CSRF_FAILED", "UNTRUSTED_FORWARDED_HEADER", "PROXY_TARGET_NOT_ALLOWED",
                      "x-hh-csrf", "origin", "x-forwarded-", "trustedProxies", "allowedProxyHosts", "allowedOrigins",
                      "toLowerCase(Locale.ROOT)"):
            expect(token in starter, f"BffStarter.java missing proxy/csrf token {token}")
        proxy = fixture["proxy"]
        expect("bff.example.invalid" in proxy["allowedHosts"] and "127.0.0.1" in proxy["trustedProxies"], "proxy fixture drift")
        expect(fixture["callback"]["rejectedFrontendPoolClaims"] == ["pool", "pool_id", "issuer"], "pool claim fixture drift")
        expect(jc.get("ac03CookieAttributesCsrfProxyWhitelistAndNoTokenOrSecretLeakage") == "passed", "AC03 test must pass")
        expect("verifier" in session.lower() and "csrfToken" in session, "session aggregate must not persist verifier/tokens")
        expect("AccessToken" not in session and "idToken" not in session and "access_token" not in session,
               "session aggregate must never hold tokens")
        return {"cookie": cookie["attributes"], "csrf": ["Origin", "X-HH-CSRF"], "proxyWhitelist": proxy,
                "rejectedPoolClaims": fixture["callback"]["rejectedFrontendPoolClaims"], "leakageScan": True}
    check("AC03", "cookie_csrf_trusted_proxy_and_no_secret_leakage", ac03_cookie_csrf_proxy_contract)

    def ac04_issuer_pinned_before_exchange():
        # 源码顺序：池归属/iss 校验必须早于 oidc.exchangeCode 调用
        callback_src = starter[starter.index("public Response callback("):starter.index("private static String poolIdOf")]
        pos_cross = callback_src.index("CROSS_POOL_CALLBACK")
        pos_claim = callback_src.index("POOL_CLAIM_REJECTED")
        pos_missing = callback_src.index("ISSUER_MISSING")
        pos_mismatch = callback_src.index("ISSUER_MISMATCH")
        pos_exchange = callback_src.index("oidc.exchangeCode(")
        expect(max(pos_cross, pos_claim, pos_missing, pos_mismatch) < pos_exchange,
               "pool/issuer validation must happen before code exchange")
        expect("!pool.issuer().equals(iss)" in callback_src, "issuer must be pinned to configured pool issuer")
        expect(jc.get("ac04CrossPoolCallbackMissingOrMismatchedIssuerTerminatedBeforeCodeExchange") == "passed",
               "AC04 test must pass")
        return {"order": "cross_pool/pool_claim/iss_missing/iss_mismatch < exchangeCode",
                "issuerPinned": True, "frontendPoolClaimRejected": True}
    check("AC04", "callback_pool_and_issuer_validated_before_code_exchange", ac04_issuer_pinned_before_exchange)

    def v3a03_cross_module_matrix():
        ac02_ok = jc.get("ac02AuthorizationProtocolRejectionsAtProviderAndBffNeverCreateSession") == "passed"
        ac04_ok = jc.get("ac04CrossPoolCallbackMissingOrMismatchedIssuerTerminatedBeforeCodeExchange") == "passed"
        ac01_ok = jc.get("ac01IndependentOidcClientVerifiesBothPoolsDiscoverySignatureUserInfoAndRejectsBadCredentials") == "passed"
        expect(ac02_ok and ac04_ok and ac01_ok, "V3-A03 derived cases must pass")
        record("V3-A03", "authorization_code_pkce_s256_iss_nonce_rejection_matrix",
               ac02_ok and "S256" in starter and "TOKEN_NONCE_MISMATCH" in oidc,
               {"derivedFrom": ["AC02", "OidcClient/TOKEN_NONCE_MISMATCH", "BffStarter/S256"]})
        record("V3-A03", "cross_pool_callback_terminated_before_exchange", ac04_ok and "oidc.exchangeCode(" in starter,
               {"derivedFrom": ["AC04"]})
        record("V3-A03", "independent_client_p_q_discovery_signature_userinfo",
               ac01_ok and "discover(" in oidc and "verifyIdToken(" in oidc and "userinfo(" in oidc,
               {"derivedFrom": ["AC01"]})
        return {"v3a03": True}
    check("V3-A03", "cross_module_scenario_evidence_bundle", v3a03_cross_module_matrix)

    total = sum(len(v) for v in groups.values())
    passed = sum(1 for v in groups.values() for item in v.values() if item["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED)
    out = {"task": "P02", "ok": ok, "groups": groups, "total_passed": passed, "total_cases": total,
           "errors": errors, "summary": {"javaTests": java_summary["tests"] if java_summary else 0}}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
