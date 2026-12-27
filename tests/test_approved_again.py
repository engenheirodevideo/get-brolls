"""A shot that was collected, rejected and approved again goes to the delivery like any other."""

import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_image, synth_video
from _paths import suggested_argv
from test_review_loop import exported, save_review

from getbrolls import cli
from getbrolls.ledger import Ledger, digest


@skip_unless_ffmpeg
class ApprovedAgainTests(unittest.TestCase):
    """The real commands, in a project created by `init` (clips in `broll/`)."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gb-media-")  # pylint: disable=consider-using-with
        cls.addClassCleanup(folder.cleanup)
        cls.media = {"video": Path(folder.name) / "own.mp4", "image": Path(folder.name) / "own.png"}
        synth_video(cls.media["video"], duration=4)
        synth_image(cls.media["image"])

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="gb again ")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.project = Path(folder).resolve() / "video"
        self.run_cli("init")

    def run_cli(self, *args):
        return cli.main([*args, "--project", str(self.project)])

    def item(self, ident):
        return Ledger(self.project).get(ident)

    def approve(self, ident):
        self.run_cli("approve", "--candidate", ident, "--by", "reviewer", "--statement", "yes, use it")

    def collected(self, kind="video"):
        """The id and the clip of a shot of this kind, already collected."""
        ident = self.run_cli("resolve", "--file", str(self.media[kind]))["id"]
        self.run_cli("preview", "--candidate", ident, *(("--start", "0", "--end", "2") if kind == "video" else ()))
        self.approve(ident)
        self.run_cli("permit", "--candidate", ident, "--evidence", "Own test material")
        self.run_cli("fetch", "--candidate", ident)
        return ident, self.clip(ident)

    def clip(self, ident):
        return self.project / "broll" / Path(self.item(ident)["output"]["path"]).name

    def reject_in_the_chat(self, ident):
        self.run_cli("reject", "--candidate", ident, "--reason", "not now")

    def reject_on_the_page(self, ident):
        self.run_cli("review")
        ledger = Ledger(self.project)
        payload = exported(ledger, "pending")
        next(item for item in payload["items"] if item["id"] == ident)["state"] = "rejected"
        self.run_cli("import-review", "--file", str(save_review(ledger, payload)), "--by", "reviewer")

    def follow_status(self, *steps):
        """Run what `status` says to do, step by step, until there is nothing else to do."""
        for step in steps:
            do = self.run_cli("status")["summary"]["do"]
            self.assertEqual(step, do["step"], do)
            cli.main(suggested_argv(do["command"]))
        self.assertIsNone(self.run_cli("status")["summary"]["do"]["command"])

    def test_the_intact_clip_is_used_again_and_delivered(self):
        for kind in ("video", "image"):
            for reject in (self.reject_in_the_chat, self.reject_on_the_page):
                with self.subTest(kind=kind, reject=reject.__name__):
                    self.setUp()
                    ident, clip = self.collected(kind)
                    before, recorded = clip.stat(), self.item(ident)["output"]
                    reject(ident)
                    self.assertEqual((None, False), tuple(self.item(ident)["output"][k] for k in ("path", "verified")))
                    self.approve(ident)
                    # Neither the original nor the source is needed: the clip is already in the project.
                    ledger = Ledger(self.project)
                    ledger.get(ident)["local_path"] = str(self.project / "moved away")
                    ledger.save("fixture", ledger.get(ident))
                    self.follow_status("fetch", "deliver")
                    self.assertEqual(recorded, self.item(ident)["output"])
                    self.assertEqual((before.st_ino, before.st_mtime_ns), (clip.stat().st_ino, clip.stat().st_mtime_ns))
                    self.assertEqual("verified", self.item(ident)["state"])
                    self.assertEqual(["Own test material"], self.item(ident)["rights"]["evidence"])
                    delivered = self.project / self.item(ident)["delivery"]["path"]
                    self.assertEqual(digest(clip), digest(delivered))
                    self.assertEqual(1, len(self.run_cli("verify")["verified"]))

    def test_a_file_changed_after_the_rejection_is_kept_and_not_used(self):
        for kind in ("video", "image"):
            with self.subTest(kind=kind):
                self.setUp()
                ident, clip = self.collected(kind)
                recorded = digest(clip)
                self.reject_in_the_chat(ident)
                clip.write_bytes(b"an edit of the person")
                self.approve(ident)
                done = self.run_cli("fetch", "--candidate", ident)
                self.assertEqual(
                    ["CLIP_KEPT_ASIDE"], [row["code"] for row in done["warnings"] if isinstance(row, dict)]
                )
                kept = clip.with_name(clip.stem + "-changed" + clip.suffix)
                self.assertEqual(b"an edit of the person", kept.read_bytes())
                self.assertEqual(digest(clip), self.item(ident)["output"]["sha256"])
                if kind == "image":
                    self.assertEqual(recorded, digest(clip))
                self.assertEqual(1, len(self.run_cli("verify")["verified"]))

    def test_a_rejection_of_an_older_version_is_collected_again(self):
        """That record has no sha256: nothing proves which clip the file is."""
        ident, clip = self.collected()
        self.run_cli("deliver")
        self.reject_in_the_chat(ident)
        ledger = Ledger(self.project)
        ledger.get(ident)["output"]["sha256"] = None
        ledger.save("fixture", ledger.get(ident))
        self.approve(ident)
        first = clip.read_bytes()
        self.follow_status("fetch", "deliver")
        self.assertEqual(first, clip.with_name(clip.stem + "-changed.mp4").read_bytes())
        delivered = self.project / self.item(ident)["delivery"]["path"]
        self.assertEqual(digest(clip), digest(delivered))
        self.assertEqual(1, len(self.run_cli("verify")["verified"]))

    def test_a_second_changed_file_does_not_replace_the_first(self):
        ident, clip = self.collected("image")
        for number, name in enumerate(("-changed", "-changed-2", "-changed-3")):
            self.reject_in_the_chat(ident)
            clip.write_bytes(b"edit %d" % number)
            self.approve(ident)
            self.run_cli("fetch", "--candidate", ident)
            self.assertEqual(b"edit %d" % number, clip.with_name(clip.stem + name + clip.suffix).read_bytes())

    def test_two_rejections_in_a_row_still_know_the_clip(self):
        ident, clip = self.collected()
        self.reject_in_the_chat(ident)
        self.reject_on_the_page(ident)
        self.reject_in_the_chat(ident)
        self.approve(ident)
        before = clip.stat().st_mtime_ns
        self.run_cli("fetch", "--candidate", ident)
        self.assertEqual(before, clip.stat().st_mtime_ns)

    def test_a_collected_shot_is_still_refused(self):
        """Only a rejection takes the clip out of the record; a plain second `fetch` says that it is there."""
        ident, _ = self.collected()
        with self.assertRaisesRegex(cli.OperationError, "already collected"):
            self.run_cli("fetch", "--candidate", ident)

    def test_the_clip_in_the_old_folder_is_used_again(self):
        """A project with clips from before `broll/`: the file stays in `brolls/clips/`."""
        ident, clip = self.collected()
        old = self.project / "brolls" / "clips" / clip.name
        old.parent.mkdir()
        clip.rename(old)
        self.reject_in_the_chat(ident)
        self.approve(ident)
        self.follow_status("fetch", "deliver")
        with self.assertRaisesRegex(cli.OperationError, "already collected"):
            self.run_cli("fetch", "--candidate", ident)
        self.assertFalse(clip.exists())
        self.assertEqual(1, len(self.run_cli("verify")["verified"]))


if __name__ == "__main__":
    unittest.main()
