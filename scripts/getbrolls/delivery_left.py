"""`entrega/`: what `deliver` left under each name, to tell it from what the person put there.

The bytes alone do not say it: two clips swapped, one copied over another and a link in the place of a file all hold a
collected clip, and yet somebody chose to put it there. The `ORIGEM.md` of a slot says which clip `deliver` left in it,
and the record of that clip says how it was delivered and with which contact sheet. Next to a text from before the mark,
or changed since, the sha256 in it and the records that name the slot say it. With none of them, the bytes decide.

A run that was cut short leaves files that its records do not speak of yet. It said which ones before it placed them
(`delivery_record.placing`). One of a version up to 2.6.6 did not: there, the old `ORIGEM.md` that it had renamed aside
shows that the clip next to it may be new, and the time of the files of the preview, that a contact sheet is.

It only reads, once per slot and before the first change, so the answer is about the files as the run found them.
"""

import os
import re
from pathlib import PurePath

from . import _paths, delivery_render, delivery_sweep
from .delivery_record import old_files, placing
from .ledger import digest
from .models import id_stem
from .runtime import one_line

# The changed clip that `fetch` moved out of the way when it collected the clip again (`effects.move_aside`).
_KEPT_ASIDE = re.compile(r"-changed(-\d+)?$")
# What `_facts` says when the text itself is gone, and a run that was cut short is why.
_CUT_SHORT = {"cut_short": "yes"}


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


