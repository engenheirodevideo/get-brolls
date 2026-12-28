"""Regressions in the candidate flow: metadata in `resolve`, the reason of `reject`, the text of an error.

Each case covers a defect that was seen: the TikTok candidate that came in with no channel
and no duration, the `reject` that announced a review that did not exist, the size error
that sent the person to read the editorial rules.
"""

import json
import tempfile
import types
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT, SKILLS
from test_brief import VALID, write_brief

from getbrolls import providers, social
from getbrolls.brief import beat_commands, load_brief, validate_brief, wants_a_still
from getbrolls.cli import build_parser
from getbrolls.commands import (
    FLOW_SUMMARIES,
    _flow_state,
    brief_report,
    execute,
    inspect_warnings,
    mark_rejected,
    reject_all,
    status_report,
)
from getbrolls.guidance import next_action
from getbrolls.http import ProviderError, download
from getbrolls.inspecting import source_language
from getbrolls.ledger import Ledger
from getbrolls.models import candidate, set_segment
from getbrolls.runtime import audited

YOUTUBE = "https://www.youtube.com/watch?v=abcdefghijk"
TIKTOK = "https://www.tiktok.com/@fixture/video/7312345678901234567"

# What yt-dlp's `--dump-single-json` returns for a public TikTok post.
TIKTOK_JSON = {
    "id": "7312345678901234567",
    "title": "How I cut b-roll in 3 minutes",
    "uploader": "Fixture Creator",
    "uploader_id": "@fixture",
    "uploader_url": "https://www.tiktok.com/@fixture",
    "duration": 47.0,
}


def resolve_args(project, url, **extra):
    base = {
        "command": "resolve",
        "project": str(project),
        "env_file": None,
        "confirm_format_change": False,
        "url": url,
        "file": None,
        "context_image": None,
        "full_preview_file": None,
        "asset_type": None,
        "title": None,
        "captured_at": None,
        "source_url": None,
        "creator": None,
        "shot": None,
        "intent": "literal",
    }
    base.update(extra)
    return types.SimpleNamespace(**base)


class ResolveFillsRemoteMetadata(unittest.TestCase):
    """C2 asks for title, channel and duration; the candidate has to bring them from resolve."""

    # TIKTOK_JSON is never mutated; it is only the shared default fixture.
    def stub(self, payload=TIKTOK_JSON):  # pylint: disable=dangerous-default-value
        return patch.object(social, "run", return_value=(json.dumps(payload), []))

    def test_a_tiktok_url_comes_back_with_title_creator_and_duration(self):
        with tempfile.TemporaryDirectory() as tmp, self.stub():
            item = audited(resolve_args(tmp, TIKTOK), execute)
        self.assertEqual("How I cut b-roll in 3 minutes", item["title"])
        self.assertEqual("Fixture Creator", item["creator"]["name"])
        self.assertEqual("@fixture", item["creator"]["handle"])
        self.assertEqual(47.0, item["media"]["duration_s"])
        # The old generic title must not survive once the metadata is filled in.
        self.assertNotIn("TikTok · ", item["title"])

    def test_a_youtube_url_is_filled_the_same_way(self):
        payload = {
            "id": "abcdefghijk",
            "title": "Full keynote",
            "channel": "NVIDIA",
            "channel_id": "UC123",
            "duration": 5400,
        }
        with tempfile.TemporaryDirectory() as tmp, self.stub(payload):
            item = audited(resolve_args(tmp, YOUTUBE), execute)
        self.assertEqual("Full keynote", item["title"])
        self.assertEqual("NVIDIA", item["creator"]["name"])
        self.assertEqual(5400.0, item["media"]["duration_s"])

    def test_a_page_that_refuses_metadata_still_registers_the_url(self):
        """Metadata is a bonus; losing the candidate because of it would be worse than the gap."""

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(social, "run", side_effect=ProviderError("private video")),
        ):
            item = audited(resolve_args(tmp, TIKTOK), execute)
        self.assertTrue(item["id"].startswith("tiktok:"))
        self.assertIsNone(item["media"]["duration_s"])

    def test_only_one_probe_is_made_and_it_never_downloads(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(social, "run", return_value=(json.dumps(TIKTOK_JSON), [])) as spy,
        ):
            audited(resolve_args(tmp, TIKTOK), execute)
        self.assertEqual(1, spy.call_count)
        argv = spy.call_args[0][0]
        self.assertIn("--skip-download", argv)
        self.assertIn("--dump-single-json", argv)

    def test_intent_is_stored_like_search_does(self):
        with tempfile.TemporaryDirectory() as tmp, self.stub():
            literal = audited(resolve_args(tmp, TIKTOK), execute)
        self.assertEqual("literal", literal["match"]["kind"])
        with tempfile.TemporaryDirectory() as tmp, self.stub():
            other = audited(resolve_args(tmp, TIKTOK, intent="illustrative"), execute)
        self.assertEqual("illustrative", other["match"]["kind"])


