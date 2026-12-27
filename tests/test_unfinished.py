"""A killed `preview`, `inspect` or `fetch` leaves its temporary folder; the next one deletes it, and nothing else."""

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
from _paths import CLI_ARGV
from _symlink import needs_symlink

from getbrolls import effects, unfinished

CLIP = "0123456789abcdef-r1"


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
    def test_the_next_preview_cleans_what_a_killed_one_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, video = Path(tmp) / "project", Path(tmp) / "a.mp4"
            synth_video(video, size="1280x720", duration=9, rate=25)
            ident = run_cli("resolve", "--file", video, project=project)["id"]
            asked = [
                *CLI_ARGV,
                "preview",
                "--candidate",
                ident,
                "--start",
                "0",
                "--end",
                "9",
                "--project",
                str(project),
            ]
            previews = project / "brolls" / "previews"
            with subprocess.Popen(asked, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as running:
                limit = time.monotonic() + 60
                while not list(previews.glob("*/poster.jpg")) and time.monotonic() < limit:
                    self.assertIsNone(running.poll(), "the preview ended before it could be stopped")
                    time.sleep(0.01)
                running.kill()
            left = [path.name for path in previews.iterdir() if path.is_dir()]
            self.assertEqual(1, len(left))

            busy = run_cli("status", project=project)
            self.assertTrue(busy)
            self.assertEqual(left, [path.name for path in previews.iterdir() if path.is_dir()])
            run_cli("preview", "--candidate", ident, "--start", 1, "--end", 2, project=project)
            self.assertEqual([], [path.name for path in previews.iterdir() if path.is_dir()])

    def test_a_preview_that_is_running_is_not_touched_by_another(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, video = Path(tmp) / "project", Path(tmp) / "a.mp4"
            synth_video(video, size="1280x720", duration=9, rate=25)
            ident = run_cli("resolve", "--file", video, project=project)["id"]
            asked = [
                *CLI_ARGV,
                "preview",
                "--candidate",
                ident,
                "--start",
                "0",
                "--end",
                "9",
                "--project",
                str(project),
            ]
            previews = project / "brolls" / "previews"
            with subprocess.Popen(asked, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as running:
                limit = time.monotonic() + 60
                while not list(previews.glob("*/poster.jpg")) and time.monotonic() < limit:
                    self.assertIsNone(running.poll(), "the preview ended before the second one")
                    time.sleep(0.01)
                refused = run_cli("preview", "--candidate", ident, "--start", 1, "--end", 2, project=project, expect=1)
                self.assertEqual("LOCKED", refused["error_code"])
                out, err = running.communicate(timeout=120)
            self.assertEqual(0, running.returncode, err)
            self.assertEqual(9.0, json.loads(out)["segment"]["end_s"])


if __name__ == "__main__":
    unittest.main()
