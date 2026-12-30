"""F07 offline generator checks: init-app, compose, check."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engineering/schemas"))
import validator as v  # noqa: E402

CLI = ROOT / "engineering/cli/main.py"
WORK_FIX = ROOT / "engineering/fixtures/workspace"

COPY_FILES = [
    "engineering/fixtures/manifests/platform-valid.yaml",
    "engineering/fixtures/manifests/module-dual.json",
    "engineering/fixtures/manifests/module-api-only.json",
    "engineering/fixtures/manifests/module-unlisted.json",
    "applications/sandbox-web/src/services/runtime.ts",
    "applications/sandbox-web/src/pages/Home.tsx",
    "applications/sandbox-web/config/config.ts",
    "applications/sandbox-web/tests/home.test.tsx",
    "applications/sandbox-web/package.json",
    "contracts/src/main/java/hh/contracts/Probe.java",
    "contracts/pom.xml",
    "platform/runtime/boot/src/main/java/hh/boot/Bootstrap.java",
    "platform/runtime/boot/src/test/java/hh/boot/ShellTest.java",
    "platform/runtime/boot/pom.xml",
    "foundation/web/core/schema/runtime-config.schema.json",
    "pnpm-lock.yaml",
    "build/web/toolchain/toolchain.json",
    "docs/plan/01.md",
    "docs/contracts/manifests.md",
    "package.json",
]


def run_cli(*args: str, cwd: Path | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, "-B", str(CLI), *args], cwd=str(cwd or ROOT),
                          capture_output=True, text=True, encoding="utf8", timeout=60, env=env)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"CLI produced no JSON: {proc.stderr[-500:]}")
    return proc.returncode, json.loads(lines[-1])


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def make_bundle_root(dest: Path) -> Path:
    for rel in COPY_FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    import yaml
    ws = yaml.safe_load((ROOT / "engineering/fixtures/manifests/workspace-valid.yaml").read_text("utf8"))
    ws["allowedWritePaths"] = list(ws["allowedWritePaths"]) + ["generated/", "workspace.lock.json"]
    (dest / "workspace.yaml").write_text(yaml.safe_dump(ws, allow_unicode=True, sort_keys=False), "utf8")
    return dest


def run(context) -> dict:
    if Path(context.get("root", "")).resolve() != ROOT:
        raise AssertionError("invalid root")
    groups = {key: {} for key in ("AC01", "AC02", "AC03")}

    # AC01: init-app + double compose consistency + provenance check + dependency graph + API template.
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        code, init = run_cli("init-app", "--root", str(temp), "--app-id", "demo-app", "--delivery", "ui")
        if code != 0 or not init.get("ok") or not (temp / "workspace.yaml").is_file():
            raise AssertionError(f"init-app failed: {code} {init}")
        groups["AC01"]["init_app_generated"] = "passed"

        code, first = run_cli("compose", "--root", str(temp))
        if code != 0 or not first.get("ok") or first.get("changed") is not True:
            raise AssertionError(f"first compose failed: {code} {first}")
        first_snapshot = snapshot(temp)
        code, second = run_cli("compose", "--root", str(temp))
        if code != 0 or not second.get("ok") or second.get("changed") is not False \
                or second.get("lockDigest") != first.get("lockDigest") or snapshot(temp) != first_snapshot:
            raise AssertionError(f"second compose not idempotent: {code} {second}")
        groups["AC01"]["double_compose_consistent"] = "passed"

        code, check = run_cli("check", "--root", str(temp))
        if code != 0 or not check.get("ok") or check.get("errors"):
            raise AssertionError(f"check failed: {code} {check}")
        if len(check.get("routes", [])) != 1 or len(check.get("entries", [])) != 1:
            raise AssertionError(f"check routes/entries missing: {check}")
        for kind in ("routes", "entries", "dependencies"):
            for item in check.get(kind, []):
                if not item.get("manifest") or not item.get("source"):
                    raise AssertionError(f"check provenance incomplete: {kind} {item}")
        if check["routes"][0]["source"] != "apps/demo-app/src/index.ts" \
                or check["routes"][0]["manifest"] != "apps/demo-app/hh-module.json":
            raise AssertionError(f"route provenance mismatch: {check['routes'][0]}")
        groups["AC01"]["check_provenance"] = "passed"

        # API delivery template works without UI resources.
        api_dir = temp / "api-only"
        api_dir.mkdir()
        code, init_api = run_cli("init-app", "--root", str(api_dir), "--app-id", "probe-api", "--delivery", "api")
        if code != 0 or not init_api.get("ok"):
            raise AssertionError(f"api init-app failed: {code} {init_api}")
        code, comp_api = run_cli("compose", "--root", str(api_dir))
        code2, chk_api = run_cli("check", "--root", str(api_dir))
        if code != 0 or code2 != 0 or not comp_api.get("ok") or not chk_api.get("ok"):
            raise AssertionError("api delivery compose/check failed")
        groups["AC01"]["api_delivery_init"] = "passed"

    # Dependency provenance with the F06 dual-module fixture (has optional dependency edge).
    with tempfile.TemporaryDirectory() as tmp:
        temp = make_bundle_root(Path(tmp))
        code, comp = run_cli("compose", "--root", str(temp))
        if code != 0 or not comp.get("ok") or comp.get("dependencies") != 1:
            raise AssertionError(f"bundle compose failed: {code} {comp}")
        code, chk = run_cli("check", "--root", str(temp))
        if code != 0 or not chk.get("ok") or len(chk.get("dependencies", [])) != 1:
            raise AssertionError(f"bundle check failed: {code} {chk}")
        dep = chk["dependencies"][0]
        if dep.get("capability") != "hh.probe.read" or dep.get("source") != \
                "engineering/fixtures/manifests/module-dual.json#capabilities[id=hh.sandbox.home].optionalDependencies[id=hh.probe.read]" \
                or not dep.get("manifest"):
            raise AssertionError(f"dependency provenance mismatch: {dep}")
        groups["AC01"]["dependency_source_provenance"] = "passed"

    # AC02: repeated init safe, existing directory conflict, invalid module rejected, offline/no secret copy.
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        code, first = run_cli("init-app", "--root", str(temp), "--app-id", "demo-app")
        before = snapshot(temp)
        code2, again = run_cli("init-app", "--root", str(temp), "--app-id", "demo-app")
        if code != 0 or code2 != 0 or again.get("changed") is not False or snapshot(temp) != before:
            raise AssertionError(f"repeat init-app not safe: {code2} {again}")
        groups["AC02"]["repeat_init_safe_exit"] = "passed"

    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        user_file = temp / "apps/demo-app/hh-module.json"
        user_file.parent.mkdir(parents=True)
        user_file.write_text("{\"handwritten\": true}\n", "utf8")
        before = snapshot(temp)
        code, conflict = run_cli("init-app", "--root", str(temp), "--app-id", "demo-app")
        if code == 0 or conflict.get("ok") is not False or snapshot(temp) != before \
                or (temp / "workspace.yaml").exists():
            raise AssertionError(f"existing directory not protected: {code} {conflict}")
        groups["AC02"]["existing_directory_conflict"] = "passed"

    before_repo = snapshot(WORK_FIX)
    code, invalid = run_cli("compose", "--root", str(ROOT),
                            "--workspace", "engineering/fixtures/workspace/workspace-invalid.yaml")
    if code == 0 or invalid.get("ok") is not False or snapshot(WORK_FIX) != before_repo \
            or (ROOT / "generated").exists() or (ROOT / "workspace.lock.json").exists():
        raise AssertionError(f"invalid module not rejected safely: {code} {invalid}")
    groups["AC02"]["invalid_module_rejected"] = "passed"

    cli_source = "\n".join((ROOT / p).read_text("utf8") for p in [
        "engineering/cli/main.py", "engineering/cli/workspace/common.py",
        "engineering/cli/workspace/init_app.py", "engineering/cli/workspace/compose.py",
        "engineering/cli/workspace/check.py"])
    import re
    forbidden = re.findall(r"\b(subprocess|socket|urllib|requests|http\.client|kubernetes|docker|kubectl|helm)\b", cli_source)
    if forbidden:
        raise AssertionError(f"CLI references online/cluster dependencies: {sorted(set(forbidden))}")
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        run_cli("init-app", "--root", str(temp), "--app-id", "demo-app")
        decoy = "should-not-copy-f07-secret"
        (temp / ".env").write_text(f"API_TOKEN={decoy}\n", "utf8")
        code, comp = run_cli("compose", "--root", str(temp))
        if code != 0:
            raise AssertionError(f"compose with decoy secret failed: {comp}")
        for rel in ("generated/resource-manifest.json", "generated/source-index.json", "workspace.lock.json"):
            if decoy in (temp / rel).read_text("utf8"):
                raise AssertionError(f"secret copied into {rel}")
        if not (temp / ".env").is_file() or decoy not in (temp / ".env").read_text("utf8"):
            raise AssertionError("decoy file was modified")
        parsed = json.loads((temp / "generated/resource-manifest.json").read_text("utf8"))
        if v.scan_secrets(parsed):
            raise AssertionError(f"generated manifest contains credential-like fields: {v.scan_secrets(parsed)[:2]}")
    groups["AC02"]["offline_no_cluster_no_secret_copy"] = "passed"

    # AC03: order swap same digest, unselected manifest ignored, out-of-bounds/undeclared input/old lock/hand-written conflict.
    with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
        a = make_bundle_root(Path(tmp1))
        b = make_bundle_root(Path(tmp2))
        import yaml
        ws = yaml.safe_load((a / "workspace.yaml").read_text("utf8"))
        ws2 = json.loads(json.dumps(ws))
        ws2["modules"] = list(reversed(ws2["modules"]))
        ws2["inputs"] = list(reversed(ws2["inputs"]))
        (b / "workspace.yaml").write_text(yaml.safe_dump(ws2, allow_unicode=True, sort_keys=False), "utf8")
        code1, c1 = run_cli("compose", "--root", str(a))
        code2, c2 = run_cli("compose", "--root", str(b))
        if code1 != 0 or code2 != 0 or c1.get("lockDigest") != c2.get("lockDigest"):
            raise AssertionError(f"order swap digest differs: {c1} vs {c2}")
        for rel in ("generated/resource-manifest.json", "generated/source-index.json", "workspace.lock.json"):
            if (a / rel).read_bytes() != (b / rel).read_bytes():
                raise AssertionError(f"order swap changed {rel}")
        groups["AC03"]["order_swap_same_digest"] = "passed"

        # Unlisted manifest sitting in the fixtures directory is ignored and untouched.
        unlisted = a / "engineering/fixtures/manifests/module-unlisted.json"
        unlisted_bytes = unlisted.read_bytes()
        code3, c3 = run_cli("compose", "--root", str(a))
        if code3 != 0 or c3.get("lockDigest") != c1.get("lockDigest") or unlisted.read_bytes() != unlisted_bytes:
            raise AssertionError("unselected manifest affected compose")
        groups["AC03"]["unselected_manifest_ignored"] = "passed"

        # Existing valid outputs then out-of-bounds module reference: reject and leave files untouched.
        good_snapshot = snapshot(a)
        mod = a / "engineering/fixtures/manifests/module-dual.json"
        original_mod = mod.read_text("utf8")
        doc = json.loads(original_mod)
        doc["sources"][0] = "../outside.ts"
        mod.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf8")
        after_mutation = snapshot(a)
        code, bad = run_cli("compose", "--root", str(a))
        if code == 0 or bad.get("ok") is not False or snapshot(a) != after_mutation:
            raise AssertionError(f"out-of-bounds reference not rejected safely: {code} {bad}")
        mod.write_text(original_mod, "utf8")
        groups["AC03"]["out_of_bounds_reference_not_overwritten"] = "passed"

        # Undeclared input: remove module from inputs, reject without touching valid outputs.
        ws_doc = yaml.safe_load((a / "workspace.yaml").read_text("utf8"))
        ws_doc["inputs"] = [p for p in ws_doc["inputs"] if not p.endswith("module-api-only.json")]
        (a / "workspace.yaml").write_text(yaml.safe_dump(ws_doc, allow_unicode=True, sort_keys=False), "utf8")
        bad_input_snapshot = snapshot(a)
        code, bad = run_cli("compose", "--root", str(a))
        if code == 0 or bad.get("ok") is not False or snapshot(a) != bad_input_snapshot:
            raise AssertionError(f"undeclared input not rejected safely: {code} {bad}")
        groups["AC03"]["undeclared_input_not_overwritten"] = "passed"

    # Old lock mismatch and handwritten generated-file conflict, each leaves every byte untouched.
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        run_cli("init-app", "--root", str(temp), "--app-id", "demo-app")
        code, comp = run_cli("compose", "--root", str(temp))
        if code != 0:
            raise AssertionError("setup compose failed")
        generated_before = {rel: (temp / rel).read_bytes() for rel in (
            "generated/resource-manifest.json", "generated/source-index.json")}
        lock_before = (temp / "workspace.lock.json").read_bytes()

        # Old lock differs from inputs: stale lock refusal keeps lock and generated files unchanged.
        lock_doc = json.loads(lock_before)
        lock_doc["inputs"][0]["digest"] = "sha256:" + "0" * 64
        stale_bytes = (json.dumps(lock_doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        (temp / "workspace.lock.json").write_bytes(stale_bytes)
        before = snapshot(temp)
        code, stale = run_cli("compose", "--root", str(temp))
        if code == 0 or stale.get("ok") is not False or snapshot(temp) != before:
            raise AssertionError(f"stale lock not rejected safely: {code} {stale}")
        (temp / "workspace.lock.json").write_bytes(lock_before)
        groups["AC03"]["old_lock_mismatch_not_overwritten"] = "passed"

        # Hand-written conflict in generated file aborts without overwriting anything.
        target = temp / "generated/source-index.json"
        target.write_text("# handwritten by user\n", "utf8")
        before = snapshot(temp)
        code, conflict = run_cli("compose", "--root", str(temp))
        if code == 0 or conflict.get("ok") is not False or snapshot(temp) != before or \
                target.read_text("utf8") != "# handwritten by user\n":
            raise AssertionError(f"handwritten conflict not protected: {code} {conflict}")
        groups["AC03"]["handwritten_conflict_not_overwritten"] = "passed"

    return groups


if __name__ == "__main__":
    print(json.dumps(run({"root": str(ROOT)}), ensure_ascii=False))