class RejectReason(unittest.TestCase):
    """The reason for the reject is stored; a review that does not exist is not announced."""

    def candidate(self, **extra):
        item = {"approval": {"status": "pending"}, "state": "awaiting_approval", "id": "local:a"}
        item.update(extra)
        return item

    def test_the_reason_is_stored_on_the_candidate(self):
        item = mark_rejected(self.candidate(), "the framing does not show the dashboard")
        self.assertEqual("the framing does not show the dashboard", item["rejection"]["reason"])
        self.assertEqual("rejected", item["approval"]["status"])
        self.assertTrue(item["rejection"]["at"])

    def test_without_a_reason_nothing_is_invented(self):
        item = mark_rejected(self.candidate())
        self.assertIsNone(item["rejection"]["reason"])
        for blank in ("", "   "):
            self.assertIsNone(mark_rejected(self.candidate(), blank)["rejection"]["reason"])

    def test_an_item_that_never_had_a_review_does_not_lose_one(self):

        item = mark_rejected(self.candidate())
        self.assertFalse(item["rejection"]["invalidated_review"])
        line = FLOW_SUMMARIES["reject"]({**item, "state": "rejected"})
        self.assertNotIn("review invalidated", line)

    def test_an_item_that_had_a_review_still_says_it_was_invalidated(self):

        item = mark_rejected(self.candidate(review={"decision": "approved"}), "the framing changed")
        self.assertTrue(item["rejection"]["invalidated_review"])
        self.assertNotIn("review", item)
        line = FLOW_SUMMARIES["reject"]({**item, "state": "rejected"})
        self.assertIn("review invalidated", line)
        self.assertIn("the framing changed", line)

    def test_the_cli_accepts_the_flag_and_status_shows_the_text(self):

        parsed = build_parser().parse_args(
            ["reject", "--project", "/tmp/p", "--candidate", "local:a", "--reason", "off topic"]
        )
        self.assertEqual("off topic", parsed.reason)
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            item = candidate("local", "a", "Discarded")
            set_segment(item, 0, 1)
            mark_rejected(item, "off topic")
            ledger.save_many("reject", [ledger.add(item)])
            report = status_report(ledger)
        self.assertEqual(["off topic"], [i["rejection_reason"] for i in report["items"]])

    def test_many_candidates_share_the_same_reason(self):

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            for name in ("a", "b"):
                item = candidate("local", name, name)
                set_segment(item, 0, 1)
                ledger.add(item)
            ledger.save_many("fixture", ledger.data["items"])
            result = reject_all(ledger, ["local:a", "local:b"], "not the right product")
        self.assertEqual("not the right product", result["reason"])
        self.assertEqual(
            ["not the right product", "not the right product"],
            [c["rejection"]["reason"] for c in ledger.data["items"]],
        )


