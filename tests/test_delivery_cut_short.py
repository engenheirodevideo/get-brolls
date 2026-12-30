"""A `deliver` that was cut short at any point, and a file that the person saves while one runs.

Nothing that `deliver` was placing is taken for the person's in the next run, whatever changes in the project before it,
and `status` asks for that run. A file of the person that comes in at the last moment stays, and is named.
"""

import contextlib
import copy
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cut_short import cut_short
from _delivery_modes import COPY, HARDLINK, MODES, SYMLINK, delivery_mode
from _symlink import needs_symlink
from test_delivery_locked import NOBODY_IS_REFUSED, LockedCase
from test_delivery_right_file import clip

from getbrolls import delivery, delivery_files, delivery_record, delivery_state, delivery_sweep, effects
from getbrolls.ledger import Ledger, digest
from getbrolls.models import id_stem

FIRST = ("other beat", "rejected", "new cut", "new preview")
THEN = ("nothing", "third beat", "b rejected", "new cut of b", "another preview")
# More than the changes that one delivery of this size makes.
ALL_CHANGES = 100


class CutShortCase(LockedCase):
    def setUp(self):
        super().setUp()
        # Nothing here depends on the disk having the bytes before the call returns, and there are many runs.
        no_wait = patch.object(os, "fsync", lambda _file: None)
        no_wait.start()
        self.addCleanup(no_wait.stop)

    def then(self, change):
        """What changes in the project after the run that was cut short, and before the next one."""
        {
            "nothing": lambda: None,
            "third beat": lambda: self.target("Third stage"),
            "b rejected": lambda: self.reject("b"),
            "new cut of b": lambda: self.new_cut("b"),
            "another preview": lambda: self.new_preview("a", b"another preview"),
        }[change]()

    def target(self, name):
        brief = self.tmp / "BRIEF.md"
        text = brief.read_text(encoding="utf-8")
        brief.write_text(text.replace("Main stage", name).replace("Small stage", name), encoding="utf-8")

    def tree(self):
        """{path in `entrega/`: its bytes}; of a folder or a text, only that it is there."""
        root = self.tmp / "entrega"
        return {
            path.relative_to(root).as_posix(): None if path.is_dir() or path.suffix == ".md" else path.read_bytes()
            for path in root.rglob("*")
        }

    def deliver(self):
        delivery.build_delivery(self.tmp)

    def cut_at(self, change):
        """A `deliver` that dies at its `change`-th change of the disk, and the recovery that the next command does."""
        died = cut_short(self.tmp, change, self.deliver)
        Ledger(self.tmp)
        return died

    def cut_before_the_sweep(self):
        """Everything is in its new place, and the record is still the earlier one."""
        with (
            patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.deliver()

    def records(self):
        return json.dumps([c.get("delivery") for c in Ledger(self.tmp, recover=False).data["items"]])


class TheNextRunTests(CutShortCase):
    def wanted(self, mode, first, then):
        """What is in `entrega/` after `first`, and after `then`, when no run is cut short."""
        with self.delivered(("a", "b"), mode, "whole", True):
            self.after(first)
            self.deliver()
            whole = self.tree()
            self.then(then)
            self.deliver()
            return whole, self.tree()

    def check(self, change, whole, want, then):
        """One run that dies at `change`, and the next one. Returns whether it died."""
        before = self.tree()
        died = self.cut_at(change)
        if self.tree() not in (before, whole):
            self.assertEqual("deliver", self.next_step()["step"])
        self.then(then)
        self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
        self.deliver()
        self.assertEqual(want, self.tree())
        self.assertNotIn("placing", self.records())
        self.assertNotEqual("deliver", self.next_step()["step"])
        return died

    def test_nothing_of_deliver_is_taken_for_the_person_s_after_another_change(self):
        # Each pair of changes looks at one point in sixteen: the pairs together go through all of them.
        for number, (mode, first) in enumerate((mode, first) for mode in MODES for first in FIRST):
            for shift, then in enumerate(THEN):
                whole, want = self.wanted(mode, first, then)
                for change in range(1 + (number + 3 * shift) % 16, ALL_CHANGES, 16):
                    with self.delivered(("a", "b"), mode, "then", then), self.subTest(first=first, change=change):
                        self.after(first)
                        died = self.check(change, whole, want, then)
                    if not died:
                        break
                else:
                    self.fail("a run makes more changes than this test looks at")

    def test_two_runs_that_were_cut_short_one_after_the_other(self):
        for mode in MODES:
            _whole, want = self.wanted(mode, "other beat", "third beat")
            for change in (12, 20, 28, 36):
                with self.delivered(("a", "b"), mode, "change", change):
                    self.after("other beat")
                    self.assertTrue(self.cut_at(change))
                    self.then("third beat")
                    self.assertTrue(self.cut_at(change + 6))
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    self.deliver()
                    self.assertEqual(want, self.tree())
                    self.assertNotEqual("deliver", self.next_step()["step"])

    def test_the_first_delivery_says_what_it_places_before_it_does(self):
        for world in self.each("a"):
            with world:
                (self.tmp / "entrega").rename(self.tmp / "earlier")
                self.change("a", lambda c: c.pop("delivery"))
                with (
                    patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    self.deliver()
                name = f"{self.folder().name}/{self.folder().name}.mp4"
                sheet = f"{self.folder().name}/contact-sheet.jpg"
                said = [
                    {"path": name, "sha256": self.item("a")["output"]["sha256"]},
                    {"path": sheet, "sha256": digest(self.tmp / "brolls" / "previews" / "a.jpg")},
                ]
                self.assertEqual({"path": None, "method": None, "placing": said}, self.item("a")["delivery"])
                self.new_cut("a")
                self.new_preview("a")
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertEqual(b"new cut of a", self.path("").read_bytes())
                self.assertEqual(b"new preview", self.path("contact-sheet.jpg").read_bytes())

    def test_a_clip_in_conflict_is_not_announced(self):
        for world in self.each("a", "b"):
            with world:
                self.put("", b"cut of the person")
                self.take_away(self.tmp / "brolls" / "clips" / "a.mp4")
                self.new_cut("b")
                with (
                    patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    self.deliver()
                self.assertEqual([0, 1], [len(delivery_record.placing(self.item(name))) for name in "ab"])

    def test_a_run_with_nothing_to_place_does_not_write_the_manifest_first(self):
        for world in self.each("a"):
            with world:
                events = (self.tmp / "brolls" / "events.jsonl").read_bytes()
                self.deliver()
                self.assertEqual(events, (self.tmp / "brolls" / "events.jsonl").read_bytes())

    def test_only_what_a_run_can_have_written_counts(self):
        """A manifest that somebody edited, or of another version."""
        good = {"path": "01-x/01-x.mp4", "sha256": "ab"}
        bad = [
            *(None, "text", {}, {"path": 1, "sha256": "ab"}, {"path": None, "sha256": "ab"}),
            *({"path": path, "sha256": "ab"} for path in ("", "../x.mp4", "01-x/mine.mp4", "01-x/ORIGEM.md")),
        ]
        for value in (None, "text", 3, bad, [*bad, good]):
            with self.subTest(value=value):
                want = (
                    [("01-x/01-x.mp4", "ab")]
                    if value and good in list(value if isinstance(value, list) else ())
                    else []
                )
                self.assertEqual(want, delivery_record.placing({"delivery": {"placing": value}}))
        for unknown in ({}, {"sha256": None}, {"sha256": 1}):
            said = {"delivery": {"placing": [{"path": good["path"], **unknown}]}}
            self.assertEqual([(good["path"], None)], delivery_record.placing(said))
        self.assertEqual([[], []], [delivery_record.placing(c) for c in ({}, {"delivery": None})])

    def test_the_same_file_is_said_once_and_another_cut_of_it_too(self):
        c = {}
        for sha256 in ("ab", "ab", "cd", "ab"):
            delivery_record.announce(c, [("01-x/01-x.mp4", sha256)])
        self.assertEqual([("01-x/01-x.mp4", "ab"), ("01-x/01-x.mp4", "cd")], delivery_record.placing(c))

    def test_a_file_of_the_person_under_a_name_that_was_announced_stays(self):
        """The run died before it placed anything there: only the bytes that it said are of `deliver`."""
        for world in self.each("a", change=("nothing", "new cut")):
            with world as (_mode, change):
                media = self.path("")
                rel, sha256 = f"{media.parent.name}/{media.name}", self.item("a")["output"]["sha256"]
                self.change("a", lambda c, said=[(rel, sha256)]: delivery_record.announce(c, said))
                self.put("", b"cut of the person")
                self.after(change)
                self.assertIn(media.name, self.all_refused())
                self.assertEqual(b"cut of the person", media.read_bytes())
                self.assertEqual([(rel, sha256)], delivery_record.placing(self.item("a")))
                media.rename(self.tmp / "mine.mp4")
                self.deliver()
                self.assertNotIn("placing", self.records(), "the clip is there, and no other file")

    @needs_symlink
    def test_a_link_of_the_person_to_a_copy_of_the_announced_file_stays(self):
        for name in ("", "contact-sheet.jpg"):
            for world in self.each("a", "b", modes=(COPY, HARDLINK), change=("nothing", "other beat", "rejected")):
                with world as (_mode, change), self.subTest(name=name):
                    file, mine = self.path(name), self.tmp / "mine"
                    said = [(f"{file.parent.name}/{file.name}", digest(file))]
                    self.change("a", lambda c, said=said: delivery_record.announce(c, said))
                    mine.write_bytes(file.read_bytes())
                    self.take_away(file)
                    file.symlink_to(mine)
                    self.after(change)
                    self.assertIn(file.name, self.all_refused())
                    self.assertTrue(file.is_symlink())

    @needs_symlink
    def test_a_link_that_a_run_left_is_not_the_person_s(self):
        """Delivered by hardlink; the run on a disk with symbolic links only was cut short."""
        for world in self.each("a", modes=(HARDLINK,), change=("new cut", "other beat")):
            with world as (_mode, change), delivery_mode(SYMLINK):
                old = self.path("")
                self.after(change)
                if change == "new cut":
                    self.change("a", delivery_sweep.out_of_date)
                self.cut_before_the_sweep()
                new = next((path for path in self.folders() if path != old.parent), old.parent)
                self.assertTrue((new / f"{new.name}.mp4").is_symlink())
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertEqual("symlink", self.item("a")["delivery"]["method"])

    def test_the_only_copy_of_a_clip_that_a_run_placed_is_named(self):
        """Nothing else says that it is the clip: its `ORIGEM.md` is gone, and the record is the earlier one."""
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world:
                self.new_cut("a")
                self.cut_before_the_sweep()
                media = self.path("")
                self.path("ORIGEM.md").unlink()
                self.take_away(self.tmp / "brolls" / "clips" / "a-r2.mp4")
                self.reject("a")
                self.assertIn("may be the only copy", self.all_refused())
                self.assertEqual(b"new cut of a", media.read_bytes())

    def test_an_unfinished_download_of_the_person_next_to_an_announced_clip_stays(self):
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world:
                media = self.path("")
                mine = media.with_name(f"{media.name}.part")
                mine.write_bytes(b"download of the person")
                said = [(f"{media.parent.name}/{media.name}", digest(media))]
                self.change("a", lambda c, said=said: delivery_record.announce(c, said))
                self.move_to_other_beat()
                self.deliver()
                self.assertEqual(b"download of the person", mine.read_bytes())

    def test_the_first_sheet_of_a_clip_is_on_record_after_the_next_run(self):
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world:
                self.path("contact-sheet.jpg").unlink()
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                self.cut_before_the_sweep()
                self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                self.deliver()
                self.assertEqual(digest(self.path("contact-sheet.jpg")), self.item("a")["delivery"]["sheet_sha256"])

    def test_a_sheet_that_may_have_notes_is_announced_by_its_name_alone(self):
        """Linked to the preview by an earlier version, with nothing on record that shows whether it has a note.

        That the name was announced proves nothing: a run that gets to its end leaves the sheet without a sha256 too.
        """
        for world in self.each("a", modes=(HARDLINK,), runs=(0, 1, 2)):
            with world as (_mode, runs):
                self.link_the_sheets(HARDLINK)
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                old = self.path("contact-sheet.jpg")
                old.write_bytes(b"notes of the person")
                self.move_to_other_beat()
                self.cut_before_the_sweep()
                said = {Path(rel).suffix: sha256 for rel, sha256 in delivery_record.placing(self.item("a"))}
                self.assertEqual({".mp4": self.item("a")["output"]["sha256"], ".jpg": None}, said)
                self.assertEqual([["path", "sha256"], ["path"]], [[*s] for s in self.item("a")["delivery"]["placing"]])
                sheet = next(path for path in self.folders() if path != old.parent) / old.name
                for _ in range(runs):
                    self.deliver()
                    self.assertNotIn("sheet_sha256", self.item("a")["delivery"])
                self.new_preview("a")
                self.assertIn(sheet.parent.name, self.all_refused())
                self.assertEqual(b"notes of the person", sheet.read_bytes())

    def test_an_unfinished_copy_goes_also_when_what_it_was_a_copy_of_was_made_again(self):
        for announced in (True, False):
            for world in self.each("a", modes=(COPY,), name=("contact-sheet.jpg", "01-opening-main-stage.MP4")):
                with world as (_mode, name), self.subTest(announced=announced):
                    sheet = self.path("contact-sheet.jpg")
                    left = sheet.with_name(f"{name}.gb0a1b2c3d.part")
                    left.write_bytes(b"start of an earlier one")
                    if announced:
                        said = [(f"{sheet.parent.name}/{name}", digest(sheet))]
                        self.change("a", lambda c, said=said: delivery_record.announce(c, said))
                    self.new_preview("a")
                    self.deliver()
                    self.assertEqual(not announced, left.exists())


class WhatStatusSaysTests(CutShortCase):
    def test_the_sheet_and_the_text_of_a_rejected_clip_that_already_left(self):
        for left in ("contact-sheet.jpg", "ORIGEM.md"):
            for world in self.each("a", modes=(COPY, HARDLINK)):
                with world, self.subTest(left=left):
                    self.reject("a")
                    self.take_away(self.path(""))
                    for name in {"contact-sheet.jpg", "ORIGEM.md"} - {left}:
                        self.path(name).unlink()
                    self.assertEqual("deliver", self.next_step()["step"])
                    self.deliver()
                    self.assertEqual([], self.folders())
                    self.assertNotEqual("deliver", self.next_step()["step"])

    def test_the_files_of_the_clip_that_has_the_place_now_are_not_what_was_left(self):
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                self.reject("a")
                self.deliver()
                place = self.item("b")["delivery"]["path"]
                self.change("a", lambda c, place=place: c.update(delivery={"path": place, "method": "copy"}))
                self.take_away(self.path(""))
                state = delivery_state.left_behind(self.tmp, [self.item("a")], [self.item("a"), self.item("b")])
                self.assertEqual([], state)

    def test_a_rejected_clip_whose_files_the_person_took_out_leaves_nothing_to_do(self):
        for world in self.each("a"):
            with world:
                for name in ("", "ORIGEM.md", "contact-sheet.jpg"):
                    self.take_away(self.path(name))
                self.reject("a")
                self.assertNotEqual("deliver", self.next_step()["step"])


@needs_symlink
class MovedProjectTests(CutShortCase):
    """The folder of the project moves after a run that was cut short: the links that it had made lead nowhere."""

    @contextlib.contextmanager
    def moved(self):
        before = self.tmp
        self.tmp = before.with_name(f"{before.name}-moved")
        before.rename(self.tmp)
        try:
            yield
        finally:
            self.tmp.rename(before)
            self.tmp = before

    def collected(self, name, revision):
        """The clip of `name` gets the name that `fetch` gives to this revision."""

        def collect(c):
            before = self.tmp / "brolls" / c["output"]["path"]
            after = before.with_name(f"{id_stem(c['id'])}-r{revision}.mp4")
            after.write_bytes(before.read_bytes() + b" " * revision)
            c["output"].update(path=f"clips/{after.name}", sha256=digest(after))

        self.change(name, collect)

    def before_the_run(self, first):
        """A delivery of clips with the names of `fetch`, and what changed since then."""
        for name in "ab":
            self.collected(name, 1)
        if first == "first delivery":
            (self.tmp / "entrega").rename(self.tmp / "earlier")
            for name in "ab":
                self.change(name, lambda c: c.pop("delivery"))
            return
        self.deliver()
        if first == "new cut":
            self.collected("a", 2)
        else:
            self.after(first)

    def test_a_link_that_was_going_in_is_not_the_person_s(self):
        for earlier in (HARDLINK, SYMLINK):
            for number, first in enumerate(("rejected", "new cut", "first delivery")):
                for change in range(1 + number % 2, ALL_CHANGES, 2):
                    with self.delivered(("a", "b"), earlier, "change", (first, change)):
                        self.before_the_run(first)
                        with delivery_mode(SYMLINK):
                            died = self.cut_at(change)
                            with self.moved():
                                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                                self.deliver()
                                self.assertNotEqual("deliver", self.next_step()["step"])
                    if not died:
                        break

    def test_a_link_of_the_person_that_leads_nowhere_stays(self):
        for world in self.each("a", modes=(HARDLINK, COPY)):
            with world:
                self.new_cut("a")
                self.cut_before_the_sweep()
                self.take_away(self.path(""))
                self.path("").symlink_to(self.tmp / "takes" / "another.mp4")
                self.all_refused()
                self.assertTrue(self.path("").is_symlink())


class RunsOfAnEarlierVersionTests(CutShortCase):
    """Up to 2.6.6 nothing said what a run was about to place."""

    def cut_after_the_clip(self, name, data):
        """The clip is new, its text was renamed aside, and the record is of the cut before."""
        self.path("ORIGEM.md").rename(self.path(f"ORIGEM.md{name}"))
        self.new_cut("a")
        media, source = self.path(""), self.tmp / "brolls" / "clips" / "a-r2.mp4"
        self.take_away(media)
        media.write_bytes(data or source.read_bytes())

    def test_the_old_text_put_aside_shows_that_the_clip_may_be_new(self):
        for name in (".old.part", ".gb0a1b2c3d.old.part"):
            for world in self.each("a", modes=(COPY, HARDLINK), ours=(True, False)):
                with world as (_mode, ours), self.subTest(name=name):
                    self.cut_after_the_clip(name, None if ours else b"cut of the person")
                    self.change("a", lambda c: c["output"].update(path="clips/a.mp4", sha256=digest(self.clip("a"))))
                    if not ours:
                        self.assertIn(self.path("").name, self.all_refused())
                        continue
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    self.deliver()
                    self.assertEqual(self.clip("a").read_bytes(), self.path("").read_bytes())

    def clip(self, name):
        return self.tmp / "brolls" / clip(name)

    def test_the_text_of_another_clip_put_aside_shows_nothing(self):
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                self.cut_after_the_clip(".mine", None)
                self.path("ORIGEM-2.md").rename(self.path("ORIGEM-2.md.old.part"))
                self.change("a", lambda c: c["output"].update(path="clips/a.mp4", sha256=digest(self.clip("a"))))
                self.assertIn(self.path("").name, self.all_refused())

    def test_a_linked_sheet_is_the_new_preview_unless_it_is_newer_than_its_gif(self):
        """`preview` writes the GIF, and the picture of the context, after the sheet; a note comes after both."""
        for key in ("gif_path", "context_path", None):
            for world in self.each("a", modes=(HARDLINK,), noted=(False, True)):
                with world as (_mode, noted), self.subTest(later=key):
                    self.new_preview("a")
                    preview, sheet = self.tmp / "brolls" / "previews" / "a.jpg", self.path("contact-sheet.jpg")
                    sheet.unlink()
                    sheet.hardlink_to(preview)
                    later = preview.with_name("a-later.gif")
                    later.write_bytes(b"later")
                    made = preview.stat().st_mtime_ns
                    os.utime(later, ns=(made, made + (-1 if noted else 1) * 10**9))
                    if key:
                        self.change("a", lambda c, key=key: c["preview"].update({key: "previews/a-later.gif"}))
                    if noted or not key:
                        self.assertIn(sheet.name, self.all_refused())
                        self.assertEqual(b"new preview", sheet.read_bytes())
                        continue
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    self.deliver()
                    self.assertEqual((b"new preview", 1), (sheet.read_bytes(), sheet.stat().st_nlink))
                    self.assertEqual(digest(sheet), self.item("a")["delivery"]["sheet_sha256"])


@needs_symlink
class LinksOfAnEarlierVersionTests(CutShortCase):
    """A disk with symbolic links only, and a delivery of a version up to 2.6.6, which linked the contact sheets too."""

    def linked(self, *names):
        for world in self.each(*names, modes=(SYMLINK,)):
            with world:
                self.link_the_sheets(SYMLINK)
                yield self.path(""), self.path("contact-sheet.jpg")

    def test_the_copy_that_takes_the_place_of_a_linked_sheet_is_announced(self):
        for _media, sheet in self.linked("a"):
            with (
                patch.object(delivery, "_deliver_sweep", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                self.deliver()
            self.assertFalse(sheet.is_symlink())
            said = [(f"{sheet.parent.name}/{sheet.name}", digest(sheet))]
            self.assertEqual(said, delivery_record.placing(self.item("a")))

    def test_a_link_to_an_earlier_clip_that_is_gone_gives_way(self):
        """Nothing says where it led: the `ORIGEM.md` is gone too, and the clip has another name now."""
        for media, _sheet in self.linked("a"):
            self.new_cut("a")
            self.path("ORIGEM.md").unlink()
            self.take_away(self.tmp / "brolls" / "clips" / "a.mp4")
            self.deliver()
            self.assertEqual(b"new cut of a", media.read_bytes())

    def test_a_link_to_an_earlier_preview_with_another_extension_gives_way(self):
        for _media, sheet in self.linked("a"):
            self.path("ORIGEM.md").unlink()
            (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"new preview")
            self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
            self.deliver()
            self.assertFalse(os.path.lexists(sheet))
            self.assertEqual(b"new preview", self.path("contact-sheet.png").read_bytes())


class OldSheetTests(CutShortCase):
    def test_the_new_sheet_in_other_letters_is_not_the_old_one_next_to_it(self):
        """A version up to 2.6.2 left no sha256 of its sheet: the `.jpg` stays, and the record speaks of the `.png`."""
        for world in self.each("a"):
            with world:
                self.change("a", lambda c: c["delivery"].pop("sheet_sha256"))
                (self.tmp / "brolls" / "previews" / "a.jpg").write_bytes(b"made again")
                (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"new preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.deliver()
                self.assertEqual(b"content of previews/a.jpg", self.path("contact-sheet.jpg").read_bytes())
                self.path("contact-sheet.png").rename(self.path("contact-sheet.PNG"))
                self.deliver()
                self.assertEqual(b"new preview", self.path("contact-sheet.png").read_bytes())
                # Nor when the new one is gone, on a disk that ignores the case or not.
                self.path("contact-sheet.png").unlink()
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                self.deliver()
                self.assertEqual(b"new preview", self.path("contact-sheet.png").read_bytes())
                self.assertEqual(b"content of previews/a.jpg", self.path("contact-sheet.jpg").read_bytes())

    def test_a_sheet_that_the_person_saved_in_another_format_is_theirs(self):
        """They note the sheet, export it as `.png` and take the `.jpg` away: nothing stops `deliver`."""
        for world in self.each("a", preview=(b"content of previews/a.jpg", b"made again")):
            with world as (_mode, preview):
                saved = self.path("contact-sheet.png")
                saved.write_bytes(b"notes of the person")
                self.path("contact-sheet.jpg").unlink()
                (self.tmp / "brolls" / "previews" / "a.jpg").write_bytes(preview)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                for _run in range(2):
                    self.deliver()
                    self.assertEqual(b"notes of the person", saved.read_bytes())
                    self.assertEqual(preview, self.path("contact-sheet.jpg").read_bytes())
                self.assertNotIn("old_files", self.item("a")["delivery"])
                # Next to another cut it could be the sheet of the earlier one: it is named, and stays.
                self.new_cut("a")
                self.assertIn(saved.name, self.all_refused())
                self.assertEqual(b"notes of the person", saved.read_bytes())

    def test_a_sheet_with_notes_is_named_in_every_run_until_the_person_moves_it(self):
        """The preview has another format since then, and the shot was rejected: no run forgets the sheet."""
        for world in self.each("a"):
            with world:
                noted = self.path("contact-sheet.jpg")
                noted.write_bytes(b"notes of the person")
                (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"new preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.assertIn(noted.name, self.all_refused())
                self.path("contact-sheet.png").unlink()
                self.reject("a")
                for _run in range(3):
                    self.assertIn(noted.name, self.all_refused())
                    self.assertEqual(b"notes of the person", noted.read_bytes())
                noted.rename(self.tmp / "kept by the person")
                self.deliver()
                self.assertFalse(noted.parent.exists())

    @unittest.skipIf(NOBODY_IS_REFUSED, "needs a file that it cannot read")
    def test_a_preview_that_cannot_be_read_does_not_say_which_sheet_was_delivered(self):
        for world in self.each("a"):
            with world:
                preview = self.tmp / "brolls" / "previews" / "a.png"
                preview.write_bytes(b"new preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.deliver()
                self.path("contact-sheet.png").rename(self.path("contact-sheet.webp"))
                with self.closed(preview, 0):
                    self.assertIn("Could not", self.all_refused())
                self.deliver()
                self.assertEqual(b"new preview", self.path("contact-sheet.png").read_bytes())


class SavedMeanwhileTests(CutShortCase):
    """The person exports a clip under the name of the delivered one while `deliver` is placing it."""

    def saving(self, dest, step):
        """Save the file of the person at `dest` right before, or right after, the step of `deliver` that writes it."""
        real = {name: getattr(effects, name) for name in ("link", "copy_file")}

        saved = []

        def save():
            if not saved:
                saved.append(dest.write_bytes(b"export of the person"))

        def around(name):
            def call(src, dst, **options):
                near = Path(dst).name.startswith(dest.name)
                if near and step == "before":
                    save()
                done = real[name](src, dst, **options)
                if near and step == "after":
                    save()
                return done

            return call

        return patch.multiple(effects, link=around("link"), copy_file=around("copy_file"))

    def test_the_file_of_the_person_stays_and_is_named(self):
        for change in ("first", "new cut"):
            for world in self.each("a", "b", step=("before", "after")):
                with world as (mode, step), self.subTest(change=change):
                    if mode != COPY and step == "after":
                        continue  # the name is taken in one step
                    dest = self.path("")
                    if change == "first":
                        self.take_away(dest)
                    else:
                        self.new_cut("a")
                    with self.saving(dest, step), self.assertRaises(ValueError) as caught:
                        self.deliver()
                    self.assertIn(dest.name, str(caught.exception))
                    self.assertIn("looks like your edit", str(caught.exception))
                    self.assertEqual(b"export of the person", dest.read_bytes())
                    for _ in range(2):
                        self.assertIn(dest.name, self.all_refused())
                        self.assertEqual(b"export of the person", dest.read_bytes())
                    self.assertEqual([], [path.name for path in self.folder().iterdir() if "part" in path.name])
                    dest.rename(self.tmp / "export.mp4")
                    self.deliver()
                    self.assertEqual(self.item("a")["output"]["sha256"], digest(dest))
                    self.assertNotEqual("deliver", self.next_step()["step"])

    def test_a_contact_sheet_saved_meanwhile_stops_only_its_clip(self):
        for world in self.each("a", "b", step=("before", "after")):
            with world as (_mode, step):
                sheet = self.path("contact-sheet.jpg")
                sheet.unlink()
                self.new_cut("b")
                with self.saving(sheet, step), self.assertRaises(ValueError) as caught:
                    self.deliver()
                self.assertIn(sheet.name, str(caught.exception))
                self.assertIn("looks like your edit", str(caught.exception))
                self.assertEqual(b"export of the person", sheet.read_bytes())
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())

    def test_a_link_that_cannot_be_made_read_only_gives_way_to_the_next_way(self):
        for world in self.each("a", modes=(HARDLINK,)):
            with world:
                self.take_away(self.path(""))
                freeze = delivery_files._freeze

                def refused(path, method, *, freeze=freeze):
                    if method != "copy":
                        raise PermissionError(1, "Operation not permitted")
                    freeze(path, method)

                with patch.object(delivery_files, "_freeze", refused):
                    self.deliver()
                self.assertEqual("copy", self.item("a")["delivery"]["method"])
                self.assertEqual(1, self.path("").stat().st_nlink)

    def test_a_file_saved_over_the_new_clip_before_the_sheet_fails(self):
        """The rest of the slot fails: `deliver` takes back what it placed, and not what is there now."""
        for world in self.each("a", "b", saved=(True, False)):
            with world as (_mode, saved):
                dest, earlier = self.path(""), self.path("").read_bytes()
                self.new_cut("a")
                self.new_preview("a")

                def full(*_args, saved=saved, **_options):
                    if saved:
                        self.put("", b"export of the person")
                    raise OSError(28, "No space left on device")

                with patch.object(delivery, "copy_sheet", full), self.assertRaises(OSError):
                    self.deliver()
                self.assertEqual(b"export of the person" if saved else earlier, dest.read_bytes())

    def test_a_file_saved_over_the_hardlink_while_its_copy_is_made(self):
        """`GB_DELIVERY_COPY` was turned on: the copy takes the place of the hardlink, and only of the hardlink."""
        for world in self.each("a", modes=(HARDLINK,)):
            with world, delivery_mode(COPY):
                dest, copy_file = self.path(""), effects.copy_file

                def saved(src, part, *, dest=dest, copy_file=copy_file, **options):
                    done = copy_file(src, part, **options)
                    if Path(part).name.startswith(dest.name):
                        self.put("", b"export of the person")
                    return done

                with patch.object(effects, "copy_file", saved), self.assertRaises(ValueError) as caught:
                    self.deliver()
                self.assertIn("looks like your edit", str(caught.exception))
                self.assertEqual(b"export of the person", dest.read_bytes())
                self.assertEqual([], list(self.folder().glob("*.part")))


class OneClipOnlyTests(CutShortCase):
    def test_the_set_of_a_rejected_clip_stays_whole_while_the_next_one_cannot_take_its_place(self):
        """Also its contact sheet with another extension, which is no name of the clip that waits."""
        for world in self.each("a", "b"):
            with world:
                (self.tmp / "brolls" / "previews" / "a.png").write_bytes(b"new preview")
                self.change("a", lambda c: c["preview"].update(contact_sheet_path="previews/a.png"))
                self.deliver()
                self.reject("a")
                (self.tmp / "brolls" / "clips" / "b.mp4").rename(self.tmp / "b.mp4")
                self.all_refused()
                there = [self.path(name).name for name in ("", "ORIGEM.md", "contact-sheet.png")]
                self.assertEqual(there, [name for name in there if os.path.lexists(self.path(name))])

    def test_a_clip_that_only_waits_for_its_sheet_lets_its_earlier_place_go_in_the_same_run(self):
        """The first shot comes back: the second one is still next to the changed sheet that kept it there."""
        for world in self.each("a", "b"):
            with world:
                approved = copy.deepcopy(self.item("a"))
                self.put("contact-sheet-2.jpg", b"notes of the person")
                self.reject("a")
                self.all_refused()
                self.change("a", lambda c, item=approved: (c.clear(), c.update(item, delivery=None)))
                said = self.all_refused()
                self.assertIn("contact-sheet-2.jpg", said)
                self.assertNotIn("still belongs to", said)
                self.assertEqual(b"content of clips/a.mp4", self.path("").read_bytes())
                self.assertEqual(b"content of clips/b.mp4", self.path("-2").read_bytes())
                tree = self.tree()
                self.assertEqual(said, self.all_refused())
                self.assertEqual(tree, self.tree())

    def test_the_record_keeps_the_proof_of_a_sheet_that_the_person_changed(self):
        for world in self.each("a"):
            with world:
                before = self.item("a")["delivery"]
                self.put("contact-sheet.jpg", b"notes of the person")
                self.new_preview("a")
                self.all_refused()
                self.assertEqual({**before, "stopped": True}, self.item("a")["delivery"])

    def test_the_sheet_changed_in_the_new_place_has_the_proof_of_that_place(self):
        """The run was cut short there, and the record still speaks of the earlier place and of the earlier preview."""
        for world in self.each("a"):
            with world:
                self.move_to_other_beat()
                self.new_preview("a")
                self.cut_before_the_sweep()
                earlier, now = self.folders()
                sheet = now / "contact-sheet.jpg"
                self.take_away(sheet)
                sheet.write_bytes(b"notes of the person")
                self.assertIn(f"{now.name}/contact-sheet.jpg", self.all_refused())
                record = self.item("a")["delivery"]
                self.assertEqual(f"entrega/{now.name}/{now.name}.mp4", record["path"])
                proof = {rel: said["sha256"] for rel, said in delivery_record.old_files(self.item("a")).items()}
                self.assertEqual({f"{now.name}/contact-sheet.jpg": digest(self.tmp / "brolls/previews/a.jpg")}, proof)
                self.assertFalse(earlier.exists())
                self.assertIn(f"{now.name}/contact-sheet.jpg", self.all_refused())
                sheet.rename(self.tmp / "notes.jpg")
                self.deliver()
                self.assertNotIn("old_files", self.records())
                self.assertEqual(b"new preview", sheet.read_bytes())

    def test_a_folder_that_only_the_listing_shows_to_be_closed_has_no_file_that_anybody_can_see(self):
        """On Windows `os.access` does not look at the permissions of a folder."""
        for world in self.each("a", modes=(COPY,)):
            with world:
                denied = PermissionError(13, "Access is denied")
                slot = (self.folder().name, "")
                self.assertEqual(3, len(delivery_record.slot_files(self.tmp / "entrega", slot)))
                with patch.object(delivery_record, "names_in", side_effect=denied):
                    self.assertEqual(set(), delivery_record.slot_files(self.tmp / "entrega", slot))

    def test_a_clip_changed_in_place_does_not_mark_the_ones_that_would_take_its_name(self):
        for world in self.each("a", "b", "c", modes=(HARDLINK,)):
            with world:
                media = self.path("")
                media.chmod(0o644)
                media.write_bytes(b"cut of the person")
                for _ in range(3):
                    self.all_refused()
                    checked = [self.item(name)["output"]["verified"] for name in "abc"]
                    self.assertEqual([False, True, True], checked)

    def test_a_clip_changed_through_its_link_gets_the_same_advice_in_each_run(self):
        for world in self.each("a", "b", modes=(SYMLINK,), text=("as it was", "gone")):
            with world as (_mode, text):
                media = self.path("-2")
                if text == "gone":
                    self.path("ORIGEM-2.md").unlink()
                media.chmod(0o644)
                media.write_bytes(b"cut of the person")
                said = self.all_refused()
                self.assertIn("Run `verify` and then `fetch", said)
                for _ in range(2):
                    self.assertEqual(said, self.all_refused())
                    self.assertTrue(media.is_symlink())

    @needs_symlink
    def test_the_record_says_link_of_a_link_that_a_run_left(self):
        """Delivered by hardlink or copy; a later run, on a disk with symbolic links only, was cut short."""
        for world in self.each("a", modes=(COPY, HARDLINK)):
            with world as (mode, _case):
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                self.new_cut("a")
                self.change("a", lambda c, mode=mode: c["delivery"].update(method=None, last_method=mode))
                media = self.path("")
                self.take_away(media)
                media.symlink_to(self.tmp / "brolls" / "clips" / "a-r2.mp4")
                rel, sha256 = f"{media.parent.name}/{media.name}", self.item("a")["output"]["sha256"]
                self.change("a", lambda c, said=[(rel, sha256)]: delivery_record.announce(c, said))
                self.path("ORIGEM.md").unlink()
                self.move_to_other_beat()
                with delivery_mode(SYMLINK):
                    said = self.all_refused()
                    self.assertNotIn(media.name, said)
                    self.assertEqual(said, self.all_refused())

    def test_when_the_last_clip_cannot_move_the_ones_before_it_stay_where_they_were(self):
        """A shot comes back to the start of the beat, and each clip moves one number up: the last one goes first."""
        for world in self.each("a", "b", "c"):
            with world:
                before = copy.deepcopy(self.item("a"))
                self.reject("a")
                self.deliver()
                self.change("a", lambda c, before=before: (c.clear(), c.update(before, delivery=None)))
                tree, place = self.tree(), delivery.link_or_copy

                def refused(src, dest, *, place=place, **options):
                    if dest.stem.endswith("-3"):
                        raise PermissionError(1, "Operation not permitted", str(dest))
                    return place(src, dest, **options)

                with patch.object(delivery, "link_or_copy", refused), self.assertRaises(ValueError):
                    self.deliver()
                self.assertEqual(tree, self.tree())
                self.deliver()
                clips = [self.path(name).read_bytes() for name in ("", "-2", "-3")]
                self.assertEqual([f"content of clips/{name}.mp4".encode() for name in "abc"], clips)

    def with_or_without_a_new_cut(self):
        cases = [(mode, new_cut) for mode in (COPY, HARDLINK) for new_cut in (False, True)]
        return [(case, self.delivered(("a",), case[0], "new cut", case[1])) for case in cases]

    @needs_symlink
    def test_a_link_in_the_place_of_a_file_that_stayed_is_the_person_s(self):
        """The clip stays at its earlier place, next to notes of the person: the record says that it is no link."""
        for (mode, new_cut), world in self.with_or_without_a_new_cut():
            with world:
                media = self.path("")
                self.path("contact-sheet.jpg").write_bytes(b"notes of the person")
                if new_cut:
                    self.new_cut("a")
                    self.change("a", delivery_sweep.out_of_date)
                self.move_to_other_beat()
                self.assertNotIn(media.name, self.all_refused())
                old = delivery_record.old_files(self.item("a"))[f"{media.parent.name}/{media.name}"]
                self.assertEqual(mode, old["method"])
                self.take_away(media)
                media.symlink_to(self.tmp / "brolls" / "clips" / "a.mp4")
                self.assertIn(media.name, self.all_refused())
                self.assertTrue(media.is_symlink())

    def test_two_swapped_clips_stay_also_when_one_has_no_record(self):
        """An older manifest was put back: only the `ORIGEM.md` next to the second one says which clip was there."""
        for world in self.each("a", "b", modes=(COPY, HARDLINK)):
            with world:
                first, second = self.path(""), self.path("-2")
                first.rename(self.tmp / "swap")
                second.rename(first)
                (self.tmp / "swap").rename(second)
                self.change("b", lambda c: c.pop("delivery"))
                self.move_to_other_beat()
                self.assertIn(first.name, self.all_refused())
                self.assertEqual([True, True], [path.exists() for path in (first, second)])

    def test_a_copy_of_the_person_with_another_extension_has_one_answer_in_every_run(self):
        """`<folder>.mov` holds the second clip, and notes on a sheet keep the earlier folder there."""
        for world in self.each("a", "b", modes=(COPY,)):
            with world:
                folder = self.folder()
                copy = folder / f"{folder.name}.mov"
                copy.write_bytes(self.path("-2").read_bytes())
                self.path("contact-sheet-2.jpg").write_bytes(b"notes of the person")
                self.move_to_other_beat()
                there = []
                for _ in range(3):
                    said = self.all_refused()
                    there.append((said, copy.exists()))
                self.assertEqual(1, len(set(there)))


if __name__ == "__main__":
    unittest.main()
