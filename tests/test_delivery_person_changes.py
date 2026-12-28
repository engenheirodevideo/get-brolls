"""What a person does inside `entrega/` stays there, in each way of delivering, whatever changes in the project next.

A file with the bytes of a clip is not always the one that `deliver` left: two clips swapped, a link in the place of a
file, notes on a contact sheet. Each one is named in a conflict and keeps its place, and the way out that the message
gives works. What `deliver` did leave still gives way without a question, also in a folder of an earlier version.
"""

import contextlib
import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _delivery_modes import COPY, HARDLINK, MODES, SYMLINK, delivery_mode
from _portable import unlink_frozen
from _posix import POSIX_OS
from _symlink import needs_symlink
from test_delivery_right_file import DeliveryCase, clip
from test_delivery_safety import SUGGESTS_DELETING

from getbrolls import delivery, delivery_render, delivery_sweep, status_report
from getbrolls.commands import mark_rejected
from getbrolls.ledger import Ledger, digest
from getbrolls.models import id_stem
from getbrolls.runtime import force_rmtree

# What `ORIGEM.md` looked like up to 2.6.5: other labels, and no mark.
OLD_ORIGIN = """---
type: delivery-origin
status: current
created: 2026-12-01
updated: 2026-12-01
tags: [get-brolls, entrega]
---

# Origem de {media}

- Arquivo: `{media}`
- Candidato: `{id}`
- Título na fonte: Title
- Fonte: https://example.org/a
- Autor: creator
- Trecho usado: 0 s → 2 s
- Direitos: permitted
- Licença: consulte a evidência
- Licença URL: não informada
- Evidência: Conditions checked
- Aprovado por: reviewer (chat)
- sha256 do arquivo coletado: `{sha256}`
- Original canônico: `brolls/{path}`

**Editar aqui é editar o original.** Copie antes.

Este arquivo é gerado por `deliver`. A pasta pode ser apagada.
"""


