"""`entrega/`: the same collection, organized by beat, under names that a person can read.

`brolls/` stays canonical: nothing here deletes, renames or moves what is there. This
layer is derived and can be rebuilt: each file of `clips/` appears in `entrega/` by
hardlink (or symlink, or copy, in that order), with a copy of the contact sheet next to it and
an `ORIGEM.md` saying where it came from. What goes in is the file that `fetch` collected, with
the recorded sha256, of a shot that an approval covers now.

Running it again breaks nothing, and what the person edited by hand is never overwritten. The
three files of a clip are checked first, only reading, and then change together or not at all: with
an edited media or contact sheet, the earlier set stays, the command finishes the other clips and
then fails, naming every file in conflict. The contact sheet is ours while it still has the bytes
that `deliver` delivered (the sha256 is in `c["delivery"]["sheet_sha256"]`). A file that the person
swapped, or replaced by a link, stays too (`delivery_left`). `ORIGEM.md` and `README.md` are written
again on every run; one that the person changed gets another name first.

Hardlink is the default because video is heavy and two copies of each cut double the project,
but a hardlink is the *same* file with two names: editing in `entrega/` would edit the
original in `brolls/clips/`. That is why the delivered media is created read-only (the
protection holds for the shared inode, and no command rewrites this file in
place: `fetch` writes a new `-r<N>` and `verify` only reads) and both `README.md` and
`ORIGEM.md` say so in one sentence. Whoever wants to edit inside `entrega/` sets
`GB_DELIVERY_COPY=1` and gets independent copies.

`c["delivery"]["path"]` is relative to the **project root** (it starts with `entrega/`),
unlike `c["output"]["path"]`, which is relative to `brolls/`.
"""

import functools
import logging
import os
from pathlib import Path

from . import delivery_files, delivery_plan, delivery_render, delivery_slot, delivery_sweep, effects, labels, logs
from . import delivery_record as records
from . import delivery_sources as sources
from ._paths import strict_exists, strict_is_dir, strict_is_file
from .delivery_left import Left
from .delivery_slot import (
    ClipChangedError,
    ClipMissingError,
    ClipUnprovenError,
    FileInPlaceError,
    GoodCopyError,
    LastCopyError,
    LinkedFolderError,
    LockedFolderError,
    TwoEditsError,
    UndeletableError,
    UnreadableError,
    WaitingError,
    hold,
    must_wait,
)
from .delivery_sweep import DELIVERY_DIR, INDEX, Pristine, confined, delivered_name
from .delivery_sweep import sweep as _sweep
from .layout import is_linked_file
from .models import approval_in_force
from .runtime import one_line, record_delivery_conflicts, record_warning
from .sdk.files import is_link

# Names that used to live here and still work (the same function, the same object): whoever calls
# `delivery.link_or_copy` and the like does not change, and a test that replaces the name here replaces what
# `deliver` uses.
MAX_NAME = delivery_files.MAX_NAME
slug = delivery_files.slug
beat_dir_name = delivery_files.beat_dir_name
copies_forced = delivery_files.copies_forced
link_or_copy = delivery_files.link_or_copy
copy_sheet = delivery_files.copy_sheet
COPY_NOTE = delivery_render.COPY_NOTE
EDIT_WARNING = delivery_render.EDIT_WARNING
MIXED_NOTE = delivery_render.MIXED_NOTE
EDIT_LABELS = delivery_render.EDIT_LABELS
plugin_label = delivery_render.plugin_label
inert = delivery_render.inert
evidence_line = delivery_render.evidence_line
source_label = delivery_render.source_label
render_origin = delivery_render.render_origin
render_index = delivery_render.render_index
NO_BEAT = delivery_plan.NO_BEAT
RETIRED_REASON = delivery_plan.RETIRED_REASON
deliverable = delivery_plan.deliverable
_brief_beats = delivery_plan.brief_beats
_plan = delivery_plan.plan
_unlink_keeping_mode = delivery_sweep.unlink_keeping_mode

log = logs.get("delivery")


class _DeliverCtx:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    # A plain state container, not an object with behavior.
    """Ledger, delivery folder and dry-run mode, shared by the whole `build_delivery`."""

    def __init__(self, ledger, root, dry_run):
        self.ledger = ledger
        self.root = root
        self.dry_run = dry_run
        items = ledger.data["items"]
        # Folders that a link of `entrega/` made by us may lead to.
        self.link_roots = sources.clip_link_roots(ledger)
        # The files of `entrega/` that the project has nowhere else, and the clips of `brolls/` (all revisions) that one
        # may still be.
        self.alone = sources.only_copies(ledger, items)
        self.pristine = Pristine(sources.mirrored_sources(ledger, items))
        # {file: item} of the media that the records say that was delivered, also read before they change.
        self.delivered = {rel: c for rel, c in ((delivered_name(c), c) for c in items) if rel}
        self.is_current = functools.partial(sources.is_current, ledger)
        # {id: {file: its sha256 and method}} of the media and the sheets that `deliver` left, now or at an earlier
        # place, and {id: [(file, sha256)]} of what a run that was cut short was about to put there.
        self.left_before = {c["id"]: records.files_left(root, c, self.is_current) for c in items}
        self.placing_before = {c["id"]: records.placing(c) for c in items}
        # The ids of the clips that `deliver` has to put there: the ones of the plan, and the ones in two folders.
        self.planned = set()
        # The contact sheets that a sheet of `entrega/` may still be: the ones that `deliver` left, of any item (read
        # before the records change), and the previews as they are now.
        self.sheets_left = {
            said["sha256"]
            for left in self.left_before.values()
            for rel, said in left.items()
            if delivery_sweep.is_sheet(rel)
        } | {sha256 for c in items for rel, sha256 in records.placing(c) if delivery_sweep.is_sheet(rel)}
        self.sheets_left -= {None}
        self.previews = Pristine([path for path in (sources.sheet_file(ledger, c) for c in items) if path])
        # Which of the files that are there now are not as `deliver` left them, whatever their bytes.
        self.left = Left(root, self.link_roots, items, functools.partial(sources.sheet_file, ledger))


