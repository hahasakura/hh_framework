#!/usr/bin/env python3
"""RM13 P15 应用与用户池绑定持久化及 BFF 生产装配：真实 IT-23 + 状态编码/乐观版本/生产适配检查。"""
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
    service = (ROOT / "platform/identity/pools/src/main/java/hh/pools/application/BindingService.java").read_text(encoding="utf-8")
    for token in ("BindingStateStore", "stateRevision", "private void persist()", "encodeState()", "decodeState(",
                  "clientPoolAllowed(", "public BindingService(AuthPort auth, ProviderPort provider, BindingStateStore stateStore)"):
        expect(token in service, f"BindingService missing {token}")
    store = (ROOT / "platform/identity/pools/src/main/java/hh/pools/application/JdbcPoolBindingStateStore.java").read_text(encoding="utf-8")
    for token in ("pool_binding_state", "WHERE id = 1 AND revision = ?", "revision = revision + 1", "VERSION_CONFLICT"):
        expect(token in store, f"JdbcPoolBindingStateStore missing {token}")
    migration = (ROOT / "platform/identity/pools/src/main/resources/db/migration/bindings/V1__pool_binding_state.sql").read_text(encoding="utf-8")
    expect("CREATE TABLE pool_binding_state" in migration and "revision bigint NOT NULL" in migration,
           "binding persistence migration missing")
    starter = (ROOT / "foundation/java/hh-auth-bff-starter/src/main/java/hh/hhauthbffstarter/application/BffStarter.java").read_text(encoding="utf-8")
    for token in ("interface PoolBindingDirectory", "bindingDirectory.clientPoolBound(", "POOL_BINDING_DENIED",
                  "PoolBindingDirectory.ALLOW_CONFIGURED"):
        expect(token in starter, f"BffStarter missing {token}")
    adapter = (ROOT / "platform/identity/integration/src/main/java/hh/integration/P15PoolBindingDirectory.java").read_text(encoding="utf-8")
    for token in ("implements BffStarter.PoolBindingDirectory", "bindings.clientPoolAllowed(", "clientPoolBound"):
        expect(token in adapter, f"P15PoolBindingDirectory missing {token}")
    test = (ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java").read_text(encoding="utf-8")
    for token in ("it23P15BindingStatePersistsAndBffProductionBindingDirectoryUsesFormalService",
                  "JdbcPoolBindingStateStore", "VERSION_CONFLICT", "P15PoolBindingDirectory"):
        expect(token in test, f"IT-23 coverage missing {token}")
    return {"persistence": "postgres optimistic revision", "bffBindingDirectory": "P15 formal service"}


record("integration_it23_real_postgres", lambda: run_test_method("it23P15BindingStatePersistsAndBffProductionBindingDirectoryUsesFormalService"))
record("p15_persistence_and_bff_production_binding_contract", static_contract)

ok = not errors and all(v["status"] == "passed" for v in cases.values())
print(json.dumps({"task": "RM13", "ok": ok, "groups": {"ALL": cases},
                  "total_passed": sum(1 for v in cases.values() if v["status"] == "passed"),
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
