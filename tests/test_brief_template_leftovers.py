"""`brief --validate` does not call valid a template that nobody filled in.

L-6: `init-brief` followed by `brief --validate`, with nothing edited, answered
"valid: 1 beat" with the title "Replace with the real name of the video", and the agent went on
to search for the sample text of the template.
"""

import copy
import tempfile
import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from test_brief import VALID, write_brief


class TemplateLeftovers(unittest.TestCase):
    def test_the_untouched_template_is_not_called_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-brief", "--project", tmp)
            payload = run_cli("brief", "--validate", "--project", tmp)
        summary = payload["summary"]
        self.assertNotIn("is valid", summary["line"])
        self.assertTrue(any("video.title" in problem for problem in summary["problems"]), summary["problems"])
        self.assertTrue(any('"opening"' in problem for problem in summary["problems"]), summary["problems"])
        self.assertIn("Resolve the points", summary["next"])

    def test_one_placeholder_left_behind_is_named(self):
        data = copy.deepcopy(VALID)
        data["beats"][0]["target"] = "O que precisa aparecer na tela neste trecho"
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, data)
            problems = run_cli("brief", "--validate", "--project", tmp)["summary"]["problems"]
        self.assertEqual(1, len(problems), problems)
        self.assertIn("target", problems[0])

    def test_a_filled_brief_stays_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, VALID)
            payload = run_cli("brief", "--validate", "--project", tmp)
        self.assertIn("is valid", payload["summary"]["line"])
        self.assertEqual([], payload["summary"]["problems"])


if __name__ == "__main__":
    unittest.main()
