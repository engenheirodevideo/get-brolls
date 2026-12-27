"""Journey of the Storyboard review: preview → `review` → exported decision → `import-review` → permit → fetch.

It is the other way to approve (the one with `approve` is in `test_journeys_collect`). The decision on the page only
counts for the shot that the person saw: if the range changed, `import-review` skips that item, and generating the
page again fixes it. Through the real CLI, with the local `demo` plugin and the real FFmpeg.
"""

import json
import re
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _journeys import JourneyCase, write_brief
from _media import skip_unless_ffmpeg

FIRST = "demo:1:shot:abertura"
SECOND = "demo:2:shot:abertura"


@skip_unless_ffmpeg
class StoryboardJourney(JourneyCase):
    def setUp(self):
        super().setUp()
        self.enable_demo()
        write_brief(self.project)
        self.search("mar calmo", "abertura")
        self.gb("preview", "--candidate", FIRST, "--start", 0, "--end", 2)

    def exported(self, states):
        """The page that `review` generates and the decisions the person would mark on it (`states`: id → state)."""
        page = Path(self.gb("review")["review"]).read_text(encoding="utf-8")
        found = re.search(r"window.GETBROLLS_REVIEW=(.*?);</script>", page)
        assert found is not None, "review.html without the embedded payload"
        payload = json.loads(found.group(1))
        for row in payload["items"]:
            row["state"] = states.get(row["id"], row["state"])
        return payload

    def save(self, payload, name="20261029-120000.json"):
        folder = self.project / "brolls" / "reviews"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_a_decision_from_the_page_approves_the_previewed_range_and_the_clip_is_collected(self):
        payload = self.exported({FIRST: "approved"})
        self.assertEqual("getbrolls-review", payload["type"])
        self.assertEqual({FIRST: "pending", SECOND: "pending"}, {row["id"]: "pending" for row in payload["items"]})
        self.save(payload)
        imported = self.gb("import-review", "--by", "reviewer")
        self.assertEqual([], imported["skipped"])
        approval = self.item(FIRST)["approval"]
        self.assertEqual(
            ("approved", "reviewer", "storyboard"), (approval["status"], approval["by"], approval["channel"])
        )
        self.assertEqual("pending", self.item(SECOND)["approval"]["status"])
        self.permit(FIRST)
        fetched = self.gb("fetch", "--candidate", FIRST)
        self.assertTrue(fetched["output"]["verified"])
        self.assertTrue((self.project / "brolls" / fetched["output"]["path"]).is_file())

    def test_a_rejection_from_the_page_blocks_the_fetch_until_the_person_decides_again(self):
        self.save(self.exported({FIRST: "rejected"}))
        self.gb("import-review", "--by", "reviewer")
        self.assertEqual("rejected", self.item(FIRST)["approval"]["status"])
        self.permit(FIRST)
        refused = self.gb("fetch", "--candidate", FIRST, expect=1)
        self.assertIn("There is no valid human approval", refused["error"])
        self.approve(FIRST)
        self.assertTrue(self.gb("fetch", "--candidate", FIRST)["output"]["verified"])

    def test_a_decision_made_before_the_range_changed_is_skipped_and_a_new_page_fixes_it(self):
        stale = self.exported({FIRST: "approved"})
        self.gb("preview", "--candidate", FIRST, "--start", 1, "--end", 3)
        self.save(stale)
        # The other shot of the page was left pending: with the only decision out, nothing was imported.
        refused = self.gb("import-review", "--by", "reviewer", expect=1)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertIn(f"Shot {FIRST} changed after you decided", refused["error"])
        self.assertEqual("pending", self.item(FIRST)["approval"]["status"])
        self.permit(FIRST)
        self.assertIn("There is no valid human approval", self.gb("fetch", "--candidate", FIRST, expect=1)["error"])
        # Recovery: new page, new decision, new range.
        self.save(self.exported({FIRST: "approved"}), "20261029-130000.json")
        again = self.gb(
            "import-review", "--by", "reviewer", "--file", self.project / "brolls" / "reviews" / "20261029-130000.json"
        )
        self.assertEqual([], again["skipped"])
        fetched = self.gb("fetch", "--candidate", FIRST)
        self.assertEqual(1.0, fetched["segment"]["start_s"])
        self.assertTrue(fetched["output"]["verified"])

    def test_approving_a_candidate_nobody_previewed_skips_only_that_shot_and_names_it(self):
        self.save(self.exported({FIRST: "approved", SECOND: "approved"}))
        imported = self.gb("import-review", "--by", "reviewer")
        self.assertEqual(1, imported["imported"])
        self.assertEqual([(SECOND, "invalid_item")], [(row["id"], row["reason"]) for row in imported["skipped"]])
        self.assertIn(SECOND, imported["skipped"][0]["detail"])
        self.assertIn("was not approved: it has no chosen range; run preview", imported["skipped"][0]["detail"])
        self.assertEqual("approved", self.item(FIRST)["approval"]["status"])
        self.assertEqual("pending", self.item(SECOND)["approval"]["status"])
        # The next documented steps work for the approved shot.
        self.permit(FIRST)
        self.assertTrue(self.gb("fetch", "--candidate", FIRST)["output"]["verified"])

    def test_a_file_with_only_unpreviewed_approvals_fails_naming_the_shot_and_changes_nothing(self):
        payload = self.exported({SECOND: "approved"})
        payload["items"] = [row for row in payload["items"] if row["id"] == SECOND]
        self.save(payload)
        snapshot = self.ledger_bytes()
        error = self.gb("import-review", "--by", "reviewer", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn(SECOND, error["error"])
        self.assertIn("was not approved: it has no chosen range; run preview", error["error"])
        self.assertEqual(snapshot, self.ledger_bytes())

    def test_importing_without_any_saved_decision_or_without_a_name_is_refused(self):
        self.gb("review")
        error = self.gb("import-review", "--by", "reviewer", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("pending", self.item(FIRST)["approval"]["status"])
        usage = self.raw("import-review")
        self.assertEqual(2, usage.returncode)
        self.assertIn("--by", usage.stderr)


if __name__ == "__main__":
    unittest.main()
