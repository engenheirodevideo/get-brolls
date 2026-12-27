"""`search --shot`: the beat in BRIEF.md decides which source its footage may come from.

`search --provider youtube --shot opening` on a beat that allows only NASA used to be
accepted in silence, and the candidate was linked to the beat as if the source were allowed.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_brief import VALID, write_brief
from test_search_flags import args, found, manifest

from getbrolls import providers
from getbrolls.commands import execute
from getbrolls.runtime import audited


def brief_with(project, **sources_by_beat):
    data = copy.deepcopy(VALID)
    for beat in data["beats"]:
        if beat["id"] in sources_by_beat:
            beat["allowed_sources"] = sources_by_beat[beat["id"]]
    write_brief(project, data)


class BeatSourcesAreEnforced(unittest.TestCase):
    def test_an_explicit_provider_outside_the_beat_is_refused_with_the_allowed_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief_with(tmp, opening=["nasa", "commons"])
            with (
                patch.object(providers, "search", return_value=found()) as search,
                self.assertRaises(Exception) as caught,
            ):
                audited(args(tmp, provider="youtube", shot="opening"), execute)
            message = str(caught.exception)
            self.assertIn("opening", message)
            self.assertIn("youtube", message)
            self.assertIn("nasa, commons", message)
            search.assert_not_called()
            self.assertEqual([], manifest(tmp)["items"])

    def test_a_beat_with_only_local_material_points_to_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief_with(tmp, opening=["local"])
            with patch.object(providers, "search", return_value=found()), self.assertRaises(Exception) as caught:
                audited(args(tmp, provider="youtube", shot="opening"), execute)
            self.assertIn("resolve", str(caught.exception))

    def test_an_allowed_provider_still_searches_and_links_the_beat(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief_with(tmp, opening=["youtube"])
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, provider="youtube", shot="opening"), execute)
            self.assertEqual("opening", result["items"][0]["shot"])

    def test_auto_only_asks_the_sources_the_beat_allows(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief_with(tmp, opening=["nasa"])
            with patch.object(providers, "search", return_value=[]) as search:
                audited(args(tmp, provider="auto", shot="opening"), execute)
            self.assertEqual({"nasa"}, {call.args[0] for call in search.call_args_list})

    def test_a_shot_outside_the_brief_and_a_project_without_brief_keep_working(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief_with(tmp, opening=["nasa"])
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, provider="youtube", shot="free-scene"), execute)
            self.assertEqual("free-scene", result["items"][0]["shot"])
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, provider="youtube", shot="opening"), execute)
            self.assertEqual("opening", result["items"][0]["shot"])

    def test_a_broken_brief_does_not_block_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "BRIEF.md").write_text("```json\n" + json.dumps({"version": 2}) + "\n```\n", encoding="utf-8")
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, provider="youtube", shot="opening"), execute)
            self.assertEqual(1, len(result["items"]))


if __name__ == "__main__":
    unittest.main()
