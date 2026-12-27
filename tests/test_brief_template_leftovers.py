"""`brief --validate` does not call valid a template that nobody filled in.

L-6: `init-brief` followed by `brief --validate`, with nothing edited, answered
"valid: 1 beat" with the title "Replace with the real name of the video", and the agent went on
to search for the sample text of the template.
"""

import copy
import json
import tempfile
import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import suggested_argv
from test_brief import VALID, write_brief

from getbrolls.brief import TEMPLATE_BEAT_TEXT, TEMPLATE_VIDEO_TEXT
from getbrolls.guidance import next_action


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


class NextStepWithTheTemplate(unittest.TestCase):
    """`status` and `brief` ask for the real text before a search, the same as `brief --validate`."""

    EXAMPLES = tuple(
        text for texts in (TEMPLATE_VIDEO_TEXT, TEMPLATE_BEAT_TEXT) for pair in texts.values() for text in pair
    )

    def assert_asks_for_the_brief(self, tmp):
        do = run_cli("status", "--project", tmp)["summary"]["do"]
        self.assertEqual("brief-template", do["step"])
        self.assertTrue(do["blocking_human"], "only the person knows what the video is about")
        self.assertNotIn("search for it now", do["for_human"])
        for text in self.EXAMPLES:
            self.assertNotIn(text, json.dumps(do, ensure_ascii=False))
        problems = run_cli(*suggested_argv(do["command"]))["summary"]["problems"]
        self.assertTrue(any("example" in problem for problem in problems), problems)
        self.assertEqual(do["for_human"], run_cli("brief", "--project", tmp)["summary"]["next"])
        return do

    def test_the_untouched_template_asks_to_fill_in_the_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init", "--project", tmp)
            run_cli("init-brief", "--project", tmp)
            self.assertIn("4 fields", self.assert_asks_for_the_brief(tmp)["why"])

    def test_one_field_left_from_an_older_template_asks_too(self):
        data = copy.deepcopy(VALID)
        data["beats"][1]["target"] = TEMPLATE_BEAT_TEXT["target"][1]
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init", "--project", tmp)
            write_brief(tmp, data)
            self.assertIn("1 field of", self.assert_asks_for_the_brief(tmp)["for_human"])

    def test_a_filled_brief_goes_to_the_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init", "--project", tmp)
            write_brief(tmp, VALID)
            self.assertEqual("brief-search", run_cli("status", "--project", tmp)["summary"]["do"]["step"])

    def test_approved_shots_go_first_and_the_example_is_never_searched_for(self):
        counts = {"candidates": 1, "previews": 1, "approved": 1, "permitted": 0, "delivered": 0, "verified": 0}
        brief = {
            "beats": 2,
            "covered": 1,
            "missing": [{"id": "opening", "search": "search --query example"}],
            "conflicts": [],
            "template": ["The beat still has the example target."],
        }
        state = {"project": "/tmp/p", "counts": counts, "brief": brief, "candidate": "local:a"}
        self.assertEqual("permit", next_action(state)["step"])
        done = {**counts, "permitted": 1, "delivered": 1, "verified": 1}
        self.assertEqual("brief-template", next_action({**state, "counts": done})["step"])

    def test_inspect_does_not_look_for_the_example_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-brief", "--project", tmp)
            url = "https://www.youtube.com/watch?v=abcdefghijk"
            run_cli("resolve", "--url", url, "--shot", "opening", "--project", tmp)
            do = run_cli("status", "--project", tmp)["summary"]["do"]
        self.assertEqual("inspect", do["step"])
        self.assertIn("--query NARRATION_OR_TARGET", do["command"])


if __name__ == "__main__":
    unittest.main()
