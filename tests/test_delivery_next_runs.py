"""What the runs after a `deliver` that stopped still know, and what the person saves while the cleaning runs.

A run that was cut short, or that a closed folder stopped, takes nothing for the person's in the runs after it, and a
file that they save at the last moment is never the one that the cleaning deletes.
"""

import errno
import hashlib
import os
import stat
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _delivery_modes import COPY, HARDLINK, MODES, SYMLINK, delivery_mode
from _symlink import needs_symlink
from test_delivery_cut_short import ALL_CHANGES, CutShortCase

from getbrolls import delivery, delivery_record, delivery_sweep
from getbrolls.ledger import Ledger, digest

MINE = b"export of the person"
LOCK = getattr(stat, "UF_IMMUTABLE", 0) if hasattr(os, "chflags") else 0


def set_flags(path, flags):
    # `os.chflags` only exists on macOS/BSD: through `getattr` neither pyright nor pylint infers a missing member.
    getattr(os, "chflags")(path, flags)  # noqa: B009


def write_in_place(path):
    """What an editor does that writes in the file itself, also through a link to it."""
    path.chmod(0o644)
    path.write_bytes(MINE)


class SavedWhileTheSweepRunsTests(CutShortCase):
    """To compare a large delivery takes time: the file that goes away is the one that was compared."""

    def save(self, path, in_place):
        if in_place:
            write_in_place(path)
        else:
            new = path.with_name("export.tmp-of-the-editor")
            new.write_bytes(MINE)
            self.take_away(path)
            new.rename(path)

    def saving(self, name, path, before, in_place=False):
        """The person saves `path` when the sweep calls `name` for a file that `before(rel)` chooses."""
        real, saved = getattr(delivery_sweep, name), []

        def call(*args):
            if not saved and before(args[1]):
                saved.append(path)
                self.save(path, in_place)
            return real(*args)

        return patch.object(delivery_sweep, name, call)

    def test_a_file_saved_after_the_comparison_stays_with_its_set(self):
        cases = [
            (name, change, in_place)
            for name in ("", "contact-sheet.jpg")
            for change in ("other beat", "rejected")
            for in_place in (False, True)
        ]
        for world in self.each("a", case=cases):
            with world as (mode, (name, change, in_place)):
                if in_place and mode != COPY:
                    continue
                path = self.path(name)
                there = {file.name for file in path.parent.iterdir()}
                self.after(change)
                with (
                    self.saving("_delete", path, lambda _verdicts: True, in_place),
                    self.assertRaises(ValueError) as said,
                ):
                    self.deliver()
                self.assertIn(f"{path.parent.name}/{path.name}", str(said.exception))
                self.assertEqual(MINE, path.read_bytes())
                self.assertEqual(there, {file.name for file in path.parent.iterdir()})
                self.assertIn(path.name, self.all_refused())
                self.assertEqual(MINE, path.read_bytes())

    def test_a_file_saved_right_after_it_was_read_stays_with_its_set(self):
        """What counts is the file that was read, and not the one that is there when all of them were."""
        for name in ("", "contact-sheet.jpg"):
            for world in self.each("a", change=("other beat", "rejected")):
                with world as (_mode, change), self.subTest(name=name):
                    path, real = self.path(name), delivery_sweep._verdict
                    there = {file.name for file in path.parent.iterdir()}
                    self.after(change)

                    def read(file, *args, path=path, real=real):
                        said = real(file, *args)
                        if file == path:
                            self.save(path, in_place=False)
                        return said

                    with patch.object(delivery_sweep, "_verdict", read), self.assertRaises(ValueError) as said:
                        self.deliver()
                    self.assertIn(f"{path.parent.name}/{path.name}", str(said.exception))
                    self.assertEqual((MINE, there), (path.read_bytes(), {file.name for file in path.parent.iterdir()}))

    def test_a_sheet_saved_after_its_clip_went_away_stays_too(self):
        for world in self.each("a", change=("other beat", "rejected")):
            with world as (_mode, change):
                sheet = self.path("contact-sheet.jpg")
                self.after(change)
                with self.saving("_remove", sheet, lambda _rel: True), self.assertRaises(ValueError) as said:
                    self.deliver()
                self.assertIn(f"{sheet.parent.name}/{sheet.name}", str(said.exception))
                self.assertEqual({sheet.name, "ORIGEM.md"}, {file.name for file in sheet.parent.iterdir()})
                self.assertEqual(MINE, sheet.read_bytes())

    def test_a_text_saved_after_the_comparison_stays_alone(self):
        for name in ("_delete", "_remove"):
            for world in self.each("a", change=("other beat", "rejected")):
                with world as (_mode, change), self.subTest(name=name):
                    text = self.path("ORIGEM.md")
                    self.after(change)
                    with self.saving(name, text, lambda _what: True):
                        self.deliver()
                    self.assertEqual([text.name], [file.name for file in text.parent.iterdir()])
                    self.assertEqual(MINE, text.read_bytes())

    def test_a_file_that_the_person_takes_away_first_stops_nothing(self):
        for name in ("", "contact-sheet.jpg", "ORIGEM.md"):
            for world in self.each("a", step=("_delete", "_remove")):
                with world as (_mode, step), self.subTest(name=name):
                    path, real = self.path(name), getattr(delivery_sweep, step)
                    self.move_to_other_beat()

                    def gone(what, *args, path=path, real=real, step=step):
                        if step == "_delete" or what == path:
                            self.take_away(path)
                        return real(what, *args)

                    with patch.object(delivery_sweep, step, gone):
                        self.deliver()
                    self.assertFalse(path.parent.exists())
                    self.assertNotIn("old_files", self.records())


