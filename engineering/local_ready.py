"""本地就绪计算：按本地通过的证据集合与依赖图列出下一张可执行任务卡。

正式 `plan.py ready` 以签收登记（progress.json）为准，本地复核模式下没有输出。
本脚本只读 `.hh-evidence/<编号>/` 与 `docs/plan/plan.py`，不写任何文件、不登记进度、
不替代签收；仅用于本地开发时挑下一张依赖已就绪的卡。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docs.plan import plan

EVIDENCE = ROOT / ".hh-evidence"


def evidence_state(root, card):
    """核对单张卡的本地证据，返回 passed / fresh / reasons / changed。

    passed：证据齐全、每个 required_checks 均有全部 passed 的用例，且任务定义未漂移；
    fresh：result.json 的来源快照仍与当前文件字节一致（否则提示重跑 verify 刷新）。
    """
    info = {"passed": False, "fresh": False, "reasons": [], "changed": []}
    folder = root / ".hh-evidence" / card["id"]
    res_path, run_path = folder / "result.json", folder / "tests.json"
    if not res_path.is_file() or not run_path.is_file():
        info["reasons"].append("缺少 result.json 或 tests.json")
        return info
    try:
        result = plan.parse_json(res_path.read_text(encoding="utf-8-sig"))
        run = plan.parse_json(run_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        info["reasons"].append(f"证据无法解析：{exc}")
        return info
    if result.get("task") != card["id"]:
        info["reasons"].append("任务编号不符")
    if result.get("definition") != card["definition"]:
        info["reasons"].append("任务定义已变化，需重验")
    checks = result.get("checks")
    if not isinstance(checks, dict) or not set(card["required_checks"]) <= set(checks):
        info["reasons"].append("未覆盖全部 required_checks")
        return info
    for key, row in checks.items():
        if not (isinstance(row, dict) and row.get("status") == "passed"
                and type(row.get("exit_code")) is int and row["exit_code"] == 0
                and type(row.get("tests")) is int and row["tests"] > 0
                and isinstance(row.get("command"), str) and row["command"].strip()):
            info["reasons"].append(f"{key} 未通过或字段不完整")
    suites = run.get("suites")
    if not isinstance(suites, dict) or set(suites) != set(checks):
        info["reasons"].append("tests.json 与 result.json 覆盖不一致")
        return info
    for key, suite in suites.items():
        cases = suite.get("cases") if isinstance(suite, dict) else None
        if not (isinstance(cases, dict) and suite.get("command") == checks[key].get("command")
                and suite.get("exit_code") == 0 and len(cases) == checks[key].get("tests")
                and all(v == "passed" for v in cases.values())):
            info["reasons"].append(f"{key} 用例失败或用例数不符")
            continue
        try:
            plan.check_scenarios(card, key, cases)
        except ValueError as exc:
            info["reasons"].append(f"{key} 场景用例缺失：{exc}")
    if not info["reasons"]:
        info["passed"] = True
    # 快照新鲜度：来源文件与记录摘要逐个比对
    sources = result.get("sources")
    try:
        fresh = isinstance(sources, list) and sources and plan.snapshot(root, card, sources) == result.get("revision")
    except Exception:  # noqa: BLE001
        fresh = False
    info["fresh"] = bool(fresh)
    if not fresh:
        marker = res_path.stat().st_mtime
        for name in sources or []:
            path = root / name
            if not path.is_file() or path.stat().st_mtime > marker:
                info["changed"].append(name)
        info["reasons"].append("来源快照与当前文件不一致，需重跑 verify 刷新")
    return info


def compute(root=None):
    """汇总本地证据状态，返回 passed / stale / invalid / ready / blocked。"""
    root = Path(root or ROOT)
    cards = plan.read_cards()
    try:
        # 读取登记以获得 未启用 / 已验收 等状态；签收链为空时不影响本地计算
        plan.read_progress(plan.HERE / "progress.json", cards)
    except Exception:  # noqa: BLE001
        pass
    states = {cid: evidence_state(root, card) for cid, card in cards.items()
              if (root / ".hh-evidence" / cid).is_dir()}
    passed = sorted(cid for cid, st in states.items() if st["passed"])
    passed_set = set(passed)
    stale = [{"id": cid, "changed": st["changed"]} for cid, st in sorted(states.items())
             if st["passed"] and not st["fresh"]]
    invalid = [{"id": cid, "reasons": st["reasons"]} for cid, st in sorted(states.items()) if not st["passed"]]
    order = {m: i for i, m in enumerate(plan.MILESTONES)}
    ready, blocked = [], []
    for cid, card in cards.items():
        if cid in passed_set or card.get("status") == "未启用":
            continue
        missing = [r for r in card["requires"] if r not in passed_set]
        item = {"id": cid, "title": card["title"], "milestone": card.get("milestone", ""),
                "risk": card["risk"], "requires": card["requires"],
                "checker": (root / "engineering/checks" / cid / "check.py").is_file()}
        if not missing:
            ready.append(item)
        else:
            blocked.append(dict(item, missing=missing))
    ready.sort(key=lambda x: (order.get(x["milestone"], 99), x["id"]))
    blocked.sort(key=lambda x: (order.get(x["milestone"], 99), x["id"]))
    return {"passed": passed, "stale": stale, "invalid": invalid, "ready": ready, "blocked": blocked}


def render(summary, show_all=False):
    lines = [f"本地证据通过 {len(summary['passed'])} 张：{' '.join(summary['passed'])}"]
    if summary["stale"]:
        lines.append(f"快照待刷新 {len(summary['stale'])} 张（依赖已计入完成，建议先重跑 verify）：")
        for item in summary["stale"]:
            sample = "、".join(item["changed"][:3]) or "来源文件已变更"
            more = f" 等{len(item['changed'])}个" if len(item["changed"]) > 3 else ""
            lines.append(f"  {item['id']}  {sample}{more} → python -B engineering/verify.py {item['id']}")
    if summary["invalid"]:
        lines.append(f"证据无效 {len(summary['invalid'])} 张：")
        for item in summary["invalid"]:
            lines.append(f"  {item['id']}  {'；'.join(item['reasons'])}")
    lines.append(f"就绪（前置均已完成）{len(summary['ready'])} 张：")
    for item in summary["ready"]:
        lines.append(f"  {item['id']}  {item['title']}  {item['milestone']} {item['risk']}  "
                     f"检查器={'有' if item['checker'] else '无'}")
    if show_all:
        lines.append(f"未就绪 {len(summary['blocked'])} 张：")
        for item in summary["blocked"]:
            lines.append(f"  {item['id']}  {item['title']}  缺少 {' '.join(item['missing'])}")
    lines.append("提示：本地复核不等于签收，执行后运行 python -B engineering/verify.py <编号> 固化证据。")
    return "\n".join(lines)


def main(argv):
    if "-h" in argv or "--help" in argv:
        print("python -B engineering/local_ready.py [--json] [--all]  "
              "按本地通过证据计算就绪任务卡；只读，不登记不签收")
        return 0
    flags = set(argv)
    if flags - {"--json", "--all"}:
        return 2
    summary = compute(ROOT)
    if "--json" in flags:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render(summary, show_all="--all" in flags))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
