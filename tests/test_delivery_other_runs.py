"""What an earlier `deliver` left in `entrega/`, and what looks like it and is of the person.

A run may stop in a conflict or be killed halfway, and a version up to 2.6.6 gave its unfinished files other names. The
next `deliver` takes away what it can prove that it left, also after the shot was rejected or the beat left the script,
and nothing else: a download, a backup of a folder or a clip that the person put there stays.
"""

import contextlib
import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _delivery_modes import COPY, HARDLINK, SYMLINK, delivery_mode
from _portable import link_target
from _posix import POSIX_OS
from test_delivery_person_changes import PersonCase
from test_delivery_right_file import clip

from getbrolls import delivery, delivery_render, delivery_state, delivery_sweep, guidance, status_report
from getbrolls.layout import ClipConflictError
from getbrolls.ledger import Ledger


class WhatStaysOfAnotherRunTests(PersonCase):
    def test_nothing_of_the_old_folder_stays_after_the_way_out_of_a_conflict(self):
        for what in ("edited", "a link"):
            for world in self.each("a", "b", change=("other beat", "rejected")):
                with world as (_mode, change), self.subTest(what=what):
                    old = self.folder()
                    media = self.put("", b"edit of the person")
                    if what == "a link":
                        media.unlink()
                        media.symlink_to(self.tmp / "mine.mp4")
                    self.after(change)
                    self.assertIn(media.name, self.all_refused())
                    media.rename(self.tmp / "kept by the person")
                    self.assertEqual([], delivery.build_delivery(self.tmp)["kept"])
                    self.assertEqual(change == "rejected", old.exists())
                    self.assertEqual(1 if change == "rejected" else 2, len(list(self.folder().glob("ORIGEM*.md"))))

    def test_a_text_or_a_sheet_that_could_not_be_deleted_goes_in_the_next_run(self):
        remove = delivery_sweep.thaw_unlink
        for world in self.each("a", "b", name=("ORIGEM.md", "contact-sheet.jpg")):
            with world as (_mode, name):
                old = self.folder()
                self.move_to_other_beat()

                def refuse(path, name=name):
                    if path.name == name:
                        raise PermissionError(13, "open in another program", str(path))
                    remove(path)

                with patch.object(delivery_sweep, "thaw_unlink", refuse):
                    if name == "ORIGEM.md":
                        delivery.build_delivery(self.tmp)
                    else:
                        with self.assertRaisesRegex(ValueError, f"Could not delete .*{name}.*open in another program"):
                            delivery.build_delivery(self.tmp)
                self.assertIn(name, [path.name for path in old.iterdir()])
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())

    def test_a_folder_in_the_place_of_a_file_is_named_and_the_rest_goes_in(self):
        for world in self.each("a", "b", name=("", "contact-sheet.jpg")):
            with world as (_mode, name):
                path = self.path(name)
                self.take_away(path)
                path.mkdir()
                (path / "mine.txt").write_text("mine", encoding="utf-8")
                self.new_cut("b")
                self.assertIn(f"{path.name} is a folder", self.all_refused())
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())
                path.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                self.assertEqual(b"content of clips/a.mp4", self.path("").read_bytes())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "this system has no named pipes")
    def test_a_pipe_in_the_place_of_a_file_never_holds_deliver(self):
        for world in self.each("a", "b", name=("", "contact-sheet.jpg", "ORIGEM.md", "05-favorites/ORIGEM.md")):
            with world as (_mode, name):
                path = self.path("") if not name else self.folder() / name
                if "/" in name:
                    path = self.tmp / "entrega" / name
                    path.parent.mkdir()
                else:
                    self.take_away(path)
                POSIX_OS.mkfifo(path)
                self.new_cut("b")
                if "ORIGEM" in name:
                    delivery.build_delivery(self.tmp, dry_run=True)
                    delivery.build_delivery(self.tmp)
                else:
                    self.assertIn(f"{path.name} is a pipe", self.all_refused())
                self.assertEqual(1, sum(found.is_fifo() for found in (self.tmp / "entrega").rglob("*")))

    def test_a_text_too_long_to_be_from_deliver_is_not_read(self):
        with contextlib.ExitStack() as stack:
            stack.enter_context(next(iter(self.each("a", modes=(HARDLINK,)))))
            origin = self.path("ORIGEM.md")
            self.assertTrue(delivery_render.untouched(origin, delivery_render.ORIGIN_TYPE))
            stack.enter_context(patch.object(delivery_render, "_LONGEST_TEXT", 10))
            stack.enter_context(patch.object(Path, "read_text", side_effect=AssertionError("it was read")))
            self.assertFalse(delivery_render.untouched(origin, delivery_render.ORIGIN_TYPE))
            self.assertIsNone(delivery_render.media_named(origin))

    def test_the_old_folder_goes_away_also_without_the_texts_of_deliver(self):
        """The person took away or changed the `ORIGEM.md`: the record still says what `deliver` left there."""
        for text in ("gone", "with notes"):
            for world in self.each("a", "b", name=("", "contact-sheet.jpg")):
                with world as (_mode, name), self.subTest(text=text):
                    old, origins = self.folder(), sorted(self.folder().glob("ORIGEM*.md"))
                    for origin in origins:
                        if text == "gone":
                            origin.unlink()
                        else:
                            origin.write_text(origin.read_text(encoding="utf-8") + "\nMine.\n", encoding="utf-8")
                    path = self.put(name, b"edit of the person")
                    self.move_to_other_beat()
                    self.assertIn(path.name, self.all_refused())
                    self.assertEqual(self.old_names(old, ""), self.old_files("a"))
                    path.rename(self.tmp / "kept by the person")
                    delivery.build_delivery(self.tmp)
                    left = [] if text == "gone" else [origin.name for origin in origins]
                    self.assertEqual(left, sorted(found.name for found in old.iterdir()) if old.exists() else [])
                    self.assertEqual([[], []], [self.old_files(ident) for ident in "ab"])

    def old_files(self, name):
        return sorted((self.item(name).get("delivery") or {}).get("old_files", []))

    def old_names(self, folder, tail):
        return [f"{folder.name}/{folder.name}{tail}.mp4", f"{folder.name}/contact-sheet{tail}.jpg"]

    def test_a_clip_put_in_a_folder_that_deliver_left_is_the_one_of_the_person(self):
        """After the way out of the conflict nothing of `deliver` is there, and the name of the folder says nothing."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK), text=("gone", "with notes")):
            with world as (_mode, text):
                old = self.folder()
                for origin in old.glob("ORIGEM*.md"):
                    if text == "gone":
                        origin.unlink()
                    else:
                        origin.write_text(origin.read_text(encoding="utf-8") + "\nMine.\n", encoding="utf-8")
                media = self.put("", b"edit of the person")
                self.move_to_other_beat()
                self.all_refused()
                media.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                old.mkdir(exist_ok=True)
                shutil.copy2(self.tmp / "brolls" / clip("a"), media)
                for _ in range(2):
                    self.assertIn(f"{old.name}/{media.name}", delivery.build_delivery(self.tmp)["kept"])
                self.assertEqual(b"content of clips/a.mp4", media.read_bytes())

    def test_the_old_sheet_is_still_of_deliver_whatever_happens_to_the_shot(self):
        """The clip stops the sweep; then the shot is rejected or the beat retired, and the preview is another one."""
        for then in ("nothing", "rejected", "retired"):
            for world in self.each("a", "b", preview=("the same", "another")):
                with world as (_mode, preview), self.subTest(then=then):
                    old = self.folder()
                    for origin in old.glob("ORIGEM*.md"):
                        origin.unlink()
                    media = self.put("", b"edit of the person")
                    if preview == "another":
                        self.new_preview("a")
                    self.move_to_other_beat()
                    self.assertIn(media.name, self.all_refused())
                    if then == "rejected":
                        self.reject("a")
                    elif then == "retired":
                        self.retire("Small stage")
                    self.assertIn(media.name, self.all_refused())
                    self.assertEqual(self.old_names(old, ""), self.old_files("a"))
                    media.rename(self.tmp / "kept by the person")
                    delivery.build_delivery(self.tmp)
                    self.assertFalse(old.exists())
                    self.assertEqual([], self.old_files("a"))

    def test_an_old_file_changed_again_is_named_again(self):
        for world in self.each("a", "b", name=("", "contact-sheet.jpg")):
            with world as (_mode, name):
                path = self.put(name, b"edit of the person")
                self.move_to_other_beat()
                self.all_refused()
                for origin in path.parent.glob("ORIGEM*.md"):
                    origin.unlink()
                for data in (b"another edit", b"content of clips/b.mp4"):
                    path.write_bytes(data)
                    self.assertIn(path.name, self.all_refused())
                    self.assertEqual(data, path.read_bytes())
                events = self.tmp / "brolls" / "events.jsonl"
                saved = events.read_bytes()
                self.all_refused()
                self.assertEqual(saved, events.read_bytes())  # nothing new to record

    def test_status_names_the_file_that_makes_every_deliver_fail(self):
        for change in ("other beat", "rejected", "retired"):
            for world in self.each("a", "b", name=("", "contact-sheet.jpg")):
                with world as (_mode, name), self.subTest(change=change):
                    path = self.put(name, b"edit of the person")
                    if change == "retired":
                        self.retire()
                    else:
                        self.after(change)
                    self.all_refused()
                    do = self.next_step()
                    self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]), do)
                    self.assertIn(path.name, do["for_human"])
                    if change == "other beat":
                        # Every clip is in its place, so a shot that is not even collected is asked about first.
                        shot = {"id": "local:c", "title": "c", "shot": None, "reason": "rules", "file": ""}
                        self.assertEqual("approved-stopped", self.next_step(stopped=[shot])["step"])
                    path.rename(self.tmp / "kept by the person")
                    delivery.build_delivery(self.tmp)
                    self.assertNotEqual("deliver", self.next_step()["step"])

    def test_notes_on_the_sheet_of_a_clip_that_is_in_its_place_are_named_until_they_move(self):
        """The clip is there, but every `deliver` fails: it is not all done. The record is only written once."""
        for world in self.each("a", "b"):
            with world:
                events = self.tmp / "brolls" / "events.jsonl"
                sheet = self.put("contact-sheet.jpg", b"notes of the person")
                self.assertIn(sheet.name, self.all_refused())
                do = self.next_step()
                self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]), do)
                self.assertIn(sheet.name, do["for_human"])
                saved = events.read_bytes()
                self.all_refused()
                self.assertEqual(saved, events.read_bytes())
                sheet.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                self.assertNotIn("stopped", self.item("a")["delivery"])
                self.assertEqual("done", self.next_step()["step"])

    def test_a_name_that_went_to_another_clip_leaves_the_record_of_the_first_one(self):
        """The clip of `a` has two different copies in the project, and the person took its files out of the folder."""
        source = delivery._clip_source

        def two_copies(ctx, c):
            if c["source_id"] == "a":
                raise ClipConflictError("The clip clips/a.mp4 exists in broll/ and brolls/clips/")
            return source(ctx, c)

        for world in self.each("a", "b"):
            with world:
                media = self.path("")
                for path in (media, self.path("ORIGEM.md"), self.path("contact-sheet.jpg")):
                    self.take_away(path)
                self.change("a", lambda c: c["output"].update(verified=False))
                with patch.object(delivery, "_clip_source", two_copies):
                    self.all_refused()
                self.assertEqual(b"content of clips/b.mp4", media.read_bytes())
                self.assertEqual(media.relative_to(self.tmp).as_posix(), self.item("b")["delivery"]["path"])
                self.assertIsNone(self.item("a").get("delivery"))

    def next_step(self, **more):
        """The step of `status`, with the clips of the fixture taken as checked."""
        ledger = Ledger(self.tmp, recover=False)
        state = delivery_state.read(ledger, status_report._retired_shots(self.tmp), None)
        counts = {"candidates": 2, "previews": 2, "approved": 1}
        lacking = {"permit": 0, "fetch": 0, "verify": 0}
        return guidance.next_action({"project": str(self.tmp), "counts": counts, "lacking": lacking, **state, **more})

    def test_status_asks_for_a_deliver_that_can_still_take_the_old_files_away(self):
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                media = self.put("", b"edit of the person")
                self.move_to_other_beat()
                self.all_refused()
                media.rename(self.tmp / "kept by the person")
                do = self.next_step()
                self.assertEqual(("deliver", False), (do["step"], do["blocking_human"]))
                self.assertIn("from an earlier organization", do["for_human"])
                delivery.build_delivery(self.tmp)
                self.assertEqual("done", self.next_step()["step"])

    def test_the_folder_of_a_retired_beat_goes_away_after_the_way_out(self):
        """The script leaves the beat out, and the person had notes on a sheet and no `ORIGEM.md` in its folder."""
        for world in self.each("a", "b"):
            with world:
                old = self.folder()
                for origin in old.glob("ORIGEM*.md"):
                    origin.unlink()
                sheet = self.put("contact-sheet.jpg", b"notes of the person")
                self.retire()
                self.assertIn(sheet.name, self.all_refused())
                self.assertTrue(self.item("a")["delivery"]["stopped"])
                with patch.dict(status_report.STAGE_TESTS, pending=lambda _c: True):
                    said = status_report._delivery_next(Ledger(self.tmp, recover=False), None)
                self.assertNotIn("The delivery is ready", str(said))
                sheet.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())
                self.assertEqual([None, None], [self.item(name).get("delivery") for name in "ab"])

    def test_a_record_that_names_other_files_opens_none(self):
        """The manifest may come from somebody else: only a name that `deliver` gives counts, and only by its bytes."""
        said = {"sha256": "0" * 64, "method": "copy"}
        values = (
            "../brolls",
            ["mine/mine.mp4"],
            {"mine/mine.mp4": said, "../brolls/clips/a.mp4": said, "05-x/../../a.mp4": said, "05-x": said},
            {"05-mine/05-mine.mp4": said, "05-mine/ORIGEM.md": said, "05-mine/contact-sheet.jpg": 7},
        )
        for world in self.each("a", "b", modes=(COPY,), value=values):
            with world as (_mode, value):
                files = [self.tmp / "entrega" / name for name in ("mine/mine.mp4", "05-mine/05-mine.mp4")]
                for mine in files:
                    mine.parent.mkdir()
                    shutil.copy2(self.tmp / "brolls" / clip("a"), mine)
                note = files[1].with_name("ORIGEM.md")
                note.write_text("mine", encoding="utf-8")
                self.change("a", lambda c, value=value: c["delivery"].update(old_files=value))
                if "05-mine/05-mine.mp4" in value:
                    self.assertIn("05-mine.mp4", self.all_refused())  # not the bytes that the record speaks of
                    self.assertEqual(["05-mine/05-mine.mp4"], self.old_files("a"))
                else:
                    delivery.build_delivery(self.tmp)
                    self.assertNotIn("old_files", self.item("a")["delivery"])
                self.assertTrue(all(path.exists() for path in (*files, note, self.tmp / "brolls" / clip("a"))))

    def test_a_folder_that_only_a_run_cut_short_made_is_taken_away(self):
        """Also what a version up to 2.6.6 left, whose names had no token: there the content says it."""
        original = clip("a")
        for token in ("", ".gb0a1b2c3d"):
            for world in self.each("a", "b", modes=(HARDLINK,), left=("hardlink", "copy cut short", "text cut short")):
                with world as (_mode, left), self.subTest(token=token):
                    text = self.path("ORIGEM.md").read_text(encoding="utf-8").replace(self.folder().name, "07-gone")
                    lines = [line for line in text.split("\n") if not line.startswith("fingerprint: ")]
                    folder = self.tmp / "entrega" / "07-gone"
                    folder.mkdir()
                    if left == "hardlink":
                        (folder / "07-gone.mp4").hardlink_to(self.tmp / "brolls" / original)
                    elif left == "copy cut short":
                        start = (self.tmp / "brolls" / original).read_bytes()[:5]
                        (folder / f"07-gone.mp4{token}.part").write_bytes(start)
                    else:
                        text = delivery_render._marked(lines)
                        (folder / f"ORIGEM.md{token}.tmp").write_text(text, encoding="utf-8")
                        if token:
                            (folder / f"ORIGEM-2.md.{'0a1b2c3d' * 4}.tmp").touch()
                    preview = next((self.tmp / "brolls" / "previews").iterdir()).read_bytes()
                    (folder / f"contact-sheet.jpg{token}.part").write_bytes(preview[:4])
                    delivery.build_delivery(self.tmp)
                    self.assertFalse(folder.exists())

    def test_a_copy_that_did_not_begin_goes_only_with_the_name_that_deliver_gives(self):
        """An empty file is the start of anything: without the token of the name, it is of the person."""
        media = Path("07-gone.mp4")
        names = {delivery_sweep.unfinished(media, delivery_sweep.PART_SUFFIX).name for _ in range(9)}
        self.assertEqual(9, len(names))
        for world in self.each("a", modes=(COPY,), name=(f"{media}.part", *names)):
            with world as (_mode, name):
                folder = self.tmp / "entrega" / media.stem
                folder.mkdir()
                (folder / name).touch()
                delivery.build_delivery(self.tmp)
                self.assertEqual(name not in names, folder.exists())

    def test_the_unfinished_files_of_the_person_stay(self):
        """A browser gives `<name>.part` to a download: it is no file of `deliver`, in any place and at any moment."""
        names = [f"{name}{suffix}" for name in ("", "contact-sheet.jpg") for suffix in (".part", ".old.part")]
        names += ["ORIGEM.md.tmp", "README.md.tmp"]
        cases = [(name, what) for name in names for what in ("file", "link", "folder", "pipe")]
        for world in self.each("a", "b", modes=(COPY, HARDLINK), case=cases):
            with world as (_mode, (name, what)):
                media, whole = self.path(""), name.removesuffix(".tmp").removesuffix(".part").removesuffix(".old")
                path = self.path(whole)
                path = path.with_name(path.name + name.removeprefix(whole))
                if whole == "README.md":
                    path = self.tmp / "entrega" / path.name
                mine = self.unfinished(path, what)
                self.new_cut("a")
                self.new_preview("a")
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                for _ in range(2):
                    self.assertEqual([], delivery.build_delivery(self.tmp)["removed"])
                self.assertTrue(os.path.lexists(path))
                self.assertEqual(b"mine", mine.read_bytes())
                self.assertEqual(b"new cut of a", media.read_bytes())

    def unfinished(self, path, what):
        """The person has `what` in the place of `path`. Returns the file with their bytes."""
        mine = self.tmp / f"{what}.txt"
        mine.write_bytes(b"mine")
        if what == "file":
            path.write_bytes(b"mine")
        elif what == "folder":
            path.mkdir()
        elif what == "pipe":
            if not hasattr(os, "mkfifo"):
                self.skipTest("this system has no named pipes")
            POSIX_OS.mkfifo(path)
        else:
            try:
                path.symlink_to(mine)
            except OSError:
                self.skipTest("this system gives no symbolic links")
        return mine

    def test_what_a_run_cut_short_left_in_a_folder_goes_with_it_and_not_with_a_copy_of_it(self):
        """A `deliver` killed halfway leaves its files under unfinished names, and the person duplicates that folder."""
        for left in ("media", "origin"):
            for world in self.each("a", "b", change=("nothing", "other beat", "rejected")):
                with world as (_mode, change), self.subTest(left=left):
                    folder = self.folder()
                    file = self.path("" if left == "media" else "ORIGEM.md")
                    sheet = (folder / "contact-sheet.jpg").read_bytes()
                    file.rename(file.with_name(f"{file.name}.gb0a1b2c3d.old.part"))
                    (folder / "contact-sheet.jpg.gb0a1b2c3d.part").write_bytes(sheet[:4])
                    (folder / "ORIGEM-2.md.gb0a1b2c3d.tmp").touch()
                    copy = folder.with_name(f"{folder.name}-copy")
                    shutil.copytree(folder, copy, symlinks=True)
                    before = sorted(path.name for path in copy.iterdir())
                    self.after(change)
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(before, sorted(path.name for path in copy.iterdir()))
                    self.assertEqual([], [path.name for path in folder.glob("*.gb0a1b2c3d.*")])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it cannot read")
    def test_an_old_folder_that_cannot_be_read_is_named_and_the_record_is_saved(self):
        listed = 0o400  # the names can be read, and nothing else: the same as nothing
        for mode in (0o000, 0o300, listed):
            for world in self.each("a", "b", modes=(COPY, HARDLINK), edited=(False, True)):
                with world as (_mode, edited), self.subTest(permissions=oct(mode)):
                    old = self.folder()
                    media = self.put("", b"edit of the person") if edited else self.path("")
                    self.move_to_other_beat()
                    mine = old.with_name("05-favorites")
                    mine.mkdir()
                    (mine / "note.txt").touch()
                    old.chmod(mode)
                    mine.chmod(mode)
                    try:
                        said = self.all_refused()
                        self.assertIn("Could not read ", said)
                        self.assertIn(old.name, said)
                        self.assertNotIn(mine.name, said)
                        self.assertNotEqual(old.name, self.item("a")["delivery"]["path"].split("/")[1])
                        self.assertEqual(self.old_names(old, ""), self.old_files("a"))
                    finally:
                        old.chmod(0o755)
                        mine.chmod(0o755)
                    self.assertTrue(media.exists())
                    if edited:
                        self.assertIn(media.name, self.all_refused())
                        media.rename(self.tmp / "kept by the person")
                    delivery.build_delivery(self.tmp)
                    self.assertFalse(old.exists())
                    self.assertTrue(mine.exists())

    def test_the_link_of_the_person_stays_after_the_clip_is_collected_again(self):
        """`fetch` takes the `method` out of the record. A link to another clip is still no link of `deliver`."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK), target=("b.mp4", "a.mp4", "other project")):
            with world as (mode, target):
                media, there = self.path(""), self.tmp / "brolls" / "clips" / target
                if target == "other project":
                    there = self.tmp / "else" / "brolls" / "clips" / "example-a-r1.mp4"
                    there.parent.mkdir(parents=True)
                    there.write_bytes(b"a clip of another project")
                self.take_away(media)
                try:
                    media.symlink_to(there)
                except OSError:
                    self.skipTest("this system gives no symbolic links")
                self.new_cut("a")
                self.change("a", lambda c, mode=mode: c["delivery"].update(method=None, last_method=mode))
                self.assertIn(media.name, self.all_refused())
                self.assertEqual(there, link_target(media))

    def test_a_link_that_a_run_cut_short_made_on_another_disk_gives_way(self):
        """Delivered by hardlink; `fetch` brought a new cut, and `deliver` on a disk with symbolic links was killed."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world as (mode, _case):
                self.new_cut("a")
                self.change("a", lambda c, mode=mode: c["delivery"].update(method=None, last_method=mode))
                media = self.path("")
                self.take_away(media)
                try:
                    media.symlink_to(self.tmp / "brolls" / self.item("a")["output"]["path"])
                except OSError:
                    self.skipTest("this system gives no symbolic links")
                with delivery_mode(SYMLINK):
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    delivery.build_delivery(self.tmp)
                self.assertEqual(COPY if mode == COPY else SYMLINK, self.item("a")["delivery"]["method"])

    def test_what_a_killed_run_left_goes_in_the_next_one(self):
        for world in self.each("a", "b"):
            with world:
                old = self.folder()
                (old / "ORIGEM-2.md").rename(old / "ORIGEM-2.md.tmp")
                work = self.tmp / "brolls" / ".getbrolls-work-0a1b2c"
                work.mkdir()
                (work / "manifest.json").write_bytes(b" ")
                self.move_to_other_beat()
                run_cli("deliver", "--dry-run", project=self.tmp)
                self.assertTrue(work.exists() and old.exists())
                run_cli("deliver", project=self.tmp)
                self.assertFalse(work.exists() or old.exists())

    def test_a_clip_that_the_person_copied_into_a_folder_of_theirs_is_theirs(self):
        for world in self.each("a", "b", change=("nothing", "other beat")):
            with world as (_mode, change):
                folder, root = self.folder(), self.tmp / "entrega"
                mine = root / "05-favorites" / "05-favorites.mp4"
                mine.parent.mkdir()
                shutil.copy2(self.tmp / "brolls" / clip("a"), mine)
                copy = root / "06-backup"
                shutil.copytree(folder, copy)
                (copy / f"{folder.name}.mp4").rename(copy / "06-backup.mp4")
                before = sorted(path for path in root.rglob("*") if folder not in (path, path.parent))
                self.after(change)
                kept = delivery.build_delivery(self.tmp)["kept"]
                self.assertIn("05-favorites/05-favorites.mp4", kept)
                self.assertEqual([], [path for path in before if not path.exists()])

    def test_a_download_in_a_folder_of_the_person_is_theirs(self):
        for world in self.each("a", "b", data=(b"a download", b"")):
            with world as (_mode, data):
                in_the_beat = self.path("-9").with_suffix(".mp4.part")
                in_the_beat.write_bytes(b"a download")
                mine = self.tmp / "entrega" / "05-favorites"
                mine.mkdir()
                shutil.copy2(self.tmp / "brolls" / clip("a"), mine / "05-favorites.mp4")
                (mine / "05-favorites-2.mp4.part").write_bytes(data)
                for _ in range(2):
                    self.assertEqual([], delivery.build_delivery(self.tmp)["removed"])
                self.assertEqual(2, len(list(mine.iterdir())))
                self.assertTrue(in_the_beat.exists())

    def test_a_backup_with_part_of_the_folder_is_theirs_whatever_its_name(self):
        """A copy named like the second clip of the folder, a copy with every name changed, one with no text."""
        for how in ("only the second clip", "hardlinks", "renamed", "renamed without the texts"):
            for world in self.each("a", "b", change=("nothing", "other beat", "rejected")):
                with world as (mode, change), self.subTest(how=how):
                    folder = self.folder()
                    copy = folder.with_name("06-backup" if "renamed" in how else f"{folder.name}-2")
                    link = os.link if how == "hardlinks" and mode == HARDLINK else shutil.copy2
                    shutil.copytree(folder, copy, symlinks=True, copy_function=link)
                    if how == "only the second clip":
                        for name in (f"{folder.name}.mp4", "ORIGEM.md", "contact-sheet.jpg"):
                            self.take_away(copy / name)
                    for path in list(copy.iterdir()) if "renamed" in how else ():
                        text = "" if path.suffix != ".md" else path.read_text(encoding="utf-8")
                        if text and how == "renamed":
                            path.write_text(text.replace(folder.name, copy.name), encoding="utf-8")
                        elif text:
                            path.unlink()
                        elif path.name.startswith(folder.name):
                            path.rename(copy / path.name.replace(folder.name, copy.name))
                    before = sorted(path.name for path in copy.iterdir())
                    self.after(change)
                    for _ in range(2):
                        delivery.build_delivery(self.tmp)
                        self.assertEqual(before, sorted(path.name for path in copy.iterdir()))

    def test_the_file_put_aside_by_a_run_that_was_killed_is_taken_away(self):
        for world in self.each("a", "b", change=("nothing", "new cut", "rejected")):
            with world as (_mode, change):
                self.after(change)
                media = self.path("")
                aside = media.with_name(media.name + ".old.part")
                media.rename(aside)
                delivery.build_delivery(self.tmp)
                self.assertFalse(os.path.lexists(aside))
                titles = sorted(title for _media, _sheet, title in self.left_behind().values())
                self.assertEqual(["Title b"] if change == "rejected" else ["Title a", "Title b"], titles)

    def test_a_beat_folder_that_the_person_duplicated_is_theirs(self):
        for world in self.each("a", "b", change=("nothing", "other beat", "new cut", "rejected")):
            with world as (_mode, change):
                folder = self.folder()
                copy = folder.with_name(folder.name + "-backup")
                shutil.copytree(folder, copy, symlinks=True)
                before = sorted(path.name for path in copy.iterdir())
                self.after(change)
                for _ in range(2):
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(before, sorted(path.name for path in copy.iterdir()))

    def test_the_edit_that_fetch_put_aside_gives_way_only_where_it_was_made(self):
        """Edited through the hardlink, it is one file with two names. Copied over the delivery, it is a choice."""
        for world in self.each("a", "b", modes=(HARDLINK, COPY)):
            with world as (mode, _case):
                media, original = self.path(""), self.tmp / "brolls" / clip("a")
                aside = original.with_name("a-changed.mp4")
                if mode == HARDLINK:
                    media.chmod(0o644)
                    media.write_bytes(b"edit of the person")
                    original.rename(aside)
                    original.write_bytes(b"content of clips/a.mp4")
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(b"content of clips/a.mp4", media.read_bytes())
                aside.unlink(missing_ok=True)
                aside.write_bytes(b"edit of the person")
                self.put("", b"edit of the person")
                self.assertIn(media.name, self.all_refused())
                self.assertEqual(b"edit of the person", media.read_bytes())


if __name__ == "__main__":
    unittest.main()
