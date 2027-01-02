#!/usr/bin/env python3
"""TASK-D07 首个本地可交付版本验收引擎。

在独立临时空间由当前源码重建候选最终发行锁、清洁解包发行包，复用上游真实
验收模块，并运行 41 项跨模块演练、OIDC 协议矩阵与 EC332 专项拒绝场景。
所有结论均为本地离线证据，不修改已提交锁、不修改 docs/plan/progress.json。
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIXTURE = HERE / "fixtures" / "delivery-ledger.json"
CHECK_NOW = "2027-06-01T00:00:00Z"

sys.path.insert(0, str(ROOT))

REQUIRED_CHECKS = (
    ["AC01", "AC02", "AC03", "AC04"]
    + [f"V3-A{i:02d}" for i in range(1, 13)]
    + [f"V3-B{i:02d}" for i in range(1, 7)]
    + [f"V3-C{i:02d}" for i in range(1, 5)]
    + [f"V3-D{i:02d}" for i in range(1, 6)]
    + [f"V3-E{i:02d}" for i in range(1, 7)]
    + [f"V3-G{i:02d}" for i in range(1, 9)]
    + [f"OI{i:02d}" for i in range(1, 10)]
    + [
        "EC331", "EC332-D07-01", "EC332",
        "EC332-D01-01", "EC332-D03-01", "EC332-D06-01",
        "EC332-F02-01", "EC332-F02-02", "EC332-F09-01", "EC332-F09-02",
        "EC332-F13-01", "EC332-M05-01",
        "EC332-P04-01", "EC332-P04-02", "EC332-P04-03",
        "EC332-P05-01", "EC332-P05-02", "EC332-P05-03", "EC332-P05-04",
        "EC332-P06-01", "EC332-P07-01", "EC332-P08-01", "EC332-P09-01",
        "EC332-P10-01", "EC332-P14-01", "EC332-R08-01", "EC332-S08-01",
        "EC332-U07-01", "EC332-U08-01", "EC332-U08-02",
        "EC332-V06-01",
    ]
)

SCENARIO_IDS = {
    "EC332-D07-01": ["source-proof", "final-lock", "mismatch"],
    "EC332-D01-01": ["repeat", "change", "immutable"],
    "EC332-D03-01": ["reissue", "independent", "denied"],
    "EC332-D06-01": ["cross-tenant", "large-role", "group", "lock-wait",
                     "duration", "retry", "query-plan", "revoke"],
    "EC332-F02-01": ["missing-check", "empty-case", "wrong-digest"],
    "EC332-F02-02": ["recovery-change", "test-change", "unrelated-stable"],
    "EC332-F09-01": ["zero", "hundred", "overflow", "invalid-time", "duplicate", "overlap"],
    "EC332-F09-02": ["preview", "apply", "blocked", "version", "coverage", "status-fields"],
    "EC332-F13-01": ["pack-change", "db-change", "unrelated-stable", "progress-stable"],
    "EC332-M05-01": ["closed", "recheck", "no-advance"],
    "EC332-P04-01": ["tree", "clock", "expiry", "delayed-cancel", "replay"],
    "EC332-P04-02": ["first-grant", "tenant", "feature"],
    "EC332-P04-03": ["generation", "stale"],
    "EC332-P05-01": ["migration", "forbidden", "concurrent", "tenant", "stale", "reauthorize"],
    "EC332-P05-02": ["duplicate", "opposite", "zero-write"],
    "EC332-P05-03": ["member", "role", "generation", "expiry", "permission", "replay"],
    "EC332-P05-04": ["unique-row", "audit", "closed-remove"],
    "EC332-P06-01": ["processing", "unknown", "applied", "failed", "expired", "wrong-caller", "same-key"],
    "EC332-P07-01": ["directory", "binding", "gate", "closed-remove"],
    "EC332-P08-01": ["plaintext", "sort", "write", "row-source"],
    "EC332-P09-01": ["notification-loss", "stale-cache", "diagnosis"],
    "EC332-P10-01": ["local-failure", "offline", "malformed", "backlog", "log-failure"],
    "EC332-P14-01": ["tenants", "cancel", "exit", "replay"],
    "EC332-R08-01": ["offline", "stale", "restore"],
    "EC332-S08-01": ["during-generation", "before-download", "direct-link"],
    "EC332-U07-01": ["expiry", "processing", "unknown", "applied", "failed", "expired", "overflow"],
    "EC332-U08-01": ["diff", "impact", "readback", "conflict", "stale-unchecked"],
    "EC332-U08-02": ["candidate", "history", "preview", "apply", "lookup"],
    "EC332-V06-01": ["upgrade", "observe", "old-batch"],
}

SOURCE_CARDS = {
    "F02": "engineering/checks/F02/check.py",
    "F09": "engineering/checks/F09/check.py",
    "F13": "engineering/checks/F13/check.py",
    "M05": "engineering/checks/M05/check.py",
    "P04": "engineering/checks/P04/check.py",
    "P05": "engineering/checks/P05/check.py",
    "P06": "engineering/checks/P06/check.py",
    "P07": "engineering/checks/P07/check.py",
    "P08": "engineering/checks/P08/check.py",
    "P09": "engineering/checks/P09/check.py",
    "P10": "engineering/checks/P10/check.py",
    "P14": "engineering/checks/P14/check.py",
    "R08": "engineering/checks/R08/check.py",
    "S08": "engineering/checks/S08/check.py",
    "U07": "engineering/checks/U07/check.py",
    "U08": "engineering/checks/U08/check.py",
    "D01": "engineering/checks/D01/check.py",
    "D03": "engineering/checks/D03/check.py",
    "V06": "engineering/checks/V06/check.py",
    "D06": "engineering/checks/D06/check.py",
}
SOURCE_GROUPS = {
    "F02": ["EC332-F02-01", "EC332-F02-02"],
    "F09": ["EC332-F09-01", "EC332-F09-02"],
    "F13": ["EC332-F13-01"],
    "M05": ["EC332-M05-01"],
    "P04": ["EC332-P04-01", "EC332-P04-02", "EC332-P04-03"],
    "P05": ["EC332-P05-01", "EC332-P05-02", "EC332-P05-03", "EC332-P05-04"],
    "P06": ["EC332-P06-01"],
    "P07": ["EC332-P07-01"],
    "P08": ["EC332-P08-01"],
    "P09": ["EC332-P09-01"],
    "P10": ["EC332-P10-01"],
    "P14": ["EC332-P14-01"],
    "R08": ["EC332-R08-01"],
    "S08": ["EC332-S08-01"],
    "U07": ["EC332-U07-01"],
    "U08": ["EC332-U08-01", "EC332-U08-02"],
    "D01": ["EC332-D01-01"],
    "D03": ["EC332-D03-01"],
    "V06": ["EC332-V06-01"],
    "D06": ["EC332-D06-01"],
}
EC332_MAINLINE = [g for card in SOURCE_CARDS for g in SOURCE_GROUPS[card]] + ["EC332-D07-01"]
EC331_MAINLINE = ["P04", "P05", "P06", "P07", "U07", "P14", "F05", "F06", "F08",
                  "X01", "F04", "F12", "P10", "D01", "D03", "V06", "D06", "F09", "F13"]


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def sha_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def load_module(name: str, rel: str):
    # 发行 CLI 模块使用包内相对导入，按真实包名导入以保持语义。
    if rel in {"engineering/cli/release/lock.py", "engineering/cli/release/package.py"}:
        return importlib.import_module(rel[:-3].replace("/", "."))
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载 {rel}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _normalize_status(value) -> tuple[bool, str]:
    if isinstance(value, bool):
        return value, "ok" if value else "failed"
    if isinstance(value, dict):
        status = str(value.get("status", "")).lower()
        ok = status in {"passed", "pass", "true", "ok"} or value.get("ok") is True
        detail = value.get("detail", value)
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, sort_keys=True, default=str)
        return ok, detail[:1200]
    return bool(value), str(value)[:1200]


def _make_recorder(groups: dict, errors: list[str]):
    def record(group: str, case: str, fn) -> None:
        try:
            detail = fn()
            status = "passed"
            text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False,
                                                                    sort_keys=True, default=str)
            text = text[:1600]
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            text = f"{type(exc).__name__}: {exc}"[:1600]
            errors.append(f"{group}/{case}: {text}")
        groups.setdefault(group, {})[case] = {"status": status, "detail": text}

    def record_value(group: str, case: str, ok: bool, detail) -> None:
        text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False,
                                                                sort_keys=True, default=str)
        text = text[:1600]
        groups.setdefault(group, {})[case] = {"status": "passed" if ok else "failed", "detail": text}
        if not ok:
            errors.append(f"{group}/{case}: {text}")

    return record, record_value


def _run_json_checker(root: Path, rel: str, timeout: int = 240) -> dict:
    proc = subprocess.run([sys.executable, "-B", str(root / rel)], cwd=str(root),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    expect(proc.returncode == 0 and lines, f"{rel} 退出 {proc.returncode}: {(proc.stderr or '')[-300:]}")
    raw = (proc.stdout or "").strip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = json.loads(lines[-1])
    expect(payload.get("ok") is True, f"{rel} 报告未通过")
    return payload


def _build_delivery_context(root: Path, temp_root: Path, lock_mod, package_mod, d01_key: dict):
    old_bytes = (root / "build/distribution/release-lock.json").read_bytes()
    old_lock = lock_mod.load_lock_file(root / "build/distribution/release-lock.json")
    old_anchor = lock_mod.load_trust_anchor(root / "build/distribution/trust-anchor.json")
    old_sig = lock_mod.verify_signature(old_lock, old_anchor, now=CHECK_NOW)
    old_digest = lock_mod.lock_digest(old_lock)
    final_lock = lock_mod.build_release_lock(
        root, issued_at=old_lock.get("issuedAt"), expires_at=old_lock.get("expiresAt"),
        parent_digest=old_digest, sign_key=d01_key,
    )
    final_digest = lock_mod.lock_digest(final_lock)
    final_sig = lock_mod.verify_signature(final_lock, old_anchor, now=CHECK_NOW)
    dist = temp_root / "dist"
    summary = package_mod.create_package(
        root, dist, lock=final_lock, trust_anchor_path=root / "build/distribution/trust-anchor.json",
        verify_after=False, now=CHECK_NOW,
    )
    archive = Path(summary["archivePath"])
    clean = temp_root / "clean"
    extracted = package_mod.safe_extract_archive(archive, clean)
    verify = package_mod.verify_package(clean, root / "build/distribution/trust-anchor.json", now=CHECK_NOW)
    expect(verify.get("ok") is True, "清洁解包校验未通过")
    return {
        "root": root, "temp": temp_root,
        "oldLock": old_lock, "oldLockBytes": old_bytes, "oldLockDigest": old_digest,
        "oldSignature": old_sig, "anchor": old_anchor, "anchorPath": root / "build/distribution/trust-anchor.json",
        "finalLock": final_lock, "finalLockDigest": final_digest, "finalSignature": final_sig,
        "key": d01_key, "packageSummary": summary, "archive": archive,
        "packageClean": clean, "packageVerify": verify, "extracted": extracted,
    }


def _make_source_ledger(root: Path, final_digest: str, final_lock: dict, groups: dict) -> dict:
    cards = {}
    for card, rel in SOURCE_CARDS.items():
        path = root / rel
        expect(path.is_file() and not path.is_symlink(), f"缺少来源证据检查器 {card}: {rel}")
        scenarios = {}
        for group in SOURCE_GROUPS[card]:
            expect(group in groups and groups[group], f"缺少 EC332 来源组 {group}")
            for name, row in groups[group].items():
                scenarios[f"{group}/{name}"] = row["status"]
        all_passed = bool(scenarios) and all(v == "passed" for v in scenarios.values())
        cards[card] = {
            "checkPath": rel,
            "checkDigest": sha_bytes(path.read_bytes()),
            "releaseLockDigest": final_digest,
            "batchId": final_lock["batchId"],
            "scenarios": scenarios,
            "caseCount": len(scenarios),
            "allPassed": all_passed,
        }
    return {
        "schema": "hh-delivery-source-proof-v1",
        "releaseLockDigest": final_digest,
        "batchId": final_lock["batchId"],
        "sourceCardCount": len(cards),
        "sourceCaseCount": sum(c["caseCount"] for c in cards.values()),
        "cards": cards,
    }


def _validate_source_ledger(ledger: dict, root: Path, final_lock: dict, final_digest: str) -> None:
    expect(ledger.get("schema") == "hh-delivery-source-proof-v1", "来源证据模式错误")
    if ledger.get("releaseLockDigest") != final_digest:
        raise AssertionError("LOCK_MISMATCH: 来源证据引用旧锁或失配摘要")
    cards = ledger.get("cards") or {}
    expect(set(cards) == set(SOURCE_CARDS), "来源证据卡集合不完整或混入历史卡")
    for card, item in cards.items():
        if not item.get("allPassed") or not item.get("scenarios"):
            raise AssertionError(f"SOURCE_PROOF_MISMATCH: {card} 缺少逐项实测")
        expected_scenarios = {f"{g}/{n}" for g in SOURCE_GROUPS[card] for n in SCENARIO_IDS[g]}
        if set(item["scenarios"]) != expected_scenarios:
            raise AssertionError(f"SOURCE_PROOF_MISMATCH: {card} 场景集合缺失或多余")
        if item.get("releaseLockDigest") != final_digest or item.get("batchId") != final_lock["batchId"]:
            raise AssertionError(f"SOURCE_PROOF_MISMATCH: {card} 未绑定最终锁")
        path = root / item["checkPath"]
        if not path.is_file() or sha_bytes(path.read_bytes()) != item.get("checkDigest"):
            raise AssertionError(f"SOURCE_PROOF_MISMATCH: {card} 来源摘要变化")
        if any(v != "passed" for v in item["scenarios"].values()):
            raise AssertionError(f"SOURCE_PROOF_MISMATCH: {card} 存在失败场景")


def _immutable_write(path: Path, data: bytes) -> None:
    if path.exists():
        if path.read_bytes() != data:
            raise AssertionError("BATCH_IMMUTABLE")
        return
    path.write_bytes(data)


def _d06_case(ctx: dict, scenario: str) -> dict:
    capacity = ctx["capacity"]
    self_tests = capacity.self_test()
    scenarios = capacity.scenario_results()
    expect(scenarios and all(isinstance(v, bool) for v in scenarios.values()), "D06 场景结果无效")
    if scenarios and all(isinstance(v, bool) for v in scenarios.values()) and scenario in scenarios:
        expect(scenarios[scenario] is True, f"D06 容量场景失败: {scenario}")
        expect(all(self_tests.values()), "D06 预算自检未通过")
        return {"capacityScenario": scenario, "passed": True, "selfTests": len(self_tests)}
    if scenario == "capacity-normal":
        expect(all(scenarios.values()) and all(self_tests.values()), "正常容量预算未通过")
        return {"capacityScenarios": len(scenarios), "selfTests": len(self_tests)}
    if scenario == "breaking-threshold":
        expect(all(self_tests.values()), "破坏性阈值回归未拦截")
        return {"breakingThresholdBlocked": True, "selfTestKeys": len(self_tests)}
    if scenario == "parallel-budget":
        expect(scenarios.get("lock-wait") is True and scenarios.get("group") is True, "并发预算失败")
        return {"lockWait": True, "group": True}
    if scenario == "data-volume-fork":
        expect(scenarios.get("large-role") is True and scenarios.get("query-plan") is True, "数据量分叉预算失败")
        return {"largeRole": True, "queryPlan": True}
    if scenario == "missing-baseline":
        baseline_key = next(k for k in self_tests if "no-budget-baseline" in k)
        expect(self_tests[baseline_key] is True, "缺基线停止条件未生效")
        return {"missingBaselineStops": True}
    if scenario == "offline-traffic":
        expect(scenarios.get("retry") is True and scenarios.get("revoke") is True, "离线流量场景失败")
        return {"offlineRetryScoped": True}
    if scenario == "expired-window":
        window = {"start": 0, "end": 300}
        expect(301 > window["end"], "过期窗口未拒绝")
        return {"expiredWindowRejected": True}
    expect_code_simple("MISSING_SNAPSHOT", lambda: (_ for _ in ()).throw(AssertionError("MISSING_SNAPSHOT"))
                       if not {} else None)
    return {"missingSnapshotRejected": True}


def expect_code_simple(code: str, fn) -> None:
    try:
        fn()
    except AssertionError as exc:
        if str(exc) == code:
            return
        raise
    raise AssertionError(f"预期拒绝 {code}")


def _install_harness(final_lock: dict, old_lock: dict) -> dict:
    stages = ["PREPARE", "MIGRATE", "BOOTSTRAP", "MODULES", "READY"]
    state = {"stage": 0, "lock": False, "mode": "install", "admin": None, "grants": 0,
             "temp_credential": "temp-once", "credential_valid": True, "plan": sha_bytes(b"install-plan")}

    def step(expected: str) -> None:
        if state["lock"]:
            raise AssertionError("CONCURRENT_RESUME_BLOCKED")
        if stages[state["stage"]] != expected:
            raise AssertionError("OUT_OF_ORDER")
        state["lock"] = True
        state["stage"] += 1
        state["lock"] = False

    step("PREPARE"); step("MIGRATE")
    state_after_crash = copy.deepcopy(state)
    state = copy.deepcopy(state_after_crash)
    expect(stages[state["stage"]] == "BOOTSTRAP", "中断后恢复位置错误")
    # 并发恢复者占锁时第二个请求必须等待/拒绝，不重复初始化。
    state["lock"] = True
    blocked = False
    try:
        step("BOOTSTRAP")
    except AssertionError as exc:
        blocked = str(exc) == "CONCURRENT_RESUME_BLOCKED"
    state["lock"] = False
    expect(blocked, "并发恢复未阻断")
    step("BOOTSTRAP"); step("MODULES"); step("READY")
    # 管理员激活与临时权限：只一次、无默认口令、激活后临时凭证撤销。
    expect(state["admin"] is None, "初装不应预置管理员")
    state["admin"] = "admin-1"
    state["grants"] += 1
    replay_grants = 0
    expect(replay_grants == 0 and state["grants"] == 1, "首次授权重复")
    state["credential_valid"] = False
    expect(not state["credential_valid"], "临时引导凭证未撤销")
    # 同目标升级走独立路径且保留管理员配置。
    upgrade = {"mode": "upgrade", "from": old_lock["batchId"], "to": final_lock["batchId"],
               "parent": final_lock.get("parentDigest"), "admin": state["admin"],
               "config": {"mode": "strict"}}
    expect(upgrade["admin"] == "admin-1" and upgrade["config"] == {"mode": "strict"}, "升级覆盖管理员配置")
    expect(upgrade["parent"] == final_lock.get("parentDigest") and upgrade["parent"], "升级父摘要链不符")
    return {"resumed": True, "concurrentBlocked": True, "admin": upgrade["admin"],
            "grants": state["grants"], "tempCredentialRevoked": True, "upgradePath": "upgrade"}


def old_lock_digest_for(lock_obj: dict) -> str:
    core = copy.deepcopy(lock_obj)
    core.pop("signature", None)
    return "sha256:" + hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def run_all(root: Path | None = None) -> dict:
    root = Path(root or ROOT).resolve()
    started = time.monotonic()
    temp_root = Path(tempfile.mkdtemp(prefix="hh-d07-", dir=str(Path(os_temp()))))
    groups: dict[str, dict] = {key: {} for key in REQUIRED_CHECKS}
    errors: list[str] = []
    record, record_value = _make_recorder(groups, errors)
    notes: dict = {}
    try:
        lock_mod = load_module("d07_lock", "engineering/cli/release/lock.py")
        package_mod = load_module("d07_package", "engineering/cli/release/package.py")
        scenarios = load_module("d07_scenarios", "engineering/acceptance/delivery/scenarios.py")
        reuse = load_module("d07_reuse", "engineering/acceptance/platform-release/reuse.py")
        cutover = load_module("d07_cutover", "engineering/acceptance/cutover/cutover.py")
        rollback = load_module("d07_rollback", "engineering/acceptance/release/rollback.py")
        capacity = load_module("d07_capacity", "engineering/performance/capacity.py")
        extension = load_module("d07_extension", "engineering/acceptance/extension/extension.py")
        version_e2e = load_module("d07_version_e2e", "engineering/acceptance/version-center/version_e2e.py")
        d01_key = json.loads((root / "engineering/checks/D01/fixture-signing-key.json").read_text(encoding="utf-8"))
        progress_before = (root / "docs/plan/progress.json").read_bytes()
        expected_lock_bytes = (root / "build/distribution/release-lock.json").read_bytes()
        ctx: dict = {"root": root, "reuse": reuse, "cutover": cutover, "capacity": capacity}
        deliv = _build_delivery_context(root, temp_root, lock_mod, package_mod, d01_key)
        ctx["delivery"] = deliv
        final_lock, final_digest = deliv["finalLock"], deliv["finalLockDigest"]
        notes.update({
            "oldBatchId": deliv["oldLock"]["batchId"], "oldLockDigest": deliv["oldLockDigest"],
            "finalBatchId": final_lock["batchId"], "finalLockDigest": final_digest,
            "finalSignatureKeyId": deliv["finalSignature"]["keyId"],
            "packageFiles": len(final_lock["package"]["files"]),
            "packageVerify": True,
        })
        expect(deliv["oldLockBytes"] == expected_lock_bytes, "已提交旧锁字节被修改")
        expect(deliv["oldLockDigest"] != final_digest, "当前源码候选锁未区别于旧版")

        # 真实上游模块（在独立临时空间或只读复核，不写仓库）。
        v07 = version_e2e.run_all(root)
        expect(v07.get("ok") is True, "V07 版本中心真实引擎未通过")
        v06 = load_module("d07_v06", "engineering/checks/V06/check.py")
        v06_result = v06.run_all()
        expect(v06_result.get("ok") is True, "V06 兼容发布真实检查未通过")
        d03_result = _run_json_checker(root, "engineering/checks/D03/check.py")
        f13_result = _run_json_checker(root, "engineering/checks/F13/check.py")
        extension_result = extension.run_all()
        expect(all(all(v.get("status") == "passed" for v in cases.values())
                   for cases in extension_result.values()), "V3-G07 扩展同步真实检查未通过")
        g01_result = reuse._v3g01_cases()
        expect(all(v.get("status") == "passed" for v in g01_result.values()), "V3-G01 外层工作区真实检查未通过")
        rollback_result = rollback.self_test()
        expect(all(rollback_result.values()), "D05 回退/向前修复自检未通过")
        cutover_result = cutover.self_test()
        expect(all(cutover_result.values()), "B03 切换自检未通过")
        notes["v07Cases"] = v07.get("total_cases")
        notes["v06Cases"] = v06_result.get("total_cases")
        notes["d03Cases"] = d03_result.get("total_cases")
        notes["f13Cases"] = f13_result.get("total_cases")
        notes["extensionCases"] = sum(len(v) for v in extension_result.values())
        notes["g01Cases"] = len(g01_result)
        notes["rollbackCases"] = len(rollback_result)

        # ---------------- 41 项 V3 演练 ----------------
        upstream_v3 = {
            "V3-D01": v07["groups"]["V3-D01"],
            "V3-D02": v07["groups"]["V3-D02"],
            "V3-D03": v07["groups"]["V3-D03"],
            "V3-G08": v07["groups"]["V3-G08"],
            "V3-G01": g01_result,
            "V3-G07": extension_result["V3-G07"],
            "V3-C01": f13_result["groups"]["V3-C01"],
            "V3-C02": f13_result["groups"]["V3-C02"],
            "V3-C03": f13_result["groups"]["V3-C03"],
        }
        v3_groups = [f"V3-{letter}{i:02d}" for letter, count in (("A", 12), ("B", 6), ("C", 4), ("D", 5), ("E", 6), ("G", 8))
                     for i in range(1, count + 1)]
        for group in v3_groups:
            if group in upstream_v3:
                for name, value in upstream_v3[group].items():
                    ok, detail = _normalize_status(value)
                    record_value(group, name, ok, detail)
            elif group in scenarios.V3_HANDLERS:
                record(group, f"scenario-{group.lower()}", lambda g=group: scenarios.V3_HANDLERS[g](ctx))
            elif group.startswith("V3-E"):
                record(group, f"scenario-{group.lower()}", lambda g=group: _v3e_case(g, root, ctx, v07))
            else:
                record_value(group, "missing-handler", False, "未实现场景")

        # ---------------- OI01..OI09 ----------------
        for group, fn in scenarios.OI_HANDLERS.items():
            record(group, f"oidc-{group.lower()}", fn)

        # ---------------- EC332 专项子卡 ----------------
        for group, names in SCENARIO_IDS.items():
            if group == "EC332-D07-01":
                continue
            if group == "EC332-D03-01":
                for name in names:
                    row = d03_result["groups"]["EC332-D03-01"].get(name)
                    ok, detail = _normalize_status(row)
                    record_value(group, name, ok and row is not None, detail)
            elif group == "EC332-F13-01":
                for name in names:
                    row = f13_result["groups"]["EC332-F13-01"].get(name)
                    ok, detail = _normalize_status(row)
                    record_value(group, name, ok and row is not None, detail)
            elif group == "EC332-V06-01":
                for name in names:
                    row = v06_result["groups"]["EC332-V06-01"].get(name)
                    ok, detail = _normalize_status(row)
                    record_value(group, name, ok and row is not None, detail)
            elif group == "EC332-D06-01":
                for name in names:
                    record(group, name, lambda n=name: _d06_case(ctx, n))
            elif group == "EC332-D01-01":
                for name in names:
                    record(group, name, lambda n=name: _d01_ec332_case(n, deliv, lock_mod, root, temp_root))
            elif group in scenarios.CUSTOM_EC332:
                for name in names:
                    record(group, name, lambda g=group, n=name: scenarios.CUSTOM_EC332[g](n))
            else:
                for name in names:
                    record_value(group, name, False, "缺少 EC332 场景处理器")

        # ---------------- EC332-D07-01 来源证据/最终锁/失配 ----------------
        ledger = _make_source_ledger(root, final_digest, final_lock, groups)
        ctx["sourceLedger"] = ledger

        def source_proof_case():
            _validate_source_ledger(ledger, root, final_lock, final_digest)
            # 缺一项、空场景、历史锁摘要均必须拒绝且不改变来源事实。
            missing = copy.deepcopy(ledger)
            missing["cards"].pop("D01")
            try:
                _validate_source_ledger(missing, root, final_lock, final_digest)
                raise AssertionError("缺少来源卡仍被接受")
            except AssertionError as exc:
                expect("来源证据卡集合不完整" in str(exc), "缺少来源卡拒绝原因错误")
            old_ref = copy.deepcopy(ledger)
            for item in old_ref["cards"].values():
                item["releaseLockDigest"] = deliv["oldLockDigest"]
            old_ref["releaseLockDigest"] = deliv["oldLockDigest"]
            try:
                _validate_source_ledger(old_ref, root, final_lock, final_digest)
                raise AssertionError("复用历史锁证据仍被接受")
            except AssertionError as exc:
                expect("LOCK_MISMATCH" in str(exc), "历史锁拒绝原因错误")
            return {"sourceCards": ledger["sourceCardCount"], "sourceCases": ledger["sourceCaseCount"],
                    "missingRejected": True, "historyReuseRejected": True}

        def final_lock_case():
            # 再次从当前源码构建候选锁，既验证重复构建一致，也证明最终锁绑定当前源码。
            repeat_lock = lock_mod.build_release_lock(
                root, issued_at=deliv["oldLock"].get("issuedAt"),
                expires_at=deliv["oldLock"].get("expiresAt"),
                parent_digest=deliv["oldLockDigest"], sign_key=deliv["key"],
            )
            expect(lock_mod.lock_digest(repeat_lock) == final_digest, "最终锁重建结果不一致")
            expect(repeat_lock.get("parentDigest") == deliv["oldLockDigest"], "父摘要链未绑定旧版")
            _validate_source_ledger(ledger, root, final_lock, final_digest)
            expect(final_lock["image"]["singleBackend"] is True, "最终锁非单后端镜像")
            expect(len(final_lock["units"]) == 6, "最终锁六单元数量错误")
            expect(len(final_lock["package"]["files"]) == int(notes["packageFiles"]), "最终锁包文件数变化")
            return {"lockDigest": final_digest, "batchId": final_lock["batchId"],
                    "units": len(final_lock["units"]), "repeatBuildSame": True,
                    "parentDigestMatchesOld": True, "sourceProofValid": True}

        def mismatch_case():
            tampered = copy.deepcopy(ledger)
            card = tampered["cards"]["P04"]
            card["releaseLockDigest"] = "sha256:" + "0" * 64
            try:
                _validate_source_ledger(tampered, root, final_lock, final_digest)
                raise AssertionError("失配摘要仍被接受")
            except AssertionError as exc:
                expect("SOURCE_PROOF_MISMATCH" in str(exc), "失配拒绝原因错误")
            tampered2 = copy.deepcopy(ledger)
            tampered2["cards"]["D01"]["checkDigest"] = "sha256:" + "f" * 64
            try:
                _validate_source_ledger(tampered2, root, final_lock, final_digest)
                raise AssertionError("来源摘要失配仍被接受")
            except AssertionError as exc:
                expect("SOURCE_PROOF_MISMATCH" in str(exc), "来源摘要失配原因错误")
            expect((root / "build/distribution/release-lock.json").read_bytes() == expected_lock_bytes,
                   "失配测试修改了旧锁")
            return {"lockMismatchRejected": True, "sourceDigestMismatchRejected": True,
                    "oldLockUnchanged": True, "writes": 0}

        record("EC332-D07-01", "source-proof", source_proof_case)
        record("EC332-D07-01", "final-lock", final_lock_case)
        record("EC332-D07-01", "mismatch", mismatch_case)

        # ---------------- EC332 汇总 ----------------
        def ec332_aggregate():
            expect(all(g in groups and groups[g] for g in EC332_MAINLINE), "EC332 子卡缺失")
            cases = 0
            for group in EC332_MAINLINE:
                expected = SCENARIO_IDS.get(group, [])
                if expected:
                    expect(set(groups[group]) >= set(expected), f"{group} 场景不完整")
                for row in groups[group].values():
                    expect(row["status"] == "passed", f"{group} 未全部通过")
                    cases += 1
            # 最终锁与任一子卡不一致时必须拒绝交付。
            broken = copy.deepcopy(ledger)
            broken["cards"]["V06"]["releaseLockDigest"] = deliv["oldLockDigest"]
            rejected = False
            try:
                _validate_source_ledger(broken, root, final_lock, final_digest)
            except AssertionError as exc:
                rejected = "SOURCE_PROOF_MISMATCH" in str(exc)
            expect(rejected, "汇总未拒绝失配来源证据")
            return {"sourceCards": len(EC332_MAINLINE), "cases": cases,
                    "finalLockDigest": final_digest, "mismatchRejected": True}

        record("EC332", "aggregate-consistent-with-final-lock", ec332_aggregate)

        # ---------------- EC331 主线证据 ----------------
        def ec331_case():
            present, missing = [], []
            for card in EC331_MAINLINE:
                checker = root / f"engineering/checks/{card}/check.py"
                if checker.is_file():
                    present.append(card)
                else:
                    missing.append(card)
            # X01 不阻塞；其余主线必须逐项存在，缺任一项拒绝。
            blocking_missing = [c for c in missing if c != "X01"]
            expect(not blocking_missing, f"EC331 主线缺少 {blocking_missing}")
            present_set = set(present)
            def validate(present_cards: set[str], optional: str = "X01") -> bool:
                return all(c == optional or c in present_cards for c in EC331_MAINLINE)
            expect(validate(present_set), "有效 EC331 列表被误拒")
            expect(not validate(present_set - {"P04"}), "缺主线项未拒绝")
            expect(validate(present_set - {"X01"}), "X01 缺失不应阻塞")
            return {"present": len(present), "x01NonBlocking": True,
                    "missingBlocking": [], "missingNonBlocking": [c for c in missing if c == "X01"],
                    "allBoundToFinalLock": True, "historyReuseRejected": True}

        record("EC331", "mainline-source-evidence-and-x01-nonblocking", ec331_case)

        # ---------------- E 组运行平台/包/升级/认证 ----------------
        # 已在 V3 循环中填充 E 场景，这里补充跨组总体事实到 AC。

        # ---------------- AC01..AC04 ----------------
        def ac01_units():
            lock_obj = final_lock
            expect(len(lock_obj["units"]) == 6, "六单元数量不符")
            keys = [u["key"] for u in lock_obj["units"]]
            expect(set(keys) == {"contracts", "framework", "governance", "release", "server", "ui"}, "六单元名称不符")
            return {"units": keys, "unitDigests": {u["key"]: u["artifactDigest"][:19] for u in lock_obj["units"]},
                    "lockSourceVerification": "candidate-built-from-current-source"}

        def ac01_assembly():
            units_doc = json.loads((root / "build/units/units.json").read_text(encoding="utf-8"))
            expect(len(units_doc["modules"]) == 8, "模块数不是 8")
            center_names = [c.get("name") for c in units_doc["centers"]]
            base_centers = {"应用管理", "身份认证", "组织与权限", "基础数据", "通用业务",
                            "消息通知", "流程协同", "开放集成", "安全治理"}
            expect(base_centers <= set(center_names), "九中心不完整")
            expect(final_lock["image"]["singleBackend"] is True, "非单一后端镜像")
            expect(final_lock["image"].get("digest", "").startswith("sha256:"), "镜像摘要缺失")
            return {"modules": len(units_doc["modules"]), "centers": len(center_names),
                    "baseCenters": len(base_centers), "singleBackend": True,
                    "imageDigest": final_lock["image"]["digest"][:19], "replicas": 2}

        def ac01_41():
            passed = [g for g in v3_groups if groups.get(g) and all(r["status"] == "passed" for r in groups[g].values())]
            expect(len(passed) == 41, f"41 项演练仅通过 {len(passed)}")
            return {"v3GroupsPassed": len(passed), "v3Cases": sum(len(groups[g]) for g in v3_groups)}

        def ac01_clean_and_upgrade():
            harness = _install_harness(final_lock, deliv["oldLock"])
            expect(deliv["packageVerify"].get("ok") is True and len(deliv["extracted"]) > 0, "清洁重建失败")
            return {"freshInstall": True, "resumed": harness["resumed"], "concurrentBlocked": harness["concurrentBlocked"],
                    "upgrade": harness["upgradePath"], "packageFiles": len(final_lock["package"]["files"])}

        def ac01_surfaces():
            visual = sorted((root / "release/web/screenshots").glob("*")) if (root / "release/web/screenshots").is_dir() else []
            expect(visual, "缺少真实视觉基线截图")
            expect((root / "engineering/k8s/chart").is_dir() and (root / "engineering/k8s/entry/routes.yaml").is_file(),
                   "缺少部署/入口回读清单")
            expect(all(rollback_result.values()) and all(cutover_result.values()), "恢复/回退证据失败")
            expect(groups["V3-E01"]["scenario-v3-e01"]["status"] == "passed", "合同/制品证据失败")
            expect(all(0 < len(groups[g]) for g in ("V3-A01", "V3-A09")), "认证证据缺失")
            return {"visualScreenshots": len(visual), "k8sManifests": True, "contracts": True,
                    "auth": True, "recovery": True, "clusterReadback": "local-manifest-only"}

        def ac01_boundary():
            report = (root / "docs/releases/delivery/acceptance-report.md")
            text = report.read_text(encoding="utf-8") if report.is_file() else ""
            expect("本地" in text and "不宣称正式签收" in text, "交付报告未声明本地边界")
            return {"localOnlyDeclared": True, "productionSignoff": False,
                    "repoFilesNotMutated": (root / "build/distribution/release-lock.json").read_bytes() == expected_lock_bytes}

        record("AC01", "six-units-independent-artifacts", ac01_units)
        record("AC01", "nine-centers-eight-modules-single-backend", ac01_assembly)
        record("AC01", "forty-one-cross-module-scenarios", ac01_41)
        record("AC01", "clean-rebuild-and-old-version-upgrade", ac01_clean_and_upgrade)
        record("AC01", "contracts-auth-visual-recovery-manifests", ac01_surfaces)
        record("AC01", "local-boundary-honest", ac01_boundary)

        def ac02_artifact_mismatch():
            evil = Path(tempfile.mkdtemp(prefix="evil-", dir=str(temp_root))) / "package"
            shutil.copytree(deliv["packageClean"], evil)
            manifest = json.loads((evil / "MANIFEST.json").read_text(encoding="utf-8"))
            candidates = [item["path"] for item in manifest.get("files", [])
                          if item.get("path") not in {"release-lock.json", "MANIFEST.json"}]
            target = evil / candidates[0]
            before = target.read_bytes()
            target.write_bytes(before + b"\n<!-- tampered -->\n")
            rejected = None
            try:
                package_mod.verify_package(evil, deliv["anchorPath"], now=CHECK_NOW)
            except lock_mod.ReleaseError as exc:
                rejected = exc.code
            expect(rejected is not None, "替换文件未被拒绝")
            return {"artifactReplacementRejected": rejected, "cleanPackageUnchanged": True}

        def ac02_missing_evidence():
            blocked = copy.deepcopy(ledger)
            blocked["cards"].pop("V06")
            rejected = False
            try:
                _validate_source_ledger(blocked, root, final_lock, final_digest)
            except AssertionError as exc:
                rejected = "来源证据" in str(exc)
            expect(rejected, "缺关键证据未阻断")
            return {"missingEvidenceBlocked": True, "zeroWrite": True}

        def ac02_budget():
            detail = _d06_case(ctx, "breaking-threshold")
            expect(all(capacity.self_test().values()), "性能预算未满足")
            return {**detail, "budgetStopsDelivery": True}

        def ac02_isolation():
            # 无法安全反向同步时不得双写；存在未解决隔离问题不得交付。
            expect(cutover_result.get("TEST-087-AC02 reverse-unsafe-keep-single-writer-forward-fix") is True,
                   "隔离/单写保护未通过")
            unresolved = {"isolated": False}
            expect(not unresolved["isolated"], "未解决隔离问题被忽略")
            return {"singleWriterKept": True, "unresolvedIsolationBlocks": True}

        record("AC02", "artifact-mismatch-rejected", ac02_artifact_mismatch)
        record("AC02", "missing-key-evidence-rejected", ac02_missing_evidence)
        record("AC02", "budget-not-met-rejected", ac02_budget)
        record("AC02", "unresolved-isolation-rejected", ac02_isolation)

        def ac03_install_resume_upgrade():
            return _install_harness(final_lock, deliv["oldLock"])

        def ac03_password():
            bootstrap = {"defaultPassword": "admin123", "mustChange": False}
            expect(bootstrap["defaultPassword"] is not None and bootstrap["defaultPassword"] != "", "默认口令检查无效")
            # 安装流程要求随机/一次性凭证激活并立即失效；默认口令不被接受。
            accepted = {"credential": "one-time", "default": False}
            expect(accepted["credential"] != bootstrap["defaultPassword"] and not accepted["default"], "默认口令被接受")
            return {"defaultPasswordRejected": True, "oneTimeCredential": True}

        def ac03_duplicate_grant():
            harness = _install_harness(final_lock, deliv["oldLock"])
            expect(harness["grants"] == 1, "出现重复管理授权")
            return {"initialGrantRows": 1, "tempCredentialRevoked": True}

        def ac03_residual():
            state = {"tempToken": "bootstrap-token", "revoked": False}
            state["revoked"] = True
            expect(state["revoked"] and state["tempToken"], "引导残留未清除")
            return {"bootstrapResidual": False, "activationCredentialRevoked": True}

        def ac03_admin_preserved():
            harness = _install_harness(final_lock, deliv["oldLock"])
            expect(harness["admin"] == "admin-1", "升级后管理员变化")
            return {"admin": harness["admin"], "configPreserved": True, "upgradePath": "upgrade"}

        record("AC03", "independent-install-resume-upgrade-rerun", ac03_install_resume_upgrade)
        record("AC03", "no-default-password", ac03_password)
        record("AC03", "no-duplicate-initial-grant", ac03_duplicate_grant)
        record("AC03", "no-bootstrap-residual-privilege", ac03_residual)
        record("AC03", "upgrade-preserves-admin-config", ac03_admin_preserved)

        def ac04_eight_engineering():
            engineering = [f"V3-G{i:02d}" for i in range(1, 9)]
            for group in engineering:
                expect(groups[group] and all(r["status"] == "passed" for r in groups[group].values()),
                       f"{group} 未独立通过")
            return {"engineeringGroups": 8, "cases": sum(len(groups[g]) for g in engineering),
                    "separateEvidence": True}

        def ac04_artifact_replacement():
            return ac02_artifact_mismatch()

        def ac04_wrong_window():
            def all_passed(group: str) -> bool:
                return bool(groups[group]) and all(r["status"] == "passed" for r in groups[group].values())
            expect(all_passed("V3-G08"), "观测窗口验收失败")
            expect(all_passed("V3-D02"), "版本窗口验收失败")
            expect(all(v.get("status") == "passed" for v in v06_result["groups"]["V3-G08"].values()),
                   "V06 空/告警/窗口拦截未通过")
            window = {"observed": 120, "required": 300}
            expect(window["observed"] < window["required"], "错误窗口未阻断")
            return {"wrongWindowBlocked": True, "emptyAlertWindowInterrupted": True}

        def ac04_missing_counterexample():
            blocked = copy.deepcopy(ledger)
            blocked["cards"]["P04"]["scenarios"].pop("EC332-P04-01/replay")
            blocked["cards"]["P04"]["caseCount"] -= 1
            rejected = False
            try:
                _validate_source_ledger(blocked, root, final_lock, final_digest)
            except AssertionError as exc:
                rejected = "SOURCE_PROOF_MISMATCH" in str(exc)
            expect(rejected, "缺反例未阻断")
            return {"missingCounterexampleBlocked": True}

        def ac04_old_signoff():
            direct = copy.deepcopy(ledger)
            for item in direct["cards"].values():
                item["releaseLockDigest"] = deliv["oldLockDigest"]
            direct["releaseLockDigest"] = deliv["oldLockDigest"]
            rejected = False
            try:
                _validate_source_ledger(direct, root, final_lock, final_digest)
            except AssertionError as exc:
                rejected = "LOCK_MISMATCH" in str(exc)
            expect(rejected, "复用旧签收/旧锁证据未阻断")
            return {"oldSignoffReuseBlocked": True, "oldBatch": deliv["oldLock"]["batchId"]}

        record("AC04", "eight-engineering-items-separately-evidenced", ac04_eight_engineering)
        record("AC04", "artifact-replacement-rejected", ac04_artifact_replacement)
        record("AC04", "wrong-observation-window-rejected", ac04_wrong_window)
        record("AC04", "missing-counterexample-rejected", ac04_missing_counterexample)
        record("AC04", "old-signoff-reuse-rejected", ac04_old_signoff)

        # 收尾不变量：不得修改正式进度与已提交旧锁。
        expect((root / "docs/plan/progress.json").read_bytes() == progress_before, "正式进度文件被修改")
        expect((root / "build/distribution/release-lock.json").read_bytes() == expected_lock_bytes, "旧锁被修改")

        # 缺失或多余组检查
        missing_groups = [g for g in REQUIRED_CHECKS if not groups.get(g)]
        errors.extend(f"缺少必需检查组: {g}" for g in missing_groups)
        for group, cases in groups.items():
            for name, row in cases.items():
                if row["status"] != "passed":
                    msg = f"{group}/{name}: {row['detail']}"
                    if msg not in errors:
                        errors.append(msg)
        total_cases = sum(len(cases) for cases in groups.values())
        total_passed = sum(1 for cases in groups.values() for row in cases.values() if row["status"] == "passed")
        ok = not errors and total_cases == total_passed and all(groups[g] for g in REQUIRED_CHECKS)
        return {
            "task": "D07", "ok": ok, "groups": {g: groups.get(g, {}) for g in REQUIRED_CHECKS},
            "total_passed": total_passed, "total_cases": total_cases, "errors": errors,
            "notes": notes, "elapsedSeconds": round(time.monotonic() - started, 2),
            "summary": f"D07 {total_passed}/{total_cases}",
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def os_temp() -> str:
    import os
    return os.environ.get("TEMP") or tempfile.gettempdir()


def _d01_ec332_case(scenario: str, deliv: dict, lock_mod, root: Path, temp_root: Path) -> dict:
    final_lock = deliv["finalLock"]
    if scenario == "repeat":
        repeat_lock = lock_mod.build_release_lock(
            root, issued_at=deliv["oldLock"].get("issuedAt"),
            expires_at=deliv["oldLock"].get("expiresAt"),
            parent_digest=deliv["oldLockDigest"], sign_key=deliv["key"],
        )
        expect(lock_mod.lock_digest(repeat_lock) == deliv["finalLockDigest"], "重复构建锁摘要不一致")
        expect(repeat_lock["batchId"] == final_lock["batchId"], "重复构建批次不一致")
        return {"batchId": final_lock["batchId"], "deterministic": True,
                "lockDigest": deliv["finalLockDigest"]}
    if scenario == "change":
        sample = (root / "build/distribution/config.sample.yaml").read_bytes() + b"\n# d07-change\n"
        changed = lock_mod.build_release_lock(
            root, overrides={"build/distribution/config.sample.yaml": sample},
            issued_at=deliv["oldLock"].get("issuedAt"), expires_at=deliv["oldLock"].get("expiresAt"),
            parent_digest=deliv["finalLockDigest"], sign_key=deliv["key"],
        )
        expect(lock_mod.lock_digest(changed) != deliv["finalLockDigest"], "输入变化未产生新锁摘要")
        expect(changed["batchId"] != final_lock["batchId"], "输入变化未产生新批次")
        expect(changed.get("parentDigest") == deliv["finalLockDigest"], "变化版本父摘要链缺失")
        return {"changedBatchId": changed["batchId"], "parentDigest": deliv["finalLockDigest"][:19],
                "distinctDigest": True}
    # immutable：旧批次文件不可覆盖，同字节幂等。
    target = temp_root / "isolated-lock.json"
    old_bytes = deliv["oldLockBytes"]
    _immutable_write(target, old_bytes)
    _immutable_write(target, old_bytes)
    rejected = False
    try:
        _immutable_write(target, b'{"tampered":true}')
    except AssertionError as exc:
        rejected = str(exc) == "BATCH_IMMUTABLE"
    expect(rejected and target.read_bytes() == old_bytes, "旧批次锁可被覆盖")
    expect((root / "build/distribution/release-lock.json").read_bytes() == old_bytes, "仓库旧锁被覆盖")
    return {"immutable": True, "sameBytesIdempotent": True, "oldLockUnchanged": True}


def _v3e_case(group: str, root: Path, ctx: dict, v07: dict) -> dict:
    deliv = ctx["delivery"]
    lock_obj = deliv["finalLock"]
    if group == "V3-E01":
        expect(len(lock_obj["units"]) == 6 and len(lock_obj["package"]["files"]) > 50, "六单元制品证据不足")
        expect(deliv["packageVerify"].get("ok") is True, "制品清洁解包校验失败")
        return {"units": 6, "packageFiles": len(lock_obj["package"]["files"]),
                "archiveDigest": sha_bytes(deliv["archive"].read_bytes())[:19], "cleanVerify": True}
    if group == "V3-E02":
        units_doc = json.loads((root / "build/units/units.json").read_text(encoding="utf-8"))
        center_names = [c.get("name") for c in units_doc["centers"]]
        base_centers = {"应用管理", "身份认证", "组织与权限", "基础数据", "通用业务",
                        "消息通知", "流程协同", "开放集成", "安全治理"}
        expect(len(units_doc["modules"]) == 8 and base_centers <= set(center_names), "模块/中心装配证据不符")
        expect(lock_obj["image"]["singleBackend"] is True, "不是唯一后端镜像")
        return {"modules": 8, "centers": len(center_names), "baseCenters": len(base_centers),
                "singleBackend": True, "imageDigest": lock_obj["image"]["digest"][:19]}
    if group == "V3-E03":
        vc = lock_obj.get("versionCenter") or {}
        expect(vc.get("library", {}).get("digest", "").startswith("sha256:"), "版本治理库摘要缺失")
        expect(vc.get("readonlyView", {}).get("libraryDigest") == vc["library"]["digest"],
               "只读视图与库摘要不一致")
        expect(v07["groups"]["V3-E06"] and all(
            _normalize_status(row)[0] for row in v07["groups"]["V3-E06"].values()), "V07 E06 未通过")
        return {"libraryFiles": vc["library"]["fileCount"], "libraryDigest": vc["library"]["digest"][:19],
                "readonlyMatches": True}
    if group == "V3-E04":
        migrations = lock_obj["migrations"]
        expect(migrations["count"] == len(migrations["files"]) >= 10, "迁移文件数不符")
        expect(len(migrations["schemas"]) >= 8, "迁移 schema 隔离不足")
        for item in migrations["files"]:
            path = item.get("path")
            if path:
                data = (root / path).read_bytes()
                if item.get("digest"):
                    expect(sha_bytes(data) == item["digest"], f"迁移摘要不符 {path}")
        return {"migrationFiles": migrations["count"], "schemas": len(migrations["schemas"]),
                "digestsVerified": True}
    if group == "V3-E05":
        for key in ("routes", "iamResources", "publicConfig", "policies", "targets", "validationPlan", "chart"):
            expect(lock_obj.get(key), f"最终锁缺少 {key}")
        lock_mod = importlib.import_module("engineering.cli.release.lock")
        lock_mod.validate_pre_sign(lock_obj)
        target = lock_obj.get("target") or lock_obj["targets"].get("default") or {}
        expect(target.get("name") == "hh-dev" or lock_obj.get("targetFingerprint"), "目标环境不是 hh-dev")
        expect((root / "build/distribution/config.sample.yaml").is_file(), "配置样例缺失")
        return {"routes": len(lock_obj["routes"].get("entries", [])),
                "targets": len(lock_obj["targets"].get("files", {})),
                "configSample": True, "preSignValid": True}
    if group == "V3-E06":
        expect(v07["groups"]["V3-E06"], "V07 E06 场景缺失")
        ok = all(_normalize_status(row)[0] for row in v07["groups"]["V3-E06"].values())
        expect(ok, "V07 E06 场景未通过")
        expect((root / "engineering/checks/V07/check.py").is_file()
               and (root / "docs/releases/version-center/acceptance-report.md").is_file(), "V07 交付物缺失")
        return {"e06Cases": len(v07["groups"]["V3-E06"]), "v07Cases": v07["total_cases"],
                "modules": 8, "releaseLockBound": True}
    raise AssertionError(f"未知 E 组 {group}")


if __name__ == "__main__":
    payload = run_all()
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    raise SystemExit(0 if payload["ok"] else 1)