class DownloadLimitCopy(unittest.TestCase):
    """The download limit is transport, not an editorial rule: the message has to say so."""

    def message(self):

        class FakeResponse:
            headers: ClassVar = {"Content-Length": str(700 * 1024 * 1024)}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _n):
                return b""

        class FakeOpener:
            def open(self, *_args, **_kw):
                return FakeResponse()

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("getbrolls.http._opener", return_value=FakeOpener()),
            self.assertRaises(ProviderError) as caught,
        ):
            download("https://example.test/video.mp4", Path(tmp) / "out.mp4", max_bytes=512 * 1024 * 1024)
        return str(caught.exception)

    def test_the_size_and_the_cap_are_both_in_megabytes(self):
        text = self.message()
        self.assertIn("700.0 MB", text)
        self.assertIn("512 MB", text)

    def test_it_never_sends_the_person_to_the_editorial_rules(self):
        text = self.message()
        self.assertNotIn("RULES.md", text)
        self.assertNotIn("docs/RULES", text)

    def test_it_says_what_to_do_instead(self):
        self.assertIn("`preview --start` and `--end`", self.message())


class FormatConflictIsActionable(unittest.TestCase):
    """The format conflict is a mismatched default, not an invalid brief."""

    def conflict(self):

        data = json.loads(json.dumps(VALID))
        data["video"]["delivery"]["format"] = "reels"
        _, conflicts = validate_brief(data, {"video_format": "native", "copyright": {}})
        return conflicts[0]

    def test_the_message_carries_the_exact_command_that_resolves_it(self):
        text = self.conflict()
        self.assertIn("init-rules --format reels --force --project", text)
        self.assertIn("video.delivery.format", text)

    def test_the_message_says_it_is_not_an_invalid_brief(self):
        self.assertIn("It is not an error in the brief", self.conflict())

    def test_validate_still_calls_the_brief_valid(self):

        data = json.loads(json.dumps(VALID))
        data["video"]["delivery"]["format"] = "reels"
        with tempfile.TemporaryDirectory() as tmp:
            write_brief(tmp, data)
            loaded, conflicts = validate_brief(load_brief(tmp), {"video_format": "native", "copyright": {}})
        self.assertEqual(2, len(loaded["beats"]))
        self.assertEqual(1, len(conflicts))

    def test_the_interview_reference_tells_the_agent_to_align_first(self):
        body = (ROOT / "references/interview.md").read_text(encoding="utf-8")
        self.assertIn("init-rules --format reels --force", body)
        self.assertIn("before** you validate", body)

    def test_the_skill_and_mirror_say_it_too(self):
        for path in SKILLS:
            text = path.read_text(encoding="utf-8")
            self.assertIn("align `video_format` in RULES.md before validating", text)


class StillBeatsAskForImages(unittest.TestCase):
    """A photo beat does not go to YouTube: it asks an image archive for an image."""

    def beat(self, target, sources=("youtube", "commons", "nasa")):
        return {
            "id": "opening",
            "target": target,
            "queries": [],
            "intent": "literal",
            "allowed_sources": list(sources),
            "stock": False,
            "narration": None,
        }

    def test_a_photo_target_routes_to_commons_with_media_image(self):

        command = beat_commands("/tmp/p", self.beat("photo of the SLS rocket on the pad"))["search"]
        self.assertIn("--provider commons", command)
        self.assertIn("--media image", command)
        self.assertNotIn("--provider youtube", command)

    def test_every_still_word_is_recognised(self):
        """The word list serves briefs written in Portuguese, so the samples stay in Portuguese."""

        for word in ("foto", "imagem", "print", "still", "screenshot", "fotografia"):
            with self.subTest(word=word):
                self.assertTrue(wants_a_still(self.beat(f"um {word} da tela de preços")))
        self.assertFalse(wants_a_still(self.beat("foguete SLS decolando da plataforma")))

    def test_nasa_answers_when_commons_is_not_allowed(self):

        command = beat_commands("/tmp/p", self.beat("photo of SLS", ("youtube", "nasa")))["search"]
        self.assertIn("--provider nasa", command)
        self.assertIn("--media image", command)

    def test_a_moving_target_keeps_the_video_route(self):

        command = beat_commands("/tmp/p", self.beat("SLS rocket lifting off"))["search"]
        self.assertIn("--provider youtube", command)
        self.assertNotIn("--media", command)

    def test_a_still_beat_without_any_image_source_falls_back_instead_of_failing(self):

        command = beat_commands("/tmp/p", self.beat("photo of SLS", ("youtube",)))["search"]
        self.assertIn("--provider youtube", command)
        self.assertNotIn("--media", command)