class PersonCase(DeliveryCase):
    def each(self, *names, modes=MODES, **case):
        """One context per way of delivering and per value of the one case: a new project with the clips `names`."""
        (label, values), *_ = [*case.items(), ("case", (None,))]
        return [self.delivered(names, mode, label, value) for mode in modes for value in values]

    @contextlib.contextmanager
    def delivered(self, names, mode, label, value):
        with self.subTest(mode=mode, **{label: value}), delivery_mode(mode):
            self.setUp()
            self.same_beat(*names)
            yield mode, value

    def path(self, name):
        """`""` or `"-2"`: the media of that number. Another name: that file of the beat folder."""
        folder = self.folder()
        return folder / (name if "." in name else f"{folder.name}{name}.mp4")

    def put(self, name, data):
        """The person saves `data` under a name of the delivery, as an editor does: a new file in its place."""
        path = self.path(name)
        self.take_away(path)
        path.write_bytes(data)
        return path

    def take_away(self, path):
        """Remove a name of the delivery without following a link nor unlocking the clip of the project."""
        if path.is_symlink():
            path.unlink()
        else:
            unlink_frozen(path)

    def item(self, name):
        return next(c for c in Ledger(self.tmp, recover=False).data["items"] if c["source_id"] == name)

    def change(self, name, change):
        ledger = Ledger(self.tmp)
        c = next(c for c in ledger.data["items"] if c["source_id"] == name)
        change(c)
        ledger.save_many("test", [c])

    def add_a_note(self):
        origin = self.path("ORIGEM.md")
        origin.write_text(origin.read_text(encoding="utf-8") + "\nMy note.\n", encoding="utf-8")

    def folders(self):
        return sorted(path for path in (self.tmp / "entrega").iterdir() if path.is_dir())

    def reject(self, name):
        self.change(name, lambda c: mark_rejected(c, "not this one"))

    def new_cut(self, name):
        """`fetch` of another range: the next revision is in the record, and the earlier clip stays on the disk."""
        path = self.tmp / "brolls" / "clips" / f"{name}-r2.mp4"
        path.write_bytes(f"new cut of {name}".encode())
        self.change(name, lambda c: c["output"].update(path=f"clips/{path.name}", sha256=digest(path)))

    def new_preview(self, name, data=b"new preview"):
        """`preview` writes the sheet of the project again: another file, under the same name."""
        sheet = self.tmp / "brolls" / "previews" / f"{name}.jpg"
        staged = sheet.with_name("staged.jpg")
        staged.write_bytes(data)
        staged.replace(sheet)

    def move_to_other_beat(self):
        """BRIEF.md gives the beat another target: every clip goes to a folder with another name."""
        brief = self.tmp / "BRIEF.md"
        text = brief.read_text(encoding="utf-8")
        self.assertIn("Main stage", text)
        brief.write_text(text.replace("Main stage", "Small stage"), encoding="utf-8")

    def retire(self):
        """The beat leaves the script: BRIEF.md keeps its id, and says so."""
        brief = self.tmp / "BRIEF.md"
        text = brief.read_text(encoding="utf-8")
        self.assertIn('"target": "Main stage"', text)
        brief.write_text(
            text.replace('"target": "Main stage"', '"target": "Main stage", "retired": true'), encoding="utf-8"
        )
        script = '---\ntype: roteiro\ngenero: reels\ntema: "t"\n---\n'
        (self.tmp / "ROTEIRO.md").write_text(script, encoding="utf-8")

    def after(self, change):
        """One of the changes of the project that come after the one of the person."""
        {
            "nothing": lambda: None,
            "other beat": self.move_to_other_beat,
            "rejected": lambda: self.reject("a"),
            "new preview": lambda: self.new_preview("a"),
            "new cut": lambda: self.new_cut("a"),
        }[change]()

    def all_refused(self):
        """The conflicts of a `deliver` that fails, the same ones as in the dry run."""
        planned = delivery.build_delivery(self.tmp, dry_run=True)
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(self.tmp)
        self.assertEqual(" ".join(planned["conflicts"]), str(caught.exception))
        return str(caught.exception)

    def of_an_earlier_version(self):
        """Turn the delivery into one of 2.6.4: the texts have no mark, and the records no sha256 of the clip."""
        ledger = Ledger(self.tmp)
        for c in ledger.data["items"]:
            media = self.tmp / c["delivery"]["path"]
            tail = media.stem.removeprefix(media.parent.name)
            text = OLD_ORIGIN.format(
                media=media.name, id=c["id"], sha256=c["output"]["sha256"], path=c["output"]["path"]
            )
            origin = media.parent / f"ORIGEM{tail}.md"
            origin.write_text(text, encoding="utf-8")
            self.assertTrue(delivery_render.untouched(origin, delivery_render.ORIGIN_TYPE))
            c["delivery"].pop("sha256")
        ledger.save_many("test", ledger.data["items"])

    def link_the_sheets(self, mode):
        """Up to 2.6.6 the contact sheet was delivered like the clip: a link to the preview, or a copy of it."""
        for tail, name in (("", "a"), ("-2", "b")):
            sheet, preview = self.path(f"contact-sheet{tail}.jpg"), self.tmp / "brolls" / "previews" / f"{name}.jpg"
            if mode != COPY and sheet.exists():
                sheet.unlink()
                (sheet.symlink_to if mode == SYMLINK else sheet.hardlink_to)(preview)