class _Entry:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    # The state of one item of the plan: one attribute for each thing that a later step reads.
    """One clip of the plan, the names that it gets in `entrega/` and what the check and the placing say of it."""

    def __init__(self, ctx, group, index, c):
        self.group, self.c = group, c
        # Without its file, there is no contact sheet to deliver.
        self.sheet = sources.sheet_file(ctx.ledger, c)
        suffix = delivery_plan.media_suffix(c)
        names = delivery_plan.names(group["dir"], index, suffix, self.sheet.suffix if self.sheet else ".jpg")
        self.media, self.sheet_to, self.origin = (
            f"{group['dir']}/{names[key]}" for key in ("media", "sheet", "origin")
        )
        self.slot = delivery_sweep.slot_of(self.origin)
        # The sheet that was delivered with this clip stays when its preview is gone from the project.
        left = records.delivered_sheet(ctx.root, c, ctx.is_current)
        self.left_sheet = left if left and delivery_sweep.slot_of(left) == self.slot else None
        self.source = None
        # Is the media already this clip? Then a problem of the sheet alone does not undo the delivery.
        self.in_place = False
        self.method = None
        self.sheet_sha = None
        # Does the clip still have to go in, and sha256 of the contact sheet when it has to? A link gives way to a copy.
        self.new_media, self.new_sheet = False, None
        # Does nothing on record say whether the preview that goes in has a note of the person (`Left.unproven_sheet`)?
        self.unproven = False
        # Files of the clip that had these names before, with no new one in their place.
        self.cleared = []
        # (message, file in conflict, reason for the README or None), or None, and the file that the error is about.
        self.conflict = self.about = None
        # Does the clip leave the plan with this conflict? The next run finds its files there with no clip of the plan.
        self.leaves = False
        # The delivered file that stops this clip: it may be of another one, or of this one when it leaves the plan.
        self.meets = None

    def files(self):
        """What the plan puts in `entrega/` for this clip."""
        return {self.media, self.origin} | {self.sheet_to if self.sheet else self.left_sheet} - {None}


def _good_copy(ctx, path, shown):
    """`GoodCopyError` when `path` is the intact copy of a clip that is missing or changed in the project, or `None`.

    Of any item: a clip that left the plan may have its last good copy under a name that another clip takes. One that
    no record names now (rejected, or an earlier cut) and that is not in the project either is a `LastCopyError`; one
    that the project only has a link to is an `OnlyLinkError`.
    """
    from .ledger import digest

    if linked := sources.only_link(ctx.ledger, ctx.alone, path):
        return linked
    try:
        held = digest(path)
    except OSError:
        return None
    for c in ctx.ledger.data["items"]:
        output = c.get("output") or {}
        if not output.get("path") or output.get("sha256") != held:
            continue
        try:
            with logs.handled():
                source = _clip_source(ctx, c)
            missing = not strict_exists(source)
            if missing or digest(source) != held:
                return GoodCopyError(sources.clip_label(ctx.ledger, c, source), shown, missing)
        except (OSError, ValueError):
            continue
    if ctx.left.last_copy(path, held) and not ctx.pristine(path):
        return LastCopyError(shown)
    return None


def _check_clip(ctx, entry):
    """The clip is in the project and has the recorded bytes: only the cut that the person approved is delivered."""
    from .ledger import digest

    c = entry.c
    # The same name in `broll/` and in the old `brolls/clips/`, with no tie-break by
    # sha256, becomes a named conflict, like the file edited by hand.
    entry.source = source = _clip_source(ctx, c)
    label = sources.clip_label(ctx.ledger, c, source)
    if not strict_is_file(source):
        # A silent skip left the item "delivered" with `method: None` and nothing in
        # `entrega/`: it becomes a conflict, and the delivery record stays as it was.
        raise ClipMissingError(label, c)
    recorded = c["output"].get("sha256")
    if is_linked_file(source) or not recorded:
        raise ClipUnprovenError(label, c, is_linked_file(source))
    try:
        if digest(source) == recorded:
            return
    except OSError as exc:
        raise ValueError(
            f"Could not read the collected clip {label} ({labels.reason(exc)}). Check the "
            "permissions and that the file is available, and run `deliver` again."
        ) from exc
    raise _why_changed(ctx, entry, label)


def _why_changed(ctx, entry, label):
    """The error of a clip that changed: it names the file of `entrega/` that is its intact copy, or one more edit."""
    # At its new place, or where it was before the beat or its number changed.
    places = {rel: ctx.root / rel for rel in (entry.media, delivered_name(entry.c)) if rel}
    good = {rel: _good_copy(ctx, there, labels.shown(there)) for rel, there in places.items()}
    for rel, why in good.items():
        if why and (rel == entry.media or isinstance(why, GoodCopyError)):
            why.rel = rel
            return why
    changed = ClipChangedError(label, entry.c)
    for rel in (rel for rel, why in good.items() if not why):
        try:
            delivery_files.refuse_if_edited(entry.source, places[rel])
        except delivery_files.EditedError:
            if not _old_media(ctx, places[rel]):
                return TwoEditsError(label, labels.shown(places[rel]), entry.c, rel)
            changed.changed = None  # an earlier cut, as `deliver` left it: it stays, and the clip stays in the plan
        except (OSError, ValueError):
            if rel == entry.media:
                raise
    return changed


