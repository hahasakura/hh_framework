"""Read-only ownership preflight. Only reviewed cards may supply authority."""
import argparse
import json
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from build.units import registry
from docs.plan import plan

RULES = {
    "code": ["unit", "scope"],
    "api": ["contract", "authorization", "audit"],
    "migration": ["single-writer", "upgrade", "recovery"],
    "ui": ["route-action", "visual", "accessibility"],
}
TOOLS = {"edit", "test", "read"}


def diff(before, after):
    for files in (before, after):
        if not isinstance(files, dict) or not all(isinstance(v, str) and v.strip() for v in files.values()):
            raise ValueError("invalid inventory")
    return {p: "A" if p not in before else "D" if p not in after else "M"
            for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)}


def porcelain(raw):
    changes = {}
    fields = iter(raw.split(b"\0"))
    for field in fields:
        if not field:
            continue
        xy, path = field[:2], field[3:].decode("utf8")
        if field[2:3] != b" " or b"U" in xy or xy in (b"AA", b"DD"):
            raise ValueError("unresolved diff")
        if b"R" in xy or b"C" in xy:
            changes[next(fields).decode("utf8")] = "D" if b"R" in xy else "M"
            changes[path] = "A"
        else:
            changes[path] = "D" if b"D" in xy else "A" if xy in (b"??", b"A ") else "M"
    return changes


def git_changes(root):
    raw = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                          "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                         cwd=root, capture_output=True, check=True, timeout=30).stdout
    return porcelain(raw)


def linked(root, path):
    current = root
    for part in path.split("/"):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                or stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
            return True
    return False


def classify(path):
    hits = {"code"}
    parts = set(path.split("/"))
    if parts & {"api", "contracts", "openapi"} or "openapi." in path or path.endswith("hh-module.json"):
        hits.add("api")
    if parts & {"migration", "migrations"} or path.endswith(".sql"):
        hits.add("migration")
    if parts & {"web", "applications", "account-web"} or path.endswith((".tsx", ".jsx", ".css", ".vue")):
        hits.add("ui")
    return hits


def inspect(root, card, units, path, op, domain):
    if (plan.relative_path(path) != path or any(PureWindowsPath(part).is_reserved() or "~" in part
                                                for part in path.split("/"))
            or op not in {"A","M","D","G"}):
        raise ValueError("invalid change")
    if linked(root, path):
        raise ValueError("linked path")
    plan.check_path(card, path, root)
    key = path.casefold()
    parts = key.split("/")
    if (parts[-1].startswith(".env.") or parts[-1].endswith(".lock.json")
            or set(parts) & {".git", ".env", "baselines", "independent", "visual", "__snapshots__"}
            or key.endswith((".lock", ".key", ".pfx", ".p12", ".snap"))
            or parts[-1] in {"pnpm-lock.yaml", "package-lock.json", "workspace.lock.json"}
            or key.startswith(("foundation/web/theme/", "engineering/verification/", "build/ci/",
                               "release/policies/", "engineering/verify.py"))):
        raise ValueError("protected review required")
    if key.startswith("engineering/checks/") and not (
            card["id"] in {"F03","F11"} and key.startswith("engineering/checks/"+card["id"].lower()+"/")):
        raise ValueError("independent checker")
    unit = registry.owner(units, path)
    if key.startswith("platform/") and unit == "platform-server":
        known = any(plan.within(path, source) for m in units["modules"].values() for source in m["sources"])
        if not known and not plan.within(path, "platform/runtime/boot/"):
            raise ValueError("unmapped module")
    if "migration" in classify(key):
        if op != "A":
            raise ValueError("immutable migration")
        module = units["modules"].get(domain)
        if not module or not plan.within(path, module["migration"]) or module["unit"] != unit:
            raise ValueError("migration owner")
    return unit


def evaluate(root, card, units, changes, actor, tools, environment, signals=(), domain=None):
    rules = {"code"}
    allowed, denied, owners = [], [], {}
    claim = card.get("claim") or {}
    authorized = (card.get("status") == "执行中" and claim.get("claim_id") and actor and actor == claim.get("executor")
                  and environment == "local" and bool(tools) and set(tools) <= TOOLS
                  and not set(signals).difference(RULES))
    rules.update(set(signals).intersection(RULES))
    if not changes:
        denied.append(dict(path="<diff>", reason="empty diff"))
    if "migration" in rules and not any("migration" in classify(p.casefold()) for p in changes):
        denied.append(dict(path="<migration>", reason="missing migration path"))
    for path, op in sorted(changes.items()):
        rules.update(classify(path.casefold()))
        try:
            unit = inspect(root, card, units, path, op, domain)
            if not authorized:
                raise ValueError("claim, tool, environment or signal rejected")
            owners[path] = unit
            allowed.append(path)
        except (ValueError, OSError, RuntimeError) as exc:
            denied.append(dict(path=path, reason=str(exc) if isinstance(exc, ValueError) else "unsafe path"))
    return dict(task=card["id"], definition=card["definition"], risk=card["risk"],
                decision=card["owner"], reviewer=card["reviewer"], paths=card["paths"],
                tools=sorted(TOOLS), environment=environment, requested_tools=sorted(tools), stop="any denial or missing review", rules=sorted(rules),
                required=sorted({t for rule in rules for t in RULES[rule]} | set(card["required_checks"])),
                allowed=allowed, denied=denied, owners=owners)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--tool", action="append", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--signal", action="append", default=[])
    parser.add_argument("--domain")
    parser.add_argument("--inventory", action="store_true", help="read before/after JSON from stdin without Git")
    args = parser.parse_args()
    cards = plan.read_cards()
    plan.read_progress(plan.HERE / "progress.json", cards)
    units = registry.load(ROOT)
    registry.validate(units)
    if args.inventory:
        if (ROOT / ".git").exists():
            raise ValueError("use actual Git changes")
        data = plan.parse_json(sys.stdin.read())
        changes = diff(data["before"], data["after"])
    else:
        if not (ROOT / ".git").exists():
            raise ValueError("missing repository")
        changes = git_changes(ROOT)
    result = evaluate(ROOT, cards[args.task], units, changes, args.actor, args.tool,
                      args.environment, args.signal, args.domain)
    print(json.dumps(result, ensure_ascii=True))
    return int(bool(result["denied"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, StopIteration, subprocess.SubprocessError):
        print("Invalid scope input or unavailable baseline", file=sys.stderr)
        sys.exit(2)
