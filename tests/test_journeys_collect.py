"""Collection journeys through the real CLI, from the brief to the delivery.

The order: brief → search → candidates → preview → approval → permit → fetch → delivery.

No network at all: the source is the `demo` plugin of `_journeys` (the route copies a synthetic video) and
the cut is real FFmpeg. Each test is one path that a person takes, from start to end; the refusals and the fix
after them stay in the same test, because that is the order in which the person meets them. Safety net for the
module split.
"""

import hashlib
import json
import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _journeys import APPROVAL, EVIDENCE, JourneyCase, brief_with, write_brief
from _media import skip_unless_ffmpeg
from _paths import suggested_argv

OPENING = "demo:1:shot:abertura"
STORM = "demo:1:shot:tempestade"


def stage_items(status, name):
    """The ids of stage `name` in the summary of `status`."""
    return next(row["items"] for row in status["summary"]["stages"] if row["stage"] == name)


@skip_unless_ffmpeg
class BriefToDeliveryJourney(JourneyCase):
    """The whole happy path, following the commands that the product itself suggests."""

    def run_planned(self, command):
        """Runs the command of a plan (`brief` or `status`) exactly as it came, with nothing changed."""
        return run_cli(*suggested_argv(command), env=self.env)

    def test_the_brief_plan_leads_a_person_from_nothing_to_a_verified_delivery(self):
        self.enable_demo()
        write_brief(self.project)
        self.plan_and_search()
        self.preview_stage()
        self.approval_stage()
        self.fetch_stage()
        self.delivery_stage()
        self.second_beat_stage()

    def plan_and_search(self):
        """BRIEF → search plan → candidates: the plan command runs unedited and ties the candidates to the beat."""
        plan = self.gb("brief")
        self.assertEqual({"beats": 2, "covered": 0, "missing": 2, "blocked": 0}, plan["coverage"])
        first = plan["beats"][0]
        self.assertEqual("abertura", first["id"])
        self.assertEqual([], first["candidates"])
        for part in ("--provider demo", "--shot abertura", "mar calmo"):
            self.assertIn(part, first["commands"]["search"])
        self.assertIn("abertura", plan["summary"]["next"])
        found = self.run_planned(first["commands"]["search"])
        self.assertEqual([OPENING, "demo:2:shot:abertura"], [row["id"] for row in found["items"]])
        self.assertEqual({"abertura"}, {row["shot"] for row in found["items"]})
        self.assertEqual({"pending"}, {row["approval"]["status"] for row in found["items"]})
        covered = self.gb("brief")
        self.assertEqual(1, covered["coverage"]["covered"])
        self.assertEqual([OPENING, "demo:2:shot:abertura"], covered["beats"][0]["candidates"])
        self.assertIn("tempestade", covered["summary"]["next"])

    def preview_stage(self):
        """Candidate → preview: GIF, contact sheet and poster go to the project folder; the route ran once."""
        before = self.gb("status")
        self.assertEqual([OPENING, "demo:2:shot:abertura"], stage_items(before, "candidates found"))
        self.assertEqual([], stage_items(before, "previews generated"))
        previewed = self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)
        self.assertEqual("awaiting_approval", previewed["state"])
        self.assertEqual((0.0, 2.0), (previewed["segment"]["start_s"], previewed["segment"]["end_s"]))
        for key in ("gif_path", "contact_sheet_path", "poster_path"):
            self.assertTrue((self.project / "brolls" / previewed["preview"][key]).is_file(), key)
        self.assertEqual([OPENING], self.calls_made())
        self.assertEqual([OPENING], stage_items(self.gb("status"), "previews generated"))

    def approval_stage(self):
        """Human approval recorded word for word; with no rights yet, fetch refuses and writes nothing."""
        approved = self.approve(OPENING)
        self.assertEqual(
            ("approved", "reviewer", APPROVAL), tuple(approved["approval"][k] for k in ("status", "by", "statement"))
        )
        self.assertEqual("chat", approved["approval"]["channel"])
        snapshot = self.ledger_bytes()
        refused = self.gb("fetch", "--candidate", OPENING, expect=1)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertIn("permit", refused["error"])
        self.assertFalse(refused["state_committed"])
        self.assertEqual(snapshot, self.ledger_bytes())
        clips = self.project / "brolls" / "clips"
        self.assertFalse(clips.exists() and any(clips.iterdir()))

    def fetch_stage(self):
        """Permit → fetch: the final cut exists, with the recorded hash and the approved range."""
        permitted = self.permit(OPENING)
        self.assertEqual("permitted", permitted["rights"]["status"])
        self.assertEqual([EVIDENCE], permitted["rights"]["evidence"])
        fetched = self.gb("fetch", "--candidate", OPENING)
        self.assertEqual("verified", fetched["state"])
        out = fetched["output"]
        clip = self.project / "brolls" / out["path"]
        self.assertTrue(out["verified"])
        self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), out["sha256"])
        self.assertEqual(APPROVAL, fetched["approval"]["statement"])
        self.assertEqual(self.item(OPENING)["output"], out)

    def delivery_stage(self):
        """Storyboard and delivery: a dry run writes nothing; delivery makes a folder per beat, the origin beside it."""
        review = self.gb("review")
        page = (self.project / "brolls" / "review.html").read_text(encoding="utf-8")
        self.assertTrue(review["review"].endswith("review.html"))
        self.assertIn(OPENING, page)
        self.assertTrue(self.gb("deliver", "--dry-run")["dry_run"])
        self.assertFalse((self.project / "entrega").exists())
        delivered = self.gb("deliver")
        row = delivered["rows"][0]
        self.assertEqual(["abertura"], [r["beat"] for r in delivered["rows"]])
        self.assertEqual(("verified", "permitted"), (row["state"], row["rights"]))
        self.assertTrue((self.project / "entrega" / row["file"]).is_file())
        origem = self.project / "entrega" / row["file"].split("/", 1)[0] / "ORIGEM.md"
        self.assertIn(EVIDENCE, origem.read_text(encoding="utf-8"))
        self.assertTrue((self.project / "entrega" / "README.md").is_file())
        status = self.gb("status")
        for stage in ("items with a recorded permit", "items delivered", "items verified"):
            self.assertEqual([OPENING], stage_items(status, stage), stage)
        self.assertEqual("brief-search", status["summary"]["do"]["step"])
        self.assertIn("--shot tempestade", status["summary"]["do"]["command"])

    def second_beat_stage(self):
        """Second beat on the same path, following the `do` of status; `verify` checks both cuts."""
        self.run_planned(self.gb("status")["summary"]["do"]["command"])
        self.collect(STORM, start=1, end=3)
        delivered = self.gb("deliver")
        self.assertEqual(["abertura", "tempestade"], [row["beat"] for row in delivered["rows"]])
        final = self.gb("status")
        self.assertEqual([OPENING, STORM], stage_items(final, "items delivered"))
        self.assertEqual({"beats": 2, "covered": 2, "missing": 0, "blocked": 0}, self.gb("brief")["coverage"])
        self.assertNotEqual("brief-search", final["summary"]["do"]["step"])
        verified = self.gb("verify")
        self.assertEqual(2, verified["count"])
        self.assertEqual([OPENING, STORM], [row["id"] for row in verified["verified"]])

    def test_deliver_again_changes_nothing_and_status_does_not_write(self):
        self.enable_demo()
        write_brief(self.project)
        self.search("mar calmo", "abertura")
        self.collect(OPENING)
        first = self.gb("deliver")
        delivered = self.project / "entrega" / first["rows"][0]["file"]
        content = delivered.read_bytes()
        manifest = self.ledger_bytes()
        second = self.gb("deliver")
        self.assertEqual(first["rows"], second["rows"])
        self.assertEqual(content, delivered.read_bytes())
        self.assertEqual(manifest, self.ledger_bytes())
        # `status` is read-only: neither the manifest nor the delivery changes.
        self.gb("status")
        self.assertEqual(manifest, self.ledger_bytes())
        self.assertEqual(content, delivered.read_bytes())