def _old_media(ctx, path):
    """`path` is still another clip of the project (its link, or its untouched copy): the new one may take its name.

    The name in `entrega/` does not change between revisions of the same item, and a clip that leaves a beat gives
    its name to the next one. The clip itself stays in `brolls/`. A link counts by where it leads: one to another
    place is the person's, even if the file there has the same bytes. So is a clip that `deliver` did not put there.
    """
    # lenient: link test of a file that the check above already compared
    if path.is_symlink():
        return ctx.left.link(path)
    clip, _same_inode = ctx.pristine.match(path) or (None, False)
    return clip is not None and not ctx.left.foreign(path, clip)


def _known_sheet(ctx, path):
    """`path` still has the bytes of a contact sheet of this project: replacing or deleting it loses nothing.

    Of any item: when the first clip of a beat leaves, the second one takes its names. With no record that
    matches (a delivery of an earlier version, a preview written again since), nothing proves it. Nor is there any
    other copy when the preview is only a link to this file.
    """
    from .ledger import digest

    # lenient: link test; the digest below raises for a file that cannot be read
    if path.is_symlink():
        return ctx.left.link(path)
    if sources.real(path) in ctx.alone:
        return False
    return (ctx.previews(path) or digest(path) in ctx.sheets_left) and not ctx.left.foreign(path)


def _as_judged(ctx, rel, said):
    """What to record of a file that stays at an earlier place, where the record `said` something of it.

    When this run took it for one of `deliver`, its sha256: the next run has to say the same of it, also when the
    record speaks of another clip and the `ORIGEM.md` says nothing. Never a contact sheet that only the preview of
    today vouches for: a note may be in both.
    """
    from .ledger import digest

    path, ours = ctx.root / rel, _known_sheet if delivery_sweep.is_sheet(rel) else _old_media
    try:
        if not ours(ctx, path):
            return said
        sha256 = digest(path)
    except OSError:
        return said
    if delivery_sweep.is_sheet(rel) and sha256 not in ctx.sheets_left:
        return said
    # lenient: link test of a file that was just compared; a link here is of `deliver`, whatever the record said
    return {**said, "sha256": sha256, **({"method": "symlink"} if path.is_symlink() else {})}


def _old_sheet(ctx, path):
    """`_known_sheet` of a sheet that is about to be replaced; one that cannot be read is a conflict of the item."""
    try:
        return _known_sheet(ctx, path)
    except OSError as exc:
        raise ValueError(
            f"Could not compare {labels.shown(path)} with the contact sheet delivered before "
            f"({labels.reason(exc)}). Check the permissions and that the file is available, and run "
            "`deliver` again."
        ) from exc


def _there(ctx, src, dest, ours):
    """Is `src` already at `dest` (`True`), or may it go there (`False`)? A file that is not ours is a conflict.

    The name is free, or holds a file that `ours(ctx, dest)` says that `deliver` left there. Only inside the real
    `entrega/`: behind a beat folder turned into a link, a file is never replaced.
    """
    try:
        there = delivery_files.refuse_if_edited(src, dest)
    except delivery_files.EditedError:
        if _inside_delivery(ctx, dest) and ours(ctx, dest):
            return False
        raise
    # lenient: link test of a file that was just compared
    if not there or not dest.is_symlink():
        return there
    if ctx.left.never_linked(dest):
        # A link to the very clip that goes there is the person's too, unless `deliver` makes links here.
        raise delivery_files.LinkInPlaceError(dest)
    return not copies_forced()  # `GB_DELIVERY_COPY` puts a copy in the place of a link


def _check_media(ctx, entry):
    """`_there` of the media, with the right name for a file that may be the last good copy of another clip."""
    dest = ctx.root / entry.media
    try:
        return _there(ctx, entry.source, dest, _old_media)
    except delivery_files.EditedError as exc:
        before = ctx.delivered.get(entry.media)
        if _stops_its_clip(ctx, entry.media):
            return False
        entry.meets = entry.media
        lost = _vanished_clip(ctx, before)
        why = _good_copy(ctx, dest, labels.shown(dest)) or (lost and _orphan(ctx, entry.media, before))
        raise why or _changed_here(ctx, entry.media) or exc from None


def _stops_its_clip(ctx, rel):
    """Is the clip of the project only a link to this file of `entrega/`, and in the plan too?

    That one is in conflict and keeps the file, and a clip that takes its names waits for it (`must_wait`). To move the
    file, as when no clip of the plan needs it, would only break the link.
    """
    before, links = ctx.delivered.get(rel), sources.links_to(ctx.alone, ctx.root / rel)
    if not links or before is None or before["id"] not in ctx.planned:
        return False
    try:
        with logs.handled():
            return _clip_source(ctx, before) in links
    except ValueError:
        return True  # it is in two folders, which is a conflict of its own


def _check_neighbors(ctx, entry):
    """Refuse a slot that holds another file changed by the person: a cut with another extension, a contact sheet.

    The clip would go in next to a file of another shot, and the sweep would not take that one away.
    """
    for rel in sorted(records.slot_files(ctx.root, entry.slot) - entry.files() - {entry.origin}):
        path = ctx.root / rel
        ours = (_old_sheet if delivery_sweep.is_sheet(rel) else _old_media)(ctx, path)
        if not ours and not _stops_its_clip(ctx, rel):
            entry.meets = rel
            raise delivery_slot.NeighborError(_orphan(ctx, rel, ctx.delivered.get(rel)), rel)


