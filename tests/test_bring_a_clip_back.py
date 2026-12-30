"""A collected clip that was changed, deleted or moved: one command brings it back, and no edit is lost.

`verify` and `status` name the same step, and the tests run it exactly as it was written, from another folder.
"""

import json
import stat
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli, run_suggested
from _delivery_modes import SYMLINK, delivery_mode
from _media import skip_unless_ffmpeg, synth_image, synth_video
from _symlink import needs_symlink

from getbrolls import delivery
from getbrolls.ledger import digest
from getbrolls.sdk import jsonschema, schemas

EDIT = b"the edit of the person"


def _collected(root, *, photo=False, deliver=False, env=None):
    """A project with one collected clip; returns its id and its item in the manifest."""
    source = root / ("photo.png" if photo else "original.mp4")
    if photo:
        synth_image(source)
    else:
        synth_video(source, duration=3)
    cid = run_cli("resolve", "--file", source, project=root)["id"]
    span = () if photo else ("--start", 0, "--end", 1)
    run_cli("preview", "--candidate", cid, *span, project=root)
    run_cli("approve", "--candidate", cid, "--by", "reviewer", "--statement", "Yes.", project=root)
    run_cli("permit", "--candidate", cid, "--evidence", "Own synthetic material.", project=root)
    run_cli("fetch", "--candidate", cid, project=root)
    if deliver:
        run_cli("deliver", project=root, env=env)
    return cid, _item(root)


def _item(root):
    return json.loads((root / "brolls" / "manifest.json").read_text(encoding="utf-8"))["items"][0]


def _write_over(path, data=EDIT):
    """Save over a file in place (the same inode), as an editor does, giving it write access first."""
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_bytes(data)


def _next_step(root):
    return run_cli("status", project=root)["summary"]


