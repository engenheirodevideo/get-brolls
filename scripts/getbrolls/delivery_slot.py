"""`entrega/`: the files of one clip go in together or not at all, and the reasons that keep a clip out.

A slot is a beat folder and a number in it: the media, the contact sheet and the `ORIGEM.md` that belong to the same
clip. The files that are there give way to the ones of another clip, or of a new revision, only after they were
renamed aside (`Replacement`): a failure halfway puts the earlier set back, so the credits next to a file are always
of the same shot. The rules that say what may be replaced are in `delivery`, which reads them all before it writes.
"""

import contextlib
import logging
import os
from pathlib import Path

from . import delivery_files, delivery_render, delivery_sweep, effects, labels, logs
from ._paths import quote_arg, strict_exists, strict_is_dir
from .delivery_record import announce, delivered_slot, slot_files

log = logs.get("delivery")


def id_arg(c):
    """The id of the clip as it goes into a suggested command."""
    return quote_arg(str(c.get("id")))


def canonical_label(brolls, entry):
    """Where the original is, relative to the project, only when it is not `brolls/<logical path>`."""
    if entry.source == brolls / entry.c["output"]["path"]:
        return None
    try:
        return entry.source.relative_to(brolls.parent).as_posix()
    except ValueError:
        return None


class ClipMissingError(ValueError):
    """The manifest says that the clip was collected and checked, but the file is not on disk."""

    kind = "clip_missing"

    def __init__(self, label, c):
        # A short line for the README; the whole message goes into the error of `deliver`.
        self.note = (
            f"the clip `{label}` is missing; run `fetch --candidate {id_arg(c)}` to bring it back (or put the file "
            "back and run `verify`)"
        )
        super().__init__(
            f"The clip {label} is missing: the manifest says that it was collected and checked, but the file "
            f"is not there. Run `fetch --candidate {id_arg(c)}` to bring it back (or put the file back and run "
            "`verify`), then run `deliver` again."
        )


def _collect_again(c):
    """What to do with a clip that changed, for one who has the original file and for one who does not."""
    return (
        f"Run `verify` and then `fetch --candidate {id_arg(c)}`: the clip is collected again and the changed file is "
        "kept next to it, under another name. If you have the original file, put it back in its place and run "
        "`verify`. Then run `deliver` again."
    )


class ClipChangedError(ValueError):
    """The clip in the project is not the file that was collected: its bytes do not have the recorded sha256."""

    kind = "clip_changed"

    def __init__(self, label, c):
        self.changed = c["id"]
        self.note = (
            f"the clip `{label}` changed after it was collected (it may be your edit); run `verify` and then "
            f"`fetch --candidate {id_arg(c)}` to bring the collected clip back (the changed file is kept)"
        )
        super().__init__(
            f"The clip {label} changed after it was collected (it may be your edit), so it was not delivered as the "
            f"approved cut. {_collect_again(c)}"
        )


class ClipUnprovenError(ValueError):
    """Nothing says that the file in the place of the clip is the approved cut: it is a link, or has no sha256."""

    kind = "clip_unproven"

    def __init__(self, label, c, linked):
        if linked:
            what = "is a link, and only the file itself is delivered"
            repair = "put the file in the place of the link"
        else:
            what = "has no sha256 in its record, so nothing shows that this file is the approved cut"
            repair = f"run `verify` and then `fetch --candidate {id_arg(c)}` (this file is kept under another name)"
        self.note = f"the clip `{label}` {what}: {repair}"
        super().__init__(f"The clip {label} {what}. To deliver it, {repair}, then run `deliver` again.")