class ContactSheetTests(PersonCase):
    """The sheet is where people write notes: it is a file of its own, never another name of the preview."""

    def test_notes_on_a_sheet_never_reach_the_project_and_survive_a_new_preview(self):
        for world in self.each("a", "b"):
            with world:
                sheet, preview = self.path("contact-sheet.jpg"), self.tmp / "brolls" / "previews" / "a.jpg"
                sheet.write_bytes(b"NOTES OF THE PERSON")
                self.assertEqual(b"content of previews/a.jpg", preview.read_bytes())
                for _ in range(2):
                    self.assertIn(sheet.name, self.all_refused())
                    self.assertEqual(b"NOTES OF THE PERSON", sheet.read_bytes())
                    self.new_preview("a")
                sheet.rename(sheet.with_name("notes.jpg"))  # what the message says to do
                delivery.build_delivery(self.tmp)
                self.assertEqual(b"new preview", sheet.read_bytes())

    def test_a_sheet_that_an_earlier_version_linked_becomes_a_copy(self):
        for world in self.each("a", "b", change=("nothing", "other beat", "rejected", "new preview")):
            with world as (mode, change):
                self.link_the_sheets(mode)
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                delivery.build_delivery(self.tmp)
                for sheet in (self.tmp / "entrega").rglob("contact-sheet*"):
                    self.assertFalse(sheet.is_symlink())
                    self.assertEqual(1, sheet.stat().st_nlink)
                self.assertEqual(b"new preview" if change == "new preview" else b"content of previews/a.jpg",
                                 (self.tmp / "brolls" / "previews" / "a.jpg").read_bytes())  # fmt: skip

    def test_notes_on_a_sheet_that_shares_the_file_of_the_preview_are_a_conflict(self):
        for world in self.each("a", "b", modes=(HARDLINK,), change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                self.link_the_sheets(HARDLINK)
                sheet = self.path("contact-sheet.jpg")
                sheet.write_bytes(b"NOTES OF THE PERSON")
                self.after(change)
                self.assertIn(sheet.name, self.all_refused())
                self.assertEqual(b"NOTES OF THE PERSON", sheet.read_bytes())

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a file it cannot read")
    def test_a_preview_that_cannot_be_read_is_a_conflict_and_the_record_stays(self):
        for world in self.each("a", "b"):
            with world:
                before, preview = self.item("a")["delivery"], self.tmp / "brolls" / "previews" / "a.jpg"
                preview.chmod(0)
                message = self.all_refused()
                preview.chmod(0o644)
                self.assertIn("Could not", message)
                self.assertIn("contact", message)
                self.assertEqual(before, self.item("a")["delivery"])
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("a", "b"), self.left_behind())


class SwappedFilesTests(PersonCase):
    CHANGES = ("nothing", "other beat", "rejected")

    def swap(self, first, second):
        """Two files change names; a link moves as a link."""
        first, second = self.path(first), self.path(second)
        between = first.with_name("between")
        first.rename(between)
        second.rename(first)
        between.rename(second)

    def stay(self, change, *paths):
        """After `change`, a run names each of `paths`, and they are as the person left them after another run too."""
        before = {path: path.read_bytes() for path in paths}
        self.after(change)
        message = self.all_refused()
        for path in paths:
            self.assertIn(path.relative_to(self.tmp).as_posix(), message)
        with contextlib.suppress(ValueError):
            delivery.build_delivery(self.tmp)
        self.assertEqual(before, {path: path.read_bytes() for path in paths})

    def test_two_clips_that_changed_places_stay_where_the_person_put_them(self):
        """With the first shot rejected, the second one has its new place already: only the first is in the way."""
        for world in self.each("a", "b", change=self.CHANGES):
            with world as (_mode, change):
                self.swap("", "-2")
                paths = [self.path("-2")] if change == "rejected" else [self.path(""), self.path("-2")]
                self.stay(change, *paths)
                for path in paths:  # what the message says to do
                    self.take_away(path)
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())

    def test_a_clip_copied_over_another_one_stays(self):
        for world in self.each("a", "b", change=("nothing", "other beat")):
            with world as (_mode, change):
                self.stay(change, self.put("", b"content of clips/b.mp4"))

    def test_two_contact_sheets_that_changed_places_stay(self):
        for world in self.each("a", "b", change=self.CHANGES):
            with world as (_mode, change):
                names = ("contact-sheet.jpg", "contact-sheet-2.jpg")
                self.swap(*names)
                self.stay(change, *(self.path(name) for name in names[change == "rejected" :]))

    def test_a_clip_edited_in_place_stays_when_the_shot_is_rejected(self):
        """The clip and its hardlink are one file: with the shot out of the plan, nothing else tells of the edit."""
        for world in self.each("a", "b", modes=(HARDLINK,)):
            with world:
                media = self.path("")
                media.chmod(0o644)
                media.write_bytes(b"cut of the person")
                self.reject("a")
                self.assertIn(media.name, self.all_refused())
                self.assertEqual(b"cut of the person", media.read_bytes())

    def test_the_changed_clip_that_fetch_kept_aside_gives_way_to_the_clip_collected_again(self):
        """`verify` and `fetch` after an edit in place: the edit is safe in `<name>-changed.mp4`, and all goes on."""
        for world in self.each("a", "b", modes=(HARDLINK,)):
            with world:
                media, original = self.path(""), self.tmp / "brolls" / clip("a")
                media.chmod(0o644)
                media.write_bytes(b"cut of the person")
                original.rename(original.with_name("a-changed.mp4"))
                original.write_bytes(b"content of clips/a.mp4")
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("a", "b"), self.left_behind())

    def test_in_the_folder_of_an_earlier_version_the_clips_go_back_to_their_places(self):
        """Nothing there says which clip `deliver` left under each name, and no clip is lost: the first run goes on."""
        for world in self.each("a", "b", change=self.CHANGES):
            with world as (mode, change):
                self.link_the_sheets(mode)
                self.of_an_earlier_version()
                self.swap("", "-2")
                self.swap("contact-sheet.jpg", "contact-sheet-2.jpg")
                self.after(change)
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())


