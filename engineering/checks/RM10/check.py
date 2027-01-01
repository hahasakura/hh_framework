#!/usr/bin/env python3
"""RM10 网关多用户池与多签发方装配：真实 IT-20 + 多池守卫/路由/隔离契约检查。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engineering/checks"))
from _it_runner import run_test_method  # noqa: E402

cases = {}
errors = []


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def record(name, fn):
    try:
        cases[name] = {"status": "passed", "detail": fn() or {}}
    except Exception as exc:  # noqa: BLE001
        cases[name] = {"status": "failed", "detail": {"error": f"{type(exc).__name__}: {exc}"[:1500]}}
        errors.append(name)


def static_contract():
    multi = (ROOT / "platform/gateway/src/main/java/hh/gateway/interfaces/MultiPoolRequestGuard.java").read_text(encoding="utf-8")
    for token in ("UNKNOWN_ISSUER", "POOL_MISMATCH", "route(token)",
                  "verifyAccessToken(token, now, requiredScope, expectedClientId)", "routeByPool", "runInContext",
                  "requireTrustedContext", "requestContext.remove()"):
        expect(token in multi, f"MultiPoolRequestGuard missing {token}")
    guard_src = (ROOT / "platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java").read_text(encoding="utf-8")
    expect("CONTEXT_FORBIDDEN" in guard_src, "single-pool guard cross-context rejection missing")
    assembly = (ROOT / "platform/identity/integration/src/main/java/hh/integration/IdentityAssembly.java").read_text(encoding="utf-8")
    expect("wireMultiPoolGuard" in assembly and "MultiPoolRequestGuard" in assembly, "IdentityAssembly multi-pool wiring missing")
    guard = (ROOT / "platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java").read_text(encoding="utf-8")
    expect('issuer.equals(text(payload, "iss"))' in guard and 'resourceAudience.equals(text(payload, "aud"))' in guard,
           "single-pool guard must keep issuer/audience verification")
    test = (ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java").read_text(encoding="utf-8")
    for token in ("it20MultiPoolGatewayRoutesRealPoolTokensAndIsolatesContext", "wireMultiPoolGuard", "UNKNOWN_ISSUER",
                  "CONTEXT_FORBIDDEN", "KEY_UNVERIFIABLE"):
        expect(token in test, f"IT-20 coverage missing {token}")
    return {"router": "issuer->pool guard", "sharedStore": True, "crossPoolDenied": True}


record("integration_it20_real_dual_pool_postgres", lambda: run_test_method("it20MultiPoolGatewayRoutesRealPoolTokensAndIsolatesContext"))
record("multi_pool_guard_and_assembly_contract", static_contract)

ok = not errors and all(v["status"] == "passed" for v in cases.values())
print(json.dumps({"task": "RM10", "ok": ok, "groups": {"ALL": cases},
                  "total_passed": sum(1 for v in cases.values() if v["status"] == "passed"),
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