class CollectedAgainTests(CutShortCase):
    @needs_symlink
    def test_a_link_to_the_clip_collected_again_in_the_same_file_is_of_deliver(self):
        """The same revision, and other bytes: the source encoded the video again."""
        for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                source = self.tmp / "brolls" / "clips" / "a.mp4"
                self.take_away(source)
                source.write_bytes(b"content of clips/a.mp4, encoded again")
                self.change("a", lambda c, source=source: c["output"].update(sha256=digest(source)))
                self.change("a", delivery_sweep.out_of_date)
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()

    @needs_symlink
    def test_a_clip_changed_through_its_link_is_still_the_person_s(self):
        for world in self.each("a", modes=(SYMLINK,), change=("other beat", "rejected")):
            with world as (_mode, change):
                media = self.path("")
                write_in_place(media)
                self.after(change)
                self.all_refused()
                self.assertEqual((True, MINE), (media.is_symlink(), media.read_bytes()))


class WhatWasAnnouncedStaysOnRecordTests(CutShortCase):
    """`placing` says what may be there: a run that stops the clip judges nothing, and leaves it as it was."""

    @unittest.skipUnless(getattr(os, "geteuid", int)(), "every folder is open to this user")
    def test_a_closed_folder_does_not_give_the_sheet_of_one_clip_to_another(self):
        """The run was cut short right after it said that the second clip takes the names of the first one."""
        for world in self.each("a", "b", closed=(0o000, 0o400)):
            with world as (_mode, closed):
                folder = self.folder()
                files = {
                    f"{folder.name}.mp4": b"content of clips/b.mp4",
                    "contact-sheet.jpg": b"content of previews/b.jpg",
                }
                self.reject("a")
                said = [(f"{folder.name}/{name}", hashlib.sha256(data).hexdigest()) for name, data in files.items()]
                self.change("b", lambda c, said=said: delivery_record.announce(c, said))
                with self.closed(folder, closed):
                    self.all_refused()
                self.assertEqual(said, delivery_record.placing(self.item("b")))
                self.assertEqual({}, self.old_files_of("b"))
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertEqual(files, {name: (folder / name).read_bytes() for name in files})
                self.assertNotIn("placing", self.records())

    def test_a_run_that_stops_the_clip_forgets_nothing_of_the_one_before(self):
        """The new sheet went in, and the record is of the earlier one; then the clip is missing for one run."""
        for mode in MODES:
            for world in self.each("a", modes=(mode,), change=range(1, ALL_CHANGES)):
                with world as (_mode, change):
                    self.new_preview("a")
                    died = self.cut_at(change)
                    source = self.tmp / "brolls" / "clips" / "a.mp4"
                    source.rename(self.tmp / "away.mp4")
                    self.assertIn("is missing", self.all_refused())
                    (self.tmp / "away.mp4").rename(source)
                    self.new_preview("a", b"another preview")
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    self.deliver()
                    self.assertEqual(b"another preview", self.path("contact-sheet.jpg").read_bytes())
                    self.assertNotIn("placing", self.records())
                if not died:
                    break
            else:
                self.fail("the run never got to its end")

    def test_a_sheet_that_may_have_notes_is_no_old_file_when_its_clip_is_gone(self):
        """An earlier version linked it. The run that makes it a copy is cut short, and the person takes the clip.

        While the preview has the same note nothing is lost, and the sheet goes; after a new preview it is named.
        """
        for world in self.each("a", modes=(HARDLINK,)):
            with world as (mode, _):
                self.link_the_sheets(mode)
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(MINE)
                self.cut_before_the_sweep()
                said = [(f"{sheet.parent.name}/{sheet.name}", None)]
                self.assertEqual(said, delivery_record.placing(self.item("a")))
                self.new_preview("a")
                self.reject("a")
                self.take_away(self.path(""))
                runs = {self.all_refused() for _ in range(3)}
                self.assertEqual(1, len(runs))
                self.assertIn(f"{sheet.parent.name}/{sheet.name}", *runs)
                self.assertEqual((said, {}), (delivery_record.placing(self.item("a")), self.old_files_of("a")))
                sheet.rename(self.tmp / "mine.jpg")
                self.deliver()
                self.assertNotIn("delivery", self.item("a"))

    def test_a_name_that_was_announced_does_not_prove_the_sheet_that_is_there(self):
        """The same sheet, with its clip: the run that gets to its end leaves no sha256 of it, and the note stays."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world as (mode, _):
                self.link_the_sheets(mode)
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(MINE)
                self.cut_before_the_sweep()
                self.deliver()
                self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                self.new_preview("a")
                self.assertIn(f"{sheet.parent.name}/{sheet.name}", self.all_refused())
                self.assertEqual(MINE, sheet.read_bytes())

    @unittest.skipUnless(LOCK, "no lock of the Finder on this system")
    def test_the_earlier_place_waits_while_the_new_one_has_no_text_of_origin(self):
        """The first clip left the beat, and the second one takes its names; the run was cut short between the two."""
        for world in self.each("a", "b"):
            with world:
                old, place = self.folder(), delivery._place
                before = self.left_behind()
                self.change("a", lambda c: c.update(shot=None))

                def stop(ctx, entry, place=place):
                    if entry.c["source_id"] == "b":
                        raise KeyboardInterrupt
                    place(ctx, entry)

                with patch.object(delivery, "_place", stop), self.assertRaises(KeyboardInterrupt):
                    self.deliver()
                text = next(path for path in self.folders() if path != old) / "ORIGEM.md"
                set_flags(text, LOCK)
                self.addCleanup(set_flags, text, 0)
                self.assertIn(f"{text.parent.name}/{text.name}", self.all_refused())
                with patch.object(self, "folder", return_value=old):
                    self.assertEqual(before, self.left_behind())
                    set_flags(text, 0)
                    self.deliver()
                    self.assertEqual(self.expected("b"), self.left_behind())
                self.assertEqual(b"content of clips/a.mp4", (text.parent / f"{text.parent.name}.mp4").read_bytes())

    def test_what_another_clip_has_now_leaves_the_record(self):
        for world in self.each("a", "b"):
            with world:
                name = self.path("").name
                said = [(f"{self.folder().name}/{name}", self.item("b")["output"]["sha256"])]
                self.change("b", lambda c, said=said: delivery_record.announce(c, said))
                (self.tmp / "brolls" / "clips" / "b.mp4").rename(self.tmp / "away.mp4")
                self.assertIn("is missing", self.all_refused())
                self.assertEqual([], delivery_record.placing(self.item("b")))

    def test_a_rejected_clip_that_was_never_delivered_keeps_the_name_of_the_file_that_stays(self):
        for world in self.each("a"):
            with world:
                media = self.path("")
                rel, sha256 = f"{media.parent.name}/{media.name}", self.item("a")["output"]["sha256"]
                self.change("a", lambda c, said=[(rel, sha256)]: (c.pop("delivery"), delivery_record.announce(c, said)))
                self.reject("a")
                self.put("", MINE)
                for _ in range(3):
                    self.assertIn(media.name, self.all_refused())
                    want = {"path": None, "method": None, "placing": [{"path": rel, "sha256": sha256}]}
                    self.assertEqual(want, self.item("a")["delivery"])
                media.rename(self.tmp / "mine.mp4")
                self.deliver()
                self.assertNotIn("delivery", self.item("a"))
                self.assertEqual("done", self.next_step()["step"])

    @needs_symlink
    def test_a_link_that_was_placed_gives_way_to_the_same_name_in_capitals(self):
        """Delivered by hardlink, and cut short on a disk with symbolic links only; then collected as `.MP4`."""
        for world in self.each("a", modes=(HARDLINK, COPY)):
            with world, delivery_mode(SYMLINK):
                self.new_cut("a")
                self.cut_before_the_sweep()
                clip = self.tmp / "brolls" / "clips" / "a-r3.MP4"
                clip.write_bytes(b"third cut")
                self.change("a", lambda c, clip=clip: c["output"].update(path="clips/a-r3.MP4", sha256=digest(clip)))
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertEqual(b"third cut", (self.folder() / f"{self.folder().name}.MP4").read_bytes())


class LinkThatBecomesACopyTests(CutShortCase):
    """A hardlink that gives way to a copy of the same bytes is announced like any other file."""

    def unfinished(self):
        return [name for name in self.tree() if name.endswith((".part", ".tmp"))]

    def test_no_unfinished_copy_stays_after_the_next_run(self):
        """An earlier version linked the sheet; the run that copies it is cut short, and the preview is made again."""
        for proved in (True, False):
            for world in self.each("a", modes=(HARDLINK,), change=range(1, ALL_CHANGES)):
                with world as (mode, change), self.subTest(proved=proved):
                    self.link_the_sheets(mode)
                    if not proved:
                        self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                    died = self.cut_at(change)
                    if any(name.endswith(".part") for name in self.tree()):
                        self.assertEqual("deliver", self.next_step()["step"])
                    self.reject("a")
                    self.deliver()
                    self.assertEqual([], self.unfinished())
                if not died:
                    break
            else:
                self.fail("the run never got to its end")

    def test_a_clip_that_becomes_a_copy_is_announced_too(self):
        for world in self.each("a", modes=(HARDLINK,), change=range(1, ALL_CHANGES)):
            with world as (_mode, change), delivery_mode(COPY):
                died = self.cut_at(change)
                if self.unfinished():
                    self.assertEqual("deliver", self.next_step()["step"])
                self.deliver()
                self.assertEqual([], self.unfinished())
                self.assertEqual("copy", self.item("a")["delivery"]["method"])
            if not died:
                break
        else:
            self.fail("the run never got to its end")

    def test_nothing_goes_in_when_the_record_cannot_be_saved(self):
        for change in ("the clip", "the sheet", "a sheet with no sha256"):
            for world in self.each("a", modes=(HARDLINK,)):
                with (
                    world as (mode, _),
                    self.subTest(change=change),
                    delivery_mode(COPY if change == "the clip" else mode),
                ):
                    if change != "the clip":
                        self.link_the_sheets(mode)
                    if change == "a sheet with no sha256":
                        self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                    before = {path: path.lstat().st_ino for path in self.folder().iterdir()}
                    with patch.object(Ledger, "save_many", side_effect=PermissionError(errno.EACCES, "refused")):
                        self.assertRaises(PermissionError, self.deliver)
                    self.assertEqual(before, {path: path.lstat().st_ino for path in self.folder().iterdir()})
                    self.deliver()

    @unittest.skipUnless(LOCK, "no lock of the Finder on this system")
    def test_a_locked_clip_keeps_its_lock_when_an_unfinished_name_is_the_same_file(self):
        """The run was cut short between the two names of the new file, and the person locked the one that they see."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                media = self.path("")
                part = media.with_name(f"{media.name}.gb0a1b2c3d.part")
                part.hardlink_to(media)
                self.reject("a")
                set_flags(media, LOCK)
                self.addCleanup(lambda media=media: media.exists() and set_flags(media, 0))
                self.assertIn(media.name, self.all_refused())
                self.assertTrue(getattr(media.stat(), "st_flags", 0) & LOCK)
                set_flags(media, 0)
                self.deliver()
                self.assertFalse(media.parent.exists())


