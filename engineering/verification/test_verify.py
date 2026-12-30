import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engineering import verify
from docs.plan import test_plan, test_freeze


class Freeze(test_freeze.FreezeTests):
    def test_stable(self):
        after = self.mutate("测试用例.md", "| TEST-028-AC01 |", "| TEST-028-AC01 | 修改预期")
        self.assertNotEqual(self.cards["P05"]["definition"], after["P05"]["definition"])
        self.assertEqual(self.cards["F02"]["definition"], after["F02"]["definition"])


class Entry(unittest.TestCase):
    def test_empty_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(ValueError):
                verify.snapshot(root, verify.plan.read_cards()["F02"])
            self.assertEqual(list(root.iterdir()), [])

    def test_write_and_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {"result.json": "{}", "tests.json": "{}", "report.md": "local"}
            verify.save(root, files)
            verify.save(root, dict(files, **{"report.md": "again"}))
            self.assertEqual((root / "report.md").read_text(), "again")
            (root / "run.sig").touch()
            with self.assertRaises(ValueError):
                verify.save(root, files)
            self.assertEqual((root / "report.md").read_text(), "again")

    def test_invalid(self):
        for arg in ["unknown-fake-secret", "--publish"]:
            p = subprocess.run([sys.executable, "-B", "engineering/verify.py", arg],
                               capture_output=True, cwd=verify.ROOT)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(arg.encode(), p.stdout + p.stderr)

    def test_missing_tool(self):
        with patch.object(subprocess, "run", side_effect=FileNotFoundError("fake-secret")):
            with self.assertRaisesRegex(ValueError, "^runner unavailable$"):
                verify.execute()

    def test_rejections(self):
        for cases in [{}, {"one": "skipped"}, {"one": "failed"}]:
            with self.assertRaises(ValueError):
                verify.validate({"required_checks": ["AC01"], "scenario_ids": {}},
                                {"AC01": cases})

    def test_failure(self):
        fake = subprocess.CompletedProcess([], 1, "fake-secret", "fake-secret")
        with patch.object(subprocess, "run", return_value=fake):
            with self.assertRaisesRegex(ValueError, "^runner exit 1$"):
                verify.execute()


class Evidence(test_plan.PlanTests):
    def setUp(self):
        super().setUp()
        self.sample("F01")
        self.folder = self.sample("F02")

    def test_removed(self):
        self.sample("F11")
        self.sample("K01")
        (self.folder / "tests.json").unlink()
        valid, invalid = self.progress()
        self.assertEqual(set(valid), {"F01", "K01"})
        self.assertEqual(set(invalid), {"F02", "F11"})

    def test_withdrawn(self):
        self.move("F01", "重新验证")
        self.assertIn("F02", self.progress()[1])

    def corrupt(self, filename, edit):
        path = self.folder / filename
        obj = json.loads(path.read_text("utf8"))
        edit(obj)
        path.write_text(json.dumps(obj), encoding="utf8")
        with self.assertRaises(ValueError):
            self.cli("proof", "F02")

    def test_missing(self):
        self.corrupt("result.json", lambda r: r["checks"].pop("EC332-F02-01"))

    def test_empty(self):
        self.corrupt("tests.json", lambda r: r["suites"]["EC332-F02-01"]["cases"].clear())

    def test_digest(self):
        self.corrupt("result.json", lambda r: r.update(definition="0" * 64))