class GoodCopyError(ValueError):
    """The clip in the project is missing or changed, and the file in `entrega/` is its intact copy.

    The original is the damaged one: the text never suggests deleting what may be the only good copy.
    """

    rel: str | None = None  # the name in `entrega/` of the file that it is about

    def __init__(self, label, delivered, missing):
        self.kind = "clip_missing" if missing else "clip_changed"
        lost = "is missing" if missing else "changed after it was collected"
        repair = f"copy it over `{label}` and run `verify`"
        self.note = f"the clip `{label}` {lost}, and this file is the intact copy: keep it, {repair}"
        super().__init__(
            f"The clip {label} {lost}, and {delivered} is the intact copy, so it was not touched. "
            f"Keep it, {repair}; then run `deliver` again."
        )


class TwoEditsError(ValueError):
    """The clip in the project changed, and its file in `entrega/` has another change."""

    kind = "clip_changed"

    def __init__(self, label, delivered, c, rel):
        self.rel = rel
        self.note = (
            f"the clip `{label}` changed after it was collected, and this file is different from it too (it may be "
            f"your edit): keep it, run `verify` and then `fetch --candidate {id_arg(c)}`"
        )
        super().__init__(
            f"The clip {label} changed after it was collected, and {delivered} is different from it too (it may be "
            f"your edit), so it was not touched. Keep it. {_collect_again(c)}"
        )


class LastCopyError(ValueError):
    """The file is as `deliver` left it, but what it was made from is no longer in the project."""

    kind = "clip_missing"
    rel: str | None = None  # as in `GoodCopyError`

    def __init__(self, delivered):
        self.note = (
            "the clip that this file was made from is no longer in the project: keep it, it may be the only copy"
        )
        super().__init__(
            f"{delivered} is an earlier clip whose original is no longer in the project. This file may be the only "
            "copy, so it was not touched. Move it out of `entrega/` and run `deliver` again."
        )


class OnlyLinkError(ValueError):
    """What the project has in the place of a clip, or of a preview, is only a link to this file of `entrega/`.

    To move the file anywhere else would break that link, and the preview would then show the next file with this name.
    """

    kind = "only_link"
    rel: str | None = None  # as in `GoodCopyError`

    def __init__(self, delivered, link):
        # Any name of a file that somebody put with the clips: the manifest did not check it.
        self.note = (
            f"{delivery_render.code(link)} is only a link to this file, which may be the only copy: move it to the "
            "place of that link"
        )
        super().__init__(
            f"{delivery_render.one_line(link)} is only a link to {delivered}. This file may be the only copy, so "
            "it was not touched. Move it to the place of that link, and run `deliver` again."
        )


class LinkedFolderError(ValueError):
    """The beat folder is a link: what is behind it belongs to the person, also when that is inside `entrega/`."""

    kind = "folder_is_link"

    def __init__(self, folder):
        self.note = "the beat folder is a link, so nothing was written there: delete the link, or give it another name"
        super().__init__(
            f"{folder} is a link, so nothing was written there. Delete the link, or give it another name, and run "
            "`deliver` again."
        )


class FileInPlaceError(ValueError):
    """A file, and not a folder, has the name of the beat folder: `deliver` never takes it away."""

    kind = "folder_is_file"

    def __init__(self, folder):
        self.note = "a file has the name of the beat folder: move it, or give it another name"
        super().__init__(
            f"{folder} is a file, and `deliver` needs a folder with that name. Move the file, or give it another "
            "name, and run `deliver` again."
        )


def usable(folder):
    """May this user read and write in the folder? `deliver` does both in each folder that it puts something in."""
    return os.access(folder, os.R_OK | os.W_OK | os.X_OK)


class LockedFolderError(ValueError):
    """This user cannot read, or cannot write in, a folder that `deliver` has to put something in."""

    kind = "folder_locked"

    def __init__(self, folder):
        self.note = "this user cannot read and write in the folder: give the permission back, or give it another name"
        super().__init__(
            f"This user has no permission to read and write in {folder}, and `deliver` has to do both, so nothing was "
            "changed there. Give the permission back, or give the folder another name, and run `deliver` again."
        )