def _check_held(ctx, entry):
    """Refuse a file that has to give way and that the system does not let go, before anything changes.

    The `ORIGEM.md` is written again in every run.
    """
    names = {entry.origin} | (set() if entry.in_place else records.slot_files(ctx.root, entry.slot))
    names -= {entry.sheet_to if entry.sheet else entry.left_sheet}
    names |= ({entry.media} if entry.new_media else set()) | ({entry.sheet_to} if entry.new_sheet else set())
    for rel in sorted(names):
        try:
            delivery_slot.refuse_if_held(ctx.root / rel)
        except delivery_slot.HeldError as exc:
            raise delivery_slot.NeighborError(exc, rel) from exc


def _check(ctx, entry):
    """Everything that stops this clip from getting its names, reading only: nothing changes before all of it passes."""
    folder = ctx.root / entry.slot[0]
    if is_link(folder) or not _inside_delivery(ctx, ctx.root / entry.media):
        raise LinkedFolderError(labels.shown(folder))
    if strict_exists(folder):
        if not strict_is_dir(folder):
            raise FileInPlaceError(labels.shown(folder))
        if not delivery_slot.usable(folder):
            raise LockedFolderError(labels.shown(folder))
    ctx.left.read_origin(entry.slot)
    _check_clip(ctx, entry)
    entry.in_place = _check_media(ctx, entry)
    if not entry.in_place:
        _check_neighbors(ctx, entry)
    # A hardlink gives way where a copy goes: a clip with `GB_DELIVERY_COPY`, and a sheet of a version up to 2.6.6.
    entry.new_media = not entry.in_place or (copies_forced() and entry.source.samefile(ctx.root / entry.media))
    if entry.sheet:
        try:
            there, sheet_sha = _sheet_there(ctx, entry), sources.read_sheet(entry.sheet)
            whole = there and not entry.sheet.samefile(ctx.root / entry.sheet_to)
            entry.new_sheet = None if whole else sheet_sha
            places = {entry.sheet_to, *records.sheets_there(ctx.root, entry.c)}
            entry.unproven = any(ctx.left.unproven_sheet(ctx.root / rel, entry.sheet) for rel in places)
        except ValueError as exc:
            raise delivery_slot.NeighborError(exc, entry.sheet_to) from exc
    _check_held(ctx, entry)


def _sheet_there(ctx, entry):
    """`_there` of the contact sheet, which is a file of its own: a link to the preview gives way to a copy of it."""
    dest = ctx.root / entry.sheet_to
    try:
        there = _there(ctx, entry.sheet, dest, _old_sheet)
    except delivery_files.EditedError as exc:
        raise sources.only_link(ctx.ledger, ctx.alone, dest, sheet=True) or exc from None
    # lenient: link test of a file that was just compared
    if there and dest.is_symlink():
        return False
    # Up to 2.6.6 it was a hardlink of the preview: what the person changed in one is in both.
    if there and entry.sheet.samefile(dest) and ctx.left.foreign(dest):
        raise delivery_files.edited(dest)
    return there


def _inside_delivery(ctx, dest):
    """`dest` really lives inside `entrega/`: the same confinement as the sweep before it deletes."""
    return confined(dest, ctx.root.resolve())


def _in_conflict(ctx, entry, exc, changed):
    """Record in `entry` why it was not delivered; the reason for the README only when it is not an edited file."""
    from .layout import ClipConflictError

    conflict = str(exc)
    if isinstance(exc, ClipConflictError):
        kind = "clip_conflict"
    else:
        kind = getattr(exc, "kind", None) or ("foreign_file" if "it looks like your edit" in conflict else "io_error")
    logs.event(log, logging.WARNING, "deliver_conflict", beat=entry.group["beat"] or "no_beat", kind=kind)
    entry.about = getattr(exc, "rel", None)
    entry.conflict = (conflict, entry.about or entry.media, getattr(exc, "note", None))
    mine = isinstance(exc, ClipChangedError) and exc.changed == entry.c["id"]
    entry.leaves = mine and bool(entry.c["output"].get("verified"))
    if entry.leaves:
        entry.meets = delivered_name(entry.c)
    if entry.leaves and not ctx.dry_run:
        # What `verify` records for it: `status` then names `fetch`, which brings the clip back. Not when a good copy
        # is in `entrega/`: the message says to put that one back. Nor when the clip that changed is another one, whose
        # place this one was going to take.
        entry.c["output"]["verified"] = False
        if entry.c.get("state") == "verified":
            entry.c["state"] = "approved"
        records.note_change(changed, entry.c)


def _place(ctx, entry):
    """Put the clip, its contact sheet and its `ORIGEM.md` in place, together: an error gives the earlier set back."""
    with delivery_slot.Replacement(functools.partial(_proof_in_name, ctx)) as files:
        cleared, created = ([], None) if entry.in_place else _clear_neighbors(ctx, entry, files)
        entry.method = _place_media(ctx, entry, files)
        logs.event(
            log,
            logging.INFO,
            "deliver_item",
            beat=entry.group["beat"] or "no_beat",
            mode=entry.method,
            # `link_or_copy` doesn't report a per-attempt failure reason
            # (its signature is shared with tests that stub it out with a
            # 3-arg fake), so only the one fallback cause this call site
            # can know for certain, a forced copy, is named here.
            reason="env_copy" if copies_forced() else None,
        )
        if entry.sheet and not entry.conflict:
            entry.sheet_sha = _place_sheet(ctx, entry, files)
        _write_origin(ctx, entry, files, created)
    entry.cleared = cleared


