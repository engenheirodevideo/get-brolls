"""Every `deliver` after a problem says the same of the same files, and forgets none of what it left there.

A first run that finds a changed clip takes it out of the plan, so the next ones find its files by another way. The
words, the names and the order do not depend on it.
"""

import errno
import itertools
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _delivery_modes import COPY, HARDLINK, MODES, SYMLINK, delivery_mode
from _symlink import needs_symlink
from test_delivery_cut_short import ALL_CHANGES, CutShortCase
from test_delivery_locked import NOBODY_IS_REFUSED

from getbrolls import (
    delivery,
    delivery_record,
    delivery_sources,
    delivery_sweep,
    effects,
    fetch_commands,
    layout,
)
from getbrolls.ledger import Ledger, digest

MINE, NOTES = b"export of the person", b"notes of the person"
LINKED = tuple(mode for mode in MODES if mode != COPY)


class EveryRunCase(CutShortCase):
    def runs(self, count=3):
        """What each of the next runs says, which is what its dry run said."""
        return [self.all_refused() for _ in range(count)]

    def clip_of(self, name):
        return self.tmp / "brolls" / self.item(name)["output"]["path"]

    def save(self, path, data=MINE):
        """The person exports another file over this one: it is no longer the other name of any file."""
        path.chmod(0o644)
        path.unlink()
        path.write_bytes(data)

    def write_in_place(self, path, data=MINE):
        path.chmod(0o644)
        path.write_bytes(data)

    def not_approved(self, name):
        waiting = {"status": "pending", "by": None, "at": None, "revision": None}
        self.change(name, lambda c: c.update(approval=waiting))


