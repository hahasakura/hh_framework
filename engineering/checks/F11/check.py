import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from build.units import registry as reg


def run(context):
    root = context["root"]
    data = reg.load(root)
    order = reg.validate(data)
    if len(order) != 6 or order.index("platform-release") > order.index("platform-server"):
        raise AssertionError(order)
    if reg.owner(data, "platform/identity/web/products/index.tsx") != "platform-ui":
        raise AssertionError("specific path")
    cases = {}
    with TemporaryDirectory() as tmp:
        try:
            reg.load(Path(tmp))
        except FileNotFoundError:
            if list(Path(tmp).iterdir()):
                raise AssertionError("unexpected writes")
            cases["empty"] = "passed"
        else:
            raise AssertionError("empty")
    for name, mutate in {
        "missing-owner": lambda d: d["units"]["server"].pop("owner"),
        "duplicate-path": lambda d: d["units"]["ui"]["paths"].append("platform/"),
        "duplicate-table": lambda d: d["centers"][1]["writes"].append(d["centers"][0]["writes"][0]),
        "cycle": lambda d: d["units"]["release"]["consumes"].append("hh-server"),
        "reverse": lambda d: d["units"]["governance"]["consumes"].append("hh-server"),
        "second-host": lambda d: d["units"]["ui"].update(boot="other"),
        "wrong-module": lambda d: d["modules"]["iam"].update(unit="platform-ui"),
        "entry": lambda d: d["entries"].pop(),
        "module-cycle": lambda d: d["modules"]["iam"]["allows"].append("workflow"),
    }.items():
        copy = deepcopy(data)
        mutate(copy)
        try:
            reg.validate(copy)
        except ValueError:
            cases[name] = "passed"
        else:
            raise AssertionError(name)
    if data != reg.load(root):
        raise AssertionError("source changed")
    return {"AC01": {"unit-graph": "passed", "specific-path": "passed"}, "AC02": cases}


if __name__ == "__main__":
    print(json.dumps(run({"root": ROOT})))