def _clear_neighbors(ctx, entry, files):
    """Take away what the clip that had these names leaves there: its `ORIGEM.md`, a sheet, another extension.

    Before the clip goes in, so that it never stands next to the origin or the sheet of another shot: a file that
    cannot go stops it. Returns the names with no new file in their place, and the date of the `ORIGEM.md`.
    """
    names = records.slot_files(ctx.root, entry.slot)
    # The planned file in other letters (`.mp4` for `.MP4`) is replaced, and not one name less.
    same = delivery_sweep.in_other_letters(ctx.root, names, entry.files())
    stale = sorted(names - entry.files())
    cleared = [rel for rel in stale if rel not in same]
    for rel in stale:
        if delivery_sweep.is_sheet(rel):
            files.make_room(ctx.root / rel, "another clip", functools.partial(_old_sheet, ctx))
        else:
            _make_media_room(ctx, ctx.root / rel, "another clip", files)
    origin = ctx.root / entry.origin
    ours = functools.partial(delivery_render.untouched, kind=delivery_render.ORIGIN_TYPE)
    # lenient: one that is not ours stays until its new text is ready, and a locked folder fails there
    if not os.path.lexists(origin) or not ours(origin):
        return cleared, None
    created = delivery_render.created_in(origin)
    files.make_room(origin, "the one of another clip", ours)
    return cleared, created


def _proof_in_name(ctx, path):
    """The start of the sha256 of a contact sheet that the records prove, for its name on the way out; or `None`.

    When the system does not let it go in this run, no record speaks of it in the next ones.
    """
    from .ledger import digest

    # lenient: link test; where a link leads says whose it is, under any name
    if not delivery_sweep.is_sheet(f"{path.parent.name}/{path.name}") or path.is_symlink():
        return None
    sha256 = digest(path)
    return sha256[:8] if sha256 in ctx.sheets_left and _known_sheet(ctx, path) else None


def _make_media_room(ctx, dest, what, files):
    """`make_room` of a media file; the clip that shares its inode stays read-only."""
    clip, same_inode = ctx.pristine.match(dest) or (None, False)
    files.make_room(dest, what, functools.partial(_old_media, ctx), clip if same_inode else None)


def _place_media(ctx, entry, files):
    """`link_or_copy` of the media; the link or the untouched copy of another clip gives way.

    One `deliver.place` line per media file placed in `entrega/`, besides the lines of each link or copy."""
    dest = ctx.root / entry.media
    with effects.op("deliver.place", dest):
        there = _check_media(ctx, entry)
        # lenient: a link in the way counts as a file; the check above raised for a folder that cannot be read
        if not there and os.path.lexists(dest):
            _make_media_room(ctx, dest, "the new revision", files)
        # Only hardlink/symlink are frozen: a copy is independent.
        method = link_or_copy(entry.source, dest, read_only=True)
        if there:
            delivery_slot.use_planned_letters(dest)
        else:
            files.placed(dest, entry.source)
    return method


def _place_sheet(ctx, entry, files):
    """A copy of the contact sheet; the sheet that `deliver` left there gives way. Returns its sha256.

    People write notes on it, and `preview` makes the one of the project again: with a link, a note would change that
    one too, and the next `preview` would lose it. What was in `entrega/` is only the old preview while it still has
    the bytes that a `deliver` left there. `None` for one that nothing on record proves.
    """
    dest = ctx.root / entry.sheet_to
    there = _sheet_there(ctx, entry)
    # lenient: a link in the way counts as a file; the check above raised for a folder that cannot be read
    if not there and os.path.lexists(dest):
        files.make_room(dest, "the new contact sheet", functools.partial(_old_sheet, ctx))
    copy_sheet(entry.sheet, dest)
    if not there:
        files.placed(dest, None)
    return None if entry.unproven else sources.read_sheet(entry.sheet)


def _clip_source(ctx, c):
    """Collected file of this item, in the clips folder of the project layout."""
    from . import layout

    return layout.output_file(ctx.ledger.root.parent, c["output"]["path"], sha256=c["output"].get("sha256"))


def _write_text(target, kind, files, text, created=None):
    """Write a text of `entrega/` again, keeping its creation date; one that the person changed gets another name."""
    from .ledger import atomic_write

    try:
        # lenient: a link in the place of the text counts as the person's; writing raises for a locked folder
        if os.path.lexists(target):
            if delivery_render.untouched(target, kind):
                created = delivery_render.created_in(target)
            else:
                kept = files.keep_aside(target)
                record_warning("DELIVERY_KEPT_ASIDE", delivery_render.aside_text(target, kept.name))
        atomic_write(target, text(created), unique=True)
    except PermissionError as exc:
        raise delivery_slot.unwritable(target, exc) from exc


def _write_origin(ctx, entry, files, created):
    """Write the ORIGEM.md of this item: it always describes the media next to it."""
    _write_text(
        ctx.root / entry.origin,
        delivery_render.ORIGIN_TYPE,
        files,
        lambda created: render_origin(
            entry.c,
            entry.media.rpartition("/")[2],
            created,
            entry.method or "hardlink",
            canonical=delivery_slot.canonical_label(ctx.ledger.root, entry),
        ),
        created,
    )