class SameNamesTests(EveryRunCase):
    def test_a_changed_clip_and_the_notes_in_its_sheet_are_named_in_every_run(self):
        """By the clip that leaves the plan, then by the one that takes its names, or in the cleaning."""
        cases = itertools.product((("a",), ("a", "b"), ("a", "b", "c")), ("nothing", "other beat"), (True, False))
        for names, change, recorded in cases:
            for world in self.each(*names, modes=LINKED):
                with world, self.subTest(names=names, change=change, recorded=recorded):
                    if not recorded:  # as up to 2.6.2: nothing says that a `deliver` left this sheet there
                        self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                    media, sheet = self.path(""), self.path("contact-sheet.jpg")
                    self.write_in_place(self.clip_of("a"))
                    sheet.write_bytes(NOTES)
                    self.after(change)
                    for said in self.runs():
                        places = [said.find(text) for text in ("a.mp4 changed after it was collected", sheet.name)]
                        self.assertNotEqual(-1, places[0], said)
                        self.assertEqual(recorded, places[1] > places[0], said)
                        self.assertEqual(1 if recorded else 0, said.count(sheet.name))
                    self.assertEqual((MINE, NOTES), (media.read_bytes(), sheet.read_bytes()))

    def test_a_sheet_that_is_not_there_any_more_is_not_named(self):
        for world in self.each("a", "b", modes=LINKED):
            with world:
                self.write_in_place(self.clip_of("a"))
                self.path("contact-sheet.jpg").rename(self.tmp / "mine.jpg")
                for said in self.runs():
                    self.assertIn("a.mp4 changed after it was collected", said)
                    self.assertNotIn("contact-sheet", said)

    def test_a_sheet_that_stops_the_next_clip_is_named_once(self):
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                self.path("contact-sheet.jpg").write_bytes(NOTES)
                self.reject("a")
                for said in self.runs():
                    self.assertEqual(1, said.count("contact-sheet.jpg"), said)
                    conflicts = self.index().split("## Conflicts", 1)[1]
                    self.assertEqual(1, conflicts.count("contact-sheet.jpg"), conflicts)

    def test_the_last_copy_of_an_earlier_cut_does_not_hide_the_changed_clip(self):
        """The changed clip comes first, and leaves the plan with it; then the file that nothing else is a copy of."""
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world:
                old, data = self.path(""), self.path("").read_bytes()
                self.take_away(self.clip_of("a"))
                self.new_cut("a")
                self.write_in_place(self.clip_of("a"))
                self.move_to_other_beat()
                first, *others = self.runs()
                self.assertIn("a-r2.mp4 changed after it was collected", first)
                self.assertNotIn("Move it out", first)
                for said in others:
                    self.assertIn(f"{old.name} is an earlier clip", said)
                    self.assertIn("may be the only copy", said)
                self.assertEqual(data, old.read_bytes())

    def test_two_swapped_sheets_are_named_in_every_run_with_the_record_of_the_earlier_place(self):
        """An earlier manifest came back from a backup: it says where the clips were before the beat changed."""
        for world in self.each("a", "b", "c"):
            with world:
                manifest = self.tmp / "brolls" / "manifest.json"
                backup = manifest.read_bytes()
                self.move_to_other_beat()
                self.deliver()
                manifest.write_bytes(backup)
                sheets = [self.path(name) for name in ("contact-sheet.jpg", "contact-sheet-2.jpg")]
                swapped = [path.read_bytes() for path in reversed(sheets)]
                for path, data in zip(sheets, swapped, strict=True):
                    path.write_bytes(data)
                runs = self.runs()
                self.assertEqual(1, len(set(runs)), runs)
                self.assertEqual([1, 1], [runs[0].count(path.name) for path in sheets])
                self.assertEqual(swapped, [path.read_bytes() for path in sheets])

    def test_the_sheet_of_a_rejected_shot_over_another_one_is_never_taken_for_notes(self):
        """The record of the rejected shot, the only one that knows the copy, goes away in the first run."""
        for world in self.each("a", "b", "c", stopped=(False, True)):
            with world as (_mode, stopped):
                for origin in self.folder().glob("ORIGEM*.md"):
                    self.take_away(origin)
                self.put("", MINE)
                self.reject("a")
                if stopped:
                    self.all_refused()
                copied, own = self.path("contact-sheet-2.jpg").read_bytes(), self.path("contact-sheet.jpg")
                self.take_away(own)
                own.write_bytes(copied)
                self.reject("b")
                runs = self.runs()
                self.assertEqual(1, len(set(runs)), runs)
                self.assertNotIn(own.name, runs[0])

    def test_the_file_that_takes_the_place_with_another_extension_names_the_whole_set_too(self):
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                other = self.clip_of("b").with_suffix(".mov")
                self.clip_of("b").rename(other)
                self.change("b", lambda c: c["output"].update(path="clips/b.mov"))
                self.change("b", lambda c: c["preview"].update(contact_sheet_path=None))
                media, sheet = self.path(""), self.path("contact-sheet.jpg")
                self.save(media)
                sheet.write_bytes(NOTES)
                self.reject("a")
                for said in self.runs():
                    self.assertLess(said.index(media.name), said.index(sheet.name))
                    self.assertEqual(1, said.count(sheet.name))

    def test_a_sheet_of_the_same_clip_waits_for_the_file_that_is_in_the_way(self):
        """The clip stays in the plan, so its sheet has a check of its own, after the media is out of the way."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.save(self.path(""))
                self.path("contact-sheet.jpg").write_bytes(NOTES)
                self.assertEqual(1, len(set(self.runs())))
                self.assertNotIn("contact-sheet", self.all_refused())
                self.path("").rename(self.tmp / "mine.mp4")
                self.assertIn("contact-sheet.jpg", self.all_refused())

    def test_the_intact_copy_at_the_earlier_place_is_named_from_the_first_run_on(self):
        for world in self.each("a", "b", modes=(HARDLINK, COPY)):
            with world:
                old, clip = self.path(""), self.clip_of("a")
                self.save(clip)
                self.move_to_other_beat()
                runs = self.runs()
                self.assertEqual(1, len(set(runs)), runs)
                self.assertIn(f"entrega/{old.parent.name}/{old.name} is the intact copy", runs[0])
                self.assertIn(f"- `{old.parent.name}/{old.name}`", self.index().split("## Conflicts", 1)[1])
                self.assertTrue(self.item("a")["output"]["verified"])
                clip.write_bytes(old.read_bytes())
                self.deliver()
                self.assertFalse(old.parent.exists())

    def test_an_earlier_cut_of_deliver_is_not_called_an_edit(self):
        for world in self.each("a", "b"):
            with world:
                self.new_cut("a")
                self.write_in_place(self.clip_of("a"))
                before = self.path("").read_bytes()
                runs = self.runs()
                self.assertEqual(1, len(set(runs)), runs)
                self.assertIn("a-r2.mp4 changed after it was collected", runs[0])
                self.assertIn("`fetch --candidate", runs[0])
                self.assertNotIn("is different from it too", runs[0])
                self.assertEqual(before, self.path("").read_bytes())
                self.save(self.path(""), NOTES)
                self.assertIn("is different from it too", self.all_refused())
                self.assertEqual(NOTES, self.path("").read_bytes())


class CollectedAgainTests(EveryRunCase):
    """`fetch` wrote other bytes in the file where a symbolic link of `deliver` leads, and then another cut came."""

    def collect(self, name, clip, data):
        """What `fetch` does with a new clip, from the provisional file on."""
        ledger = Ledger(self.tmp)
        c = next(c for c in ledger.data["items"] if c["source_id"] == name)
        staged = layout.staged_clip(self.tmp / "brolls" / "clips" / clip)
        staged.write_bytes(data)
        c["output"] = {"path": f"clips/{clip}", "sha256": digest(staged), "verified": True}
        there = staged.with_name(clip)
        fetch_commands._publish_clip(ledger, c, staged, [there] if there.exists() else [])

    @needs_symlink
    def test_the_link_is_of_deliver_after_one_more_cut(self):
        for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                old = self.path("")
                self.write_in_place(self.clip_of("a"))
                self.collect("a", "a.mp4", b"encoded again")
                self.assertEqual(digest(old), self.item("a")["delivery"]["sha256"])
                self.collect("a", "a-r2.mp4", b"another cut")
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertNotEqual(b"encoded again", old.read_bytes() if old.exists() else None)

    @needs_symlink
    def test_so_is_one_that_stayed_at_an_earlier_place(self):
        for world in self.each("a", modes=(SYMLINK,)):
            with world:
                old, sheet = self.path(""), self.path("contact-sheet.jpg")
                sheet.write_bytes(NOTES)
                self.move_to_other_beat()
                self.assertIn(sheet.name, self.all_refused())
                self.collect("a", "a.mp4", b"encoded again")
                self.collect("a", "a-r2.mp4", b"another cut")
                self.assertNotIn(old.name, self.all_refused())
                sheet.rename(self.tmp / "mine.jpg")
                self.deliver()
                self.assertFalse(old.parent.exists())

    @needs_symlink
    def test_the_record_of_any_other_file_stays_as_it_was(self):
        """A copy or a hardlink keeps its bytes, and a link to another file does not follow the clip."""
        for mode, name in ((COPY, None), (HARDLINK, None), (SYMLINK, "a-r2.mp4"), (HARDLINK, "a.mp4")):
            for world in self.each("a", modes=(mode,)):
                with world, self.subTest(link=name):
                    before = self.item("a")["delivery"]["sha256"]
                    if name:
                        self.take_away(self.path(""))
                        self.path("").symlink_to(self.clip_of("a").with_name(name))
                    self.collect("a", "a.mp4", b"encoded again")
                    want = {"method": None, "last_method": mode, "sha256": before}
                    self.assertEqual(want, {key: self.item("a")["delivery"][key] for key in want})


class OnlyCopyTests(EveryRunCase):
    """The person keeps only the file of `entrega/`, and a link to it in the project."""

    def leaves(self, change):
        {
            "retired": self.retire,
            "rejected": lambda: self.reject("a"),
            "not approved": lambda: self.not_approved("a"),
            "not checked": lambda: self.change("a", lambda c: c["output"].update(verified=False)),
        }[change]()

    def put_a_link(self, path, target):
        path.chmod(0o644)
        path.unlink()
        path.symlink_to(target)

    @needs_symlink
    def test_the_clip_and_the_sheet_stay_and_are_named(self):
        for name, change in itertools.product(
            ("", "contact-sheet.jpg"), ("retired", "rejected", "not approved", "not checked")
        ):
            for world in self.each("a", modes=(COPY,)):
                with world, self.subTest(name=name, change=change):
                    file = self.path(name)
                    data = file.read_bytes()
                    source = self.tmp / "brolls" / "previews" / "a.jpg" if name else self.clip_of("a")
                    self.put_a_link(source, file)
                    self.leaves(change)
                    if change == "rejected" and not name:
                        # The record of a rejected shot has no path of a clip; the folder of the clips has the link.
                        self.assertIsNone(self.item("a")["output"]["path"])
                    runs = self.runs()
                    self.assertEqual(1, len(set(runs)))
                    self.assertIn(
                        f"{file.parent.name}/{file.name} is an earlier {'contact sheet' if name else 'clip'}", runs[0]
                    )
                    self.assertIn("may be the only copy", runs[0])
                    self.assertEqual(data, source.read_bytes())
                    file.rename(self.tmp / file.name)
                    self.deliver()
                    self.assertFalse(file.parent.exists())

    @needs_symlink
    def test_the_sheet_stays_too_when_its_clip_goes_to_another_beat(self):
        for world in self.each("a", "b"):
            with world:
                sheet = self.path("contact-sheet.jpg")
                self.put_a_link(self.tmp / "brolls" / "previews" / "a.jpg", sheet)
                self.move_to_other_beat()
                for said in self.runs():
                    self.assertIn(f"{sheet.parent.name}/{sheet.name} is an earlier contact sheet", said)
                self.assertEqual(b"content of previews/a.jpg", sheet.read_bytes())

    @needs_symlink
    def test_the_only_copy_of_a_sheet_has_no_proof_in_its_name(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                sheet = self.path("contact-sheet.jpg")
                ctx = delivery._DeliverCtx(Ledger(self.tmp, recover=False), self.tmp / "entrega", True)
                self.assertEqual(digest(sheet)[:8], delivery._proof_in_name(ctx, sheet))
                self.put_a_link(self.tmp / "brolls" / "previews" / "a.jpg", sheet)
                ctx = delivery._DeliverCtx(Ledger(self.tmp, recover=False), self.tmp / "entrega", True)
                self.assertIsNone(delivery._proof_in_name(ctx, sheet))

    @needs_symlink
    def test_a_preview_that_is_a_link_is_not_delivered(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                preview = self.tmp / "brolls" / "previews" / "a.jpg"
                ledger = Ledger(self.tmp, recover=False)
                self.assertEqual(preview, delivery_sources.sheet_file(ledger, self.item("a")))
                other = preview.with_name("other.jpg")
                other.write_bytes(preview.read_bytes())
                self.put_a_link(preview, other)
                self.assertIsNone(delivery_sources.sheet_file(ledger, self.item("a")))

    @needs_symlink
    def test_only_a_plain_path_inside_the_project_is_a_file_of_it(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                ledger, elsewhere = Ledger(self.tmp, recover=False), self.tmp / "elsewhere"
                elsewhere.mkdir()
                (elsewhere / "a.mp4").write_bytes(self.clip_of("a").read_bytes())
                (self.tmp / "brolls" / "away").symlink_to(elsewhere, target_is_directory=True)
                self.assertEqual(self.clip_of("a"), delivery_sources._path_in_brolls(ledger, "clips/a.mp4"))
                for value in ("clips/../clips/a.mp4", "../elsewhere/a.mp4", "away/a.mp4", "clips\\a.mp4", "", None, 5):
                    with self.subTest(value=value):
                        self.assertIsNone(delivery_sources._path_in_brolls(ledger, value))

    @needs_symlink
    def test_a_link_to_a_file_outside_the_delivery_is_a_copy(self):
        """An archive on another disk: the file is there, so the one in `entrega/` can go."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                file, archive = self.path(""), self.tmp / "archive.mp4"
                archive.write_bytes(file.read_bytes())
                self.put_a_link(self.clip_of("a"), archive)
                self.leaves("retired")
                self.deliver()
                self.assertFalse(file.parent.exists())


