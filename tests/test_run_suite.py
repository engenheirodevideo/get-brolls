"""`tests/run_suite.py`: which tests ran in each job of CI, and the refusal of a test that no job runs."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import run_suite
from _paths import ROOT

SUITE = """
import sys, unittest

class First(unittest.TestCase):
    def test_runs(self):
        self.assertEqual(["discover", "-s", "tests", "-v"], sys.argv[1:])
        self.assertIn("unittest", sys.argv[0])
    @unittest.skip("only on Mars")
    def test_never(self): pass
    def test_gives_up(self): self.skipTest("no tool")
    def test_skips_one_case(self):
        with self.subTest(case=1): self.skipTest("no case")
        with self.subTest(case=2): pass

@unittest.skip("the class is out")
class Out(unittest.TestCase):
    def test_a(self): pass

class NoSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls): raise unittest.SkipTest("nothing to set up")
    def test_b(self): pass
"""


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with  # enterContext cleans up
        self.root = Path(self.enterContext(tmp)).resolve()
        (self.root / "tests").mkdir()

    def run_suite(self, source):
        (self.root / "tests" / "test_sample.py").write_text(source, encoding="utf-8")
        argv = [sys.executable, str(ROOT / "tests" / "run_suite.py"), "run", "report.json"]
        done = subprocess.run(
            argv, cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
        )
        return done, json.loads((self.root / "report.json").read_text(encoding="utf-8"))

    def test_the_report_has_what_ran_and_why_the_others_did_not(self):
        done, report = self.run_suite(SUITE)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(["test_sample.First.test_runs", "test_sample.First.test_skips_one_case"], report["ran"])
        self.assertEqual(
            {
                "test_sample.First.test_never": "only on Mars",
                "test_sample.First.test_gives_up": "no tool",
                "test_sample.Out.test_a": "the class is out",
                "test_sample.NoSetup.test_b": "nothing to set up",
            },
            report["skipped"],
        )

    def test_a_failure_fails_the_job(self):
        broken = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self): self.fail('no')\n"
        done, report = self.run_suite(broken)
        self.assertEqual(1, done.returncode)
        self.assertEqual(["test_sample.T.test_x"], report["ran"])


class CheckTests(unittest.TestCase):
    LOCAL = "test_inspect_network.T.test_x"

    def check(self, *reports):
        with tempfile.TemporaryDirectory() as tmp:
            for index, (ran, skipped) in enumerate(reports):
                folder = Path(tmp) / f"suite-{index}"
                folder.mkdir()
                (folder / "report.json").write_text(json.dumps({"ran": ran, "skipped": skipped}), encoding="utf-8")
            argv = [sys.executable, str(ROOT / "tests" / "run_suite.py"), "check", tmp]
            return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)

    def test_a_test_that_one_job_runs_is_fine(self):
        local = {self.LOCAL: "network"}
        done = self.check((["m.T.a"], {"m.T.b": "Windows", **local}), (["m.T.b"], {"m.T.a": "macOS", **local}))
        self.assertEqual((0, ""), (done.returncode, done.stderr))
        self.assertIn("2 jobs", done.stdout)

    def test_a_test_that_every_job_skips_is_named_with_the_reasons(self):
        local = {self.LOCAL: "network"}
        done = self.check((["m.T.a"], {"m.T.b": "no tool", **local}), (["m.T.a"], {"m.T.b": "Windows", **local}))
        self.assertEqual((1, "no job runs m.T.b: Windows; no tool\n"), (done.returncode, done.stderr))

    def test_an_exception_without_a_test_and_a_folder_without_a_report_fail(self):
        done = self.check((["m.T.a"], {}))
        self.assertEqual(1, done.returncode)
        self.assertIn("ONLY_BEFORE_A_PUSH has test_inspect_network.", done.stderr)
        self.assertEqual(2, self.check().returncode)


class NetworkTests(unittest.TestCase):
    """The step before the suite, with the test files and the installation replaced: nothing leaves the machine."""

    def network(self, *answers):
        """`(exit code, the files that ran, the environment of the last one, the pauses)`."""
        seen, queue = [], list(answers)

        def one_file(name, **variables):
            seen.append((name, {**os.environ, **variables}))
            return queue.pop(0)

        with (
            patch.dict(os.environ, {"GB_YTDLP_PATH": "/usr/bin/yt-dlp", "GB_RUNTIME_DIR": "/runtime"}),
            patch.object(run_suite, "one_file", one_file),
            patch.object(run_suite.subprocess, "run") as installed,
            patch.object(run_suite.time, "sleep") as pause,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = run_suite.network()
        self.assertEqual(int(len(seen) > 1), installed.call_count)
        return code, [name for name, _ in seen], seen[-1][1], pause.call_count

    def test_youtube_is_asked_with_the_yt_dlp_of_this_version(self):
        code, files, env, pauses = self.network(True, True)
        self.assertEqual((0, ["test_setup_real.py", "test_inspect_network.py"], 0), (code, files, pauses))
        self.assertEqual("1", env["GB_EVAL_NETWORK"])
        self.assertNotIn("GB_YTDLP_PATH", env)
        self.assertNotIn("GB_RUNTIME_DIR", env)

    def test_a_refusal_of_youtube_is_tried_again_and_three_of_them_fail(self):
        code, files, _env, pauses = self.network(True, False, True)
        self.assertEqual((0, 3, 1), (code, len(files), pauses))
        code, files, _env, pauses = self.network(True, False, False, False)
        self.assertEqual((1, 4, 2), (code, len(files), pauses))

    def test_a_setup_that_fails_is_not_tried_again(self):
        code, files, env, _pauses = self.network(False)
        self.assertEqual((1, ["test_setup_real.py"], "1"), (code, files, env["GB_REAL_SETUP_TESTS"]))


class JobsTests(unittest.TestCase):
    def test_each_job_with_the_suite_leaves_its_list_and_the_last_job_reads_them(self):
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        jobs = dict(re.findall(r"(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", workflow.split("\njobs:\n", 1)[1]))
        for name in ("test", "package"):
            with self.subTest(job=name):
                self.assertIn("run_suite.py run", jobs[name])
                self.assertIn("actions/upload-artifact@", jobs[name])
                self.assertIn("if-no-files-found: error", jobs[name])
                self.assertIn('/yt-dlp"', jobs[name])
        self.assertIn("needs: [test, package]", jobs["every-test-runs"])
        self.assertIn("run_suite.py check", jobs["every-test-runs"])

    def test_what_no_job_runs_goes_through_the_check_that_a_push_needs(self):
        for name in ("check.sh", "check.ps1"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertRegex(script, r"tests/run_suite\.py'?,? '?network", name)
            # In the whole suite, the variable would send every test to the real yt-dlp.
            self.assertNotIn("GB_EVAL_NETWORK", script, name)
        for start in run_suite.ONLY_BEFORE_A_PUSH:
            self.assertTrue((ROOT / "tests" / f"{start}py").is_file(), start)


if __name__ == "__main__":
    unittest.main()
