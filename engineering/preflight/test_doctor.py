import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import doctor


class AC01(unittest.TestCase):
    def test_empty_workspace(self):
        with TemporaryDirectory() as root:
            report = doctor.collect(Path(root), lambda _: None, self.fail)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(len(report["tools"]), 15)
        for item in report["tools"]:
            self.assertEqual(
                set(item), {"name", "group", "required", "status", "version", "reason"}
            )
        self.assertTrue({"repository", "mvnw", "mvnw.cmd", "wrapper.properties",
                         "git", "java", "javac", "node", "pnpm", "python",
                         "K01", "image-builder"} <= set(report["gaps"]))
        self.assertNotIn("kubectl", report["gaps"])
        self.assertEqual(report["candidates"]["issuers"], {"A": ["P"], "B": ["P", "Q"]})
        self.assertEqual(report["assumptions"],
                         ["P/Q", "dedicated-db", "isolated-namespace"])

    def test_stderr_and_redaction(self):
        run = Mock(return_value=CompletedProcess(
            [], 0, "TOKEN=secret", 'openjdk version "17.0.4"\n/home/secret'))
        with patch.dict(os.environ, {"HH_SECRET_SAMPLE": "secret"}, clear=False):
            item = doctor.probe("java", lambda _: "/home/secret/java", run)
        self.assertEqual((item["status"], item["version"]), ("incompatible", "17.0.4"))
        self.assertEqual(item["reason"], "baseline_mismatch")
        report = {"tools": [item], "gaps": ["java"],
                  "candidates": doctor.CANDIDATES,
                  "assumptions": doctor.ASSUMPTIONS}
        rendered = str(doctor.render(report))
        self.assertNotIn("secret", rendered)
        self.assertNotIn("/home/secret", rendered)
        self.assertEqual(run.call_args.kwargs["timeout"], 5)
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertNotIn("HH_SECRET_SAMPLE", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.kwargs["env"]["KUBECONFIG"], os.devnull)

    def test_pnpm_local_and_proxy(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            corepack = base / "corepack" / "pnpm" / "bin" / "pnpm.cjs"
            corepack.parent.mkdir(parents=True)
            corepack.write_text("", encoding="utf-8")
            unknown = base / "pnpm.exe"
            unknown.write_text("", encoding="utf-8")
            for path in (str(corepack), str(unknown)):
                item = doctor.probe("pnpm", lambda _: path, self.fail)
                self.assertEqual(item["status"], "unverified")
                self.assertEqual(item["reason"], "proxy_or_unknown")

            local = base / "node_modules" / "pnpm" / "bin" / "pnpm.cjs"
            local.parent.mkdir(parents=True)
            local.write_text("", encoding="utf-8")
            run = Mock(return_value=CompletedProcess([], 0, "9.15.0\n", ""))
            item = doctor.probe("pnpm", lambda _: str(local), run)
        self.assertEqual((item["status"], item["version"]), ("found", "9.15.0"))
        self.assertEqual(item["reason"], "version_only")

    def test_failures(self):
        for error, status, reason in [
            (PermissionError("secret"), "unverified", "not_executable"),
            (TimeoutExpired("secret", 5), "timeout", "deadline"),
        ]:
            item = doctor.probe("git", str, Mock(side_effect=error))
            self.assertEqual((item["status"], item["reason"]), (status, reason))
            self.assertNotIn("secret", str(item))
        nonzero = doctor.probe(
            "git", str, Mock(return_value=CompletedProcess([], 1, "git version 2.43.0", ""))
        )
        self.assertEqual((nonzero["status"], nonzero["reason"]), ("unverified", "nonzero_exit"))

    def test_bad_argument(self):
        with patch.object(doctor, "collect") as collect, redirect_stderr(io.StringIO()):
            for args in ([], ["--online"], ["--offline", "extra"]):
                self.assertEqual(doctor.main(args), 2)
            collect.assert_not_called()

    def test_failed_report(self):
        for error in (OSError("secret"), RuntimeError("secret")):
            with patch.object(doctor, "collect", side_effect=error), \
                    redirect_stderr(io.StringIO()) as err:
                self.assertEqual(doctor.main(["--offline"]), 1)
                self.assertNotIn("secret", err.getvalue())
                self.assertEqual(err.getvalue().strip(), "离线报告生成失败")

    def test_version_limits(self):
        cases = [
            ("node", "v21.9.0", 0, "incompatible"),
            ("node", "v22.0.0", 0, "found"),
            ("javac", "javac 21", 0, "found"),
            ("java", 'openjdk version "22.0.1"', 0, "incompatible"),
            ("python", "Python 3.9.18", 0, "incompatible"),
            ("git", "secret 1.2.3", 0, "unverified"),
        ]
        for name, output, code, expected in cases:
            result = CompletedProcess([], code, output, "")
            item = doctor.probe(name, str, Mock(return_value=result))
            self.assertEqual(item["status"], expected, (name, output))

    def test_summary_baseline(self):
        with TemporaryDirectory() as root:
            report = doctor.collect(Path(root), lambda _: None, self.fail)
        with patch.object(doctor, "collect", return_value=report), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(doctor.main(["--offline"]), 0)
        self.assertEqual(json.loads(out.getvalue()), report)
        summary = err.getvalue()
        self.assertIn("基线 JDK=21", summary)
        self.assertIn("Spring JDBC", summary)
        self.assertIn("PostgreSQL + Flyway", summary)
        self.assertIn("认证=HH-IAM", summary)
        self.assertIn("A=P B=P,Q", summary)
        self.assertIn("规范=V3.3.5", summary)
        self.assertIn("缺口 ", summary)


class AC02(unittest.TestCase):
    def test_hidden_kubectl(self):
        versions = {
            "git": "git version 2.43.0",
            "java": 'openjdk version "21"',
            "javac": "javac 21",
            "node": "v22.0.0",
            "python": "Python 3.11.5",
            "helm": "v3.16.1",
            "docker": "Docker version 27.0.0",
        }
        calls = []

        def run(args, **options):
            name = args[0]
            calls.append(name)
            self.assertEqual(args[1:], list(doctor.COMMANDS[name]))
            self.assertFalse(options["shell"])
            self.assertEqual(options["timeout"], 5)
            return CompletedProcess(args, 0, versions[name], "")

        with TemporaryDirectory() as tmp:
            report = doctor.collect(
                Path(tmp), lambda n: n if n in versions else None, run
            )
        with patch.object(doctor, "collect", return_value=report), \
                redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            self.assertEqual(doctor.main(["--offline"]), 0)
        self.assertEqual(json.loads(out.getvalue()), report)
        self.assertEqual(set(calls), set(versions))
        self.assertNotIn("kubectl", calls)
        self.assertIn("cluster kubectl 必需 - missing (not_found)", err.getvalue())
        self.assertIn("K01", report["gaps"])
        self.assertNotIn("image-builder", report["gaps"])
        self.assertEqual(
            {t["name"]: t["status"] for t in report["tools"] if t["group"] == "cluster"},
            {"kubectl": "missing", "helm": "found"},
        )
        self.assertEqual(report["schema"], 1)

    def test_client_only(self):
        run = Mock(return_value=CompletedProcess([], 0, "Client Version: v1.32.1", ""))
        item = doctor.probe("kubectl", str, run)
        self.assertEqual(item["version"], "1.32.1")
        self.assertEqual(run.call_args.args[0], ["kubectl", "version", "--client"])
        self.assertEqual(run.call_args.kwargs["env"]["KUBECONFIG"], os.devnull)
        self.assertFalse(run.call_args.kwargs["shell"])