"""`entrega/`: what `deliver` left under each name, to tell it from what the person put there.

The bytes alone do not say it: two clips swapped, one copied over another and a link in the place of a file all hold a
collected clip, and yet somebody chose to put it there. The `ORIGEM.md` of a slot says which clip `deliver` left in it,
and the record of that clip says how it was delivered and with which contact sheet. Only a text that still has its mark
counts: next to one from before the mark, or changed since, nothing is known here, and the bytes decide.

It only reads, once per slot and before the first change, so the answer is about the files as the run found them.
"""

import re

from . import delivery_render, delivery_sweep
from .delivery_record import old_files
from .ledger import digest
from .models import id_stem
from .runtime import one_line

# The changed clip that `fetch` moved out of the way when it collected the clip again (`effects.move_aside`).
_KEPT_ASIDE = re.compile(r"-changed(-\d+)?$")


def _method(record):
    """How `deliver` made the file of this record; None when nothing says it."""
    return record.get("method") or record.get("last_method")


def _record_there(rel, said):
    """The record of the file `rel` that stayed at an earlier place, in the form of the one of a delivery."""
    key = "sheet_sha256" if delivery_sweep.is_sheet(rel) else "sha256"
    return {key: said["sha256"], "method": said["method"], "last_method": None}


def _digest(path):
    """sha256 of `path`, or `None` when it cannot be read (a link to a file that is gone, a permission)."""
    try:
        return digest(path)
    except OSError:
        return None


