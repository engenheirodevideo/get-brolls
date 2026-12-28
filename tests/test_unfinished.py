"""A killed `preview`, `inspect` or `fetch` leaves its temporary folder; the next one deletes it, and nothing else."""

import contextlib
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_video
from _paths import CLI_ARGV, ROOT, WHEEL_MODE
from _symlink import needs_symlink

from getbrolls import effects, unfinished

CLIP = "0123456789abcdef-r1"
# The CLI, except that a preview stops after its first picture and waits for the file of the first argument. A fast
# computer makes the whole preview in less time than the next command takes to start.
HELD_CLI = """
import sys, time
from pathlib import Path
from getbrolls import cli, media

go_on, make = Path(sys.argv.pop(1)), media.run

def hold(argv, *args, **kwargs):
    done = make(argv, *args, **kwargs)
    limit = time.monotonic() + 120
    while str(argv[-1]).endswith("poster.jpg") and not go_on.exists() and time.monotonic() < limit:
        time.sleep(0.01)
    return done

media.run = hold
sys.exit(cli.entrypoint())
"""


class SweepTests(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; the cleanup is done through addCleanup.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.root = self.project / "brolls"
        self.previews, self.clips = self.root / "previews", self.root / "clips"
        self.sources = self.project / ".getbrolls-sources"
        for folder in (self.previews, self.clips, self.sources):
            folder.mkdir(parents=True)

    def folder(self, path, *names):
        path.mkdir(parents=True)
        for name in names:
            (path / name).write_bytes(b"x")
        return path

    def file(self, path):
        path.write_bytes(b"x")
        return path

    def test_the_leftovers_of_every_version_go_away(self):
        gone = [
            self.folder(self.previews / (effects.WORK_PREFIX + "a1b2c3d4"), "poster.jpg", "anything"),
            self.folder(self.previews / "tmpa1b2c3d4", "poster.jpg", "sheet.jpg", "preview.gif", "title.txt"),
            self.folder(self.previews / "tmp_b2c3d4e", "scan.jpg"),
            self.folder(self.previews / "tmpempty_00"),
            self.file(self.previews / "download-0123456789abcdef.part"),
            self.file(self.previews / "0123456789abcdef-ref.part"),
            self.folder(self.sources / "tmpa1b2c3d4", "source.mp4", "source.mp4.part"),
            self.folder(self.sources / ("plugin-demo-" + "0" * 32) / "inner", "video.mp4").parent,
            self.folder(self.clips / "tmpa1b2c3d4", CLIP + ".staged.jpg"),
            self.file(self.clips / (CLIP + ".staged.part.mp4")),
            self.file(self.clips / (CLIP + ".staged.mp4")),
        ]
        unfinished.sweep(self.root)
        self.assertEqual([], [path.name for path in gone if path.exists()])

    def test_what_belongs_to_the_person_or_to_the_project_stays(self):
        kept = [
            self.folder(self.previews / "tmp_backups", "my notes.txt"),
            self.folder(self.previews / "tmp", "poster.jpg"),
            self.folder(self.previews / "tmpZ1Y2X3W4", "poster.jpg"),
            self.folder(self.clips / "tmp_a_e_gfx", CLIP + ".staged.jpg", "edit.mov"),
            self.folder(self.clips / "extras"),
            self.file(self.previews / (CLIP + "-0a1b2c3d-poster.jpg")),
            self.file(self.previews / "tmpa1b2c3d4"),
            self.file(self.clips / (CLIP + ".mp4")),
            self.file(self.clips / "my take.staged.mp4"),
            self.file(self.sources / "index.json"),
            self.file(self.sources / ("0123456789abcdef-" + "0" * 64 + ".mp4")),
        ]
        unfinished.sweep(self.root)
        self.assertEqual([], [path.name for path in kept if not path.exists()])

    def test_a_folder_without_a_lock_loses_only_what_nobody_touched_for_a_day(self):
        folder = self.project / "sources"
        old, new = (self.folder(folder / (effects.WORK_PREFIX + name), "merged.mp4") for name in ("old", "new"))
        person = self.folder(folder / "tmpa1b2c3d4", "merged.mp4")
        yesterday = time.time() - 25 * 3600
        for path in (old, person):
            os.utime(path, (yesterday, yesterday))
        unfinished.sweep_old(folder)
        self.assertEqual([False, True, True], [path.exists() for path in (old, new, person)])
        unfinished.sweep_old(self.project / "absent")

    @needs_symlink
    def test_a_link_is_not_followed(self):
        outside = self.folder(self.project / "outside" / "tmpa1b2c3d4", "poster.jpg").parent
        (self.previews / "tmpa1b2c3d4").symlink_to(outside / "tmpa1b2c3d4", target_is_directory=True)
        self.sources.rmdir()
        self.sources.symlink_to(outside, target_is_directory=True)
        unfinished.sweep(self.root)
        self.assertEqual(["poster.jpg"], [path.name for path in (outside / "tmpa1b2c3d4").iterdir()])
        self.assertTrue((self.previews / "tmpa1b2c3d4").is_symlink())

    def test_a_project_without_these_folders_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as empty:
            unfinished.sweep(Path(empty) / "brolls")
            self.assertEqual([], list(Path(empty).iterdir()))


@skip_unless_ffmpeg
class KilledPreviewTests(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; `enterContext` cleans up.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))  # pylint: disable=consider-using-with
        self.project, self.go_on, video = root / "project", root / "go_on", root / "a.mp4"
        synth_video(video, size="320x180", duration=9, rate=25)
        self.ident = run_cli("resolve", "--file", video, project=self.project)["id"]
        self.previews = self.project / "brolls" / "previews"

    @contextlib.contextmanager
    def preview_in_the_middle(self):
        """A `preview` of 0 to 9 s that made its first picture and goes on only when `go_on` exists."""
        asked = ["preview", "--candidate", self.ident, "--start", "0", "--end", "9", "--project", str(self.project)]
        env = os.environ if WHEEL_MODE else {**os.environ, "PYTHONPATH": str(ROOT / "scripts")}
        python = [CLI_ARGV[0], "-P"] if WHEEL_MODE else [CLI_ARGV[0]]
        held = [*python, "-c", HELD_CLI, str(self.go_on), *asked]
        with subprocess.Popen(held, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as running:
            try:
                limit = time.monotonic() + 60
                while not list(self.previews.glob("*/poster.jpg")) and time.monotonic() < limit:
                    self.assertIsNone(running.poll(), "the preview ended before its first picture")
                    time.sleep(0.01)
                yield running
            finally:
                self.go_on.touch()

    def folders(self):
        return [path.name for path in self.previews.iterdir() if path.is_dir()]

    def test_the_next_preview_cleans_what_a_killed_one_left(self):
        with self.preview_in_the_middle() as running:
            running.kill()
            running.communicate(timeout=60)
        left = self.folders()
        self.assertEqual(1, len(left))

        self.assertTrue(run_cli("status", project=self.project))
        self.assertEqual(left, self.folders())
        run_cli("preview", "--candidate", self.ident, "--start", 1, "--end", 2, project=self.project)
        self.assertEqual([], self.folders())

    def test_a_preview_that_is_running_is_not_touched_by_another(self):
        with self.preview_in_the_middle() as running:
            again = ("preview", "--candidate", self.ident, "--start", 1, "--end", 2)
            refused = run_cli(*again, project=self.project, expect=1)
            self.assertEqual("LOCKED", refused["error_code"])
            self.assertEqual(1, len(self.folders()))
            self.go_on.touch()
            out, err = running.communicate(timeout=120)
        self.assertEqual(0, running.returncode, err)
        self.assertEqual(9.0, json.loads(out)["segment"]["end_s"])


if __name__ == "__main__":
    unittest.main()
