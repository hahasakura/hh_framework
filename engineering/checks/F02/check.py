"""Explicit test registry. Never accept module paths from the command line."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from docs.plan.test_plan import PlanTests
from engineering.verification.test_verify import Entry, Evidence, Freeze


def run(context):
    if context["root"] != ROOT:
        raise ValueError("invalid root")
    groups = {
        "AC01": (Entry, ["empty_workspace", "write_and_repeat"]),
        "AC02": (Entry, ["invalid", "missing_tool", "rejections", "failure"]),
        "AC03": (Evidence, ["removed", "withdrawn"]),
        "V3-C04": (PlanTests, ["tampering_is_transitive_and_branch_local",
                               "changed_upstream_requires_reclaim"]),
        "EC332-F02-01": (Evidence, ["missing", "empty", "digest"]),
        "EC332-F02-02": (Freeze, ["recovery_digest", "test_digest", "stable"]),
        "EC332": (PlanTests, ["actual_checks_required_even_with_updated_digest",
                              "old_or_changed_evidence_stays_invalid"]),
    }
    aliases = {"stable": "unrelated-stable", "missing": "missing-check", "empty": "empty-case", "digest": "wrong-digest",
               "recovery_digest": "recovery-change", "test_digest": "test-change"}
    checks = {}
    for key, (cls, names) in groups.items():
        cases = checks[key] = {}
        for name in names:
            outcome = unittest.TestResult()
            unittest.TestSuite([cls("test_" + name)]).run(outcome)
            if (outcome.testsRun != 1 or not outcome.wasSuccessful()
                    or outcome.skipped or outcome.expectedFailures):
                print(key, name, file=sys.stderr)
                raise SystemExit(1)
            cases[aliases.get(name, name)] = "passed"
    return checks


if __name__ == "__main__":
    print(json.dumps(run({"root": ROOT})))