class SearchCarriesDuration(unittest.TestCase):
    """C2 lists the duration; it has to survive the search, including with `--shot`."""

    def rows(self):

        item = candidate("youtube", "aaaaaaaaaaa", "Keynote", YOUTUBE)
        item["creator"]["name"] = "NVIDIA"
        item["media"]["duration_s"] = 5400.0
        return [item]

    def args(self, project, **extra):
        base = {
            "command": "search",
            "project": str(project),
            "env_file": None,
            "confirm_format_change": False,
            "provider": "youtube",
            "query": "keynote nvidia gtc",
            "limit": 5,
            "intent": "literal",
            "media": "any",
            "shot": None,
            "dry_run": False,
        }
        base.update(extra)
        return types.SimpleNamespace(**base)

    def test_duration_and_channel_reach_the_search_report(self):

        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", return_value=self.rows()):
            result = audited(self.args(tmp), execute)
        row = result["items"][0]
        self.assertEqual(5400.0, row["duration_s"])
        self.assertEqual("NVIDIA", row["channel"])

    def test_the_shot_path_keeps_them_too(self):

        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", return_value=self.rows()):
            result = audited(self.args(tmp, shot="opening"), execute)
        row = result["items"][0]
        self.assertTrue(row["id"].endswith(":shot:opening"))
        self.assertEqual(5400.0, row["duration_s"])
        self.assertEqual("NVIDIA", row["channel"])


class QualityDeclaresTheGuards(unittest.TestCase):
    """QUALITY declares the provenance guards; the corpus of the blind test has the cases it promises."""

    def test_quality_declares_the_provenance_guards_and_no_version_log(self):
        text = (ROOT / "docs/QUALITY.md").read_text(encoding="utf-8")
        # QUALITY.md describes how the current version is checked: no QA log of an old version.
        self.assertNotRegex(text, r"(?im)^#+ .*\b(?:QA|history|changelog)\b")
        for guard in ("require_fetch", "signature", "validate_manifest"):
            self.assertIn(guard, text)

    def test_the_corpus_really_has_sixteen_cases(self):
        cases = sorted((ROOT / "eval/corpus").glob("*.md"))
        self.assertEqual(16, len(cases))