@needs_symlink
class LinksOfThePersonTests(PersonCase):
    """A link holds no bytes, but somebody put it there: only the one that `deliver` made gives way."""

    def linked(self, name, target):
        path = self.path(name)
        self.take_away(path)
        path.symlink_to(self.tmp / "brolls" / target)
        return path

    def test_a_link_in_the_place_of_a_file_is_a_conflict(self):
        cases = (
            ("", clip("a")), ("", clip("b")), ("", "clips/gone.mp4"),
            ("contact-sheet.jpg", "previews/a.jpg"), ("contact-sheet.jpg", "previews/b.jpg"),
        )  # fmt: skip
        for change in ("nothing", "other beat", "rejected"):
            for world in self.each("a", "b", modes=(HARDLINK, COPY), case=cases):
                with world as (_mode, case), self.subTest(change=change):
                    path = self.linked(*case)
                    target = path.readlink()
                    self.after(change)
                    self.assertIn(path.name, self.all_refused())
                    self.assertEqual(target, path.readlink())
                    path.unlink()  # what the message says to do
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())

    def test_with_symbolic_links_only_the_one_to_its_own_clip_gives_way(self):
        for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat")):
            with world as (_mode, change):
                path = self.linked("", clip("b"))
                self.after(change)
                self.assertIn(path.name, self.all_refused())
                self.assertEqual("b.mp4", path.readlink().name)
        for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
            with world as (_mode, change):
                self.linked("", clip("a"))
                self.after(change)
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())

    def test_a_link_to_an_edit_of_the_person_is_a_conflict_whatever_its_name(self):
        """An editor names the export after the clip that it opened. `fetch` keeps how the file there was made."""
        for folder, end in (("my edits", "-r1-graded.mp4"), ("my edits", "-r1.mp4"), ("broll", "-r1 copy.mp4")):
            for world in self.each("a", "b", change=("nothing", "fetch", "other beat")):
                with world as (mode, change), self.subTest(end=end):
                    if change == "fetch":
                        self.change("a", lambda c, mode=mode: c["delivery"].update(method=None, last_method=mode))
                    target = self.tmp / folder / f"{id_stem(self.item('a')['id'])}{end}"
                    target.parent.mkdir()
                    target.write_bytes(b"graded")
                    path = self.path("")
                    self.take_away(path)
                    path.symlink_to(target)
                    self.after("nothing" if change == "fetch" else change)
                    self.assertIn(path.name, self.all_refused())
                    self.assertEqual(target, path.readlink())

    def test_a_link_in_the_place_of_a_text_is_never_deleted(self):
        for world in self.each("a", "b"):
            with world:
                origin = self.linked("ORIGEM.md", clip("a"))
                self.move_to_other_beat()
                report = delivery.build_delivery(self.tmp)
                self.assertIn(origin.relative_to(self.tmp / "entrega").as_posix(), report["kept"])
                self.assertTrue(origin.is_symlink())

    def test_the_links_of_a_project_that_moved_are_still_the_ones_that_deliver_made(self):
        for how in (Path.rename, lambda old, new: shutil.copytree(old, new, symlinks=True)):
            for world in self.each("a", "b", modes=(SYMLINK,), change=("nothing", "other beat", "rejected")):
                with world as (_mode, change):
                    self.link_the_sheets(SYMLINK)
                    moved = self.tmp.with_name(self.tmp.name + "-moved")
                    self.addCleanup(shutil.rmtree, moved, ignore_errors=True)
                    how(self.tmp, moved)
                    self.tmp.mkdir(exist_ok=True)  # the cleanup of the test takes it away
                    self.tmp = moved
                    self.after(change)
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(self.expected(*("b" if change == "rejected" else "ab")), self.left_behind())
                    for path in self.folder().glob("*.mp4"):
                        self.assertIn(moved, path.readlink().parents)

    def test_the_links_of_a_moved_project_give_way_to_a_new_clip_and_with_notes_in_the_text(self):
        """`fetch` takes the method out of the record, and a note takes the mark out of `ORIGEM.md`: the link stays."""
        for notes in (False, True):
            for world in self.each("a", "b", modes=(SYMLINK,), change=("new cut", "other beat")):
                with world as (_mode, change), self.subTest(notes=notes):
                    moved = self.tmp.with_name(self.tmp.name + "-moved")
                    self.addCleanup(shutil.rmtree, moved, ignore_errors=True)
                    self.tmp.rename(moved)
                    self.tmp.mkdir()  # the cleanup of the test takes it away
                    self.tmp = moved
                    self.change("a", lambda c: c["delivery"].update(method=None))
                    if notes:
                        self.add_a_note()
                    old = self.folder()
                    # So does the one of an earlier preview, which 2.6.6 made for the contact sheet.
                    sheet, stem = old / "contact-sheet.jpg", id_stem(self.item("a")["id"])
                    sheet.unlink()
                    sheet.symlink_to(self.tmp.with_name("gone") / f"brolls/previews/{stem}-r1-0a1b2c-sheet.jpg")
                    self.after(change)
                    # A link of an earlier revision has the name of the shot and another number.
                    link = old / f"{old.name}.mp4"
                    link.unlink()
                    link.symlink_to(self.tmp.with_name("gone") / f"brolls/clips/{id_stem(self.item('a')['id'])}-r1.mp4")
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    delivery.build_delivery(self.tmp)
                    media = next(path for path in self.folders()[-1].glob("*.mp4") if "-2." not in path.name)
                    self.assertIn(moved, media.readlink().parents)

    def test_a_beat_folder_that_is_a_link_gets_nothing_wherever_it_leads(self):
        for where in ("entrega/mine", "outside", "nowhere"):
            for world in self.each("a", "b", change=("nothing", "new cut")):
                with world as (_mode, change), self.subTest(where=where):
                    folder, target = self.folder(), self.tmp / where
                    if where == "nowhere":
                        force_rmtree(folder)
                    else:
                        folder.rename(target)
                    folder.symlink_to(target, target_is_directory=True)
                    before = sorted(target.rglob("*")), [p.read_bytes() for p in sorted(target.rglob("*.mp4"))]
                    if change == "new cut":
                        self.new_cut("a")
                    self.assertIn(f"{folder.name} is a link", self.all_refused())
                    self.assertEqual(
                        before, (sorted(target.rglob("*")), [p.read_bytes() for p in sorted(target.rglob("*.mp4"))])
                    )
                    self.assertTrue(folder.is_symlink())


