"""Regression tests for V3.3 planning contracts. No runtime or registry writes."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from docs import check_docs as checks
    from docs.plan import plan
finally:
    sys.path.pop(0)


class EngineeringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = plan.read_cards()
        cls.schedule = [checks.read(checks.dirs[6] / (name + ".md"))
                        for name in ("任务依赖图", "并行开发策略", "V3.3任务分解")]

    def test_complete_test_id(self):
        graph, waves, rows = self.schedule
        bad = rows.replace("TEST-004-AC", "TEST-999-AC")
        self.assertNotEqual(bad, rows)
        with self.assertRaisesRegex(ValueError, "工程任务"):
            checks.check_schedule(self.cards, graph, waves, bad)

    def test_revision_context_is_selective(self):
        from unittest.mock import patch
        read = Path.read_text
        def changed(path, *args, **kwargs):
            text = read(path, *args, **kwargs)
            if path.name == "V3.3.1工程一致性修订.md":
                return text.replace("P04 拥有目录", "调整 P04 拥有目录")
            return text
        with patch.object(Path, "read_text", changed):
            updated = plan.read_cards()
        self.assertNotEqual(updated["P05"]["definition"], self.cards["P05"]["definition"])
        self.assertEqual(updated["F05"]["definition"], self.cards["F05"]["definition"])

    def test_revision_proof_and_dependency(self):
        self.assertIn("F05", self.cards["F06"]["requires"])
        self.assertEqual(sum("EC331" in c["required_checks"] for c in self.cards.values()), 20)
        for card in self.cards.values():
            if "revision_check" in card:
                self.assertIn("EC331", card["required_checks"])

    def test_freeze_inputs(self):
        from unittest.mock import patch
        read = Path.read_text
        self.assertEqual(sum("EC332" in c["required_checks"] for c in self.cards.values()), 21)
        for filename, needle, task in [("数据库设计.md", "撤销在关闭状态可执行", "P05"),
                                       ("TASK-P04.md", "## 7. 详细执行步骤", "P04")]:
            def changed(path, *args, **kwargs):
                text = read(path, *args, **kwargs)
                return text.replace(needle, needle+"变更") if path.name == filename else text
            with patch.object(Path, "read_text", changed):
                after = plan.read_cards()
            self.assertNotEqual(after[task]["definition"], self.cards[task]["definition"])
            self.assertEqual(after["F05"]["definition"], self.cards["F05"]["definition"])

    def test_direct_inputs_are_required(self):
        self.assertEqual(len(plan.ENGINEERING_INPUTS), 8)
        for task, parent in plan.ENGINEERING_INPUTS.items():
            with self.subTest(task=task):
                cards = copy.deepcopy(self.cards)
                cards[task]["requires"].remove(parent)
                with self.assertRaisesRegex(ValueError, "工程交接"):
                    plan.check_engineering(cards)

    def test_delivery_cannot_omit_review(self):
        self.assertEqual(len(plan.ENGINEERING_CASES), 8)
        for code, pair in plan.ENGINEERING_CASES.items():
            for task in (*pair, "D07"):
                with self.subTest(task=task, code=code):
                    cards = copy.deepcopy(self.cards)
                    cards[task]["required_checks"].remove(code)
                    with self.assertRaisesRegex(ValueError, "缺失或重复"):
                        plan.check_engineering(cards)

    def test_owner_and_reviewer_are_separate_steps(self):
        paths = plan.validate(self.cards)
        for code, (owner, review) in plan.ENGINEERING_CASES.items():
            self.assertIn(owner, paths[review])
            self.assertIn(review, paths["D07"])
            self.assertEqual([owner], [key for key, card in self.cards.items()
                                       if any(c["id"] == code for c in card["cases"])])
            self.assertEqual({owner, review, "D07"},
                             {k for k, c in self.cards.items() if code in c["required_checks"]})

    def test_optional_tasks_stay_downstream(self):
        paths = plan.validate(self.cards)
        optional = {k for k, c in self.cards.items() if c["stage"] == 9}
        self.assertEqual(optional, {f"X{i:02}" for i in range(1, 7)})
        self.assertTrue(all("D07" in paths[k] for k in optional))
        self.assertFalse(optional & paths["D07"])

    def test_studio_reverse_links_and_scenario_drift(self):
        breakdown = checks.read(checks.dirs[6] / "HH-Deploy-Studio-开发任务拆分.md")
        scenarios = checks.read(checks.dirs[7] / "HH-Deploy-Studio-验收矩阵.md")
        matrix = checks.read(checks.dirs[7] / "需求追踪矩阵.md").split("## 反向查询")[0]
        prd = checks.read(checks.dirs[1] / "HH-Deploy-Studio-PRD.md")
        order = checks.find(r'\[TASK-([A-Z]\d\d) ', checks.read(checks.dirs[6] / "任务执行顺序.md"))
        checks.check_studio(self.cards, breakdown, matrix, scenarios, order, prd)
        for old, new, reason in (("W01、W03、W05、W11", "W05、W11", "任务反查"),
                                 ("SV01、SV12", "SV12", "场景反查")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                checks.check_studio(self.cards, breakdown, matrix, scenarios, order, prd.replace(old, new))
        with self.assertRaisesRegex(ValueError, "场景断言漂移"):
            checks.check_studio(self.cards, breakdown, matrix,
                                scenarios.replace("同名空间", "另一空间"), order, prd)

    def test_cannot_move_a_task_into_parent_wave(self):
        graph, waves, rows = self.schedule
        checks.check_schedule(self.cards, graph, waves, rows)
        with self.assertRaisesRegex(ValueError, "波次"):
            checks.check_schedule(self.cards, graph, waves.replace("| 2 |", "| 1 |", 1), rows)

    def test_missing_breakdown_row_is_detected(self):
        graph, waves, rows = self.schedule
        with self.assertRaisesRegex(ValueError, "分解"):
            checks.check_schedule(self.cards, graph, waves, rows.replace("[P04](", "[lost]("))

    def test_stale_dependency_table_is_detected(self):
        graph, waves, rows = self.schedule
        with self.assertRaisesRegex(ValueError, "依赖表"):
            checks.check_schedule(self.cards, graph.replace("| F08 | F04、F06 |", "| F08 | F04 |"),
                                  waves, rows)

    def test_missing_or_duplicate_feature_evidence(self):
        feature = checks.read(checks.dirs[1] / "功能清单.md").split("## REQ-039 ")[1].split("\n## ")[0]
        matrix = checks.read(checks.dirs[7] / "需求追踪矩阵.md")
        row = next(line for line in matrix.splitlines() if line.startswith("| REQ-039 |"))
        card = self.cards["P14"]
        checks.check_feature(card, feature, row)
        for edit in (feature.replace("TEST-V3-E05", ""), feature + " TEST-V3-G05",
                     feature.replace(card["acceptance"][-1], "")):
            with self.assertRaisesRegex(ValueError, "功能清单"):
                checks.check_feature(card, edit, row)

    def test_protocol_cannot_disappear_from_both_indexes(self):
        card = self.cards["D07"]
        feature = checks.read(checks.dirs[1] / "功能清单.md").split("## REQ-090 ")[1].split("\n## ")[0]
        matrix = checks.read(checks.dirs[7] / "需求追踪矩阵.md")
        row = next(line for line in matrix.splitlines() if line.startswith("| REQ-090 |"))
        with self.assertRaisesRegex(ValueError, "协议验收"):
            checks.check_feature(card, feature.replace("TEST-OI09", ""), row.replace("TEST-OI09", ""))


class ResourceSyncTests(unittest.TestCase):
    def setUp(self):
        arch = checks.dirs[3]
        spec = json.loads(checks.read(arch / "openapi.json"))
        self.op = spec["paths"]["/v1/resources/sync"]["post"]
        self.contract = checks.read(arch / "API接口契约.md")
        self.request = self.op["requestBody"]["content"]["application/json"]
        self.result = self.op["responses"]["200"]["content"]["application/json"]
        self.schema = self.request["schema"]

    def test_preview_and_apply_match(self):
        checks.check_sync(self.op, self.contract)
        checks.sample(self.schema, self.request["example"], "PREVIEW")

    def test_identity_mutations_on_all_operations(self):
        spec = json.loads(checks.read(checks.dirs[3] / "openapi.json"))
        tested = set()
        for methods in spec["paths"].values():
            for op in methods.values():
                oid = op["operationId"]
                text = self.contract.split("## "+oid+" ")[1].split("\n## ")[0]
                checks.check_identity(op, text)
                for change in ({"security": None}, {"x-caller": "UNREGISTERED"}):
                    with self.subTest(oid=oid, change=change), self.assertRaises(ValueError):
                        checks.check_identity(dict(op, **change), text)
                tested.add(oid)
        self.assertEqual(len(tested), 86)

    def test_required_fields_and_types(self):
        spec = json.loads(checks.read(checks.dirs[3] / "openapi.json"))
        for methods in spec["paths"].values():
            for op in methods.values():
                oid = op["operationId"]
                for msg in (op.get("requestBody", {}), op["responses"].get("200", {})):
                    for part in msg.get("content", {}).values():
                        schema, value = part["schema"], part["example"]
                        if schema["type"] != "object":
                            continue
                        invalid = [dict(value, unregistered=True)]
                        for key in schema["required"]:
                            invalid.append({k: v for k, v in value.items() if k != key})
                            invalid.append({**value, key: None})
                        for bad in invalid:
                            with self.subTest(oid=oid), self.assertRaises(ValueError):
                                checks.sample(schema, bad, oid)

    def test_total_batch_and_disjoint_ids(self):
        for size in (1, 50, 100):
            checks.sample(self.schema, dict(self.request["example"], entries=[],
                          removed=[str(i) for i in range(size)]), "batch")
        entry = self.request["example"]["entries"][0]
        for entries, removed in [([], []), ([entry], list(map(str, range(100)))),
                                 ([entry, entry], []), ([entry], [entry["resource_id"]])]:
            with self.assertRaises(ValueError):
                checks.sample(self.schema, dict(self.request["example"], entries=entries,
                              removed=removed), "batch")

    def test_expiry_format_cannot_be_removed(self):
        self.result["schema"]["properties"]["expires_at"].pop("format")
        with self.assertRaisesRegex(ValueError, "预览时间格式"):
            checks.check_sync(self.op, self.contract)

    def test_lookup_states(self):
        spec = json.loads(checks.read(checks.dirs[3] / "openapi.json"))
        schema = spec["paths"]["/v1/results"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        for status in ("PROCESSING", "UNKNOWN", "EXPIRED"):
            checks.sample(schema, dict(status=status, request_id="r"), status)
        for status in ("SUCCESS", "APPLIED", "FAILED"):
            with self.assertRaises(ValueError):
                checks.sample(schema, dict(status=status, request_id="r"), status)

    def test_missing_digest_pattern(self):
        self.schema["properties"]["manifest_digest"].pop("pattern")
        with self.assertRaisesRegex(ValueError, "摘要格式"):
            checks.check_sync(self.op, self.contract)

    def test_missing_preview_fields(self):
        for field in ("preview_ref", "expires_at"):
            result = dict(self.result["example"])
            del result[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                checks.sample(self.result["schema"], result, "preview")

    def test_weakened_preview_schema(self):
        self.result["schema"]["allOf"][0]["then"]["required"].remove("preview_ref")
        with self.assertRaisesRegex(ValueError, "响应未约束"):
            checks.check_sync(self.op, self.contract)

    def test_missing_apply_binding(self):
        self.schema["allOf"][0]["then"]["required"].remove("manifest_digest")
        with self.assertRaisesRegex(ValueError, "非法绑定"):
            checks.check_sync(self.op, self.contract)

    def test_preview_cannot_carry_prior_reference(self):
        self.schema["allOf"][1]["then"]["properties"].pop("preview_ref")
        with self.assertRaisesRegex(ValueError, "非法绑定"):
            checks.check_sync(self.op, self.contract)

    def test_manifest_edit_invalidates_sample(self):
        self.request["example"]["entries"][0]["resource_id"] = "different"
        with self.assertRaisesRegex(ValueError, "摘要"):
            checks.check_sync(self.op, self.contract)

    def test_confirmation_edit_invalidates_sample(self):
        damaged = self.contract.replace('"mode":"APPLY","entries"', '"mode":"PREVIEW","entries"')
        with self.assertRaisesRegex(ValueError, "确认内容"):
            checks.check_sync(self.op, damaged)

    def test_digest_and_duplicate_deletion(self):
        result = self.result["example"]
        apply = dict(self.request["example"], mode="APPLY", preview_ref=result["preview_ref"],
                     manifest_digest=result["manifest_digest"])
        for change in ({"manifest_digest": "sha256:" + "g"*64}, {"removed": ["a", "a"]},
                       {"expected_version": -1}, {"mode": "FORCE"}, {"preview_ref": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                checks.sample(self.schema, dict(apply, **change), "API-022")

    def test_cannot_remove_impact_count(self):
        self.result["schema"]["required"].remove("affected_grants")
        with self.assertRaisesRegex(ValueError, "资源差异"):
            checks.check_sync(self.op, self.contract)


if __name__ == "__main__":
    unittest.main()
