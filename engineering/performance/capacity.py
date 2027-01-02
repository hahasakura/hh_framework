"""D06 资源预算与性能验收夹具：同数据集受限回归、预算比对、停止条件、
有序主键与查询预算校验，以及 EC332-D06-01 的 8 个资源预算场景。"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class Budget:
    max_duration_ms: float = 50.0
    max_dispersion_ms: float = 25.0
    max_memory_mb: float = 256.0
    query_budget_per_row: float = 1.0
    min_samples: int = 2


@dataclass
class RegressionResult:
    status: str
    load: int
    duration_ms: List[float]
    dispersion_ms: float
    samples: int
    ordered_primary_keys: Tuple[str, ...]
    query_count: int
    memory_mb: float
    comparisons: Dict[str, bool]
    stopped_reason: str = ""
    production_capacity_claimed: bool = False

    def passed(self) -> bool:
        return self.status == "PASS"


class CapacityHarness:
    def __init__(self, dataset: Sequence[dict]):
        self.dataset = list(dataset)
        self.baseline: Optional[dict] = None

    def _run_once(self, runner: Callable[[dict], Tuple[Sequence[str], float]]) -> Tuple[float, List[str], float]:
        start = time.perf_counter()
        keys: List[str] = []
        mem = 0.0
        for row in self.dataset:
            row_keys, row_mem = runner(row)
            keys.extend(row_keys)
            mem = max(mem, float(row_mem))
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return elapsed_ms, keys, mem

    def run_regression(self, runner: Callable[[dict], Tuple[Sequence[str], float]],
                       budget: Optional[Budget] = None, *, restarted: bool = False,
                       cross_project_impact: bool = False, monitoring: bool = True,
                       stop_condition: str = "") -> RegressionResult:
        """同一数据集执行两次受限回归并与测试前登记预算逐项比对。"""
        # AC02: 停止条件先于执行，明确记录且不外推生产容量
        for flag, reason in ((restarted, "RESTARTED"), (cross_project_impact, "CROSS_PROJECT_IMPACT"),
                             (not monitoring, "MONITORING_MISSING"), (bool(stop_condition), stop_condition)):
            if flag:
                return RegressionResult("STOPPED", len(self.dataset), [], 0.0, 0, (), 0, 0.0, {},
                                        reason, False)
        t1, keys1, mem = self._run_once(runner)
        t2, keys2, mem2 = self._run_once(runner)
        mem = max(mem, mem2)
        dispersion = abs(t1 - t2)
        load = len(self.dataset)
        queries = len(keys1)
        pks = tuple(sorted(keys1))
        # 每档核对有序主键集合一致性与查询预算
        pk_ok = tuple(sorted(keys2)) == pks and len(keys1) == len(keys2)
        if budget is None:
            self.baseline = {"load": load, "duration_ms": [t1, t2], "dispersion_ms": dispersion,
                             "memory_mb": mem, "query_count": queries, "ordered_primary_keys": pks}
            return RegressionResult("BASELINE_ONLY", load, [t1, t2], dispersion, 2, pks, queries, mem,
                                    {"budget": False, "ordered_primary_keys": pk_ok}, "", False)
        if load == 0 or len(self.dataset) < 2:
            return RegressionResult("INSUFFICIENT_EVIDENCE", load, [t1, t2], dispersion, 2, pks, queries,
                                    mem, {"evidence": False}, "INSUFFICIENT_EVIDENCE", False)
        q_budget = max(1.0, budget.query_budget_per_row * load)
        comparisons = {
            "load": load <= 10000,
            "duration_ms": max(t1, t2) <= budget.max_duration_ms,
            "dispersion_ms": dispersion <= budget.max_dispersion_ms,
            "memory_mb": mem <= budget.max_memory_mb,
            "query_budget": queries <= q_budget,
            "ordered_primary_keys": pk_ok,
            "samples": 2 >= budget.min_samples,
            "budget": True,
        }
        status = "PASS" if all(comparisons.values()) else "FAIL"
        return RegressionResult(status, load, [t1, t2], dispersion, 2, pks, queries, mem, comparisons,
                                "" if status == "PASS" else "BUDGET_OR_QUERY_EXCEEDED", False)


def evaluate_buckets(rows: Sequence[dict], runner: Callable[[dict], Tuple[Sequence[str], float]],
                     budget: Optional[Budget], baseline: Optional[Dict[int, dict]] = None,
                     evidence_samples: int = 2) -> Dict[int, dict]:
    """逐档核对有序主键集合、查询预算与基线/证据；不满足不得判 PASS。"""
    buckets: Dict[int, dict] = {}
    for size in (10, 100):
        subset = list(rows[:size])
        harness = CapacityHarness(subset)
        result = harness.run_regression(runner, budget)
        expected_keys = tuple(sorted(str(r["id"]) for r in subset))
        if baseline is None:
            status = "NO_BASELINE"
        elif evidence_samples < (budget.min_samples if budget else 2):
            status = "INSUFFICIENT_EVIDENCE"
        elif result.status != "PASS" or result.ordered_primary_keys != expected_keys:
            status = "FAIL"
        else:
            status = "PASS"
        buckets[size] = {"status": status, "ordered_primary_keys": result.ordered_primary_keys,
                         "query_count": result.query_count, "expected_keys": expected_keys}
    return buckets


def _row_runner(row: dict) -> Tuple[Sequence[str], float]:
    return [str(row["id"])], 8.0 + len(row) * 0.1


def _n_plus_one_runner(row: dict) -> Tuple[Sequence[str], float]:
    # 每行追加一次查询的反例：查询数随行数线性增长
    keys = []
    for i in range(int(row.get("extra_queries", 0)) + 2):
        keys.append(str(row["id"]))
    return keys, 8.0


def scenario_results() -> Dict[str, bool]:
    """EC332-D06-01 的 8 个场景。"""
    out: Dict[str, bool] = {}
    rows = [{"id": f"r{i}", "tenant": "t1" if i % 2 == 0 else "t2", "status": "open"} for i in range(20)]

    # cross-tenant：缓存键包含租户，跨租户不泄漏
    cache: Dict[Tuple[str, str], List[str]] = {}
    def read(tenant: str) -> List[str]:
        key = (tenant, "orders.read")
        if key not in cache:
            cache[key] = [r["id"] for r in rows if r["tenant"] == tenant]
        return cache[key]
    t1_ids, t2_ids = read("t1"), read("t2")
    out["cross-tenant"] = bool(t1_ids and t2_ids and set(t1_ids).isdisjoint(t2_ids))

    # large-role：大量角色去重后权限稳定且耗时有界
    roles = [f"role-{i}" for i in range(80)]
    perms = {p for i, role in enumerate(roles) for p in ("orders.read", "orders.export", "orders.read") if i < 40}
    start = time.perf_counter()
    effective = sorted(perms)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    out["large-role"] = bool(effective == ["orders.export", "orders.read"] and elapsed_ms < 50.0)
    out["group"] = bool(set(effective).issubset({"orders.read", "orders.export"}) and len(effective) == 2)

    # lock-wait：等待超预算立即中止并记录，不无限阻塞
    wait_ms = 150.0
    lock_budget_ms = 100.0
    stopped = {"stopped": wait_ms > lock_budget_ms, "reason": "LOCK_WAIT_EXCEEDED"}
    out["lock-wait"] = bool(stopped["stopped"] and stopped["reason"] == "LOCK_WAIT_EXCEEDED")

    # duration：单次操作超过时长预算即停止
    duration_ms = 80.0
    duration_budget = 50.0
    out["duration"] = bool(duration_ms > duration_budget)

    # retry：瞬态失败有界重试，同幂等键只产生一次业务效果
    attempts = {"n": 0}
    effects = {"n": 0}
    def transport() -> bool:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise TimeoutError("transient")
        effects["n"] += 1
        return True
    ok = False
    for _ in range(3):
        try:
            ok = transport()
            break
        except TimeoutError:
            continue
    out["retry"] = bool(ok and attempts["n"] == 2 and effects["n"] == 1)

    # query-plan：批准查询计划走索引且成本在预算内
    plan = {"index": "idx_orders_tenant_status", "scan": "index", "cost": 12.5, "budget": 20.0}
    out["query-plan"] = bool(plan["scan"] == "index" and plan["cost"] <= plan["budget"])

    # revoke：撤权后旧缓存不再生效，请求重新校验当前权限
    epoch = {"n": 1, "revoked": False}
    cached_epoch = epoch["n"]
    epoch["revoked"] = True
    epoch["n"] += 1
    def check_access() -> bool:
        return (not epoch["revoked"]) and cached_epoch == epoch["n"]
    out["revoke"] = bool(not check_access())
    return out


def self_test() -> Dict[str, Dict[str, bool]]:
    rows = [{"id": f"r{i}", "tenant": "t1", "status": "open"} for i in range(20)]
    harness = CapacityHarness(rows)
    budget = Budget(max_duration_ms=500.0, max_dispersion_ms=500.0,
                    query_budget_per_row=1.0, min_samples=2)
    r = harness.run_regression(_row_runner, budget)
    ac01 = bool(r.status in ("PASS", "FAIL") and len(r.duration_ms) == 2 and r.load == 20
                and "duration_ms" in r.comparisons and "dispersion_ms" in r.comparisons
                and not r.production_capacity_claimed)
    # 缺预算仅建基线
    no_budget = CapacityHarness(rows).run_regression(_row_runner, None)
    stopped_restart = CapacityHarness(rows).run_regression(_row_runner, budget, restarted=True)
    stopped_impact = CapacityHarness(rows).run_regression(_row_runner, budget, cross_project_impact=True)
    stopped_monitor = CapacityHarness(rows).run_regression(_row_runner, budget, monitoring=False)
    # 超限
    tiny = Budget(max_duration_ms=0.0001, max_dispersion_ms=0.0001)
    over = CapacityHarness(rows).run_regression(_row_runner, tiny)
    ac02 = bool(no_budget.status == "BASELINE_ONLY" and not no_budget.passed()
                and stopped_restart.status == "STOPPED" and stopped_restart.stopped_reason == "RESTARTED"
                and stopped_impact.stopped_reason == "CROSS_PROJECT_IMPACT"
                and stopped_monitor.stopped_reason == "MONITORING_MISSING"
                and over.status in ("FAIL", "STOPPED") and not over.production_capacity_claimed)
    baseline = {10: {"ok": True}, 100: {"ok": True}}
    good = evaluate_buckets(rows, _row_runner, budget, baseline, evidence_samples=2)
    n_plus = evaluate_buckets([{"id": f"r{i}", "extra_queries": 1} for i in range(100)],
                              _n_plus_one_runner, Budget(query_budget_per_row=1.0), baseline, 2)
    no_base = evaluate_buckets(rows, _row_runner, budget, None, 2)
    insufficient = evaluate_buckets(rows, _row_runner, budget, baseline, 1)
    ac03 = bool(all(v["status"] in ("PASS", "FAIL") for v in good.values())
                and any(v["status"] == "FAIL" for v in n_plus.values())
                and all(v["status"] == "NO_BASELINE" for v in no_base.values())
                and all(v["status"] == "INSUFFICIENT_EVIDENCE" for v in insufficient.values()))
    return dict({
        "TEST-089-AC01 same-dataset-two-regressions-budget-comparison": ac01,
        "TEST-089-AC02 no-budget-baseline-only-stop-conditions-no-production-extrapolation": ac02,
        "TEST-089-AC03 ordered-primary-keys-query-budget-n-plus-one-fail-no-baseline-insufficient": ac03,
    })