class BriefAndStatusNameTheSameNextStep(unittest.TestCase):
    """Two commands, one project, one next step: `brief` must not disagree with `status`."""

    def project(self, tmp, brief_data):

        ledger = Ledger(tmp)
        # An item with a preview and no decision: it is what blocks the flow in both commands.
        item = candidate("local", "a", "Waiting for a decision")
        set_segment(item, 0, 1)
        item["preview"]["contact_sheet_path"] = "previews/a.jpg"
        ledger.save_many("fixture", [ledger.add(item)])
        write_brief(tmp, brief_data)
        return ledger

    def both(self, tmp):
        """`brief.summary.next` and `status.summary.do` of the same project."""

        ledger = Ledger(tmp, recover=False)
        report = brief_report(types.SimpleNamespace(project=tmp, validate=False, beat=None))
        do = next_action(_flow_state(ledger, None))
        return report["summary"]["next"], do

    def pending_with_a_missing_beat(self):

        return json.loads(json.dumps(VALID))

    def test_a_pending_preview_wins_in_brief_exactly_as_it_does_in_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.project(tmp, self.pending_with_a_missing_beat())
            brief_next, do = self.both(tmp)
        self.assertEqual("approve", do["step"])
        self.assertEqual(do["for_human"], brief_next)
        # The regression in one sentence: `brief` said to search for the empty beat.
        self.assertNotIn("I will search for it", brief_next)
        self.assertNotIn("opening", brief_next)

    def test_without_the_pending_preview_both_go_back_to_the_missing_beat(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self.project(tmp, self.pending_with_a_missing_beat())
            item = ledger.data["items"][0]
            item["approval"]["status"] = "rejected"
            item["state"] = "rejected"
            ledger.save_many("decide", [item])
            brief_next, do = self.both(tmp)
        self.assertEqual("brief-search", do["step"])
        self.assertEqual(do["for_human"], brief_next)
        self.assertIn("opening", brief_next)


class BlockedBriefNeverSaysGoAhead(unittest.TestCase):
    """A brief with every beat blocked is not a brief ready to search."""

    def all_blocked(self, count=3):

        data = json.loads(json.dumps(VALID))
        base = data["beats"][0]
        data["beats"] = []
        for index in range(count):
            beat = json.loads(json.dumps(base))
            beat["id"] = f"beat-{index}"
            beat["blocked_reason"] = f"Fact {index} is missing, and only you have it."
            data["beats"].append(beat)
        return data

    def validate(self, tmp, data):

        write_brief(tmp, data)
        return brief_report(types.SimpleNamespace(project=tmp, validate=True, beat=None))

    def test_validate_asks_the_question_instead_of_clearing_the_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.validate(tmp, self.all_blocked(6))
        text = payload["summary"]["next"]
        self.assertNotIn("You can search", text)
        self.assertIn("blocked, waiting for you", text)
        self.assertEqual(6, sum(1 for p in payload["summary"]["problems"] if "is blocked, waiting for you" in p))

    def test_the_same_question_comes_out_of_status(self):

        with tempfile.TemporaryDirectory() as tmp:
            self.validate(tmp, self.all_blocked(3))
            Ledger(tmp)
            do = next_action(_flow_state(Ledger(tmp, recover=False), None))
        self.assertEqual("brief-blocked", do["step"])
        self.assertTrue(do["blocking_human"])
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.validate(tmp, self.all_blocked(3))
        self.assertEqual(do["for_human"], payload["summary"]["next"])

    def test_a_brief_with_nothing_blocked_still_clears_the_search(self):

        with tempfile.TemporaryDirectory() as tmp:
            payload = self.validate(tmp, json.loads(json.dumps(VALID)))
        self.assertIn("You can search", payload["summary"]["next"])


class EveryBlockedBeatIsAskedAtOnce(unittest.TestCase):
    """The person answers once: the message lists every blocked beat, not only the first."""

    def beats(self, count):
        return [{"id": f"beat-{i}", "reason": f"Fact {i} is missing.", "target": "target"} for i in range(count)]

    def rung(self, count):

        return next_action(
            {
                "project": "/tmp/project",
                "counts": dict.fromkeys(("candidates", "previews", "pending", "approved"), 0),
                "brief": {
                    "beats": count,
                    "covered": 0,
                    "missing": [],
                    "blocked": self.beats(count),
                    "conflicts": [],
                },
            }
        )

    def test_three_blocked_beats_are_all_named_with_their_reasons(self):
        action = self.rung(3)
        for index in range(3):
            self.assertIn(f"beat-{index}", action["for_human"])
            self.assertIn(f"Fact {index} is missing.", action["for_human"])
            self.assertIn(f"beat-{index}", action["why"])
        self.assertIn("3 beats", action["why"])
        self.assertIn("3 beats of the brief are blocked", action["for_human"])

    def test_the_message_stays_within_eight_lines(self):
        for count in (1, 3, 5, 6, 12):
            with self.subTest(count=count):
                lines = self.rung(count)["for_human"].splitlines()
                self.assertLessEqual(len(lines), 8, f"{count} beats made {len(lines)} lines")

    def test_a_long_list_says_how_many_were_left_out(self):
        action = self.rung(12)
        self.assertIn("(+7 more blocked beat(s)", action["for_human"])
        self.assertIn("and 7 more.", action["why"])

    def test_a_single_blocked_beat_reads_as_a_sentence_not_a_list(self):
        action = self.rung(1)
        self.assertNotIn("\n", action["for_human"])
        self.assertIn('The beat "beat-0" is blocked, waiting for you:', action["for_human"])
        self.assertIn("that fact", action["for_human"])

    def test_it_never_promises_a_search(self):
        for count in (1, 3, 12):
            with self.subTest(count=count):
                self.assertNotIn("I will search", self.rung(count)["for_human"])


class TranslatedTrackNeverDecidesTheSourceLanguage(unittest.TestCase):
    """The translated `pt` track is not what the source says; that is why the warning came out inverted."""

    ORIGINAL_EN: ClassVar = {"subtitle_langs": ["pt", "en-orig"], "original_lang": "en-orig"}

    def test_the_source_language_comes_from_the_original_track(self):

        self.assertEqual("en", source_language(self.ORIGINAL_EN))
        # Without the explicit field, the `-orig` suffix is enough.
        self.assertEqual("en", source_language({"subtitle_langs": ["pt", "en-orig"]}))

    def test_an_english_query_on_an_english_source_is_not_warned(self):

        warnings = inspect_warnings(self.ORIGINAL_EN, "the part where he talks about the launch")
        self.assertEqual([], [w for w in warnings if "captions in" in w["message"]])

    def test_a_portuguese_query_on_an_english_source_is_warned(self):

        warnings = inspect_warnings(self.ORIGINAL_EN, "o trecho em que ele fala do lançamento")
        self.assertIn(
            "captions in EN, your --query is in PT: translate the line into the language of the source",
            [w["message"] for w in warnings],
        )

    def test_the_old_inverted_warning_is_gone(self):
        """The exact regression from the report: "captions in PT" for a query in EN."""

        for query in (
            "the part where he talks about the launch",
            "the moment that the rocket lifts off from the pad",
        ):
            with self.subTest(query=query):
                joined = " ".join(w["message"] for w in inspect_warnings(self.ORIGINAL_EN, query))
                self.assertNotIn("captions in PT", joined)

    def test_two_tracks_with_nothing_marking_the_original_stay_silent(self):

        ambiguous = {"subtitle_langs": ["pt", "en"]}
        self.assertIsNone(source_language(ambiguous))
        self.assertEqual([], inspect_warnings(ambiguous, "o trecho em que ele fala do lançamento"))

    def test_the_probe_reports_the_original_track(self):
        """`probe_remote` has to hand over the field, or the detector has nothing to read."""

        payload = {
            "id": "abcdefghijk",
            "title": "Launch",
            "duration": 120,
            "automatic_captions": {"pt": [{"ext": "vtt"}], "en-orig": [{"ext": "vtt"}]},
            "subtitles": {},
        }
        self.assertEqual("en-orig", social._original_language(payload))


class ResolveExposesTheSameFlatFieldsAsSearch(unittest.TestCase):
    """C2 reads both commands the same way: title, channel, duration."""

    def resolved(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(social, "run", return_value=(json.dumps(TIKTOK_JSON), [])),
        ):
            return audited(resolve_args(tmp, TIKTOK), execute)

    def test_the_flat_shortcuts_are_filled(self):
        item = self.resolved()
        self.assertEqual("How I cut b-roll in 3 minutes", item["title"])
        self.assertEqual("Fixture Creator", item["channel"])
        self.assertEqual("Fixture Creator", item["uploader"])
        self.assertEqual(47.0, item["duration_s"])

    def test_they_match_the_nested_fields_they_shortcut(self):
        item = self.resolved()
        self.assertEqual(item["creator"]["name"], item["channel"])
        self.assertEqual(item["media"]["duration_s"], item["duration_s"])

    def test_the_shortcuts_stay_out_of_the_manifest(self):
        """The shortcut belongs to the answer; the manifest keeps `creator.name` and `media.duration_s`."""
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(social, "run", return_value=(json.dumps(TIKTOK_JSON), [])):
                audited(resolve_args(tmp, TIKTOK), execute)
            saved = json.loads((Path(tmp) / "brolls/manifest.json").read_text(encoding="utf-8"))["items"][0]
        for shortcut in ("channel", "uploader", "duration_s"):
            self.assertNotIn(shortcut, saved)
        self.assertEqual(47.0, saved["media"]["duration_s"])

    def test_a_source_without_metadata_leaves_the_shortcuts_absent_not_wrong(self):

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(social, "run", side_effect=ProviderError("private video")),
        ):
            item = audited(resolve_args(tmp, TIKTOK), execute)
        self.assertNotIn("duration_s", item)
        self.assertNotIn("channel", item)


if __name__ == "__main__":
    unittest.main()
