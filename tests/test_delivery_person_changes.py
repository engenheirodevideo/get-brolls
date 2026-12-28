"""What a person does inside `entrega/` stays there, in each way of delivering, whatever changes in the project next.

A file with the bytes of a clip is not always the one that `deliver` left: two clips swapped, a link in the place of a
file, notes on a contact sheet. Each one is named in a conflict and keeps its place, and the way out that the message
gives works. What `deliver` did leave still gives way without a question, also in a folder of an earlier version.
"""

import contextlib
import os
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _delivery_modes import COPY, MODES, SYMLINK, delivery_mode
from _portable import unlink_frozen
from _symlink import needs_symlink
from test_delivery_right_file import DeliveryCase, clip

from getbrolls import delivery, delivery_render
from getbrolls.commands import mark_rejected
from getbrolls.ledger import Ledger, digest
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


@needs_symlink
class LinksOfThePersonTests(PersonCase):
    """A link holds no bytes, but somebody put it there: only the one that `deliver` made gives way."""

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


class RecordTests(PersonCase):
    EARLIER = ("other beat", "rejected", "new cut", "new preview")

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