class HeldError(ValueError):
    """A file that has to give way, and that the system does not let `deliver` rename or delete."""

    kind = "file_held"

    def __init__(self, shown, why):
        self.note = f"it could not be changed ({why}): close it if it is open in an editor, or unlock it"
        super().__init__(
            f"Could not remove {shown} from entrega/ to put a new one there ({why}). If it is open in an editor, "
            "close it; if it is locked, unlock it. Then run `deliver` again."
        )


def held(path):
    """The `OSError` that stops this file from giving way (`delivery_sweep.let_go`), or `None`: it changes nothing."""
    try:
        delivery_sweep.let_go(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return exc
    return None


def refuse_if_held(path):
    """`HeldError` for a file that has to give way and cannot, before anything changes."""
    if exc := held(path):
        raise HeldError(labels.shown(path), labels.reason(exc)) from exc


def unwritable(target, exc):
    """The conflict for a text of `entrega/` that cannot be written again."""
    return ValueError(
        f"Could not write {labels.shown(target)} ({labels.reason(exc)}). If it is open in an editor, close it; if it "
        "is locked, unlock it. Then run `deliver` again."
    )


def use_planned_letters(dest):
    """Give the planned name to a file that is there in other letters, on a disk that ignores the case.

    A clip collected again as `.MP4` with the same bytes is still the `.mp4` that it was. The record says one name.
    """
    names = delivery_sweep.names_in(dest.parent)
    for name in [] if dest.name in names else names:
        if name.casefold() == dest.name.casefold():
            # The clip is delivered under either name.
            with contextlib.suppress(OSError):
                effects.rename(dest.with_name(name), dest)


def foresee(target, kind, aside):
    """In a dry run: add to `aside` the text of the person at `target`, with the other name that it would get.

    One that the system does not let go gets none: it is a conflict."""
    # lenient: a link in the place of the text counts as the person's, as in the real run
    if os.path.lexists(target) and not delivery_render.untouched(target, kind) and not held(target):
        aside.append((target, effects.aside(target).name))


def with_aside(root, kept, acc):
    """`kept` as the real run reports it: the texts of the person under their other name, before it writes the index."""
    index = root / delivery_sweep.INDEX
    found = set(kept)
    for target, name in acc["aside"]:
        old, new = (path.relative_to(root).as_posix() for path in (target, target.with_name(name)))
        if strict_is_dir(target):  # what is in it gets the other name too
            found = {new + rel.removeprefix(old) if rel.startswith(f"{old}/") else rel for rel in found}
        else:
            found.add(new)
    foresee(index, delivery_render.INDEX_TYPE, acc["aside"])
    if exc := held(index):
        acc["conflicts"].append(str(unwritable(index, exc)))
    return sorted(found, key=Path, reverse=True)


class NeighborError(ValueError):
    """A file of the slot that is not the planned media is in conflict: `rel` is its name for the README."""

    def __init__(self, why, rel):
        self.note, self.kind, self.rel = getattr(why, "note", None), getattr(why, "kind", None), rel
        super().__init__(str(why))


def denied(exc):
    """The conflict for an `OSError` of one file that no check foresaw: the file, without the path of this computer."""
    where = labels.shown(exc.filename) if exc.filename else "a file of this clip"
    if isinstance(exc, FileNotFoundError):
        return ValueError(f"{where} went away while `deliver` was running. Run `deliver` again.")
    return ValueError(
        f"Could not access {where} ({labels.reason(exc)}). Close it if it is open in an editor, check its permissions, "
        "and run `deliver` again."
    )


class OrphanError(ValueError):
    """A file of `deliver` outside the plan is not as it was left. The text never says to delete what may be an edit."""

    kind = "foreign_file"

    def __init__(self, shown, what, why):
        self.note = f"no longer in the plan, and it is not the {what} delivered ({why}), so it was not deleted"
        super().__init__(
            f"{shown} is no longer in the delivery plan and is not the {what} that `deliver` left there ({why}), so "
            "it was not deleted. Move this file out of `entrega/` and run `deliver` again."
        )


class OnlyCopyError(ValueError):
    """A file outside the plan whose clip is missing from the project: it may be all that is left of it."""

    kind = "clip_missing"

    def __init__(self, shown, clip):
        self.note = f"the clip `{clip}` is missing and this may be its only copy, so it was not deleted"
        super().__init__(
            f"{shown} is no longer in the delivery plan, and its clip is missing ({clip}). This file may be the only "
            f"copy, so it was not deleted. Copy it back to {clip} and run `verify`, or move it out of `entrega/`; then "
            "run `deliver` again."
        )


class UnreadableError(ValueError):
    """What the sweep could not read, and so did not take away."""

    def __init__(self, shown, why):
        self.note = f"it could not be read ({why})"
        super().__init__(
            f"Could not read {shown} ({why}), so what is no longer in the delivery plan there was not taken out. Check "
            "its permissions, or move it out of `entrega/`, and run `deliver` again."
        )


class UndeletableError(ValueError):
    """A clip or a contact sheet that is no longer in the plan, and that the system does not let `deliver` delete."""

    def __init__(self, shown, why):
        self.note = f"no longer in the plan, and it could not be deleted ({why})"
        super().__init__(
            f"Could not delete {shown}, which is no longer in the delivery plan ({why}). Close it if it is open in an "
            "editor, unlock it if it is locked, and check that you can write in its folder; or move it out of "
            "`entrega/`. Then run `deliver` again."
        )


def refuse_root(root):
    """Refuse `deliver` when `entrega/` is a symbolic link (the sweep would follow it), a file or a locked folder."""
    # lenient: refuses entrega/ as a link; a locked entrega/ fails in the sweep's strict_is_dir
    if root.is_symlink():
        logs.event(log, logging.WARNING, "deliver_refusal", reason="entrega_is_symlink")
        raise ValueError(
            f"{labels.shown(root)} is a symbolic link. Delete that link before you run `deliver`. The delivery "
            "folder must be a real folder inside the project, never a shortcut to another place."
        )
    if strict_exists(root) and not strict_is_dir(root):
        logs.event(log, logging.WARNING, "deliver_refusal", reason="entrega_is_file")
        raise FileInPlaceError(labels.shown(root))
    if strict_exists(root) and not usable(root):
        logs.event(log, logging.WARNING, "deliver_refusal", reason="entrega_is_locked")
        raise LockedFolderError(labels.shown(root))


def placing_order(entries):
    """Each clip after the one that has to leave its names: what was delivered is replaced only when it is safe.

    When a clip leaves a beat, or a new one comes in, the others move one number down or up.
    """
    leaving = {delivered_slot(entry.c): entry for entry in entries}
    order, seen = [], set()
    for entry in entries:
        chain, step = [], entry
        while step and step.slot not in seen:
            seen.add(step.slot)
            chain.append(step)
            step = leaving.get(step.slot)
        order += reversed(chain)
    return order


class WaitingError(ValueError):
    """The names of the clip in `entrega/` still belong to another clip, which is in conflict."""

    kind = "waiting"

    def __init__(self, name, c, other):
        self.note = f"not delivered yet: the files there are of `{other}`, which is in conflict"
        super().__init__(
            f"`{c['id']}` was not delivered: `{name}` still belongs to `{other}`, which is in conflict and keeps its "
            "earlier files. Solve that conflict, then run `deliver` again."
        )


def must_wait(entry, taken):
    """The names of this clip still belong to another one, which is in conflict and keeps its earlier files.

    `taken`: {slot: id of the clip in conflict}, from `hold`.
    """
    ident = entry.c["id"]
    return not entry.conflict and not entry.in_place and taken.get(entry.slot, ident) != ident


def hold(ctx, c, slot, taken):
    """The files that are in `slot` now stay there: no other clip takes these names while `c` is in conflict."""
    if slot and slot_files(ctx.root, slot):
        taken.setdefault(slot, c["id"])


def say_what_goes_in(ctx, entries):
    """Save in the manifest which files are about to go into `entrega/` (`delivery_record.placing`), before the first.

    What was delivered is recorded at the end. A run that is cut short leaves files that no record speaks of, and after
    one more change of the project the next run would take them for the person's. If `brolls/` takes no file (no
    permission, a full disk), the error comes now, with nothing placed.
    """
    placed = []
    for entry in entries:
        if ctx.dry_run or entry.conflict:
            continue
        files = []
        if entry.new_media:
            files.append((entry.media, entry.c["output"]["sha256"]))
        if entry.new_sheet:
            # One that may have a note goes by its name alone: the next run cannot take it for proved.
            files.append((entry.sheet_to, None if entry.unproven else entry.new_sheet))
        if files:
            announce(entry.c, files)
            placed.append(entry.c)
    if placed:
        ctx.ledger.save_many("deliver-start", placed)


class Replacement:
    """The files of one slot, put in place in a `with`: an error inside it gives the earlier set back, whole.

    `proof_of(path)`: what goes into the name of an old file on its way out (`delivery_sweep.unfinished`), or `None`.
    """

    def __init__(self, proof_of=None):
        self._aside, self._placed, self._kept = [], [], []
        self._proof_of = proof_of or (lambda _path: None)

    def __enter__(self):
        return self

    def make_room(self, dest, what, ours, twin=None):
        """Rename a file of ours out of the way; a failure is a conflict of the item.

        `ours(path)` is asked again after the rename: a file that the person saved in the meantime is theirs. `twin`
        is the clip on the same inode, which stays read-only when the old name goes away. On Windows, a file open in
        an editor cannot be renamed (nor can one in a beat folder without write access, on any system): the `OSError`
        would abort `deliver` before the other beats, the manifest and the README.
        """
        try:
            old = delivery_sweep.unfinished(dest, delivery_sweep.OLD_SUFFIX, self._proof_of(dest))
            effects.replace(dest, old, target=dest)
        except OSError as exc:
            raise ValueError(
                f"Could not remove {labels.shown(dest)} from entrega/ to put {what} there ({labels.reason(exc)}). "
                "If it is open in an editor, close it; if it is locked, unlock it. Then run `deliver` again."
            ) from exc
        self._aside.append((dest, old, twin))
        if not ours(old):
            raise delivery_files.edited(dest)

    def keep_aside(self, dest):
        """Give a file that is not ours another name in the same folder, for good if all goes well; returns the name."""
        kept = effects.move_aside(dest)
        self._kept.append((dest, kept))
        return kept

    def placed(self, dest, source):
        """`dest` is new, made from `source`: it goes away again if the rest of the slot fails."""
        self._placed.append((dest, source, delivery_sweep.identity(dest)))

    def __exit__(self, kind, _exc, _trace):
        if kind is None:
            for _dest, old, twin in self._aside:
                # One that cannot go now is a leftover, which the sweep removes in this run or in the next one.
                with contextlib.suppress(OSError):
                    _remove(old, twin)
            return
        for dest, source, made in reversed(self._placed):
            with contextlib.suppress(OSError):
                if delivery_sweep.identity(dest) == made:
                    _remove(dest, source)
        for dest, old, _twin in self._aside:
            # A file that somebody saved under this name in the meantime stays: the one of `deliver` is a leftover.
            with contextlib.suppress(OSError):
                effects.move_new(old, dest, operation="fs.replace")
        for dest, old in self._kept:
            with contextlib.suppress(OSError):
                effects.replace(old, dest)


def _remove(path, twin):
    """Delete a name in `entrega/` without unlocking the clip (`twin`) that may share the inode."""
    if twin is None:
        delivery_sweep.thaw_unlink(path)
    else:
        delivery_sweep.unlink_keeping_mode(path, twin)
