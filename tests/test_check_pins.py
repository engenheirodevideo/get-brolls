"""`scripts/check_pins.py` and the workflow that runs it, with stand-ins for OSV, GitHub and PyPI."""

import contextlib
import http.client
import io
import re
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # import effect: puts scripts/ on sys.path
from _workflow import workflow_steps

# isort: split
import check_pins

WORKFLOW = ROOT / ".github" / "workflows" / "pins.yml"


class PinsTests(unittest.TestCase):
    def setUp(self):
        self.pins = check_pins.pins(ROOT)
        self.pinned = next(pin.version for pin in self.pins if pin.name == "yt-dlp")
        self.newest = self.pinned
        self.vulnerable = {}
        self.asked = []
        self.advisories = []
        self.asked_actions = []

    def fetch(self, url, body):
        """OSV answers in the order of the questions, with an empty object for a version without advisories."""
        if url == check_pins.NEWEST_YTDLP:
            return {"info": {"version": self.newest}}
        if url.startswith(check_pins.GITHUB):
            self.assertIsNone(body)
            self.asked_actions = parse_qs(urlsplit(url).query)["affects"][0].split(",")
            return self.advisories
        self.assertEqual(check_pins.OSV, url)
        self.asked = body["queries"]
        found = (self.vulnerable.get(query["package"]["name"]) for query in self.asked)
        return {"results": [{"vulns": [{"id": name}]} if name else {} for name in found]}

    def run_main(self, root=ROOT, fetch=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pins.main(root, fetch or self.fetch)
        return code, out.getvalue() + err.getvalue()

    def test_it_asks_about_every_kind_of_pin_of_the_repository(self):
        self.assertEqual(0, self.run_main()[0])
        asked = {(q["package"]["ecosystem"], q["package"]["name"]) for q in self.asked}
        for pin in (
            ("PyPI", "yt-dlp"),
            ("PyPI", "yt-dlp-ejs"),
            ("PyPI", "pip"),
            ("PyPI", "ruff"),
            ("PyPI", "hatchling"),
            ("PyPI", "uv"),
            ("npm", "@playwright/cli"),
            ("npm", "playwright-core"),
        ):
            self.assertIn(pin, asked)
        # OSV answers "nothing" about the version of any action, also of one known to be bad: GitHub is the one to ask.
        self.assertNotIn("GitHub Actions", {ecosystem for ecosystem, _name in asked})
        actions = dict(action.split("@") for action in self.asked_actions)
        self.assertLessEqual({"actions/checkout", "github/codeql-action", "pypa/gh-action-pypi-publish"}, set(actions))
        for version in actions.values():
            self.assertRegex(version, r"^\d[\w.-]*$")
        # No line with a pin is left out because of how it is written.
        for name in check_pins.REQUIREMENTS:
            text = (ROOT / name).read_text(encoding="utf-8")
            lines = [line for line in text.splitlines() if "==" in line and not line.startswith("#")]
            self.assertEqual(len(lines), len([pin for pin in self.pins if pin.source == name]), name)
        for query in self.asked:
            self.assertRegex(query["version"], r"^\d[\w.-]*$", query)

    def test_a_pin_with_an_advisory_fails_and_is_named_with_its_file(self):
        self.vulnerable = {"hatchling": "GHSA-xxxx-xxxx-xxxx"}
        code, output = self.run_main()
        self.assertEqual(1, code)
        (line,) = output.splitlines()
        self.assertIn("hatchling ", line)
        self.assertIn("(packaging/build-constraints.txt)", line)
        self.assertIn("https://osv.dev/vulnerability/GHSA-xxxx-xxxx-xxxx", line)

    def test_an_action_with_an_advisory_fails_and_is_named_with_its_files(self):
        self.advisories = [
            {"html_url": "https://github.com/advisories/GHSA-yyyy", "vulnerabilities": [{"package": {"name": name}}]}
            for name in ("Actions/Checkout",)
        ]
        code, output = self.run_main()
        self.assertEqual(1, code)
        lines = output.splitlines()
        self.assertEqual(len([pin for pin in self.pins if pin.name == "actions/checkout"]), len(lines))
        for line in lines:
            self.assertIn("- actions/checkout ", line)
            self.assertIn("https://github.com/advisories/GHSA-yyyy", line)
        self.assertIn("(.github/workflows/release.yml)", output)

    def test_yt_dlp_may_be_60_days_behind_and_not_61(self):
        with patch.object(check_pins, "pins", return_value=[check_pins.Pin("PyPI", "yt-dlp", "2026.1.1", "r.txt")]):
            self.newest = "2026.3.2"
            self.assertEqual(0, self.run_main()[0])
            self.newest = "2026.3.3.1"
            code, output = self.run_main()
        self.assertEqual(1, code)
        self.assertIn("yt-dlp 2026.1.1 is 61 days behind 2026.3.3.1", output)

    def test_what_could_not_be_read_is_never_a_pass(self):
        def no_answer(_url, _body):
            raise check_pins.CheckError("the service did not answer.")

        def short_answer(_url, _body):
            return {"results": []}

        def first_page_only(_url, body):
            return {"results": [{"next_page_token": "more"} for _query in body["queries"]]}

        for fetch in (no_answer, short_answer, first_page_only):
            self.assertEqual(2, self.run_main(fetch=fetch)[0])
        full_page = [{"html_url": "x", "vulnerabilities": []}] * check_pins.GITHUB_PAGE
        for answer in ({"message": "rate limit"}, [{"vulnerabilities": None}], full_page):
            self.advisories = answer
            self.assertEqual(2, self.run_main()[0], str(answer)[:60])
        self.advisories = []
        self.newest = "nightly"
        self.assertEqual(2, self.run_main()[0])

    def test_a_file_without_a_pin_that_it_can_read_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (*check_pins.REQUIREMENTS, check_pins.NPM_LOCK, f"{check_pins.WORKFLOWS}/pins.yml"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, root / name)
            self.assertEqual(0, self.run_main(root)[0])
            (root / "requirements.txt").write_text("# requests\nrequests>=2\n", encoding="utf-8")
            code, output = self.run_main(root)
            self.assertEqual(2, code)
            self.assertIn("requirements.txt has no pinned version", output)
            (root / check_pins.NPM_LOCK).write_text("{}", encoding="utf-8")
            (root / "requirements.txt").unlink()
            self.assertEqual(2, self.run_main(root)[0])

    def test_a_service_that_fails_is_asked_again_before_the_error(self):
        answers = [urllib.error.URLError("down"), io.BytesIO(b"busy"), io.BytesIO(b'{"info": {}}')]
        cut_short = http.client.IncompleteRead(b'{"info"')
        with (
            patch.object(check_pins.time, "sleep"),
            patch.object(check_pins.urllib.request, "urlopen", side_effect=answers) as urlopen,
        ):
            self.assertEqual({"info": {}}, check_pins.fetch_json(check_pins.OSV, {"queries": []}))
            self.assertEqual(b'{"queries": []}', urlopen.call_args.args[0].data)
            for failure in (urllib.error.URLError("down"), cut_short):
                urlopen.side_effect = failure
                with self.assertRaises(check_pins.CheckError):
                    check_pins.fetch_json(check_pins.NEWEST_YTDLP)

    def test_only_github_gets_the_token_and_no_redirect_carries_it(self):
        with (
            patch.dict(check_pins.os.environ, {"GITHUB_TOKEN": "value"}),
            patch.object(
                check_pins.urllib.request, "urlopen", side_effect=lambda *_a, **_k: io.BytesIO(b"{}")
            ) as urlopen,
        ):
            for url in (check_pins.GITHUB, check_pins.OSV, check_pins.NEWEST_YTDLP):
                check_pins.fetch_json(url)
        github, osv, pypi = (call.args[0] for call in urlopen.call_args_list)
        self.assertEqual("Bearer value", github.unredirected_hdrs.get("Authorization"))
        self.assertNotIn("Authorization", github.headers)
        for request in (osv, pypi):
            self.assertFalse(request.has_header("Authorization"))


class PinsWorkflowTests(unittest.TestCase):
    def test_it_runs_weekly_only_reads_and_no_merge_waits_for_it(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        triggers = text.split("\non:\n", 1)[1].split("\npermissions:\n", 1)[0]
        self.assertRegex(triggers, r"^  schedule:\n    - cron: '\d+ \d+ \* \* [0-6]'\n  workflow_dispatch:$")
        self.assertEqual(["contents: read"], re.findall(r"(?m)^\s+([\w-]+: (?:read|write))$", text))
        self.assertNotIn("secrets.", text)
        self.assertIn("\n    if: ${{ github.repository == 'engenheirodevideo/get-brolls' }}\n", text)
        checkout, _python, check = workflow_steps(WORKFLOW)["pins"]
        self.assertEqual("false", checkout.with_["persist-credentials"])
        self.assertEqual("python scripts/check_pins.py\n", check.run)
        self.assertEqual({"GITHUB_TOKEN": "${{ github.token }}"}, check.env)


if __name__ == "__main__":
    unittest.main()