class Left:  # pylint: disable=too-many-instance-attributes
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
        # {file: [(item, sha256 or None)]} of what a run that was cut short was about to put there. Its name is in small
        # letters: a clip collected again as `.MP4` may find there the `.mp4` that it was.
        self._placing = {}
        for c in items:
            for rel, sha256 in placing(c):
                self._placing.setdefault(rel.casefold(), []).append((c, sha256))
        self._origins = {}

    @staticmethod
    def _rel(path):
        """`<beat folder>/<file>` of `path`, by the name that it had before `deliver` renamed it aside."""
        return delivery_sweep.split_unfinished(f"{path.parent.name}/{path.name}")[0]

    def _slot(self, path):
        return delivery_sweep.slot_of(self._rel(path))

    def _recorded(self, path):
        """[(item, its record)] of the deliveries whose record names `path`, or the slot where it is."""
        old = self._old.get(self._rel(path))
        return [old] if old else self._named.get(self._slot(path), [])

    def was_placing(self, rel):
        """Was a run that was cut short about to put a file at `rel`?"""
        return rel.casefold() in self._placing

    def _announced(self, path):
        """[(item, sha256 or None)] of what a run that was cut short was about to put at `path`."""
        return self._placing.get(self._rel(path).casefold(), ())

    def _just_placed(self, path):
        """Is `path` what a run that was cut short put there? Where a link leads is for `link` to say.

        One that leads nowhere has no bytes that could say it: so it is when the project moved since then.
        """
        said = self._announced(path)
        # lenient: link test of a file that the caller found there
        if said and path.is_symlink() and not _paths.strict_exists(path):
            return self._was_linking(path)
        return bool(said) and _digest(path) in {sha256 for _c, sha256 in said if sha256}

    def _was_linking(self, path):
        """Does the link lead to the clip that a run that was cut short was about to put there?"""
        return any(self._made(path, c, {}) for c, _sha256 in self._announced(path))

    def _in_project(self, path):
        return delivery_sweep.targets_brolls(path, self._link_roots)

    def speaks_of(self, path):
        """Is `path` the file that the `ORIGEM.md` of its slot is about, and not another one with a name like it?"""
        return self._origin(path).get("file") == path.name

    def _origin(self, path):
        """What the `ORIGEM.md` next to `path` says (`delivery_render.origin_facts`); `{}` when there is none."""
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
        # lenient: a text that cannot be seen says nothing, and the records answer
        if not os.path.lexists(origin):
            unfinished = [delivery_sweep.split_unfinished(file.name) for file in origin.parent.glob(f"{origin.name}.*")]
            return _CUT_SHORT if any(whole == origin.name and suffix for whole, suffix, _token in unfinished) else {}
        media = delivery_render.media_named(origin)
        here = media is None or delivery_sweep.slot_of(f"{slot[0]}/{media}") == slot
        return {**delivery_render.origin_facts(origin), "file": media} if here else {}

    def _owners(self, path):
        """[(item, its record)] of the clip that `deliver` left under this name: more than one when nothing says which.

        The `ORIGEM.md` says it, and it is right also after a run that was cut short. When it is gone, the records do.
        """
        said, old = self._origin(path), self._old.get(self._rel(path), (None, {}))
        if "candidate" not in said:
            return self._recorded(path)
        c, record = self._items.get(said["candidate"], (None, {}))
        return [] if c is None else [(c, {**record, **old[1]} if old[0] is c else record)]

    def never_linked(self, path):
        """Was the clip under this name delivered as a hardlink or a copy? A link there now is not from `deliver`."""
        owners = [] if self._just_placed(path) else self._owners(path)
        return bool(owners) and all(self._never_linked(path, c, record) for c, record in owners)

    def _never_linked(self, path, c, record):
        if _method(record) not in ("hardlink", "copy"):
            return False
        # Without a `method`, a run on another disk may have put its link there before it was cut short: a link to the
        # very clip that goes there now.
        clip = str((c.get("output") or {}).get("path") or "").rpartition("/")[2]
        current = path.readlink().name == clip and self._in_project(path)
        return bool(record.get("method")) or not current

    def foreign(self, path, clip=None):
        """Did the person put `path` there? It is not what `deliver` left, also when its bytes are of the project.

        `clip` is the file of `brolls/` that it still is, for a media file. An `OSError` means that it could not be
        compared.
        """
        if path.name.endswith(delivery_sweep.OLD_SUFFIX) or self._just_placed(path):
            return False  # on its way out (it was checked under its own name), or in by a run that was cut short
        # lenient: link test of a file that the caller found there
        owners, link = self._owners(path), path.is_symlink()
        if delivery_sweep.is_sheet(f"{path.parent.name}/{path.name}") and not link:
            return self._another_sheet(path, owners)
        if self._origin(path) is _CUT_SHORT:
            return False
        if link:
            return bool(owners) and all(self._foreign_link(path, c, record) for c, record in owners)
        if clip and _KEPT_ASIDE.search(clip.stem) and path.samefile(clip):
            # Changed here, through the hardlink: the change is safe in that file, and the clip was collected again.
            return False
        said = [self._origin(path), *(record for _c, record in self._recorded(path))]
        left = {facts.get("sha256") for facts in said} - {None}
        return bool(left) and _digest(path) not in {None, *left}

    def _foreign_link(self, path, c, record):
        """A link where `deliver` made none, or one that leads to another place, or to a file changed since then."""
        if _method(record) != "symlink":
            return self._never_linked(path, c, record)
        left, preview = record.get("sheet_sha256"), self._sheet_of(c)
        if not delivery_sweep.is_sheet(self._rel(path)):
            known = {record.get("sha256"), self._origin(path).get("sha256")} - {None}
            # `fetch` may have collected the clip again, with other bytes, in the file where the link leads.
            changed = bool(known) and _digest(path) not in {None, *known, (c.get("output") or {}).get("sha256")}
            return changed or not self._made(path, c, record)
        if not left or not _paths.strict_exists(path):
            return not self._made(path, c, record)  # a link that leads nowhere has nothing to lose
        # What the person writes through the link is in the preview. The one of today may only be a new one.
        noted = digest(path) != left and not (preview and path.samefile(preview))
        return noted or not self._made(path, c, record)

    def _another_sheet(self, path, owners):
        """Neither the contact sheet that was delivered here nor the preview as it is now.

        Up to 2.6.6 the sheet was a hardlink of the preview, and a change made in it is in both: then the preview proves
        nothing. When neither an `ORIGEM.md` nor a record of this very file says whose sheet it is, it may be any one on
        record.
        """
        if not any(record.get("sheet_sha256") for _c, record in owners):
            return False
        sure = "candidate" in self._origin(path) or self._rel(path) in self._old
        known = owners if sure else (*self._items.values(), *self._old.values())
        if digest(path) in {record.get("sheet_sha256") for _c, record in known}:
            return False
        previews = [(c, preview) for c, _record in owners if (preview := self._sheet_of(c))]
        return all(self._noted(path, c, preview) for c, preview in previews)

    def _noted(self, path, c, preview):
        """Is the sheet not the `preview` of `c` as it was made?

        With both names on one file, the time says it: `preview` writes the GIF, and the picture of the context, after
        the sheet. One that is newer than them was changed. With none of them, nothing proves that it was not: a run
        of that version that was cut short leaves the same as a note does, and the note is what could be lost.
        """
        if not path.samefile(preview):
            return digest(path) != digest(preview)
        names = [(c.get("preview") or {}).get(key) for key in ("gif_path", "context_path")]
        later = [preview.with_name(PurePath(name).name) for name in names if isinstance(name, str) and name]
        times = [file.stat().st_mtime_ns for file in later if _paths.strict_is_file(file)]
        return not times or path.stat().st_mtime_ns > max(times)

    def unproven_sheet(self, path, preview):
        """May this contact sheet, equal to the `preview`, have a note of the person that nothing on record shows?

        So it is when a version up to 2.6.6 linked it to the preview, where the note is too, and the record has another
        sha256 or none; and when the record is of a version up to 2.6.2, which has no sha256 of the sheet. The copy
        goes on without a sha256 on record. Not for a sheet that stays because the record does show the note.
        """
        # A link that leads nowhere has no note that anybody could lose.
        if not _paths.strict_exists(path) or digest(path) != digest(preview):
            return False
        if self._just_placed(path) or self.foreign(path):
            return False
        records = self._recorded(path)
        left = {record.get("sheet_sha256") for _c, record in records} - {None}
        if not path.samefile(preview):
            return bool(records) and not left
        return digest(path) not in left and all(self._noted(path, c, preview) for c, _record in self._owners(path))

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
        # A file of the project under another name: the clip, or the sheet, of the record. An old preview may be gone.
        left = {None, record.get("sheet_sha256" if sheet else "sha256")}
        return self._in_project(path) and _digest(path) in left

    def link(self, path):
        """Is the link `path` one that `deliver` made? It leads to a file of the project, or of where it was before."""
        if self.foreign(path):
            return False
        moved = any(self._made(path, c, record) for c, record in self._owners(path))
        return moved or self._was_linking(path) or self._in_project(path)

    def last_copy(self, path, held):
        """Is `path`, with the sha256 `held`, still the clip that `deliver` left there?

        The record says it too, when the `ORIGEM.md` is gone or has notes of the person."""
        recorded = {record.get("sha256") for _c, record in self._recorded(path)}
        recorded |= {sha256 for _c, sha256 in self._announced(path)}
        # lenient: link test of a file that the caller just read
        return not path.is_symlink() and held in {self._origin(path).get("sha256"), *recorded}
