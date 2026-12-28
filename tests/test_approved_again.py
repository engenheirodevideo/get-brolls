"""A shot that was collected, rejected and approved again goes to the delivery like any other."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_image, synth_video
from _paths import suggested_argv
from test_review_loop import exported, save_review

from getbrolls import acquisition, cli
from getbrolls.ledger import Ledger, digest
from getbrolls.models import candidate


@skip_unless_ffmpeg
class ApprovedAgainTests(unittest.TestCase):
    """The real commands, in a project created by `init` (clips in `broll/`)."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gb-media-")  # pylint: disable=consider-using-with
        cls.addClassCleanup(folder.cleanup)
        cls.media = {name: Path(folder.name) / f"own{name[5:]}.mp4" for name in ("video", "video-2")}
        cls.media["image"] = Path(folder.name) / "own.png"
        synth_video(cls.media["video"], duration=4)
        synth_video(cls.media["video-2"], duration=3)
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

    def test_the_clip_of_another_source_file_is_not_used_again(self):
        """The bytes of the clip are intact, but the approval that covers the shot now is of another file."""
        ident, clip = self.collected()
        old = digest(clip)
        self.reject_in_the_chat(ident)
        ledger = Ledger(self.project)
        other = self.media["video-2"]
        ledger.get(ident).update(local_path=str(other), local_sha256=digest(other))
        ledger.save("fixture", ledger.get(ident))
        self.approve(ident)
        self.follow_status("fetch", "deliver")
        new = self.item(ident)["output"]
        self.assertNotEqual(old, new["sha256"])
        self.assertEqual(new["sha256"], digest(self.project / self.item(ident)["delivery"]["path"]))
        self.assertEqual(old, digest(clip.with_name(clip.stem + "-changed.mp4")))

    def remote(self):
        """The id of a shot of a source on the internet, with no working file yet."""
        ledger = Ledger(self.project)
        c = ledger.add(candidate("nasa", "a", "Launch", "https://example.org/a.mp4"))
        c["creator"]["name"] = "creator"
        c["acquisition"] = {"status": "available", "method": "https", "evidence": []}
        ledger.save("fixture", c)
        return c["id"]

    def preview_of(self, ident, name, *args):
        """`preview` of 0 to 2 s when the source gives the video `name`."""

        def prepare(_ledger, c, start, _end, **_options):
            c.update(local_path=str(self.media[name]), local_sha256=digest(self.media[name]), local_start_s=start)
            c["media"].update(width=320, height=240, fps=24)

        with patch.object(acquisition, "prepare_source", prepare):
            self.run_cli("preview", "--candidate", ident, "--start", "0", "--end", "2", *args)

    def test_a_new_preview_of_another_file_forgets_the_clip_of_the_first(self):
        """The source gave other bytes for the same address and range: the old clip stays, and it is not delivered."""
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                self.setUp()
                ident = self.remote()
                self.preview_of(ident, "video")
                self.approve(ident)
                self.run_cli("permit", "--candidate", ident, "--evidence", "Own test material")
                self.run_cli("fetch", "--candidate", ident)
                first, clip = self.item(ident)["output"], self.clip(ident)
                if rejected:
                    self.reject_in_the_chat(ident)
                self.preview_of(ident, "video-2")
                self.assertEqual((None, None), tuple(self.item(ident)["output"][key] for key in ("path", "sha256")))
                self.approve(ident)
                self.follow_status("fetch", "deliver")
                new = self.item(ident)["output"]
                self.assertNotEqual((first["path"], first["sha256"]), (new["path"], new["sha256"]))
                self.assertEqual(new["sha256"], digest(self.project / self.item(ident)["delivery"]["path"]))
                self.assertEqual(first["sha256"], digest(clip))
                self.assertEqual(1, len(self.run_cli("verify")["verified"]))

    def test_the_size_and_length_of_a_clip_leave_the_record_with_it(self):
        """A new range or another file: the record has no clip, and says nothing about one."""
        for change in ("another range", "another file"):
            with self.subTest(change=change):
                self.setUp()
                ident = self.remote()
                self.preview_of(ident, "video")
                self.approve(ident)
                self.run_cli("permit", "--candidate", ident, "--evidence", "Own test material")
                self.run_cli("fetch", "--candidate", ident)
                self.assertEqual(2, round(self.item(ident)["output_media"]["duration_s"]))
                if change == "another file":
                    self.preview_of(ident, "video-2")
                else:
                    self.run_cli("preview", "--candidate", ident, "--start", "0", "--end", "1", "--reference-only")
                self.assertEqual((None, None), tuple(self.item(ident)["output"][key] for key in ("path", "sha256")))
                self.assertNotIn("output_media", self.item(ident))

    def test_a_rejected_clip_keeps_its_size_and_length_while_it_can_come_back(self):
        ident, _ = self.collected()
        before = self.item(ident)["output_media"]
        self.reject_in_the_chat(ident)
        self.approve(ident)
        self.run_cli("fetch", "--candidate", ident)
        self.assertEqual(before, self.item(ident)["output_media"])

    def test_a_new_line_for_the_same_file_keeps_the_clip(self):
        ident = self.remote()
        self.preview_of(ident, "video")
        self.approve(ident)
        self.run_cli("permit", "--candidate", ident, "--evidence", "Own test material")
        self.run_cli("fetch", "--candidate", ident)
        before = self.item(ident)["output"]
        self.preview_of(ident, "video", "--narration", "New line")
        self.assertEqual("pending", self.item(ident)["approval"]["status"])
        self.approve(ident)
        self.follow_status("deliver")
        self.assertEqual(before, self.item(ident)["output"])


if __name__ == "__main__":
    unittest.main()
