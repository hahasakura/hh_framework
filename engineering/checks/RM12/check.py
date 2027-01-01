#!/usr/bin/env python3
"""RM12 刷新请求清理调度与权威时间注入：真实 IT-21 + 调度器/时间参数契约检查。"""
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
    scheduler = (ROOT / "platform/identity/refresh/src/main/java/hh/refresh/application/RequestRetentionScheduler.java").read_text(encoding="utf-8")
    for token in ("scheduleWithFixedDelay", "purgeExpiredRequests", "shutdownNow", "setDaemon(true)", "runOnce"):
        expect(token in scheduler, f"RequestRetentionScheduler missing {token}")
    authority = (ROOT / "platform/gateway/src/main/java/hh/gateway/state/GatewayAuthority.java").read_text(encoding="utf-8")
    expect("default List<MemberView> members(String poolId, String subject, Instant now)" in authority,
           "GatewayAuthority time-aware overload missing")
    cached = (ROOT / "platform/gateway/src/main/java/hh/gateway/state/CachedGatewayAuthority.java").read_text(encoding="utf-8")
    expect("source.members(poolId, subject, now)" in cached, "CachedGatewayAuthority must pass request time")
    directory = (ROOT / "platform/identity/integration/src/main/java/hh/integration/DirectoryMemberDirectory.java").read_text(encoding="utf-8")
    for token in ("members(String poolId, String subject, Instant now)", "Instant at = now == null ? Instant.now() : now",
                  "directory.assignmentsAt(tenant.tenantId(),", "member.memberId(), at))"):
        expect(token in directory, f"DirectoryMemberDirectory missing {token}")
    domain = (ROOT / "platform/identity/integration/src/main/java/hh/integration/DomainGatewayAuthority.java").read_text(encoding="utf-8")
    expect("directory.members(poolId, subject, now)" in domain and "members(String poolId, String subject, Instant now)" in domain,
           "DomainGatewayAuthority must forward request time")
    test = (ROOT / "platform/identity/integration/src/test/java/hh/integration/IdentityChainTest.java").read_text(encoding="utf-8")
    for token in ("it21RetentionSchedulerPurgesExpiredRequestsAndDirectoryUsesInjectedTime", "RequestRetentionScheduler",
                  "retain_until", "adapter.members(POOL_A, \"u21\", T0.plusSeconds(7200))"):
        expect(token in test, f"IT-21 coverage missing {token}")
    return {"scheduler": "daemon fixed-delay", "retentionPurge": True, "injectedTime": True}


record("integration_it21_real_postgres", lambda: run_test_method("it21RetentionSchedulerPurgesExpiredRequestsAndDirectoryUsesInjectedTime"))
record("retention_scheduler_and_request_time_contract", static_contract)

ok = not errors and all(v["status"] == "passed" for v in cases.values())
print(json.dumps({"task": "RM12", "ok": ok, "groups": {"ALL": cases},
                  "total_passed": sum(1 for v in cases.values() if v["status"] == "passed"),
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
