"""Who made the clip: read from the page of the post, given by the person, or named as missing.

The pages are synthetic: yt-dlp is replaced by a function that writes the files it would write.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_audio, synth_video

from getbrolls import social
from getbrolls.cli import main
from getbrolls.http import ProviderError
from getbrolls.ledger import Ledger
from getbrolls.runtime import OperationError

INSTAGRAM = "https://www.instagram.com/"
REEL = f"{INSTAGRAM}reel/DXVMcEqDnYS/"
TIKTOK = "https://www.tiktok.com/@fixture/video/7312345678901234567"
YOUTUBE = "https://www.youtube.com/watch?v=abcdefghijk"
# What yt-dlp says about the same facts on each page: the account is in another field on each one.
INSTAGRAM_PAGE = {
    "extractor_key": "Instagram",
    "title": "Video by fixture.studio",
    "uploader": "Fixture Studio",
    "uploader_id": "41234567890",
    "channel": "fixture.studio",
}
TIKTOK_PAGE = {
    "extractor_key": "TikTok",
    "title": "How I cut b-roll",
    "uploader": "fixture",
    "uploader_id": "53279706535428096",
    "uploader_url": "https://www.tiktok.com/@fixture",
    "channel": "Fixture, Studio & Co",
    "duration": 47,
}
YOUTUBE_PAGE = {
    "extractor_key": "Youtube",
    "title": "Full keynote",
    "uploader": "Fixture",
    "uploader_id": "@fixture",
    "uploader_url": "https://www.youtube.com/@fixture",
    "channel": "Fixture",
    "channel_id": "UC123",
}
PICTURE = {"vcodec": "h264", "acodec": "none"}
SOUND = {"vcodec": "none", "acodec": "mp4a.40.2"}
STORYBOARD = {"vcodec": "none", "acodec": "none"}


class FakePage:
    """Takes the place of `social.run`: answers the metadata and delivers `media` as the asked segment."""

    def __init__(self, page, media: Path | None = None):
        self.page = page
        self.media = media
        self.calls = []

    def __call__(self, arguments, timeout=180, *, op=None):
        self.calls.append(arguments)
        if "--skip-download" in arguments:
            if self.page is None:
                raise ProviderError("the page did not answer")
            return json.dumps(self.page), []
        output = Path(arguments[arguments.index("-o") + 1])
        assert self.media is not None
        shutil.copyfile(self.media, output)
        if "--write-info-json" in arguments and self.page is not None:
            output.with_suffix(".info.json").write_text(json.dumps(self.page), encoding="utf-8")
        return "", []


class PageCreatorTests(unittest.TestCase):
    def test_each_source_gives_the_name_the_handle_and_the_address(self):
        cases = (
            (INSTAGRAM_PAGE, ("Fixture Studio", "@fixture.studio", "https://www.instagram.com/fixture.studio/")),
            (TIKTOK_PAGE, ("fixture", "@fixture", "https://www.tiktok.com/@fixture")),
            (YOUTUBE_PAGE, ("Fixture", "@fixture", "https://www.youtube.com/@fixture")),
            ({"channel": "Fixture", "channel_id": "UC123"}, ("Fixture", "UC123", None)),
            # A number is not a handle: without the account, there is none.
            ({"extractor_key": "TikTok", "uploader_id": "532797"}, (None, None, None)),
            ({"extractor_key": "Instagram", "uploader_id": 41, "channel": "a b/../c"}, ("a b/../c", None, None)),
            ({"extractor_key": "Instagram", "uploader_id": 41, "channel": ".."}, ("..", None, None)),
            (
                {"extractor_key": "Instagram", "uploader_id": 41, "channel": "_a.b"},
                ("_a.b", "@_a.b", f"{INSTAGRAM}_a.b/"),
            ),
            ({"uploader": "Fixture", "uploader_url": "http://127.0.0.1/x"}, ("Fixture", None, None)),
            ({"uploader": ["Fixture"], "channel": " Studio ", "uploader_url": {"a": 1}}, ("Studio", None, None)),
            ({}, (None, None, None)),
        )
        for page, expected in cases:
            with self.subTest(page):
                found = social.page_creator(page)
                self.assertEqual(expected, (found["name"], found["handle"], found["url"]))


class _Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="gb-creator-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.project = self.root / "project"

    def gb(self, *arguments):
        return main([*arguments, "--project", str(self.project)])

    def item(self, ident):
        return Ledger(self.project, recover=False).get(ident)

    def codes(self, result):
        return [w["code"] for w in result.get("warnings", [])]

    def told(self, result):
        """The text of the warning about the creator; empty without one."""
        return "".join(w["message"] for w in result.get("warnings", []) if w["code"] == "CREATOR_MISSING")

    def approve(self, ident):
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "synthetic approval")


class CreatorByLinkTests(_Project):
    def test_the_person_gives_the_creator_of_a_link(self):
        with patch.object(social, "run", FakePage(TIKTOK_PAGE)):
            item = self.gb("resolve", "--url", TIKTOK, "--creator", "reviewer")
        self.assertEqual(
            {"name": "reviewer", "handle": "@fixture", "url": "https://www.tiktok.com/@fixture"}, item["creator"]
        )
        item = self.gb("resolve", "--url", REEL, "--creator", "reviewer")
        self.assertEqual("reviewer", item["creator"]["name"])
        # Again without the name, or with an empty one: the name stays.
        for repeated in ((), ("--creator", " ")):
            self.assertEqual("reviewer", self.gb("resolve", "--url", REEL, *repeated)["creator"]["name"])

    def test_a_credit_line_that_is_not_the_name_stays_when_the_name_arrives(self):
        ident = self.gb("resolve", "--url", REEL)["id"]
        ledger = Ledger(self.project)
        item = ledger.get(ident)
        item["rights"]["attribution"] = "Fixture Studio, used with permission"
        ledger.save("resolve", item)
        named = self.gb("resolve", "--url", REEL, "--creator", "reviewer")
        self.assertEqual("reviewer", named["creator"]["name"])
        self.assertEqual("Fixture Studio, used with permission", named["rights"]["attribution"])

    def test_the_source_url_is_still_only_for_a_file(self):
        with self.assertRaisesRegex(OperationError, "--source-url only applies with --file"):
            self.gb("resolve", "--url", REEL, "--creator", "reviewer", "--source-url", "https://example.org/")

    def test_a_page_that_did_not_answer_the_first_time_can_be_recorded_again(self):
        with patch.object(social, "run", FakePage(None)):
            first = self.gb("resolve", "--url", YOUTUBE)
        self.assertEqual("YouTube · abcdefghijk", first["title"])
        with patch.object(social, "run", FakePage(YOUTUBE_PAGE)):
            again = self.gb("resolve", "--url", YOUTUBE)
        self.assertEqual(("Full keynote", "Fixture"), (again["title"], again["creator"]["name"]))
        with patch.object(social, "run", FakePage(None)):
            offline = self.gb("resolve", "--url", YOUTUBE)
        self.assertEqual(("Full keynote", "Fixture"), (offline["title"], offline["creator"]["name"]))


@skip_unless_ffmpeg
class CreatorFromTheDownloadTests(_Project):
    def setUp(self):
        super().setUp()
        self.media = self.root / "clip.mp4"
        synth_video(self.media, duration=3)

    def preview(self, ident, page, start=2):
        self.fake = FakePage(page, self.media)  # pylint: disable=attribute-defined-outside-init
        with patch.object(social, "run", self.fake):
            return self.gb("preview", "--candidate", ident, "--start", str(start), "--end", str(start + 3))

    def test_the_preview_of_a_reel_brings_its_creator_in_the_same_visit(self):
        ident = self.gb("resolve", "--url", REEL)["id"]
        result = self.preview(ident, INSTAGRAM_PAGE)
        self.assertEqual(1, len(self.fake.calls), "the page is visited once")
        self.assertEqual(
            {"name": "Fixture Studio", "handle": "@fixture.studio", "url": "https://www.instagram.com/fixture.studio/"},
            result["creator"],
        )
        self.assertEqual("", self.told(result))
        self.assertEqual("Instagram · DXVMcEqDnYS", result["title"])
        self.assertEqual([], list(self.root.rglob("*.info.json")), "nothing of the page stays on disk")
        # Approved with the name on the page: the same link again, and the credits, keep it.
        self.approve(ident)
        self.gb("resolve", "--url", REEL)
        permitted = self.gb("permit", "--candidate", ident, "--evidence", "synthetic")
        self.assertEqual("", self.told(permitted))
        self.gb("fetch", "--candidate", ident)
        self.assertIn("Fixture Studio", (self.project / "brolls" / "credits.md").read_text(encoding="utf-8"))

    def test_the_name_given_by_the_person_is_not_replaced(self):
        ident = self.gb("resolve", "--url", REEL, "--creator", "reviewer")["id"]
        self.assertEqual("reviewer", self.preview(ident, INSTAGRAM_PAGE)["creator"]["name"])
        self.assertNotIn("--write-info-json", self.fake.calls[0])

    def test_a_page_without_a_name_warns_and_the_warning_shows_the_way(self):
        ident = self.gb("resolve", "--url", REEL, "--shot", "moon")["id"]
        result = self.preview(ident, None)
        self.assertRegex(self.told(result), "`resolve --url URL --creator NAME` with the same link and .*--shot moon`")
        # The way shown works, and the preview that already exists stays.
        named = self.gb("resolve", "--url", REEL, "--creator", "reviewer", "--shot", "moon")
        self.assertEqual("reviewer", named["creator"]["name"])
        self.assertEqual(result["segment"], named["segment"])

    def test_a_decided_item_keeps_its_signature_and_the_warning_shows_another_insert(self):
        """A project of an earlier version: approved without a name, and its working media is gone."""
        ident = self.gb("resolve", "--url", REEL)["id"]
        self.preview(ident, None)
        self.approve(ident)
        permitted = self.gb("permit", "--candidate", ident, "--evidence", "synthetic")
        self.assertIn("resolve --url URL --creator NAME --shot NEW_SHOT", self.told(permitted))
        approval = self.item(ident)["approval"]
        result = self.preview(ident, INSTAGRAM_PAGE)  # the same range, not downloaded again
        self.assertEqual((None, approval), (result["creator"]["name"], result["approval"]))
        with self.assertRaisesRegex(OperationError, "Use another --shot"):
            self.gb("resolve", "--url", REEL, "--creator", "reviewer")
        self.assertEqual(approval, self.item(ident)["approval"])
        other = self.gb("resolve", "--url", REEL, "--creator", "reviewer", "--shot", "other")
        self.assertEqual("reviewer", other["creator"]["name"])
        # Another range opens the decision again, and then the name comes in.
        moved = self.preview(ident, INSTAGRAM_PAGE, start=9)
        self.assertEqual(("pending", "Fixture Studio"), (moved["approval"]["status"], moved["creator"]["name"]))

    def test_an_imported_file_warns_only_when_it_has_an_origin(self):
        for extra, warned in ((), False), (("--source-url", "https://example.org/post"), True):
            with self.subTest(extra):
                shot = f"s{len(extra)}"
                ident = self.gb("resolve", "--file", str(self.media), "--shot", shot, *extra)["id"]
                self.gb("preview", "--candidate", ident, "--start", "0", "--end", "2")
                told = self.told(self.gb("permit", "--candidate", ident, "--evidence", "synthetic"))
                self.assertEqual(warned, "--source-url URL --creator NAME --shot NEW_SHOT" in told, told)


class PostWithoutVideoTests(_Project):
    def test_resolve_warns_only_when_the_post_really_has_no_picture(self):
        for formats, warned in (
            ([SOUND], True),
            ([SOUND, STORYBOARD], True),
            ([SOUND, PICTURE], False),
            ([STORYBOARD], False),  # an old yt-dlp lists only this for a normal video
            ([SOUND, {"format_id": "unknown"}], False),
            ([], False),
            (None, False),
        ):
            with self.subTest(formats), patch.object(social, "run", FakePage({**TIKTOK_PAGE, "formats": formats})):
                self.assertEqual(warned, "POST_WITHOUT_VIDEO" in self.codes(self.gb("resolve", "--url", TIKTOK)))

    def test_a_list_cut_short_by_an_old_yt_dlp_says_nothing_about_the_post(self):
        answer = (json.dumps({**YOUTUBE_PAGE, "formats": [SOUND]}), [social._puzzle_text()])
        with patch.object(social, "run", return_value=answer):
            result = self.gb("resolve", "--url", YOUTUBE)
        self.assertEqual(["YTDLP_WARNING"], self.codes(result))

    @skip_unless_ffmpeg
    def test_the_preview_says_that_the_post_has_only_sound(self):
        sound = self.root / "sound.mp4"
        synth_audio(sound, duration=3)
        fake = FakePage({**TIKTOK_PAGE, "formats": [SOUND]}, sound)
        with patch.object(social, "run", fake):
            ident = self.gb("resolve", "--url", TIKTOK)["id"]
            with self.assertRaisesRegex(OperationError, "only sound.*Choose another post"):
                self.gb("preview", "--candidate", ident, "--start", "2", "--end", "5")


if __name__ == "__main__":
    unittest.main()
