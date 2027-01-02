#!/usr/bin/env python3
"""R08 检查器：运行调用方重试与幂等夹具真实验证。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "engineering" / "fixtures" / "callers" / "retry.py"


def main():
    groups = {k: {} for k in ["AC01", "AC02", "AC03", "V3-B02", "EC332-R08-01", "EC332"]}
    errors = []
    if not FIXTURE.is_file():
        print(json.dumps({"task": "R08", "ok": False, "groups": groups, "total_passed": 0,
                          "total_cases": 0, "errors": ["missing retry.py"], "summary": "R08 0/0"},
                         ensure_ascii=False))
        return 1
    spec = importlib.util.spec_from_file_location("r08_retry", FIXTURE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mapping = {"TEST-074-AC01": "AC01", "TEST-074-AC02": "AC02", "TEST-074-AC03": "AC03"}
    passed_all = True
    for case in mod.self_test():
        group = next((g for prefix, g in mapping.items() if prefix in case["name"]), None)
        if group:
            groups[group][case["name"]] = {"status": "passed" if case["passed"] else "failed", "detail": "self_test"}
            passed_all = passed_all and bool(case["passed"])
    ctx = mod.Context("t1", "orders")
    offline_caller = mod.RetryCaller()
    def timeout_transport(scope, key, params):
        raise TimeoutError("offline")
    offline_decision = offline_caller.call("orders.write", "off1", {"x": 1}, ctx, "orders", timeout_transport)
    offline_ok = offline_decision.status == "NEEDS_VERIFY" and offline_decision.reason == "RESULT_UNKNOWN" \
        and offline_caller.send_count[("orders.write", "off1")] == 1
    stale_caller = mod.RetryCaller()
    stale_ok = stale_caller.apply_state("order:1", 5, "latest") and not stale_caller.apply_state("order:1", 3, "old") \
        and stale_caller.resource_versions["order:1"] == (5, "latest")
    restore_decision = offline_caller.query("orders.write", "off1", lambda s, k: {"restored": True})
    restore_again = offline_caller.query("orders.write", "off1", lambda s, k: {"restored": True})
    restore_ok = restore_decision.allowed and restore_decision.reason == "QUERY_CONFIRMED" \
        and restore_again.reused and offline_caller.send_count[("orders.write", "off1")] == 1 \
        and offline_caller.effect_count[("orders.write", "off1")] == 1
    groups["EC332-R08-01"]["offline"] = {"status": "passed" if offline_ok else "failed", "detail": "timeout marks unknown, no resend"}
    groups["EC332-R08-01"]["stale"] = {"status": "passed" if stale_ok else "failed", "detail": "old version does not overwrite"}
    groups["EC332-R08-01"]["restore"] = {"status": "passed" if restore_ok else "failed", "detail": "query restores once"}
    v3_ok = passed_all and offline_ok and stale_ok and restore_ok
    groups["V3-B02"]["V3-B02 same-scope-key-idempotent-retry-and-verify"] = {
        "status": "passed" if v3_ok else "failed", "detail": "retry/idempotency/out-of-order"}
    groups["EC332"]["EC332 callers offline-stale-restore"] = {
        "status": "passed" if offline_ok and stale_ok and restore_ok else "failed", "detail": "EC332-R08-01 scenarios"}
    total = sum(len(v) for v in groups.values())
    passed = sum(1 for g in groups.values() for x in g.values() if x["status"] == "passed")
    ok = total == 8 and passed == total and not errors
    print(json.dumps({"task": "R08", "ok": ok, "groups": groups, "total_passed": passed,
                      "total_cases": total, "errors": errors, "summary": f"R08 {passed}/{total}"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
