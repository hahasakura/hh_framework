#!/usr/bin/env python3
"""RM08 已提交代码整体复查与最终交付检查：核对复查清单、最终报告、登记簿、证据完整性与未签收声明。"""
from __future__ import annotations

import json
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REVIEW = ROOT / "docs/04-后端开发/整改任务/代码复查清单.md"
REPORT = ROOT / "docs/04-后端开发/整改任务/最终汇总报告.md"
REGISTRY = ROOT / "docs/04-后端开发/整改任务/registry.json"
EVIDENCE = ROOT / ".hh-evidence"
cases = {}
errors = []


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def record(name, fn):
    try:
        detail = fn()
    except Exception as exc:  # noqa: BLE001
        cases[name] = {"status": "failed", "detail": {"error": f"{type(exc).__name__}: {exc}"}}
        errors.append(f"{name}: {exc}")
    else:
        cases[name] = {"status": "passed", "detail": detail or {}}


def load_verify():
    spec = importlib.util.spec_from_file_location("hh_verify_rm08", ROOT / "engineering/verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_review_checklist():
    expect(REVIEW.is_file(), "代码复查清单.md missing")
    text = REVIEW.read_text(encoding="utf-8")
    for idx in range(1, 16):
        expect(f"| {idx} |" in text, f"review dimension {idx} missing")
    for fid in [f"F-{n:02d}" for n in range(1, 12)] + [f"W-{n:02d}" for n in range(1, 4)]:
        expect(fid in text, f"finding {fid} missing")
    for token in ("CatalogService.java:315", "RequestGuard.java:98", "H09BffRenewalPort.java:38",
                  "Refresh.java:563", "BindingService.java:111", "a0a960a8ae0aa638d90f3f7fc0a4ac1729f3e6f8"):
        expect(token in text, f"review evidence token missing: {token}")
    return {"dimensions": 15, "findings": 11, "pendingVerification": 3}


def check_final_report():
    expect(REPORT.is_file(), "最终汇总报告.md missing")
    text = REPORT.read_text(encoding="utf-8")
    for idx in range(1, 14):
        expect(f"## {idx}." in text, f"report required section {idx} missing")
    header = "| 整改项 | 原问题 | 修复结果 | 测试结果 | 证据 | 验收状态 |"
    expect(header in text, "required summary table header missing")
    for rid in [f"R{n:02d}" for n in range(1, 9)]:
        expect(f"| {rid} |" in text, f"summary row {rid} missing")
    for token in ("未独立签收（受阻）", "local-only", "a0a960a8ae0aa638d90f3f7fc0a4ac1729f3e6f8",
                  "fix/identity-chain-remediation", "IT-01", "IT-18"):
        expect(token in text, f"report baseline/status token missing: {token}")
    for forbidden in ("待补充", "TODO", "见证据"):
        expect(forbidden not in text, f"report contains unfinished placeholder: {forbidden}")
    return {"sections": 13, "summaryRows": 8, "noPlaceholders": True}


def check_registry_and_progress():
    verify = load_verify()
    cards = verify.remediation_cards()
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    raw_cards = data["cards"]
    for n in range(1, 9):
        cid = f"RM{n:02d}"
        expect(cid in raw_cards and raw_cards[cid]["status"] == "claimed" and raw_cards[cid].get("claim_id")
               and raw_cards[cid].get("claimed_at"), f"{cid} must be claimed with claim_id/time")
    for n in range(9, 14):
        cid = f"RM{n:02d}"
        expect(cid in raw_cards and raw_cards[cid]["status"] == "pending" and not raw_cards[cid].get("claim_id"),
               f"{cid} follow-up must stay pending")
    expect(all(card["status"] != "DONE" for card in raw_cards.values()), "no remediation card may be DONE")
    progress = (ROOT / "docs/plan/progress.json").read_text(encoding="utf-8")
    expect("RM0" not in progress and "RM1" not in progress, "progress.json must not contain remediation cards")
    for args in (["git", "diff", "--quiet", "--", "docs/plan/progress.json"],
                 ["git", "diff", "--cached", "--quiet", "--", "docs/plan/progress.json"]):
        proc = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        expect(proc.returncode == 0, "docs/plan/progress.json must remain unmodified")
    return {"claimed": 8, "followUpPending": 5, "progressUnchanged": True, "doneCount": 0}


def check_evidence_completeness():
    verify = load_verify()
    definitions = {cid: card["definition"] for cid, card in verify.remediation_cards().items()}
    leaked = []
    for n in range(1, 8):
        cid = f"RM{n:02d}"
        folder = EVIDENCE / cid
        for name in ("result.json", "report.md", "tests.json"):
            path = folder / name
            expect(path.is_file() and path.stat().st_size > 0, f"missing evidence {cid}/{name}")
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        tests = json.loads((folder / "tests.json").read_text(encoding="utf-8"))
        expect(result.get("task") == cid and result.get("mode") == "local-only" and result.get("claim_id") == "",
               f"{cid} result must be local-only with empty claim_id")
        expect(result.get("definition") == definitions[cid], f"{cid} definition mismatch")
        expect(result.get("run_id") == tests.get("run_id") and result.get("revision") == tests.get("revision"),
               f"{cid} tests/result run mismatch")
        expect(result.get("checks") and all(c.get("status") == "passed" for c in result["checks"].values()),
               f"{cid} checks must all pass")
        for name in ("result.json", "report.md", "tests.json"):
            body = (folder / name).read_text(encoding="utf-8")
            for marker in ("secret-c1-value", "secret-bff-p", "good-alice", "BEGIN PRIVATE KEY"):
                if marker in body:
                    leaked.append(f"{cid}/{name}:{marker}")
    expect(not leaked, f"evidence leaks secrets: {leaked}")
    return {"checkedCards": 7, "leakMarkers": 0, "localOnly": True}


record("review_checklist_and_findings", check_review_checklist)
record("final_report_required_sections_and_table", check_final_report)
record("registry_claims_followups_and_progress_untouched", check_registry_and_progress)
record("evidence_triplet_completeness_and_redaction", check_evidence_completeness)

passed = sum(1 for v in cases.values() if v["status"] == "passed")
ok = not errors and passed == len(cases)
print(json.dumps({"task": "RM08", "ok": ok, "groups": {"ALL": cases}, "total_passed": passed,
                  "total_cases": len(cases), "errors": errors}, ensure_ascii=False))
sys.exit(0 if ok else 1)
