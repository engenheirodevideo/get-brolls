"""What `deliver` does when the system says no, and what of the person's it never takes for its own.

A folder without permission, a file that the system does not let go, a name that looks like the one of a copy that was
cut short: `deliver` names what is in the way, the dry run says the same before, the other clips go on, and `status`
asks for what changes something.
"""

import contextlib
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _delivery_modes import COPY, HARDLINK, SYMLINK
from _symlink import needs_symlink
from test_delivery_person_changes import PersonCase

from getbrolls import (
    delivery,
    delivery_left,
    delivery_record,
    delivery_slot,
    delivery_state,
    delivery_sweep,
    effects,
    guidance,
    status_report,
)
from getbrolls.ledger import Ledger

NOBODY_IS_REFUSED = os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0)
CHANGES = ("nothing", "other beat", "rejected", "new cut")


class LockedCase(PersonCase):
    @contextlib.contextmanager
    def closed(self, folder, mode=0o500):
        """Take permissions of the folder away while the block runs."""
        folder.chmod(mode)
        try:
            yield
        finally:
            folder.chmod(0o755)

    def old_files_of(self, name):
        return delivery_record.old_files(self.item(name))

    def next_step(self):
        """The step of `status`, with the clips of the fixture taken as checked."""
        ledger = Ledger(self.tmp, recover=False)
        state = delivery_state.read(ledger, status_report._retired_shots(self.tmp), None)
        counts = {"candidates": 2, "previews": 2, "approved": 1}
        lacking = {"permit": 0, "fetch": 0, "verify": 0}
        return guidance.next_action({"project": str(self.tmp), "counts": counts, "lacking": lacking, **state})


