"""The next step is chosen from the shots that wait for it, and its command runs as written on that shot."""

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli, run_suggested
from _media import skip_unless_ffmpeg, synth_video
from _paths import suggested_argv
from _posix import POSIX_OS
from _symlink import needs_symlink
from test_brief import VALID, write_brief

from getbrolls import cli, delivery_state, fetch_commands, previewing, shot_source, social, status_report
from getbrolls.candidate_commands import mark_rejected
from getbrolls.cli import build_parser
from getbrolls.delivery import build_delivery
from getbrolls.ledger import Ledger, digest
from getbrolls.models import approve, candidate, set_segment, signature
from getbrolls.rules import load_rules

ASKED = {"state": "changes", "comment": "Start later", "suggestion": "", "by": "reviewer", "at": "2026-01-01"}
EVIDENCE = "Synthetic video made for the test"
WORDS = "I approve this shot for the video."


class ShotsCase(unittest.TestCase):
    """A project whose shots stop at the stage that each test asks for, without media."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gb shots ")  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.ledger = Ledger(self.root)
        self.rules = load_rules(self.root)

    def shot(self, name, *stages, provider="local", url=None, **media):
        """Add a shot; `stages` among preview, approved, permitted, collected, verified, rejected."""
        c = candidate(provider, name, f"Title of {name}", url)
        c["media"].update(media)
        if provider == "youtube":
            c["acquisition"].update(status="available", method="yt-dlp")
        if "preview" in stages:
            set_segment(c, 1.0, 3.0)
            c["preview"]["contact_sheet_path"] = f"previews/{name}.jpg"
        if "approved" in stages:
            approve(c, "reviewer")
        if "permitted" in stages:
            c["rights"].update(status="permitted", evidence=[EVIDENCE], basis="per_item_evidence")
        if "collected" in stages or "verified" in stages:
            clip = self.ledger.root / "clips" / f"{name}-r1.mp4"
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(f"clip of {name}".encode())
            c["output"] = {"path": f"clips/{clip.name}", "sha256": digest(clip), "verified": "verified" in stages}
        if "rejected" in stages:
            mark_rejected(c, "no")
        self.ledger.add(c)
        return c

    def past_the_brief(self):
        """A preview already decided: without a BRIEF.md, the plan of the video is the first step only until then."""
        self.shot("seen", "preview", "rejected")

    def status(self, **rules):
        self.ledger.save("fixture")
        return status_report.status_report(self.ledger, {**self.rules, **rules})

    def do(self, **rules):
        return self.status(**rules)["summary"]["do"]

    def assert_step(self, step, name, do):
        """The step is `step`, and its command is one that the CLI reads and that names the shot `name`."""
        self.assertEqual(step, do["step"], do)
        parsed = build_parser().parse_args(suggested_argv(do["command"]))
        self.assertEqual(name, parsed.candidate if isinstance(parsed.candidate, str) else parsed.candidate[0])
        return parsed


class EachStepNamesAShotThatWaitsForIt(ShotsCase):
    def test_the_permit_of_a_rejected_shot_does_not_count_for_an_approved_one(self):
        self.shot("dropped", "preview", "permitted", "rejected")
        self.shot("kept", "preview", "approved")
        status = self.status()
        self.assert_step("permit", "local:kept", status["summary"]["do"])
        self.assertIn("permit", status["summary"]["next"])
        self.assertEqual((1, 1), (status["counts"]["approved"], status["counts"]["permitted"]), "the totals stay")

    def test_the_permit_of_an_undecided_shot_does_not_count_either(self):
        self.shot("draft", "permitted")
        self.shot("kept", "preview", "approved")
        self.assert_step("permit", "local:kept", self.do())

    def test_each_approved_shot_goes_to_the_step_that_it_misses(self):
        self.shot("done", "preview", "approved", "permitted", "verified")
        self.shot("dropped", "preview", "permitted", "rejected")
        self.shot("next", "preview", "approved", "permitted")
        self.assert_step("fetch", "local:next", self.do())

    def test_an_approval_of_an_earlier_version_of_the_shot_is_asked_for_again(self):
        c = self.shot("changed", "preview", "approved", "permitted")
        c["title"] = "Another title"
        do = self.do()
        self.assert_step("approve", "local:changed", do)
        self.assertTrue(do["blocking_human"])

    def test_an_approved_shot_never_goes_back_to_the_preview(self):
        """A plugin source can be approved by what it shows, without a local preview: a new one would undo that."""
        c = self.shot("seen", "preview", provider="demo", url="https://demo.example/1")
        c["preview"].update(contact_sheet_path=None, embed_url="https://demo.example/embed/1")
        c["acquisition"].update(status="available", method="plugin:demo")
        approve(c, "reviewer")
        c["rights"].update(status="permitted", evidence=[EVIDENCE])
        c["output"] = {"path": "clips/seen.mp4", "sha256": None, "verified": True}
        (self.ledger.root / "clips").mkdir(exist_ok=True)
        (self.ledger.root / "clips/seen.mp4").write_bytes(b"clip")
        self.assertEqual("deliver", self.do()["step"])
        self.assertEqual([], status_report._at_step(self.ledger.data["items"], "preview"))

    def test_only_the_shots_of_the_step_are_offered(self):
        self.shot("dropped", "preview", "rejected")
        chosen = status_report._step_candidates(self.ledger.data["items"])
        self.assertEqual({None}, set(chosen.values()))


class NothingLeftToDecide(ShotsCase):
    def test_every_candidate_rejected_asks_for_another_search_and_never_for_an_approval(self):
        self.shot("one", "preview", "rejected")
        self.shot("two", "preview", "rejected")
        status = self.status()
        do = status["summary"]["do"]
        self.assertEqual("search", do["step"])
        build_parser().parse_args(suggested_argv(do["command"]))
        self.assertNotIn("--candidate", do["command"])
        self.assertIn("2 rejected", do["why"])
        self.assertIn("every one was rejected", do["for_human"])
        self.assertIn("No candidate is left to decide", status["summary"]["next"])
        self.assertNotIn("approve", status["summary"]["next"])

    def test_the_rules_that_block_what_is_left_say_so(self):
        self.shot("one", "preview", "rejected")
        self.shot("two", "preview", provider="youtube", url="https://blocked.example/2")
        do = self.do(blocked_domains=["blocked.example"])
        self.assertEqual("search", do["step"])
        self.assertIn("RULES.md", do["why"])
        self.assertNotIn("every one was rejected", do["for_human"])


class TheRightsRouteOfTheProject(ShotsCase):
    def test_the_declaration_of_the_rules_is_the_one_that_the_command_records(self):
        self.shot("one", "preview", "approved")
        do = self.do(copyright={"mode": "user_declaration", "responsible_person": "reviewer", "declaration": WORDS})
        parsed = self.assert_step("permit", "local:one", do)
        self.assertEqual((True, None), (parsed.declaration, parsed.evidence))
        self.assertFalse(do["blocking_human"])

    def test_without_it_the_person_is_asked_for_the_real_conditions(self):
        self.shot("one", "preview", "approved")
        do = self.do()
        parsed = self.assert_step("permit", "local:one", do)
        self.assertEqual((False, "REAL_EVIDENCE"), (parsed.declaration, parsed.evidence))
        self.assertTrue(do["blocking_human"])


class TheNewFormat(ShotsCase):
    """`review` stops when a new format takes approvals away: the command has the flag that confirms it only then."""

    def format_step(self, *stages):
        self.shot("one", *stages)
        self.shot("two", "preview")
        do = self.do(video_format="reels")
        self.assertEqual(("format", True), (do["step"], do["blocking_human"]))
        return do, build_parser().parse_args(suggested_argv(do["command"]))

    def test_the_command_confirms_the_loss_that_the_question_names(self):
        do, parsed = self.format_step("preview", "approved")
        self.assertTrue(parsed.confirm_format_change)
        self.assertIn("put back the old `video_format`", do["for_human"])

    def test_there_is_nothing_to_confirm_without_an_approval(self):
        do, parsed = self.format_step("preview")
        self.assertFalse(parsed.confirm_format_change)
        self.assertIn("no approval is lost", do["for_human"])


class ShotsThatTheRulesBlock(ShotsCase):
    """`preview`, `approve`, `permit` and `fetch` refuse a shot whose source RULES.md blocks now."""

    BLOCKED = "https://blocked.example/1"

    def do_blocked(self):
        return self.do(blocked_domains=["blocked.example"])

    def test_a_blocked_shot_is_not_the_one_that_the_command_names(self):
        for stages, step in ((("preview",), "approve"), ((), "preview")):
            with self.subTest(step=step):
                self.setUp()
                self.past_the_brief()
                self.shot("blocked", *stages, provider="youtube", url=self.BLOCKED, duration_s=9.0)
                self.shot("free", *stages, duration_s=9.0)
                self.assert_step(step, "local:free", self.do_blocked())

    def test_an_approved_shot_that_is_blocked_becomes_a_question(self):
        for stages in (("preview", "approved"), ("preview", "approved", "permitted")):
            with self.subTest(stages=stages):
                self.setUp()
                self.shot("blocked", *stages, provider="youtube", url=self.BLOCKED)
                do = self.do_blocked()
                self.assertEqual(("approved-stopped", None, True), (do["step"], do["command"], do["blocking_human"]))
                self.assertIn("“Title of blocked”", do["for_human"])
                self.assertIn("RULES.md", do["for_human"])

    def test_the_other_approved_shots_go_on_first(self):
        self.shot("blocked", "preview", "approved", provider="youtube", url=self.BLOCKED)
        self.shot("free", "preview", "approved")
        self.assert_step("permit", "local:free", self.do_blocked())

    def test_a_collected_clip_is_delivered_all_the_same(self):
        self.shot("blocked", "preview", "approved", "permitted", "verified", provider="youtube", url=self.BLOCKED)
        self.assertEqual("deliver", self.do_blocked()["step"])

    def test_a_lost_clip_of_a_blocked_shot_is_not_sent_to_fetch(self):
        c = self.shot("blocked", "preview", "approved", "permitted", "verified", provider="youtube", url=self.BLOCKED)
        (self.ledger.root / c["output"]["path"]).unlink()
        self.assertEqual("approved-stopped", self.do_blocked()["step"])
        self.assertEqual("fetch", self.do()["step"], "without the block, fetch brings it back")

    def test_a_change_asked_for_in_a_blocked_shot_looks_for_another_one(self):
        c = self.shot("blocked", "preview", provider="youtube", url=self.BLOCKED)
        c["review"] = {**ASKED, "signature": signature(c)}
        self.assertIn(" preview ", self.do()["command"])
        do = self.do_blocked()
        self.assertEqual("change-request", do["step"])
        self.assertIn(" search ", do["command"])
        self.assertNotIn("more shot(s) still wait", do["for_human"])

    def test_many_stopped_shots_come_in_one_question(self):
        for index in range(7):
            self.shot(f"n{index}", "preview", "approved", provider="youtube", url=self.BLOCKED)
        do = self.do_blocked()
        self.assertIn("7 shots", do["for_human"])
        self.assertIn("+2 more", do["for_human"])
        self.assertLessEqual(len(do["for_human"].splitlines()), 8)

    def test_unreadable_rules_come_before_every_step(self):
        self.shot("one", "preview")
        self.ledger.save("fixture")
        do = status_report.status_report(self.ledger, None, "RULES.md: the JSON is broken")["summary"]["do"]
        self.assertEqual(("rules-invalid", None, True), (do["step"], do["command"], do["blocking_human"]))
        self.assertIn("the JSON is broken", do["for_human"])


class SourcesThatGiveNoFile(ShotsCase):
    def view_only(self, name, *stages):
        c = self.shot(name, *stages, provider="demo", url=f"https://demo.example/{name}", duration_s=30.0)
        c["preview"]["poster_url"] = "https://demo.example/poster.jpg"
        self.past_the_brief()
        return c

    def test_the_preview_of_a_view_only_shot_is_a_reference(self):
        self.view_only("one")
        parsed = self.assert_step("preview", "demo:one", self.do())
        self.assertEqual((True, 0.0, 5.0), (parsed.reference_only, parsed.start, parsed.end))

    def test_an_approved_view_only_shot_is_never_sent_to_fetch(self):
        self.view_only("one", "preview", "approved", "permitted")
        do = self.do()
        self.assertEqual(("approved-stopped", None, True), (do["step"], do["command"], do["blocking_human"]))
        self.assertIn("only lets people watch", do["for_human"])

    def test_a_still_reference_without_a_range_gets_the_range_and_not_a_decision(self):
        """`approve` refuses a video without a range, and its page shows the still picture all the same."""
        c = self.shot("one", provider="youtube", url="https://www.youtube.com/watch?v=abcdefghijk", duration_s=30.0)
        c["preview"]["poster_path"] = "previews/one.jpg"
        c["state"] = "reference_only"
        parsed = self.assert_step("preview", "youtube:one", self.do())
        self.assertEqual((True, 0.0, 5.0), (parsed.reference_only, parsed.start, parsed.end))

    def test_a_video_of_the_person_gets_the_moving_preview_after_a_still_reference(self):
        c = self.shot("mine", inspected=True, duration_s=9.0)
        c["state"] = "reference_only"
        c["preview"]["poster_path"] = "previews/mine.jpg"
        self.past_the_brief()
        parsed = self.assert_step("preview", "local:mine", self.do())
        self.assertFalse(parsed.reference_only)
        self.assertIsNotNone(parsed.end)

    def test_a_plugin_shot_is_decided_by_what_its_source_shows(self):
        c = self.view_only("one")
        set_segment(c, 0, 5)
        c["state"] = "reference_only"
        c["preview"]["embed_url"] = "https://demo.example/embed/1"
        self.assert_step("approve", "demo:one", self.do())
        c["preview"].update(embed_url=None, poster_url=None)
        self.assertEqual("search", self.do()["step"], "nothing to show: approve would refuse it")


class TheRangeOfTheFirstLook(ShotsCase):
    def test_the_range_fits_the_video_and_the_limit_of_the_preview(self):
        cases = (
            (60.0, "10", 5.0),
            (3.2, "10", 3.2),
            (60.0, "2", 2.0),
            (0.4, "10", 0.4),
            ("9", "10", 5.0),
            (-1, "10", 5.0),
        )
        for duration, limit, end in cases:
            with (
                self.subTest(duration=duration, limit=limit),
                patch.dict("os.environ", {"GB_PREVIEW_MAX_SECONDS": limit}),
            ):
                self.setUp()
                self.past_the_brief()
                self.shot("one", duration_s=duration)
                parsed = self.assert_step("preview", "local:one", self.do())
                self.assertEqual((0.0, end), (parsed.start, parsed.end))

    def test_a_source_that_does_not_say_its_duration_is_asked_only_once(self):
        self.past_the_brief()
        self.shot("one", provider="youtube", url="https://www.youtube.com/watch?v=abcdefghijk")
        do = self.do()
        self.assert_step("inspect", "youtube:one", do)
        silent = {"title": "Live", "duration_s": None, "chapters": [], "subtitle_langs": [], "subtitles": {}}
        with patch.object(social, "probe_remote", return_value=silent) as probe:
            cli.main(suggested_argv(do["command"]))
        probe.assert_called_once()
        self.ledger = Ledger(self.root)
        parsed = self.assert_step("preview", "youtube:one", self.do())
        self.assertEqual((0.0, 5.0), (parsed.start, parsed.end))

    def test_a_range_that_somebody_chose_is_kept(self):
        self.past_the_brief()
        c = self.shot("one", duration_s=60.0)
        set_segment(c, 12.5, 15.25)
        parsed = self.assert_step("preview", "local:one", self.do())
        self.assertEqual((12.5, 15.25), (parsed.start, parsed.end))


class ABeatWithNoShot(ShotsCase):
    """The delivery is ready only for the beats that have a shot: the others are named before the end."""

    def setUp(self):
        super().setUp()
        write_brief(self.root, VALID)

    def beat(self, name, beat, *stages, **media):
        c = self.shot(name, *stages, duration_s=9.0, inspected=True, **media)
        c["shot"] = beat
        return c

    def finished(self, name, beat):
        c = self.beat(name, beat, "preview", "approved", "permitted", "verified")
        folder = f"01-{beat}-real-footage-of-the-total-eclipse"
        file = self.root / "entrega" / folder / f"{folder}.mp4"
        file.parent.mkdir(parents=True)
        file.write_bytes((self.root / "brolls" / c["output"]["path"]).read_bytes())
        path = file.relative_to(self.root).as_posix()
        c["delivery"] = {"path": path, "method": "copy", "sha256": c["output"]["sha256"]}

    def test_its_candidate_is_shown_before_all_is_done(self):
        self.beat("draft", "opening")
        self.finished("one", "opening")
        self.beat("two", "crowd-reaction")
        self.assert_step("preview", "local:two", self.do())
        self.beat("three", "crowd-reaction", "preview", "rejected")
        self.assert_step("preview", "local:two", self.do())

    def test_a_draft_of_a_beat_that_has_its_shot_does_not_hold_the_end(self):
        self.beat("draft", "opening")
        self.finished("one", "opening")
        self.beat("two", "crowd-reaction", "preview", "rejected")
        self.assertNotEqual("preview", self.do()["step"])

    def test_a_beat_whose_candidates_the_rules_block_is_named_at_the_end(self):
        self.finished("one", "opening")
        c = self.beat("two", "crowd-reaction")
        c["source_url"] = "https://blocked.example/a"
        do = self.do(blocked_domains=["blocked.example"])
        self.assertEqual("done", do["step"], do)
        self.assertIn("No shot was approved for `crowd-reaction` of BRIEF.md.", do["for_human"])


class AnOriginalThatChanged(ShotsCase):
    """The file of an approved shot was replaced on disk, and its new version was recorded as another shot."""

    def version(self, name, *stages):
        c = self.shot(name, *stages)
        original = self.root / "orig.mp4"
        original.write_text(name, encoding="utf-8")
        c.update(local_path=str(original), local_sha256=digest(original))
        if "approved" in stages:
            approve(c, "reviewer")
        return c

    def test_the_new_version_goes_on_and_the_old_one_becomes_a_question(self):
        old = self.version("old", "preview", "approved", "permitted")
        self.assert_step("fetch", "local:old", self.do())
        self.version("new", "preview", "approved", "permitted")
        self.assert_step("fetch", "local:new", self.do())
        self.shot("done", "preview", "approved", "permitted", "verified")
        new = self.ledger.get("local:new")
        new["output"] = dict(self.ledger.get("local:done")["output"])
        self.ledger.data["items"].remove(self.ledger.get("local:done"))
        with patch.object(delivery_state, "undelivered", return_value=[]):
            do = self.do()
            self.assertEqual(("approved-stopped", True), (do["step"], do["blocking_human"]))
            self.assertIn("changed on your computer after you approved it", do["for_human"])
            self.assertIn("Shall I take it out and keep the new version?", do["for_human"])
            mark_rejected(old)
            self.assertEqual("done", self.do()["step"])

    def test_a_clip_already_collected_from_the_old_version_still_counts(self):
        self.version("old", "preview", "approved", "permitted", "verified")
        self.version("new")
        self.assertEqual("deliver", self.do()["step"])
        clip = self.ledger.root / "clips/old-r1.mp4"
        clip.unlink()
        self.assert_step("preview", "local:new", self.do())
        mark_rejected(self.ledger.get("local:new"), "no")
        self.assertEqual("approved-stopped", self.do()["step"])

    def test_only_the_version_that_the_file_has_now_is_offered(self):
        """A draft of a version that is gone: its preview would be refused every time, so the person is asked."""
        first = self.version("first", "preview", "approved", "permitted")
        self.version("second")
        self.assert_step("preview", "local:second", self.do())
        self.version("third", "preview", "approved", "permitted", "verified")
        with patch.object(delivery_state, "undelivered", return_value=[]):
            self.assertEqual(("approved-stopped", None), (self.do()["step"], self.do()["command"]))
            (self.root / "orig.mp4").write_text("second", encoding="utf-8")
            self.assert_step("preview", "local:second", self.do())
            (self.root / "orig.mp4").write_text("third", encoding="utf-8")
            mark_rejected(first, "no")
            self.assertEqual("done", self.do()["step"])

    def test_an_older_draft_does_not_hold_the_new_version_of_its_file(self):
        self.past_the_brief()
        self.version("first")
        self.assert_step("preview", "local:first", self.do())
        self.version("second")
        self.assert_step("preview", "local:second", self.do())
        (self.root / "orig.mp4").write_text("first", encoding="utf-8")
        self.assert_step("preview", "local:first", self.do())


class TheFileThatThePreviewNeeds(ShotsCase):
    """`preview` is the step only while it can work: it refuses a file that is gone or has another content."""

    def setUp(self):
        super().setUp()
        self.past_the_brief()

    def draft(self, name, file="mine.mp4", shot=None):
        c, path = self.shot(name, kind="video", duration_s=9.0), self.root / file
        path.write_text(name, encoding="utf-8")
        c.update(local_path=str(path), local_sha256=digest(path), shot=shot)
        return c, path

    def assert_asked(self, *texts):
        do = self.do()
        self.assertEqual(("draft-stopped", None, True), (do["step"], do["command"], do["blocking_human"]), do)
        for text in texts:
            self.assertIn(text, do["for_human"])
        self.assertNotIn("you approved", do["for_human"])
        return do

    def test_a_draft_whose_file_is_gone_is_a_question(self):
        _c, file = self.draft("mine")
        file.unlink()
        self.assert_asked("I cannot show you a shot yet", "`mine.mp4` is no longer where it was", "Where is the file")
        file.write_text("mine", encoding="utf-8")
        self.assert_step("preview", "local:mine", self.do())

    def test_a_file_with_a_content_that_nobody_recorded_is_a_question(self):
        """Two drafts of one file: neither of them can be shown, and the command would be refused every time."""
        _c, file = self.draft("first")
        self.draft("second")
        file.write_text("third", encoding="utf-8")
        for size in (shot_source.READ_AT_MOST, 1):
            with patch.object(shot_source, "READ_AT_MOST", size):
                self.assert_asked("2 shots", "changed on your computer after I recorded it", "record the new version")
        self.draft("third")
        self.assert_step("preview", "local:third", self.do())

    def test_an_older_draft_that_nobody_saw_is_not_taken_as_rejected(self):
        """The new version is out: the first one still waits for an answer, and the project has a candidate."""
        first, _file = self.draft("first")
        second, _file = self.draft("second")
        second["source_url"] = "https://blocked.example/a"
        do = self.do(blocked_domains=["blocked.example"])
        self.assertEqual("draft-stopped", do["step"], do)
        mark_rejected(second, "no")
        self.assert_asked("another version now, which is already another shot here", "put that file back")
        mark_rejected(first, "no")
        self.assertEqual("search", self.do()["step"])

    def test_the_version_of_another_beat_does_not_stand_for_the_draft(self):
        """One file was recorded for two beats, and it has the version of the second one, which is finished."""
        write_brief(self.root, VALID)
        self.draft("first", shot="opening")
        done, _file = self.draft("second", shot="crowd-reaction")
        finished = self.shot("done", "preview", "approved", "permitted", "verified", kind="video", duration_s=9.0)
        finished.update({key: done[key] for key in ("local_path", "local_sha256", "shot")})
        approve(finished, "reviewer")
        self.ledger.data["items"].remove(done)
        with patch.object(delivery_state, "undelivered", return_value=[]):
            self.assert_asked("“Title of first” (beat opening)", "another version now", "tell me to take it out")

    def test_the_other_drafts_go_on_first(self):
        _c, file = self.draft("gone", "gone.mp4")
        self.draft("mine")
        file.unlink()
        self.assert_step("preview", "local:mine", self.do())

    def test_a_decision_goes_before_the_question(self):
        _c, file = self.draft("gone")
        file.unlink()
        self.shot("ready", "preview")
        self.assert_step("approve", "local:ready", self.do())

    def test_a_download_that_changed_is_a_question_and_one_that_is_gone_is_not(self):
        c = self.shot("far", provider="youtube", url="https://y.example/1", kind="video", duration_s=9.0)
        c["media"]["inspected"] = True
        copy = self.root / "far.mp4"
        copy.write_text("far", encoding="utf-8")
        c.update(local_path=str(copy), local_sha256=digest(copy))
        self.assert_step("preview", "youtube:far", self.do())
        copy.write_text("edited", encoding="utf-8")
        self.assert_asked("the file that I had downloaded for it, `far.mp4`, was changed", "download it again")
        copy.unlink()
        self.assert_step("preview", "youtube:far", self.do())

    def test_only_the_draft_of_a_beat_with_no_shot_is_asked_about_at_the_end(self):
        write_brief(self.root, VALID)
        self.shot("done", "preview", "approved", "permitted", "verified")["shot"] = "opening"
        for name, beat in (("extra", "opening"), ("two", "crowd-reaction")):
            _c, file = self.draft(name, f"{name}.mp4", beat)
            file.unlink()
        with patch.object(delivery_state, "undelivered", return_value=[]):
            said = self.assert_asked("`two.mp4` is no longer where it was")["for_human"]
            self.assertNotIn("extra.mp4", said)
            mark_rejected(self.ledger.get("local:two"), "no")
            self.assertEqual("brief-search", self.do()["step"])

    def test_the_draft_that_would_be_named_is_read_whatever_its_size(self):
        """Also the one of a beat with no shot, when the drafts of another beat come before it."""
        write_brief(self.root, VALID)
        self.shot("done", "preview", "approved", "permitted", "verified")["shot"] = "opening"
        self.draft("extra", "extra.mp4", "opening")
        _c, file = self.draft("two", "two.mp4", "crowd-reaction")
        file.write_text("edited", encoding="utf-8")
        with (
            patch.object(delivery_state, "undelivered", return_value=[]),
            patch.object(shot_source, "READ_AT_MOST", 1),
        ):
            self.assert_asked("`two.mp4` changed on your computer")


class TheFileThatFetchNeeds(ShotsCase):
    """`fetch` is the step only while it can work: a file that is gone or edited becomes a question to the person."""

    def original(self, name="mine", stages=("preview", "approved", "permitted"), kind="video"):
        c = self.shot(name, *stages, kind=kind)
        file = self.root / f"{name}.jpg"
        file.write_text(name, encoding="utf-8")
        c.update(local_path=str(file), local_sha256=digest(file))
        approve(c, "reviewer")
        return c, file

    def assert_stopped(self, *texts):
        do = self.do()
        self.assertEqual(("approved-stopped", None, True), (do["step"], do["command"], do["blocking_human"]), do)
        for text in texts:
            self.assertIn(text, do["for_human"])
        return do

    def test_a_file_that_was_moved_is_asked_for_until_it_is_back(self):
        for kind in ("video", "image"):
            with self.subTest(kind=kind):
                self.setUp()
                _c, file = self.original(kind=kind)
                self.assert_step("fetch", "local:mine", self.do())
                away = file.rename(self.root / "elsewhere.jpg")
                do = self.assert_stopped("`mine.jpg` is no longer where it was", "Where is the file now?")
                self.assertIn("`resolve --file` with the new path", do["why"])
                self.assertIn("add --title with the old name", do["why"])
                away.rename(file)
                self.assert_step("fetch", "local:mine", self.do())

    def test_a_file_that_was_edited_is_not_collected_as_the_approved_one(self):
        _c, file = self.original()
        file.write_text("edited", encoding="utf-8")
        self.assert_stopped("`mine.jpg` changed on your computer", "Shall I record the new version")

    def later(self, *items):
        """The shots were recorded after anything touched their files, on a system whose times show it."""
        patcher = patch.object(shot_source, "_TIMES_SHOW_A_MOVE", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        for c in items:
            c["collected_at"] = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    def test_a_large_file_that_was_edited_is_found_when_it_is_the_next_one(self):
        c, file = self.original()
        file.write_text("edited", encoding="utf-8")
        with patch.object(shot_source, "READ_AT_MOST", 1):
            self.assert_stopped("`mine.jpg` changed on your computer")
            self.later(c)  # nothing touched it since: it is not read
            with patch.object(shot_source, "_digest", side_effect=AssertionError("read again")):
                self.assert_step("fetch", "local:mine", self.do())
            with patch.object(shot_source, "_TIMES_SHOW_A_MOVE", False):
                self.assert_stopped("`mine.jpg` changed on your computer")

    def test_a_large_file_that_was_edited_is_found_at_each_step_that_would_name_its_shot(self):
        """Also after a shot that RULES.md blocks, which no command names."""
        for stages in ((), ("permitted",), ("permitted", "collected"), ("permitted", "verified")):
            for blocked in (False, True):
                with self.subTest(stages=stages, blocked=blocked):
                    self.setUp()
                    names = ("blocked", "mine") if blocked else ("mine",)
                    for name in names:
                        c, file = self.original(name, ("preview", "approved", *stages))
                        if c["output"].get("path"):
                            (self.ledger.root / c["output"]["path"]).unlink()
                        if name == "blocked":
                            c["source_url"] = "https://blocked.example/a"
                            approve(c, "reviewer")
                    file.write_text("edited", encoding="utf-8")
                    with patch.object(shot_source, "READ_AT_MOST", 1):
                        do = self.do(blocked_domains=["blocked.example"])
                    self.assertEqual(("approved-stopped", None), (do["step"], do["command"]), do)
                    self.assertIn("`mine.jpg` changed on your computer", do["for_human"])

    def test_the_files_that_wait_their_turn_cost_a_limited_read(self):
        shots = [self.original(f"n{number}") for number in range(6)]
        with (
            patch.object(shot_source, "READ_AT_MOST", 6),
            patch.object(shot_source, "_digest", wraps=shot_source._digest) as read,
        ):
            self.assert_step("fetch", "local:n0", self.do())
            self.assertEqual(3, read.call_count)
            for _c, file in shots:
                file.write_text("edited", encoding="utf-8")
            read.reset_mock()
            self.assert_stopped("changed on your computer")
            self.assertEqual(6, read.call_count)
            shots[4][1].write_text("n4", encoding="utf-8")
            self.assert_step("fetch", "local:n4", self.do())
        self.later(*(c for c, _file in shots))
        with patch.object(shot_source, "_digest", wraps=shot_source._digest) as read:
            self.assert_step("fetch", "local:n4", self.do())
            self.assertEqual(5, read.call_count)

    def test_a_file_that_is_only_in_the_cloud_is_not_downloaded_by_status(self):
        info = SimpleNamespace(st_flags=0x40000000, st_size=1, st_mtime=0, st_ctime=0)
        for certain in (False, True):
            self.assertEqual((None, True), shot_source._Files()._read("absent.mp4", info, None, certain))

    def test_the_new_version_is_shown_before_the_question(self):
        _c, file = self.original()
        file.write_text("edited", encoding="utf-8")
        newer = self.shot("newer", kind="video")
        newer.update(local_path=str(file), local_sha256=digest(file))
        do = self.do()
        self.assert_step("preview", "local:newer", do)
        self.assertIn("then you choose which of the two stays", do["for_human"])
        set_segment(newer, 1.0, 3.0)
        newer["preview"]["contact_sheet_path"] = "previews/newer.jpg"
        self.assert_step("approve", "local:newer", self.do())

    SERVERS = (
        r"\\server\folder\mine.jpg", "//server/folder/mine.jpg", r"\/server\folder\mine.jpg",
        r"\\?\UNC\server\folder\mine.jpg", r"\\.\UNC\server\folder\mine.jpg",
        r"\??\UNC\server\folder\mine.jpg", "/??/UNC/server/folder/mine.jpg",
    )  # fmt: skip

    def test_on_windows_only_a_path_with_a_drive_letter_is_read(self):
        def on_disk(path):
            return shot_source._on_this_computer(path, windows=True)

        for path in ("C:\\video\\mine.jpg", "d:/video/mine.jpg"):
            self.assertTrue(on_disk(path), path)
        for path in (*self.SERVERS, "mine.jpg", r"\video\mine.jpg", "C:mine.jpg", r"C:\\server\mine.jpg", "GLOBALROOT"):
            self.assertFalse(on_disk(path), path)

    def test_a_path_that_is_no_common_file_never_holds_status(self):
        """The manifest may come from somebody else: a FIFO or a folder is no file, and no server is called."""
        c, file = self.original()
        file.unlink()
        for make in (*([POSIX_OS.mkfifo] if hasattr(os, "mkfifo") else []), Path.mkdir):
            make(file)
            self.assert_stopped("`mine.jpg` is no longer where it was")
            with self.assertRaisesRegex(FileNotFoundError, "no longer there"):
                previewing.original_digest(c)
            file.rename(self.root / f"away-{make.__name__}")
        with patch.object(shot_source, "Path", side_effect=AssertionError("status called another computer")):
            for value in self.SERVERS:
                c["local_path"] = value
                self.assertEqual({}, shot_source.read_sources(self.ledger, lambda _c: "fetch").lost, value)
        for value in (7, ["mine.jpg"], ""):
            c["local_path"] = value
            self.assertEqual({}, shot_source.read_sources(self.ledger, lambda _c: "fetch").lost)

    def test_the_earlier_version_put_back_is_the_one_to_collect(self):
        """The bytes on disk decide, not the last record: the person kept the version that they had approved first."""
        _c, file = self.original()
        first = file.read_text(encoding="utf-8")
        newer, _file = self.original("newer")
        newer["local_path"] = str(file)
        approve(newer, "reviewer")
        self.assertEqual(first, file.read_text(encoding="utf-8"))
        self.assert_step("fetch", "local:mine", self.do())

    def test_a_photo_that_is_not_the_approved_one_is_not_sent_to_fetch_without_its_original(self):
        c, file = self.original(stages=("preview", "approved", "permitted", "verified"), kind="image")
        self.assert_step("fetch", "local:mine", self.do())
        file.unlink()
        self.assert_stopped("`mine.jpg` is no longer where it was")
        self.assertTrue(c["output"]["path"])

    def test_a_missing_clip_still_comes_back_from_the_delivery(self):
        c, file = self.original(stages=("preview", "approved", "permitted", "verified"))
        clip = self.ledger.root / c["output"]["path"]
        delivered = self.root / "entrega/01-one/01-one.mp4"
        delivered.parent.mkdir(parents=True)
        clip.rename(delivered)
        c["delivery"] = {"path": "entrega/01-one/01-one.mp4", "method": "copy", "sha256": c["output"]["sha256"]}
        file.unlink()
        self.assert_step("fetch", "local:mine", self.do())
        delivered.unlink()
        self.assert_stopped("`mine.jpg` is no longer where it was")

    def test_a_clip_that_verify_refused_is_not_checked_again_without_its_original(self):
        c, file = self.original(stages=("preview", "approved", "permitted", "collected"))
        (self.ledger.root / c["output"]["path"]).write_bytes(b"edited")
        file.unlink()
        self.assert_stopped("`mine.jpg` is no longer where it was")

    def test_the_other_shots_go_on_first(self):
        _c, file = self.original()
        file.unlink()
        self.shot("other", "preview", "approved", "permitted")
        self.assert_step("fetch", "local:other", self.do())

    def test_a_downloaded_file_that_is_gone_is_downloaded_again(self):
        """A moved project has no working copy at the recorded path: `preview` brings it, and the approval holds."""
        for kind, span in (("video", (1.0, 3.0)), ("image", (None, None))):
            with self.subTest(kind=kind):
                self.setUp()
                c = self.shot("far", "preview", "approved", provider="youtube", url="https://y.example/1", kind=kind)
                c.update(local_path=str(self.root / "gone.mp4"), local_sha256="0" * 64)
                approve(c, "reviewer")
                c["rights"].update(status="permitted", evidence=[EVIDENCE])
                status = self.status()
                do = status["summary"]["do"]
                parsed = self.assert_step("preview", "youtube:far", do)
                self.assertEqual(span, (parsed.start, parsed.end))
                self.assertFalse(do["blocking_human"])
                self.assertEqual(do["why"], status["summary"]["next"])
                self.assertIn("I will download it again", do["for_human"])
                self.assertNotIn("GB_PREVIEW_MAX_SECONDS", do["why"])
                with patch.dict(os.environ, {"GB_PREVIEW_MAX_SECONDS": "1"}):
                    why = self.do()["why"]
                self.assertEqual(kind == "video", "run it with GB_PREVIEW_MAX_SECONDS=2" in why)


class WhatIsInTheDelivery(ShotsCase):
    """`done` speaks of the clip that the project has now, not of any file that a record names."""

    def delivered(self, content=None, **record):
        """An approved and checked shot whose delivery record is as an earlier version wrote it: path and method."""
        c = self.shot("one", "preview", "approved", "permitted", "verified")
        c["delivery"] = {"path": "entrega/00-sem-beat/00-sem-beat.mp4", "method": "copy", **record}
        file = self.root / c["delivery"]["path"]
        file.parent.mkdir(parents=True)
        file.write_bytes((self.ledger.root / c["output"]["path"]).read_bytes() if content is None else content)
        return c, file

    def test_the_current_clip_is_done(self):
        self.delivered()
        self.assertEqual("done", self.do()["step"])

    def test_the_clip_of_an_earlier_range_is_not_done(self):
        (self.ledger.root / "clips").mkdir(exist_ok=True)
        (self.ledger.root / "clips/one-r0.mp4").write_bytes(b"older range")
        self.delivered(content=b"older range")
        status = self.status()
        self.assertEqual("deliver", status["summary"]["do"]["step"])
        self.assertNotIn("All done", status["summary"]["next"])

    def test_the_edit_of_the_person_is_their_delivery(self):
        self.delivered(content=b"cut again by hand")
        self.assertEqual("done", self.do()["step"])

    def test_a_file_that_left_the_folder_is_not_done(self):
        _, file = self.delivered()
        file.unlink()
        self.assertEqual("deliver", self.do()["step"])

    def test_a_record_that_names_its_clip_is_believed(self):
        c, _ = self.delivered(content=b"cut again by hand")
        c["delivery"]["sha256"] = c["output"]["sha256"]
        self.assertEqual("done", self.do()["step"])
        c["delivery"]["sha256"] = "0" * 64
        self.assertEqual("deliver", self.do()["step"])

    def test_a_record_that_points_outside_the_folder_is_not_read(self):
        for path in ("../one.mp4", "entrega/../../one.mp4", "/etc/hosts", "brolls/clips/one-r1.mp4", "entrega\\one", 7):
            with self.subTest(path=path):
                self.setUp()
                c, _ = self.delivered()
                c["delivery"]["path"] = path
                self.assertEqual([c], delivery_state.undelivered(self.ledger))

    def test_a_clip_of_a_rejected_shot_still_in_the_folder_is_not_done(self):
        for others in (True, False):
            with self.subTest(others=others):
                self.setUp()
                c, file = self.delivered()
                if others:
                    kept = self.shot("kept", "preview", "approved", "permitted", "verified")
                    kept["shot"], place = "kept", "entrega/01-kept-title-of-kept"
                    kept["delivery"] = {"path": f"{place}/01-kept-title-of-kept.mp4", "method": "copy"}
                    (self.root / place).mkdir()
                    clip = self.ledger.root / kept["output"]["path"]
                    (self.root / kept["delivery"]["path"]).write_bytes(clip.read_bytes())
                    self.assertEqual("done", self.do()["step"])
                mark_rejected(c, "no")
                do = self.do()
                self.assertEqual("deliver", do["step"])
                self.assertIn("still has a clip that you did not keep", do["for_human"])
                build_delivery(self.root, ledger=self.ledger)
                self.assertFalse(file.exists())
                self.assertEqual("done" if others else "search", self.do()["step"])

    def test_a_clip_of_a_beat_that_left_the_script_is_not_done_either(self):
        c, _ = self.delivered()
        c["shot"] = "gone"
        for left, outdated in (("gone", 1), ("other", 0)):
            self.assertEqual(outdated, delivery_state.read(self.ledger, frozenset({left}), None)["outdated"])

    def test_the_edit_of_the_person_in_a_rejected_shot_is_named_until_it_leaves(self):
        c, file = self.delivered(content=b"cut again by hand")
        mark_rejected(c, "no")
        for _ in range(2):
            do = self.do()
            self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]))
            self.assertIn(file.name, do["for_human"])
            with self.assertRaises(ValueError):
                build_delivery(self.root, ledger=self.ledger)
        file.unlink()
        build_delivery(self.root, ledger=self.ledger)
        self.assertEqual("search", self.do()["step"])

    def test_the_readme_written_by_the_same_run_does_not_count_the_clip_that_left(self):
        c, _ = self.delivered()
        set_segment(c, 0.0, 2.0)
        build_delivery(self.root, ledger=self.ledger, for_human=lambda: status_report._delivery_next(self.ledger, None))
        text = (self.root / "entrega/README.md").read_text(encoding="utf-8")
        self.assertIn("no clip delivered yet", text)
        self.assertNotIn("The delivery is ready", text)

    @needs_symlink
    def test_a_link_in_the_place_of_the_clip_goes_back_to_fetch(self):
        for verified in ("verified", "collected"):
            with self.subTest(verified):
                self.setUp()
                c = self.shot("one", "preview", "approved", "permitted", verified)
                clip = self.ledger.root / c["output"]["path"]
                clip.rename(self.root / "elsewhere.mp4")
                clip.symlink_to(self.root / "elsewhere.mp4")
                self.assert_step("fetch", "local:one", self.do())
                self.assertEqual([clip], fetch_commands._changed_clips(self.ledger, c))
                failure = fetch_commands._verify_one_clip(self.ledger, c)[1]
                self.assertIn("is a link now", str(failure))

    def test_the_readme_counts_only_what_is_there_now(self):
        self.shot("waiting", "preview")
        self.delivered()
        self.assertIn("(1 clip)", status_report._delivery_next(self.ledger, self.rules) or "")
        other = self.shot("other", "preview", "approved", "permitted", "verified")
        other["delivery"] = {"path": "entrega/02-other/02-other.mp4", "method": "copy"}
        self.assertIn("(1 clip)", status_report._delivery_next(self.ledger, self.rules) or "")


@skip_unless_ffmpeg
class FollowingTheStepsToTheLetter(unittest.TestCase):
    """The commands of `status`, run as they come, take a short clip from the file to the delivery, and once more."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gb steps ")  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def cli(self, *args):
        return run_cli(*args, project=self.root)

    def do(self):
        return self.cli("status")["summary"]["do"]

    def follow(self, *steps):
        """Run each command as written; only the words of the person are filled in, and only in `approve`."""
        for step in steps:
            do = self.do()
            self.assertEqual(step, do["step"], do)
            command = do["command"]
            if step == "approve":
                command = command.replace("THEIR EXACT WORDS", WORDS).replace("NAME", "reviewer")
            run_suggested(command, self.root.parent)

    def test_a_short_clip_and_the_declaration_of_the_rules(self):
        declaration = "I authorize the use of this footage in this video."
        rules = ("init-rules", "--mode", "user_declaration", "--responsible", "reviewer teste")
        rules += ("--declaration", declaration)
        self.cli(*rules)
        for name, pattern in (("a.mp4", "testsrc"), ("b.mp4", "testsrc2")):
            synth_video(self.root / name, duration=2, pattern=pattern)
        dropped = self.cli("resolve", "--file", self.root / "b.mp4", "--shot", "opening")["id"]
        self.cli("preview", "--candidate", dropped, "--start", 0, "--end", 1)
        self.cli("permit", "--candidate", dropped, "--evidence", EVIDENCE)
        self.cli("reject", "--candidate", dropped)
        self.assertEqual("search", self.do()["step"])
        kept = self.cli("resolve", "--file", self.root / "a.mp4", "--shot", "opening")["id"]
        self.follow("preview", "approve", "permit", "fetch", "deliver")
        self.assertEqual("done", self.do()["step"])
        rights = next(c for c in Ledger(self.root).data["items"] if c["id"] == kept)["rights"]
        self.assertEqual(("user_declaration", "reviewer teste"), (rights["basis"], rights["responsible_person"]))
        self.assertIn(declaration, json.dumps(rights["evidence"]))
        # A new format, with an approval to lose: the command works, and the shot goes back to the person.
        self.cli(*rules, "--format", "reels", "--force")
        self.follow("format", "approve")
        self.assertNotIn(self.do()["step"], ("format", "approve"), "the clip and its conditions still count")
        # Another range: the delivery still has the first one until `deliver` runs again.
        self.cli("preview", "--candidate", kept, "--start", 1, "--end", 2)
        self.follow("approve", "fetch", "deliver")
        self.assertEqual("done", self.do()["step"])


if __name__ == "__main__":
    unittest.main()
