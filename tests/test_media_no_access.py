"""`preview` and `fetch` when the system refuses the write: the message is about the disk, not about the video."""

import json
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_image, synth_video
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path
from _posix import skip_unless_modes


@skip_unless_ffmpeg
@skip_unless_modes
class NoPermissionTests(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; the cleanup is done through addCleanup.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"

    def permitted(self, source):
        ident = run_cli("resolve", "--file", source, project=self.project)["id"]
        cut = ("--start", 1, "--end", 2) if source.suffix == ".mp4" else ()
        run_cli("preview", "--candidate", ident, *cut, project=self.project)
        approval = ("--by", "reviewer", "--channel", "chat", "--statement", "yes")
        run_cli("approve", "--candidate", ident, *approval, project=self.project)
        run_cli("permit", "--candidate", ident, "--evidence", "own footage", project=self.project)
        return ident

    def locked(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)

    def test_a_folder_that_cannot_be_written_to_is_an_io_error_and_nothing_is_lost(self):
        video, photo = self.root / "a.mp4", self.root / "b.png"
        synth_video(video, size="160x90", duration=3, rate=10)
        synth_image(photo)
        clips = self.project / "brolls" / "clips"
        for source in (video, photo):
            with self.subTest(source.name):
                ident = self.permitted(source)
                self.locked(clips)
                before = json.loads((self.project / "brolls/manifest.json").read_text(encoding="utf-8"))["items"]
                error = run_cli("fetch", "--candidate", ident, project=self.project, expect=1)
                self.assertEqual("IO_ERROR", error["error_code"])
                self.assertIn("permission denied", error["error"])
                self.assertIn("clips", error["error"])
                self.assertNotIn("doctor", error["error"])
                after = json.loads((self.project / "brolls/manifest.json").read_text(encoding="utf-8"))["items"]
                self.assertEqual(before, after)
                clips.chmod(0o700)
                collected = run_cli("fetch", "--candidate", ident, project=self.project)
                self.assertTrue(collected["output"]["verified"])


if __name__ == "__main__":
    unittest.main()