@skip_unless_ffmpeg
class BringAClipBack(unittest.TestCase):
    """`verify` fails, `status` names `fetch` with the id, and `fetch` really brings the clip back."""

    def setUp(self):
        # pylint: disable-next=consider-using-with
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.elsewhere = folder / "elsewhere"
        self.elsewhere.mkdir()
        self.root = folder / "my project"
        self.root.mkdir()

    def clip(self, item):
        return self.root / "brolls" / item["output"]["path"]

    def follow_status(self, env=None):
        """Run the step of `status` until it says that all is done; returns the results by step."""
        results = {}
        for _ in range(5):
            step = _next_step(self.root)["do"]
            if step["step"] == "done":
                return results
            self.assertNotIn(step["step"], results, "status walks in a circle")
            results[step["step"]] = run_suggested(step["command"], self.elsewhere, env)
        raise AssertionError(f"status does not reach the end: {list(results)}")

    def assert_verify_names_the_way_back(self, cid, name):
        error = run_cli("verify", project=self.root, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn(name, error["error"])
        self.assertIn(f"`fetch --candidate {cid}`", error["error"])
        for noise in ("ffprobe", "ffmpeg", "doctor"):
            self.assertNotIn(noise, error["error"])
        self.assertNotIn("run review", error.get("hint", ""))
        return error

    def test_a_changed_clip_comes_back_and_the_edit_is_kept(self):
        cid, item = _collected(self.root)
        clip = self.clip(item)
        _write_over(clip)
        self.assert_verify_names_the_way_back(cid, f"brolls/clips/{clip.name}")
        summary = _next_step(self.root)
        self.assertEqual("fetch", summary["do"]["step"])
        self.assertTrue(summary["do"]["blocking_human"], "the change may be the person's edit")
        self.assertIn(clip.name, summary["next"])
        results = self.follow_status()
        warning = results["fetch"]["warnings"][0]
        self.assertEqual("CLIP_KEPT_ASIDE", warning["code"])
        kept = clip.with_name(clip.stem + "-changed.mp4")
        self.assertIn(kept.name, warning["message"])
        self.assertEqual(EDIT, kept.read_bytes())
        self.assertEqual(_item(self.root)["output"]["sha256"], digest(clip))
        self.assertEqual(1, run_cli("verify", project=self.root)["count"])

    def test_a_second_change_does_not_overwrite_the_first_edit(self):
        _cid, item = _collected(self.root)
        clip = self.clip(item)
        for data in (EDIT, EDIT * 2):
            _write_over(clip, data)
            run_cli("verify", project=self.root, expect=1)
            self.follow_status()
        self.assertEqual(EDIT, clip.with_name(clip.stem + "-changed.mp4").read_bytes())
        self.assertEqual(EDIT * 2, clip.with_name(clip.stem + "-changed-2.mp4").read_bytes())

    def test_a_missing_clip_is_named_before_and_after_verify(self):
        cid, item = _collected(self.root, deliver=True)
        clip = self.clip(item)
        clip.replace(self.elsewhere / clip.name)
        before = _next_step(self.root)["do"]
        self.assertEqual("fetch", before["step"])
        self.assertFalse(before["blocking_human"])
        self.assert_verify_names_the_way_back(cid, f"brolls/clips/{clip.name}")
        self.assertEqual(before["command"], _next_step(self.root)["do"]["command"])
        self.follow_status()
        self.assertEqual(item["output"]["sha256"], digest(clip))

    def test_an_edit_made_in_the_delivery_folder_is_kept_and_the_delivery_is_right_again(self):
        cid, item = _collected(self.root, deliver=True)
        clip, delivered = self.clip(item), self.root / item["delivery"]["path"]
        if item["delivery"]["method"] != "hardlink":
            self.skipTest("this disk does not make hardlinks")
        _write_over(delivered)
        self.assert_verify_names_the_way_back(cid, clip.name)
        results = self.follow_status()
        self.assertEqual(["fetch", "deliver"], list(results))
        self.assertEqual(EDIT, clip.with_name(clip.stem + "-changed.mp4").read_bytes())
        self.assertEqual(_item(self.root)["output"]["sha256"], digest(delivered))

    def test_a_missing_clip_comes_back_from_the_delivery_when_the_source_is_gone(self):
        _cid, item = _collected(self.root, deliver=True)
        clip = self.clip(item)
        clip.replace(self.elsewhere / clip.name)
        (self.root / "original.mp4").replace(self.elsewhere / "original.mp4")
        self.follow_status()
        self.assertEqual(item["output"]["sha256"], digest(clip))
        self.assertFalse(clip.with_name(clip.stem + "-changed.mp4").exists())
        self.assertEqual(1, run_cli("verify", project=self.root)["count"])

    def test_an_independent_copy_in_the_delivery_repairs_a_changed_clip(self):
        copies = {"GB_DELIVERY_COPY": "1"}
        _cid, item = _collected(self.root, deliver=True, env=copies)
        clip = self.clip(item)
        _write_over(clip)
        run_cli("verify", project=self.root, expect=1, env=copies)
        (self.root / "original.mp4").replace(self.elsewhere / "original.mp4")
        self.follow_status(copies)
        self.assertEqual(item["output"]["sha256"], digest(clip))
        self.assertEqual(EDIT, clip.with_name(clip.stem + "-changed.mp4").read_bytes())
        # Still two files: what the person edits in `entrega/` never reaches the clip.
        self.assertFalse(clip.samefile(self.root / item["delivery"]["path"]))

    def test_a_changed_photo_comes_back(self):
        cid, item = _collected(self.root, photo=True)
        clip = self.clip(item)
        _write_over(clip)
        self.assert_verify_names_the_way_back(cid, clip.name)
        self.follow_status()
        self.assertEqual(item["output"]["sha256"], digest(clip))
        self.assertEqual(EDIT, clip.with_name(clip.stem + "-changed.png").read_bytes())

    def test_a_folder_or_a_link_in_the_place_of_the_clip_is_moved_aside_too(self):
        cid, item = _collected(self.root)
        clip = self.clip(item)
        clip.replace(self.elsewhere / clip.name)
        clip.mkdir()
        (clip / "note.txt").write_bytes(EDIT)
        self.assert_verify_names_the_way_back(cid, clip.name)
        self.follow_status()
        self.assertEqual(item["output"]["sha256"], digest(clip))
        self.assertEqual(EDIT, (clip.with_name(clip.stem + "-changed.mp4") / "note.txt").read_bytes())
        target = self.elsewhere / "target.mp4"
        target.write_bytes(EDIT)
        for gone in (False, True):
            with self.subTest(target_gone=gone):
                clip.replace(self.elsewhere / f"collected-{gone}.mp4")
                try:
                    clip.symlink_to(target)
                except OSError:
                    self.skipTest("this account cannot create a symbolic link")
                if gone:
                    target.replace(self.elsewhere / "moved.mp4")
                self.assert_verify_names_the_way_back(cid, clip.name)
                self.follow_status()
                self.assertFalse(clip.is_symlink())
                self.assertEqual(item["output"]["sha256"], digest(clip))
        self.assertEqual(EDIT, (self.elsewhere / "moved.mp4").read_bytes())

    def test_the_original_put_back_only_needs_verify(self):
        _cid, item = _collected(self.root)
        clip = self.clip(item)
        original = clip.read_bytes()
        _write_over(clip)
        run_cli("verify", project=self.root, expect=1)
        _write_over(clip, original)
        self.assertEqual("verify", _next_step(self.root)["do"]["step"])
        refused = run_cli("fetch", "--candidate", item["id"], project=self.root, expect=1)
        self.assertIn("was not overwritten", refused["error"])
        self.assertEqual(["verify"], list(self.follow_status()))

    def test_a_change_that_verify_did_not_report_yet_is_never_moved(self):
        cid, item = _collected(self.root)
        clip = self.clip(item)
        _write_over(clip)
        refused = run_cli("fetch", "--candidate", cid, project=self.root, expect=1)
        self.assertIn("Run `verify`", refused["error"])
        self.assertEqual(EDIT, clip.read_bytes())

    def test_a_failed_collection_leaves_the_changed_file_where_it_was(self):
        cid, item = _collected(self.root)
        clip = self.clip(item)
        _write_over(clip)
        run_cli("verify", project=self.root, expect=1)
        (self.root / "original.mp4").replace(self.elsewhere / "original.mp4")
        run_cli("fetch", "--candidate", cid, project=self.root, expect=1)
        self.assertEqual(EDIT, clip.read_bytes())
        self.assertEqual([clip.name], [path.name for path in clip.parent.iterdir()])

    def of_another_file(self):
        """A project whose record has another photo than the approved one, as versions up to 2.6.5 could leave it.

        Returns the id, the place of the photo and the bytes of the other file."""
        cid, item = _collected(self.root, photo=True)
        clip = self.clip(item)
        synth_image(self.elsewhere / "other.png", "blue")
        other = (self.elsewhere / "other.png").read_bytes()
        _write_over(clip, other)
        path = self.root / "brolls" / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["items"][0]["output"]["sha256"] = digest(clip)
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return cid, clip, other

    def assert_the_approved_photo_is_collected(self, clip, other):
        self.assertEqual((self.root / "photo.png").read_bytes(), clip.read_bytes())
        self.assertEqual(other, clip.with_name(clip.stem + "-changed.png").read_bytes())

    def test_the_steps_of_status_collect_and_deliver_the_approved_photo(self):
        cid, clip, other = self.of_another_file()
        skipped = run_cli("deliver", project=self.root)["skipped"]
        self.assertEqual([cid], [row["id"] for row in skipped])
        summary = _next_step(self.root)
        self.assertEqual("fetch", summary["do"]["step"])
        self.assertIn(f"{clip.name}` is not the one that was approved", summary["next"])
        self.assertIn("is not the one that you approved", summary["do"]["for_human"])
        self.assertFalse(summary["do"]["blocking_human"], "it is not a file of the person")
        results = self.follow_status()
        self.assertEqual(["fetch", "deliver"], list(results))
        self.assertIn("another file that the source gave", results["fetch"]["warnings"][0]["message"])
        self.assert_the_approved_photo_is_collected(clip, other)
        self.assertEqual([], run_cli("deliver", project=self.root)["skipped"])

    def test_the_other_photo_does_not_come_back_after_a_rejection(self):
        cid, clip, other = self.of_another_file()
        run_cli("reject", "--candidate", cid, "--reason", "Let me look again.", project=self.root)
        run_cli("approve", "--candidate", cid, "--by", "reviewer", "--statement", "Yes.", project=self.root)
        run_cli("fetch", "--candidate", cid, project=self.root)
        self.assert_the_approved_photo_is_collected(clip, other)

    def test_a_copy_of_the_other_photo_in_the_delivery_is_not_used(self):
        cid, clip, other = self.of_another_file()
        path = self.root / "brolls" / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        delivered = self.root / "entrega" / "01-photo" / f"01-photo{clip.suffix}"
        delivered.parent.mkdir(parents=True)
        delivered.write_bytes(other)
        relative = delivered.relative_to(self.root).as_posix()
        manifest["items"][0]["delivery"] = {"path": relative, "method": "copy", "sha256": digest(delivered)}
        path.write_text(json.dumps(manifest), encoding="utf-8")
        run_cli("fetch", "--candidate", cid, project=self.root)
        self.assert_the_approved_photo_is_collected(clip, other)


@skip_unless_ffmpeg
class DeliverAfterANewCollection(unittest.TestCase):
    """A clip collected again after the delivery is not "organized in entrega/" yet."""

    def test_a_new_range_asks_for_a_new_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cid, item = _collected(root, deliver=True)
            self.assertEqual("done", _next_step(root)["do"]["step"])
            run_cli("preview", "--candidate", cid, "--start", 1, "--end", 2, project=root)
            run_cli("approve", "--candidate", cid, "--by", "reviewer", "--statement", "Yes.", project=root)
            run_cli("fetch", "--candidate", cid, project=root)
            waiting = _item(root)
            self.assertIsNone(waiting["delivery"]["method"])
            self.assertEqual(item["delivery"]["method"], waiting["delivery"]["last_method"])
            self.assertEqual([], jsonschema.errors(waiting, schemas.load("candidate")))
            self.assertEqual("deliver", _next_step(root)["do"]["step"])
            run_cli("deliver", project=root)
            self.assertNotIn("last_method", _item(root)["delivery"])
            self.assertEqual("done", _next_step(root)["do"]["step"])
            self.assertEqual(_item(root)["output"]["sha256"], digest(root / item["delivery"]["path"]))

    @needs_symlink
    def test_a_link_follows_the_clip_that_is_collected_again(self):
        """Another version of FFmpeg gives other bytes to the same cut: the link of `deliver` leads to them."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cid, item = _collected(root)
            clip = root / "brolls" / item["output"]["path"]
            _write_over(clip, b"the same cut, by another version of FFmpeg")
            path = root / "brolls" / "manifest.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["items"][0]["output"]["sha256"] = digest(clip)
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with delivery_mode(SYMLINK):
                delivery.build_delivery(root)
            link = root / _item(root)["delivery"]["path"]
            self.assertTrue(link.is_symlink())
            _write_over(clip)
            run_cli("verify", project=root, expect=1)
            run_cli("fetch", "--candidate", cid, project=root)
            self.assertEqual(digest(link), _item(root)["delivery"]["sha256"])
            run_cli("preview", "--candidate", cid, "--start", 1, "--end", 2, project=root)
            run_cli("approve", "--candidate", cid, "--by", "reviewer", "--statement", "Yes.", project=root)
            run_cli("fetch", "--candidate", cid, project=root)
            self.assertEqual([], jsonschema.errors(_item(root), schemas.load("candidate")))
            run_cli("deliver", project=root)
            self.assertEqual("done", _next_step(root)["do"]["step"])
            self.assertEqual(_item(root)["output"]["sha256"], digest(link))


if __name__ == "__main__":
    unittest.main()
