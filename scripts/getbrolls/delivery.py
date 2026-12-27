"""`entrega/`: the same collection, organized by beat, under names that a person can read.

`brolls/` stays canonical: nothing here deletes, renames or moves what is there. This
layer is derived and can be rebuilt: each file of `clips/` appears in `entrega/` by
hardlink (or symlink, or copy, in that order), with the contact sheet next to it and an
`ORIGEM.md` saying where it came from. Running it again breaks nothing, and media that the
person edited by hand is never overwritten: the command finishes the work and then fails,
naming every file in conflict. `ORIGEM.md` is derived and rebuilt on every run;
so is the contact sheet, while it still has the bytes that `deliver` delivered (the sha256
is in `c["delivery"]["sheet_sha256"]`): an edited sheet is a conflict, like the media.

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

from . import delivery_files, delivery_render, delivery_sweep, effects, labels, logs
from ._paths import quote_arg, strict_exists, strict_is_dir, strict_is_file
from .delivery_sweep import DELIVERY_DIR, INDEX, Pristine, confined, delivered_name
from .delivery_sweep import sweep as _sweep
from .delivery_sweep import unlink_keeping_mode as _unlink_keeping_mode
from .models import approval_in_force
from .runtime import one_line, record_delivery_conflicts

# Names that used to live here and still work (the same function, the same object): whoever calls
# `delivery.link_or_copy` and the like does not change, and a test that replaces the name here replaces what
# `deliver` uses.
MAX_NAME = delivery_files.MAX_NAME
slug = delivery_files.slug
beat_dir_name = delivery_files.beat_dir_name
copies_forced = delivery_files.copies_forced
link_or_copy = delivery_files.link_or_copy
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

log = logs.get("delivery")

# Where the collected clips that no beat claimed go.
NO_BEAT = "00-sem-beat"
ORIGIN = "ORIGEM.md"
SHEET = "contact-sheet"


def _brief_beats(project, rules=None):
    """Beats of the BRIEF.md validated with RULES.md (`rules`, read from the project when missing).

    Without BRIEF.md, an empty list: the delivery follows the order of the manifest. With an
    invalid BRIEF.md, it refuses: the order and the names of the folders would come from the manifest,
    and the sweep would delete the delivery that the brief had organized.
    """
    from .brief import brief_path, load_brief, validate_brief

    if not os.environ.get("GB_BRIEF_FILE") and not strict_exists(brief_path(project)):
        return []
    if rules is None:
        from .rules import load_rules

        rules = load_rules(project)
    try:
        data, _ = validate_brief(load_brief(project), rules, project=project)
    except ValueError as exc:
        raise ValueError(
            "entrega/ was not rebuilt (nothing in it was changed): BRIEF.md gives the folders their order and "
            f"names, and it is not valid. {labels.reason(exc)}"
        ) from exc
    return [b["resolved"] for b in data["beats"]]


def _id_arg(c):
    """The id of the clip as it goes into a suggested command."""
    return quote_arg(str(c.get("id")))


RETIRED_REASON = "beat retired by the script"


def _drop_retired(project, collected, retired=None, log_event="deliver_skipped"):
    """`collected` without the clips of retired beats; each one goes to `retired`, if it is a list.

    `log_event` names the log event of each clip left out (the export uses its own).
    """
    from .brief import retired_beat_ids

    gone = retired_beat_ids(project)
    if not gone:
        return collected
    kept = []
    for c in collected:
        if c.get("shot") not in gone:
            kept.append(c)
            continue
        if retired is not None:
            retired.append({"id": c["id"], "shot": c["shot"], "reason": RETIRED_REASON})
        logs.event(log, logging.INFO, log_event, candidate=c["id"], reason="retired_beat")
    return kept


def _undecided(c):
    """(reason to leave `c` out, the same for the log) while no approval covers it as it is now, or two `None`."""
    if approval_in_force(c):
        return None, None
    if (c.get("approval") or {}).get("status") == "rejected":
        return "the candidate was rejected: it is left out of the delivery.", "rejected"
    return (
        "no approval covers this shot as it is now, so it is left out of the delivery. Show it again in the "
        "Storyboard (`review`), record the person's decision, and run `deliver` again; the collected file stays."
    ), "not_approved"


def deliverable(project, items, retired=None, log_event="deliver_skipped"):
    """(deliverable clips in manifest order, skipped ones with the reason): the predicate of `deliver`.

    A clip whose `shot` is a retired beat (`"retired": true`, written by the script
    sync) is left out and, when `retired` is a list, goes into it with the reason. The file
    in `brolls/` stays as it is.

    Left out: a clip without `output.path`, a clip that no approval in force covers (rejected, or its range,
    narration or source changed after the decision: the file stays collected), a clip with the key `output.verified`
    present with a falsy value (`False`, `0`, `None`: a sha256 check that
    failed or never ran). `reject` already clears `output`; the check here is an extra defense. An item without the key
    `verified` (old manifest) is still delivered as usual, by the same rule that
    `STAGE_TESTS["verified"]` uses in `summaries.py`. `log_event` names the log
    event of each skip (`deliver_skipped` in `deliver`, `export_skipped` in the export).
    """
    collected, skipped = [], []
    for c in items:
        output = c.get("output") or {}
        if not output.get("path"):
            continue
        reason, why = _undecided(c)
        if reason:
            skipped.append({"id": c["id"], "reason": reason})
            logs.event(log, logging.INFO, log_event, candidate=c["id"], reason=why)
            continue
        if "verified" in output and not output["verified"]:
            skipped.append(
                {
                    "id": c["id"],
                    "reason": (
                        "the clip in the project is missing or is no longer the file that was collected: run "
                        f"`fetch --candidate {_id_arg(c)}` to bring it back (a changed file is kept under another "
                        "name), or put the original file back in its place and run `verify`."
                    ),
                }
            )
            logs.event(log, logging.INFO, log_event, candidate=c["id"], reason="unverified")
            continue
        collected.append(c)
    return _drop_retired(project, collected, retired, log_event), skipped


def _plan_group_order(project, collected, rules=None):
    """Order of the beats (from the brief, plus the extra shots that are not in it) and their metadata."""
    beats = _brief_beats(project, rules)
    order = [b["id"] for b in beats]
    meta = {b["id"]: b for b in beats}
    for c in collected:
        shot = c.get("shot")
        if shot and shot not in order:
            order.append(shot)
    return order, meta


def _plan_beat_group(position, beat_id, beat, collected):
    """Group of one beat: members, target (inert when it is a title from a source) and folder; None if empty."""
    members = [c for c in collected if c.get("shot") == beat_id]
    if not members:
        return None
    target = beat.get("target") or members[0].get("title") or beat_id
    # A target that came from the title in the source is made inert in the README table
    # (the folder still comes from the original text, through `slug`).
    from_title = not beat.get("target") and members[0].get("title")
    return {
        "beat": beat_id,
        "narration": beat.get("narration"),
        "target": target,
        "target_label": inert(target, plugin_label(members[0])) if from_title else target,
        # The target is human text (from the brief, or the candidate's title when the beat
        # has no target): "AC/DC live" has a slash and is not a path. The folder comes from the
        # slug; the real text stays in `target` and in ORIGEM.md.
        "dir": beat_dir_name(position, beat_id, slug(target)),
        "items": members,
    }


def _plan(project, items, retired=None, rules=None):
    """One group per beat, in brief order; without a brief, in manifest order.

    `deliverable` decides who goes in (the same predicate as the export).
    """
    collected, skipped = deliverable(project, items, retired)
    order, meta = _plan_group_order(project, collected, rules)
    groups = []
    for position, beat_id in enumerate(order, start=1):
        group = _plan_beat_group(position, beat_id, meta.get(beat_id) or {}, collected)
        if group is not None:
            groups.append(group)
    orphans = [c for c in collected if not c.get("shot")]
    if orphans:
        groups.append(
            {
                "beat": None,
                "narration": None,
                "target": "clips without a beat in the brief",
                "dir": NO_BEAT,
                "items": orphans,
            }
        )
    return groups, skipped


def _names(group_dir, index, source_suffix, sheet_suffix):
    tail = "" if index == 1 else f"-{index}"
    return {
        "media": f"{group_dir}{tail}{source_suffix}",
        "sheet": f"{SHEET}{tail}{sheet_suffix}",
        "origin": ORIGIN if index == 1 else f"ORIGEM{tail}.md",
    }


def _deliver_refuse_symlink(root):
    """Refuse `deliver` if `entrega/` already exists as a symbolic link (the sweep would follow the target)."""
    # lenient: refuses entrega/ as a link; a locked entrega/ fails in the sweep's strict_is_dir
    if not root.is_symlink():
        return
    logs.event(log, logging.WARNING, "deliver_refusal", reason="entrega_is_symlink")
    raise ValueError(
        f"{labels.shown(root)} is a symbolic link. Delete that link before you run `deliver`. The delivery "
        "folder must be a real folder inside the project, never a shortcut to another place."
    )


class _DeliverCtx:  # pylint: disable=too-few-public-methods
    # A plain state container, not an object with behavior.
    """Ledger, delivery folder and dry-run mode, shared by the whole `build_delivery`."""

    def __init__(self, ledger, root, dry_run, pristine=None):
        self.ledger = ledger
        self.root = root
        self.dry_run = dry_run
        # The clips of `brolls/` (all revisions) that a file of `entrega/` may still be.
        self.pristine = pristine or Pristine(())
        # The contact sheets that a sheet of `entrega/` may still be: the ones that `deliver` left, of any item (read
        # before the records change), and the previews as they are now.
        items = ledger.data["items"]
        self.sheets_left = {(c.get("delivery") or {}).get("sheet_sha256") for c in items} - {None}
        previews = [(c.get("preview") or {}).get("contact_sheet_path") for c in items]
        self.previews = Pristine([ledger.root / rel for rel in previews if rel])


class _ClipMissingError(ValueError):
    """The manifest says that the clip was collected and checked, but the file is not on disk."""

    def __init__(self, label, c):
        # A short line for the README; the whole message goes into the error of `deliver`.
        self.note = (
            f"the clip `{label}` is missing; run `fetch --candidate {_id_arg(c)}` to bring it back (or put the file "
            "back and run `verify`)"
        )
        super().__init__(
            f"The clip {label} is missing: the manifest says that it was collected and checked, but the file "
            f"is not there. Run `fetch --candidate {_id_arg(c)}` to bring it back (or put the file back and run "
            "`verify`), then run `deliver` again."
        )


class _GoodCopyError(ValueError):
    """The clip in the project is missing or changed, and the file in `entrega/` may be what is left of it.

    The original is the damaged one: the text never suggests deleting what may be the only good copy.
    """

    def __init__(self, label, delivered, intact, missing=False):
        self.kind = "clip_missing" if missing else "clip_changed"
        lost = "is missing" if missing else "changed after it was collected"
        what = "is the intact copy" if intact else "is different from it too (it may be your edit)"
        repair = f"copy it over `{label}`" if intact else f"put the collected file back in `{label}`"
        self.note = f"the clip `{label}` {lost}, and this file {what}: keep it, {repair} and run `verify`"
        super().__init__(
            f"The clip {label} {lost}, and {delivered} {what}, so it was not touched. "
            f"Keep it, {repair} and run `verify`; then run `deliver` again."
        )


def _good_copy(ctx, path, shown):
    """`_GoodCopyError` when `path` is the intact copy of a clip that is missing or changed in the project, or `None`.

    Of any item: a clip that left the plan may have its last good copy under a name that another clip takes.
    """
    from .ledger import digest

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
                return _GoodCopyError(_clip_label(ctx, c, source), shown, True, missing)
        except (OSError, ValueError):
            continue
    return None


def _why_different(ctx, c, source, dest, edited):
    """The error for a `dest` that is not the clip: `edited`, unless it is a clip that is not what was collected."""
    from .ledger import digest

    good = _good_copy(ctx, dest, labels.shown(dest))
    if good:
        return good
    recorded = c["output"].get("sha256")
    try:
        if not recorded or digest(source) == recorded:
            return edited
    except OSError:
        return edited
    return _GoodCopyError(_clip_label(ctx, c, source), labels.shown(dest), False)


def _clip_label(ctx, c, source):
    """Where the clip should be, relative to the project, for the message."""
    try:
        return source.resolve().relative_to(ctx.ledger.root.parent.resolve()).as_posix()
    except (OSError, ValueError):
        return f"brolls/{c['output']['path']}"


def _deliver_materialize_item(ctx, group, c, names, sheet):
    """Link/copy the media and the contact sheet of this item (in a dry run, only check the destination).

    Returns (method or None, conflict or None, reason for the README or None, sha256 of the
    contact sheet delivered or None): the reason only exists when the conflict is not a
    file edited by the person. A method with a conflict: the media is in its place, and the
    conflict is only about the contact sheet.
    """
    media_rel = f"{group['dir']}/{names['media']}"
    sheet_rel_out = f"{group['dir']}/{names['sheet']}" if sheet else None
    method = sheet_sha = None
    try:
        # The `ValueError` from here becomes a conflict of the item, and `deliver` goes on: the refusal
        # that reaches the log carries no `error_code` (`logs.handled`).
        with logs.handled():
            # The same name in `broll/` and in the old `brolls/clips/`, with no tie-break by
            # sha256, becomes a named conflict, like the file edited by hand.
            source = _clip_source(ctx, c)
            if not strict_is_file(source):
                # A silent skip left the item "delivered" with `method: None` and nothing in
                # `entrega/`: it becomes a conflict, and the delivery record stays as it was.
                raise _ClipMissingError(_clip_label(ctx, c, source), c)
            if ctx.dry_run:
                # The dry run only reads, but it sees the same conflict that the real run would raise,
                # in the media and in the contact sheet (`_place_sheet` also only checks).
                try:
                    delivery_files.refuse_if_edited(source, ctx.root / media_rel)
                except delivery_files.EditedError as exc:
                    if not _drop_stale_revision(ctx, ctx.root / media_rel):
                        raise _why_different(ctx, c, source, ctx.root / media_rel, exc) from None
                method = "planned"
            else:
                # Only hardlink/symlink are frozen: a copy is independent.
                method = _place_media(ctx, c, source, ctx.root / media_rel)
                logs.event(
                    log,
                    logging.INFO,
                    "deliver_item",
                    beat=group["beat"] or "no_beat",
                    mode=method,
                    # `link_or_copy` doesn't report a per-attempt failure reason
                    # (its signature is shared with tests that stub it out with a
                    # 3-arg fake), so only the one fallback cause this call site
                    # can know for certain — a forced copy — is named here.
                    reason="env_copy" if copies_forced() else None,
                )
            if sheet and sheet_rel_out and strict_is_file(sheet):
                # The contact sheet is not frozen: `preview` rewrites the source
                # file at the same path when the person changes the range.
                sheet_sha = _place_sheet(ctx, sheet, ctx.root / sheet_rel_out)
    except ValueError as exc:
        from .layout import ClipConflictError

        conflict = str(exc)
        if isinstance(exc, ClipConflictError):
            kind = "clip_conflict"
        elif isinstance(exc, _ClipMissingError):
            kind = "clip_missing"
        elif isinstance(exc, _GoodCopyError):
            kind = exc.kind
        else:
            kind = "foreign_file" if "it looks like your edit" in conflict else "io_error"
        logs.event(log, logging.WARNING, "deliver_conflict", beat=group["beat"] or "no_beat", kind=kind)
        # The sheet that the last `deliver` left stays on record: it is still what proves that a sheet is ours.
        return method, conflict, getattr(exc, "note", None), (c.get("delivery") or {}).get("sheet_sha256")
    return method, None, None, sheet_sha


def _drop_stale_revision(ctx, dest):
    """Remove from `entrega/` the planned file that is still another revision of a clip; say whether it did.

    The name in `entrega/` does not change between revisions of the same item: after a new cut
    (or a `reject` and another `fetch`), what is there is still the link or the untouched copy of the
    old clip, which stays in `brolls/`: ours, not an edit by the person. In a dry run, it only
    says so. A hardlink is removed without unlocking the clip that shares the inode. Only inside the
    real `entrega/`: behind a beat folder turned into a link, the file stays and is a conflict.
    """
    if not _inside_delivery(ctx, dest):
        return False
    match = ctx.pristine.match(dest)
    if match is None:
        return False
    clip, same_inode = match
    if not ctx.dry_run:
        _make_room(dest, "the new revision", clip if same_inode else None)
    return True


def _make_room(dest, what, linked=None):
    """Remove `dest` from `entrega/` (never unlocking `linked`, the clip on its inode); a failure is an item conflict.

    On Windows, a file open in the editor cannot be removed (nor can one in a beat folder without write
    access, on any system): the `OSError` would get past the item's `except ValueError` and
    abort `deliver` before the other beats, the manifest and the README.
    """
    try:
        if linked is None:
            delivery_sweep.thaw_unlink(dest)
        else:
            _unlink_keeping_mode(dest, linked)
    except OSError as exc:
        raise ValueError(
            f"Could not remove {labels.shown(dest)} from entrega/ to put {what} there ({labels.reason(exc)}). "
            "If it is open in an editor, close it and run `deliver` again."
        ) from exc


def _place_media(ctx, c, source, dest):
    """`link_or_copy` of the media; the link or the untouched copy of another revision gives way to the new revision.

    One `deliver.place` line per media file placed in `entrega/`, besides the lines of each link or copy."""
    with effects.op("deliver.place", dest):
        try:
            return link_or_copy(source, dest, read_only=True)
        except delivery_files.EditedError as exc:
            if not _drop_stale_revision(ctx, dest):
                raise _why_different(ctx, c, source, dest, exc) from None
        return link_or_copy(source, dest, read_only=True)


def _inside_delivery(ctx, dest):
    """`dest` really lives inside `entrega/`: the same confinement as the sweep before it deletes."""
    return confined(dest, ctx.root.resolve())


def _place_sheet(ctx, sheet, dest):
    """`link_or_copy` of the contact sheet; the sheet that `deliver` left there gives way to the new one.

    `preview` rewrites the sheet at the same path (new inode) when the range changes; what
    was in `entrega/` is only the old preview while it still has the bytes that a
    `deliver` left there (`_sheet_we_left`). A sheet that the person edited
    (the copy of `GB_DELIVERY_COPY=1`, or one saved over the link) does not match that and is a
    conflict, like the media; so is one behind a beat folder turned into a link to outside
    `entrega/`. In a dry run, it only checks. Returns the sha256 of the sheet delivered.
    """
    try:
        if ctx.dry_run:
            delivery_files.refuse_if_edited(sheet, dest)
            return None
        link_or_copy(sheet, dest)
    except delivery_files.EditedError:
        if not (_inside_delivery(ctx, dest) and _sheet_we_left(ctx, dest)):
            raise
        if ctx.dry_run:
            return None
        _make_room(dest, "the new contact sheet")
        link_or_copy(sheet, dest)
    from .ledger import digest

    try:
        return digest(sheet)
    except OSError:
        # Without the sha256 in the record, the next change of the sheet becomes a conflict: the safe side.
        return None


def _known_sheet(ctx, path):
    """`path` still has the bytes of a contact sheet of this project: replacing or deleting it loses nothing.

    Of any item: when the first clip of a beat leaves, the second one takes its names. With no record that
    matches (a delivery of an earlier version, a preview written again since), nothing proves it.
    """
    from .ledger import digest

    return ctx.previews(path) or digest(path) in ctx.sheets_left


def _sheet_we_left(ctx, dest):
    """`_known_sheet` of a sheet that is about to be replaced; one that cannot be read is a conflict of the item."""
    try:
        return _known_sheet(ctx, dest)
    except OSError as exc:
        raise ValueError(
            f"Could not compare {labels.shown(dest)} with the contact sheet delivered before "
            f"({labels.reason(exc)}). Check the permissions and that the file is available, and run "
            "`deliver` again."
        ) from exc


def _clip_source(ctx, c):
    """Collected file of this item, in the clips folder of the project layout."""
    from . import layout

    return layout.output_file(ctx.ledger.root.parent, c["output"]["path"], sha256=c["output"].get("sha256"))


def _canonical_label(ctx, c):
    """Where the original is, relative to the project, only when it is not `brolls/<logical path>`."""
    source = _clip_source(ctx, c)
    project = ctx.ledger.root.parent
    if source == ctx.ledger.root / c["output"]["path"]:
        return None
    try:
        return source.relative_to(project).as_posix()
    except ValueError:
        return None


def _deliver_write_origin(ctx, origin_rel, c, names, method):
    """Write the ORIGEM.md of this item, keeping the creation date if the file already existed."""
    from .ledger import atomic_write

    target = ctx.root / origin_rel
    atomic_write(
        target,
        render_origin(
            c,
            names["media"],
            delivery_render.created_in(target),
            method or "hardlink",
            canonical=_canonical_label(ctx, c),
        ),
    )


def _add_conflict(acc, message, name, note=None):
    """A conflict for the error of the command (`message`) and for the README (`name` of the file and the reason)."""
    acc["conflicts"].append(message)
    acc["conflicted"].append((name, note) if note else name)


def _deliver_process_item(ctx, group, index, c, acc):
    """Process one item of the group: link/copy files, write ORIGEM.md and update the accumulators."""
    sheet_rel = (c.get("preview") or {}).get("contact_sheet_path")
    sheet = ctx.ledger.root / sheet_rel if sheet_rel else None
    names = _names(
        group["dir"],
        index,
        Path(c["output"]["path"]).suffix or ".mp4",
        Path(sheet_rel).suffix if sheet_rel else ".jpg",
    )
    media_rel = f"{group['dir']}/{names['media']}"
    acc["expected"].add(media_rel)
    sheet_rel_out = f"{group['dir']}/{names['sheet']}" if sheet else None
    if sheet_rel_out:
        acc["expected"].add(sheet_rel_out)
    # In a dry run, the method comes out as `"planned"` and the conflict is the same as in the real run.
    method, conflict, note, sheet_sha = _deliver_materialize_item(ctx, group, c, names, sheet)
    if conflict:
        # With the media in its place, the file in conflict is the contact sheet.
        _add_conflict(acc, conflict, sheet_rel_out if method else media_rel, note)
    origin_rel = f"{group['dir']}/{names['origin']}"
    acc["expected"].add(origin_rel)
    if not method:
        # What was already delivered of this item stays, even if the planned name changes.
        acc["expected"].update(_delivered_files(ctx.root, c))
        # We did not deliver this one: keeping the old record (or none) is what
        # keeps the item out of "delivered" in `status` and out of the table.
        return
    if not ctx.dry_run:
        # `ORIGEM.md` always describes the media next to it, even when the contact sheet is in conflict (but nothing
        # is written behind a beat folder that the person turned into a link).
        if not conflict or _inside_delivery(ctx, ctx.root / origin_rel):
            _deliver_write_origin(ctx, origin_rel, c, names, method)
        _record_delivery(c, media_rel, method, sheet_sha, acc["changed"])
    acc["listed"].append(
        {
            "id": c["id"],
            "beat": group["beat"],
            "path": f"{DELIVERY_DIR}/{media_rel}",
            "method": method,
        }
    )
    acc["rows"].append(
        {
            "beat": group["beat"] or "no beat",
            "narration": group["narration"],
            "target": group.get("target_label", group["target"]),
            "file": f"{group['dir']}/{names['media']}",
            "state": c.get("state"),
            "rights": (c.get("rights") or {}).get("status"),
            # How this file got here: it is what decides whether editing it
            # would edit the original.
            "method": method,
        }
    )


def _record_delivery(c, media_rel, method, sheet_sha, changed):
    """Write what was delivered into `c["delivery"]`; the item goes into `changed` only when the record changed."""
    record = {"path": f"{DELIVERY_DIR}/{media_rel}", "method": method}
    if sheet_sha:
        # What proves, in the next run, that the sheet in `entrega/` is still the one we delivered.
        record["sheet_sha256"] = sheet_sha
    if c.get("delivery") != record:
        c["delivery"] = record
        changed.append(c)


def _delivered_files(root, c):
    """Paths (relative to `entrega/`) of what was already delivered of this item: media, ORIGEM and contact sheet."""
    media = delivered_name(c)
    if media is None:
        return set()
    folder, _, name = media.rpartition("/")
    stem = Path(name).stem
    tail = stem[len(folder) :] if folder and stem.startswith(folder) else ""
    found = {media, f"{folder}/ORIGEM{tail}.md"}
    # lenient: link test after strict_is_dir on the same line
    if strict_is_dir(root / folder) and not (root / folder).is_symlink():
        found.update(f"{folder}/{p.name}" for p in (root / folder).glob(f"{SHEET}{tail}.*"))
    return found


def _unresolved_conflicts(ctx, skipped, acc):
    """Items skipped as not verified whose clip is in a folder conflict: they become a conflict, not a skip.

    `verify` drops `verified` when the two copies differ; without this, the next `deliver`
    would skip the item and the sweep would silently delete the link already delivered.
    """
    from .layout import ClipConflictError

    by_id = {c["id"]: c for c in ctx.ledger.data["items"]}
    kept = []
    for entry in skipped:
        c = by_id.get(entry["id"])
        if c is None or not approval_in_force(c):
            kept.append(entry)
            continue
        try:
            with logs.handled():  # the conflict goes to `conflicts`; `deliver` decides at the end
                _clip_source(ctx, c)
        except ClipConflictError as exc:
            _add_conflict(acc, f"{c['id']}: {labels.reason(exc)}", one_line(c["id"]), labels.reason(exc))
            acc["expected"].update(_delivered_files(ctx.root, c))
            logs.event(log, logging.WARNING, "deliver_conflict", beat=c.get("shot") or "no_beat", kind="clip_conflict")
            continue
        except ValueError:
            pass
        kept.append(entry)
    return kept


# The next step of the index when something is in conflict: the ladder of `status` could say that all is done.
CONFLICT_NEXT = "Resolve the conflicts listed above, then run `deliver` again."


def _deliver_write_index(root, for_human, acc):
    """Write the index (README) of the delivery, with the next step already reflecting the new state."""
    from .ledger import atomic_write

    index = root / INDEX
    # The "next step" is read now, with `c["delivery"]` already filled in: otherwise the
    # index would tell the person to run exactly the command that just ran.
    text = for_human() if callable(for_human) else for_human
    listed = acc["listed"]
    atomic_write(
        index,
        render_index(
            acc["rows"],
            CONFLICT_NEXT if acc["conflicts"] else text,
            delivery_render.created_in(index),
            acc["conflicted"],
            # When everything became a copy, the warning that these are the same files would be a lie.
            copies=bool(listed) and all(i["method"] == "copy" for i in listed),
        ),
    )


def _deliver_forget_retired(items, retired, changed):
    """Delete the delivery record of the items of retired beats, so that reactivating one asks for `deliver` again."""
    gone = {entry["id"] for entry in retired}
    for c in items:
        if c["id"] in gone and "delivery" in c:
            del c["delivery"]
            changed.append(c)


def _deliver_forget_swept(items, removed, listed, changed):
    """Delete the delivery record of every item whose media the sweep just removed from `entrega/`.

    Without this, a delivered item that stopped counting (no longer verified, rejected) kept the record of
    a file that no longer exists, and the flow never offered `deliver` for it again. The same goes for a
    name that another clip of the beat (`listed`) has taken. The file that stayed (the person's edit) is
    not in `removed`, and its record stays.
    """
    gone = {f"{DELIVERY_DIR}/{rel}" for rel in removed}
    taken = {entry["path"]: entry["id"] for entry in listed}
    for c in items:
        path = (c.get("delivery") or {}).get("path")
        if path in gone or taken.get(path, c["id"]) != c["id"]:
            del c["delivery"]
            if all(c is not other for other in changed):
                changed.append(c)


def _deliver_process_groups(ctx, groups, acc):
    """Process all the groups of the plan, item by item, filling in the accumulators."""
    for group in groups:
        acc["expected"].add(group["dir"])
        for index, c in enumerate(group["items"], start=1):
            _deliver_process_item(ctx, group, index, c, acc)


def _deliver_owned_paths(items):
    """Paths relative to `entrega/` that the manifest itself already says were delivered."""
    return {delivered_name(c) for c in items} - {None}


def _clip_link_roots(ledger):
    """Folders that a symlink of `entrega/` made by us may point to: `brolls/` and the clip folders."""
    from . import layout

    try:
        with logs.handled():
            return (ledger.root, *layout.clip_roots(ledger.root.parent))
    except ValueError:
        # Clips folder refused (a link): only `brolls/` counts, and no link to outside is ours.
        return (ledger.root,)


def _mirrored_sources(ledger, items):
    """Clips of `brolls/` that the media of `entrega/` may mirror: every file of the clip folders.

    Not only the current `output.path`: `reject`, a new cut, a change of format and the
    `fetch` of another revision take the path out of the manifest, but the clip never leaves
    `brolls/`, and the link (or the copy) left over from it in `entrega/` is still ours.
    Also the manifest path, for an `output.path` outside `clips/`; with `..` or a
    backslash, it is left out. A generator: it is only walked if the sweep finds media
    outside the plan.
    """
    for folder in _clip_link_roots(ledger)[1:]:
        try:
            # lenient(2): best-effort mirror listing inside try/except OSError (see below)
            if folder.is_dir() and not folder.is_symlink():
                # A source that cannot be checked does not count as untouched: its mirror stays.
                # lenient(2): the except OSError below catches it as on 3.11; its mirror is kept
                yield from (p for p in folder.iterdir() if p.is_file() and not p.is_symlink())
        except OSError:
            continue
    for c in items:
        value = (c.get("output") or {}).get("path")
        if isinstance(value, str) and value and "\\" not in value and ".." not in Path(value).parts:
            yield ledger.root / value


def _vanished_clip(ctx, c):
    """Where the clip of `c` was, relative to the project, when it is missing from `brolls/`; otherwise `None`."""
    if c is None or not (c.get("output") or {}).get("path"):
        return None
    try:
        with logs.handled():
            source = _clip_source(ctx, c)
    except ValueError:
        return None
    return None if strict_exists(source) else _clip_label(ctx, c, source)


def _edited_orphan(ctx, rel, c):
    """(error message, reason for the README) of media of ours, outside the plan, that matches no clip.

    It stays and `deliver` fails. Without a clip that matches, deleting could lose the
    person's edit, or the only copy of a clip that is missing from `brolls/`, so
    neither of the two messages suggests deleting.
    """
    vanished = _vanished_clip(ctx, c)
    good = None if vanished else _good_copy(ctx, ctx.root / rel, (ctx.root / rel).as_posix())
    kind = "clip_missing" if vanished else good.kind if good else "foreign_file"
    logs.event(log, logging.WARNING, "deliver_conflict", beat="orphan", kind=kind)
    if vanished:
        return (
            f"{(ctx.root / rel).as_posix()} is no longer in the delivery plan, and its clip is missing "
            f"({vanished}). This file may be the only copy, so it was not deleted. Copy it back to "
            f"{vanished} and run `verify`, or move it out of `entrega/`; then run `deliver` again."
        ), (f"the clip `{vanished}` is missing and this may be its only copy, so it was not deleted")
    if good:
        return str(good), good.note
    return (
        f"{(ctx.root / rel).as_posix()} is no longer in the delivery plan and does not match any "
        "collected clip (it may be your edit), so it was not deleted. Move this file out of `entrega/` and run "
        "`deliver` again."
    ), "no longer in the plan, and it does not match any collected clip (it may be your edit), so it was not deleted"


def _deliver_sweep(ctx, items, acc):
    """Sweep `entrega/`; each edited copy outside the plan becomes a conflict. Returns (removed, kept)."""
    edited = []
    removed, kept = _sweep(
        ctx.root,
        acc["expected"],
        ctx.dry_run,
        _deliver_owned_paths(items),
        _clip_link_roots(ctx.ledger),
        sources=_mirrored_sources(ctx.ledger, items),
        edited=edited,
        known_sheet=functools.partial(_known_sheet, ctx),
    )
    by_path = {(c.get("delivery") or {}).get("path"): c for c in items if c.get("delivery")}
    for rel in edited:
        conflict, note = _edited_orphan(ctx, rel, by_path.get(f"{DELIVERY_DIR}/{rel}"))
        _add_conflict(acc, conflict, rel, note)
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
    _deliver_refuse_symlink(root)
    retired = []
    groups, skipped = _plan(project, items, retired, rules)
    ctx = _DeliverCtx(ledger, root, dry_run, Pristine(_mirrored_sources(ledger, items)))
    acc = {"expected": set(), "listed": [], "rows": [], "changed": [], "conflicts": [], "conflicted": []}
    _deliver_process_groups(ctx, groups, acc)
    skipped = _unresolved_conflicts(ctx, skipped, acc)
    acc["expected"].add(INDEX)
    # The sweep comes before the index: the edited copy that it preserves goes into "Conflicts".
    removed, kept = _deliver_sweep(ctx, items, acc)
    if not dry_run:
        effects.mkdir(root, parents=True, exist_ok=True)
        _deliver_write_index(root, for_human, acc)
    if not dry_run and retired:
        # The folder of the retired beat was just swept: its delivery record is removed
        # too, otherwise the beat reactivated later would never ask for `deliver` again.
        _deliver_forget_retired(items, retired, acc["changed"])
    if not dry_run:
        _deliver_forget_swept(items, removed, acc["listed"], acc["changed"])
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
    }
