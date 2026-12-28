"""A download that YouTube refuses in one visit and accepts in the next one.

YouTube puts each visit in experiments of its own. In some of them the link of the sound answers 403 at once, with a
current yt-dlp, and the next visit downloads the same video. No network here: `effects.run` is the YouTube.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import media, social
from getbrolls.http import ProviderError

YOUTUBE = "https://www.youtube.com/watch?v=abcdefghijk"
TIKTOK = "https://www.tiktok.com/@fixture/video/12345"
REFUSED = (
    "[https @ 0x1] HTTP error 403 Forbidden\n[in#1 @ 0x2] Error opening input: Server returned 403 Forbidden\n"
    "ERROR: ffmpeg exited with code 8\n"
)


class YouTubeRefusalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with  # enterContext cleans up
        self.target = Path(self.enterContext(folder)) / "clip.mp4"
        self.visits = []

    def download(self, url, *answers):
        """Download with one answer per visit: the text of the error, or `None` when the video comes."""
        queue = list(answers)

        def visit(argv, **_kwargs):
            self.visits.append(argv)
            stderr = queue.pop(0)
            if stderr is not None:
                raise subprocess.CalledProcessError(1, argv, output="", stderr=stderr)
            Path(argv[argv.index("-o") + 1]).write_bytes(b"video")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with (
            patch.object(social, "command", return_value=["yt-dlp"]),
            patch.object(social.effects, "run", side_effect=visit),
            patch.object(media, "run"),
        ):
            return social.download_segment(url, self.target, 0, 2)

    def test_the_next_visit_brings_the_video(self):
        for refusals in (1, 2):
            with self.subTest(refusals=refusals):
                self.visits.clear()
                self.download(YOUTUBE, *[REFUSED] * refusals, None)
                self.assertEqual(refusals + 1, len(self.visits))
                self.assertEqual(b"video", self.target.read_bytes())
                self.target.unlink()

    def test_a_video_refused_in_every_visit_says_so_and_leaves_nothing(self):
        with self.assertRaises(ProviderError) as caught:
            self.download(YOUTUBE, *[REFUSED] * 3)
        self.assertEqual(3, len(self.visits))
        self.assertIn("HTTP 403", str(caught.exception))
        self.assertFalse(self.target.exists())

    def test_only_a_refusal_is_asked_again(self):
        for stderr in (
            "ERROR: HTTP Error 429: Too Many Requests",
            "ERROR: [youtube] x: Sign in to confirm you are not a bot. HTTP Error 403: Forbidden",
            "ERROR: [youtube] x: Private video",
            "ERROR: something else",
        ):
            with self.subTest(stderr=stderr):
                self.visits.clear()
                with self.assertRaises(ProviderError):
                    self.download(YOUTUBE, stderr)
                self.assertEqual(1, len(self.visits))

    def test_another_source_that_refuses_is_not_asked_again(self):
        with self.assertRaises(ProviderError):
            self.download(TIKTOK, REFUSED)
        self.assertEqual(1, len(self.visits))


if __name__ == "__main__":
    unittest.main()