class LastCopyTests(PersonCase):
    """The clip is no longer in the project, and the file in `entrega/` may be all that is left of it."""

    def test_the_only_copy_of_a_clip_is_never_deleted_nor_offered_for_it(self):
        changes = ("nothing", "other beat", "rejected", "new cut")
        for old in (False, True):
            for world in self.each("a", "b", modes=(HARDLINK, COPY), change=changes):
                with world as (_mode, change), self.subTest(earlier_version=old):
                    if old:
                        self.of_an_earlier_version()
                    media, original = self.path(""), self.tmp / "brolls" / clip("a")
                    unlink_frozen(original)
                    self.after(change)
                    for _ in range(2):
                        message = self.all_refused()
                        self.assertNotRegex(message, SUGGESTS_DELETING)
                        self.assertEqual(b"content of clips/a.mp4", media.read_bytes())
                    self.assertNotRegex(self.index().partition("## Conflicts")[2], SUGGESTS_DELETING)
                    shutil.copy2(media, original)
                    delivery.build_delivery(self.tmp)  # the clip is in the project again: nothing is in the way
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))

    def test_the_only_copy_is_known_without_the_text_of_deliver(self):
        """`ORIGEM.md` has a note of the person, or is gone: the record still has the sha256 of the clip."""
        for how in ("note", "deleted"):
            for world in self.each("a", "b", modes=(HARDLINK, COPY), change=("other beat", "rejected", "new cut")):
                with world as (_mode, change), self.subTest(origin=how):
                    media = self.path("")
                    unlink_frozen(self.tmp / "brolls" / clip("a"))
                    if how == "note":
                        self.add_a_note()
                    else:
                        self.path("ORIGEM.md").unlink()
                    self.after(change)
                    message = self.all_refused()
                    # In another beat the clip is still in the plan, and what is said first is that it is missing.
                    self.assertIn("is missing" if change == "other beat" else "may be the only copy", message)
                    self.assertNotRegex(message, SUGGESTS_DELETING)
                    self.assertEqual(b"content of clips/a.mp4", media.read_bytes())

    def test_no_message_about_a_changed_file_suggests_deleting_it(self):
        """A record of 2.6.5 has no sha256, and with a note in `ORIGEM.md` nothing says that it is the last copy."""
        for world in self.each("a", "b", modes=(HARDLINK, COPY), change=("rejected", "new cut")):
            with world as (_mode, change):
                self.of_an_earlier_version()
                self.add_a_note()
                unlink_frozen(self.tmp / "brolls" / clip("a"))
                self.after(change)
                self.assertNotRegex(self.all_refused(), SUGGESTS_DELETING)
                self.assertNotRegex(self.index().partition("## Conflicts")[2], SUGGESTS_DELETING)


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
                    delivery.build_delivery(self.tmp)
                self.assertIn(name, [path.name for path in old.iterdir()])
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())

    def test_a_folder_in_the_place_of_a_file_is_named_and_the_rest_goes_in(self):
        for world in self.each("a", "b", name=("", "contact-sheet.jpg", ".part", "contact-sheet.jpg.part")):
            with world as (_mode, name):
                path = self.path(name.removesuffix(".part"))
                self.take_away(path)
                path = path.with_name(path.name + ".part") if name.endswith(".part") else path
                path.mkdir()
                (path / "mine.txt").write_text("mine", encoding="utf-8")
                self.new_cut("b")
                self.assertIn(f"{path.name} is a folder", self.all_refused())
                self.assertEqual(b"new cut of b", self.path("-2").read_bytes())
                path.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                self.assertEqual(b"content of clips/a.mp4", self.path("").read_bytes())

    def test_what_is_in_the_place_of_an_unfinished_text_is_named(self):
        """`deliver` writes a text under `<name>.tmp` first: through a link, it would write over the file behind it."""
        places = [(name, what) for name in ("README.md", "ORIGEM.md") for what in ("folder", "link")]
        for world in self.each("a", "b", modes=(HARDLINK,), place=places):
            with world as (_mode, (name, what)):
                unfinished = (self.tmp / "entrega" if name == "README.md" else self.folder()) / f"{name}.tmp"
                other, mine = self.path("-2"), self.tmp / "mine.txt"
                mine.write_text("mine", encoding="utf-8")
                if what == "folder":
                    unfinished.mkdir()
                    mine = mine.rename(unfinished / "mine.txt")
                else:
                    try:
                        unfinished.symlink_to(mine)
                    except OSError:
                        self.skipTest("this system gives no symbolic links")
                self.new_cut("b")
                self.assertIn(f"{unfinished.name} is a {what}", self.all_refused())
                self.assertEqual("mine", mine.read_text(encoding="utf-8"))
                self.assertEqual(b"new cut of b", other.read_bytes())
                self.assertIsNotNone(self.item("a")["delivery"]["method"])
                unfinished.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)

    def test_a_folder_in_the_place_of_the_earlier_file_gets_another_name(self):
        """`<name>.old.part` is where the earlier file waits while the new one goes in."""
        for world in self.each("a", "b", name=("", "contact-sheet.jpg", "ORIGEM.md")):
            with world as (_mode, name):
                path = self.path(name)
                old = path.with_name(f"{path.name}.old.part")
                old.mkdir()
                (old / "mine.txt").write_text("mine", encoding="utf-8")
                self.new_cut("a")
                self.new_preview("a")
                self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                for _ in range(2):
                    delivery.build_delivery(self.tmp)
                self.assertEqual(b"new cut of a", self.path("").read_bytes())
                self.assertEqual(1, len(list(self.folder().glob("*/mine.txt"))))

    def test_a_folder_in_the_way_of_the_copies_that_were_asked_for_later_is_named(self):
        for world in self.each("a", "b", modes=(HARDLINK,), name=("", "contact-sheet.jpg")):
            with world as (_mode, name):
                self.link_the_sheets(HARDLINK)
                path = self.path(name)
                part = path.with_name(path.name + ".part")
                part.mkdir()
                if not name:
                    delivery.build_delivery(self.tmp)  # nothing to write there
                with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                    self.assertIn(f"{part.name} is a folder", self.all_refused())
                    part.rmdir()
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(1, path.stat().st_nlink)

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
        """The person took away or changed the `ORIGEM.md`: the record still says who made the folder."""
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
                    self.assertEqual([old.name], self.item("a")["delivery"]["old_folders"])
                    path.rename(self.tmp / "kept by the person")
                    delivery.build_delivery(self.tmp)
                    left = [] if text == "gone" else [origin.name for origin in origins]
                    self.assertEqual(left, sorted(found.name for found in old.iterdir()) if old.exists() else [])
                    for origin in origins if left else ():
                        origin.unlink()
                    delivery.build_delivery(self.tmp)
                    self.assertFalse(old.exists())
                    self.assertEqual([None, None], [self.item(n)["delivery"].get("old_folders") for n in "ab"])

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
                self.assertIsNone(self.item("a")["delivery"]["method"])
                with patch.dict(status_report.STAGE_TESTS, pending=lambda _c: True):
                    said = status_report._delivery_next(Ledger(self.tmp, recover=False), None)
                self.assertNotIn("The delivery is ready", str(said))
                sheet.rename(self.tmp / "kept by the person")
                delivery.build_delivery(self.tmp)
                self.assertFalse(old.exists())
                self.assertEqual([None, None], [self.item(name).get("delivery") for name in "ab"])

    def test_a_record_that_names_other_folders_opens_none(self):
        for world in self.each(
            "a", "b", modes=(COPY,), value=("../brolls", ["../brolls", ".", "", 7, "mine"], {"a": 1})
        ):
            with world as (_mode, value):
                mine = self.tmp / "entrega" / "mine" / "mine.mp4"
                mine.parent.mkdir()
                shutil.copy2(self.tmp / "brolls" / clip("a"), mine)
                self.change("a", lambda c, value=value: c["delivery"].update(old_folders=value))
                delivery.build_delivery(self.tmp)
                self.assertTrue(mine.exists() and (self.tmp / "brolls" / clip("a")).exists())
                self.assertNotIn("old_folders", self.item("a")["delivery"])

    def test_a_folder_that_only_a_run_cut_short_made_is_taken_away(self):
        original, sheet = clip("a"), "contact-sheet.jpg.part"
        for world in self.each("a", "b", modes=(HARDLINK,), left=("hardlink", "copy cut short", "text cut short")):
            with world as (_mode, left):
                folder = self.tmp / "entrega" / "07-gone"
                folder.mkdir()
                if left == "hardlink":
                    (folder / "07-gone.mp4").hardlink_to(self.tmp / "brolls" / original)
                elif left == "copy cut short":
                    (folder / "07-gone.mp4.part").write_bytes((self.tmp / "brolls" / original).read_bytes()[:5])
                else:
                    (folder / "ORIGEM.md.tmp").write_text("---", encoding="utf-8")
                (folder / sheet).write_bytes(b"half")
                delivery.build_delivery(self.tmp)
                self.assertFalse(folder.exists())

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


