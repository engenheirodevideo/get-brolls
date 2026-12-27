"""`permit --preset` writes the generic conditions of the source, never a license."""

import json
import subprocess
import tempfile
import unittest
from typing import Any

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import CLI_ARGV

from getbrolls.commands import PERMIT_PRESETS
from getbrolls.delivery_render import evidence_line


def call(*args, ok=True) -> Any:
    proc = subprocess.run(
        [*CLI_ARGV, *[str(a) for a in args]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if ok:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    return proc.stdout + proc.stderr


class PermitPresetTests(unittest.TestCase):
    def _candidate(self, root):
        return call(
            "resolve",
            "--url",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "--project",
            root,
        )

    def test_every_preset_points_back_to_the_source_page(self):
        for name, preset in PERMIT_PRESETS.items():
            with self.subTest(preset=name):
                self.assertIn("check the source page: ", preset["text"])
                self.assertTrue(preset["text"].startswith(preset["text"].strip()))
                self.assertTrue(preset["url"].startswith("https://"))
                self.assertTrue(preset["text"].endswith(preset["url"]))

    def test_preset_records_the_generic_terms_as_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._candidate(tmp)
            result = call("permit", "--candidate", c["id"], "--preset", "youtube", "--project", tmp)
            self.assertEqual("permitted", result["rights"]["status"])
            self.assertEqual("per_item_evidence", result["rights"]["basis"])
            self.assertEqual(1, len(result["rights"]["evidence"]))
            self.assertIn("check the source page: ", result["rights"]["evidence"][0])

    def test_preset_does_not_unlock_fetch_by_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._candidate(tmp)
            call("permit", "--candidate", c["id"], "--preset", "nasa", "--project", tmp)
            call("fetch", "--candidate", c["id"], "--project", tmp, ok=False)

    def test_preset_with_evidence_concatenates_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._candidate(tmp)
            result = call(
                "permit",
                "--candidate",
                c["id"],
                "--preset",
                "commons",
                "--evidence",
                "License CC BY-SA 4.0 stated on the page of Café.webm.",
                "--project",
                tmp,
            )
            evidence = result["rights"]["evidence"][0]
            self.assertIn("check the source page: ", evidence)
            self.assertIn("License CC BY-SA 4.0 stated on the page of Café.webm.", evidence)

    def test_the_same_permit_again_adds_no_second_sentence(self):
        """By each route; a different condition is still added after the first."""
        routes = (
            ("--preset", "youtube"),
            ("--evidence", "License CC BY 4.0 stated on the page."),
            (
                "--declared-by",
                "reviewer teste",
                "--declaration-text",
                "I take responsibility for the use of this shot.",
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            c = self._candidate(tmp)
            for number, route in enumerate(routes, start=1):
                for _ in range(2):
                    result = call("permit", "--candidate", c["id"], *route, "--project", tmp)
                    self.assertEqual(number, len(result["rights"]["evidence"]), result["rights"])

    def test_a_sentence_that_a_project_already_has_twice_is_written_once(self):
        self.assertEqual("one; two", evidence_line(["one", "two", "one"], None))

    def test_unknown_preset_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._candidate(tmp)
            call(
                "permit",
                "--candidate",
                c["id"],
                "--preset",
                "unknown_preset",
                "--project",
                tmp,
                ok=False,
            )


if __name__ == "__main__":
    unittest.main()
