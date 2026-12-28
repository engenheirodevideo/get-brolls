"""The planned file of `entrega/` that already exists: new revision, contact sheet and frozen link.

The name in `entrega/` does not change between revisions of the same item. What is there gives
way to the new one only when it is still ours (a clip of `brolls/` by inode or by bytes, the contact
sheet that `deliver` left) and lives inside the real `entrega/`; removing a hardlink, there or
in the sweep, never unlocks the clip of `brolls/`; and what cannot be removed becomes a conflict of
the item, without aborting the delivery.
"""

import contextlib
import os
import stat as stat_module
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _symlink import needs_symlink
from test_delivery_safety import (
    _brief_with_target,
    _change_item,
    _force_rmtree,
    _symlinks_available,
    _two_delivered,
    fetched,
    project,
)

from getbrolls import delivery
from getbrolls.commands import mark_rejected
from getbrolls.ledger import digest


def _new_revision(tmp, clip="clips/a.mp4"):
    """`fetch` of another cut of the same item: a new `-r2` in `clips/`, the old one stays on disk."""
    new = Path(tmp) / "brolls" / "clips" / "a-r2.mp4"
    new.write_bytes(b"bytes of revision 2")
    _change_item(tmp, clip, lambda c: c["output"].update(path="clips/a-r2.mp4", sha256=digest(new)))
    return new


