#!/usr/bin/env python3
"""RM11 BFF 会话/凭据持久化与未知结果对账：真实 IT-22 + JDBC 适配器/恢复/对账契约检查。"""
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
    session = (ROOT / "foundation/java/hh-auth-bff-starter/src/main/java/hh/hhauthbffstarter/application/BffSession.java").read_text(encoding="utf-8")
    expect("public static BffSession restore(" in session and "credentialRevision < 0" in session,
           "BffSession.restore validation missing")
    starter = (ROOT / "foundation/java/hh-auth-bff-starter/src/main/java/hh/hhauthbffstarter/application/BffStarter.java").read_text(encoding="utf-8")
    for token in ("sessions.save(session);", "PoolBindingDirectory", "POOL_BINDING_DENIED", "inflightRenewals"):
        expect(token in starter, f"BffStarter missing {token}")
    port = (ROOT / "platform/identity/integration/src/main/java/hh/integration/H09BffRenewalPort.java").read_text(encoding="utf-8")
    for token in ("CredentialVault", "savePending", "requestState", "H09_UNKNOWN_APPLIED_RELOGIN_REQUIRED",
                  "vault.remove(session.sessionId())", "refresh.logout("):
        expect(token in port, f"H09BffRenewalPort missing {token}")
    store = (ROOT / "platform/identity/integration/src/main/java/hh/integration/JdbcBffSessionStore.java").read_text(encoding="utf-8")
    for token in ("bff_session", "credential_revision < EXCLUDED.credential_revision", "BffSession.restore", "ON CONFLICT"):
        expect(token in store, f"JdbcBffSessionStore missing {token}")
    vault = (ROOT / "platform/identity/integration/src/main/java/hh/integration/JdbcCredentialVault.java").read_text(encoding="utf-8")
    for token in ("bff_credential_vault", "pending_request_id", "savePending", "clearPending"):
        expect(token in vault, f"JdbcCredentialVault missing {token}")
    migration = (ROOT / "platform/identity/integration/src/main/resources/db/migration/bff/V1__bff_state.sql").read_text(encoding="utf-8")
    for token in ("CREATE TABLE bff_session", "CREATE TABLE bff_credential_vault", "pending_request_id"):
        expect(token in migration, f"BFF migration missing {token}")
    test = (ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java").read_text(encoding="utf-8")
    for token in ("it22BffSessionAndVaultPersistAcrossRestartAndUnknownResultReconcilesSafely",
                  "injectLoseResponseAfterCommitOnce", "H09_UNKNOWN_RESULT", "H09_UNKNOWN_APPLIED_RELOGIN_REQUIRED"):
        expect(token in test, f"IT-22 coverage missing {token}")
    return {"sessionStore": "jdbc", "credentialVault": "jdbc", "unknownReconcile": "requestState"}


record("integration_it22_real_postgres", lambda: run_test_method("it22BffSessionAndVaultPersistAcrossRestartAndUnknownResultReconcilesSafely"))
record("jdbc_session_vault_and_unknown_reconcile_contract", static_contract)

ok = not errors and all(v["status"] == "passed" for v in cases.values())
print(json.dumps({"task": "RM11", "ok": ok, "groups": {"ALL": cases},
                  "total_passed": sum(1 for v in cases.values() if v["status"] == "passed"),
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