class WhatCouldNotGoTests(EveryRunCase):
    """The system did not let a leftover go in one run: the next one tries again, and still knows whose it is."""

    def refusing(self, name, chosen):
        """`effects.<name>` or `Path.unlink` fails, as with a file or a folder that a program has open on Windows."""
        real = getattr(effects, name) if name == "rmdir" else delivery_sweep.thaw_unlink

        def call(path, *args):
            if chosen(path):
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real(path, *args)

        return patch.object(effects if name == "rmdir" else delivery_sweep, name, call)

    def test_an_empty_folder_goes_in_the_next_run(self):
        for world in self.each("a", "b", change=("other beat", "rejected", "retired")):
            with world as (_mode, change):
                old = self.folder()
                if change == "retired":
                    self.retire()
                else:
                    self.reject("b")
                    self.after(change)
                with self.refusing("rmdir", lambda path, old=old: path == old):
                    for _ in range(2):
                        self.deliver()
                        self.assertEqual([], list(old.iterdir()))
                        self.assertEqual("done", self.next_step()["step"])
                        self.assertNotIn("stopped", self.records())
                self.assertIn(old.name, delivery.build_delivery(self.tmp)["removed"])
                self.assertFalse(old.exists())
                self.assertNotIn("old_files", self.records())
                self.assertEqual(change == "other beat", "delivery" in self.item("a"))

    def test_a_folder_that_the_person_uses_since_then_stays(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                old = self.folder()
                self.move_to_other_beat()
                with self.refusing("rmdir", lambda path, old=old: path == old):
                    self.deliver()
                (old / "notes.txt").write_bytes(NOTES)
                self.deliver()
                self.assertNotIn("old_files", self.records())
                (old / "notes.txt").unlink()
                self.deliver()
                self.assertTrue(old.exists())

    @needs_symlink
    def test_a_folder_that_became_a_link_is_not_the_empty_one(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                old, mine = self.folder(), self.tmp / "mine"
                mine.mkdir()
                self.move_to_other_beat()
                with self.refusing("rmdir", lambda path, old=old: path == old):
                    self.deliver()
                old.rmdir()
                old.symlink_to(mine, target_is_directory=True)
                self.deliver()
                self.assertNotIn("old_files", self.records())
                self.assertTrue(old.is_symlink() and mine.is_dir())

    def leftover(self):
        return [path for path in self.folder().iterdir() if path.name.endswith(".old.part")]

    def left_by_a_run(self, name="contact-sheet.jpg"):
        """A run that died with the old contact sheet under its provisional name, or `None` when there is none."""
        for change in range(1, ALL_CHANGES):
            died = self.cut_at(change)
            if left := [path for path in self.leftover() if path.name.startswith(name)]:
                return left[0]
            if not died:
                break
        return None

    def test_the_old_sheet_of_a_run_that_was_cut_short_goes_when_the_system_lets_it(self):
        for world in self.each("a", "b"):
            with world:
                self.new_preview("a")
                left = self.left_by_a_run()
                assert left
                with self.refusing("thaw_unlink", lambda path, left=left: path == left):
                    for _ in range(2):
                        self.deliver()
                        self.assertTrue(left.exists())
                self.deliver()
                self.assertEqual([], self.leftover())

    def test_one_that_the_person_changed_stays(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.new_preview("a")
                left = self.left_by_a_run()
                assert left
                left.write_bytes(NOTES)
                for _ in range(2):
                    self.deliver()
                    self.assertEqual(NOTES, left.read_bytes())

    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a file that it cannot read")
    def test_one_that_cannot_be_read_stays(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                self.new_preview("a")
                left = self.left_by_a_run()
                assert left
                left.chmod(0)
                self.deliver()
                self.assertTrue(left.exists())
                left.chmod(0o644)
                self.deliver()
                self.assertFalse(left.exists())

    def test_only_a_name_of_deliver_for_an_old_file_is_a_proof(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                sheet = self.path("contact-sheet.jpg")
                token = f"gb{digest(sheet)[:8]}"
                self.assertTrue(delivery_sweep._proved_by_name(sheet, ".old.part", token))
                for suffix, name in ((".part", token), (".old.part", "gb00000000"), (".old.part", None)):
                    self.assertFalse(delivery_sweep._proved_by_name(sheet, suffix, name))

    def test_a_sheet_that_may_have_a_note_has_no_proof_in_its_name(self):
        """An earlier version linked it, and the note is in both: it is the only one after a new preview."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world as (mode, _):
                self.link_the_sheets(mode)
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(NOTES)
                ctx = delivery._DeliverCtx(Ledger(self.tmp, recover=False), self.tmp / "entrega", True)
                self.assertTrue(delivery._known_sheet(ctx, sheet))
                self.assertIsNone(delivery._proof_in_name(ctx, sheet))

    def test_the_name_with_the_proof_is_used_only_when_it_is_free(self):
        for world in self.each("a", modes=(COPY,)):
            with world:
                sheet = self.path("contact-sheet.jpg")
                named = sheet.with_name(f"{sheet.name}.gb{digest(sheet)[:8]}.old.part")
                named.write_bytes(NOTES)
                self.new_preview("a")
                self.deliver()
                self.assertEqual((NOTES, b"new preview"), (named.read_bytes(), sheet.read_bytes()))


class RecordTests(EveryRunCase):
    def test_a_clip_that_waits_for_another_one_is_not_announced(self):
        """The first clip left, and its file is an edit now: the second one cannot move up, and the third one waits."""
        for world in self.each("a", "b", "c", modes=(COPY,)):
            with world:
                self.reject("a")
                self.save(self.path(""))
                self.cut_before_the_sweep()
                self.assertEqual([0, 0, 0], [len(delivery_record.placing(self.item(name))) for name in "abc"])
                self.assertIn("still belongs to", self.all_refused())

    def test_a_clip_that_cannot_go_in_forgets_the_files_that_are_gone(self):
        for world in self.each("a"):
            with world:
                self.move_to_other_beat()
                self.cut_before_the_sweep()
                self.assertTrue(delivery_record.placing(self.item("a")))
                new = next(path for path in self.folders() if "small" in path.name)
                new.rename(self.tmp / "away")
                self.clip_of("a").rename(self.tmp / "a.mp4")
                self.assertIn("is missing", self.all_refused())
                self.assertNotIn("placing", self.records())

    @needs_symlink
    def test_a_link_that_a_run_left_is_on_record_as_a_link_wherever_it_stays(self):
        """Delivered by hardlink; the run that was cut short made a link; the notes in the sheet then keep the set."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world, delivery_mode(SYMLINK):
                self.new_cut("a")
                self.cut_before_the_sweep()
                media, sheet = self.path(""), self.path("contact-sheet.jpg")
                self.assertTrue(media.is_symlink())
                sheet.write_bytes(NOTES)
                self.move_to_other_beat()
                runs = self.runs()
                self.assertEqual(1, len(set(runs)))
                self.assertNotIn(media.name, runs[0])
                self.assertEqual("symlink", self.old_files_of("a")[f"{media.parent.name}/{media.name}"]["method"])
                sheet.rename(self.tmp / "mine.jpg")
                self.deliver()
                self.assertFalse(media.parent.exists())

    @needs_symlink
    def test_a_linked_sheet_comes_back_when_the_rest_of_the_set_fails(self):
        for world in self.each("a", modes=(SYMLINK,)):
            with world as (mode, _):
                self.link_the_sheets(mode)
                sheet = self.path("contact-sheet.jpg")
                with patch.object(delivery, "_write_origin", side_effect=ValueError("the text cannot be written")):
                    self.assertRaises(ValueError, self.deliver)
                self.assertTrue(sheet.is_symlink())
                self.deliver()
                self.assertFalse(sheet.is_symlink())


if __name__ == "__main__":
    unittest.main()