def _unresolved_conflicts(ctx, skipped, held):
    """(skipped items, conflicts) where a clip that `verify` refused for being in two folders is a conflict.

    `verify` drops `verified` when the two copies differ; without this, the next `deliver`
    would skip the item and the sweep would silently delete the link already delivered.
    """
    from .layout import ClipConflictError

    by_id = {c["id"]: c for c in ctx.ledger.data["items"]}
    kept, conflicts = [], []
    for entry in skipped:
        c = by_id.get(entry["id"])
        if c is None or not approval_in_force(c):
            kept.append(entry)
            continue
        try:
            with logs.handled():  # the conflict goes to `conflicts`; `deliver` decides at the end
                _clip_source(ctx, c)
        except ClipConflictError as exc:
            conflicts.append((c, labels.reason(exc)))
            hold(ctx, c, records.delivered_slot(c), held)
            logs.event(log, logging.WARNING, "deliver_conflict", beat=c.get("shot") or "no_beat", kind="clip_conflict")
            continue
        except ValueError:
            pass
        kept.append(entry)
    return kept, conflicts


# The next step of the index when something is in conflict: the ladder of `status` could say that all is done.
CONFLICT_NEXT = "Resolve the conflicts listed above, then run `deliver` again."


def _deliver_write_index(ctx, for_human, acc):
    """Write the index (README) of the delivery, with the next step already reflecting the new state."""
    index = ctx.root / INDEX
    # The "next step" is read now, with `c["delivery"]` already filled in: otherwise the
    # index would tell the person to run exactly the command that just ran.
    text = for_human() if callable(for_human) else for_human
    listed = acc["listed"]
    try:
        with logs.handled(), delivery_slot.Replacement() as files:
            _write_text(
                index,
                delivery_render.INDEX_TYPE,
                files,
                lambda created: render_index(
                    acc["rows"],
                    CONFLICT_NEXT if acc["conflicts"] else text,
                    created,
                    acc["conflicted"],
                    # When everything became a copy, the warning that these are the same files would be a lie.
                    copies=bool(listed) and all(i["method"] == "copy" for i in listed),
                ),
            )
    except ValueError as exc:
        # A locked index is one more conflict: what was delivered is recorded before the command fails.
        acc["conflicts"].append(str(exc))


def _attempt(ctx, entry, step, acc, held):
    """Run one step of a clip; its `ValueError` is a conflict of the item, and `deliver` goes on with the others.

    So is a file or a folder that the system does not let this user touch, or that somebody takes away meanwhile. A
    full disk stops everything.
    """
    try:
        # The refusal that reaches the log carries no `error_code` (`logs.handled`).
        with logs.handled():
            if step is not _check and must_wait(entry, held):
                raise WaitingError(entry.media, entry.c, held[entry.slot])
            step(ctx, entry)
    except (ValueError, PermissionError, FileNotFoundError) as exc:
        entry.method = None
        if not entry.conflict:
            _in_conflict(ctx, entry, delivery_slot.denied(exc) if isinstance(exc, OSError) else exc, acc["changed"])
            # A clip that is in its new place, with only the contact sheet in the way, needs nothing of the earlier one.
            moved = entry.in_place and entry.conflict[1] == entry.sheet_to
            for slot in (entry.slot, None if moved else records.delivered_slot(entry.c)):
                hold(ctx, entry.c, slot, held)


def _deliver_process_groups(ctx, groups, skipped, acc):
    """Check every clip, only reading; then place the ones that have nothing in the way, and fill in the accumulators.

    Returns the skipped items that are not a conflict. `held` is {slot: id of the clip in conflict whose earlier files
    are there}. A clip that waits for a slot keeps its own earlier files too, so another one may have to wait for it.
    """
    held = {}
    skipped, unresolved = _unresolved_conflicts(ctx, skipped, held)
    entries = [_Entry(ctx, group, index, c) for group in groups for index, c in enumerate(group["items"], start=1)]
    ctx.planned.update(c["id"] for c in (*(entry.c for entry in entries), *(c for c, _reason in unresolved)))
    acc["expected"].update(group["dir"] for group in groups)
    for entry in entries:
        _attempt(ctx, entry, _check, acc, held)
    while waiting := [entry for entry in entries if must_wait(entry, held)]:
        for entry in waiting:
            _attempt(ctx, entry, _place, acc, held)  # it only says why: nothing is placed while it has to wait
    delivery_slot.say_what_goes_in(ctx, entries)
    for entry in delivery_slot.placing_order(entries):
        # A clip that is already in its place stays delivered when the problem is only its contact sheet.
        if entry.conflict and not (entry.in_place and _inside_delivery(ctx, ctx.root / entry.media)):
            continue
        if entry.left_sheet or (entry.conflict and entry.sheet_to not in dict(ctx.placing_before[entry.c["id"]])):
            # Until a new sheet is there, the record keeps what proves which one was delivered with this clip. The
            # proof of one that a killed run was placing is in `placing`, and the record is of the earlier one.
            entry.sheet_sha = (entry.c.get("delivery") or {}).get("sheet_sha256")
        if ctx.dry_run:
            entry.method = "planned"
            delivery_slot.foresee(ctx.root / entry.origin, delivery_render.ORIGIN_TYPE, acc["aside"])
        else:
            _attempt(ctx, entry, _place, acc, held)
    for entry in entries:
        _report(ctx, entry, acc)
    for c, reason in unresolved:
        records.add_conflict(acc, f"{c['id']}: {reason}", one_line(c["id"]), reason)
        acc["planned"].add(c["id"])
        acc["stopped"].add(c["id"])
        acc["expected"].update(records.delivered_files(ctx.root, c))
    return skipped


def _noted_sheets(ctx, entry):
    """The contact sheets with notes next to the file that stops this clip, when their clip has no place there.

    Every run names the same files, whether it finds them by the clip that leaves the plan, by the one that takes the
    names, or in the sweep.
    """
    slot, ident = delivery_sweep.slot_of(entry.meets or ""), entry.c["id"]
    of_it = [left for c, left in ctx.left_before.items() if entry.meets in left and (c == ident) == entry.leaves]
    there = records.slot_files(ctx.root, slot) if of_it else set()
    sheets = {rel for left in of_it for rel in left if delivery_sweep.is_sheet(rel)}
    known = functools.partial(_known_sheet, ctx)
    return sorted(rel for rel in sheets & there if not delivery_sweep.is_known_sheet(ctx.root / rel, known))


