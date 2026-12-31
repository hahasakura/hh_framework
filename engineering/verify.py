"""HH 本地统一验证入口：python engineering/verify.py <编号>。

按任务卡运行 `engineering/checks/<编号>/check.py`，把检查器输出的用例归一化并对照
任务卡定义的 required_checks / scenario_ids 校验，随后原子写入
`.hh-evidence/<编号>/{result.json,tests.json,report.md}`。
只做本地复核：不登记 progress.json、不签名、不部署；未知编号或非法参数退出 2，
验证失败退出 1。
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docs.plan import plan

FILES = {"result.json", "tests.json", "report.md"}
EVIDENCE = ROOT / ".hh-evidence"
DEFAULT_EXECUTOR = "codex"
AUTO_MARK = "<!-- hh-verify:auto -->"
# 构建产物与临时目录不进入快照，避免编译刷新导致证据无故过期
EXCLUDED_PARTS = {"target", "node_modules", "dist", "__pycache__", ".git", ".hh-tmp", ".playwright-cli"}
RUN_TIMEOUT = int(os.environ.get("HH_VERIFY_TIMEOUT", "1800"))


def snapshot(root, card, sources):
    """按任务卡范围对来源文件计算快照摘要。"""
    if not isinstance(sources, list) or not sources:
        raise ValueError("incomplete sources")
    return plan.snapshot(root, card, sources)


def card_sources(root, card, previous=()):
    """列出任务卡声明范围内的实存文件；合并旧证据来源以保留已删除文件。"""
    found = set()
    for entry in card["paths"]:
        base = root / entry.rstrip("/")
        if base.is_file() and not base.is_symlink():
            candidates = [base]
        elif base.is_dir():
            candidates = [p for p in base.rglob("*") if p.is_file() and not p.is_symlink()
                          and not any(part in EXCLUDED_PARTS for part in p.relative_to(root).parts[:-1])]
        else:
            candidates = []
        for path in candidates:
            rel = path.relative_to(root).as_posix()
            try:
                if plan.check_path(card, rel, root) == rel:
                    found.add(rel)
            except ValueError:
                continue
    for old in previous or ():
        if isinstance(old, str) and old:
            try:
                if plan.check_path(card, old, root) == old:
                    found.add(old)
            except ValueError:
                continue
    return sorted(found)


def execute(check_rel):
    """运行单卡检查器并解析其 JSON 输出，非零退出或不可用直接失败。"""
    command = [sys.executable, "-B", check_rel]
    try:
        proc = subprocess.run(command, cwd=ROOT, shell=False, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=RUN_TIMEOUT,
                              encoding="utf8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("runner unavailable") from None
    if proc.returncode:
        raise ValueError(f"runner exit {proc.returncode}")
    text = proc.stdout
    try:
        return plan.parse_json(text)
    except Exception:
        # 部分检查器会在 JSON 之前打印进度行，从最后一个对象行起解析
        lines = text.splitlines()
        for index in range(len(lines) - 1, -1, -1):
            if lines[index].lstrip().startswith("{"):
                return plan.parse_json("\n".join(lines[index:]))
        raise ValueError("invalid checker output") from None


def normalize(payload):
    """把两类检查器输出统一为 {检查键: {用例: 状态}}。

    兼容：(1) 直接映射 {检查键: {用例: "passed"}}；
    (2) 信封 {"task","ok","groups":{检查键:{用例:{"status":..,"detail":..}}}}。
    """
    if not isinstance(payload, dict):
        raise ValueError("invalid checker output")
    if "groups" in payload and isinstance(payload.get("groups"), dict) and "ok" in payload:
        if payload.get("ok") is not True:
            raise ValueError("checker reported failure")
        raw = payload["groups"]
    else:
        raw = payload
    groups = {}
    for key, cases in raw.items():
        if not isinstance(cases, dict):
            raise ValueError(f"invalid group {key}")
        groups[key] = {}
        for name, value in cases.items():
            state = value if isinstance(value, str) else (value.get("status") if isinstance(value, dict) else None)
            groups[key][name] = state
    return groups


def validate(card, groups):
    """校验覆盖范围：必需的检查键齐全、无用例组非空且全部 passed、场景用例齐全。"""
    if not isinstance(groups, dict) or not groups:
        raise ValueError("empty checks")
    if set(groups) != set(card["required_checks"]):
        raise ValueError("unexpected coverage")
    for key, cases in groups.items():
        if not isinstance(cases, dict) or not cases or any(
                not isinstance(k, str) or not k.strip() or v != "passed"
                for k, v in cases.items()):
            raise ValueError("invalid cases")
        plan.check_scenarios(card, key, cases)


def save(folder, files):
    """严格写入证据三件套：目录内不得存在其它文件（如签名）。"""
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


def write_evidence(folder, files):
    """原子写入指定的证据文件，保留目录内其它文件（截图、签名、人工报告等）。"""
    if folder.resolve() != folder.absolute() or not files or not set(files) <= FILES:
        raise ValueError("invalid destination")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        for name, text in files.items():
            (Path(tmp) / name).write_text(text, encoding="utf8")
        for name in ("tests.json", "report.md", "result.json"):
            if name in files:
                os.replace(Path(tmp) / name, folder / name)


def render_report(card, mode, run_id, environment, revision, command, elapsed, groups):
    """生成自动摘要报告；人工撰写的报告不会命中 AUTO_MARK，由调用方保留。"""
    lines = [AUTO_MARK, f"# {card['id']} {card['title']} 本地复核", "",
             f"{mode} · {run_id} · {environment}",
             f"执行人 {DEFAULT_EXECUTOR}，{card['risk']}，{card['owner']}决策，{card['reviewer']}复核。修订 {revision}",
             f"运行 `{command}`，退出 0，用时 {elapsed} 秒。", ""]
    if mode == "local-only":
        lines.append("仅供本地复核。上游未签收，本卡未领取，不可提审、签收或放行下游。")
    for key in card["required_checks"]:
        cases = groups[key]
        lines.append(f"- {key} 通过 {len(cases)} 项，{', '.join(cases)}")
    lines += ["", "文件清单见 result.json。未验证正式签名，未修改 docs/plan/progress.json。"]
    return "\n".join(lines) + "\n"


def verify(card_id):
    cards = plan.read_cards()
    state = plan.HERE / "progress.json"
    before = state.read_bytes()
    verified, _ = plan.read_progress(state, cards)
    card = cards[card_id]
    if card["status"] == "未启用":
        raise ValueError("not available")
    claim = card.get("claim") or {}
    if claim and card["status"] == "执行中":
        # 正式领取：必须上游已签收，签收链生成的模板字段保持原样
        result = plan.template(card, verified)
        mode = "claimed"
    elif not claim:
        # 本地开发例外：不伪造上游签收，也不写 progress.json
        mode = "local-only"
        result = dict(task=card_id, definition=card["definition"], rule_version=plan.RULE_VERSION,
                      upstream={}, executor=DEFAULT_EXECUTOR, claim_id="", checks={})
    else:
        raise ValueError("not available")
    check_rel = f"engineering/checks/{card_id}/check.py"
    if not (ROOT / check_rel).is_file():
        raise ValueError("missing checker")
    folder = EVIDENCE / card_id
    existing = folder / "result.json"
    if folder.resolve() != folder or existing.is_symlink():
        raise ValueError("invalid path")
    previous = []
    if existing.exists():
        old = plan.parse_json(existing.read_text("utf-8-sig"))
        if old.get("mode") != mode or old.get("claim_id") != result["claim_id"] or old.get("definition") != card["definition"]:
            raise ValueError("existing evidence")
        previous = old.get("sources") or []
    sources = card_sources(ROOT, card, previous)
    revision = snapshot(ROOT, card, sources)
    command = f"python -B {check_rel}"
    start = time.monotonic()
    payload = execute(check_rel)
    elapsed = round(time.monotonic() - start, 3)
    if isinstance(payload, dict) and "groups" in payload and payload.get("task") not in (None, card_id):
        raise ValueError("checker task mismatch")
    groups = normalize(payload)
    validate(card, groups)
    if state.read_bytes() != before or revision != snapshot(ROOT, card, sources) or (
            plan.read_cards()[card_id]["definition"] != card["definition"]):
        raise ValueError("inputs changed")
    environment = platform.system() + "-python-" + platform.python_version()
    run_id = f"{card_id}-{uuid.uuid4().hex}"
    result.update(mode=mode, revision=revision, sources=sources, run_id=run_id, environment=environment)
    run = {k: result[k] for k in ("task", "executor", "revision", "run_id", "environment")}
    run.update(suites={}, argv=command.split(), seconds=elapsed)
    for key in card["required_checks"]:
        cases = groups[key]
        result["checks"][key] = dict(command=command, status="passed", exit_code=0, tests=len(cases))
        run["suites"][key] = dict(command=command, exit_code=0, cases={name: "passed" for name in cases})
    report_path = folder / "report.md"
    existing_report = report_path.read_text("utf-8-sig") if report_path.is_file() else ""
    files = {
        "result.json": json.dumps(result, ensure_ascii=False, indent=2),
        "tests.json": json.dumps(run, ensure_ascii=False, indent=2),
    }
    # 人工报告保留；自动摘要或缺失时重新生成
    if not existing_report.strip() or AUTO_MARK in existing_report:
        files["report.md"] = render_report(card, mode, run_id, environment, revision, command, elapsed, groups)
    write_evidence(folder, files)
    print(mode, card_id, sum(len(groups[key]) for key in card["required_checks"]), "passed", elapsed, "s")


def main(args):
    if args in (["-h"], ["--help"]):
        print("python engineering/verify.py <编号>  |  0 passed, 1 failed, 2 invalid input; 仅本地证据，不签收")
        return 0
    if len(args) != 1 or not re.fullmatch(r"[A-Z]\d{2}", args[0]):
        return 2
    card_id = args[0]
    try:
        cards = plan.read_cards()
    except Exception:
        print("verification failed", file=sys.stderr)
        return 1
    if card_id not in cards:
        return 2
    try:
        verify(card_id)
    except Exception:
        print("verification failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
