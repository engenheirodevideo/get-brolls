"""Header of the contact sheet: a hostile title must not bring the banner down.

A title with `%` left the sheet without a header: `drawtext` read the `textfile` with expansion on, tried to expand a
`%{...}` that does not exist, and gave up on the filter. The sheet came out, the header did not.
"""

import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import media
from getbrolls.config import settings

# A colon separates filter options, single quotes delimit values and `%` opens
# an expansion: the three characters that have broken the banner before.
HOSTILE = "NASA: “Artemis” 100% real — the 'rocket' at 10:30 \\ test"


class DrawtextEscapingTests(unittest.TestCase):
    def sheet_call(self, title):
        """Runs `review_preview` with a fake ffmpeg and returns (filter, banner text)."""
        seen: dict[str, Any] = {}

        def fake_run(args, **_more):
            if "-vf" in args:
                flt = args[args.index("-vf") + 1]
                if "tile=" in flt:
                    seen["filter"] = flt
                    for part in flt.split("textfile='")[1:]:
                        path = part.split("'")[0].replace("\\:", ":")
                        seen["banner"] = Path(path).read_text(encoding="utf-8")
            Path(args[-1]).write_bytes(b"x")
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            previews = Path(tmp) / "brolls" / "previews"
            previews.mkdir(parents=True)
            config: dict[str, Any] = dict(media_settings())
            config["frames"] = 4
            config["mode"] = "static"
            with (
                patch.object(media, "run", fake_run),
                patch.object(media, "drawtext_available", return_value=True),
                patch.object(media, "find_font", return_value="/tmp/Test Font.ttf"),
            ):
                media.review_preview(
                    "/tmp/source.mp4",
                    previews,
                    "x",
                    0,
                    2,
                    config,
                    label={"title": title, "id": "youtube:abc", "duration": 95},
                )
        return seen.get("filter", ""), seen.get("banner", "")

    def test_the_banner_is_drawn_without_expansion(self):
        flt, _ = self.sheet_call(HOSTILE)
        self.assertIn("expansion=none", flt)
        # The per-cell counter still expands: it is what numbers the frames.
        self.assertIn("%{eif", flt)

    def test_the_hostile_title_never_lands_inside_the_filter_string(self):
        flt, banner = self.sheet_call(HOSTILE)
        self.assertNotIn(HOSTILE, flt)
        self.assertNotIn("100% real", flt)
        self.assertNotIn("'rocket'", flt)
        # It arrives whole through the file, which is the safe path.
        self.assertIn(HOSTILE, banner)
        self.assertIn("[youtube:abc]", banner)
        self.assertIn("cut 0:00.0–0:02.0 of 1:35.0", banner)

    def test_control_characters_never_break_the_banner_lines(self):
        _, banner = self.sheet_call("Line one\nline two\x00\ttab")
        self.assertNotIn("\x00", banner)
        first = banner.splitlines()[0]
        self.assertEqual("Line one line two  tab", first)
        # The id and the cut stay on a single line, below the title.
        self.assertEqual(2, len(banner.splitlines()))

    def test_a_plain_title_is_untouched(self):
        _, banner = self.sheet_call("Rocket taking off")
        self.assertTrue(banner.startswith("Rocket taking off\n["))


class FilterPathTests(unittest.TestCase):
    """A path enters the ffmpeg filter escaped at two levels: option and filtergraph."""

    def test_filter_path_escapes_the_option_and_the_filtergraph(self):
        # Level 1 (option): `\`, `'` and `:` get a `\`. Level 2 (filtergraph): the value goes between
        # quotes, and each `'` closes the quote, enters escaped and opens another; `[],;` stay literal there.
        self.assertEqual(
            "'C\\:/Projects/editor\\'\\''s [a],b;c.txt'",
            media._filter_path("C:\\Projects\\editor's [a],b;c.txt", "nt"),  # pylint: disable=protected-access
        )

    def test_a_backslash_outside_windows_is_part_of_the_name(self):
        # Outside Windows, `\` does not separate folders: it goes escaped (`\\`), never swapped for `/`.
        self.assertEqual(
            "'/tmp/back\\\\slash/f.txt'",
            media._filter_path("/tmp/back\\slash/f.txt", "posix"),  # pylint: disable=protected-access
        )

    def test_preview_works_with_an_apostrophe_in_the_project_path(self):
        self.assert_labelled_preview_in("editor's reel")

    @unittest.skipIf(os.name == "nt", "on Windows, `\\` separates folders and cannot be in a name")
    def test_preview_works_with_a_backslash_in_the_project_path(self):
        self.assert_labelled_preview_in("back\\slash")

    def assert_labelled_preview_in(self, folder):
        if not media.drawtext_available() or not media.find_font():
            self.skipTest("ffmpeg with drawtext and a TrueType font are required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / folder
            previews = root / "brolls" / "previews"
            previews.mkdir(parents=True)
            src = root / "src.mp4"
            media.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=320x180:rate=25",
                    "-t",
                    "3",
                    str(src),
                ]
            )
            config: dict[str, Any] = dict(media_settings())
            config["frames"] = 4
            config["mode"] = "static"
            result = media.review_preview(
                src, previews, "x", 0, 2, config, label={"title": "editor's take", "id": "a1", "duration": 3}
            )
            self.assertTrue(result["sheet_labels"])
            for key in ("poster_path", "contact_sheet_path"):
                self.assertTrue((root / "brolls" / result[key]).is_file(), key)


def media_settings():

    return settings()


if __name__ == "__main__":
    unittest.main()
