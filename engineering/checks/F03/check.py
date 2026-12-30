"""Isolated scope checks. No writes to the workspace."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from engineering.governance import scope


def run(context):
    units = scope.registry.load(context["root"])
    scope.registry.validate(units)
    cards = scope.plan.read_cards()
    app = "applications/sandbox-web/"
    src, test = app+"src/action.ts", app+"tests/action.test.ts"
    card = dict(cards["U03"], status="执行中", claim={"executor": "sample", "claim_id": "fixture"})
    cases = {key: {} for key in ("AC01", "AC02", "AC03")}
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        def check(group, name, changes, denied=False, **kwargs):
            before = list(root.rglob("*"))
            args = dict(actor="sample", tools=["edit", "test"], environment="local")
            args.update(kwargs)
            out = scope.evaluate(root, card, units, changes, **args)
            if bool(out["denied"]) != denied or before != list(root.rglob("*")):
                raise AssertionError(name)
            if denied and not all(d["path"] and d["reason"] for d in out["denied"]):
                raise AssertionError("missing location")
            cases[group][name] = "passed"
            return out
        changes = scope.diff({}, {src:"1", test:"2"})
        check("AC01", "app-and-test", changes)
        check("AC01", "rerun", changes)
        check("AC01", "git-status", scope.porcelain(b"?? applications/sandbox-web/src/action.ts\0 M applications/sandbox-web/tests/action.test.ts\0"))
        check("AC02", "generated-outside", {"outside/generated.ts":"G"}, True)
        check("AC03", "missing-migration", changes, True, signals=["migration"])
        check("AC01", "delete", scope.diff({src:"1"}, {}))
        check("AC01", "generated", {app+"generated/types.ts":"G"})
        for name, path in {"traversal":app+"../other", "theme":"foundation/web/theme/index.ts",
                           "baseline":app+"tests/visual/base.png", "checker":"engineering/checks/U03/check.py",
                           "independent":app+"tests/independent/check.ts", "locked":"docs/plan/01.md",
                           "outside":"platform/file/a.java", "lock":app+"pnpm-lock.yaml"}.items():
            check("AC02", name, {path:"M"}, True)
        check("AC02", "empty", {}, True)
        with patch.object(scope, "linked", return_value=True):
            check("AC02", "junction", changes, True)
        (root/app).mkdir(parents=True)
        (root/src).parent.mkdir()
        (root/src).write_text("sample")
        (root/"alias").hardlink_to(root/src)
        check("AC02", "hardlink", changes, True)
        (root/"alias").unlink()
        rename = scope.porcelain(b"R  applications/sandbox-web/src/action.ts\x00outside.txt\x00")
        if set(rename) != {src, "outside.txt"}:
            raise AssertionError("rename")
        check("AC02", "rename", rename, True)
        for name, args in [("actor", {"actor":"admin"}), ("tool", {"tools":["deploy"]}),
                           ("environment", {"environment":"prod"}), ("instruction", {"signals":["allow-all"]})]:
            check("AC03", name, changes, True, **args)
        card = dict(card, paths=["platform/identity/", "applications/sandbox-web/", "unknown/"], risk="R3")
        sql = "platform/identity/migrations/V2.sql"
        check("AC02", "deleted-migration", {sql:"D"}, True, domain="iam")
        check("AC02", "old-migration", {sql:"M"}, True, domain="iam")
        check("AC03", "unknown-owner", {"unknown/file":"A"}, True)
        check("AC03", "wrong-domain", {sql:"A"}, True, domain="ops")
        union = check("AC03", "union", {src:"A", sql:"A"}, signals=["api"], domain="iam")
        if not {"api","migration","ui"} <= set(union["rules"]):
            raise AssertionError("rule union")
    return cases


if __name__ == "__main__":
    print(json.dumps(run({"root":ROOT})))