class TheWholeSetTests(CutShortCase):
    def test_the_sheet_in_other_letters_stays_with_its_clip(self):
        """On a disk that ignores the case. On one that does not, it is a file of the person, and it stays too."""
        for world in self.each("a", change=("other beat", "nothing")):
            with world as (_mode, change):
                sheet = self.path("contact-sheet.jpg")
                sheet.rename(sheet.with_name("Contact-Sheet.jpg"))
                there = {path.name for path in sheet.parent.iterdir()}
                self.after(change)
                (self.tmp / "brolls" / "clips" / "a.mp4").rename(self.tmp / "away.mp4")
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertEqual([], planned["removed"])
                self.assertIn("is missing", self.all_refused())
                self.assertEqual(there, {path.name for path in sheet.parent.iterdir()})
                (self.tmp / "away.mp4").rename(self.tmp / "brolls" / "clips" / "a.mp4")
                same = sheet.exists()
                self.deliver()
                self.assertEqual("done", self.next_step()["step"])
                if same and change == "other beat":
                    self.assertFalse(sheet.parent.exists())

    def test_the_sheet_on_record_has_the_letters_of_the_preview_when_the_disk_ignores_them(self):
        for world in self.each("a"):
            with world:
                sheet = self.path("contact-sheet.jpg")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.JPG"))
                same = sheet.with_suffix(".JPG").exists()
                want = f"{sheet.parent.name}/contact-sheet{'.JPG' if same else '.jpg'}"
                said = delivery_record.delivered_sheet(self.tmp / "entrega", self.item("a"), lambda _c: False)
                self.assertEqual(want, said)

    def test_a_sheet_in_other_letters_is_another_file_when_the_disk_says_so(self):
        for world in self.each("a"):
            with world:
                root, sheet = self.tmp / "entrega", self.path("contact-sheet.jpg")
                sheet.rename(sheet.with_name("Contact-Sheet.jpg"))
                slot = delivery_record.delivered_slot(self.item("a"))
                with patch.object(delivery_record, "still_there", return_value=False):
                    self.assertNotIn(f"{sheet.parent.name}/{sheet.name}", delivery_record.slot_files(root, slot))

    def test_a_changed_clip_names_its_changed_sheet_in_the_first_run_too(self):
        """That run takes the clip out of the plan, and the next one finds the two files with no clip."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world:
                write_in_place(self.path(""))
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(b"notes of the person")
                planned = delivery.build_delivery(self.tmp, dry_run=True)["conflicts"]
                self.assertEqual(2, len(planned))
                runs = []
                for _ in range(3):
                    with self.assertRaises(ValueError) as said:
                        self.deliver()
                    runs.append(str(said.exception))
                self.assertEqual(" ".join(planned), runs[0])
                self.assertEqual([len(runs[0])] * 3, [len(run) for run in runs])
                for text in planned:
                    self.assertTrue(all(text in run for run in runs))
                self.assertEqual((MINE, b"notes of the person"), (self.path("").read_bytes(), sheet.read_bytes()))


if __name__ == "__main__":
    unittest.main()