class RecordTests(PersonCase):
    EARLIER = ("other beat", "rejected", "new cut", "new preview")

    def older_manifest(self, change, notes=b""):
        """The manifest from before the last delivery is back; `notes` go into the sheets and the texts first."""
        manifest = self.tmp / "brolls" / "manifest.json"
        earlier = manifest.read_bytes()
        self.after(change)
        delivery.build_delivery(self.tmp)
        for path in [*self.folder().glob("*.jpg"), *self.folder().glob("*.md")] if notes else []:
            path.write_bytes(path.read_bytes() + notes)
        manifest.write_bytes(earlier)

    def test_an_older_manifest_put_back_needs_nothing_from_the_person(self):
        for world in self.each("a", "b", change=self.EARLIER):
            with world as (_mode, change):
                self.older_manifest(change)
                for _ in range(2):
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    self.assertEqual(2, len(delivery.build_delivery(self.tmp)["items"]))

    def test_an_older_manifest_put_back_loses_no_notes(self):
        for world in self.each("a", "b", change=self.EARLIER):
            with world as (_mode, change):
                self.older_manifest(change, b"\nNOTES OF THE PERSON")
                notes = len(self.notes())
                self.assertGreater(notes, 0)
                self.assertIn("contact-sheet.jpg", self.all_refused())
                self.assertEqual(notes, len(self.notes()))

    def notes(self):
        return [
            p for p in (self.tmp / "entrega").rglob("*") if p.is_file() and b"NOTES OF THE PERSON" in p.read_bytes()
        ]

    @unittest.skipIf(
        os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it cannot write to"
    )
    def test_nothing_new_is_delivered_while_the_record_cannot_be_saved(self):
        for world in self.each("a", "b", change=("other beat", "new cut")):
            with world as (_mode, change):
                self.after(change)
                before = {path: path.read_bytes() for path in (self.tmp / "entrega").rglob("*") if path.is_file()}
                state = self.tmp / "brolls"
                state.chmod(0o555)
                try:
                    with self.assertRaises(PermissionError):
                        delivery.build_delivery(self.tmp)
                finally:
                    state.chmod(0o755)
                after = {path: path.read_bytes() for path in (self.tmp / "entrega").rglob("*") if path.is_file()}
                self.assertEqual(before, after)
                delivery.build_delivery(self.tmp)
                self.assertEqual(
                    [], [path.name for path in state.iterdir() if path.name.startswith(".getbrolls-work-")]
                )
                self.assertEqual(2, len(self.left_behind()))

    @unittest.skipIf(
        os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it cannot write to"
    )
    def test_a_delivery_with_nothing_to_change_needs_no_room_for_the_record(self):
        for world in self.each("a", "b"):
            with world:
                (self.tmp / "brolls").chmod(0o555)
                try:
                    self.assertEqual(2, len(delivery.build_delivery(self.tmp)["items"]))
                finally:
                    (self.tmp / "brolls").chmod(0o755)

    def test_a_sheet_and_a_clip_that_no_record_names_stay_and_are_named(self):
        for world in self.each("a", "b"):
            with world:
                folder = self.folder()
                self.move_to_other_beat()
                delivery.build_delivery(self.tmp)
                folder.mkdir(exist_ok=True)
                sheet, media = folder / "contact-sheet.jpg", folder / f"{folder.name}.mp4"
                sheet.write_bytes(b"a sheet whose preview is gone")
                media.write_bytes(b"a clip that is not in the project")
                named = [f"{folder.name}/{path.name}" for path in (media, sheet)]
                self.assertEqual(named, sorted(delivery.build_delivery(self.tmp)["kept"]))
                self.assertTrue(sheet.is_file() and media.is_file())


class SameNameInOtherLettersTests(PersonCase):
    def test_a_clip_whose_extension_changed_only_in_case_stays_delivered(self):
        """On a disk that ignores the case both names are one file, and the sweep never takes it away."""
        for world in self.each("a"):
            with world:
                old = self.tmp / "brolls" / clip("a")
                new = old.with_suffix(".MP4")
                old.rename(new)
                self.change("a", lambda c, name=new.name: c["output"].update(path=f"clips/{name}"))
                report = delivery.build_delivery(self.tmp)
                self.assertEqual(b"content of clips/a.mp4", (self.tmp / report["items"][0]["path"]).read_bytes())
                delivery.build_delivery(self.tmp)
                self.assertEqual(b"content of clips/a.mp4", (self.tmp / report["items"][0]["path"]).read_bytes())


if __name__ == "__main__":
    unittest.main()
