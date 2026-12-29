"""What `status` asks of `entrega/`: is the clip of a shot there as it is now, and what did a `deliver` leave behind?

It only reads. The rules of what may be replaced or taken away are in `delivery` and `delivery_sweep`.
"""

from pathlib import PurePosixPath

from . import _paths, delivery_plan, delivery_record, labels, layout, logs
from .delivery_sweep import DELIVERY_DIR, Pristine, delivered_name
from .ledger import digest
from .shot_source import approved_clip_lost
from .summaries import STAGE_TESTS


def project_clips(project):
    """Every file of the clip folders, of any revision; the disk is read only when somebody asks for one."""
    for root in layout.clip_roots(project):
        if _paths.strict_is_dir(root):
            yield from root.iterdir()


def delivered_now(project, c, known):
    """Is the clip that this shot has now the one that its delivery record speaks of?

    The record says so by itself when it holds the sha256 of the clip that went in. One of an earlier version has
    only the path, so the file answers: a clip of an older range (`known`, the clips of the project) is not the
    delivery. A file that is no clip of the project is the person's edit, and it stays as the delivery: `deliver`
    never writes over it.
    """
    record, output = c.get("delivery") or {}, c["output"]
    path = delivered_file(project, record) if record.get("method") and not record.get("stopped") else None
    if path is None:
        return False
    bound = record.get("sha256")
    try:
        if not _paths.strict_is_file(path) or (bound and output.get("sha256") != bound):
            return False
        clip = layout.output_file(project, output["path"], sha256=output.get("sha256"))
        if bound or path.samefile(clip) or digest(path) == output.get("sha256"):
            return True
        match = known.match(path)
        return match is None or match[0] == clip
    except (OSError, ValueError):
        # What cannot be read proves nothing: the record stays as it is.
        return True


def delivered_file(project, record):
    """The media file that a delivery record names; None when it names none, or one outside `entrega/`."""
    path = record.get("path")
    if not isinstance(path, str) or "\\" in path:
        return None
    parts = PurePosixPath(path).parts
    return project.joinpath(*parts) if parts[:1] == (DELIVERY_DIR,) and ".." not in parts else None


def left_behind(project, left_out, items):
    """What an earlier `deliver` could not take out of `entrega/`, or did not finish, and is still there, as paths.

    `left_out`: the shots that were rejected, or whose beat left the script; the clip of one of them is in `_outdated`.
    A run that gets to its end leaves no record of a clip that it took out, and `placing` only of a clip that it could
    not deliver, whose files are still there: with one of them, what was cut short counts, also with no clip there.
    """
    root, out = project / DELIVERY_DIR, {c["id"] for c in left_out}
    taken = {delivery_record.delivered_slot(c) for c in items if c["id"] not in out}
    found = []
    for c in items:
        rels, name = set(delivery_record.old_files(c)), delivered_name(c)
        if name and c["id"] in out:
            slot = delivery_record.delivered_slot(c)
            rels |= delivery_record.slot_files(root, slot) - {name} if slot not in taken else set()
        found += [root / rel for rel in sorted(rels) if delivery_record.still_there(root, rel)]
        found += [root / rel for rel, _sha256 in delivery_record.placing(c)]
    return found


def undelivered(ledger, retired=frozenset()):
    """Checked clips of approved shots that are not in `entrega/` as they are now.

    A record without a `method` is from before the clip that is in the project now (`fetch` clears it).
    A clip that no approval covers as it is now waits for the decision first: `deliver` leaves it out.
    A clip of a retired beat (`retired`, ids from BRIEF.md) stays out of `entrega/` on
    purpose: to count it here would leave the flow asking for `deliver` forever. So does one whose clip is no
    longer in the project: `deliver` has nothing to put there.
    """
    project = ledger.root.parent
    waiting = [
        c
        for c in ledger.data["items"]
        if STAGE_TESTS["verified"](c)
        and not (retired and c.get("shot") in retired)
        and not approved_clip_lost(project, c)
    ]
    known = Pristine(project_clips(project))
    return [c for c in waiting if not delivered_now(project, c, known)]


def _left_out(ledger, retired):
    """The shots that have nothing to do in `entrega/`: rejected, or of a beat that left the script."""
    return [c for c in ledger.data["items"] if STAGE_TESTS["rejected"](c) or (retired and c.get("shot") in retired)]


def _outdated(project, left_out):
    """The clips of `entrega/` that are of a rejected shot, or of a beat that left the script: `deliver` removes them.

    One that the person edited counts too, and so does one in a folder that cannot be opened: `deliver` leaves it there
    and says so (`_stopped`).
    """
    root, names = project / DELIVERY_DIR, [name for c in left_out if (name := delivered_name(c))]
    return [root / name for name in names if delivery_record.still_there(root, name)]


def _moved(ledger, rules):
    """The delivered clips that the plan puts under another name now: BRIEF.md changed, or a shot of the beat left."""
    try:
        with logs.handled():
            groups, _skipped = delivery_plan.plan(ledger.root.parent, ledger.data["items"], [], rules, log_event=None)
    except (ValueError, OSError):
        return []  # a BRIEF.md that is not valid has a step of its own
    places = delivery_plan.places(groups)
    return [
        c for c in ledger.data["items"] if delivered_name(c) and places.get(c["id"], "") not in ("", delivered_name(c))
    ]


def _stopped(ledger, rules=None):
    """What makes `deliver` fail now, in its own words, or None: it would say the same until somebody changes it.

    A dry run looks at the folder and writes nothing: a file of the person in the way, a folder that this user cannot
    write to, or `entrega/` as a link. `deliver` itself asks this for its index before it writes the manifest: the
    records in memory are what counts.
    """
    from .delivery import build_delivery

    project = ledger.root.parent
    try:
        with logs.handled():
            planned = build_delivery(project, dry_run=True, ledger=ledger, rules=rules)
            return " ".join(planned.get("conflicts") or []) or None
    except ValueError as exc:
        return labels.message_of(exc, project=project)
    except OSError as exc:
        return labels.os_message(exc, project=project)


def read(ledger, retired, rules):
    """What `deliver` has to do, and what stops it; the folder is only looked at when there is something to do."""
    project, left_out = ledger.root.parent, _left_out(ledger, retired)
    missing, outdated = len(undelivered(ledger, retired)), len(_outdated(project, left_out))
    behind = len(left_behind(project, left_out, ledger.data["items"]))
    behind = behind or (0 if missing or outdated else len(_moved(ledger, rules)))
    return {
        "undelivered": missing,
        "outdated": outdated,
        "left_behind": behind,
        "delivery_stopped": _stopped(ledger, rules) if missing or outdated or behind else None,
    }