@skip_unless_ffmpeg
class CollectionRefusalJourney(JourneyCase):
    """The order or the data is wrong; each refusal says what is missing, writes nothing, and the fix follows."""

    def setUp(self):
        super().setUp()
        self.enable_demo()
        write_brief(self.project)
        self.search("mar calmo", "abertura")

    def refused(self, *args):
        """Runs `args` expecting a data refusal: the manifest stays the same byte for byte."""
        snapshot = self.ledger_bytes()
        error = self.gb(*args, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertFalse(error["state_committed"])
        self.assertEqual(snapshot, self.ledger_bytes())
        return error["error"]

    def test_stage_order_is_enforced_and_each_refusal_names_the_missing_step(self):
        self.assertIn(
            "preview", self.refused("approve", "--candidate", OPENING, "--by", "reviewer", "--statement", APPROVAL)
        )
        self.assertIn("There is no valid human approval", self.refused("fetch", "--candidate", OPENING))
        self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)
        self.assertIn("There is no valid human approval", self.refused("fetch", "--candidate", OPENING))
        self.approve(OPENING)
        self.assertIn("permit", self.refused("fetch", "--candidate", OPENING))
        self.assertIn("--evidence", self.refused("permit", "--candidate", OPENING))
        self.permit(OPENING)
        # Recovery: the same chain, now in the right order, delivers the cut.
        self.assertTrue(self.gb("fetch", "--candidate", OPENING)["output"]["verified"])

    def test_invalid_ranges_and_unknown_candidates_are_refused_and_a_valid_rerun_works(self):
        self.assertIn(
            "The range is not valid", self.refused("preview", "--candidate", OPENING, "--start", 3, "--end", 1)
        )
        self.assertIn(
            "goes past the end of the video",
            self.refused("preview", "--candidate", OPENING, "--start", 0, "--end", 30),
        )
        self.assertIn("not found", self.refused("preview", "--candidate", "demo:zz", "--start", 0, "--end", 1))
        self.assertIn("not found", self.refused("fetch", "--candidate", "demo:zz"))
        self.assertEqual([], self.calls_made(), "no refusal went as far as asking the source for media")
        self.assertEqual(
            "awaiting_approval", self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)["state"]
        )

    def test_changing_the_range_after_approval_voids_it_until_a_new_approval(self):
        self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)
        self.approve(OPENING)
        self.permit(OPENING)
        moved = self.gb("preview", "--candidate", OPENING, "--start", 1, "--end", 3)
        self.assertEqual(("pending", "awaiting_approval"), (moved["approval"]["status"], moved["state"]))
        self.assertIn("There is no valid human approval", self.refused("fetch", "--candidate", OPENING))
        self.approve(OPENING)
        fetched = self.gb("fetch", "--candidate", OPENING)
        self.assertEqual(1.0, fetched["segment"]["start_s"])
        self.assertTrue(fetched["output"]["verified"])
        self.assertEqual(2.0, self.gb("verify")["verified"][0]["media"]["duration_s"])

    def test_an_approval_whose_range_was_edited_behind_the_cli_is_not_honoured(self):
        self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)
        self.approve(OPENING)
        self.permit(OPENING)
        manifest = self.project / "brolls" / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["items"][0]["segment"]["end_s"] = 4.0
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual("approved", self.item(OPENING)["approval"]["status"])
        self.assertIn("There is no valid human approval", self.refused("fetch", "--candidate", OPENING))
        self.assertEqual([], list((self.project / "brolls").glob("clips/*")))

    def test_a_rejected_candidate_cannot_be_fetched_until_the_person_approves_it_again(self):
        self.gb("preview", "--candidate", OPENING, "--start", 0, "--end", 2)
        self.approve(OPENING)
        self.permit(OPENING)
        # A reason in Portuguese on purpose: the accents go through the command line and the manifest unchanged.
        rejected = self.gb("reject", "--candidate", OPENING, "--reason", "Não é o mar certo.")
        self.assertEqual("rejected", rejected["approval"]["status"])
        self.assertIn("There is no valid human approval", self.refused("fetch", "--candidate", OPENING))
        self.assertEqual(["Não é o mar certo."], [self.item(OPENING)["rejection"]["reason"]])
        self.approve(OPENING)
        self.assertNotIn("rejection", self.item(OPENING))
        self.assertTrue(self.gb("fetch", "--candidate", OPENING)["output"]["verified"])

    def test_a_tampered_clip_fails_verify_and_a_rerun_after_the_fix_passes(self):
        fetched = self.collect(OPENING)
        clip = self.project / "brolls" / fetched["output"]["path"]
        original = clip.read_bytes()
        damaged = bytearray(original)
        damaged[len(damaged) // 2] ^= 0xFF
        clip.chmod(0o644)
        clip.write_bytes(bytes(damaged))
        error = self.gb("verify", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn(OPENING, error["message"])
        self.assertFalse(self.item(OPENING)["output"]["verified"])
        # `deliver` does not take a cut that is no longer verified.
        delivered = self.gb("deliver")
        self.assertEqual([], delivered["rows"])
        clip.write_bytes(original)
        self.assertEqual(1, self.gb("verify")["count"])
        self.assertTrue(self.item(OPENING)["output"]["verified"])


class BriefAndSearchRefusalJourney(JourneyCase):
    """The search plan refuses what BRIEF.md does not allow; fixing the brief and trying again solves it."""

    def setUp(self):
        super().setUp()
        self.enable_demo()

    def test_a_source_outside_the_beat_is_refused_and_registers_nothing_until_the_brief_allows_it(self):
        write_brief(self.project)
        error = self.gb("search", "--provider", "youtube", "--query", "sea", "--shot", "abertura", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn("only accepts footage from demo", error["error"])
        self.assertFalse((self.project / "brolls" / "manifest.json").exists() and self.manifest()["items"])
        # Recovery 1: the right source passes. Recovery 2: the brief now allows the other source.
        self.assertEqual(2, len(self.search("mar calmo", "abertura")["items"]))
        data = brief_with()
        data["beats"][1]["allowed_sources"] = ["demo", "youtube"]
        write_brief(self.project, data)
        self.assertEqual(["demo", "youtube"], self.gb("brief")["beats"][1]["resolved"]["allowed_sources"])

    def test_a_search_without_results_is_an_answer_not_a_failure_and_leaves_the_beat_uncovered(self):
        write_brief(self.project)
        empty = self.search("nada aqui", "abertura")
        self.assertEqual([], empty["items"])
        self.assertIn("no candidates", empty["summary"]["line"])
        self.assertEqual(0, self.gb("brief")["coverage"]["covered"])
        self.assertEqual(2, len(self.search("mar calmo", "abertura")["items"]))
        self.assertEqual(1, self.gb("brief")["coverage"]["covered"])

    def test_searching_the_same_beat_twice_does_not_duplicate_candidates(self):
        write_brief(self.project)
        self.search("mar calmo", "abertura")
        again = self.search("mar calmo", "abertura")
        self.assertEqual(2, len(again["items"]))
        self.assertEqual([OPENING, "demo:2:shot:abertura"], [row["id"] for row in self.manifest()["items"]])

    def test_a_brief_from_a_newer_version_is_refused_and_a_valid_one_is_accepted(self):
        write_brief(self.project, {"version": 2})
        error = self.gb("brief", "--validate", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn("newer version", error["error"])
        write_brief(self.project)
        validated = self.gb("brief", "--validate")
        self.assertTrue(validated["valid"])
        self.assertEqual(2, validated["beats"])

    def test_a_source_that_is_not_installed_is_refused_by_the_brief_until_its_plugin_is_enabled(self):
        self.gb("plugins", "--action", "disable", "--id", "demo", "--yes", project=False)
        write_brief(self.project)
        error = self.gb("brief", "--validate", expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn("defaults.allowed_sources", error["error"])
        self.assertIn("youtube", error["error"])
        self.gb("plugins", "--action", "enable", "--id", "demo", "--yes", project=False)
        self.assertTrue(self.gb("brief", "--validate")["valid"])


if __name__ == "__main__":
    unittest.main()