def _changed_there(ctx, entry):
    """The changed files of clips out of the plan that are where this clip goes, when something else stops it.

    The sweep takes nothing from there, and in the run that found the change its clip was in the plan, and was named.
    """
    if delivery_sweep.slot_of(entry.meets or "") == entry.slot:
        return []
    of_the_plan = {rel for c, left in ctx.left_before.items() if c in ctx.planned for rel in left}
    of_the_plan |= {entry.media} if entry.method else set()  # it is in its place, and only the sheet is not
    theirs = {rel for left in ctx.left_before.values() for rel in left} - of_the_plan - {entry.about}
    there = theirs & records.slot_files(ctx.root, entry.slot)
    sheets, known = {rel for rel in there if delivery_sweep.is_sheet(rel)}, functools.partial(_known_sheet, ctx)
    noted = [rel for rel in sheets if not delivery_sweep.is_known_sheet(ctx.root / rel, known)]
    return [*sorted(rel for rel in there - sheets if not _old_media(ctx, ctx.root / rel)), *sorted(noted)]


def _report(ctx, entry, acc):
    """Fill in the accumulators with what happened to one clip."""
    group, c = entry.group, entry.c
    acc["expected"].update(entry.files())
    acc["cleared"].update(entry.cleared)
    acc["planned"].add(c["id"])
    if entry.conflict:
        for rel in _changed_there(ctx, entry):
            records.add_conflict(acc, *_edited_orphan(ctx, rel, ctx.delivered.get(rel)))
        records.add_conflict(acc, *entry.conflict)
        acc["stopped"].add(c["id"])
        acc["expected"].update(records.slot_files(ctx.root, entry.slot))
        for rel in _noted_sheets(ctx, entry):
            records.add_conflict(acc, *_edited_orphan(ctx, rel, c))
    if not entry.method:
        # We did not deliver this one: keeping the old record (or none) is what
        # keeps the item out of "delivered" in `status` and out of the table.
        # Its earlier set stays whole, there and where this clip was delivered before.
        acc["expected"].update(records.delivered_files(ctx.root, c))
        return
    # With a conflict here, it is about the contact sheet: the clip was already in its place.
    acc["placed"].update(dict.fromkeys({entry.media, entry.origin} if entry.conflict else entry.files(), c["id"]))
    if not ctx.dry_run and records.record_delivery(entry):
        records.note_change(acc["changed"], c)
    acc["listed"].append(
        {
            "id": c["id"],
            "beat": group["beat"],
            "path": f"{DELIVERY_DIR}/{entry.media}",
            "method": entry.method,
        }
    )
    acc["rows"].append(
        {
            "beat": group["beat"] or "no beat",
            "narration": group["narration"],
            "target": group.get("target_label", group["target"]),
            "file": entry.media,
            "state": c.get("state"),
            "rights": (c.get("rights") or {}).get("status"),
            # How this file got here: it is what decides whether editing it
            # would edit the original.
            "method": entry.method,
        }
    )


def _vanished_clip(ctx, c):
    """Where the clip of `c` was, relative to the project, when it is missing from `brolls/`; otherwise `None`."""
    if c is None or not (c.get("output") or {}).get("path"):
        return None
    try:
        with logs.handled():
            source = _clip_source(ctx, c)
    except ValueError:
        return None
    return None if strict_exists(source) else sources.clip_label(ctx.ledger, c, source)


def _changed_here(ctx, rel):
    """`ClipChangedError` when `rel` has the same bytes as an approved clip that was changed, or `None`.

    It may be another name of that file. The run that finds the change takes the clip out of the plan until `fetch`:
    the next ones say the same.
    """
    from .ledger import digest

    c = ctx.delivered.get(rel)
    try:
        with logs.handled():
            source = _clip_source(ctx, c) if c and approval_in_force(c) else None
        if source and digest(ctx.root / rel) == ctx.pristine.digest_of(source) != c["output"].get("sha256"):
            return ClipChangedError(sources.clip_label(ctx.ledger, c, source), c)
    except (OSError, ValueError):
        pass
    return None


def _edited_orphan(ctx, rel, c):
    """(error message, file, reason for the README) of a file of ours, outside the plan, not as `deliver` left it."""
    why = _orphan(ctx, rel, c)
    logs.event(log, logging.WARNING, "deliver_conflict", beat="orphan", kind=why.kind)
    return str(why), rel, why.note


def _orphan(ctx, rel, c):
    """Why the file that `_edited_orphan` reports stays, as the error that says it. `c`: the item that it was of.

    `deliver` fails. Without a clip that matches, deleting could lose the person's edit, or the only copy of a clip
    that is missing from `brolls/`.
    """
    path = ctx.root / rel
    shown = labels.shown(path)
    if delivery_sweep.is_sheet(rel):
        edited = delivery_slot.OrphanError(shown, "contact sheet", "it may have your notes")
        return sources.only_link(ctx.ledger, ctx.alone, path, sheet=True) or edited
    vanished = _vanished_clip(ctx, c)
    if vanished:
        return delivery_slot.OnlyCopyError(shown, vanished)
    known = _good_copy(ctx, path, shown) or _changed_here(ctx, rel)
    return known or delivery_slot.OrphanError(shown, "clip", "it may be your edit")


