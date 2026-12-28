"""Next human step: every suggestion of the ladder is a command that the CLI accepts."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import synth_video
from _paths import CLI_ARGV, suggested_argv

from getbrolls.cli import build_parser
from getbrolls.commands import STATUS_LADDER, status_next
from getbrolls.guidance import STEPS, command_for, leftovers, next_action
from getbrolls.summaries import summary_next

# The command passes `--project` on as it came, without resolving symbolic links: this way
# `do.command` and the `project` of the report name the same path.
PROJECT = "/tmp/video-project"
ABSOLUTE = PROJECT


def base_state(**extra):
    state = {
        "project": PROJECT,
        "counts": dict.fromkeys(("candidates", "previews", "approved", "permitted", "delivered", "verified"), 0),
        "format_pending": 0,
        "brief": {"beats": 1, "covered": 1, "missing": [], "conflicts": []},
        "review_page": False,
        "rights_mode": "per_item_evidence",
    }
    state.update(extra)
    return state


def full(**counts):
    return {**base_state()["counts"], **counts}


# One state per rung of the ladder, from top to bottom.
LADDER_STATES = {
    "init-brief": base_state(brief=None),
    "brief-invalid": base_state(brief={"error": 'The beat id "opening" appears more than once in BRIEF.md.'}),
    "format": base_state(format_pending=2, counts=full(candidates=2, previews=2, approved=2)),
    "brief-search": base_state(
        brief={
            "beats": 2,
            "covered": 1,
            "missing": [{"id": "opening", "search": None}],
            "conflicts": [],
        },
        counts=full(candidates=1, previews=1),
    ),
    "search": base_state(),
    "inspect": base_state(counts=full(candidates=3), duration_unknown=2, inspect_candidate="youtube:abc"),
    "preview": base_state(counts=full(candidates=3)),
    "approve": base_state(counts=full(candidates=3, previews=3)),
    "permit": base_state(counts=full(candidates=3, previews=3, approved=3)),
    "fetch": base_state(counts=full(candidates=3, previews=3, approved=3, permitted=3)),
    "verify": base_state(counts=full(candidates=3, previews=3, approved=3, permitted=3, delivered=3)),
    "deliver": base_state(
        counts=full(candidates=3, previews=3, approved=3, permitted=3, delivered=3, verified=3),
        undelivered=3,
    ),
    "done": base_state(counts=full(candidates=3, previews=3, approved=3, permitted=3, delivered=3, verified=3)),
}


class Guidance(unittest.TestCase):
    def test_every_rung_suggests_a_command_the_cli_accepts(self):
        parser = build_parser()
        for step, state in LADDER_STATES.items():
            with self.subTest(step=step):
                action = next_action(state)
                self.assertEqual(step, action["step"])
                if action["command"] is None:
                    self.assertEqual("done", step)
                    continue
                parsed = parser.parse_args(suggested_argv(action["command"]))
                self.assertEqual(ABSOLUTE, parsed.project)

    def test_command_for_every_step_parses(self):
        parser = build_parser()
        for step in STEPS:
            with self.subTest(step=step):
                command = command_for(step, PROJECT, "local:a")
                assert command is not None
                parsed = parser.parse_args(suggested_argv(command))
                self.assertEqual(ABSOLUTE, parsed.project)

    def test_placeholders_stay_uppercase_when_only_the_human_knows(self):
        action = next_action(LADDER_STATES["approve"])
        self.assertIn("--by NAME", action["command"])
        self.assertIn("--channel chat", action["command"])
        self.assertIn("EXACT WORDS", action["command"])

    def test_board_url_only_when_the_server_is_up(self):
        self.assertIsNone(next_action(LADDER_STATES["approve"])["url"])
        # Page built, server stopped: there is no port to promise.
        page = dict(LADDER_STATES["approve"], review_page=True)
        action = next_action(page)
        self.assertIsNone(action["url"])
        self.assertIn("serve --background", action["for_human"])
        self.assertNotIn("127.0.0.1", action["for_human"])
        # Server up: the port it wrote counts, not the default one.
        live = dict(page, board_url="http://127.0.0.1:57114/review.html")
        action = next_action(live)
        self.assertEqual("http://127.0.0.1:57114/review.html", action["url"])
        self.assertIn("http://127.0.0.1:57114/review.html", action["for_human"])
        self.assertNotIn("8767", action["for_human"])

    def test_blocking_human_only_on_review_permit_and_format(self):
        blocking = {step: next_action(state)["blocking_human"] for step, state in LADDER_STATES.items()}
        self.assertEqual(
            {"format", "approve", "permit"},
            {step for step, value in blocking.items() if value},
        )

    def test_user_declaration_permit_does_not_block_the_human(self):
        state = dict(LADDER_STATES["permit"], rights_mode="user_declaration")
        self.assertFalse(next_action(state)["blocking_human"])

    def test_invalid_brief_asks_for_a_fix_instead_of_a_new_brief(self):
        action = next_action(LADDER_STATES["brief-invalid"])
        self.assertEqual("brief-invalid", action["step"])
        self.assertIn("appears more than once", action["why"])
        self.assertIn("brief --validate", action["command"])
        self.assertFalse(action["blocking_human"])

    def test_format_conflict_without_approvals_only_warns_on_the_search_rung(self):
        state = base_state(
            brief={"beats": 1, "covered": 1, "missing": [], "conflicts": ["The brief format differs from RULES.md."]}
        )
        action = next_action(state)
        self.assertEqual("search", action["step"])
        self.assertIn("The brief format", action["for_human"])
        # With something already approved, the same conflict becomes the format rung.
        decided = dict(state, counts=full(candidates=2, previews=2, approved=2))
        self.assertEqual("format", next_action(decided)["step"])

    def test_the_format_rung_speaks_of_lost_approvals_only_when_there_are_any(self):
        conflict = "The brief format differs from RULES.md."
        cases = {
            "approved": (3, 1, [], "old approvals are no longer valid", "will invalidate 1 approval."),
            "nothing approved": (3, 0, [], "no approval is lost", "no approval is lost"),
            "only the conflict": (0, 2, [conflict], "approvals already given are still valid", "conflict to settle"),
        }
        for name, (pending, approved, conflicts, human, agent) in cases.items():
            state = base_state(
                format_pending=pending,
                counts=full(candidates=3, previews=3, approved=approved),
                brief={"beats": 1, "covered": 1, "missing": [], "conflicts": conflicts},
            )
            with self.subTest(name):
                action = next_action(state)
                self.assertEqual(("format", True), (action["step"], action["blocking_human"]))
                self.assertIn(human, action["for_human"])
                self.assertIn(agent, summary_next(action, state))
                if name != "approved":
                    self.assertNotIn("no longer valid", action["for_human"])
                    self.assertNotIn("invalidate", summary_next(action, state))
                for text in conflicts:
                    self.assertIn(text, action["for_human"])

    def test_preview_rung_carries_an_interval_and_points_at_inspect_first(self):
        action = next_action(LADDER_STATES["preview"])
        self.assertIn("--start", action["command"])
        self.assertIn("--end", action["command"])
        self.assertIn("contact sheet", action["for_human"])
        self.assertIn("inspect", action["for_human"])
        self.assertIn("inspect", action["why"])

    def test_a_candidate_without_a_known_duration_gets_inspect_before_preview(self):
        action = next_action(LADDER_STATES["inspect"])
        self.assertEqual("inspect", action["step"])
        self.assertIn("inspect --project", action["command"])
        self.assertIn("youtube:abc", action["command"])
        self.assertIn("--query NARRATION_OR_TARGET", action["command"])
        self.assertFalse(action["blocking_human"])
        # With the duration known, the ladder goes back to the preview rung.
        known = dict(LADDER_STATES["inspect"], duration_unknown=0)
        self.assertEqual("preview", next_action(known)["step"])

    def test_missing_beat_reuses_the_search_ready_from_the_brief(self):
        ready = f'python3 "/x/gb.py" search --project {ABSOLUTE} --query "opening"'
        state = dict(
            LADDER_STATES["brief-search"],
            brief={
                "beats": 2,
                "covered": 1,
                "missing": [{"id": "opening", "search": ready}],
                "conflicts": [],
            },
        )
        action = next_action(state)
        self.assertEqual(ready, action["command"])
        self.assertIn("opening", action["for_human"])

    def test_missing_brief_names_the_slash_command_and_init_brief(self):
        action = next_action(LADDER_STATES["init-brief"])
        self.assertIn("/get-brolls:get-brolls-brief", action["for_human"])
        self.assertIn("init-brief", action["command"])
        self.assertFalse(action["blocking_human"])

    def test_for_human_is_a_sentence_and_why_explains_the_rung(self):
        for step, state in LADDER_STATES.items():
            with self.subTest(step=step):
                action = next_action(state)
                self.assertEqual(
                    {"step", "why", "command", "url", "for_human", "blocking_human"},
                    set(action),
                )
                self.assertTrue(action["why"])
                self.assertTrue(action["for_human"].endswith((".", "!")))


class SuggestedCommandRuns(unittest.TestCase):
    """The command of the rung must not only parse: it has to run for real."""

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_preview_rung_command_runs_on_a_local_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=6, rate=10)
            resolved = subprocess.run(
                [*CLI_ARGV, "resolve", "--file", str(src), "--project", tmp],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(0, resolved.returncode, resolved.stderr)
            candidate = json.loads(resolved.stdout)["id"]
            state = base_state(project=tmp, counts=full(candidates=1), candidate=candidate)
            action = next_action(state)
            self.assertEqual("preview", action["step"])
            done = subprocess.run(
                [*CLI_ARGV, *suggested_argv(action["command"])],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            # A TypeError from --start/--end None would come out as INTERNAL_ERROR (exit 3).
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertNotIn("TypeError", done.stdout + done.stderr)
            self.assertTrue(json.loads(done.stdout)["preview"].get("contact_sheet_path"))


class BoardRoute(unittest.TestCase):
    """With the Storyboard built, the rung of the human decision opens the board by itself."""

    def test_the_board_route_lives_in_the_phrase_and_the_command_still_approves(self):
        """Rung and command name the same action; the board comes in through the phrase and the url."""
        state = dict(LADDER_STATES["approve"], review_page=True)
        action = next_action(state)
        self.assertEqual("approve", action["step"])
        self.assertIn(" approve --project", action["command"])
        self.assertNotIn(" serve ", action["command"])
        self.assertIn("serve --background", action["for_human"])
        # With no server up, `serve` itself prints the address.
        self.assertIsNone(action["url"])
        self.assertTrue(action["blocking_human"])
        parsed = build_parser().parse_args(suggested_argv(action["command"]))
        self.assertEqual(ABSOLUTE, parsed.project)

    def test_the_board_route_imports_without_pointing_at_a_file(self):
        state = dict(LADDER_STATES["approve"], review_page=True)
        action = next_action(state)
        self.assertIn("import-review", action["for_human"])
        self.assertNotIn("--file", action["for_human"])
        command = command_for("import-review", PROJECT)
        assert command is not None
        self.assertNotIn("--file", command)
        build_parser().parse_args(suggested_argv(command))

    def test_without_the_board_the_chat_route_stays(self):
        action = next_action(LADDER_STATES["approve"])
        self.assertIn("--channel chat", action["command"])


class DeliveryRung(unittest.TestCase):
    def test_verified_files_outside_entrega_ask_for_deliver(self):
        action = next_action(LADDER_STATES["deliver"])
        self.assertEqual("deliver", action["step"])
        self.assertIn("deliver --project", action["command"])
        self.assertFalse(action["blocking_human"])

    def test_the_last_rung_is_done_once_everything_is_organised(self):
        self.assertEqual("done", next_action(LADDER_STATES["done"])["step"])


# `summary.next` (the ladder of `status`) and `summary.do.step` (the ladder of `guidance`) are
# two readings of the same state: if they diverge, the person hears two next steps.
LADDER_PHRASES = {
    "search": "record sources",
    "inspect": "no frame",
    "preview": "no frame",
    "approve": "human decision",
    "permit": "permit",
    "fetch": "fetch",
    "verify": "verify",
    "deliver": "deliver",
    "done": "all done",
}


class SameLadder(unittest.TestCase):
    def test_next_and_do_name_the_same_stage_for_every_fixture(self):

        for step, state in LADDER_STATES.items():
            if step not in LADDER_PHRASES:
                # The brief and format rungs have no pair in the ladder of counts.
                continue
            with self.subTest(step=step):
                counts = dict(state["counts"])
                counts.setdefault("pending", 0)
                counts.setdefault("rejected", 0)
                phrase = status_next(
                    counts,
                    state.get("format_pending", 0),
                    pending_preview=state.get("pending_preview", counts["candidates"] - counts["previews"]),
                    undelivered=state.get("undelivered", 0),
                )
                self.assertIn(LADDER_PHRASES[step], phrase.lower(), (step, phrase))
                self.assertEqual(step, next_action(state)["step"])

    def test_a_fully_delivered_project_reports_the_flow_as_complete(self):

        counts = {**full(candidates=3, previews=3, approved=3, permitted=3, delivered=3, verified=3)}
        counts.update(pending=0, rejected=0)
        self.assertIn("All done", status_next(counts, 0, pending_preview=0, undelivered=0))

    def test_verified_files_still_outside_entrega_are_named_by_next_too(self):

        counts = {**full(candidates=3, previews=3, approved=3, permitted=3, delivered=3, verified=3)}
        counts.update(pending=0, rejected=0)
        self.assertIn("deliver", status_next(counts, 0, pending_preview=0, undelivered=3))

    def test_a_rejected_item_without_a_preview_does_not_pin_the_ladder_to_preview(self):

        counts = {**full(candidates=4, previews=3, approved=3, permitted=3, delivered=3, verified=3)}
        counts.update(pending=0, rejected=1)
        self.assertIn("All done", status_next(counts, 0, pending_preview=0, undelivered=0))


class HumanStateWinsOverAgentDraft(unittest.TestCase):
    """Regression: with the delivery ready, the rung pointed at a discarded candidate."""

    def _delivered(self, **extra):
        counts = full(candidates=16, previews=3, approved=2, permitted=2, delivered=2, verified=2)
        counts["pending"] = 0
        counts["rejected"] = 1
        return base_state(counts=counts, undelivered=0, **extra)

    def test_a_finished_flow_says_so_even_with_candidates_left_without_a_preview(self):
        # 13 candidates without a preview stay in the manifest; none of them is the next step.
        action = next_action(self._delivered(pending_preview=13, duration_unknown=5, inspect_candidate="youtube:x"))
        self.assertEqual("done", action["step"])
        self.assertIsNone(action["command"])
        self.assertIn("All done", action["for_human"])
        self.assertIn("13 candidates were left without a decision", action["for_human"])
        self.assertIn("reject", action["for_human"])
        self.assertNotIn("preview of the candidates", action["for_human"])
        self.assertFalse(action["blocking_human"])

    def test_the_same_finished_flow_reads_the_same_in_status_next(self):

        counts = self._delivered()["counts"]
        phrase = status_next(counts, 0, pending_preview=13, undelivered=0)
        self.assertIn("All done", phrase)
        self.assertIn("13 candidates were left without a decision", phrase)

    def test_a_decision_still_pending_is_never_called_a_finished_flow(self):
        """The mandatory stop for review must not turn into an aside about what "was left"."""
        counts = full(candidates=5, previews=5, approved=2, permitted=2, delivered=2, verified=2)
        counts["pending"] = 3
        state = base_state(counts=counts, undelivered=0)
        action = next_action(state)
        self.assertEqual("approve", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertNotIn("All done", action["for_human"])
        self.assertNotIn("without a decision", action["for_human"])
        # And with the three decided, then the flow closes.
        decided = full(candidates=5, previews=5, approved=5, permitted=5, delivered=5, verified=5)
        decided["pending"] = 0
        self.assertEqual("done", next_action(base_state(counts=decided, undelivered=0))["step"])

    def test_status_next_also_refuses_to_close_with_a_decision_pending(self):

        counts = full(candidates=5, previews=5, approved=2, permitted=2, delivered=2, verified=2)
        counts.update(pending=3, rejected=0)
        phrase = status_next(counts, 0, pending_preview=0, undelivered=0)
        self.assertIn("human decision", phrase)
        self.assertNotIn("All done", phrase)

    def test_an_item_with_a_preview_and_no_decision_is_not_a_leftover(self):
        """The leftovers count only candidates without a preview: with a preview, it is a pending decision."""

        counts = full(candidates=10, previews=5, approved=2, permitted=2, delivered=2, verified=2)
        counts.update(pending=3, rejected=0)
        self.assertEqual(5, leftovers(base_state(counts=counts), counts))

    def test_a_pending_decision_wins_over_inspect_and_preview(self):
        counts = full(candidates=8, previews=3)
        counts["pending"] = 3
        state = base_state(
            counts=counts,
            pending_preview=5,
            duration_unknown=5,
            inspect_candidate="youtube:discarded",
        )
        action = next_action(state)
        self.assertEqual("approve", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertIn("3 shot(s)", action["why"])

    def test_status_next_names_the_pending_decision_too(self):

        counts = full(candidates=8, previews=3)
        counts.update(pending=3, rejected=0)
        phrase = status_next(counts, 0, pending_preview=5, undelivered=0)
        self.assertIn("human decision", phrase)
        self.assertNotIn("Generate previews", phrase)


class HumanDecisionOutranksAgentWork(unittest.TestCase):
    """A preview waiting for a decision wins over any rung of the agent's work."""

    def _pending_with_missing_beats(self):
        return base_state(
            brief={
                "beats": 3,
                "covered": 1,
                "missing": [
                    {"id": "opening", "search": None, "intent": "literal", "target": "SLS rocket"},
                    {"id": "closing", "search": None, "intent": "literal", "target": "audience"},
                ],
                "conflicts": [],
            },
            counts=full(candidates=6, previews=5, pending=5),
        )

    def test_pending_previews_beat_the_missing_beat_rung(self):
        action = next_action(self._pending_with_missing_beats())
        self.assertEqual("approve", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertIn("5 shot(s)", action["why"])
        self.assertNotIn("opening", action["for_human"])

    def test_no_search_inspect_or_preview_rung_wins_while_a_human_owes_a_decision(self):
        for extra in (
            {},
            {"duration_unknown": 2, "inspect_candidate": "youtube:abc"},
            {"counts": full(candidates=6, previews=0, pending=5)},
        ):
            with self.subTest(extra=sorted(extra)):
                state = dict(self._pending_with_missing_beats(), **extra)
                self.assertEqual("approve", next_action(state)["step"])

    def test_only_the_format_conflict_outranks_the_human_decision(self):
        state = dict(self._pending_with_missing_beats(), format_pending=2)
        self.assertEqual("format", next_action(state)["step"])

    def test_without_pending_previews_the_missing_beat_rung_comes_back(self):
        state = dict(self._pending_with_missing_beats(), counts=full(candidates=6, previews=5))
        self.assertEqual("brief-search", next_action(state)["step"])

    def test_status_ladder_and_status_next_agree_with_the_guidance_rung(self):
        """`summary.next` and `summary.do` must not name different stages."""

        counts = {
            "candidates": 6,
            "previews": 5,
            "pending": 5,
            "rejected": 0,
            "approved": 0,
            "permitted": 0,
            "delivered": 0,
            "verified": 0,
        }
        line = status_next(counts, 0, pending_preview=1, undelivered=0)
        self.assertIn("decision", line)
        # The raw ladder is read only after the human decision: its search rung
        # can never answer for a project with a preview on the table.
        ladder = next(
            step for matches, step in STATUS_LADDER if matches({**counts, "pending_preview": 1, "undelivered": 0})
        )
        self.assertNotIn("search", ladder)
        self.assertNotEqual(ladder, line)


class MissingBeatPhrasing(unittest.TestCase):
    def test_a_literal_beat_without_material_is_simply_searched(self):
        state = base_state(
            brief={
                "beats": 1,
                "covered": 0,
                "missing": [{"id": "opening", "search": None, "intent": "literal", "target": "SLS rocket"}],
                "conflicts": [],
            }
        )
        self.assertIn("I will search for it", next_action(state)["for_human"])

    def test_a_beat_with_no_literal_target_asks_the_person_instead_of_promising_footage(self):
        """The literal guard forbids filling in with approximate footage; the phrase has to match that."""
        state = base_state(
            brief={
                "beats": 1,
                "covered": 0,
                "missing": [
                    {
                        "id": "no-stage",
                        "search": None,
                        "intent": "illustrative",
                        "target": "an announcement that did not happen",
                    }
                ],
                "conflicts": [],
            }
        )
        phrase = next_action(state)["for_human"]
        self.assertIn("no-stage", phrase)
        self.assertNotIn("I will search for it", phrase)
        self.assertIn("your own footage", phrase)
        self.assertIn("no source", phrase)


if __name__ == "__main__":
    unittest.main()
