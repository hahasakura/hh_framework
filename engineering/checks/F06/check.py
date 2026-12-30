"""F06 manifest and workspace schema checks. Read-only; no repository writes."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engineering/schemas"))
import validator as v  # noqa: E402

FIX = ROOT / "engineering/fixtures/manifests"
SCHEMA_DIR = ROOT / "engineering/schemas"
SCHEMA_FILES = [
    "hh-module.schema.json", "platform.schema.json", "workspace.schema.json",
    "workspace-lock.schema.json", "verification-plan.schema.json",
]


def load(name: str):
    return v.load_structured(FIX / name)


def tree_hash(folder: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def expect_error(errors: list[dict], code: str, path_part: str, label: str) -> None:
    matches = [e for e in errors if e.get("code") == code and path_part in e.get("path", "")]
    if not matches:
        sample = [(e.get("code"), e.get("path")) for e in errors[:8]]
        raise AssertionError(f"{label}: expected {code} at {path_part}, got {sample}")


def run(context) -> dict:
    if Path(context.get("root", "")).resolve() != ROOT:
        raise AssertionError("invalid root")
    groups = {key: {} for key in ("AC01", "AC02", "AC03", "AC04", "EC331")}
    before = (tree_hash(FIX), tree_hash(SCHEMA_DIR))

    valid_dual = load("module-dual.json")
    valid_api = load("module-api-only.json")
    valid_platform = load("platform-valid.yaml")
    valid_workspace = load("workspace-valid.yaml")
    valid_lock = load("workspace.lock.json")
    valid_plan = load("verification-plan-valid.json")

    # AC01: schema files, dual-end app and no-UI module parse, single maintenance, sorted graph, explicit inputs, lock.
    from jsonschema import Draft202012Validator
    for schema_name in SCHEMA_FILES:
        schema = json.loads((SCHEMA_DIR / schema_name).read_text("utf8"))
        if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema" \
                or not str(schema.get("$id", "")).startswith("urn:hh:schema:"):
            raise AssertionError(f"schema header invalid: {schema_name}")
        Draft202012Validator.check_schema(schema)
    groups["AC01"]["schema_files_valid"] = "passed"

    dual_result = v.validate_module(valid_dual, ROOT)
    if dual_result["errors"]:
        raise AssertionError(f"dual-end module rejected: {dual_result['errors'][:3]}")
    groups["AC01"]["dual_end_app_parsed"] = "passed"

    api_result = v.validate_module(valid_api, ROOT)
    if api_result["errors"]:
        raise AssertionError(f"no-UI module rejected: {api_result['errors'][:3]}")
    groups["AC01"]["no_ui_module_parsed"] = "passed"

    platform_result = v.validate_platform(valid_platform, ROOT)
    if platform_result["errors"]:
        raise AssertionError(f"platform rejected: {platform_result['errors'][:3]}")
    groups["AC01"]["platform_declaration_parsed"] = "passed"

    bundle = v.validate_workspace_bundle(valid_workspace, valid_lock, ROOT)
    if bundle["errors"]:
        raise AssertionError(f"valid workspace rejected: {bundle['errors'][:4]}")
    if "hh.unlisted" in bundle["registry"]:
        raise AssertionError("unlisted manifest was loaded implicitly")
    if "hh.sandbox.home" not in bundle["registry"] or "hh.probe.read" not in bundle["registry"]:
        raise AssertionError("expected capability registry missing")
    groups["AC01"]["single_maintenance_location"] = "passed"
    groups["AC01"]["explicit_inputs_only"] = "passed"

    expected_graph = {
        "nodes": ["hh.probe.api", "hh.sandbox.ui"],
        "edges": [{"from": "hh.sandbox.ui", "to": "hh.probe.api",
                   "capability": "hh.probe.read", "version": "1.0.0", "optional": True}],
    }
    if bundle["graph"] != expected_graph:
        raise AssertionError(f"unexpected dependency graph: {bundle['graph']}")
    groups["AC01"]["sorted_dependency_graph"] = "passed"

    lock_result = v.validate_lock(valid_lock, ROOT)
    if lock_result["errors"]:
        raise AssertionError(f"valid workspace lock rejected: {lock_result['errors'][:3]}")
    groups["AC01"]["workspace_lock_valid"] = "passed"

    # AC02: unknown version, duplicate entry, missing resource, absolute path, out-of-bounds,
    # cyclic dependencies, plaintext credentials, capability version mismatch, undeclared explicit input.
    expect_error(v.validate_module(load("invalid-unknown-version.json"), ROOT)["errors"],
                 "UNSUPPORTED_SCHEMA_VERSION", "$.schemaVersion", "unknown version")
    groups["AC02"]["unknown_version"] = "passed"

    expect_error(v.validate_platform(load("invalid-duplicate-entry.yaml"), ROOT)["errors"],
                 "DUPLICATE_ENTRY", "$.entries[2].entryId", "duplicate entry")
    groups["AC02"]["duplicate_entry"] = "passed"

    expect_error(v.validate_module(load("invalid-missing-resource.json"), ROOT)["errors"],
                 "MISSING_RESOURCE", "$.sources[3]", "missing resource")
    groups["AC02"]["missing_resource"] = "passed"

    expect_error(v.validate_module(load("invalid-absolute-path.json"), ROOT)["errors"],
                 "ABSOLUTE_PATH", "$.paths[0]", "absolute path")
    groups["AC02"]["absolute_path"] = "passed"

    expect_error(v.validate_module(load("invalid-out-of-bounds.json"), ROOT)["errors"],
                 "OUT_OF_BOUNDS_REFERENCE", "$.sources[0]", "out of bounds")
    groups["AC02"]["out_of_bounds_reference"] = "passed"

    cycle_bundle = v.validate_workspace_bundle(load("invalid-workspace-cycle.yaml"), None, ROOT)
    expect_error(cycle_bundle["errors"], "DEPENDENCY_CYCLE", "$.modules", "dependency cycle")
    groups["AC02"]["cyclic_dependency"] = "passed"

    expect_error(v.validate_module(load("invalid-credentials.json"), ROOT)["errors"],
                 "PLAINTEXT_CREDENTIAL", "$.databasePassword", "plaintext credentials")
    groups["AC02"]["plaintext_credentials"] = "passed"

    version_bundle = v.validate_workspace_bundle(load("invalid-workspace-capability-version.yaml"), None, ROOT)
    expect_error(version_bundle["errors"], "CAPABILITY_VERSION_MISMATCH", "capabilities[0].version",
                 "capability version mismatch")
    groups["AC02"]["capability_version_mismatch"] = "passed"

    undeclared_ws = json.loads(json.dumps(valid_workspace))
    undeclared_ws["inputs"] = [p for p in undeclared_ws["inputs"] if not p.endswith("module-dual.json")]
    expect_error(v.validate_workspace(undeclared_ws, ROOT)["errors"], "UNDECLARED_INPUT",
                 "$.modules[0].manifest", "undeclared input")
    groups["AC02"]["undeclared_input"] = "passed"

    expect_error(v.validate_module(load("invalid-duplicate-capability.json"), ROOT)["errors"],
                 "DUPLICATE_CAPABILITY", "$.capabilities[1].id", "duplicate capability")
    groups["AC02"]["duplicate_capability"] = "passed"

    expect_error(v.validate_module(load("invalid-undeclared-path.json"), ROOT)["errors"],
                 "UNDECLARED_PATH", "$.sources[3]", "undeclared path")
    groups["AC02"]["undeclared_path"] = "passed"

    tampered_lock = json.loads(json.dumps(valid_lock))
    tampered_lock["inputs"][0]["digest"] = "sha256:" + "0" * 64
    expect_error(v.validate_lock(tampered_lock, ROOT)["errors"], "LOCK_DIGEST_MISMATCH",
                 "$.inputs[0].digest", "lock digest mismatch")
    groups["AC02"]["lock_digest_mismatch"] = "passed"

    # AC03: read-only API and side-effect action, missing write idempotency semantics, missing owner, pure API UI=false.
    if api_result["errors"] or valid_api["capabilities"][0]["idempotency"]["mode"] != "READ_ONLY":
        raise AssertionError("read-only API capability invalid")
    groups["AC03"]["read_only_api"] = "passed"

    side_effect = [a for a in valid_dual["actions"] if a["kind"] == "SIDE_EFFECT"]
    if len(side_effect) != 1 or side_effect[0]["audit"]["mode"] != "ALLOWLIST" \
            or not valid_dual["capabilities"][0]["idempotency"].get("semantics"):
        raise AssertionError("side-effect action metadata invalid")
    groups["AC03"]["side_effect_action"] = "passed"

    expect_error(v.validate_module(load("invalid-missing-idempotency.json"), ROOT)["errors"],
                 "WRITE_IDEMPOTENCY_MISSING", "$.capabilities[0].idempotency.semantics",
                 "missing write idempotency semantics")
    groups["AC03"]["missing_write_idempotency_field"] = "passed"

    expect_error(v.validate_module(load("invalid-missing-owner.json"), ROOT)["errors"],
                 "OWNER_MISSING", "$.capabilities[0].owner", "missing capability owner")
    groups["AC03"]["missing_owner_field"] = "passed"

    if valid_api["capabilities"][0]["delivery"]["UI"] is not False or valid_api["resources"]:
        raise AssertionError("pure API fixture must not require UI")
    groups["AC03"]["pure_api_without_ui"] = "passed"

    # AC04: pure API independent declaration and failure cases.
    if api_result["errors"] or not all(i["protocol"] == "HTTP" for i in valid_api["interfaces"]):
        raise AssertionError("pure API independent declaration invalid")
    groups["AC04"]["pure_api_independent"] = "passed"

    expect_error(v.validate_module(load("invalid-missing-source.json"), ROOT)["errors"],
                 "MISSING_SOURCE", "$.sources", "missing source")
    groups["AC04"]["missing_source"] = "passed"

    expect_error(v.validate_module(load("invalid-missing-primary.json"), ROOT)["errors"],
                 "PRIMARY_ACTION_MISSING", "$.actions", "missing primary action")
    groups["AC04"]["missing_primary_action"] = "passed"

    expect_error(v.validate_module(load("invalid-resource-cycle.json"), ROOT)["errors"],
                 "RESOURCE_CYCLE", "$.resources", "directory/resource cycle")
    groups["AC04"]["resource_directory_cycle"] = "passed"

    expect_error(v.validate_module(load("invalid-duplicate-method-path.json"), ROOT)["errors"],
                 "DUPLICATE_METHOD_PATH", "$.interfaces[3].path", "duplicate method path")
    groups["AC04"]["duplicate_method_path"] = "passed"

    expect_error(v.validate_module(load("invalid-undeclared-internal.json"), ROOT)["errors"],
                 "UNDECLARED_INTERNAL_INTERFACE", "$.actions[1].internalInterfaceId",
                 "undeclared internal interface")
    groups["AC04"]["undeclared_internal_interface"] = "passed"

    expect_error(v.validate_module(load("invalid-write-no-audit.json"), ROOT)["errors"],
                 "WRITE_AUDIT_POLICY_MISSING", "$.actions[1].audit", "write without audit policy")
    groups["AC04"]["write_without_audit_policy"] = "passed"

    # EC331: F05 reference and digest, reject second definition, verification plan schema.
    runtime_ref = valid_platform["config"]["runtimeConfig"]
    actual_digest = v.sha256_file(ROOT / v.RUNTIME_CONFIG_SCHEMA)
    if runtime_ref["digest"] != actual_digest or runtime_ref["schemaRef"] != v.RUNTIME_CONFIG_SCHEMA \
            or runtime_ref["schemaId"] != v.RUNTIME_CONFIG_ID:
        raise AssertionError("F05 runtime config reference invalid")
    groups["EC331"]["f05_reference_and_digest"] = "passed"

    expect_error(v.validate_platform(load("invalid-runtime-digest.yaml"), ROOT)["errors"],
                 "RUNTIME_CONFIG_DIGEST_MISMATCH", "$.config.runtimeConfig.digest",
                 "runtime digest mismatch")
    groups["EC331"]["runtime_digest_mismatch"] = "passed"

    import shutil
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        temp_root = Path(tmp)
        target = temp_root / v.RUNTIME_CONFIG_SCHEMA
        target.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / v.RUNTIME_CONFIG_SCHEMA, target)
        second = target.parent / "runtime-config-copy.json"
        shutil.copyfile(target, second)
        errors: list[dict] = []
        v.validate_runtime_config_reference(runtime_ref, "$.runtimeConfig", temp_root, errors)
        expect_error(errors, "DUPLICATE_RUNTIME_CONFIG_SCHEMA", "$.runtimeConfig.schemaRef",
                     "duplicate runtime config definition")
    groups["EC331"]["duplicate_runtime_schema_rejected"] = "passed"

    plan_result = v.validate_verification_plan(valid_plan, ROOT)
    if plan_result["errors"]:
        raise AssertionError(f"verification plan rejected: {plan_result['errors'][:3]}")
    groups["EC331"]["verification_plan_valid"] = "passed"

    expect_error(v.validate_verification_plan(load("invalid-plan-missing-window.json"), ROOT)["errors"],
                 "PLAN_WINDOW_MISSING", "$.observation.windowSeconds", "plan window missing")
    groups["EC331"]["plan_window_missing"] = "passed"

    expect_error(v.validate_verification_plan(load("invalid-plan-missing-unit.json"), ROOT)["errors"],
                 "PLAN_UNIT_MISSING", "$.metrics[0].unit", "plan unit missing")
    groups["EC331"]["plan_unit_missing"] = "passed"

    expect_error(v.validate_verification_plan(load("invalid-plan-missing-source.json"), ROOT)["errors"],
                 "PLAN_SOURCE_MISSING", "$.metrics[0].source", "plan source missing")
    groups["EC331"]["plan_source_missing"] = "passed"

    expect_error(v.validate_verification_plan(load("invalid-plan-missing-recovery.json"), ROOT)["errors"],
                 "PLAN_RECOVERY_MISSING", "$.recoveryPath", "plan recovery missing")
    groups["EC331"]["plan_recovery_missing"] = "passed"

    # Read-only proof: fixture and schema trees remain byte-identical after all accept/reject runs.
    after = (tree_hash(FIX), tree_hash(SCHEMA_DIR))
    if before != after:
        raise AssertionError("read-only validation changed manifest or schema files")
    groups["AC01"]["read_only_no_writes"] = "passed"
    return groups


if __name__ == "__main__":
    print(json.dumps(run({"root": str(ROOT)}), ensure_ascii=False))