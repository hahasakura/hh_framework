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


class FreezeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = plan.read_cards()
        cls.spec = json.loads((docs.dirs[3] / "openapi.json").read_text("utf8"))
        paths = cls.spec["paths"]
        save = paths["/v1/roles/save"]["post"]
        cls.req = save["requestBody"]["content"]["application/json"]
        cls.res = save["responses"]["200"]["content"]["application/json"]
        cls.status = paths["/v1/results"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]

    def invalid(self, **changes):
        with self.assertRaises(ValueError):
            docs.sample(self.req["schema"], dict(self.req["example"], **changes), "API-027")

    def test_add_remove(self):
        self.conflict("REMOVE", 2)

    def test_duplicate_add(self):
        self.conflict("ADD", 3)

    def test_duplicate_remove(self):
        self.conflict("REMOVE", 3, "REMOVE")

    def test_reauthorize_add(self):
        self.conflict("REAUTHORIZE", 2)

    def conflict(self, op, generation, first="ADD"):
        item = self.req["example"]["binding_changes"][0]
        self.invalid(binding_changes=[dict(item, operation=first),
                                     dict(item, operation=op, expected_generation=generation)])

    def test_empty_delta(self):
        self.invalid(binding_changes=[])

    def test_candidate(self):
        docs.check_binding(self.spec)

    def test_candidate_generation(self):
        spec = deepcopy(self.spec)
        query = spec["paths"]["/v1/resources"]["get"]
        output = query["responses"]["200"]["content"]["application/json"]
        output["schema"]["properties"]["items"]["items"]["required"].remove("generation")
        with self.assertRaises(ValueError):
            docs.check_binding(spec)

    def test_candidate_view(self):
        spec = deepcopy(self.spec)
        op = spec["paths"]["/v1/resources"]["get"]
        op["parameters"] = [p for p in op["parameters"] if p["name"] != "view"]
        with self.assertRaises(ValueError):
            docs.check_binding(spec)

    def test_missing_generation(self):
        self.invalid(binding_changes=[dict(operation="ADD", resource_id="x")])

    def test_zero_generation(self):
        self.invalid(binding_changes=[dict(operation="REMOVE", resource_id="x", expected_generation=0)])

    def test_reauthorize(self):
        body = deepcopy(self.req["example"])
        body["binding_changes"][0]["operation"] = "REAUTHORIZE"
        docs.sample(self.req["schema"], dict(body, mode="APPLY", preview_ref="pv1"), "APPLY")

    def test_preview_rejects_ref(self):
        self.invalid(preview_ref="old")

    def test_apply_requires_ref(self):
        self.invalid(mode="APPLY")

    def test_apply_empty_ref(self):
        self.invalid(mode="APPLY", preview_ref="")

    def test_preview_fields(self):
        for name in ("affected_member_count", "preview_ref", "expires_at", "blocked", "reauthorized"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                docs.sample(self.res["schema"], {k:v for k,v in self.res["example"].items() if k != name}, name)

    def test_apply_response(self):
        body = dict(mode="APPLY", role_id="r1", version=2, request_id="r")
        docs.sample(self.res["schema"], body, "APPLY")
        with self.assertRaises(ValueError):
            docs.sample(self.res["schema"], dict(body, preview_ref="p"), "APPLY")

    def test_applied(self):
        self.check_state("APPLIED", "result_ref", "reason_code")

    def test_failed(self):
        self.check_state("FAILED", "reason_code", "result_ref")

    def check_state(self, status, required, banned):
        body = dict(status=status, request_id="r")
        with self.assertRaises(ValueError):
            docs.sample(self.status, body, status)
        body[required] = "x"
        docs.sample(self.status, body, status)
        with self.assertRaises(ValueError):
            docs.sample(self.status, dict(body, **{banned:"x"}), status)

    def test_other_states(self):
        for status in ("PROCESSING", "UNKNOWN", "EXPIRED"):
            body = dict(status=status, request_id="r")
            docs.sample(self.status, body, status)
            for field in ("reason_code", "result_ref"):
                with self.assertRaises(ValueError):
                    docs.sample(self.status, dict(body, **{field:"x"}), status)

    def mutate(self, filename, needle, replacement):
        original = Path.read_text
        def edit(path, *args, **kwargs):
            text = original(path, *args, **kwargs)
            return text.replace(needle, replacement, 1) if path.name == filename else text
        with patch.object(Path, "read_text", edit):
            return plan.read_cards()

    def test_recovery_digest(self):
        after = self.mutate("V3.3.2架构冻结候选.md", "取消退出先恢复目录", "取消退出禁止恢复目录")
        for key in ("P04", "P05", "U07", "U08"):
            self.assertNotEqual(self.cards[key]["definition"], after[key]["definition"])
        self.assertEqual(self.cards["F05"]["definition"], after["F05"]["definition"])

    def test_test_digest(self):
        after = self.mutate("测试用例.md", "| TEST-028-AC01 |", "| TEST-028-AC01 | 修改预期")
        self.assertNotEqual(self.cards["P05"]["definition"], after["P05"]["definition"])
        self.assertEqual(self.cards["P04"]["definition"], after["P04"]["definition"])

    def test_governance_digest(self):
        after = self.mutate("V3.3.3架构冻结修订.md", "逐条验证", "修改验证")
        self.assertNotEqual(self.cards["D07"]["definition"], after["D07"]["definition"])

    def test_vector_digest(self):
        after = self.mutate("API测试规范.md", "TEST-API-027 |", "TEST-API-027 | 修改预期")
        self.assertNotEqual(self.cards["P05"]["definition"], after["P05"]["definition"])

    def test_missing_case(self):
        with self.assertRaises(ValueError):
            self.mutate("测试用例.md", "TEST-EC332-P04-01", "TEST-ORPHAN")

    def test_duplicate_case(self):
        with self.assertRaises(ValueError):
            self.mutate("测试用例.md", "TEST-EC332-P04-02", "TEST-EC332-P04-01")

    def test_wrong_owner(self):
        with self.assertRaises(ValueError):
            self.mutate("测试用例.md", "TEST-EC332-P04-01 | TASK-P04", "TEST-EC332-P04-01 | TASK-P05")

    def test_release_inventory(self):
        checks = self.cards["D07"]["required_checks"]
        ids = [x for x in checks if x.startswith("EC332-")]
        self.assertEqual(len(ids), 29)
        self.assertEqual(len(set(ids)), 29)
        for key, card in self.cards.items():
            self.assertTrue({x for x in card["required_checks"] if x.startswith("EC332-")} <= set(ids))
