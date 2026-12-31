#!/usr/bin/env python3
"""RM09 应用入口权威查询与生产装配：真实 IT-19 + 公开端口/适配器/网关约束检查。"""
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
    catalog = (ROOT / "platform/identity/catalog/src/main/java/hh/catalog/application/CatalogService.java").read_text(encoding="utf-8")
    for token in ("public EntryView lookupEntry(String entryId)", "ENTRY_AMBIGUOUS", "client_policy", "JOIN ", "a.enabled"):
        expect(token in catalog, f"CatalogService missing {token}")
    adapter = (ROOT / "platform/identity/integration/src/main/java/hh/integration/CatalogEntryDirectory.java").read_text(encoding="utf-8")
    for token in ("catalog.lookupEntry(entryId)", "!view.enabled()", 'new EntryView(view.entryId(), view.appId(), view.tenantId(), "-", "-")'):
        expect(token in adapter, f"CatalogEntryDirectory missing {token}")
    guard = (ROOT / "platform/gateway/src/main/java/hh/gateway/interfaces/RequestGuard.java").read_text(encoding="utf-8")
    for token in ('"-".equals(entry.memberId())', '"-".equals(entry.orgId())', "entryMemberMatches", "ENTRY_FORBIDDEN"):
        expect(token in guard, f"RequestGuard missing wildcard entry contract {token}")
    test = (ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java").read_text(encoding="utf-8")
    expect("it19CatalogEntryLookupPowersProductionGatewayAuthority" in test and "new CatalogEntryDirectory(catalog)" in test,
           "IT-19 production catalog adapter usage missing")
    return {"publicPort": "CatalogService.lookupEntry", "adapter": "CatalogEntryDirectory", "wildcardEntry": True}


record("integration_it19_real_postgres", lambda: run_test_method("it19CatalogEntryLookupPowersProductionGatewayAuthority"))
record("catalog_public_lookup_and_gateway_adapter_contract", static_contract)

ok = not errors and all(v["status"] == "passed" for v in cases.values())
print(json.dumps({"task": "RM09", "ok": ok, "groups": {"ALL": cases},
                  "total_passed": sum(1 for v in cases.values() if v["status"] == "passed"),
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