class SamePathKnowsEveryRevision(unittest.TestCase):
    """The name in `entrega/` does not change between revisions of the same item, in the same beat.

    After a new cut, the planned file is still the link (or the untouched copy) of the old
    clip, which stays in `brolls/`: it gives way to the new revision instead of becoming
    "it looks like your edit". The contact sheet, which `preview` writes again at the same path with
    a new inode, is replaced too. Only a copy that the person edited is still a conflict.
    """

    def test_a_new_revision_replaces_the_untouched_file_in_the_same_beat(self):
        for env in ({}, {"GB_DELIVERY_COPY": "1"}):
            with self.subTest(env=env), tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
                delivered = _two_delivered(tmp)
                old = Path(tmp) / "brolls" / "clips" / "a.mp4"
                old_mode = stat_module.S_IMODE(old.stat().st_mode)
                new = _new_revision(tmp)
                media = next(path for path in delivered.values() if path.read_bytes() == old.read_bytes())
                dry = delivery.build_delivery(tmp, dry_run=True)
                self.assertNotIn("conflicts", dry)
                report = delivery.build_delivery(tmp)
                item = next(i for i in report["items"] if Path(tmp, i["path"]) == media)
                self.assertEqual(b"bytes of revision 2", media.read_bytes())
                self.assertEqual("copy" if env else "hardlink", item["method"])
                self.assertEqual([], report["kept"])
                # The old clip stays in brolls/, with the same content and the same mode.
                self.assertEqual(b"content of clips/a.mp4", old.read_bytes())
                self.assertEqual(old_mode, stat_module.S_IMODE(old.stat().st_mode))
                self.assertTrue(new.is_file())

    def test_an_edited_copy_in_the_same_beat_still_conflicts_after_a_new_revision(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            delivered = _two_delivered(tmp)
            media = next(path for path in delivered.values() if path.read_bytes() == b"content of clips/a.mp4")
            media.write_bytes(b"MY EDITED CUT")
            _new_revision(tmp)
            dry = delivery.build_delivery(tmp, dry_run=True)
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertIn("it looks like your edit", str(caught.exception))
            self.assertEqual([str(caught.exception)], dry["conflicts"])
            self.assertEqual(b"MY EDITED CUT", media.read_bytes())

    def test_a_contact_sheet_regenerated_in_place_is_replaced_in_the_same_beat(self):
        with tempfile.TemporaryDirectory() as tmp:
            delivered = _two_delivered(tmp)
            sheets = sorted(path.parent / "contact-sheet.jpg" for path in delivered.values())
            staged = Path(tmp) / "brolls" / "previews" / "stage.jpg"
            staged.write_bytes(b"rewritten sheet")
            staged.replace(Path(tmp) / "brolls" / "previews" / "a.jpg")
            self.assertNotIn("conflicts", delivery.build_delivery(tmp, dry_run=True))
            report = delivery.build_delivery(tmp)
            self.assertEqual(2, len(report["items"]))
            self.assertIn(b"rewritten sheet", [sheet.read_bytes() for sheet in sheets])


def _regenerate_preview(tmp, name="a.jpg"):
    """`preview` writes the contact sheet again at the same path, with a new inode."""
    staged = Path(tmp) / "brolls" / "previews" / "stage.jpg"
    staged.write_bytes(b"rewritten sheet")
    staged.replace(Path(tmp) / "brolls" / "previews" / name)


class EditedContactSheetIsKept(unittest.TestCase):
    """The contact sheet that `deliver` left gives way to the new one; what the person edited stays and is a conflict.

    The manifest keeps the sha256 of the delivered sheet: only a file that still has those bytes
    is the old preview. With `GB_DELIVERY_COPY=1` the sheet is a copy, and `COPY_NOTE` promises that
    `deliver` does not touch an edited copy.
    """

    def _sheet_of_a(self, delivered):
        media = next(path for path in delivered.values() if path.read_bytes() == b"content of clips/a.mp4")
        return media.parent / "contact-sheet.jpg"

    def _refused(self, tmp, sheet):
        dry = delivery.build_delivery(tmp, dry_run=True)
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(tmp)
        msg = str(caught.exception)
        self.assertIn("it looks like your edit", msg)
        self.assertIn(sheet.relative_to(Path(tmp) / "entrega").as_posix(), msg)
        self.assertEqual([msg], dry["conflicts"])
        return msg

    def test_an_edited_sheet_copy_is_a_conflict_and_survives(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            sheet = self._sheet_of_a(_two_delivered(tmp))
            self.assertEqual(1, sheet.stat().st_nlink)
            sheet.write_bytes(b"NOTES FROM THE PERSON")
            self._refused(tmp, sheet)
            self.assertEqual(b"NOTES FROM THE PERSON", sheet.read_bytes())
            # Not even a preview written again later overwrites the edit.
            _regenerate_preview(tmp)
            self._refused(tmp, sheet)
            self.assertEqual(b"NOTES FROM THE PERSON", sheet.read_bytes())

    def test_an_edit_saved_over_the_hardlinked_sheet_is_a_conflict_and_survives(self):
        with tempfile.TemporaryDirectory() as tmp:
            sheet = self._sheet_of_a(_two_delivered(tmp))
            # The editor saves to a temporary file and swaps it into the name: the hardlink with the preview is gone.
            saved = sheet.with_name("saving.tmp")
            saved.write_bytes(b"NOTES FROM THE PERSON")
            saved.replace(sheet)
            self._refused(tmp, sheet)
            self.assertEqual(b"NOTES FROM THE PERSON", sheet.read_bytes())

    def test_a_regenerated_preview_replaces_the_sheet_copy_deliver_left(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            sheet = self._sheet_of_a(_two_delivered(tmp))
            _regenerate_preview(tmp)
            self.assertNotIn("conflicts", delivery.build_delivery(tmp, dry_run=True))
            report = delivery.build_delivery(tmp)
            self.assertEqual(2, len(report["items"]))
            self.assertEqual(b"rewritten sheet", sheet.read_bytes())
            # The record follows the new sheet: the next preview written again passes too.
            _regenerate_preview(tmp)
            delivery.build_delivery(tmp)
            self.assertEqual(b"rewritten sheet", sheet.read_bytes())

    def test_a_sheet_delivered_without_its_digest_on_record_still_conflicts(self):
        """A delivery from an earlier version kept no sha256: with no proof that it is the old preview, it stays."""
        with tempfile.TemporaryDirectory() as tmp:
            sheet = self._sheet_of_a(_two_delivered(tmp))
            _change_item(tmp, "clips/a.mp4", lambda c: c["delivery"].pop("sheet_sha256"))
            _regenerate_preview(tmp)
            self._refused(tmp, sheet)
            self.assertEqual(b"content of previews/a.jpg", sheet.read_bytes())


class UnlinkKeepsTheClipFrozen(unittest.TestCase):
    """Removing the name of a frozen clip from `entrega/` never leaves the clip of `brolls/` unlocked.

    On Windows the `unlink` of a read-only file fails, and the thaw makes the shared inode
    writable again; if the `unlink` fails again (the editor holds the file open) or a
    Ctrl+C lands in the middle, the mode of the clip still comes back.
    """

    def _linked(self, tmp):
        clip = Path(tmp) / "clip.mp4"
        clip.write_bytes(b"bytes of the clip")
        name = Path(tmp) / "delivered.mp4"
        os.link(clip, name)
        clip.chmod(0o444)
        return clip, name

    def _unlink(self, name, fail):
        """Replaces `Path.unlink` with one that calls `fail(attempt)` for `name`."""
        real_unlink = Path.unlink
        tries = []

        def unlink(path, missing_ok=False):
            if path == name:
                tries.append(path)
                fail(len(tries))
            return real_unlink(path, missing_ok=missing_ok)

        return patch.object(Path, "unlink", unlink), tries

    def test_an_unlink_that_fails_again_after_the_thaw_puts_the_mode_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip, name = self._linked(tmp)

            def locked(_try):
                raise PermissionError(13, "The file is in use", str(name))

            patched, tries = self._unlink(name, locked)
            with patched, self.assertRaises(PermissionError):
                delivery._unlink_keeping_mode(name, clip)
            self.assertEqual(2, len(tries))
            self.assertTrue(clip.samefile(name))
            self.assertEqual(0o444, stat_module.S_IMODE(clip.stat().st_mode))

    def test_an_interrupt_between_the_thaw_and_the_unlink_puts_the_mode_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip, name = self._linked(tmp)

            def read_only_then_interrupted(attempt):
                if attempt == 1:
                    raise PermissionError(13, "Access is denied", str(name))
                raise KeyboardInterrupt

            patched, _tries = self._unlink(name, read_only_then_interrupted)
            with patched, self.assertRaises(KeyboardInterrupt):
                delivery._unlink_keeping_mode(name, clip)
            self.assertEqual(0o444, stat_module.S_IMODE(clip.stat().st_mode))


def _windows_unlink():
    """`Path.unlink` with the Windows rule: a file that is not writable is not deleted until it is writable again."""
    real_unlink = Path.unlink

    def unlink(path, missing_ok=False):
        mode = 0
        with contextlib.suppress(OSError):
            mode = path.lstat().st_mode
        if stat_module.S_ISREG(mode) and not mode & stat_module.S_IWUSR:
            raise PermissionError(13, "Access is denied", str(path))
        return real_unlink(path, missing_ok=missing_ok)

    return patch.object(Path, "unlink", unlink)


class SweepKeepsTheClipFrozen(unittest.TestCase):
    """The sweep that deletes the orphan link of a frozen clip does not unlock the clip of `brolls/`.

    On Windows read-only belongs to the file, shared by all the hardlinks: making it writable
    to delete the old name used to unlock the clip (and its new link).
    """

    def test_a_renamed_beat_leaves_the_clip_and_its_new_link_frozen(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat = _brief_with_target(tmp, "Main stage")
            project(tmp, [fetched("a", "Stage", shot=beat)])
            first = delivery.build_delivery(tmp)
            old = Path(tmp) / first["items"][0]["path"]
            clip = Path(tmp) / "brolls" / "clips" / "x.mp4"
            frozen = stat_module.S_IMODE(clip.stat().st_mode)
            self.assertFalse(frozen & 0o222)
            _brief_with_target(tmp, "Another different target")
            with _windows_unlink():
                report = delivery.build_delivery(tmp)
            self.assertFalse(old.exists())
            self.assertIn(old.relative_to(Path(tmp) / "entrega").as_posix(), report["removed"])
            self.assertTrue((Path(tmp) / report["items"][0]["path"]).samefile(clip))
            self.assertEqual(frozen, stat_module.S_IMODE(clip.stat().st_mode))

    def test_a_rejected_item_leaves_its_clip_frozen(self):
        with tempfile.TemporaryDirectory() as tmp:
            delivered = _two_delivered(tmp)
            c = _change_item(tmp, "clips/a.mp4", lambda c: mark_rejected(c, "does not work anymore"))
            clip = Path(tmp) / "brolls" / "clips" / "a.mp4"
            frozen = stat_module.S_IMODE(clip.stat().st_mode)
            with _windows_unlink():
                delivery.build_delivery(tmp)
            self.assertFalse(delivered[c["id"]].exists())
            self.assertEqual(frozen, stat_module.S_IMODE(clip.stat().st_mode))


def _locked_file(*locked):
    """No `unlink` and no `replace` of the `locked` paths, as Windows refuses both for a file open in the editor."""
    real_unlink, real_replace = Path.unlink, Path.replace
    refused = []

    def refuse(path):
        if path in locked:
            refused.append(path)
            raise PermissionError(13, "The file is being used by another process", str(path))

    def unlink(path, missing_ok=False):
        refuse(path)
        return real_unlink(path, missing_ok=missing_ok)

    def replace(path, target):
        refuse(path)
        return real_replace(path, target)

    return patch.multiple(Path, unlink=unlink, replace=replace), refused


class LockedPlannedFileIsAConflict(unittest.TestCase):
    """A planned file stuck in `entrega/` (open in the editor) is an item conflict; the delivery is not aborted."""

    def test_a_locked_old_revision_is_a_conflict_and_the_other_beat_is_still_delivered(self):
        with tempfile.TemporaryDirectory() as tmp:
            delivered = _two_delivered(tmp)
            old = Path(tmp) / "brolls" / "clips" / "a.mp4"
            media_a = next(path for path in delivered.values() if path.read_bytes() == old.read_bytes())
            media_b = next(path for path in delivered.values() if path != media_a)
            _new_revision(tmp)
            (new_b := Path(tmp) / "brolls" / "clips" / "b-r2.mp4").write_bytes(b"bytes of b in revision 2")
            _change_item(tmp, "clips/b.mp4", lambda c: c["output"].update(path="clips/b-r2.mp4", sha256=digest(new_b)))
            patched, refused = _locked_file(media_a.resolve())
            with patched, self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertTrue(refused)
            msg = str(caught.exception)
            self.assertIn(media_a.name, msg)
            self.assertIn("close it", msg)
            self.assertNotIn("it looks like your edit", msg)
            # The other beat received the new revision; the locked item stays as it was, and frozen.
            self.assertEqual(b"bytes of b in revision 2", media_b.read_bytes())
            self.assertTrue(media_a.samefile(old))
            self.assertEqual(0o444, stat_module.S_IMODE(old.stat().st_mode))
            conflicts = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8").split("## Conflicts", 1)[1]
            self.assertIn(media_a.name, conflicts)
            # With the file closed, the next `deliver` swaps in the new revision.
            delivery.build_delivery(tmp)
            self.assertEqual(b"bytes of revision 2", media_a.read_bytes())

    def test_a_locked_old_contact_sheet_is_a_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            delivered = _two_delivered(tmp)
            media_a = next(path for path in delivered.values() if path.read_bytes() == b"content of clips/a.mp4")
            sheet = media_a.parent / "contact-sheet.jpg"
            staged = Path(tmp) / "brolls" / "previews" / "stage.jpg"
            staged.write_bytes(b"rewritten sheet")
            staged.replace(Path(tmp) / "brolls" / "previews" / "a.jpg")
            patched, refused = _locked_file(sheet.resolve())
            with patched, self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertTrue(refused)
            self.assertIn(sheet.relative_to(Path(tmp) / "entrega").as_posix(), str(caught.exception))
            self.assertIn("close it", str(caught.exception))
            self.assertEqual(b"content of previews/a.jpg", sheet.read_bytes())


@needs_symlink
class SymlinkedBeatFolderKeepsWhatIsBehindIt(unittest.TestCase):
    """A beat folder replaced by hand with a link to a place outside `entrega/`: nothing there is deleted.

    The planned file gives way to the new one only inside the real `entrega/`, as in the sweep;
    behind the link, it stays and the item becomes a conflict.
    """

    def _behind_a_link(self, tmp, files):
        """Delivers `a` and `b`, links the folder of `a` to a folder with `files`; returns (media, that folder)."""
        if not _symlinks_available(tmp):
            self.skipTest("symlinks are not available in this environment")
        delivered = _two_delivered(tmp)
        media = next(path for path in delivered.values() if path.read_bytes() == b"content of clips/a.mp4")
        outside = Path(tmp) / "editor-folder"
        outside.mkdir()
        for name, data in files(media).items():
            (outside / name).write_bytes(data)
        _force_rmtree(media.parent)
        media.parent.symlink_to(outside, target_is_directory=True)
        return media, outside

    def test_a_contact_sheet_behind_a_symlinked_beat_folder_is_never_deleted(self):
        for mine in (b"MY OWN SHEET", b"content of previews/a.jpg"):
            with self.subTest(sheet=mine), tempfile.TemporaryDirectory() as tmp:
                media, outside = self._behind_a_link(tmp, lambda _media, data=mine: {"contact-sheet.jpg": data})
                # `preview` wrote the sheet again: the one there no longer matches the current preview.
                staged = Path(tmp) / "brolls" / "previews" / "stage.jpg"
                staged.write_bytes(b"rewritten sheet")
                staged.replace(Path(tmp) / "brolls" / "previews" / "a.jpg")
                with self.assertRaises(ValueError) as caught:
                    delivery.build_delivery(tmp)
                self.assertIn(f"{media.parent.name} is a link", str(caught.exception))
                self.assertEqual(mine, (outside / "contact-sheet.jpg").read_bytes())
                self.assertFalse((outside / "ORIGEM.md").exists())

    def test_an_old_revision_behind_a_symlinked_beat_folder_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            media, outside = self._behind_a_link(
                tmp,
                lambda media: {
                    media.name: b"content of clips/a.mp4",
                    "contact-sheet.jpg": b"content of previews/a.jpg",
                },
            )
            _new_revision(tmp)
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertIn(f"{media.parent.name} is a link", str(caught.exception))
            self.assertEqual(b"content of clips/a.mp4", (outside / media.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
