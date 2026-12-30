"""Read the workspace build graph without executing build tools."""
import json
from graphlib import TopologicalSorter
from pathlib import Path

from docs.plan import plan

DEPS = {"contracts": [], "framework": ["hh-contracts"], "governance": [],
        "ui": ["hh-contracts"], "release": ["hh-contracts", "hh-framework"],
        "server": ["hh-contracts", "hh-framework", "hh-release-lib"]}
CENTERS = dict(zip("应用管理 身份认证 组织与权限 基础数据 通用业务 消息通知 流程协同 开放集成 安全治理 版本中心".split(),
                   "iam iam iam basic file message workflow open ops release".split()))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(root):
    base = root / "build/units"
    def read(name):
        path = base / name
        require(path.resolve() == path.absolute(), "linked descriptor")
        return plan.parse_json(path.read_text("utf8"))
    data = read("units.json")
    require(data["schema"] == 1 and data["units"] == {k: k + ".json" for k in DEPS}, "manifest")
    data["units"] = {key: read(name) for key, name in data["units"].items()}
    return data


def owner(data, path):
    path = plan.relative_path(path)
    hits = [(len(rule), unit["unit_id"]) for unit in data["units"].values()
            for rule in unit["paths"] if plan.within(path, rule)]
    require(hits, "unknown path")
    return max(hits)[1]


def validate(data):
    units = data["units"]
    require(units.keys() == DEPS.keys(), "unit count")
    paths, products, graph = set(), {}, {}
    for key, u in units.items():
        require(u["unit_id"] == "platform-" + key and u.get("owner", "").strip()
                and u["paths"] and u["produces"] and u["version_source"] and u["entry"], "unit metadata")
        require(u["boot"] == ("platform/runtime/boot/" if key == "server" else None), "boot")
        for path in u["paths"]:
            norm = plan.relative_path(path).casefold()
            require(norm not in paths, "duplicate path")
            paths.add(norm)
        for product in u["produces"]:
            require(product and product not in products, "duplicate product")
            products[product] = u["unit_id"]
    for key, u in units.items():
        require(owner(data, u["entry"]) == u["unit_id"], "build entry")
        require(set(u["consumes"]) <= products.keys(), "missing artifact")
        graph[u["unit_id"]] = [products[p] for p in u["consumes"]]
    order = list(TopologicalSorter(graph).static_order())
    for key, u in units.items():
        require(sorted(u["consumes"]) == sorted(DEPS[key]), "forbidden dependency")
    require(products.get("hh-server") == "platform-server" and
            products.get("hh-release-lib") == "platform-release" and
            data["distribution"]["owner"] == "platform-release" and
            set(data["distribution"]["after"]) == {"hh-server", "hh-ui", "release-web", "hh-checks"}
            <= products.keys(), "distribution")
    modules = data["modules"]
    require(set(modules) == set(CENTERS.values()), "module coverage")
    roles, sources = set(), set()
    for name, m in modules.items():
        require(m["unit"] == ("platform-release" if name == "release" else "platform-server")
                and m["sources"] and m["role"] not in roles and m["role"]
                and m["flag"] and m["port"] and m["assembly"] and type(m["present"]) is bool
                and owner(data, m["migration"]) == m["unit"], "module")
        roles.add(m["role"])
        for path in m["sources"]:
            require(owner(data, path) == m["unit"] and path not in sources, "module path")
            sources.add(path)
        require(set(m["allows"]) <= modules.keys(), "unknown module")
    list(TopologicalSorter({k: m["allows"] for k, m in modules.items()}).static_order())
    tables = set()
    require(len(data["centers"]) == len(CENTERS), "center count")
    require({c["name"]: c["writer"] for c in data["centers"]} == CENTERS, "writer")
    for c in data["centers"]:
        require(c["writes"] and c["capability"] and c["decision"], "center metadata")
        for table in c["writes"]:
            require(table.casefold() not in tables and table.startswith(c["writer"] + "."), "table writer")
            tables.add(table.casefold())
    entries = data["entries"]
    require(len(entries) == 7 and {e["prefix"] for e in entries} ==
            set("iam basic common workflow open ops release".split()), "entries")
    for e in entries:
        key = e["prefix"]
        require(e["code"] == key.upper() and e["route"] == "/" + ("admin" if key == "iam" else key)
                and e["modules"] == (["file", "message"] if key == "common" else [key])
                and e["unit"] == ("platform-release" if key == "release" else "platform-ui"), "route")
    return order
