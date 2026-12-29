"""V3.3.5: exercise actual card definitions without writing project inputs."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from docs.plan import plan
finally:
    sys.path.pop(0)


class BaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = plan.read_cards()

    def mutate(self, filename, edit):
        read = Path.read_text
        def replace(path, *args, **kwargs):
            text = read(path, *args, **kwargs)
            if path.name != filename:
                return text
            revised = edit(text)
            self.assertNotEqual(text, revised)
            return revised
        with patch.object(Path, "read_text", replace):
            after = plan.read_cards()
        return {k for k in after if after[k]["definition"] != self.before[k]["definition"]}

    def components(self, edit):
        def change(text):
            spec = json.loads(text)
            edit(spec["components"])
            return json.dumps(spec, ensure_ascii=False)
        return self.mutate("openapi.json", change)

    def test_shared_conflict_response(self):
        changed = self.components(lambda x: x["responses"]["CONFLICT"]["content"]
                                  ["application/json"]["schema"]["required"].remove("retryable"))
        self.assertTrue({"P05", "U08"} <= changed)
        self.assertNotIn("F01", changed)

    def test_cookie_consumers(self):
        changed = self.components(lambda x: x["securitySchemes"]["cookie"].update(name="__Host-new"))
        self.assertTrue({"P05", "U08"} <= changed)
        self.assertNotIn("F04", changed)

    def test_unrelated_components(self):
        self.assertFalse(self.components(lambda x: x["responses"].update(UNUSED={"description": "new"})))

    def test_missing_security_scheme(self):
        with self.assertRaisesRegex(ValueError, "securitySchemes/cookie"):
            self.components(lambda x: x["securitySchemes"].pop("cookie"))

    def test_missing_response(self):
        with self.assertRaisesRegex(ValueError, "responses/CONFLICT"):
            self.components(lambda x: x["responses"].pop("CONFLICT"))

    def test_cycle_and_transitive_content(self):
        def ref(name):
            return {"$ref": "#/components/schemas/"+name}
        spec = {"components": {"schemas": {"A": {"items": ref("B")}, "B": {"items": ref("A")}}}}
        before = plan.digest(plan.referenced_contract(spec, ref("A")))
        spec["components"]["schemas"]["B"]["description"] = "updated"
        self.assertNotEqual(before, plan.digest(plan.referenced_contract(spec, ref("A"))))

    def test_security_override(self):
        spec = {"security": [{"cookie": []}],
                "components": {"securitySchemes": {"cookie": {"name": "sid"}}}}
        self.assertTrue(plan.referenced_contract(spec, {})[1])
        self.assertEqual(plan.referenced_contract(spec, {"security": []}), ([], {}))

    def test_invalid_pointer(self):
        for ref in ("other.json#/components/responses/E", "#/components/x~2"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                plan.referenced_contract({"components": {}}, {"$ref": ref})

    def test_common_api(self):
        changed = self.mutate("API接口契约.md", lambda s: s.replace("拒绝 null 与未知字段", "允许 null 与未知字段"))
        self.assertIn("P05", changed)
        self.assertNotIn("F01", changed)

    def test_fr28_scoped(self):
        changed = self.mutate("prd.md", lambda s: s.replace("按租户/产品/角色/生效组织/期限授予", "仅按角色授予"))
        self.assertEqual({"P05"}, changed)

    def test_shared_requirement(self):
        self.assertEqual({"U01", "U02"}, self.mutate("prd.md", lambda s:
                         s.replace("| FR-40 | 设计系统布局", "| FR-40 | 修改布局")))

    def test_identity_requirement(self):
        self.assertEqual({"H01"}, self.mutate("prd.md", lambda s:
                         s.replace("| H01 | REQ-097 | V0.2 |", "| H01 | REQ-097 | V0.2 | 修改")))

    def test_missing_requirement(self):
        with self.assertRaisesRegex(ValueError, "PRD FR-28"):
            self.mutate("prd.md", lambda s: s.replace("| FR-28 |", "| gone |"))

    def test_duplicate_requirement(self):
        with self.assertRaisesRegex(ValueError, "正文编号重复"):
            self.mutate("prd.md", lambda s: s + "\n| FR-28 | 重复 |\n")

    def test_feature_body(self):
        self.assertEqual({"P05"}, self.mutate("功能清单.md", lambda s:
                         s.replace("## REQ-028 ", "## REQ-028 修改")))

    def test_platform_section(self):
        changed = self.mutate("platform-v3.md", lambda s: s.replace("### 5.5 ", "### 5.5 修改"))
        self.assertIn("P05", changed)
        self.assertNotIn("P04", changed)

    def test_missing_platform_section(self):
        with self.assertRaisesRegex(ValueError, "5.5"):
            self.mutate("platform-v3.md", lambda s: s.replace("### 5.5 ", "### 删除 "))

    def test_architecture_body(self):
        changed = self.mutate("系统架构设计.md", lambda s: s.replace("按 ADR-09，", "变更 ADR-09，"))
        self.assertIn("P04", changed)
        self.assertNotIn("P05", changed)

    def test_tactical_body(self):
        changed = self.mutate("领域驱动设计.md", lambda s: s.replace("HTTP DTO 只在接口层", "修改 DTO 边界"))
        self.assertIn("P05", changed)

    def test_repeat_without_progress(self):
        read = Path.read_text
        def guard(path, *args, **kwargs):
            self.assertNotEqual(path.name, "progress.json")
            return read(path, *args, **kwargs)
        with patch.object(Path, "read_text", guard):
            self.assertEqual(self.before, plan.read_cards())
