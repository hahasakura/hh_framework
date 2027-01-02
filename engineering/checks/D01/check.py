#!/usr/bin/env python3
"""TASK-D01 检查器：构建可核对的底座发行包并验证 AC01/AC02/AC03/EC331/EC332。"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.cli.release import lock as L  # noqa: E402
from engineering.cli.release import package as P  # noqa: E402

REQUIRED = ("AC01", "AC02", "AC03", "EC331", "EC332-D01-01", "EC332")
CHECK_NOW = "2027-06-01T00:00:00Z"
EXPIRED_NOW = "2030-06-01T00:00:00Z"
BEFORE_NOW = "2026-12-31T00:00:00Z"


def _copy_pkg(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst


def _refresh_manifest(pkg_dir: Path, *, lock_obj: dict | None = None) -> None:
    lock_path = pkg_dir / "release-lock.json"
    if lock_obj is not None:
        lock_path.write_bytes(L.pretty_bytes(lock_obj))
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    manifest_path = pkg_dir / "MANIFEST.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock_bytes = lock_path.read_bytes()
    manifest["lockDigest"] = L.lock_digest(lock)
    manifest["batchId"] = lock.get("batchId")
    manifest["lockKeyId"] = (lock.get("signature") or {}).get("keyId")
    for item in manifest["files"]:
        if item["path"] == "release-lock.json":
            item["digest"] = L.sha256_bytes(lock_bytes)
            item["bytes"] = len(lock_bytes)
    manifest_path.write_bytes(L.pretty_bytes(manifest))


def _refresh_manifest_file(pkg_dir: Path, rel_path: str) -> None:
    manifest_path = pkg_dir / "MANIFEST.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = (pkg_dir / rel_path).read_bytes()
    found = False
    for item in manifest["files"]:
        if item["path"] == rel_path:
            item["digest"] = L.sha256_bytes(data)
            item["bytes"] = len(data)
            found = True
            break
    if not found:
        manifest["files"].append({"path": rel_path, "digest": L.sha256_bytes(data), "bytes": len(data)})
        manifest["files"].sort(key=lambda e: e["path"])
    manifest_path.write_bytes(L.pretty_bytes(manifest))


def _verify_error(pkg_dir: Path, anchor_path: Path, **kwargs) -> str:
    kwargs.setdefault("now", CHECK_NOW)
    try:
        P.verify_package(pkg_dir, anchor_path, **kwargs)
    except L.ReleaseError as exc:
        return exc.code
    raise AssertionError(f"预期校验失败但通过了: {pkg_dir}")


def _resync_batch_id(lock_obj: dict) -> None:
    """篡改锁内容后同步内容寻址批次号，使校验继续进入签名/绑定检查。"""
    core = copy.deepcopy(lock_obj)
    core.pop("batchId", None)
    core.pop("parentDigest", None)
    core.pop("signature", None)
    lock_obj["batchId"] = L.BATCH_PREFIX + L.sha256_bytes(L.canonical_bytes(core)).split(":", 1)[1][:16]


def _expect_release_error(fn, allowed: set[str], label: str) -> str:
    try:
        fn()
    except L.ReleaseError as exc:
        if exc.code not in allowed:
            raise AssertionError(f"{label}: 期望错误码 {sorted(allowed)}，实际 {exc.code}: {exc.message}")
        return exc.code
    raise AssertionError(f"{label}: 预期拒绝但通过了")


def run_all() -> dict[str, dict[str, dict]]:
    temp_root = Path(tempfile.mkdtemp(prefix="hh-d01-check-"))
    try:
        lock = L.load_lock_file(ROOT / L.LOCK_PATH)
        anchor_path = ROOT / L.TRUST_ANCHOR_PATH
        anchor = L.load_trust_anchor(anchor_path)
        key = json.loads((ROOT / "engineering" / "checks" / "D01" / "fixture-signing-key.json").read_text(encoding="utf-8"))
        key_path = ROOT / "engineering" / "checks" / "D01" / "fixture-signing-key.json"

        base_dist = temp_root / "base_dist"
        base_summary = P.create_package(
            ROOT, base_dist, lock=lock, trust_anchor_path=anchor_path,
            verify_after=False, now=CHECK_NOW,
        )
        base_archive = Path(base_summary["archivePath"])
        base_clean = temp_root / "base_clean"
        P.safe_extract_archive(base_archive, base_clean)
        base_verify = P.verify_package(base_clean, anchor_path, now=CHECK_NOW)
        if not base_verify.get("ok"):
            raise AssertionError("基线发行包校验失败")

        groups: dict[str, dict[str, dict]] = {key: {} for key in REQUIRED}

        def record(group: str, name: str, fn) -> None:
            try:
                detail = fn()
                groups[group][name] = {"status": "passed", "detail": json.dumps(detail, ensure_ascii=False) if isinstance(detail, (dict, list)) else str(detail)}
            except Exception as exc:  # noqa: BLE001
                groups[group][name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"[:1000]}

        # ---------------- AC01 ----------------
        def ac01_clean_unpack():
            clean_dir = temp_root / "ac01_clean"
            extracted = P.safe_extract_archive(base_archive, clean_dir)
            result = P.verify_package(clean_dir, anchor_path, now=CHECK_NOW)
            assert result["ok"] is True
            assert "no-real-credentials" in result["checks"]
            assert "signature-and-validity" in result["checks"]
            assert len(extracted) >= 100
            return {
                "cleanDir": "temp-fresh-directory",
                "archiveDigest": L.sha256_bytes(base_archive.read_bytes()),
                "batchId": result["batchId"],
                "fileCount": result["fileCount"],
                "checks": result["checks"],
            }

        def ac01_references():
            manifest = json.loads((base_clean / "MANIFEST.json").read_text(encoding="utf-8"))
            manifest_map = {item["path"]: item for item in manifest["files"]}
            assert len(manifest_map) == len(manifest["files"])
            for path, item in manifest_map.items():
                data = (base_clean / path).read_bytes()
                assert L.sha256_bytes(data) == item["digest"], path
                assert len(data) == item["bytes"], path
            lock_obj = json.loads((base_clean / "release-lock.json").read_text(encoding="utf-8"))
            source_check = L.verify_lock_source(ROOT, lock=lock_obj, trust_anchor_path=anchor_path, now=CHECK_NOW)
            assert source_check["ok"] is True and source_check["batchId"] == lock["batchId"]
            artifacts = {a["name"]: a["digest"] for a in lock_obj["validationPlan"]["artifacts"]}
            assert artifacts == L._expected_artifacts(lock_obj)
            assert len(lock_obj["units"]) == 6
            assert lock_obj["migrations"]["count"] == len(lock_obj["migrations"]["files"]) == 18
            assert lock_obj["chart"]["fileCount"] == len(lock_obj["chart"]["files"]) == 12
            assert lock_obj["routes"]["routeCount"] == 4
            assert lock_obj["image"]["singleBackend"] is True
            assert lock_obj["versionCenter"]["assembly"]["independentOfRuntimeApi"] is True
            assert lock_obj["versionCenter"]["assembly"]["runtimeApiCalls"] == []
            # 版本只读视图入口真实存在于包内并通过摘要校验
            entry = lock_obj["staticPackage"]["entry"]
            entry_package_path = next(e["packagePath"] for e in lock_obj["staticPackage"]["files"] if e["path"] == entry)
            entry_digest = L.sha256_bytes((base_clean / entry_package_path).read_bytes())
            assert entry_digest == lock_obj["staticPackage"]["entryDigest"]
            # 首次装配由独立流程读取锁与静态视图，不调用运行时接口
            assembly = P.assemble_version_center(base_clean, anchor_path, now=CHECK_NOW)
            assert assembly["mode"] == "signed-lock-files-only"
            assert assembly["independentOfRuntimeApi"] is True and assembly["runtimeApiCalls"] == []
            return {
                "verifiedFiles": len(manifest_map),
                "lockSourceMatch": True,
                "artifactBindings": sorted(artifacts),
                "units": len(lock_obj["units"]),
                "migrations": lock_obj["migrations"]["count"],
                "chartFiles": lock_obj["chart"]["fileCount"],
                "routes": lock_obj["routes"]["routeCount"],
                "assemblyDigest": assembly["assemblyDigest"],
            }

        def ac01_diff():
            diff = P.diff_package(base_clean, base_clean / "targets" / "hh-test.json", anchor_path, now=CHECK_NOW)
            assert diff["compatible"] is True
            fields = {item["field"]: item for item in diff["differences"]}
            for field in ("environment", "namespace", "host", "replicas"):
                assert field in fields, f"目标差异缺少字段 {field}"
            same = P.diff_package(base_clean, base_clean / "targets" / "hh-dev.json", anchor_path, now=CHECK_NOW)
            assert same["differenceCount"] == 0 and same["differences"] == []
            return {
                "sourceTarget": diff["package"]["sourceTarget"]["environment"],
                "requestedTarget": diff["requestedTarget"]["environment"],
                "compatible": diff["compatible"],
                "differenceCount": diff["differenceCount"],
                "fields": sorted(fields),
                "sameTargetDifferenceCount": same["differenceCount"],
            }

        def ac01_no_credentials():
            findings = P.scan_credentials(base_clean)
            assert findings == [], findings
            assert not (base_clean / "fixture-signing-key.json").exists()
            assert not (base_clean / "trust-anchor.json").exists()
            sample = (base_clean / "config" / "config.sample.yaml").read_text(encoding="utf-8")
            assert "-----BEGIN" not in sample and "AKIA" not in sample and "ghp_" not in sample
            lock_obj = json.loads((base_clean / "release-lock.json").read_text(encoding="utf-8"))
            assert lock_obj["publicConfig"]["credentialPolicy"] == "placeholder-only-no-real-credentials"
            assert lock_obj["package"]["credentialPolicy"] == "placeholder-only-no-real-credentials"
            return {"credentialFindings": [], "privateKeyIncluded": False, "trustAnchorIncluded": False, "configPolicy": lock_obj["package"]["credentialPolicy"]}

        record("AC01", "clean-unpack-offline-verify", ac01_clean_unpack)
        record("AC01", "all-references-and-digests", ac01_references)
        record("AC01", "target-environment-diff", ac01_diff)
        record("AC01", "no-real-credentials", ac01_no_credentials)

        # ---------------- AC02 ----------------
        def ac02_replace_artifact():
            mutated = _copy_pkg(base_clean, temp_root / "ac02_replace")
            values_path = mutated / "chart" / "values.yaml"
            values_path.write_text(values_path.read_text(encoding="utf-8") + "\n# 替换同名 Chart 制品\n", encoding="utf-8")
            _refresh_manifest_file(mutated, "chart/values.yaml")
            code = _verify_error(mutated, anchor_path)
            assert code == "ARTIFACT_DIGEST_MISMATCH", code
            return {"failureCode": code, "replacedPath": "chart/values.yaml"}

        def ac02_missing_entry():
            mutated = _copy_pkg(base_clean, temp_root / "ac02_missing_entry")
            (mutated / "config" / "config.sample.yaml").unlink()
            code1 = _verify_error(mutated, anchor_path)
            assert code1 == "PACKAGE_FILE_MISSING", code1
            mutated2 = _copy_pkg(base_clean, temp_root / "ac02_missing_entry_view")
            (mutated2 / "release-view" / "HHVersionCompare.tsx").unlink()
            code2 = _verify_error(mutated2, anchor_path)
            assert code2 == "PACKAGE_FILE_MISSING", code2
            return {"missingConfigEntryCode": code1, "missingViewEntryCode": code2}

        def ac02_temp_config():
            mutated = _copy_pkg(base_clean, temp_root / "ac02_temp_unregistered")
            (mutated / "config" / "local-config.tmp.yaml").write_text("featureFlags: {}\n", encoding="utf-8")
            code1 = _verify_error(mutated, anchor_path)
            assert code1 == "TEMP_CONFIG_IN_PACKAGE", code1
            mutated2 = _copy_pkg(base_clean, temp_root / "ac02_temp_registered")
            temp_file = mutated2 / "config" / "local-config.tmp.yaml"
            temp_file.write_text("featureFlags: {}\n", encoding="utf-8")
            _refresh_manifest_file(mutated2, "config/local-config.tmp.yaml")
            code2 = _verify_error(mutated2, anchor_path)
            assert code2 == "TEMP_CONFIG_IN_PACKAGE", code2
            mutated3 = _copy_pkg(base_clean, temp_root / "ac02_extra_non_temp")
            (mutated3 / "config" / "extra-config.yaml").write_text("featureFlags: {}\n", encoding="utf-8")
            code3 = _verify_error(mutated3, anchor_path)
            assert code3 == "UNREGISTERED_PACKAGE_FILE", code3
            return {"unregisteredTempCode": code1, "registeredTempCode": code2, "extraConfigCode": code3}

        record("AC02", "replace-artifact-rejected", ac02_replace_artifact)
        record("AC02", "missing-entry-rejected", ac02_missing_entry)
        record("AC02", "temp-config-rejected", ac02_temp_config)

        # ---------------- AC03 ----------------
        def ac03_clean_origin_integrity():
            result = P.verify_package(base_clean, anchor_path, now=CHECK_NOW)
            assert result["ok"] is True and result["keyId"] == L.KEY_ID
            assert "signature-and-validity" in result["checks"]
            source = L.verify_lock_source(ROOT, lock=lock, trust_anchor_path=anchor_path, now=CHECK_NOW)
            assert source["ok"] is True and source["batchId"] == lock["batchId"]
            return {
                "signatureKeyId": result["keyId"],
                "batchId": result["batchId"],
                "lockDigest": result["lockDigest"],
                "originSourceMatch": True,
                "checks": result["checks"],
            }

        def ac03_replace_lock():
            mutated = _copy_pkg(base_clean, temp_root / "ac03_replace_lock_tampered")
            lock_obj = json.loads((mutated / "release-lock.json").read_text(encoding="utf-8"))
            lock_obj["version"] = "9.9.9"
            (mutated / "release-lock.json").write_bytes(L.pretty_bytes(lock_obj))
            code1 = _verify_error(mutated, anchor_path)
            assert code1 in {"PACKAGE_FILE_DIGEST_MISMATCH", "LOCK_DIGEST_MISMATCH", "SIGNATURE_INVALID"}, code1
            # 用另一个真实签名锁替换（包含同一合成信任根的合法签名，但内容属于另一批次）
            changed_sample = (ROOT / L.CONFIG_SAMPLE_PATH).read_text(encoding="utf-8").replace("probeRefresh: false", "probeRefresh: true").encode("utf-8")
            other_lock = L.build_release_lock(
                ROOT, overrides={L.CONFIG_SAMPLE_PATH: changed_sample},
                parent_digest=L.lock_digest(lock), issued_at=lock["issuedAt"],
                expires_at=lock["expiresAt"], sign_key=key,
            )
            mutated2 = _copy_pkg(base_clean, temp_root / "ac03_replace_lock_signed_other")
            _refresh_manifest(mutated2, lock_obj=other_lock)
            code2 = _verify_error(mutated2, anchor_path)
            assert code2 in {
                "ARTIFACT_DIGEST_MISMATCH", "CONFIG_MISMATCH", "DERIVED_FILE_MISMATCH",
                "LOCK_DIGEST_MISMATCH", "SIGNATURE_INVALID",
            }, code2
            return {"tamperedLockCode": code1, "swappedSignedLockCode": code2, "swappedBatchId": other_lock["batchId"]}

        def ac03_same_name_artifact():
            mutated = _copy_pkg(base_clean, temp_root / "ac03_same_name_artifact")
            values_path = mutated / "chart" / "values.yaml"
            values_path.write_text(values_path.read_text(encoding="utf-8").replace('tag: "0.1.0"', 'tag: "9.9.9"'), encoding="utf-8")
            _refresh_manifest_file(mutated, "chart/values.yaml")
            code = _verify_error(mutated, anchor_path)
            assert code == "ARTIFACT_DIGEST_MISMATCH", code
            return {"failureCode": code, "replacedWithSameName": "chart/values.yaml"}

        def ac03_missing_signature():
            mutated = _copy_pkg(base_clean, temp_root / "ac03_missing_signature")
            lock_obj = json.loads((mutated / "release-lock.json").read_text(encoding="utf-8"))
            lock_obj.pop("signature", None)
            _refresh_manifest(mutated, lock_obj=lock_obj)
            code = _verify_error(mutated, anchor_path)
            assert code == "SIGNATURE_MISSING", code
            return {"failureCode": code}

        def ac03_unregistered_extra():
            mutated = _copy_pkg(base_clean, temp_root / "ac03_extra")
            extra = mutated / "extra" / "unlisted.bin"
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_bytes(b"unregistered package payload")
            code = _verify_error(mutated, anchor_path)
            assert code == "UNREGISTERED_PACKAGE_FILE", code
            return {"failureCode": code, "extraPath": "extra/unlisted.bin"}

        def ac03_path_traversal():
            mutated = _copy_pkg(base_clean, temp_root / "ac03_traversal")
            manifest = json.loads((mutated / "MANIFEST.json").read_text(encoding="utf-8"))
            manifest["files"].append({"path": "../outside.txt", "digest": "sha256:" + "0" * 64, "bytes": 1})
            (mutated / "MANIFEST.json").write_bytes(L.pretty_bytes(manifest))
            code1 = _verify_error(mutated, anchor_path)
            assert code1 == "PATH_TRAVERSAL", code1
            evil_archive = temp_root / "evil-traversal.tar.gz"
            with tarfile.open(evil_archive, "w:gz") as tar:
                info = tarfile.TarInfo(name="../escape.txt")
                payload = b"escape"
                info.size = len(payload)
                import io
                tar.addfile(info, io.BytesIO(payload))
            dest = temp_root / "evil_dest"
            code2 = _expect_release_error(lambda: P.safe_extract_archive(evil_archive, dest), {"PATH_TRAVERSAL"}, "archive-traversal")
            assert not (temp_root / "escape.txt").exists()
            return {"manifestTraversalCode": code1, "archiveTraversalCode": code2}

        record("AC03", "clean-origin-integrity", ac03_clean_origin_integrity)
        record("AC03", "replace-lock-rejected", ac03_replace_lock)
        record("AC03", "same-name-artifact-rejected", ac03_same_name_artifact)
        record("AC03", "missing-signature-rejected", ac03_missing_signature)
        record("AC03", "unregistered-extra-rejected", ac03_unregistered_extra)
        record("AC03", "path-traversal-rejected", ac03_path_traversal)

        # ---------------- EC331 ----------------
        def ec331_presign_plan_binding():
            base = copy.deepcopy(lock)
            base.pop("signature", None)
            missing = copy.deepcopy(base)
            missing["validationPlan"].pop("compatibility")
            assert L.validate_plan_fields(missing["validationPlan"])
            code_missing = _expect_release_error(lambda: L.sign_lock(missing, key), {"PLAN_INVALID"}, "missing-plan-field")
            bad_artifacts = copy.deepcopy(base)
            bad_artifacts["validationPlan"]["artifacts"][0]["digest"] = "sha256:" + "0" * 64
            code_artifact = _expect_release_error(lambda: L.sign_lock(bad_artifacts, key), {"ARTIFACT_BINDING_MISMATCH"}, "artifact-binding")
            bad_rule = copy.deepcopy(base)
            bad_rule["validationPlan"]["ruleDigest"] = "sha256:" + "1" * 64
            code_rule = _expect_release_error(lambda: L.sign_lock(bad_rule, key), {"PLAN_BINDING_MISMATCH"}, "rule-binding")
            bad_config = copy.deepcopy(base)
            bad_config["validationPlan"]["configVersion"] = "9.9.9"
            code_config = _expect_release_error(lambda: L.sign_lock(bad_config, key), {"PLAN_BINDING_MISMATCH"}, "config-binding")
            resigned = L.sign_lock(base, key)
            assert L.verify_signature(resigned, anchor, now=CHECK_NOW)["keyId"] == L.KEY_ID
            assert L.pretty_bytes(resigned) == (ROOT / L.LOCK_PATH).read_bytes()
            return {
                "missingFieldCode": code_missing,
                "artifactMismatchCode": code_artifact,
                "ruleMismatchCode": code_rule,
                "configVersionMismatchCode": code_config,
                "validSignatureVerified": True,
            }

        def ec331_revoked():
            revoked = json.loads(anchor_path.read_text(encoding="utf-8"))
            revoked["revokedKeyIds"] = [L.KEY_ID]
            revoked_path = temp_root / "revoked-anchor.json"
            revoked_path.write_text(json.dumps(revoked, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            code = _verify_error(base_clean, revoked_path)
            assert code == "KEY_REVOKED", code
            return {"failureCode": code, "revokedKeyIds": revoked["revokedKeyIds"]}

        def ec331_expired():
            code_expired = _verify_error(base_clean, anchor_path, now=EXPIRED_NOW)
            assert code_expired == "SIGNATURE_EXPIRED", code_expired
            code_early = _verify_error(base_clean, anchor_path, now=BEFORE_NOW)
            assert code_early == "SIGNATURE_NOT_YET_VALID", code_early
            return {"expiredCode": code_expired, "notYetValidCode": code_early, "checkedAt": EXPIRED_NOW}

        def ec331_replaced_target():
            bad_target = {"schemaVersion": "1.0", "environment": "hh-test", "namespace": "hh-test", "clusterId": "local-demo", "replicas": 1, "host": "hh-test.local.test", "tlsSecretName": "hh-entry-tls-k05"}
            code1 = _verify_error(base_clean, anchor_path, expected_target=bad_target)
            assert code1 == "TARGET_MISMATCH", code1
            mutated = _copy_pkg(base_clean, temp_root / "ec331_target_tampered")
            lock_obj = json.loads((mutated / "release-lock.json").read_text(encoding="utf-8"))
            lock_obj["target"]["namespace"] = "hh-test"
            _resync_batch_id(lock_obj)
            _refresh_manifest(mutated, lock_obj=lock_obj)
            code2 = _verify_error(mutated, anchor_path)
            assert code2 in {"SIGNATURE_INVALID", "TARGET_MISMATCH", "CONFIG_MISMATCH"}, code2
            mutated2 = _copy_pkg(base_clean, temp_root / "ec331_target_file_replaced")
            shutil.copyfile(mutated2 / "targets" / "hh-test.json", mutated2 / "targets" / "hh-dev.json")
            code3 = _verify_error(mutated2, anchor_path)
            assert code3 in {"PACKAGE_FILE_DIGEST_MISMATCH", "TARGET_MISMATCH", "ARTIFACT_DIGEST_MISMATCH"}, code3
            return {"expectedTargetCode": code1, "tamperedLockTargetCode": code2, "replacedTargetFileCode": code3}

        def ec331_replaced_config():
            mutated = _copy_pkg(base_clean, temp_root / "ec331_config_file_replaced")
            cfg = mutated / "config" / "config.sample.yaml"
            cfg.write_text(cfg.read_text(encoding="utf-8").replace("probeRefresh: false", "probeRefresh: true"), encoding="utf-8")
            code1 = _verify_error(mutated, anchor_path)
            assert code1 in {"PACKAGE_FILE_DIGEST_MISMATCH", "CONFIG_MISMATCH", "ARTIFACT_DIGEST_MISMATCH"}, code1
            mutated2 = _copy_pkg(base_clean, temp_root / "ec331_config_lock_tampered")
            lock_obj = json.loads((mutated2 / "release-lock.json").read_text(encoding="utf-8"))
            lock_obj["publicConfig"]["sample"]["featureFlags"]["probeRefresh"] = True
            _resync_batch_id(lock_obj)
            _refresh_manifest(mutated2, lock_obj=lock_obj)
            code2 = _verify_error(mutated2, anchor_path)
            assert code2 in {"SIGNATURE_INVALID", "CONFIG_MISMATCH"}, code2
            expected_sample = temp_root / "changed-config.sample.yaml"
            expected_sample.write_text((ROOT / L.CONFIG_SAMPLE_PATH).read_text(encoding="utf-8").replace("probeRefresh: false", "probeRefresh: true"), encoding="utf-8")
            code3 = _verify_error(base_clean, anchor_path, expected_config_sample_path=expected_sample)
            assert code3 == "CONFIG_MISMATCH", code3
            return {"replacedConfigFileCode": code1, "tamperedLockConfigCode": code2, "expectedConfigMismatchCode": code3}

        record("EC331", "pre-sign-plan-and-artifact-binding", ec331_presign_plan_binding)
        record("EC331", "revoked-signature-rejected", ec331_revoked)
        record("EC331", "expired-signature-rejected", ec331_expired)
        record("EC331", "replaced-target-rejected", ec331_replaced_target)
        record("EC331", "replaced-config-rejected", ec331_replaced_config)

        # ---------------- EC332-D01-01 repeat / change / immutable ----------------
        ec332_records: dict[str, dict] = {}

        def make_package_subset(name: str, lock_obj: dict, overrides: dict[str, bytes] | None = None):
            return P.create_package(
                ROOT, temp_root / name, lock=lock_obj, overrides=overrides,
                trust_anchor_path=anchor_path, verify_after=False, now=CHECK_NOW,
            )

        def ec332_repeat():
            before_lock_bytes = (ROOT / L.LOCK_PATH).read_bytes()
            summary_a = make_package_subset("repeat_a", lock)
            summary_b = make_package_subset("repeat_b", lock)
            assert summary_a["packageDigest"] == summary_b["packageDigest"]
            assert summary_a["batchId"] == summary_b["batchId"]
            assert summary_a["lockDigest"] == summary_b["lockDigest"]
            fresh = L.build_release_lock(
                ROOT, issued_at=lock["issuedAt"], expires_at=lock["expiresAt"],
                parent_digest=None, sign_key=key,
            )
            assert L.pretty_bytes(fresh) == before_lock_bytes
            assert (ROOT / L.LOCK_PATH).read_bytes() == before_lock_bytes
            rec = {
                "inputs": {"root": str(ROOT), "lockPath": L.LOCK_PATH, "lockDigest": L.lock_digest(lock)},
                "order": ["build-a", "build-b", "recompute-lock"],
                "beforeState": {"outputDirsEmpty": True, "lockBytesDigest": L.sha256_bytes(before_lock_bytes)},
                "afterState": {
                    "packageDigestA": summary_a["packageDigest"],
                    "packageDigestB": summary_b["packageDigest"],
                    "identicalPackages": True,
                    "lockBytesUnchanged": True,
                },
                "version": {"batchId": summary_a["batchId"], "lockDigest": summary_a["lockDigest"]},
                "exitCode": 0,
            }
            ec332_records["repeat"] = rec
            return rec

        def ec332_change():
            old_lock_digest = L.lock_digest(lock)
            old_lock_bytes = (ROOT / L.LOCK_PATH).read_bytes()
            changed_sample = (ROOT / L.CONFIG_SAMPLE_PATH).read_text(encoding="utf-8").replace("probeRefresh: false", "probeRefresh: true").encode("utf-8")
            new_lock = L.build_release_lock(
                ROOT, overrides={L.CONFIG_SAMPLE_PATH: changed_sample},
                issued_at=lock["issuedAt"], expires_at=lock["expiresAt"],
                parent_digest=old_lock_digest, sign_key=key,
            )
            summary = make_package_subset("change_new", new_lock, overrides={L.CONFIG_SAMPLE_PATH: changed_sample})
            verification = P.verify_package_archive(Path(summary["archivePath"]), anchor_path, now=CHECK_NOW)
            assert verification["ok"] is True
            assert new_lock["batchId"] != lock["batchId"]
            assert new_lock["parentDigest"] == old_lock_digest
            assert summary["lockDigest"] != L.lock_digest(lock)
            assert summary["packageDigest"] != base_summary["packageDigest"]
            assert (ROOT / L.LOCK_PATH).read_bytes() == old_lock_bytes
            rec = {
                "inputs": {
                    "changed": [L.CONFIG_SAMPLE_PATH],
                    "oldBatchId": lock["batchId"],
                    "oldLockDigest": old_lock_digest,
                    "oldPackageDigest": base_summary["packageDigest"],
                },
                "order": ["build-old-batch", "change-config-sample", "build-new-batch", "verify-new-package"],
                "beforeState": {"oldBatchId": lock["batchId"], "oldLockBytesDigest": L.sha256_bytes(old_lock_bytes)},
                "afterState": {
                    "oldBatchUnchanged": True,
                    "newBatchId": new_lock["batchId"],
                    "newLockDigest": summary["lockDigest"],
                    "newPackageDigest": summary["packageDigest"],
                    "parentDigestMatchesOld": new_lock["parentDigest"] == old_lock_digest,
                    "newPackageVerified": True,
                    "distinctPackage": True,
                },
                "version": {"batchId": new_lock["batchId"], "lockDigest": summary["lockDigest"], "parentDigest": new_lock["parentDigest"]},
                "exitCode": 0,
            }
            ec332_records["change"] = rec
            ec332_records["_new_lock"] = new_lock
            ec332_records["_new_summary"] = summary
            return rec

        def ec332_immutable():
            new_lock = ec332_records.get("_new_lock")
            new_summary = ec332_records.get("_new_summary")
            assert new_lock is not None and new_summary is not None, "change 场景未产生新批次"
            protected_dir = temp_root / "protected_batch"
            protected_dir.mkdir(parents=True, exist_ok=True)
            protected_lock = protected_dir / "release-lock.json"
            protected_lock.write_bytes(L.pretty_bytes(new_lock))
            before_hash = L.sha256_bytes(protected_lock.read_bytes())
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "engineering" / "cli" / "release" / "main.py"),
                 "batch", "--root", str(ROOT), "--lock-output", str(protected_lock),
                 "--sign-key", str(key_path)],
                cwd=str(ROOT), capture_output=True, text=True, check=False,
            )
            payload = json.loads(proc.stdout)
            assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
            assert payload.get("error", {}).get("code") == "BATCH_IMMUTABLE", payload
            assert controlled_hash(protected_lock) == before_hash
            changed_again = (ROOT / L.CONFIG_SAMPLE_PATH).read_text(encoding="utf-8").replace("probeRefresh: true", "probeRefresh: false").encode("utf-8")
            direct_code = _expect_release_error(
                lambda: L.write_batch_lock(ROOT, protected_lock, overrides={L.CONFIG_SAMPLE_PATH: changed_again}, previous_lock=lock, sign_key=key),
                {"BATCH_IMMUTABLE"}, "write-batch-immutable",
            )
            assert controlled_hash(protected_lock) == before_hash
            # 旧签名锁不得覆盖新批次：用旧锁文件替换新包中的锁，必须被校验拒绝
            new_clean = temp_root / "change_clean_for_old_lock"
            P.safe_extract_archive(Path(new_summary["archivePath"]), new_clean)
            (new_clean / "release-lock.json").write_bytes((ROOT / L.LOCK_PATH).read_bytes())
            old_lock_swap_code = _verify_error(new_clean, anchor_path)
            assert old_lock_swap_code in {
                "PACKAGE_FILE_DIGEST_MISMATCH", "LOCK_DIGEST_MISMATCH", "SIGNATURE_INVALID", "ARTIFACT_DIGEST_MISMATCH",
            }, old_lock_swap_code
            rec = {
                "inputs": {
                    "protectedLockPath": "temp-protected-batch/release-lock.json",
                    "protectedBatchId": new_lock["batchId"],
                    "attemptedReplacementBatchId": lock["batchId"],
                },
                "order": ["protect-new-batch", "attempt-cli-overwrite", "attempt-direct-overwrite", "attempt-old-lock-over-new-package"],
                "beforeState": {"protectedLockDigest": before_hash, "newBatchId": new_lock["batchId"]},
                "afterState": {
                    "protectedLockDigest": controlled_hash(protected_lock),
                    "unchanged": controlled_hash(protected_lock) == before_hash,
                    "cliRejected": True,
                    "directRejected": True,
                    "oldSignedLockRejectedByNewPackage": True,
                    "oldSignedLockRejectCode": old_lock_swap_code,
                },
                "version": {"batchId": new_lock["batchId"], "protectedBatchId": new_lock["batchId"], "oldBatchId": lock["batchId"]},
                "exitCode": 2,
                "directErrorCode": direct_code,
            }
            ec332_records["immutable"] = rec
            ec332_records.pop("_new_lock", None)
            ec332_records.pop("_new_summary", None)
            return rec

        def controlled_hash(path: Path) -> str:
            return L.sha256_bytes(path.read_bytes())

        record("EC332-D01-01", "repeat", ec332_repeat)
        record("EC332-D01-01", "change", ec332_change)
        record("EC332-D01-01", "immutable", ec332_immutable)

        # ---------------- EC332 ----------------
        def ec332_concurrent_order():
            def build_one(label: str):
                summary = make_package_subset(f"concurrent_{label}", lock)
                fresh = L.build_release_lock(ROOT, issued_at=lock["issuedAt"], expires_at=lock["expiresAt"], parent_digest=None, sign_key=key)
                return {
                    "label": label,
                    "batchId": summary["batchId"],
                    "packageDigest": summary["packageDigest"],
                    "lockDigest": L.lock_digest(fresh),
                    "lockBytesDigest": L.sha256_bytes(L.pretty_bytes(fresh)),
                    "exitCode": 0,
                }

            completion_order: list[str] = []
            results: dict[str, dict] = {}
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = {pool.submit(build_one, label): label for label in ("a", "b")}
                for future in as_completed(futures):
                    item = future.result()
                    results[item["label"]] = item
                    completion_order.append(item["label"])
            assert results["a"]["batchId"] == results["b"]["batchId"]
            assert results["a"]["packageDigest"] == results["b"]["packageDigest"]
            assert results["a"]["lockDigest"] == results["b"]["lockDigest"]
            rec = {
                "inputs": {"lockPath": L.LOCK_PATH, "workers": 2},
                "order": completion_order,
                "beforeState": {"concurrentOutputs": ["a", "b"]},
                "afterState": {
                    "sameBatchId": True,
                    "samePackageDigest": True,
                    "results": {k: {"batchId": v["batchId"], "packageDigest": v["packageDigest"], "exitCode": v["exitCode"]} for k, v in results.items()},
                },
                "version": {"batchId": results["a"]["batchId"], "lockDigest": results["a"]["lockDigest"]},
                "exitCode": 0 if all(v["exitCode"] == 0 for v in results.values()) else 1,
            }
            return rec

        def ec332_evidence_complete():
            required_fields = ("inputs", "order", "beforeState", "afterState", "version", "exitCode")
            summary = {}
            for scenario in ("repeat", "change", "immutable"):
                rec = ec332_records.get(scenario)
                assert isinstance(rec, dict), f"缺少 {scenario} 证据"
                for field in required_fields:
                    assert field in rec, f"{scenario} 缺少字段 {field}"
                assert rec["order"], f"{scenario} 缺少顺序"
                assert "batchId" in rec["version"], f"{scenario} 缺少版本"
                summary[scenario] = {"exitCode": rec["exitCode"], "batchId": rec["version"].get("batchId"), "order": rec["order"]}
            assert ec332_records["repeat"]["exitCode"] == 0
            assert ec332_records["change"]["exitCode"] == 0
            assert ec332_records["immutable"]["exitCode"] == 2
            assert ec332_records["change"]["inputs"]["oldBatchId"] != ec332_records["change"]["version"]["batchId"]
            return {"scenarios": summary, "immutableProtected": True, "ec332EvidenceComplete": True}

        record("EC332", "concurrent-order", ec332_concurrent_order)
        record("EC332", "scenario-evidence-complete", ec332_evidence_complete)
        return groups
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def main() -> int:
    errors: list[str] = []
    groups = {key: {} for key in REQUIRED}
    try:
        raw_groups = run_all()
        for key in REQUIRED:
            cases = (raw_groups or {}).get(key) or {}
            normalized: dict[str, dict] = {}
            for name, value in cases.items():
                if not isinstance(value, dict):
                    normalized[name] = {"status": "failed", "detail": "用例结果格式无效"}
                    continue
                status = value.get("status", "failed")
                normalized[name] = {
                    "status": "passed" if status == "passed" else "failed",
                    "detail": value.get("detail"),
                }
            groups[key] = normalized
            if not normalized:
                errors.append(f"{key} 无可执行用例")
            for name, item in normalized.items():
                if item["status"] != "passed":
                    errors.append(f"{key}/{name}: {str(item.get('detail') or '')[:300]}")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{type(exc).__name__}: {exc}")

    total = sum(len(items) for items in groups.values())
    passed = sum(1 for items in groups.values() for item in items.values() if item["status"] == "passed")
    ok = not errors and total > 0 and passed == total and all(groups[key] for key in REQUIRED)
    result = {
        "task": "D01",
        "ok": ok,
        "groups": groups,
        "total_passed": passed,
        "total_cases": total,
        "errors": errors,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
