"""Regression tests for the read-only dispatcher. No changes to project progress."""
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import plan, register
else:
    import plan, register


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "state.json"
        self.evidence = self.root / ".hh-evidence"
        self.cards = plan.read_cards()
        self.registry = {"accepted": {}, "enabled": []}
        self.proofs = plan.Verified()
        self.authority = Ed25519PrivateKey.generate()
        trust = self.root / "authority.pub"
        trust.write_text(self.authority.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex())
        override = patch.object(plan, "TRUST", trust)
        override.start()
        self.addCleanup(override.stop)

    def sign(self, key, purpose, payload):
        msg = plan.digest(["hh_framework", plan.RULE_VERSION, key, purpose, payload])
        (self.evidence / key / (purpose + ".sig")).write_text(
            self.authority.sign(msg.encode("ascii")).hex())

    def move(self, key, target, entry=None):
        register.append(self.registry, self.cards, key, target, "maintainer", "fixture",
                        None if target == "启用" else "synthetic-executor", entry,
                        "2025-01-01T00:00:00Z")

    def progress(self):
        self.path.write_text(json.dumps(self.registry), encoding="utf-8")
        return plan.read_progress(self.path, self.cards, self.evidence)

    def cli(self, *args):
        output = io.StringIO()
        self.path.write_text(json.dumps(self.registry), encoding="utf-8")
        with patch.object(plan, "ROOT", self.root), contextlib.redirect_stdout(output), \
                patch.object(sys, "argv", ["plan.py", *args, "--state", str(self.path)]):
            plan.run()
        return output.getvalue()

    def sample(self, key, reviewer="test-reviewer", accept=True):
        card = self.cards[key]
        if key in self.registry["accepted"]:
            self.move(key, "重新验证")
        if self.registry.get("active", {}).get(key, {}).get("status") != "执行中":
            self.move(key, "执行中")
        card["claim"] = {k: v for k, v in self.registry["active"][key].items() if k != "status"}
        result = plan.template(card, self.proofs)
        scope = card["paths"][0]
        name = scope + key + ".txt" if scope.endswith("/") else scope
        source = self.root / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("fixture")
        result.update(executor="synthetic-executor", sources=[name], run_id="run-" + key,
                      revision=plan.snapshot(self.root, card, [name]), environment="unit-test")
        for row in result["checks"].values():
            row.update(command="synthetic example only", status="passed", exit_code=0, tests=1)
        directory = self.evidence / key
        directory.mkdir(parents=True, exist_ok=True)
        for code, ids in card["scenario_ids"].items():
            result["checks"][code]["tests"] = len(ids)
        if key == "D03":
            (directory / "release.lock").write_bytes(b"synthetic release")
            result["release_manifest_digest"] = plan.hashlib.sha256(b"synthetic release").hexdigest()
        (directory / "result.json").write_text(json.dumps(result), encoding="utf-8")
        (directory / "report.md").write_text("synthetic test only", encoding="utf-8")
        run = {k: result[k] for k in ("task", "executor", "revision", "run_id", "environment")}
        run["suites"] = {k: dict(command=row["command"], exit_code=0, cases={"one": "passed"})
                         for k, row in result["checks"].items()}
        for code, ids in card["scenario_ids"].items():
            run["suites"][code]["cases"] = dict.fromkeys(ids, "passed")
        if "release_manifest_digest" in result:
            run["release_manifest_digest"] = result["release_manifest_digest"]
        raw = json.dumps(run)
        (directory / "tests.json").write_text(raw)
        self.sign(key, "run", plan.digest([result, "synthetic test only", raw]))
        evidence, _ = plan.inspect_evidence(self.evidence, card, self.proofs)
        for target in ("等待验证", "验证通过", "等待评审"):
            self.move(key, target)
        if not accept:
            return directory
        entry = dict(digest=evidence, owner="test-owner", reviewer=reviewer,
                     accepted_at="2025-01-01T00:00:00Z")
        self.move(key, "已验收", entry)
        claim = plan.replay(self.registry["history"], self.cards)[3][key]
        self.sign(key, "approval", plan.approval_payload(card, entry, claim))
        self.proofs[key] = plan.digest(entry)
        return directory

    def test_illegal_transition_and_missing_upstream(self):
        for key, target in (("F02", "执行中"), ("F01", "等待评审"), ("X01", "执行中")):
            self.registry = {"accepted": {}, "enabled": []}
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.move(key, target)

    def test_claim_conflicts_and_atomicity(self):
        self.progress()
        version = plan.digest(self.registry)

        def change(expected, state, executor="worker"):
            return register.update(self.path, self.cards, self.evidence, expected, "F01",
                                   state, "maintainer", "fixture", executor)

        current = change(version, "执行中")
        before = self.path.read_bytes()
        for stale, state, actor in [(version, "等待验证", "worker"),
                                    (current, "执行中", "other"),
                                    (current, "等待验证", "other"),
                                    (current, "已验收", "worker")]:
            with self.assertRaises(ValueError):
                change(stale, state, actor)
            self.assertEqual(before, self.path.read_bytes())
        lock = self.path.with_suffix(".lock")
        lock.touch()
        with self.assertRaises(FileExistsError):
            change(current, "等待验证")
        self.assertTrue(lock.exists())
        lock.unlink()
        current = change(current, "等待验证")
        with self.assertRaises(ValueError):
            change(current, "验证通过")
        self.assertEqual(plan.digest(json.loads(self.path.read_text("utf8"))), current)
        current = change(current, "失败")
        change(current, "执行中", "another")
        data = json.loads(self.path.read_text("utf8"))
        self.assertEqual(data["active"]["F01"]["executor"], "another")
        self.assertEqual(len(data["history"]), 4)

    def test_history_and_projection(self):
        self.move("F01", "执行中")
        self.move("F01", "等待验证")
        self.registry["active"]["F01"]["executor"] = "different"
        with self.assertRaisesRegex(ValueError, "历史"):
            self.progress()
        self.registry["history"][0]["reason"] = "changed"
        with self.assertRaisesRegex(ValueError, "审计"):
            self.progress()

    def test_source_change_invalidates_active_downstream(self):
        self.sample("F01")
        self.move("F02", "执行中")
        self.assertFalse(self.progress()[1])
        source = self.root / "docs/decisions/F01.txt"
        source.with_name("other.txt").write_text("unrelated")
        self.assertFalse(self.progress()[1])
        source.write_text("changed")
        self.assertEqual(set(self.progress()[1]), {"F01", "F02"})
        source.unlink()
        self.assertIn("F01", self.progress()[1])

    def test_raw_run_and_trust(self):
        directory = self.sample("F01")
        path = directory / "tests.json"
        original = path.read_text()
        run = json.loads(original)
        for field, value in (("cases", {"one": "failed"}), ("cases", {}),
                             ("command", "other"), ("exit_code", True)):
            run = json.loads(original)
            run["suites"]["AC01"][field] = value
            path.write_text(json.dumps(run))
            with self.assertRaisesRegex(ValueError, "AC01"):
                self.cli("proof", "F01")
        path.write_text(original)
        signature = directory / "run.sig"
        signature.write_text("00" * 64)
        self.assertIn("签名", self.progress()[1]["F01"])
        plan.TRUST.unlink()
        self.assertIn("公钥", self.progress()[1]["F01"])

    def test_approval_is_bound_to_claim_and_principals(self):
        directory = self.sample("F01")
        self.registry["accepted"]["F01"]["owner"] = "other"
        self.assertIn("签名", self.progress()[1]["F01"])
        self.registry["accepted"]["F01"]["owner"] = "test-owner"
        signature = (directory / "approval.sig").read_text()
        self.sample("F01")
        (directory / "approval.sig").write_text(signature)
        self.assertIn("签名", self.progress()[1]["F01"])

    def test_changed_upstream_requires_reclaim(self):
        self.sample("F01")
        self.move("F02", "执行中")
        self.sample("F01")
        self.assertEqual(set(self.progress()[1]), {"F02"})
        self.move("F02", "阻塞")
        self.move("F02", "执行中")
        self.assertFalse(self.progress()[1])

    def test_duplicate_test_ids(self):
        with self.assertRaisesRegex(ValueError, "重复"):
            plan.parse_json('{"cases":{"one":"failed","one":"passed"}}')

    def test_old_run_after_reclaim(self):
        self.sample("F01")
        self.move("F01", "重新验证")
        self.move("F01", "执行中")
        with self.assertRaisesRegex(ValueError, "当前领取"):
            self.cli("proof", "F01")

    def test_registry_acceptance_roundtrip(self):
        self.sample("F01")
        last = self.registry["history"].pop()
        active, signed, enabled, _ = plan.replay(self.registry["history"], self.cards)
        self.registry.update(active=active, accepted=signed, enabled=enabled)
        self.progress()
        register.update(self.path, self.cards, self.evidence, plan.digest(self.registry),
                        "F01", "已验收", "maintainer", "fixture", "synthetic-executor", last["entry"])
        verified, invalid = plan.read_progress(self.path, self.cards, self.evidence)
        self.assertEqual(verified, self.proofs)
        self.assertFalse(invalid)

    def test_snapshot_boundaries(self):
        for paths in ([], ["../outside"], ["docs/decisions/empty"], ["docs/plan/plan.py"],
                      ["docs/decisions/a", "docs/decisions/A"]):
            with self.assertRaises(ValueError):
                plan.snapshot(self.root, self.cards["F01"], paths)

    def test_r3_separation(self):
        entry = dict(digest="x", owner="same", reviewer="same", accepted_at="2025-01-01T00:00:00Z")
        with self.assertRaisesRegex(ValueError, "R2/R3"):
            plan.verify_signoff(entry, "x", "executor", "R3")

    def test_schedule_and_all_prompts(self):
        self.assertEqual(len(self.cards.keys() - plan.STUDIO), 108)
        self.assertEqual(len(self.cards), 170)
        self.assertEqual(sum(len(c["cases"]) for c in self.cards.values()), 41)
        self.assertEqual(sum(c.get("release_gate", False) for c in self.cards.values()), 10)
        self.assertEqual(len(self.cli("milestones").splitlines()), 10)
        self.assertEqual(self.cli("ready").split()[0], "F01")
        for key, card in self.cards.items():
            message = self.cli("prompt", key)
            self.assertIn(f"任务包/TASK-{key}.md", message)
            self.assertIn("仅加载第 4 节", message)
            self.assertNotIn("本阶段卡和已有", message)
            self.assertIn(card["definition"], message)
            self.assertIn(card["title"], message)
            self.assertIn("React 19 + Ant Design Pro v6", message)
            self.assertIn("Umi Max 4", message)
            if key == "F05":
                self.assertIn("@umijs/max", card["work"])
                self.assertIn("@ant-design/pro-components", card["work"])
                self.assertIn("max build", card["work"])
            if key == "U09":
                self.assertIn("@ant-design/pro-components", card["work"])
            for case in card["cases"]:
                self.assertIn(case["scenario"], message)

    def test_recheck_coverage_and_release_evidence(self):
        owners = {case["id"] for c in self.cards.values() for case in c["cases"]}
        final = self.cards["D07"]
        self.assertEqual(owners, set(final["recheck"]))
        self.assertTrue(owners <= set(final["required_checks"]))
        self.assertIn("V3-A11", self.cards["P11"]["recheck"])
        self.assertIn("V3-A10", self.cards["U11"]["recheck"])
        for card in self.cards.values():
            if card.get("release_gate"):
                self.assertIn(card["release_evidence"], self.cli("prompt", card["id"]))

    def test_active_work_is_not_ready_or_accepted(self):
        self.move("F01", "执行中")
        self.assertEqual(self.cli("ready"), "")
        self.sample("F01", accept=False)
        self.registry["accepted"]["F01"] = {}
        with self.assertRaises(ValueError):
            self.progress()
        self.registry["accepted"].clear()
        self.assertEqual(self.progress(), ({}, {}))
        self.assertEqual(self.cards["F02"]["status"], "等待 F01")

    def test_complete_mainline_with_temporary_records(self):
        while len(self.proofs) < 102:
            ready = [k for k, card in self.cards.items() if card["stage"] < 9
                     and k not in self.proofs and set(card["requires"]) <= self.proofs.keys()]
            self.assertTrue(ready)
            for key in ready:
                self.sample(key)
        valid, invalid = self.progress()
        self.assertFalse(invalid)
        self.assertEqual(len(valid), 102)
        self.assertIn("D07", valid)
        self.assertEqual(self.cli("ready"), "")
        self.move("X03", "启用")
        self.move("X04", "启用")
        self.assertEqual(self.cli("ready").split()[0], "X03")
        for key in ("X02", "X03", "X04", "X05", "X06"):
            if key not in self.registry["enabled"]:
                self.move(key, "启用")
            self.sample(key)
        for key in self.cards:
            if key in plan.STUDIO:
                self.move(key, "启用")
                self.sample(key)
        valid, invalid = self.progress()
        self.assertFalse(invalid)
        self.assertTrue(plan.STUDIO <= valid.keys())
        self.assertNotIn("X01", valid)
        (self.evidence / "W31" / "report.md").write_text("modified fixture")
        valid, invalid = self.progress()
        self.assertTrue({"W31", "W19", "W36", "W28"} <= invalid.keys())
        self.assertIn("W11", valid)

    def test_studio_activation_requires_upstream(self):
        self.progress()
        self.assertTrue(all(self.cards[k]["status"] == "未启用" for k in plan.STUDIO))
        with self.assertRaisesRegex(ValueError, "启用顺序"):
            self.move("W02", "启用")
        self.registry = {"accepted": {}, "enabled": []}
        self.move("W01", "启用")
        self.progress()
        self.assertEqual(self.cards["W01"]["status"], "等待 D07")
        with self.assertRaisesRegex(ValueError, "前置未签收"):
            self.move("W01", "执行中")

    def test_studio_dependencies_and_scope(self):
        self.assertEqual(len(plan.STUDIO), 62)
        self.assertEqual(sum(len(self.cards[k]["requires"]) for k in plan.STUDIO), 146)
        for key, dep in (("W28", "W50"), ("W19", "W54"), ("W23", "X06"),
                         ("W28", "W62"), ("W61", "W19"), ("W62", "W60")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                cards = plan.read_cards()
                cards[key]["requires"].remove(dep)
                plan.validate(cards)
        plan.check_path(self.cards["W31"], "engineering/cli/deploy/apply.py")
        plan.check_path(self.cards["W61"], "engineering/cli/deploy/operations.py")
        with self.assertRaises(ValueError):
            plan.check_path(self.cards["W57"], "engineering/cli/deploy/operations.py")
        for path in ("engineering/cli/deploy/apply.py", "docs/plan/progress.json",
                     "engineering/checks/W31/check.py"):
            with self.assertRaises(ValueError):
                plan.check_path(self.cards["W34"], path)

    def test_cycle_and_missing_prerequisite(self):
        for key, target in (("P10", "M01"), ("R07", "V07"), ("F03", "Z99")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                cards = plan.read_cards()
                cards[key]["requires"].append(target)
                plan.validate(cards)

    def test_semantic_dependencies(self):
        for key, required in {
            "U07": {"P12"}, "U11": {"S05"}, "P11": {"P07", "P09"},
            "R04": {"U05", "U06"}, "V03": {"M01", "S07"},
            "P10": {"F08"}, "M01": {"F08"}, "P02": {"P04", "K09"},
            "P15": {"K10"}, "S04": {"U11"},
            "R03": {"S01", "S03", "S04", "S06"}
        }.items():
            self.assertTrue(required <= set(self.cards[key]["requires"]), key)

    def test_bad_schedule_and_broad_scopes(self):
        for source in plan.HERE.glob("*.md"):
            (self.root / source.name).write_bytes(source.read_bytes())
        for name, old, new in [
            ("milestones.md", "F01 F02", "F01 F01 F02"),
            ("milestones.md", "F01 F02", "F02"),
            ("01.md", "**前置** F02", "**前置** F02 U01"),
            ("05.md", "P11 U11 S01 S02 S03", "P11 U11 S01 S02"),
            ("04.md", "engineering/visual/scenarios/", "engineering/"),
            ("07.md", "foundation/java/platform-sdk/", "foundation/java/"),
            ("04.md", "engineering/visual/scenarios/", "engineering/checks/F01/"),
        ]:
            with self.subTest(name=name, old=old):
                path = self.root / name
                text = path.read_text(encoding="utf-8")
                self.assertIn(old, text)
                path.write_text(text.replace(old, new), encoding="utf-8")
                with self.assertRaises(ValueError):
                    plan.read_cards(self.root)
                path.write_text(text, encoding="utf-8")

    def test_scopes_and_rename(self):
        good = "engineering/visual/scenarios/list.spec.ts"
        self.assertEqual(plan.check_path(self.cards["U10"], good), good)
        for key, path in [
            ("U10", "engineering/ci/verify.yml"), ("U10", "engineering/visual/baselines/a.png"),
            ("U10", "engineering/visual/scenarios/../../ci/test"), ("F01", "../escape"),
            ("U10", "engineering/visual/scenarios-other/file"), ("R03", "foundation/java/hh-auth-bff-starter/a"),
            ("U10", r"C:\elsewhere\test"), ("F13", "docs/plan/progress.json"),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                plan.check_path(self.cards[key], path)
        with self.assertRaises(ValueError):
            self.cli("scope", "U10", good, "engineering/ci/verify.yml")

    def test_r2_requires_distinct_reviewer(self):
        entry = dict(digest="x", owner="same", reviewer="SAME",
                     accepted_at="2025-01-01T00:00:00Z")
        with self.assertRaises(ValueError):
            plan.verify_signoff(entry, "x", "executor", "R2")
        plan.verify_signoff(dict(entry, reviewer="other"), "x", "executor", "R2")
        plan.verify_signoff(entry, "x", "executor", "R1")

    def test_nonexistent_report_cannot_unlock(self):
        (self.sample("F01") / "report.md").unlink()
        self.assertEqual(self.cli("ready"), "")
        with self.assertRaises(ValueError):
            self.cli("check")
        self.registry = {"accepted": {}, "enabled": [], "active": {"F01": "验证通过"}}
        with self.assertRaises(ValueError):
            self.cli("check")

    def test_template_and_review(self):
        draft = json.loads(self.cli("template", "F01"))
        self.assertTrue(all(c["status"] == "not_run" for c in draft["checks"].values()))
        self.sample("F01")
        entry = self.registry["accepted"]["F01"]
        self.assertEqual(self.cli("proof", "F01").strip(), entry["digest"])
        self.assertEqual({s.split()[0] for s in self.cli("ready").splitlines()}, {"F02", "K01"})
        entry["owner"] = "SYNTHETIC-executor"
        self.assertIn("F01", self.progress()[1])
        entry["owner"] = "test-owner"
        self.sample("F02")
        self.registry["accepted"]["F02"]["reviewer"] = "test-owner"
        self.assertIn("F02", self.progress()[1])

    def test_tampering_is_transitive_and_branch_local(self):
        self.sample("F01")
        directory = self.sample("F02")
        self.sample("F11")
        self.sample("K01")
        (directory / "report.md").write_text("changed", encoding="utf-8")
        valid, invalid = self.progress()
        self.assertEqual(set(valid), {"F01", "K01"})
        self.assertEqual(set(invalid), {"F02", "F11"})
        self.assertEqual(self.cards["F04"]["status"], "等待 F11")
        self.sample("F02", reviewer="another-test-reviewer")
        self.assertEqual(set(self.progress()[1]), {"F11"})
        self.cards["F01"]["definition"] = "changed"
        self.assertEqual(len(self.progress()[1]), 4)

    def test_actual_checks_required_even_with_updated_digest(self):
        self.sample("F01")
        directory = self.sample("F02")
        path = directory / "result.json"
        for field, bad in (("status", "skipped"), ("exit_code", 1), ("tests", 0),
                           ("tests", True), ("command", "")):
            self.sample("F02")
            result = json.loads(path.read_text(encoding="utf-8"))
            result["checks"]["AC01"][field] = bad
            path.write_text(json.dumps(result), encoding="utf-8")
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.cli("proof", "F02")
        del result["checks"]["V3-C04"]
        path.write_text(json.dumps(result), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.cli("proof", "F02")

    def test_old_or_changed_evidence_stays_invalid(self):
        path = self.sample("F01") / "result.json"
        result = json.loads(path.read_text(encoding="utf-8"))
        for field in ("rule_version", "task", "definition", "revision"):
            row = dict(result)
            row[field] = "stale"
            path.write_text(json.dumps(row), encoding="utf-8")
            with self.subTest(field=field):
                self.assertIn("F01", self.progress()[1])
                self.assertEqual(self.cli("ready"), "")
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.cli("check")


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.cards = plan.read_cards()
        docs = plan.HERE.parent
        arch = next(docs.glob("03-*"))
        self.design = (arch / "V3.2模块化单体与认证契约.md").read_text("utf-8")
        self.db = (arch / "数据库设计.md").read_text("utf-8")
        self.spec = json.loads((arch / "openapi.json").read_bytes())
        self.matrix = next(docs.glob("07-*/需求追踪矩阵.md")).read_text("utf-8").split("## 反向查询")[0]

    def verify(self):
        plan.check_contracts(self.cards, self.design, self.db, self.spec, self.matrix)

    def test_standard_contracts(self):
        self.verify()

    def test_missing_auth_edge_even_with_transitive_path(self):
        for key, edges in plan.AUTH_PREREQUISITES.items():
            for dependency in edges.split():
                with self.subTest(key=key, dependency=dependency):
                    card = self.cards[key]
                    card["requires"].remove(dependency)
                    with self.assertRaisesRegex(ValueError, "认证链前置"):
                        plan.check_authentication(self.cards, {})
                    card["requires"].append(dependency)

    def test_extra_runtime_rejected(self):
        self.design += "\n| hh-other-server | platform-server | 单一后端工作负载 |\n"
        with self.assertRaisesRegex(ValueError, "只有一个后端"):
            self.verify()

    def test_release_cannot_be_owned_by_platform(self):
        self.design = self.design.replace("只读 release | release", "只读 release | ops")
        with self.assertRaisesRegex(ValueError, "平台归属"):
            self.verify()

    def test_separate_schema_required(self):
        self.design = self.design.replace("platform-server | file |", "platform-server | message |")
        with self.assertRaisesRegex(ValueError, "模块归属"):
            self.verify()

    def test_release_remains_separate_build(self):
        self.design = self.design.replace("platform-release | release |", "platform-server | release |")
        with self.assertRaisesRegex(ValueError, "模块归属"):
            self.verify()

    def test_contract_only_migration_owner_rejected(self):
        self.db = self.db.replace("`pool` | 全局 | H01", "`pool` | 全局 | P01")
        with self.assertRaisesRegex(ValueError, "DB-004"):
            self.verify()

    def test_protocol_gate_cannot_drop_evidence(self):
        for key in ("H12", "D07"):
            with self.subTest(key=key):
                self.cards[key]["required_checks"].remove("OI04")
                with self.assertRaisesRegex(ValueError, "OI04"):
                    self.verify()
                self.cards[key]["required_checks"].append("OI04")

    def test_theme_version_required(self):
        schema = self.spec["paths"]["/v1/themes"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        schema["allOf"] = []
        with self.assertRaisesRegex(ValueError, "主题条件"):
            self.verify()

    def test_callback_issuer_mandatory(self):
        for item in self.spec["paths"]["/v1/auth/callback"]["get"]["parameters"]:
            if item["name"] == "iss":
                item["required"] = False
        with self.assertRaisesRegex(ValueError, "iss"):
            self.verify()

    def test_security_scope_and_order(self):
        ancestors = plan.validate(self.cards)
        self.assertIn("H12", ancestors["P14"])
        self.assertIn("H12", ancestors["U11"])
        self.assertIn("H10", ancestors["P13"])
        self.assertIn("H02", ancestors["P03"])
        for key, path in (("P01", "platform/identity/pools/changes.sql"),
                          ("P02", "platform/identity/keys/Key.java"),
                          ("P13", "platform/identity/factors/Mfa.java")):
            with self.assertRaises(ValueError):
                plan.check_path(self.cards[key], path)


if __name__ == "__main__":
    unittest.main()