class WhatLooksLikeALeftoverTests(LockedCase):
    def test_a_file_of_the_person_with_the_name_of_an_unfinished_one_stays(self):
        """A date has eight digits too, and an editor or a browser gives any name: only what is in it counts."""
        names = [
            f"{name}.{token}{suffix}"
            for name, suffix in (("", ".part"), ("contact-sheet.jpg", ".part"), ("ORIGEM.md", ".tmp"))
            for token in ("20261228", "gb20261228", "20261228" * 4)
        ]
        for world in self.each("a", "b", modes=(COPY, HARDLINK), name=(*names, "README.md.20261228.tmp")):
            with world as (_mode, name):
                folder = self.folder()
                file = folder / (f"{folder.name}.mp4{name}" if name.startswith(".") else name)
                if name.startswith("README"):
                    file = folder.with_name(name)
                file.write_bytes(b"work of the person")
                for change in CHANGES:
                    self.after(change)
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(b"work of the person", file.read_bytes())

    def test_an_empty_file_goes_only_with_a_token_of_deliver_in_its_name(self):
        for world in self.each("a", modes=(COPY,), token=("20261228", "gb0a1b2c3d")):
            with world as (_mode, token):
                files = [self.path("").with_name(f"{self.path('').name}.{token}.part")]
                files.append(self.path(f"ORIGEM.md.{token}.tmp"))
                for file in files:
                    file.touch()
                delivery.build_delivery(self.tmp)
                self.assertEqual([token == "20261228"] * 2, [file.exists() for file in files])

    def test_a_note_written_in_a_text_that_a_run_left_stays(self):
        for world in self.each("a", modes=(COPY,), change=("nothing", "rejected")):
            with world as (_mode, change):
                left = self.path("ORIGEM.md").with_name(f"ORIGEM.md.{'0a1b2c3d' * 4}.tmp")
                left.write_bytes(self.path("ORIGEM.md").read_bytes() + b"\nMy note.\n")
                self.after(change)
                delivery.build_delivery(self.tmp)
                self.assertIn(b"My note.", left.read_bytes())

    def test_another_take_next_to_the_clip_is_no_conflict(self):
        """`<folder>-2.mp4` is a name of `deliver`, and there is one clip in the beat: with no record, it is a take."""
        for world in self.each("a", change=CHANGES):
            with world as (_mode, change):
                take = self.path("-2")
                take.write_bytes(b"another take")
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                for _ in range(2):
                    self.assertIn(f"{take.parent.name}/{take.name}", delivery.build_delivery(self.tmp)["kept"])
                    self.assertEqual(b"another take", take.read_bytes())
                self.assertNotEqual("deliver", self.next_step()["step"])

    def test_the_text_next_to_a_take_of_the_person_stays_with_it(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                text = self.path("ORIGEM-2.md")
                text.write_bytes(self.path("ORIGEM.md").read_bytes())
                self.path("-2").write_bytes(b"another take")
                self.assertIn(f"{text.parent.name}/{text.name}", delivery.build_delivery(self.tmp)["kept"])
                self.assertTrue(text.exists())

    def test_the_text_of_another_clip_says_nothing_of_the_one_next_to_it(self):
        """The person moved a text of `deliver` next to a clip: its facts are about the clip that it came from."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                first, second = self.path("ORIGEM.md"), self.path("ORIGEM-2.md")
                first.write_bytes(second.read_bytes())
                left = delivery_left.Left(self.tmp / "entrega", [], [], lambda _c: None)
                self.assertEqual({}, left._origin(self.path("")))
                self.assertTrue(left._origin(self.path("-2")))


class NoPermissionTests(LockedCase):
    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a folder without permission")
    def test_a_folder_of_the_plan_without_permission_is_named_and_the_others_go_on(self):
        for mode in (0o500, 0o000, 0o300, 0o400):
            for world in self.each("a", modes=(COPY, HARDLINK)):
                with world, self.subTest(permissions=oct(mode)):
                    folder = self.folder()
                    self.new_cut("a")
                    with self.closed(folder, mode):
                        for _ in range(2):
                            said = self.all_refused()
                            self.assertEqual(1, said.count("no permission to read and write"), said)
                            self.assertIn(folder.name, said)
                        do = self.next_step()
                        self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]))
                        self.assertIn("no permission to read and write", do["why"])
                    self.assertEqual(b"content of clips/a.mp4", self.path("").read_bytes())
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(b"new cut of a", self.path("").read_bytes())
                    self.assertEqual("done", self.next_step()["step"])

    def test_the_whole_delivery_without_permission_is_refused_before_anything(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.new_cut("a")
                before = self.path("").read_bytes()
                with patch.object(delivery_slot, "usable", return_value=False):
                    for dry_run in (True, False):
                        with self.assertRaisesRegex(delivery_slot.LockedFolderError, "read and write in .*entrega,"):
                            delivery.build_delivery(self.tmp, dry_run=dry_run)
                    self.assertTrue(self.next_step()["blocking_human"])
                self.assertEqual(before, self.path("").read_bytes())

    def test_a_refusal_that_nothing_foresaw_is_of_one_clip_and_a_full_disk_is_of_everything(self):
        real = delivery._check
        for world in self.each("a", "b", modes=(COPY,), number=(errno.EACCES, errno.ENOSPC)):
            with world as (_mode, number):
                locked = self.path("contact-sheet.jpg")

                def check(ctx, entry, number=number, locked=locked):
                    if entry.slot[1] == "":
                        raise OSError(number, os.strerror(number), str(locked))
                    return real(ctx, entry)

                self.new_cut("b")
                with patch.object(delivery, "_check", check):
                    if number == errno.ENOSPC:
                        with self.assertRaises(OSError):
                            delivery.build_delivery(self.tmp)
                        continue
                    self.assertRegex(self.all_refused(), "Could not access .*contact-sheet.jpg")
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())

    def test_a_refusal_that_names_no_file_still_says_what_to_do(self):
        for world in self.each("a", modes=(COPY,)):
            with world, patch.object(delivery, "_check", side_effect=PermissionError(errno.EACCES, "refused")):
                self.assertIn("Could not access a file of this clip (refused). Close it", self.all_refused())

    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a folder without permission")
    def test_what_has_to_leave_a_folder_without_permission_is_named_until_it_can(self):
        for world in self.each("a", "b", modes=(COPY, HARDLINK), change=("other beat", "rejected")):
            with world as (_mode, change):
                old = self.folder()
                clips, sheets = sorted(old.glob("*.mp4")), sorted(old.glob("*.jpg"))
                self.after(change)
                with self.closed(old):
                    for _ in range(2):
                        said = self.all_refused()
                        if change == "other beat":
                            for media in clips:
                                self.assertRegex(said, f"Could not delete [^ ]*{media.name}, which is no longer in")
                            self.assertEqual(len(clips), said.count("Could not delete"), "the rest goes with its clip")
                        else:
                            # The clip of the plan in that folder already says it.
                            self.assertEqual(1, said.count("no permission to read and write"), said)
                            self.assertNotIn("Could not delete", said)
                        self.assertTrue(self.next_step()["blocking_human"])
                    self.assertTrue(all(path.exists() for path in (*clips, *sheets)))
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])
                self.assertEqual(change == "rejected", old.exists())

    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a folder without permission")
    def test_a_folder_without_permission_is_said_once_with_a_clip_that_has_to_leave_it(self):
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                self.reject("b")
                with self.closed(self.folder()):
                    said = self.all_refused()
                    self.assertEqual(1, said.count("no permission to read and write"), said)
                    self.assertNotIn("Could not delete", said)
                delivery.build_delivery(self.tmp)
                self.assertFalse(self.path("-2").exists())

    def test_a_disk_that_fails_while_the_folder_is_read_is_a_conflict_and_the_record_is_saved(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.new_cut("a")
                error = OSError(errno.EIO, os.strerror(errno.EIO), str(self.folder()))
                with patch.object(delivery, "_sweep", side_effect=error):
                    self.assertRegex(self.all_refused(), f"Could not read [^ ]*{self.folder().name} ")
                item = self.item("a")
                self.assertEqual(item["output"]["sha256"], item["delivery"]["sha256"])

    def test_a_clip_that_the_system_does_not_let_go_is_a_conflict_with_the_reason(self):
        remove = delivery_sweep.thaw_unlink
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                old = self.folder()
                self.after("other beat")

                def refuse(path, folder=old.name):
                    if path.suffix == ".mp4" and path.parent.name == folder:
                        raise PermissionError(errno.EACCES, "open in another program", str(path))
                    remove(path)

                with (
                    patch.object(delivery_sweep, "thaw_unlink", refuse),
                    self.assertRaisesRegex(ValueError, "Could not delete .*open in another program"),
                ):
                    delivery.build_delivery(self.tmp)
                self.assertEqual("deliver", self.next_step()["step"])
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())
                self.assertEqual("done", self.next_step()["step"])


class TheEarlierPlaceTests(LockedCase):
    def test_a_conflict_about_the_sheet_alone_does_not_keep_the_earlier_place(self):
        """A run was killed before the record: the clip is already in its new place, and the old one can go."""
        for world in self.each("a"):
            with world:
                old = self.folder()
                self.after("other beat")
                with (
                    patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    delivery.build_delivery(self.tmp)
                (new,) = (path for path in self.folders() if path != old)
                sheet = new / "contact-sheet.jpg"
                sheet.unlink()
                sheet.write_bytes(b"notes of the person")
                self.assertIn(sheet.name, self.all_refused())
                self.assertFalse(old.exists())
                self.assertEqual(b"notes of the person", sheet.read_bytes())

    def test_another_sheet_in_the_new_place_is_named_until_it_leaves(self):
        """The run that was killed left the sheet there, and only the record of the earlier place knows which one."""
        for world in self.each("a", "b"):
            with world:
                old = self.folder()
                self.after("other beat")
                with (
                    patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    delivery.build_delivery(self.tmp)
                (new,) = (path for path in self.folders() if path != old)
                sheet = new / "contact-sheet.jpg"
                sheet.write_bytes((new / "contact-sheet-2.jpg").read_bytes())
                self.new_preview("a")
                for _ in range(3):
                    self.assertIn(f"{new.name}/{sheet.name}", self.all_refused())
                sheet.rename(self.tmp / "sheet.jpg")
                delivery.build_delivery(self.tmp)
                self.assertEqual(b"new preview", sheet.read_bytes())

    def test_a_text_that_is_not_there_says_nothing_after_the_run_wrote_it_again(self):
        """The dry run and the real one judge the files by what they found, and not by the new `ORIGEM.md`."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                self.path("ORIGEM.md").unlink()
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(self.path("contact-sheet-2.jpg").read_bytes())
                (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"another preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                self.assertNotIn("conflicts", planned)
                self.assertEqual(planned["removed"], delivery.build_delivery(self.tmp)["removed"])
                self.assertFalse(sheet.exists())

    @needs_symlink
    def test_the_next_run_says_the_same_of_a_link_to_the_very_clip(self):
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world:
                media = self.path("")
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                self.add_a_note()
                self.take_away(media)
                media.symlink_to(self.tmp / "brolls" / "clips" / "a.mp4")
                self.after("other beat")
                said = self.all_refused()
                self.assertIn(media.name, said)
                self.assertEqual(said, self.all_refused())

    def test_the_next_run_still_knows_the_link_to_the_earlier_cut(self):
        for world in self.each("a", modes=(SYMLINK,)):
            with world:
                old, media = self.folder(), self.path("")
                self.new_cut("a")
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                self.add_a_note()
                self.after("other beat")
                said = self.all_refused()
                self.assertNotIn(media.name, said)
                self.assertEqual(said, self.all_refused())
                (old / "contact-sheet.jpg").rename(self.tmp / "notes.jpg")
                delivery.build_delivery(self.tmp)
                self.assertFalse(media.is_symlink())

    def test_a_clip_that_moved_without_its_sheet_has_none_on_record(self):
        for world in self.each("a"):
            with world:
                old = self.folder()
                (self.tmp / "brolls" / "previews" / "a.jpg").unlink()
                self.after("other beat")
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())
                self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                mine = self.path("contact-sheet.jpg")
                mine.write_bytes(b"a picture of the person")
                self.assertIn(f"{mine.parent.name}/{mine.name}", delivery.build_delivery(self.tmp)["kept"])

    def test_the_next_run_says_the_same_of_what_stayed(self):
        for world in self.each("a", "b"):
            with world:
                old, first, second = self.folder(), self.path(""), self.path("-2")
                between = old / "between"
                for path, name in ((first, between), (second, first), (between, second)):
                    path.rename(name)
                for name in ("ORIGEM.md", "ORIGEM-2.md"):
                    self.path(name).unlink()
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                self.after("other beat")
                said = self.all_refused()
                for path in (first, second, old / "contact-sheet.jpg"):
                    self.assertIn(path.relative_to(self.tmp).as_posix(), said)
                self.assertEqual(said, self.all_refused())
                for number, path in enumerate((first, second, old / "contact-sheet.jpg")):
                    path.rename(self.tmp / f"mine-{number}")
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())

    @needs_symlink
    def test_a_link_put_in_the_place_of_what_stayed_is_still_of_the_person(self):
        """Also when the record is of an earlier version, which had no sha256 of the clip."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                media = self.path("")
                self.of_an_earlier_version()
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                self.after("other beat")
                self.assertNotIn(media.name, self.all_refused())
                self.take_away(media)
                media.symlink_to(self.tmp / "brolls" / "clips" / "b.mp4")
                self.assertIn(media.name, self.all_refused())
                self.assertTrue(media.is_symlink())

    def test_an_edited_sheet_is_named_until_it_leaves_when_the_new_preview_has_another_extension(self):
        for world in self.each("a", "b", change=("nothing", "rejected")):
            with world as (_mode, change):
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(b"notes of the person")
                preview = self.tmp / "brolls" / "previews" / "a.png"
                preview.write_bytes(b"another preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.assertIn(sheet.name, self.all_refused())
                self.assertEqual(b"another preview", sheet.with_suffix(".png").read_bytes())
                self.after(change)
                for _ in range(2):
                    self.assertIn(sheet.name, self.all_refused())
                    self.assertTrue(self.next_step()["blocking_human"])
                sheet.rename(self.tmp / "notes.jpg")
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])
                self.assertEqual({}, self.old_files_of("a"))


class TheNextStepTests(LockedCase):
    def test_a_clip_that_the_plan_puts_in_another_place_is_not_done(self):
        for world in self.each("a", "b", change=("other beat", "rejected")):
            with world as (_mode, change):
                self.assertEqual("done", self.next_step()["step"])
                self.after(change)
                do = self.next_step()
                self.assertEqual(("deliver", False), (do["step"], do["blocking_human"]))
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_a_brief_that_is_not_valid_does_not_stop_status(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                (self.tmp / "BRIEF.md").write_text("no brief here", encoding="utf-8")
                self.assertEqual("done", self.next_step()["step"])


class TheDryRunSaysItTests(LockedCase):
    def test_the_text_that_the_real_run_keeps_under_another_name_is_said_before(self):
        for world in self.each("a", modes=(COPY,), name=("ORIGEM.md", "README.md")):
            with world as (_mode, name):
                text = self.tmp / "entrega" / name if name == "README.md" else self.path(name)
                text.write_text("notes of the person", encoding="utf-8")
                kept = text.with_name(f"{text.stem}-changed.md")
                planned = run_cli("deliver", "--dry-run", project=self.tmp)
                self.assertFalse(kept.exists())
                self.assertNotIn("aside", planned)
                (warning,) = [w for w in planned["warnings"] if w["code"] == "DELIVERY_KEPT_ASIDE"]
                self.assertIn(f"`deliver` will keep it as `{kept.name}`", warning["message"])
                done = run_cli("deliver", project=self.tmp)
                self.assertEqual(planned["kept"], done["kept"])
                (warning,) = [w for w in done["warnings"] if w["code"] == "DELIVERY_KEPT_ASIDE"]
                self.assertIn(f"it is now `{kept.name}`", warning["message"])
                self.assertEqual("notes of the person", kept.read_text(encoding="utf-8"))
                self.assertNotIn("warnings", run_cli("deliver", "--dry-run", project=self.tmp))

    def test_a_write_that_was_interrupted_is_said_to_be_left_out(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                pending = "This does not count an interrupted write"
                self.assertNotIn(pending, run_cli("deliver", "--dry-run", project=self.tmp)["summary"]["line"])
                ledger = Ledger(self.tmp, recover=False)
                ledger.recovered = True
                self.assertIn(pending, status_report.deliver_report(ledger, None, True)["summary"]["line"])
                self.assertNotIn(pending, status_report.deliver_report(ledger, None, False)["summary"]["line"])


class MovingATextAsideTests(unittest.TestCase):
    def test_a_run_that_was_killed_between_the_two_steps_leaves_no_second_copy(self):
        # pylint: disable-next=consider-using-with
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        text = root / "ORIGEM.md"
        text.write_text("notes", encoding="utf-8")
        kept = root / "ORIGEM-changed.md"
        kept.hardlink_to(text)
        self.assertEqual(kept, effects.move_aside(text))
        self.assertEqual([kept.name], [path.name for path in root.iterdir()])
        text.write_text("other notes", encoding="utf-8")
        self.assertEqual("ORIGEM-changed-2.md", effects.move_aside(text).name)
        self.assertEqual("notes", kept.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
