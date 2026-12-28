"""The next step follows the real flow, even without a BRIEF.md, and never goes in circles."""

import json
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_video
from _paths import suggested_argv

from getbrolls._paths import quote_arg
from getbrolls.cli import build_parser
from getbrolls.commands import status_next
from getbrolls.guidance import next_action
from getbrolls.ledger import Ledger
from getbrolls.models import candidate

PROJECT = "/tmp/project-without-brief"
NO_BRIEF_OPENING = "Before I search for anything"


def no_brief_state(**counts):
    base: dict[str, int] = dict.fromkeys(
        ("candidates", "previews", "pending", "rejected", "approved", "permitted", "delivered", "verified"), 0
    )
    base.update(counts)
    return {
        "project": PROJECT,
        "counts": base,
        "format_pending": 0,
        "brief": None,
        "review_page": False,
        "rights_mode": "per_item_evidence",
        "undelivered": 0,
    }


class NoBriefFollowsTheRealStage(unittest.TestCase):
    """Without a BRIEF.md, `do` repeated "Before I search..." even after the delivery."""

    def test_an_empty_project_still_starts_with_the_brief(self):
        action = next_action(no_brief_state())
        self.assertEqual("init-brief", action["step"])
        self.assertIn(NO_BRIEF_OPENING, action["for_human"])

    def test_after_the_human_approved_the_ladder_follows_the_real_stage(self):
        cases = {
            "permit": {"candidates": 1, "previews": 1, "approved": 1},
            "fetch": {"candidates": 1, "previews": 1, "approved": 1, "permitted": 1},
            "verify": {"candidates": 1, "previews": 1, "approved": 1, "permitted": 1, "delivered": 1},
            "done": {"candidates": 1, "previews": 1, "approved": 1, "permitted": 1, "delivered": 1, "verified": 1},
        }
        for step, counts in cases.items():
            with self.subTest(step=step):
                action = next_action(no_brief_state(**counts))
                self.assertEqual(step, action["step"])
                self.assertNotIn(NO_BRIEF_OPENING, action["for_human"])

    def test_verified_but_not_in_entrega_asks_for_deliver(self):
        state = no_brief_state(candidates=1, previews=1, approved=1, permitted=1, delivered=1, verified=1)
        state["undelivered"] = 1
        self.assertEqual("deliver", next_action(state)["step"])

    def test_a_preview_waiting_for_a_decision_outranks_the_missing_brief(self):
        """A pending human decision wins, as in all the rest of the ladder."""
        action = next_action(no_brief_state(candidates=3, previews=1, pending=1))
        self.assertEqual("approve", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertNotIn(NO_BRIEF_OPENING, action["for_human"])

    def test_previews_already_decided_do_not_bring_the_brief_back(self):
        action = next_action(no_brief_state(candidates=3, previews=1, rejected=1))
        self.assertNotEqual("init-brief", action["step"])

    def test_with_candidates_the_brief_suggestion_does_not_claim_nothing_was_searched(self):
        # Before the first approval the plan still helps to choose; the sentence just cannot
        # say "before I search" to someone who has already searched.
        action = next_action(no_brief_state(candidates=2))
        self.assertEqual("init-brief", action["step"])
        self.assertIn("/get-brolls:get-brolls-brief", action["for_human"])
        self.assertNotIn(NO_BRIEF_OPENING, action["for_human"])


@skip_unless_ffmpeg
class NoBriefDeliveryReadme(unittest.TestCase):
    def test_deliver_and_the_readme_close_the_flow_without_asking_for_a_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            synth_video(src, size="160x90", duration=3, rate=10)
            cid = run_cli("resolve", "--file", src, project=root)["id"]
            run_cli("preview", "--candidate", cid, "--start", 0.5, "--end", 1.5, project=root)
            run_cli(
                "approve",
                "--candidate",
                cid,
                "--by",
                "reviewer",
                "--channel",
                "chat",
                "--statement",
                "I approve this shot.",
                project=root,
            )
            self.assertEqual("permit", run_cli("status", project=root)["summary"]["do"]["step"])
            run_cli("permit", "--candidate", cid, "--evidence", "Local synthetic video", project=root)
            run_cli("fetch", "--candidate", cid, project=root)
            run_cli("verify", project=root)
            delivered = run_cli("deliver", project=root)
            self.assertNotIn(NO_BRIEF_OPENING, delivered["summary"]["next"])
            self.assertIn("All done", delivered["summary"]["next"])
            readme = (root / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertNotIn(NO_BRIEF_OPENING, readme)
            self.assertEqual("done", run_cli("status", project=root)["summary"]["do"]["step"])


def with_brief_state(**counts):
    state = no_brief_state(**counts)
    state["brief"] = {"beats": 1, "covered": 1, "missing": [], "conflicts": []}
    return state


class ApprovedItemsComeBeforeLeftoverPreviews(unittest.TestCase):
    """After `approve`, the next step asked for a preview of the leftover candidates."""

    DOWNSTREAM: tuple[tuple[str, dict[str, int], int], ...] = (
        ("permit", {"approved": 1}, 0),
        ("fetch", {"approved": 1, "permitted": 1}, 0),
        ("verify", {"approved": 1, "permitted": 1, "delivered": 1}, 0),
        ("deliver", {"approved": 1, "permitted": 1, "delivered": 1, "verified": 1}, 1),
    )

    def test_do_sends_approved_items_down_the_flow_before_previewing_leftovers(self):
        for step, counts, undelivered in self.DOWNSTREAM:
            for factory in (with_brief_state, no_brief_state):
                with self.subTest(step=step, brief=factory.__name__):
                    state = factory(candidates=4, previews=1, **counts)
                    state.update(pending_preview=3, undelivered=undelivered)
                    state.update(duration_unknown=3, inspect_candidate="youtube:leftover")
                    self.assertEqual(step, next_action(state)["step"])

    def test_next_names_the_same_downstream_step(self):
        for step, counts, undelivered in self.DOWNSTREAM:
            with self.subTest(step=step):
                full = dict(no_brief_state(candidates=4, previews=1, **counts)["counts"])
                phrase = status_next(full, 0, pending_preview=3, undelivered=undelivered)
                self.assertIn(step, phrase)
                self.assertNotIn("Generate previews", phrase)

    def test_without_any_approval_leftovers_still_get_a_preview(self):
        state = with_brief_state(candidates=4, previews=0)
        state["pending_preview"] = 4
        self.assertEqual("preview", next_action(state)["step"])
        counts = dict(state["counts"])
        self.assertIn("Generate previews", status_next(counts, 0, pending_preview=4, undelivered=0))


LOCAL_BRIEF = {
    "version": 1,
    "video": {
        "title": "Test video",
        "objective": "Check that the next step moves forward",
        "audience": "Tests",
        "delivery": {"format": "native", "duration_s": 30, "platform": "instagram"},
    },
    "rights": {"posture": "per_item_evidence", "stock_allowed": False, "notes": None},
    "defaults": {"allowed_sources": ["local"], "intent": "literal", "duration_hint_s": 3, "stock": False},
    "beats": [
        {
            "id": "opening",
            "narration": "The test pattern appears on the café screen.",
            "target": "Colorful test pattern",
        }
    ],
}

# What only the human would say: the test plays that part and fills in the places in UPPERCASE.
HUMAN_FILLS = {
    '"THEIR EXACT WORDS"': "I approve this shot for the video.",
    "NAME": "reviewer team",
    "REAL_EVIDENCE": "Synthetic video generated locally by the test",
}
LADDER_ORDER = ("preview", "approve", "permit", "fetch", "verify", "deliver", "done")


@skip_unless_ffmpeg
class FollowingDoFinishesTheFlow(unittest.TestCase):
    """Following `summary.do` to the letter goes from the candidate to the delivery, without going back."""

    def test_following_summary_do_reaches_done_and_never_repeats_a_step(self):
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "BRIEF.md").write_text(
                "---\ntype: brief\n---\n\n```json\n" + json.dumps(LOCAL_BRIEF, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            for name in ("a.mp4", "b.mp4"):
                synth_video(
                    root / name,
                    size="160x90",
                    duration=6,
                    rate=10,
                    pattern="testsrc" if name == "a.mp4" else "testsrc2",
                )
                run_cli("resolve", "--file", root / name, "--shot", "opening", project=root)
            seen = []
            for _ in range(12):
                action = run_cli("status", project=root)["summary"]["do"]
                seen.append(action["step"])
                if action["step"] == "done":
                    break
                self.assertIn(action["step"], LADDER_ORDER, seen)
                command = action["command"]
                for placeholder, value in HUMAN_FILLS.items():
                    command = command.replace(placeholder, quote_arg(value))  # quoted for the OS, as the person would
                argv = suggested_argv(command)
                parser.parse_args(argv)
                run_cli(*argv)
            self.assertEqual("done", seen[-1], seen)
            positions = [LADDER_ORDER.index(step) for step in seen]
            # Each rung appears once and only forward: no loop and no going back.
            self.assertEqual(sorted(set(positions)), positions, seen)
            self.assertIn("permit", seen)
            self.assertEqual("permit", seen[seen.index("approve") + 1], seen)


class InspectCommandCarriesTheBeat(unittest.TestCase):
    """L-3: the `inspect` of the rung came out with `--query NARRATION_OR_TARGET` even with the beat in the brief."""

    def test_the_inspect_rung_uses_the_narration_of_the_candidates_beat(self):

        brief = json.loads(json.dumps(LOCAL_BRIEF))
        brief["defaults"]["allowed_sources"] = ["youtube"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "BRIEF.md").write_text(
                "```json\n" + json.dumps(brief, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            ledger = Ledger(tmp)
            item = candidate("youtube", "abcdefghijk", "No duration", "https://www.youtube.com/watch?v=abcdefghijk")
            item["id"] += ":shot:opening"
            item["shot"] = "opening"
            item["acquisition"].update(status="available", method="yt-dlp")
            ledger.save_many("fixture", [ledger.add(item)])
            action = run_cli("status", project=root)["summary"]["do"]
        self.assertEqual("inspect", action["step"])
        self.assertNotIn("NARRATION_OR_TARGET", action["command"])
        argv = suggested_argv(action["command"])
        parsed = build_parser().parse_args(argv)
        self.assertEqual(LOCAL_BRIEF["beats"][0]["narration"], parsed.query)

    def test_without_a_beat_the_placeholder_stays_for_the_agent_to_fill(self):
        state = with_brief_state(candidates=1)
        state.update(duration_unknown=1, inspect_candidate="youtube:abcdefghijk", pending_preview=1)
        self.assertIn("NARRATION_OR_TARGET", next_action(state)["command"])


if __name__ == "__main__":
    unittest.main()