def _deliver_sweep(ctx, items, acc):
    """Sweep `entrega/`; each edited copy outside the plan becomes a conflict. Returns (removed, kept).

    `removed` counts what was taken away to put another clip there too, in the order of the sweep.
    """
    edited, refused, removed, kept = [], [], [], []
    try:
        removed, kept = _sweep(
            ctx.root,
            acc["expected"],
            ctx.dry_run,
            records.owned(ctx, items),
            ctx.link_roots,
            sources=sources.mirrored_sources(ctx.ledger, items),
            previews=ctx.previews,
            edited=edited,
            known_sheet=functools.partial(_known_sheet, ctx),
            left=ctx.left,
            refused=refused,
        )
    except OSError as exc:
        # It reads everything before it deletes anything. The record of what was delivered is still saved.
        path = Path(exc.filename or ctx.root)
        why = UnreadableError(labels.shown(path), labels.reason(exc))
        records.add_conflict(acc, str(why), path.name, why.note)
    # Each clip before its contact sheet, as when a clip of the plan is in conflict.
    for rel in sorted(edited, key=lambda rel: (delivery_sweep.slot_of(rel) or (rel, ""), delivery_sweep.is_sheet(rel))):
        if strict_is_dir(ctx.root / rel):
            why = UnreadableError(labels.shown(ctx.root / rel), "it cannot be opened")
            records.add_conflict(acc, str(why), rel, why.note)
            continue
        records.add_conflict(acc, *_edited_orphan(ctx, rel, ctx.delivered.get(rel)))
    for rel, reason in refused:
        folder = rel.partition("/")[0]
        # In a planned folder that is locked, the clips of the plan already say it (`LockedFolderError`).
        if folder not in acc["expected"] or delivery_slot.usable(ctx.root / folder):
            why = UndeletableError(labels.shown(ctx.root / rel), reason)
            records.add_conflict(acc, str(why), rel, why.note)
    if acc["cleared"]:
        removed = sorted({*removed, *acc["cleared"]}, key=Path, reverse=True)
    return removed, kept


def build_delivery(project, dry_run=False, ledger=None, for_human=None, rules=None):
    """Rebuild `entrega/` from what is already collected in `brolls/`.

    It does not touch `brolls/`, decides nothing and invents no right to use a clip: it only
    reorganizes what `fetch` already produced. With `dry_run`, it returns the same report without
    writing a byte, neither in the folder nor in the manifest, and the method of each item comes out
    as `"planned"`, because only writing tells which one the system accepts.

    `for_human` can be a string or a function without arguments: the function is called **after**
    the materialization, so that the "next step" of the index is about the new state and not about
    the step that just ran.

    A file that the person edited does not interrupt the work halfway: the conflict is
    noted, the other items are materialized, the sweep runs, the index and the manifest
    are written, and only then does the command fail, naming every file in conflict.

    `rules` is the RULES.md already loaded (`deliver` and `verify` pass theirs); without it,
    it is read from the project. With it, BRIEF.md is validated the way `brief` validates it: an
    invalid BRIEF.md is refused before `entrega/` is touched.

    `entrega/` has to be a real folder: if the path already exists as a symbolic link,
    following it could sweep and delete files of another place (the target of the link), so the
    command refuses before it touches any file, even in `dry_run`.
    """
    from .ledger import Ledger

    ledger = ledger or Ledger(project, recover=False)
    items = ledger.data["items"]
    root = Path(project).expanduser().resolve() / DELIVERY_DIR
    delivery_slot.refuse_root(root)
    retired = []
    groups, skipped = _plan(project, items, retired, rules)
    ctx = _DeliverCtx(ledger, root, dry_run)
    acc = {
        "expected": set(),
        # {file: id of the item} of what is in its place now, and the ids of the items of the plan and of the ones in
        # conflict.
        "placed": {},
        "planned": set(),
        "stopped": set(),
        "cleared": set(),
        "listed": [],
        "rows": [],
        "changed": [],
        "conflicts": [],
        "conflicted": [],
        # [(text of the person, the name that it would get)], in a dry run (`delivery_slot.foresee`).
        "aside": [],
    }
    skipped = _deliver_process_groups(ctx, groups, skipped, acc)
    acc["expected"].add(INDEX)
    # The sweep comes before the index: the edited copy that it preserves goes into "Conflicts".
    removed, kept = _deliver_sweep(ctx, items, acc)
    if dry_run:
        kept = delivery_slot.with_aside(root, kept, acc)
    else:
        records.note_change(acc["changed"], *records.settle(ctx, acc, functools.partial(_as_judged, ctx)))
        effects.mkdir(root, parents=True, exist_ok=True)
        # The index comes last: it says how many clips the folder holds now.
        _deliver_write_index(ctx, for_human, acc)
    if acc["changed"]:
        ledger.save_many("deliver", acc["changed"])
    if acc["conflicts"] and not dry_run:
        # Only this failure carries the conflict hint; an earlier refusal (brief, link) carries the usual one.
        record_delivery_conflicts()
        raise ValueError(" ".join(acc["conflicts"]))
    return {
        "delivery": str(root),
        "readme": str(root / INDEX),
        "dry_run": bool(dry_run),
        "items": acc["listed"],
        "rows": acc["rows"],
        "removed": removed,
        "kept": kept,
        "skipped": skipped,
        # It only appears with a retired beat in the brief: without one, the report is the usual one.
        **({"retired": retired} if retired else {}),
        # Only in a dry run: outside it, a conflict makes the command fail, naming each one.
        **({"conflicts": acc["conflicts"]} if acc["conflicts"] else {}),
        # What `deliver_report` turns into the warnings of a dry run.
        **({"aside": acc["aside"]} if acc["aside"] else {}),
    }
