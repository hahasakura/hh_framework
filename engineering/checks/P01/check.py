#!/usr/bin/env python3
"""P01 定义产品与身份契约本地复核：Java 契约测试 + identity.openapi.json 双端校验。"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT_JAVA = ROOT / "platform/identity/contracts/src/main/java/hh/contracts/api/IdentityContract.java"
OPENAPI_PATH = ROOT / "platform/identity/contracts/identity.openapi.json"
DOCS_OPENAPI = ROOT / "docs/03-系统架构/openapi.json"
SUREFIRE = ROOT / "platform/identity/contracts/target/surefire-reports/TEST-hh.contracts.api.IdentityContractTest.xml"
MWNW = ROOT / ("mvnw.cmd" if os.name == "nt" else "mvnw")

REQUIRED_GROUPS = ("AC01", "AC02", "AC03")
groups: dict[str, dict[str, dict]] = {g: {} for g in REQUIRED_GROUPS}
errors: list[str] = []


def record(group: str, case: str, ok: bool, detail=None):
    groups[group][case] = {"status": "passed" if ok else "failed", "detail": detail}
    if not ok:
        errors.append(f"{group}.{case}: {json.dumps(detail, ensure_ascii=False)[:400]}")


def check(group: str, case: str, fn):
    try:
        detail = fn()
        record(group, case, True, detail)
    except AssertionError as exc:
        record(group, case, False, {"error": str(exc)})
    except Exception as exc:  # pragma: no cover - 诊断字段
        record(group, case, False, {"error": f"{type(exc).__name__}: {exc}"})


def expect_raises(fn, message_part: str | None = None):
    try:
        fn()
    except Exception as exc:
        if message_part and message_part not in str(exc):
            raise AssertionError(f"expected error containing {message_part!r}, got {exc!r}") from exc
        return str(exc)
    raise AssertionError("expected rejection but call succeeded")


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)


# ---------- 轻量 JSON Schema 子集校验（避免新增依赖） ----------

def resolve_ref(doc: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise AssertionError(f"unsupported external ref: {ref}")
    cur = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[part]
    return cur


def validate_schema(doc: dict, schema: dict, value, path: str = "$") -> list[str]:
    out: list[str] = []
    if "$ref" in schema:
        return validate_schema(doc, resolve_ref(doc, schema["$ref"]), value, path)
    if "allOf" in schema:
        for sub in schema["allOf"]:
            out.extend(validate_schema(doc, sub, value, path))
    if "if" in schema and not validate_schema(doc, schema["if"], value, path):
        if "then" in schema:
            out.extend(validate_schema(doc, schema["then"], value, path))
    if "oneOf" in schema:
        ok = sum(1 for sub in schema["oneOf"] if not validate_schema(doc, sub, value, path))
        if ok != 1:
            out.append(f"{path}: oneOf matched {ok} branches")
    if "const" in schema and value != schema["const"]:
        out.append(f"{path}: expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: {value!r} not in enum {schema['enum']!r}")
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        ok = False
        for typ in types:
            if typ == "object" and isinstance(value, dict):
                ok = True
            elif typ == "array" and isinstance(value, list):
                ok = True
            elif typ == "string" and isinstance(value, str):
                ok = True
            elif typ == "integer" and isinstance(value, int) and not isinstance(value, bool):
                ok = True
            elif typ == "boolean" and isinstance(value, bool):
                ok = True
            elif typ == "null" and value is None:
                ok = True
        if not ok:
            out.append(f"{path}: expected type {types}, got {type(value).__name__}")
            return out
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append(f"{path}: minLength {schema['minLength']} violated")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append(f"{path}: maxLength {schema['maxLength']} violated")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            out.append(f"{path}: pattern {schema['pattern']} not matched")
        if schema.get("format") == "date-time":
            if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$", value):
                out.append(f"{path}: invalid date-time")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            out.append(f"{path}: minimum {schema['minimum']} violated")
        if "maximum" in schema and value > schema["maximum"]:
            out.append(f"{path}: maximum {schema['maximum']} violated")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append(f"{path}: minItems {schema['minItems']} violated")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(f"{path}: maxItems {schema['maxItems']} violated")
        if schema.get("uniqueItems"):
            seen = []
            for item in value:
                if item in seen:
                    out.append(f"{path}: duplicate item {item!r}")
                seen.append(item)
        if "items" in schema:
            for i, item in enumerate(value):
                out.extend(validate_schema(doc, schema["items"], item, f"{path}[{i}]"))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{path}: missing required {key}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                out.extend(validate_schema(doc, sub, value[key], f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    out.append(f"{path}: unknown property {key}")
    return out


def schema(doc: dict, name: str) -> dict:
    return doc["components"]["schemas"][name]


def expect_schema(doc: dict, name: str, value, ok: bool = True):
    errs = validate_schema(doc, schema(doc, name), value)
    if ok:
        expect(not errs, f"{name} sample rejected: {errs[:4]}")
    else:
        expect(bool(errs), f"{name} invalid sample unexpectedly accepted")


# ---------- 常量 ----------

EXPECTED_PROTOCOL = {
    "OI01": ("GET", "/.well-known/openid-configuration"),
    "OI02": ("GET", "/oauth2/jwks"),
    "OI03": ("GET", "/oauth2/authorize"),
    "OI04": ("POST", "/oauth2/token"),
    "OI05": ("GET", "/oauth2/userinfo"),
    "OI06": ("POST", "/oauth2/token"),
    "OI07": ("POST", "/oauth2/token"),
    "OI08": ("POST", "/oauth2/revoke"),
    "OI09": ("POST", "/oauth2/end-session"),
}
EXPECTED_COMMANDS = {
    "account.create", "account.bind_login", "account.change_status", "account.unlink_login",
    "credential.initialize", "credential.change_password", "credential.start_reset", "credential.confirm_reset",
    "factor.enroll", "factor.verify", "factor.replace", "session.revoke_all", "account.view_self",
}
EXPECTED_OWNERSHIP = {
    "app.*": "APP_IDENTITY_CENTER", "entry.*": "APP_IDENTITY_CENTER",
    "client.desired.*": "APP_IDENTITY_CENTER", "client.actual.*": "IAM_AUTH_MODULE",
    "pool.definition": "IAM_AUTH_MODULE", "pool.mapping.issuer": "APP_IDENTITY_CENTER",
    "pool.mapping.stable_external_id": "APP_IDENTITY_CENTER",
    "pool.mapping.trust_policy": "APP_IDENTITY_CENTER",
    "signing_key.*": "IAM_AUTH_MODULE", "token_family.*": "IAM_AUTH_MODULE",
    "sso_session.*": "IAM_AUTH_MODULE", "account.password": "IAM_AUTH_MODULE", "factor.*": "IAM_AUTH_MODULE",
    "tenant.*": "ORG_PERMISSION_CENTER", "member.*": "ORG_PERMISSION_CENTER",
    "assignment.*": "ORG_PERMISSION_CENTER", "role.*": "ORG_PERMISSION_CENTER",
    "grant.*": "ORG_PERMISSION_CENTER", "bff.session.*": "ENTRY_BFF",
    "bff.login_transaction.*": "ENTRY_BFF", "bff.token_handle.*": "ENTRY_BFF",
}
EXPECTED_FAILURES = {
    "INVALID_REQUEST", "NOT_FOUND", "CONFLICT", "DENIED", "UNSUPPORTED", "DRIFT_DETECTED",
    "REMOTE_UNAVAILABLE", "PARTIAL_FAILURE", "UNKNOWN_RESULT", "IDEMPOTENCY_CONFLICT", "DISABLE_REFUSED",
}
EXPECTED_AUDIT_TYPES = {
    "LOGIN_STARTED", "LOGIN_SUCCEEDED", "LOGIN_FAILED", "TOKEN_EXCHANGED", "TOKEN_REFRESHED",
    "TOKEN_REFRESH_REUSED", "LOGOUT_LOCAL", "LOGOUT_EXTENDED", "CONTEXT_CREATED",
    "CONFIG_DIFFED", "CONFIG_RECONCILED", "CONFIG_DISABLED", "PROVIDER_FAILURE",
}

SESSION = {
    "authorization_code_ttl_seconds": 300, "login_transaction_ttl_seconds": 600,
    "access_token_ttl_seconds": 900, "refresh_token_ttl_seconds": 86400,
    "idle_timeout_seconds": 1800, "absolute_timeout_seconds": 86400,
    "signing_key_rotation_seconds": 3600, "clock_skew_seconds": 60,
}


def client_sample(kind: str) -> dict:
    base = {
        "entry_id": "webA", "client_id": "c-webA", "env": "test", "kind": kind, "app_id": "A",
        "callbacks": ["https://a.example.invalid/callbacks"],
        "logout_uris": ["https://a.example.invalid/logout"],
        "audience": "hh-api", "scopes": ["openid"], "pool_ids": ["P"],
        "grants": ["authorization_code"], "pkce_methods": ["S256"],
        "secret_configured": True, "secret_ref": "vault://iam/c-webA",
        "allow_user_delegation": True, "session_policy": dict(SESSION), "version": 1,
    }
    if kind == "PUBLIC":
        base.update(secret_configured=False, secret_ref=None)
    elif kind == "SERVICE":
        base.update(pool_ids=[], grants=["client_credentials"], pkce_methods=[],
                    callbacks=[], logout_uris=[], allow_user_delegation=False)
    return base


def load_doc():
    return json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))


# ---------- Java 契约测试执行与解析 ----------

def run_java_tests() -> dict:
    env = dict(os.environ)
    logs = []
    commands = [
        [str(MWNW), "-B", "-q", "-N", "install"],
        [str(MWNW), "-B", "-q", "-f", "foundation/java/security-api/pom.xml", "install", "-DskipTests"],
        [str(MWNW), "-B", "-f", "platform/identity/contracts/pom.xml", "test"],
    ]
    for cmd in commands:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=240)
        logs.append((cmd, p.returncode, (p.stdout or "")[-1200:], (p.stderr or "")[-800:]))
        expect(p.returncode == 0, f"command failed rc={p.returncode}: {' '.join(cmd)} | {(p.stdout or '')[-700:]} {(p.stderr or '')[-400:]}")
    expect(SUREFIRE.is_file(), f"missing surefire report {SUREFIRE}")
    root = ET.parse(SUREFIRE).getroot()
    total = int(root.attrib.get("tests", "0"))
    failures = int(root.attrib.get("failures", "0"))
    errs = int(root.attrib.get("errors", "0"))
    skipped = int(root.attrib.get("skipped", "0"))
    expect(total > 0 and failures == 0 and errs == 0 and skipped == 0,
           f"java tests total={total} failures={failures} errors={errs} skipped={skipped}")
    cases = {}
    for tc in root.findall("testcase"):
        name = tc.attrib.get("name", "")
        status = "failed" if (tc.find("failure") is not None or tc.find("error") is not None) else "passed"
        if tc.find("skipped") is not None:
            status = "skipped"
        cases[name] = status
        group = name.split("_", 1)[0]
        expect(group in REQUIRED_GROUPS, f"unexpected test group for {name}")
        record(group, "java_" + name, status == "passed", {"surefire": status})
    return {"tests": total, "failures": failures, "cases": len(cases), "commands": [
        {"command": " ".join(c), "rc": rc, "tail": out[-300:], "err": err[-200:]} for c, rc, out, err in logs]}


# ---------- Python/OpenAPI 校验 ----------

def main() -> int:
    doc = load_doc()
    docs_openapi = json.loads(DOCS_OPENAPI.read_text(encoding="utf-8"))
    java_source = CONTRACT_JAVA.read_text(encoding="utf-8")

    try:
        java_summary = run_java_tests()
    except Exception as exc:
        record("AC01", "java_contract_tests_execute", False, {"error": str(exc)})
        java_summary = {"error": str(exc)}
    else:
        record("AC01", "java_contract_tests_execute", True, java_summary)
        ac02_java = [k for k in groups["AC02"] if k.startswith("java_AC02_")]
        record("AC02", "java_contract_tests_ac02_complete", bool(ac02_java), {"ac02Count": len(ac02_java)})
        record("AC03", "java_contract_tests_ac03_complete",
               any(k.startswith("java_AC03_") for k in groups["AC03"]), {"ac03Count": sum(1 for k in groups["AC03"] if k.startswith("java_AC03_"))})

    def ac01_openapi_31_and_paths():
        expect(doc.get("openapi") == "3.1.0", "openapi must be 3.1.0")
        expect(doc.get("info", {}).get("version") == "1.0.0", "info version")
        for path, method in (("/v1/auth/start", "get"), ("/v1/auth/callback", "get"),
                             ("/v1/contexts", "post"), ("/v1/apps/save", "post"),
                             ("/v1/bindings/sync", "post")):
            expect(path in doc["paths"] and method in doc["paths"][path], f"missing {method.upper()} {path}")
            expect(doc["paths"][path][method] == docs_openapi["paths"][path][method],
                   f"API operation diverges from canonical docs openapi: {path}")
        matrix = doc.get("x-hh-protocol-matrix", {})
        expect(set(matrix) == set(EXPECTED_PROTOCOL), "protocol matrix must cover OI01-OI09")
        for oid, (method, path) in EXPECTED_PROTOCOL.items():
            expect(matrix[oid]["method"] == method and matrix[oid]["path"] == path,
                   f"protocol matrix mismatch {oid}")
            expect(path in doc["paths"] and method.lower() in doc["paths"][path],
                   f"missing path/method for {oid}")
        token_op = doc["paths"]["/oauth2/token"]["post"]
        expect(token_op["operationId"] == "OI04", "token operationId")
        expect(set(token_op.get("x-hh-operation-ids", [])) == {"OI04", "OI06", "OI07"},
               "token operation must group OI04/OI06/OI07")
        return {"paths": len(doc["paths"]), "protocolMatrix": sorted(matrix)}

    check("AC01", "openapi_31_and_paths", ac01_openapi_31_and_paths)

    def ac01_discovery_jwks_samples():
        disc = doc["paths"]["/.well-known/openid-configuration"]["get"]["responses"]["200"]["content"]["application/json"]
        expect_schema(doc, "OidcDiscovery", disc["example"])
        expect(disc["example"]["code_challenge_methods_supported"] == ["S256"], "discovery must only advertise S256")
        expect(set(disc["example"]["grant_types_supported"]) == {"authorization_code", "refresh_token", "client_credentials"},
               "discovery grants must exclude implicit/password")
        expect(disc["example"]["response_types_supported"] == ["code"], "only code response type")
        jwks = doc["paths"]["/oauth2/jwks"]["get"]["responses"]["200"]["content"]["application/json"]
        expect_schema(doc, "Jwks", jwks["example"])
        for key in jwks["example"]["keys"]:
            expect("d" not in key and "p" not in key and "q" not in key, "JWKS must not leak private key material")
        expect("d" not in doc["components"]["schemas"]["Jwk"]["properties"], "Jwk schema must not define private fields")
        return {"issuer": disc["example"]["issuer"], "jwksKids": [k["kid"] for k in jwks["example"]["keys"]]}

    check("AC01", "openapi_discovery_and_jwks_samples", ac01_discovery_jwks_samples)

    def ac01_token_and_userinfo_samples():
        token = doc["paths"]["/oauth2/token"]["post"]
        req = {"grant_type": "authorization_code", "code": "one-use-code",
               "redirect_uri": "https://a.example.invalid/callbacks",
               "code_verifier": "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~"}
        expect_schema(doc, "OidcTokenRequest", req)
        expect_schema(doc, "OidcTokenRequest", {"grant_type": "refresh_token", "refresh_token": "sample-refresh-token-value"})
        expect_schema(doc, "OidcTokenRequest", {"grant_type": "client_credentials", "scope": "orders.read"})
        expect_schema(doc, "OidcTokenRequest", {"grant_type": "authorization_code", "code": "c", "redirect_uri": "https://a.example.invalid/cb"}, ok=False)
        expect_schema(doc, "OidcTokenRequest", {"grant_type": "implicit", "code": "c"}, ok=False)
        expect_schema(doc, "OidcTokenRequest", {"grant_type": "password", "username": "u", "password": "p"}, ok=False)
        resp = token["responses"]["200"]["content"]["application/json"]
        expect_schema(doc, "OidcTokenResponse", resp["example"])
        expect("no-store" in json.dumps(token["responses"]["200"], ensure_ascii=False), "token response must be no-store")
        expect("private_key_jwt" in json.dumps(doc["components"]["securitySchemes"], ensure_ascii=False)
               or "clientCredentials" in doc["components"]["securitySchemes"], "client auth scheme required")
        expect(token.get("security") == [{"clientCredentials": []}], "token endpoint requires client auth")
        userinfo = doc["paths"]["/oauth2/userinfo"]["get"]
        expect(userinfo.get("security") == [{"bearer": []}], "userinfo requires bearer")
        expect_schema(doc, "OidcUserInfo", userinfo["responses"]["200"]["content"]["application/json"]["example"])
        return {"token": resp["example"]["token_type"], "userinfoBearer": True}

    check("AC01", "openapi_token_and_userinfo_samples", ac01_token_and_userinfo_samples)

    def ac01_api_mapping_samples():
        ctx_resp = doc["paths"]["/v1/contexts"]["post"]["responses"]["200"]["content"]["application/json"]
        expect_schema(doc, "ContextResponse", ctx_resp["example"])
        expect(ctx_resp["example"]["context_ref"] == "sample1", "API-011 example shape")
        start = doc["paths"]["/v1/auth/start"]["get"]
        expect("return_key" in [p["name"] for p in start["parameters"]], "API-004 return_key")
        expect(start["responses"]["303"]["headers"]["Location"]["example"].startswith("https://id.example.invalid/P"),
               "API-004 redirect to pool issuer")
        callback = doc["paths"]["/v1/auth/callback"]["get"]
        expect("code" in [p["name"] for p in callback["parameters"]] and
               "error" in [p["name"] for p in callback["parameters"]], "API-005 code/error")
        expect("Set-Cookie" in callback["responses"]["303"]["headers"], "API-005 BFF cookie on success only")
        apps = doc["paths"]["/v1/apps/save"]["post"]
        expect_schema(doc, "Client", client_sample("BFF"))
        expect_schema(doc, "Client", client_sample("PUBLIC"))
        expect_schema(doc, "Client", client_sample("SERVICE"))
        binding = doc["paths"]["/v1/bindings/sync"]["post"]["responses"]["200"]["content"]["application/json"]
        expect_schema(doc, "BindingSyncResponse", binding["example"])
        req_example = doc["paths"]["/v1/bindings/sync"]["post"]["requestBody"]["content"]["application/json"]["example"]
        expect_schema(doc, "BindingSyncRequest", req_example)
        expect(binding["example"]["status"] == "MATCHED", "binding example status")
        return {"context": ctx_resp["example"], "binding": binding["example"], "appsOp": apps["operationId"]}

    check("AC01", "openapi_api_mapping_samples", ac01_api_mapping_samples)

    def ac01_metadata_and_tables():
        expect(doc.get("x-hh-contract-version") == "1.0.0", "contract version")
        expect(doc.get("x-hh-audit-event-version") == "1.0", "audit event version")
        expect(set(doc.get("x-hh-client-kinds", [])) == {"BFF", "PUBLIC", "SERVICE"}, "client kinds")
        expect(set(doc.get("x-hh-account-commands", {})) == EXPECTED_COMMANDS, "account commands")
        expect(doc["x-hh-account-commands"]["account.create"]["version"] == "v1", "command version")
        expect(set(doc.get("x-hh-login-modes", {})) == {"DEFAULT", "THEME", "CUSTOM"}, "login modes")
        expect(all(v.get("credential_owner") == "IAM" and v.get("trusted_form") is True
                   and v.get("executable_script_allowed") is False
                   for v in doc["x-hh-login-modes"].values()), "login mode credential boundaries")
        expect(doc.get("x-hh-field-ownership") == EXPECTED_OWNERSHIP, "field ownership table")
        expect(set(doc.get("x-hh-auth-audit-event-types", [])) == EXPECTED_AUDIT_TYPES, "audit event types")
        port = doc.get("x-hh-provider-port", {})
        expect(port.get("actions") == ["create", "read", "diff", "disable", "reconcile"], "provider actions")
        expect(set(port.get("failure_classes", [])) == EXPECTED_FAILURES, "provider failure classes")
        expect(set(port.get("semantics", {})) == {"create", "read", "diff", "disable", "reconcile"},
               "provider semantics complete")
        expect(doc.get("x-hh-pool-rules", {}).get("mapping_key") == ["issuer", "sub"], "pool mapping key")
        expect(doc.get("x-hh-pool-rules", {}).get("contact_merge") == "FORBIDDEN", "contact merge forbidden")
        expect(doc.get("x-hh-pool-rules", {}).get("tenant_auto_pool") is False, "tenant auto pool false")
        expect(doc.get("x-hh-pool-rules", {}).get("pool_subject_key") == ["pool_id", "user_id"], "pool subject key")
        expect(set(doc.get("x-hh-pool-rules", {}).get("mapping_fields", [])) == {"issuer", "stable_external_id", "trust_policy"},
               "pool mapping fields")
        return {"contract": doc["x-hh-contract-version"], "audit": doc["x-hh-audit-event-version"],
                "ownership": len(EXPECTED_OWNERSHIP)}

    check("AC01", "openapi_metadata_and_tables", ac01_metadata_and_tables)

    def ac01_java_public_value_types():
        expect("public interface ProviderPort" in java_source, "ProviderPort missing")
        for method in ("create", "read", "diff", "disable", "reconcile"):
            expect(re.search(rf"\b{method}\s*\(", java_source), f"ProviderPort action missing: {method}")
        expect("record ClientPolicy(" in java_source and "record ClientPolicy(" in java_source,
               "value records missing")
        expect("public enum ErrorCode" in java_source and "ProviderFailureClass" in java_source,
               "typed errors missing")
        expect("AUTH_AUDIT_EVENT_VERSION" in java_source and "fieldOwnership()" in java_source,
               "audit/ownership contract missing")
        expect("import java.sql" not in java_source and "java.net.http" not in java_source,
               "P01 contract must not import DB/HTTP writes")
        return {"providerActions": 5, "sqlImport": False, "httpClientImport": False}

    check("AC01", "java_contract_value_types", ac01_java_public_value_types)

    def ac02_public_restrictions_schema():
        expect_schema(doc, "Client", client_sample("PUBLIC"))
        bad = client_sample("PUBLIC"); bad["secret_configured"] = True; bad["secret_ref"] = "vault://iam/leak"
        expect_schema(doc, "Client", bad, ok=False)
        bad2 = client_sample("PUBLIC"); bad2["grants"] = ["client_credentials"]; bad2["pkce_methods"] = []
        expect_schema(doc, "Client", bad2, ok=False)
        bad3 = client_sample("PUBLIC"); bad3["grants"] = ["authorization_code", "implicit"]
        expect_schema(doc, "Client", bad3, ok=False)
        bad4 = client_sample("BFF"); bad4["grants"] = ["authorization_code", "password"]
        expect_schema(doc, "Client", bad4, ok=False)
        expect_schema(doc, "Client", client_sample("BFF"))
        expect_schema(doc, "Client", client_sample("SERVICE"))
        bad5 = client_sample("SERVICE"); bad5["grants"] = ["authorization_code"]
        expect_schema(doc, "Client", bad5, ok=False)
        bad6 = client_sample("SERVICE"); bad6["pkce_methods"] = ["S256"]
        expect_schema(doc, "Client", bad6, ok=False)
        bad7 = client_sample("SERVICE"); bad7["callbacks"] = ["https://svc.example.invalid/cb"]
        expect_schema(doc, "Client", bad7, ok=False)
        bad8 = client_sample("SERVICE"); bad8["allow_user_delegation"] = True
        expect_schema(doc, "Client", bad8, ok=False)
        return {"publicSecret": "rejected", "publicClientCredentials": "rejected", "serviceRules": "enforced"}

    check("AC02", "openapi_public_bff_service_constraints", ac02_public_restrictions_schema)

    def ac02_pkce_schema():
        expect_schema(doc, "Client", client_sample("BFF"))
        for pkce in ([], ["plain"], ["none"], ["S256", "S256"]):
            bad = client_sample("BFF"); bad["pkce_methods"] = pkce
            expect_schema(doc, "Client", bad, ok=False)
        bad_key = client_sample("BFF"); bad_key["secret_configured"] = False; bad_key["secret_ref"] = None
        expect_schema(doc, "Client", bad_key, ok=False)
        bad_ref = client_sample("BFF"); bad_ref["secret_ref"] = "plain-secret-123"
        expect_schema(doc, "Client", bad_ref, ok=False)
        validate = {"plain": "rejected", "none": "rejected", "missing": "rejected", "S256": "required"}
        return validate

    check("AC02", "openapi_pkce_and_secret_ref", ac02_pkce_schema)

    def ac02_callbacks_exact_schema():
        for bad_uri in ("https://a.example.invalid/*", "http://a.example.invalid/callbacks",
                        "https://a.example.invalid/callbacks?x=1"):
            bad = client_sample("BFF"); bad["callbacks"] = [bad_uri]
            expect_schema(doc, "Client", bad, ok=False)
        bad_logout = client_sample("BFF"); bad_logout["logout_uris"] = ["https://a.example.invalid/*"]
        expect_schema(doc, "Client", bad_logout, ok=False)
        no_cb = client_sample("PUBLIC"); no_cb["callbacks"] = []
        expect_schema(doc, "Client", no_cb, ok=False)
        no_logout = client_sample("BFF"); no_logout["logout_uris"] = []
        expect_schema(doc, "Client", no_logout, ok=False)
        duplicate = client_sample("BFF"); duplicate["callbacks"] = ["https://a.example.invalid/callbacks"] * 2
        expect_schema(doc, "Client", duplicate, ok=False)
        rules = doc.get("x-hh-client-rules", {})
        expect("精确登记" in rules.get("CALLBACK_RULES", "") and "禁止通配" in rules.get("CALLBACK_RULES", ""),
               "callback rules must forbid wildcard and require exact env registration")
        return {"wildcard": "rejected", "http": "rejected", "query": "rejected", "duplicate": "rejected"}

    check("AC02", "openapi_callbacks_exact_registration", ac02_callbacks_exact_schema)

    def ac02_userinfo_and_token_errors():
        info = doc["paths"]["/oauth2/userinfo"]["get"]["responses"]
        expect("401" in info and "403" in info, "userinfo must define 401/403")
        token = doc["paths"]["/oauth2/token"]["post"]["responses"]
        expect("400" in token and "401" in token and "503" in token, "token failure responses")
        expect("invalid_grant" in json.dumps(token["400"], ensure_ascii=False) or
               "OidcError" in json.dumps(token["400"], ensure_ascii=False), "token error schema")
        authorize = doc["paths"]["/oauth2/authorize"]["get"]
        params = {p["name"]: p for p in authorize["parameters"]}
        expect(params["code_challenge_method"]["schema"]["enum"] == ["S256"], "authorize PKCE S256 only")
        expect(params["response_type"]["schema"]["enum"] == ["code"], "authorize code only")
        expect("plain" not in json.dumps(params), "authorize must reject plain")
        end = doc["paths"]["/oauth2/end-session"]["post"]
        expect({"cookie": []} in end.get("security", []), "end-session trusted session")
        expect(any(p["name"] == "X-CSRF-Token" for p in end["parameters"]), "end-session CSRF header")
        return {"authorize": "code+S256", "endSession": "cookie+csrf"}

    check("AC02", "openapi_protocol_auth_and_failure_semantics", ac02_userinfo_and_token_errors)

    def ac02_error_schema():
        err = schema(doc, "Error")
        sample = {"code": "INVALID_INPUT", "request_id": "req-1", "message": "操作未完成，请凭请求号核对", "retryable": False}
        expect_schema(doc, "Error", sample)
        expect_schema(doc, "Error", {**sample, "extra": 1}, ok=False)
        expect_schema(doc, "Error", {**sample, "code": "UNKNOWN_CODE"}, ok=False)
        expect_schema(doc, "ProviderError", {"failure_class": "DRIFT_DETECTED", "code": "DRIFT", "retryable": False, "request_id": "req-1"})
        expect_schema(doc, "ProviderError", {"failure_class": "NO_SUCH", "code": "DRIFT", "retryable": False, "request_id": "req-1"}, ok=False)
        return {"errorCodeUnknownRejected": True, "providerFailureTyped": len(EXPECTED_FAILURES)}

    check("AC02", "openapi_error_and_provider_failure", ac02_error_schema)

    def ac03_identity_and_pool_rules():
        ext = {"pool_id": "P", "issuer": "https://id.example.invalid/P", "sub": "sub-a",
               "user_id": "u-1234567890ab", "email": "same@example.invalid",
               "phone": "+8613800000000", "trust_policy_id": "tp-P"}
        expect_schema(doc, "ExternalIdentity", ext)
        ext2 = {**ext, "sub": "sub-b", "user_id": "u-abcdef123456"}
        expect_schema(doc, "ExternalIdentity", ext2)
        expect(ext["email"] == ext2["email"] and ext["phone"] == ext2["phone"], "same contact different identity fixture")
        expect(ext["user_id"] != ext2["user_id"], "same email must not force same user id")
        expect_schema(doc, "ExternalIdentity", {**ext, "unexpected": True}, ok=False)
        expect_schema(doc, "Pool", {"pool_id": "P", "issuer": "https://id.example.invalid/P",
                                    "trust_policy_id": "tp-P", "active": True})
        expect_schema(doc, "Pool", {"pool_id": "P", "issuer": "https://id.example.invalid/P?x=1",
                                    "trust_policy_id": "tp-P", "active": True}, ok=False)
        rules = doc["x-hh-pool-rules"]
        expect(rules["contact_merge"] == "FORBIDDEN", "contact merge forbidden")
        expect(rules["tenant_auto_pool"] is False, "tenant must not auto create pool")
        return {"sameEmailDistinctIdentity": True, "poolKey": rules["pool_subject_key"]}

    check("AC03", "openapi_identity_and_pool_rules", ac03_identity_and_pool_rules)

    def ac03_trusted_context_and_audit():
        user_ctx = {"request_id": "req-1", "trace_id": "trace-1", "app_id": "A", "entry_id": "webA",
                    "client_id": "c-webA", "issuer": "https://id.example.invalid/P", "pool_id": "P",
                    "user_id": "u-1234567890ab", "principal_kind": "USER", "tenant_id": "T1",
                    "member_id": "m-t1", "org_id": "dept-shared", "purpose": "labels",
                    "revision": 1, "context_ref": "ctx-1", "expires_at": "2026-12-31T00:05:00Z"}
        expect_schema(doc, "TrustedContext", user_ctx)
        missing = dict(user_ctx); missing.pop("member_id")
        expect_schema(doc, "TrustedContext", missing, ok=False)
        service_ctx = {"request_id": "req-2", "trace_id": "trace-2", "app_id": "A", "entry_id": "svc",
                       "client_id": "svc-client", "principal_kind": "SERVICE", "purpose": "config.reconcile",
                       "revision": 1, "context_ref": "ctx-2", "expires_at": "2026-12-31T00:05:00Z"}
        expect_schema(doc, "TrustedContext", service_ctx)
        event = {"version": "1.0", "event_type": "LOGIN_SUCCEEDED", "request_id": "req-1",
                 "actor_id": "u-1", "pool_id": "P", "outcome": "SUCCESS", "occurred_at": "2026-12-31T00:00:00Z"}
        expect_schema(doc, "AuthAuditEventV1", event)
        expect_schema(doc, "AuthAuditEventV1", {**event, "version": "2.0"}, ok=False)
        expect_schema(doc, "AuthAuditEventV1", {**event, "access_token": "leak"}, ok=False)
        expected_events = doc["x-hh-auth-audit-event-types"]
        expect(event["event_type"] in expected_events, "audit event type missing")
        return {"userContext": "validated", "serviceContext": "validated", "auditVersion": event["version"]}

    check("AC03", "openapi_trusted_context_and_audit", ac03_trusted_context_and_audit)

    def ac03_contract_source_consistency():
        # 双端样本核对：Java 契约中的枚举/路径/命令与 OpenAPI 扩展一致（源码级防漂移检查）
        for token in ("BFF", "PUBLIC", "SERVICE", "AUTHORIZATION_CODE", "CLIENT_CREDENTIALS",
                      "IMPLICIT", "PASSWORD", "S256", "PLAIN", "NONE", "DEFAULT", "THEME", "CUSTOM"):
            expect(token in java_source, f"java contract missing token {token}")
        for oid in EXPECTED_PROTOCOL:
            expect(oid in java_source, f"java contract missing protocol id {oid}")
        for cmd in EXPECTED_COMMANDS:
            expect(cmd in java_source, f"java contract missing command {cmd}")
        expect("AUTH_AUDIT_EVENT_VERSION = \"1.0\"" in java_source, "java audit version drift")
        expect("CONTRACT_VERSION = \"1.0.0\"" in java_source, "java contract version drift")
        return {"checkedTokens": True, "protocolIds": len(EXPECTED_PROTOCOL), "commands": len(EXPECTED_COMMANDS)}

    check("AC03", "java_openapi_contract_consistency", ac03_contract_source_consistency)

    total = sum(len(cases) for cases in groups.values())
    passed = sum(1 for cases in groups.values() for v in cases.values() if v["status"] == "passed")
    ok = not errors and passed == total and all(groups[g] for g in REQUIRED_GROUPS)
    out = {
        "task": "P01",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
        "summary": {"javaTests": java_summary},
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
