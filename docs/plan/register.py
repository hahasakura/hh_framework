"""Maintainer-only local registry updates. No implicit claim or task execution."""
import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import plan
else:
    import plan


def append(data, cards, key, target, actor, reason, executor=None, entry=None, at=None):
    history = data.setdefault("history", [])
    history.append(dict(task=key, to=target, actor=actor, reason=reason, executor=executor,
                        entry=entry, at=at or datetime.now(timezone.utc).isoformat(),
                        previous=plan.digest(history[-1]) if history else ""))
    active, signed, enabled, _ = plan.replay(history, cards)
    data.update(active=active, accepted=signed, enabled=enabled)


def update(path, cards, directory, expected, key, target, actor, reason, executor=None, entry=None):
    lock = path.with_suffix(".lock")
    plan.require(path.is_file() and path.resolve() == path.absolute(), "登记路径异常")
    with lock.open("x") as guard:
        guard.write(str(os.getpid()))
    temp = None
    try:
        data = plan.parse_json(path.read_text("utf-8-sig"))
        plan.require(plan.digest(data) == expected, "登记已变更，请重新核对")
        verified, _ = plan.read_progress(path, cards, directory)
        plan.require(key in cards, "未知任务")
        card = cards[key]
        if target in {"执行中", "等待验证", "验证通过", "等待评审", "已验收"}:
            plan.expected(card, verified)
        if target == "已验收":
            plan.require(card["status"] == "等待评审", "仅有效待评审记录可签收")
        append(data, cards, key, target, actor, reason, executor, entry)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                         delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        _, invalid = plan.read_progress(temp, cards, directory)
        plan.require(key not in invalid, invalid.get(key))
        plan.require(plan.digest(plan.parse_json(path.read_text("utf-8-sig"))) == expected, "写入冲突")
        os.replace(temp, path)
        return plan.digest(data)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
        lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", nargs="?")
    parser.add_argument("target", nargs="?")
    for field in ("actor", "reason", "executor", "expected", "entry"):
        parser.add_argument("--" + field)
    args = parser.parse_args()
    path = plan.HERE / "progress.json"
    if not args.task:
        print(plan.digest(plan.parse_json(path.read_text("utf-8-sig"))))
        return
    entry = plan.parse_json(args.entry) if args.entry else None
    print(update(path, plan.read_cards(), plan.ROOT / ".hh-evidence", args.expected,
                 args.task, args.target, args.actor, args.reason, args.executor, entry))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(str(error))
