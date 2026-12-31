"""Offline counterexamples for the V3.3.4 planning baseline."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from docs import check_docs as docs
    from docs.plan import plan
finally:
    sys.path.pop(0)


class RevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = plan.read_cards()
        cls.spec = json.loads((docs.dirs[3] / "openapi.json").read_text("utf8"))
        cls.ops = {o["operationId"]: o for row in cls.spec["paths"].values() for o in row.values()}
        cls.save = cls.ops["API-027"]
        cls.request = cls.save["requestBody"]["content"]["application/json"]["example"]
        cls.preview = cls.save["responses"]["200"]["content"]["application/json"]["example"]

    def invalid(self, request=None, **fields):
        with self.assertRaises(ValueError):
            docs.check_vector(self.save, request or self.request, dict(self.preview, **fields), "API-027")

    def test_task_vectors(self):
        paths = list(docs.here.glob("*/*任务包/*.md"))
        self.assertEqual(len([p for p in paths if p.stem[5:] not in plan.STUDIO]), 108)
        self.assertEqual(len(paths), 164)
        paths += [docs.dirs[7]/"API测试规范.md", docs.dirs[7]/"前后端联调规范.md"]
        docs.check_vectors(self.spec, {p: docs.read(p) for p in paths})

    def missing_field(self, oid, name, request=False):
        op = self.ops["API-"+oid]
        body = op["requestBody"] if request else op["responses"]["200"]
        data = body["content"]["application/json"]
        example = deepcopy(data["example"])
        (example["roles"][0] if oid == "026" else example).pop(name)
        with self.assertRaises(ValueError):
            docs.sample(data["schema"], example, oid)

    def test_missing_bindings(self):
        self.missing_field("026", "bindings")
        self.missing_field("026", "binding_total")

    def test_theme_write(self):
        self.missing_field("025", "login_mode", True)

    def test_theme_read(self):
        self.missing_field("083", "fallback_mode")

    def test_version_mismatch(self):
        self.invalid(dict(self.request, expected_version=7))

    def test_new_role_version(self):
        req = deepcopy(self.request)
        req["role"]["version"] = req["expected_version"] = 0
        docs.check_vector(self.save, req, dict(self.preview, version=0), "create")

    def test_preview_version(self):
        self.invalid(version=7)

    def test_preview_overlap(self):
        self.invalid(blocked=self.preview["added"])

    def test_preview_missing(self):
        self.invalid(added=[])

    def test_preview_extra(self):
        self.invalid(blocked=["extra"])

    def test_reauthorization_wrong_bucket(self):
        req = deepcopy(self.request)
        req["binding_changes"][0]["operation"] = "REAUTHORIZE"
        self.invalid(req)

    def test_wrong_role(self):
        self.invalid(role_id="other")

    def test_time_separator(self):
        self.invalid(expires_at="2026-12-29X11:00:00+08:00")

    def test_compact_time(self):
        self.invalid(expires_at="20261229T110000+0800")

    def test_time_range(self):
        for bad in ("2026-02-29T01:02:03Z", "2026-01-01T01:02:03+08:60", "2026-01-01T01:02:03"):
            with self.subTest(value=bad):
                self.invalid(expires_at=bad)
        docs.check_vector(self.save, self.request, dict(self.preview, expires_at="2028-02-29T01:02:03.123+08:00"), "valid")

    def changed(self, name, needle, key, stable):
        original = Path.read_text
        def edit(path, *args, **kwargs):
            text = original(path, *args, **kwargs)
            return text.replace(needle, needle+"修订", 1) if path.name == name else text
        with patch.object(Path, "read_text", edit):
            new = plan.read_cards()
        self.assertNotEqual(new[key]["definition"], self.cards[key]["definition"])
        self.assertEqual(new[stable]["definition"], self.cards[stable]["definition"])

    def test_f09_authorization(self):
        self.changed("V3.3.3架构冻结修订.md", "API-027 对新增", "F09", "F05")

    def test_p06_authorization(self):
        self.changed("V3.3.3架构冻结修订.md", "服务端凭证绑定身份", "P06", "F05")

    def test_backend_guide(self):
        self.changed("接口实现规范.md", "DEV-04", "P05", "U08")

    def test_frontend_guide(self):
        self.changed("API调用规范.md", "DEV-04", "U08", "P05")

    def test_page_detail(self):
        self.changed("页面详细设计.md", "旧代默认不勾选", "U08", "P05")

    def release(self):
        card = self.cards["D07"]
        verified = plan.Verified()
        for code in card["scenario_ids"]:
            key = code.split("-")[1]
            if key != "D07":
                verified[key] = plan.digest(key)
                record = verified.records.setdefault(key, dict(
                    definition=self.cards[key]["definition"], proof=plan.digest([key]),
                    manifest=plan.digest("release"), suites={}))
                record["suites"][code] = plan.digest(code)
        result = plan.release_fields(card, verified)
        self.assertEqual(len(result["release_sources"]), 28)
        run = {"release_manifest_digest": result["release_manifest_digest"]}
        plan.check_release(None, card, verified, result, run)
        return card, verified, result, run

    def test_wrong_batch(self):
        card, verified, result, run = self.release()
        run["release_manifest_digest"] = plan.digest("old")
        with self.assertRaises(ValueError):
            plan.check_release(None, card, verified, result, run)

    def test_wrong_evidence(self):
        card, verified, result, run = self.release()
        for field in result["release_sources"]["EC332-P05-03"]:
            bad = deepcopy(result)
            bad["release_sources"]["EC332-P05-03"][field] = "wrong"
            with self.subTest(field=field), self.assertRaises(ValueError):
                plan.check_release(None, card, verified, bad, run)

    def test_missing_source(self):
        card, verified, result, run = self.release()
        del result["release_sources"]["EC332-P05-03"]
        with self.assertRaises(ValueError):
            plan.check_release(None, card, verified, result, run)

    def test_revoked_approval(self):
        card, verified, result, run = self.release()
        del verified["P05"]
        with self.assertRaises(ValueError):
            plan.check_release(None, card, verified, result, run)

    def test_named_cases(self):
        card = self.cards["D07"]
        self.assertEqual(sum(map(len, card["scenario_ids"].values())), 123)
        for code, ids in card["scenario_ids"].items():
            cases = dict.fromkeys(ids, "passed")
            plan.check_scenarios(card, code, cases)
            del cases[ids[0]]
            cases["unrelated"] = "passed"
            with self.subTest(code=code), self.assertRaises(ValueError):
                plan.check_scenarios(card, code, cases)

    def test_blocked_confirmation(self):
        preview = dict(self.preview, blocked=self.preview["added"], added=[])
        apply = dict(self.request, mode="APPLY", preview_ref=preview["preview_ref"])
        with self.assertRaisesRegex(ValueError, "阻断"):
            docs.check_confirmation(self.request, preview, apply)

    def test_switched_intent(self):
        apply = dict(self.request, mode="APPLY", preview_ref=self.preview["preview_ref"])
        for changed in (dict(apply, preview_ref="another"), dict(apply, binding_changes=[])):
            with self.assertRaisesRegex(ValueError, "意图"):
                docs.check_confirmation(self.request, self.preview, changed)

    def test_release_lock_replacement(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "D03").mkdir()
            lock = root / "D03" / "release.lock"
            lock.write_bytes(b"original")
            result = dict(release_manifest_digest=plan.hashlib.sha256(lock.read_bytes()).hexdigest())
            docs_card = self.cards["D03"]
            plan.check_release(root, docs_card, plan.Verified(), result, result)
            lock.write_bytes(b"replacement")
            with self.assertRaises(ValueError):
                plan.check_release(root, docs_card, plan.Verified(), result, result)
