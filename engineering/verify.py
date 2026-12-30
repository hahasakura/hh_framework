"""HH local verification. No registration, signing or deployment."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import uuid

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docs.plan import plan

SOURCES = ["engineering/verify.py", "engineering/checks/F02/check.py",
           "engineering/verification/test_verify.py", ".gitignore"]
COMMAND = ["python", "-I", "-B", SOURCES[1]]
FILES = {"result.json", "tests.json", "report.md"}


def snapshot(root, card):
    if any(not (root / p).is_file() for p in SOURCES):
        raise ValueError("incomplete sources")
    return plan.snapshot(root, card, SOURCES)


def execute():
    try:
        proc = subprocess.run([sys.executable, *COMMAND[1:]], cwd=ROOT, shell=False,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=180, encoding="utf8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("runner unavailable") from None
    if proc.returncode:
        raise ValueError(f"runner exit {proc.returncode}")
    return plan.parse_json(proc.stdout)


def validate(card, groups):
    if not isinstance(groups, dict) or set(groups) != set(card["required_checks"]):
        raise ValueError("unexpected coverage")
    for key, cases in groups.items():
        if not isinstance(cases, dict) or not cases or any(
                not isinstance(k, str) or not k.strip() or v != "passed"
                for k, v in cases.items()):
            raise ValueError("invalid cases")
        plan.check_scenarios(card, key, cases)
        if card.get("id") == "F02":
            required = {
                "AC01": {"empty_workspace", "write_and_repeat"},
                "AC02": {"invalid", "missing_tool", "rejections", "failure"},
                "AC03": {"removed", "withdrawn"},
                "V3-C04": {"tampering_is_transitive_and_branch_local", "changed_upstream_requires_reclaim"},
                "EC332": {"actual_checks_required_even_with_updated_digest", "old_or_changed_evidence_stays_invalid"},
            }
            if set(cases) != set(required.get(key, card["scenario_ids"].get(key, []))):
                raise ValueError("case mismatch")


def save(folder, files):
    if set(files) != FILES or folder.resolve() != folder.absolute():
        raise ValueError("invalid destination")
    folder.mkdir(parents=True, exist_ok=True)
    if any(p.name not in FILES or p.is_symlink() or not p.is_file()
           for p in folder.iterdir()):
        raise ValueError("protected evidence")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        for name, text in files.items():
            (Path(tmp) / name).write_text(text, encoding="utf8")
        for name in ("tests.json", "report.md", "result.json"):
            os.replace(Path(tmp) / name, folder / name)


def verify():
    cards = plan.read_cards()
    state = plan.HERE / "progress.json"
    before = state.read_bytes()
    verified, invalid = plan.read_progress(state, cards)
    card = cards["F02"]
    revision = snapshot(ROOT, card)
    if card["status"] == "执行中" and card["claim"]["executor"] == "codex":
        result = plan.template(card, verified)
        mode = "claimed"
    elif card["status"] == "等待 F01" and not card["claim"] and not invalid:
        # Explicit local development exception. Never synthesize upstream proof.
        mode = "local-only"
        result = dict(task="F02", definition=card["definition"], rule_version=plan.RULE_VERSION,
                      upstream={}, executor="codex", claim_id="", checks={})
    else:
        raise ValueError("not available")
    folder = ROOT / ".hh-evidence" / "F02"
    existing = folder / "result.json"
    if folder.resolve() != folder or existing.is_symlink():
        raise ValueError("invalid path")
    if existing.exists():
        old = plan.parse_json(existing.read_text("utf8"))
        if old.get("mode") != mode or old.get("claim_id") != result["claim_id"] or old.get("definition") != card["definition"]:
            raise ValueError("existing evidence")
    start = time.monotonic()
    groups = execute()
    elapsed = round(time.monotonic() - start, 3)
    validate(card, groups)
    if state.read_bytes() != before or revision != snapshot(ROOT, card) or (
            plan.read_cards()["F02"]["definition"] != card["definition"]):
        raise ValueError("inputs changed")
    result.update(mode=mode, revision=revision, sources=SOURCES, run_id="F02-" + uuid.uuid4().hex,
                  environment=platform.system() + "-python-" + platform.python_version())
    run = {k: result[k] for k in ("task", "executor", "revision", "run_id", "environment")}
    run.update(suites={}, argv=COMMAND, seconds=elapsed)
    command = " ".join(COMMAND)
    lines = ["# F02 统一测试入口", "", f"{mode} · {result['run_id']} · {result['environment']}",
             f"执行人 codex，R3，治理负责人决策，独立安全复核人复核。修订 {revision}",
             f"运行 `{command}`，退出 0，用时 {elapsed} 秒。", ""]
    if mode == "local-only":
        lines.append("仅供本地开发。F01 未签收，F02 未领取，不可提审、签收或放行下游。")
    for key, cases in groups.items():
        result["checks"][key] = dict(command=command, tests=len(cases), status="passed", exit_code=0)
        run["suites"][key] = dict(command=command, exit_code=0, cases=cases)
        label = "TEST-002-" + key if key.startswith("AC") else key
        lines.append(f"- {label} 通过 {len(cases)} 项，{', '.join(cases)}")
    lines += ["", "临时副本中移走证据或改写报告后，F02、F11 待重验，F01、K01 仍有效。重新签收 F02 后 F11 仍须重验。",
              "未知任务和发布参数退出 2，检查失败退出 1。示例输出 verification failed，原始输出不回显。",
              "文件清单见 result.json。无接口或迁移变化。未验证正式签名。回退仅撤本卡差异，保留原登记。"]
    save(folder, {"result.json": json.dumps(result, indent=2),
                  "tests.json": json.dumps(run, indent=2), "report.md": "\n".join(lines) + "\n"})
    print(mode, "F02", sum(map(len, groups.values())), "passed", elapsed, "s")


def main(args):
    if args in (["-h"], ["--help"]):
        print("python engineering/verify.py F02  |  0 checks passed, 1 error, 2 invalid input; no release")
        return 0
    if args != ["F02"]:
        return 2
    try:
        verify()
    except Exception:
        print("verification failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))