class Left:
    """The files that `deliver` left in `root`, by the `ORIGEM.md` of each slot and the records as they were."""

    def __init__(self, root, link_roots, items, sheet_of):
        self._root, self._link_roots, self._sheet_of = root, link_roots, sheet_of
        # Each item with the record that it had before this run, by its id and by the slot that the record names.
        self._items = {one_line(c["id"]): (c, c.get("delivery") or {}) for c in items}
        # {slot: [(item, its record)]}: a record of an earlier version may still name the slot of another clip.
        self._named = {}
        for c in items:
            slot = delivery_sweep.slot_of(delivery_sweep.delivered_name(c) or "")
            if slot:
                self._named.setdefault(slot, []).append((c, c["delivery"]))
        # What stayed at an earlier place has its own sha256 there, and not the one of the last delivery.
        self._old = {rel: (c, _record_there(rel, said)) for c in items for rel, said in old_files(c).items()}
        self._origins = {}

    @staticmethod
    def _rel(path):
        """`<beat folder>/<file>` of `path`, by the name that it had before `deliver` renamed it aside."""
        return delivery_sweep.split_unfinished(f"{path.parent.name}/{path.name}")[0]

    def _slot(self, path):
        return delivery_sweep.slot_of(self._rel(path))

    def _recorded(self, path):
        """`(item, its record)` of the last delivery whose record names the slot of `path`; `(None, {})` for no one."""
        return self._old.get(self._rel(path)) or self._named.get(self._slot(path), [(None, {})])[-1]

    def _origin(self, path):
        """What the `ORIGEM.md` next to `path` says; `{}` when there is none, or it is not as `deliver` wrote it."""
        return self.read_origin(self._slot(path))

    def read_origin(self, slot):
        """`_origin` of a slot. For the ones of the plan it has to come before the new text is written there."""
        if slot not in self._origins:
            origin = self._root / slot[0] / f"ORIGEM{slot[1]}.md" if slot else None
            self._origins[slot] = self._facts(origin, slot) if origin else {}
        return self._origins[slot]

    @staticmethod
    def _facts(origin, slot):
        """What a text says, when it is about the clip of this slot: one that came from another says nothing of it."""
        media = delivery_render.media_named(origin)
        here = media is None or delivery_sweep.slot_of(f"{slot[0]}/{media}") == slot
        return delivery_render.origin_facts(origin) if here else {}

    def _owner(self, path):
        """(item, its record) of the clip that `deliver` left under this name; `(None, {})` when nothing proves it.

        At an earlier place, the record of what stayed there says it too, when the `ORIGEM.md` is gone or changed.
        """
        said, old = self._origin(path), self._old.get(self._rel(path), (None, {}))
        c, record = self._items.get(said.get("candidate"), (None, {})) if said.get("marked") else old
        return c, {**record, **old[1]} if old[0] is c else record

    def never_linked(self, path):
        """Was the clip under this name delivered as a hardlink or a copy? A link there now is not from `deliver`."""
        c, record = self._owner(path)
        if _method(record) not in ("hardlink", "copy"):
            return False
        # Without a `method`, a run on another disk may have put its link there before it was cut short: a link to the
        # very clip that goes there now.
        clip = str((c.get("output") or {}).get("path") or "").rpartition("/")[2]
        current = path.readlink().name == clip and delivery_sweep.targets_brolls(path, self._link_roots)
        return bool(record.get("method")) or not current

    def foreign(self, path, clip=None):
        """Did the person put `path` there? It is not what `deliver` left, also when its bytes are of the project.

        `clip` is the file of `brolls/` that it still is, for a media file. An `OSError` means that it could not be
        compared.
        """
        c, record = self._owner(path)
        if path.name.endswith(delivery_sweep.OLD_SUFFIX):
            return False  # on its way out: it was checked under its own name
        # lenient: link test of a file that the caller found there
        if path.is_symlink():
            return not self._made(path, c, record) if _method(record) == "symlink" else self.never_linked(path)
        if delivery_sweep.is_sheet(f"{path.parent.name}/{path.name}"):
            return self._another_sheet(path, c, record)
        if c is None:
            return False
        if clip and _KEPT_ASIDE.search(clip.stem) and path.samefile(clip):
            # Changed here, through the hardlink: the change is safe in that file, and the clip was collected again.
            return False
        left = {self._origin(path).get("sha256"), self._old.get(self._rel(path), (None, {}))[1].get("sha256")} - {None}
        return bool(left) and _digest(path) not in {None, *left}

    def _sheet_records(self, path):
        """[(item, its record)] of the contact sheet that a `deliver` left under this name."""
        old = self._old.get(self._rel(path))
        return [old] if old else self._named.get(self._slot(path), [])

    def _another_sheet(self, path, c, record):
        """Neither the contact sheet that was delivered here nor the preview as it is now.

        Up to 2.6.6 the sheet was a hardlink of the preview, and a change made in it is in both: then the preview proves
        nothing. When no `ORIGEM.md` says whose sheet it is (`c`), it may be any one on record.
        """
        records = [(c, record)] if c else self._sheet_records(path)
        if not any(said.get("sheet_sha256") for _c, said in records):
            return False
        known = records if c else (*self._items.values(), *self._old.values())
        if digest(path) in {said.get("sheet_sha256") for _c, said in known}:
            return False
        previews = [preview for item, _said in records if (preview := self._sheet_of(item))]
        return all(path.samefile(preview) or digest(path) != digest(preview) for preview in previews)

    def unproven_sheet(self, path):
        """Is this the contact sheet of a version up to 2.6.2, whose record has no sha256 of it?

        Nobody can say whether it has a note of the person: it goes on without a sha256 on record.
        """
        records = self._sheet_records(path)
        return bool(records) and not any(said.get("sheet_sha256") for _c, said in records)

    def _made(self, path, c, record):
        """Does the link lead to the file that `deliver` linked there? By the end of the path: the project may move."""
        sheet = delivery_sweep.is_sheet(self._rel(path))
        preview, clip = (
            (c.get(key) or {}).get(name) for key, name in (("preview", "contact_sheet_path"), ("output", "path"))
        )
        known = (f"brolls/{preview}",) if sheet else (self._origin(path).get("original"), f"brolls/{clip}")
        target = path.readlink().as_posix()
        if any(rel and target.endswith(f"/{rel}") for rel in known):
            return True
        # The clip, or the preview, of any revision of this very shot, in the folders of a project.
        stem = re.escape(id_stem(c["id"]))
        name = rf"brolls/previews/{stem}-r\d+-[^/]+" if sheet else rf"(?:brolls/clips|broll)/{stem}-r\d+\.\w+"
        if re.fullmatch(rf"(?:.*/)?{name}", target):
            return True
        # A file of the project under another name: the clip, or the sheet, of the record.
        # An earlier preview may be gone.
        left = {None, record.get("sheet_sha256")} if sheet else {record.get("sha256")} - {None}
        return delivery_sweep.targets_brolls(path, self._link_roots) and _digest(path) in left

    def link(self, path):
        """Is the link `path` one that `deliver` made? It leads to a file of the project, or of where it was before."""
        if self.foreign(path):
            return False
        c, record = self._owner(path)
        if c is None:
            c, record = self._recorded(path)
        # `fetch` takes the method out of the record.
        moved = c is not None and record.get("method") in ("symlink", None) and self._made(path, c, record)
        return moved or delivery_sweep.targets_brolls(path, self._link_roots)

    def last_copy(self, path, held):
        """Is `path`, with the sha256 `held`, still the clip that `deliver` left there?

        The record says it too, when the `ORIGEM.md` is gone or has notes of the person."""
        _item, record = self._recorded(path)
        # lenient: link test of a file that the caller just read
        return not path.is_symlink() and held in {self._origin(path).get("sha256"), record.get("sha256")}
