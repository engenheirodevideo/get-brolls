"""What `deliver` meets that only the disk, or a project of an earlier version, brings.

Notes on a contact sheet that a version up to 2.6.6 linked to its preview, a file that is locked or open in a program,
a name in other letters, and a file of the person with the name of the clip and another extension. The dry run says the
same as the real run, `status` does not ask twice for what changes nothing, and no note is lost.
"""

import errno
import os
import shutil
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _delivery_modes import COPY, HARDLINK, SYMLINK
from _symlink import needs_symlink
from test_delivery_locked import CHANGES, NOBODY_IS_REFUSED, LockedCase
from test_delivery_person_changes import TEXTS
from test_delivery_right_file import clip

from getbrolls import (
    delivery,
    delivery_files,
    delivery_record,
    delivery_slot,
    delivery_sources,
    delivery_sweep,
    effects,
)
from getbrolls.ledger import Ledger, digest
from getbrolls.models import id_stem
from getbrolls.runtime import force_rmtree

NOTES = b"NOTES OF THE PERSON"
CAN_LOCK = hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE")


class NotesOnAnOldSheetTests(LockedCase):
    """Up to 2.6.6 the sheet was a hardlink of the preview, and nothing marked the `ORIGEM.md` until 2.6.5."""

    def with_notes(self, text):
        self.link_the_sheets(HARDLINK)
        self.text_is(text)
        sheet = self.path("contact-sheet.jpg")
        sheet.write_bytes(NOTES)
        return sheet

    def test_the_notes_survive_the_next_preview(self):
        for change in ("nothing", "other beat", "rejected"):
            for world in self.each("a", "b", modes=(HARDLINK,), text=("of 2.6.4", "changed", "gone")):
                with world as (_mode, text), self.subTest(change=change):
                    sheet = self.with_notes(text)
                    self.after(change)
                    for _ in range(2):
                        self.assertIn(f"{sheet.parent.name}/{sheet.name}", self.all_refused())
                        self.assertTrue(self.next_step()["blocking_human"])
                        self.assertEqual(NOTES, sheet.read_bytes())
                        self.new_preview("a")
                    sheet.rename(self.tmp / "notes.jpg")
                    delivery.build_delivery(self.tmp)
                    self.assertEqual("done", self.next_step()["step"])

    def test_the_notes_survive_when_another_file_stops_the_cleaning(self):
        for world in self.each("a", modes=(HARDLINK,), text=("of 2.6.4", "changed", "gone")):
            with world as (_mode, text):
                sheet, left = self.with_notes(text), self.item("a")["delivery"]["sheet_sha256"]
                self.put("", b"cut of the person")
                self.after("other beat")
                self.all_refused()
                said = self.old_files_of("a")[f"{sheet.parent.name}/{sheet.name}"]
                self.assertEqual(left, said["sha256"], "the record still has the sheet that `deliver` left")
                self.new_preview("a")
                self.path("").rename(self.tmp / "cut.mp4")
                self.assertIn(sheet.name, self.all_refused())
                self.assertEqual(NOTES, sheet.read_bytes())

    def test_an_old_sheet_in_a_folder_that_no_record_names_stops_nothing(self):
        """Only a text with the mark of today says whose sheet is next to it: the record is of the new place."""
        for world in self.each("a", modes=(COPY,), text=("of 2.6.4", "changed")):
            with world as (_mode, text):
                self.text_is(text)
                old = self.folder()
                away = old.rename(self.tmp / "away")
                self.after("other beat")
                self.new_preview("a")
                delivery.build_delivery(self.tmp)
                away.rename(old)
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_a_sheet_that_no_record_knows_never_becomes_one_of_deliver(self):
        """Up to 2.6.2 the record had no sha256 of the sheet: a note in it cannot be told from the preview."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world:
                sheet = self.with_notes("of 2.6.4")
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                for _ in range(2):
                    delivery.build_delivery(self.tmp)
                    self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                    self.assertEqual((NOTES, 1), (sheet.read_bytes(), sheet.stat().st_nlink))
                self.new_preview("a")
                self.assertIn(sheet.name, self.all_refused())
                sheet.rename(self.tmp / "notes.jpg")
                delivery.build_delivery(self.tmp)
                self.assertEqual(digest(sheet), self.item("a")["delivery"]["sheet_sha256"])

    def test_the_notes_survive_in_a_sheet_that_was_a_link(self):
        """The note is in the preview, and in the copy that takes the place of the link: the next preview has none."""
        for recorded in (True, False):
            for world in self.each("a", modes=(HARDLINK, SYMLINK), text=TEXTS):
                with world as (mode, text), self.subTest(recorded=recorded):
                    self.link_the_sheets(mode)
                    self.text_is(text)
                    if not recorded:  # an earlier version was cut short before it saved the record
                        self.change("a", lambda c: c.pop("delivery"))
                    elif mode == HARDLINK:
                        continue  # the record says that the note is not of `deliver` (`with_notes`)
                    sheet = self.path("contact-sheet.jpg")
                    sheet.write_bytes(NOTES)
                    for _ in range(2):
                        delivery.build_delivery(self.tmp)
                        self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                        self.assertEqual((NOTES, False), (sheet.read_bytes(), sheet.is_symlink()))
                    self.new_preview("a")
                    self.assertIn(sheet.name, self.all_refused())
                    self.assertEqual(NOTES, sheet.read_bytes())
                    sheet.rename(self.tmp / "notes.jpg")
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(digest(sheet), self.item("a")["delivery"]["sheet_sha256"])

    def test_the_notes_in_a_linked_sheet_go_along_to_another_beat(self):
        """The sheet of the new place is a copy of the preview, where the note is: the next preview has none."""
        for recorded in (True, False):
            for world in self.each("a", "b", modes=(HARDLINK, SYMLINK)):
                with world as (mode, _case), self.subTest(recorded=recorded):
                    self.link_the_sheets(mode)
                    if not recorded:
                        self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                    elif mode == HARDLINK:
                        continue  # the record says that the note is not of `deliver` (`with_notes`)
                    self.path("contact-sheet.jpg").write_bytes(NOTES)
                    self.after("other beat")
                    delivery.build_delivery(self.tmp)
                    sheet = self.path("contact-sheet.jpg")
                    self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                    self.new_preview("a")
                    self.assertIn(sheet.name, self.all_refused())
                    self.assertEqual(NOTES, sheet.read_bytes())

    def preview_r(self, revision, data):
        """`preview` writes the sheet of this revision, with the name that it gives to one."""
        name = f"previews/{id_stem(self.item('a')['id'])}-r{revision}-sheet.jpg"
        (self.tmp / "brolls" / name).write_bytes(data)
        self.change("a", lambda c: c["preview"].update(contact_sheet_path=name))
        return self.tmp / "brolls" / name

    @needs_symlink
    def test_a_link_to_an_earlier_preview_stays_only_with_notes(self):
        for notes, recorded in ((True, True), (False, True), (False, False)):
            for world in self.each("a", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
                with world as (_mode, change), self.subTest(notes=notes, recorded=recorded):
                    first, sheet = self.preview_r(1, b"first preview"), self.path("contact-sheet.jpg")
                    delivery.build_delivery(self.tmp)
                    sheet.unlink()
                    sheet.symlink_to(first)
                    if not recorded:
                        self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                    if notes:
                        sheet.write_bytes(NOTES)
                    self.preview_r(2, b"second preview")
                    self.after(change)
                    if notes:
                        self.assertIn(sheet.name, self.all_refused())
                        self.assertEqual(NOTES, sheet.read_bytes())
                        continue
                    delivery.build_delivery(self.tmp)
                    left = self.item("a").get("delivery", {}).get("sheet_sha256")
                    self.assertEqual(
                        None if change == "rejected" else digest(self.preview_r(2, b"second preview")), left
                    )

    @needs_symlink
    def test_a_link_to_a_preview_that_was_made_again_gives_way(self):
        for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                self.link_the_sheets(SYMLINK)
                self.new_preview("a")
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_two_records_of_one_place(self):
        """Up to 2.6.5 a rejected shot kept its record, and another clip took its names."""
        for change in ("nothing", "new cut", "other beat", "rejected"):
            for world in self.each("b", "a"):
                with world as (mode, _case), self.subTest(change=change):
                    self.reject("b")
                    delivery.build_delivery(self.tmp)
                    stale = {**self.item("a")["delivery"], "method": COPY if mode == SYMLINK else SYMLINK}
                    stale["sha256"] = digest(self.tmp / "brolls" / clip("b"))
                    self.change("b", lambda c, stale=stale: c.update(delivery=stale))
                    self.path("ORIGEM.md").unlink()
                    self.after(change)
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    delivery.build_delivery(self.tmp)
                    self.assertEqual("done", self.next_step()["step"])

    def test_a_sheet_that_a_run_cut_short_left_is_put_on_record(self):
        for world in self.each("a"):
            with world:
                self.change("a", lambda c: c.pop("delivery"))
                delivery.build_delivery(self.tmp)
                left = digest(self.path("contact-sheet.jpg"))
                self.assertEqual(left, self.item("a")["delivery"]["sheet_sha256"])

    def test_a_link_in_the_place_of_the_sheet_is_judged_the_same_in_each_run(self):
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                sheet, folder = self.path("contact-sheet.jpg"), self.folder()
                self.path("ORIGEM.md").unlink()
                sheet.unlink()
                sheet.symlink_to(self.tmp / "brolls" / "clips" / "b.mp4")
                self.put("", b"cut of the person")
                self.move_to_other_beat()
                said = self.all_refused()
                self.assertIn(f"{folder.name}/{folder.name}.mp4", said)
                self.assertEqual(said, self.all_refused())

    def test_a_note_that_only_the_preview_vouches_for_is_not_put_on_record(self):
        for world in self.each("a", modes=(HARDLINK,)):
            with world:
                sheet = self.with_notes("gone")
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                self.put("", b"cut of the person")
                rel = f"{sheet.parent.name}/{sheet.name}"
                ctx = delivery._DeliverCtx(Ledger(self.tmp, recover=False), self.tmp / "entrega", True)
                said = {"sha256": None, "method": "hardlink"}
                self.assertTrue(delivery._known_sheet(ctx, sheet))
                self.assertEqual(said, delivery._as_judged(ctx, rel, said))


class AnotherExtensionTests(LockedCase):
    def test_a_file_of_the_person_next_to_the_clip_does_not_keep_the_clip(self):
        for suffix, names in ((".mov", "a"), (".wav", "ab"), (".srt", "a")):
            for world in self.each(*names, change=CHANGES):
                with world as (_mode, change), self.subTest(suffix=suffix):
                    old, mine = self.folder(), self.path("").with_suffix(suffix)
                    mine.write_bytes(b"file of the person")
                    self.after(change)
                    if change == "new cut" or (change, names) == ("rejected", "ab"):
                        # Another clip goes in under this name, and would stand next to a file that is not of it.
                        self.assertIn(mine.name, self.all_refused())
                        self.assertTrue(self.next_step()["blocking_human"])
                        continue
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(b"file of the person", mine.read_bytes())
                    self.assertEqual("done", self.next_step()["step"])
                    if change != "nothing":
                        self.assertEqual([mine], list(old.iterdir()))

    def test_the_old_sheet_goes_when_the_new_one_has_another_extension(self):
        for world in self.each("a"):
            with world:
                mine, sheet = self.path("").with_suffix(".wav"), self.path("contact-sheet.jpg")
                mine.write_bytes(b"file of the person")
                (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"another preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                delivery.build_delivery(self.tmp)
                self.assertEqual([False, True, True], [f.exists() for f in (sheet, sheet.with_suffix(".png"), mine)])
                self.assertEqual("done", self.next_step()["step"])

    def test_the_sheet_on_record_goes_when_a_file_of_the_person_took_the_place_of_the_clip(self):
        for world in self.each("a", change=("other beat", "rejected")):
            with world as (_mode, change):
                old, media = self.folder(), self.path("")
                mine = media.with_suffix(".mov")
                self.take_away(media)
                mine.write_bytes(b"file of the person")
                self.after(change)
                delivery.build_delivery(self.tmp)
                self.assertEqual({mine.name, "ORIGEM.md"}, {path.name for path in old.iterdir()})
                self.assertEqual("done", self.next_step()["step"])


class OtherLettersTests(LockedCase):
    def in_capitals(self, data, name="a"):
        """`fetch` brings the clip again as `.MP4`."""
        new = self.tmp / "brolls" / "clips" / f"{name}-r2.MP4"
        new.write_bytes(data)
        self.change(name, lambda c: c["output"].update(path=f"clips/{new.name}", sha256=digest(new)))

    def test_a_clip_collected_again_in_capitals_is_delivered_once(self):
        """The same on a disk that ignores the case and on one that does not: one file, in the letters of the plan."""
        for data in (b"new cut", b"content of clips/a.mp4"):
            for world in self.each("a", "b"):
                with world, self.subTest(data=data):
                    self.in_capitals(data)
                    planned = delivery.build_delivery(self.tmp, dry_run=True)
                    self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                    name = f"{self.folder().name}.MP4"
                    self.assertEqual([name], [p.name for p in self.folder().iterdir() if p.stem == self.folder().name])
                    self.assertEqual({}, self.old_files_of("a"))
                    self.assertEqual("done", self.next_step()["step"])
                    old = self.folder()
                    self.after("other beat")
                    self.assertEqual("deliver", self.next_step()["step"])
                    delivery.build_delivery(self.tmp)
                    self.assertFalse(old.exists())
                    self.assertEqual("done", self.next_step()["step"])

    def test_a_name_that_cannot_change_its_letters_does_not_stop_deliver(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                media = self.path("")
                with patch.object(effects, "rename", side_effect=PermissionError(errno.EACCES, "refused")) as rename:
                    delivery_slot.use_planned_letters(media)
                    rename.assert_not_called()
                    delivery_slot.use_planned_letters(media.with_suffix(".MP4"))
                rename.assert_called_once_with(media, media.with_suffix(".MP4"))
                self.assertTrue(media.exists())

    def test_a_clip_that_cannot_change_its_letters_is_not_asked_for_again(self):
        """It is locked, or open in a program: it is delivered, in the letters that it has."""
        for world in self.each("a", "b", change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                old = self.folder()
                self.in_capitals(b"content of clips/a.mp4")
                with patch.object(effects, "rename", side_effect=PermissionError(errno.EPERM, "refused")):
                    delivery.build_delivery(self.tmp)
                    self.assertEqual({}, self.old_files_of("a"))
                    self.assertEqual("done", self.next_step()["step"])
                self.after(change)
                self.assertEqual("done" if change == "nothing" else "deliver", self.next_step()["step"])
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                self.assertEqual("done", self.next_step()["step"])
                self.assertEqual(change != "other beat", old.exists())
                if change == "rejected":
                    self.assertEqual(self.expected("b"), self.left_behind())

    def write_in_capitals(self, path, whole):
        """The person changes the letters of a name. Is it still the same name on this disk?"""
        path.rename(path.with_name(path.name.upper() if whole else f"{path.stem}{path.suffix.upper()}"))
        return os.path.lexists(path)

    def test_a_rejected_clip_in_other_letters_is_still_to_be_taken_out(self):
        for whole in (True, False):
            for world in self.each("a", "b", name=("", "contact-sheet.jpg")):
                with world as (_mode, name), self.subTest(whole=whole):
                    if not self.write_in_capitals(self.path(name), whole):
                        continue
                    self.assertEqual("done", self.next_step()["step"])
                    self.reject("a")
                    self.assertEqual("deliver", self.next_step()["step"])
                    planned = delivery.build_delivery(self.tmp, dry_run=True)
                    self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                    self.assertEqual("done", self.next_step()["step"])
                    self.assertEqual(self.expected("b"), self.left_behind())

    def test_a_clip_that_was_swapped_is_still_of_the_person_in_other_letters(self):
        """The record of the rejected clip still names the file, so each run says the same of it."""
        for world in self.each("a", "b"):
            with world:
                media, other = self.path(""), self.path("-2")
                media.rename(media.with_name("between"))
                other.rename(media)
                media.with_name("between").rename(other)
                held = media.read_bytes()
                if not self.write_in_capitals(media, True):
                    continue
                self.in_capitals(b"new cut of b", "b")
                self.reject("a")
                self.assertEqual(self.all_refused(), self.all_refused())
                self.assertEqual(held, media.read_bytes())

    def test_two_names_are_of_one_file_only_when_the_disk_says_so(self):
        root, small, other = self.tmp / "entrega", "01-opening/a.mp4", "01-opening/a.MP4"
        (root / small).parent.mkdir(parents=True)
        elsewhere = "01-Opening/a.mp4"
        for rel in (small, other, elsewhere, elsewhere.replace("mp4", "MP4")):
            (root / rel).parent.mkdir(exist_ok=True)
            (root / rel).write_bytes(b"clip")
        one = len(list((root / small).parent.iterdir())) == 1

        def taker(name, rel):
            return delivery_record._taker(root, {name.casefold(): name}, rel)

        self.assertEqual(other if one else None, taker(other, small))
        self.assertEqual(small, taker(small, small))
        self.assertIsNone(taker("01-opening/b.mp4", small))
        for name in (elsewhere, elsewhere.replace("mp4", "MP4")):
            self.assertEqual(name if one else None, taker(name, small))
        self.assertIsNone(taker("01-opening/B.mp4", "01-opening/b.mp4"), "it is not there")
        with patch.object(delivery_record, "names_in", return_value={"a.mp4": False, "a.MP4": False}):
            self.assertIsNone(taker(other, small))
        with patch.object(Path, "samefile", return_value=False):
            self.assertIsNone(taker(other, small), "another folder, on a disk that tells the letters apart")
        written = delivery_sweep._written(root, {small}, {small, other})
        self.assertEqual((small, None), (written(small), written(other)), "both are there: they are two files")

    def test_a_beat_folder_in_other_letters_is_still_the_one_of_deliver(self):
        """On a disk that ignores the case. On one that does not, it is another folder, and it stays."""
        for world in self.each("a", "b", change=("nothing", "new cut", "other beat", "rejected")):
            with world as (_mode, change):
                folder = self.folder()
                folder.rename(folder.with_name(folder.name.replace("main", "Main")))
                same = folder.exists()
                self.after(change)
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                self.assertEqual("done", self.next_step()["step"])
                if same:
                    self.assertEqual(change != "other beat", folder.exists())
                if same and change != "new cut":
                    self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())

    def test_a_folder_is_only_the_same_when_the_disk_says_so(self):
        root = self.tmp / "entrega"
        (root / "01-Opening").mkdir(parents=True)
        there = delivery_sweep._listed(root, {"01-opening"})[0][1]
        self.assertEqual("01-opening" if (root / "01-opening").exists() else "01-Opening", there)
        with patch.object(os.path, "lexists", return_value=False):
            self.assertEqual("01-Opening", delivery_sweep._listed(root, {"01-opening"})[0][1])

    def test_a_name_in_other_letters_has_the_same_place_in_the_list(self):
        """The dry run and the real run list what stays in the same order."""
        root = self.tmp / "entrega"
        (root / "01-opening").mkdir(parents=True)
        for name in ("CONTACT-SHEET.JPG", "a note.txt"):
            (root / "01-opening" / name).write_bytes(b"of the person")
        names = [Path(rel) for _path, rel in delivery_sweep._listed(root, {"01-opening/contact-sheet.jpg"})]
        self.assertEqual(sorted(names, reverse=True), names)

    def test_what_counts_as_still_there(self):
        """The file itself, by any name that the disk finds: not one of a linked folder, nor a folder, nor a name under
        a file."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                root, folder, rel = self.tmp / "entrega", self.folder(), f"{self.folder().name}/{self.path('').name}"
                self.assertTrue(delivery_record.still_there(root, rel))
                capitals = rel.replace(".mp4", ".MP4")
                self.assertEqual((root / capitals).exists(), delivery_record.still_there(root, capitals))
                self.assertFalse(delivery_record.still_there(self.tmp, "entrega/README.txt"))
                self.assertFalse(delivery_record.still_there(root, "README.md/README.md"))
                self.assertFalse(delivery_record.still_there(self.tmp, f"entrega/{folder.name}"))

    @needs_symlink
    def test_a_file_in_a_folder_that_became_a_link_is_not_there(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                root, folder, rel = self.tmp / "entrega", self.folder(), f"{self.folder().name}/{self.path('').name}"
                folder.rename(self.tmp / "moved")
                folder.symlink_to(self.tmp / "moved", target_is_directory=True)
                self.assertFalse(delivery_record.still_there(root, rel))


class HeldFileTests(LockedCase):
    """A file that is locked, or open in a program on Windows: giving it its own name fails, and changes nothing."""

    def hold(self, *held):
        real = delivery_sweep.let_go

        def let_go(path):
            if path in held:
                raise PermissionError(errno.EPERM, "held by the system", str(path))
            real(path)

        return patch.object(delivery_sweep, "let_go", let_go)

    def test_the_dry_run_and_status_name_a_file_that_has_to_leave(self):
        for name in ("", "contact-sheet.jpg"):
            for world in self.each("a", modes=(COPY, HARDLINK), change=("other beat", "rejected")):
                with world as (_mode, change), self.subTest(file=name):
                    file = self.path(name)
                    self.after(change)
                    with self.hold(file):
                        (said,) = delivery.build_delivery(self.tmp, dry_run=True)["conflicts"]
                        self.assertRegex(said, f"Could not delete .*{file.name}.*held by the system.*unlock it")
                        self.assertTrue(self.next_step()["blocking_human"])
                    self.assertFalse(self.next_step()["blocking_human"])

    def test_a_file_that_gives_way_to_another_is_named_before_anything_changes(self):
        cases = (
            ("", "new cut"),
            ("ORIGEM.md", "new cut"),
            ("contact-sheet.jpg", "new preview"),
            ("ORIGEM.md", "nothing"),
        )
        for world in self.each("a", "b", case=cases):
            with world as (_mode, (name, change)):
                file = self.path(name)
                before = {path: path.lstat().st_ino for path in self.folder().iterdir()}
                self.after(change)
                with self.hold(file):
                    self.assertRegex(self.all_refused(), f"Could not remove .*{file.name} .*held by the system")
                kept = {path: path.lstat().st_ino for path in before if path.name != "ORIGEM-2.md"}
                own = {path: ino for path, ino in before.items() if path in kept and "ORIGEM" not in path.name}
                self.assertEqual(own, {path: kept[path] for path in own})
                self.assertIn(file.name, self.index())
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_a_text_that_cannot_be_moved_gets_no_other_name_in_the_dry_run(self):
        for world in self.each("a", modes=(COPY,), name=("ORIGEM.md", "README.md")):
            with world as (_mode, name):
                text = self.path(name) if name == "ORIGEM.md" else self.tmp / "entrega" / name
                text.write_text("notes of the person", encoding="utf-8")
                with self.hold(text):
                    planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertIn(name, " ".join(planned["conflicts"]))
                self.assertNotIn("-changed", " ".join(planned["kept"]))
                self.assertNotIn("aside", planned)
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertEqual([(text, f"{text.stem}-changed.md")], planned["aside"])
                self.assertEqual(planned["kept"], delivery.build_delivery(self.tmp)["kept"])

    def test_a_link_that_becomes_a_copy_gives_way_too(self):
        for world in self.each("a", modes=(HARDLINK,)):
            with world, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                with self.hold(self.path("")):
                    self.assertIn(self.path("").name, self.all_refused())
                delivery.build_delivery(self.tmp)
                with self.hold(self.path("")):
                    delivery.build_delivery(self.tmp)  # a copy in its place has nothing to give way to

    def test_a_sheet_that_stays_may_be_locked_and_a_link_of_an_earlier_version_may_not(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                sheet = self.path("contact-sheet.jpg")
                self.new_cut("a")
                with self.hold(sheet):
                    delivery.build_delivery(self.tmp)
                self.link_the_sheets(HARDLINK)
                with self.hold(sheet):
                    self.assertIn(sheet.name, self.all_refused())
                delivery.build_delivery(self.tmp)
                self.assertEqual(1, sheet.stat().st_nlink)

    def test_a_file_of_the_person_next_to_a_clip_in_its_place_may_be_locked(self):
        for world in self.each("a"):
            with world:
                mine = self.path("").with_suffix(".wav")
                mine.write_bytes(b"file of the person")
                with self.hold(mine):
                    self.assertIn(f"{mine.parent.name}/{mine.name}", delivery.build_delivery(self.tmp)["kept"])

    @unittest.skipUnless(CAN_LOCK, "needs BSD file flags")
    def test_a_locked_original_is_delivered_and_the_copy_has_no_lock(self):
        chflags, locked = getattr(os, "chflags"), getattr(stat, "UF_IMMUTABLE")  # noqa: B009

        def is_locked(path):
            return bool(getattr(path.lstat(), "st_flags", 0) & locked)

        for world in self.each("a", change=("other beat", "new preview")):
            with world as (_mode, change):
                self.after(change)
                part = self.path(f"{self.folder().name}.mp4.gb01234567.part")
                shutil.copy2(self.tmp / "brolls" / clip("a"), part)
                originals = [self.tmp / "brolls" / name for name in (clip("a"), "previews/a.jpg")]
                for path in (*originals, part):
                    chflags(path, locked)
                try:
                    # A link to a locked clip cannot leave its earlier place either.
                    if change == "other beat" and is_locked(self.path("")):
                        self.assertRegex(self.all_refused(), "unlock it")
                        continue
                    planned = delivery.build_delivery(self.tmp, dry_run=True)
                    self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                    self.assertFalse(part.exists())
                    copies = [path for path in self.folder().iterdir() if not path.samefile(originals[0])]
                    self.assertEqual([], [path.name for path in copies if is_locked(path)])
                finally:
                    for path in originals:
                        chflags(path, 0)
                self.assertEqual("done", self.next_step()["step"])

    def test_a_clip_that_is_read_only_already_needs_no_change(self):
        """The system refuses any `chmod` of a locked file, also one that changes nothing."""
        for world in self.each("a", modes=(HARDLINK,)):
            with (
                world,
                patch.object(Path, "chmod", side_effect=PermissionError(errno.EPERM, "locked")),
                patch.object(delivery_files, "record_warning") as warned,
            ):
                delivery.build_delivery(self.tmp)
                warned.assert_not_called()

    def test_the_lock_leaves_a_new_copy_and_its_other_flags_stay(self):
        copied = self.tmp / "copy"
        for flags, left in ((stat.UF_IMMUTABLE | stat.UF_HIDDEN, stat.UF_HIDDEN), (stat.UF_HIDDEN, None)):
            with (
                patch.object(Path, "stat", return_value=SimpleNamespace(st_flags=flags)),
                patch.object(os, "chflags", create=True) as chflags,
            ):
                effects.unlock_copy(copied)
            self.assertEqual([] if left is None else [call(copied, left)], chflags.call_args_list)

    @unittest.skipUnless(CAN_LOCK, "needs BSD file flags")
    def test_a_file_that_the_finder_locked(self):
        # `os.chflags` only exists on macOS/BSD: through `getattr` neither pyright nor pylint infers a missing member.
        chflags = getattr(os, "chflags")  # noqa: B009
        cases = (("", "other beat"), ("", "new cut"), ("contact-sheet.jpg", "new preview"), ("README.md", "new cut"))
        for world in self.each("a", modes=(COPY,), case=cases):
            with world as (_mode, (name, change)):
                file = self.tmp / "entrega" / name if name == "README.md" else self.path(name)
                self.after(change)
                chflags(file, getattr(stat, "UF_IMMUTABLE"))  # noqa: B009
                try:
                    # A new preview alone is nothing that `status` asks a `deliver` for.
                    self.assertEqual(change != "new preview", self.next_step()["blocking_human"])
                    self.assertRegex(self.all_refused(), f"{file.name}.*unlock it")
                finally:
                    chflags(file, 0)
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_an_index_with_notes_that_cannot_be_moved_does_not_lose_the_record(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.new_cut("a")
                index = self.tmp / "entrega" / "README.md"
                index.write_text("notes of the person", encoding="utf-8")
                refused = PermissionError(errno.EPERM, "held by the system", str(index))
                with (
                    patch.object(effects, "move_aside", side_effect=refused),
                    self.assertRaisesRegex(ValueError, "Could not write .*README.md"),
                ):
                    delivery.build_delivery(self.tmp)
                item = self.item("a")
                self.assertEqual(item["output"]["sha256"], item["delivery"]["sha256"])


class SameWordsTests(LockedCase):
    """`status`, the dry run and each real run say the same of what is on the disk."""

    @needs_symlink
    def test_a_rejected_clip_of_a_project_that_moved_is_still_to_be_taken_out(self):
        for world in self.each("a", modes=(SYMLINK, HARDLINK)):
            with world:
                moved = self.tmp.with_name(f"{self.tmp.name}-moved")
                self.tmp.rename(moved)
                self.tmp = moved
                self.addCleanup(force_rmtree, moved)
                media = self.path("")
                self.reject("a")
                self.assertEqual("deliver", self.next_step()["step"])
                delivery.build_delivery(self.tmp)
                self.assertFalse(os.path.lexists(media))
                self.assertEqual("done", self.next_step()["step"])

    def test_a_file_that_goes_away_during_the_check_is_a_conflict_of_that_clip_alone(self):
        real = delivery_sources.read_sheet
        for world in self.each("a", "b"):
            with world:
                sheet = self.path("contact-sheet.jpg")

                def read_sheet(preview, sheet=sheet):
                    if preview.name == "a.jpg":
                        sheet.unlink(missing_ok=True)
                    return real(preview)

                self.new_cut("b")
                with patch.object(delivery_sources, "read_sheet", read_sheet), self.assertRaises(ValueError) as caught:
                    delivery.build_delivery(self.tmp)
                self.assertRegex(str(caught.exception), f"{sheet.name} went away .* Run `deliver` again")
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())
                delivery.build_delivery(self.tmp)
                self.assertTrue(sheet.exists())

    def test_a_folder_in_the_place_of_a_text_is_reported_the_same(self):
        for world in self.each("a", modes=(COPY,), suffix=(".md", ".MD")):
            with world as (_mode, suffix):
                folder = self.folder().name
                for origin in (self.path("ORIGEM.md"), self.tmp / "entrega" / "README.md"):
                    origin.unlink()
                    place = origin.with_suffix(suffix)
                    place.mkdir()
                    (place / "mine.txt").write_bytes(b"of the person")
                    same = origin.exists()
                for _ in range(2):
                    planned = delivery.build_delivery(self.tmp, dry_run=True)["kept"]
                    self.assertEqual(planned, delivery.build_delivery(self.tmp)["kept"])
                    self.assertIn(f"{folder}/ORIGEM{'-changed.md' if same else suffix}/mine.txt", planned)

    def test_a_folder_with_a_name_that_no_new_file_needs_stops_nothing(self):
        for world in self.each("a", change=("new cut", "rejected")):
            with world as (_mode, change):
                sheet = self.path("contact-sheet.jpg")
                sheet.unlink()
                sheet.mkdir()
                preview = self.tmp / "brolls" / "previews" / "a.png"
                preview.write_bytes(b"another preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.after(change)
                delivery.build_delivery(self.tmp)
                self.assertTrue(sheet.is_dir())
                self.assertEqual("done", self.next_step()["step"])


class ClosedFolderTests(LockedCase):
    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a folder without permission")
    def test_the_dry_run_asks_for_the_permission_of_the_folder_too(self):
        """On Linux a file gets the name that it already has in any folder: only the permission says that it stays."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                media = self.path("")
                self.reject("a")
                with self.closed(self.folder(), 0o555), patch.object(delivery_sweep, "let_go"):
                    self.assertRegex(self.all_refused(), f"Could not delete .*{media.name}")

    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a folder without permission")
    def test_status_and_brief_work_with_a_rejected_clip_in_a_closed_folder(self):
        for mode in (0o000, 0o400, 0o600):
            for world in self.each("a", modes=(COPY,)):
                with world, self.subTest(permissions=oct(mode)):
                    self.reject("a")
                    with self.closed(self.folder(), mode):
                        self.assertTrue(self.next_step()["blocking_human"])
                        for command in ("status", "brief"):
                            self.assertTrue(run_cli(command, project=self.tmp)["summary"]["line"])

    def test_a_folder_that_refuses_the_new_file_is_a_conflict_of_that_clip_alone(self):
        """On Windows nothing says before the write that the folder takes no file."""
        real = effects.link
        for world in self.each("a", "b", modes=(HARDLINK,)):
            with world:
                self.new_cut("a")
                self.new_cut("b")

                def link(src, dest, **options):
                    if Path(dest).name == self.path("").name:
                        raise PermissionError(errno.EACCES, "Access is denied", str(dest))
                    real(src, dest, **options)

                with (
                    patch.object(effects, "link", link),
                    patch.object(effects, "copy_file", side_effect=PermissionError(errno.EACCES, "Access is denied")),
                    self.assertRaisesRegex(ValueError, f"Could not access [^ ]*{self.path('').name} "),
                ):
                    delivery.build_delivery(self.tmp)
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())
                self.assertEqual(b"content of clips/a.mp4", self.path("").read_bytes())
                self.assertEqual(self.item("b")["output"]["sha256"], self.item("b")["delivery"]["sha256"])

    def test_a_full_disk_still_stops_everything(self):
        for world in self.each("a", modes=(HARDLINK,)):
            with world:
                refused = OSError(errno.ENOSPC, "No space left")
                with (
                    patch.object(effects, "link", side_effect=PermissionError(errno.EACCES, "refused")),
                    patch.object(effects, "copy_file", side_effect=refused),
                    self.assertRaisesRegex(OSError, "Could not link or copy") as caught,
                ):
                    delivery_files.link_or_copy(self.tmp / "BRIEF.md", self.tmp / "copy.md")
                self.assertNotIsInstance(caught.exception, PermissionError)


if __name__ == "__main__":
    unittest.main()
