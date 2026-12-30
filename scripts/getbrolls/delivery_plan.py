"""What `deliver` puts in `entrega/`: the clips that may go, the beat of each one and the names of the files.

The rule for a clip that may be delivered (`deliverable`) is the one of the export too. Nothing here touches the disk,
besides reading BRIEF.md and RULES.md. `delivery` checks and places the files.
"""

import logging
import os
from pathlib import PurePath

from . import delivery_slot, labels, logs
from ._paths import strict_exists
from .delivery_files import beat_dir_name, slug
from .delivery_record import SHEET
from .delivery_render import inert, plugin_label
from .models import approval_in_force, shown_title

log = logs.get("delivery")

# Where the collected clips that no beat claimed go.
NO_BEAT = "00-sem-beat"
ORIGIN = "ORIGEM.md"


def brief_beats(project, rules=None):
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


RETIRED_REASON = "beat retired by the script"
# `deliverable`: a photo that is not the one that was approved. `fetch` moves it aside and collects the approved one.
OTHER_FILE_REASON = (
    "the collected photo `{name}` is not the one that was approved: the source gave another file for it. Run "
    "`fetch --candidate {id}` to collect the approved photo."
)


def _log_skip(log_event, c, reason):
    if log_event:
        logs.event(log, logging.INFO, log_event, candidate=c["id"], reason=reason)


def _drop_retired(project, collected, retired=None, log_event: str | None = "deliver_skipped"):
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
        _log_skip(log_event, c, "retired_beat")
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


def of_another_file(c):
    """Is the collected photo another one than the photo that was approved? It is copied whole, so the bytes tell.

    A source may give another file for the same address, and up to 2.6.5 the photo collected before stayed in the
    record. The clip of a video is a cut, and never has the bytes of its source.
    """
    collected, shown = c["output"].get("sha256"), c.get("local_sha256")
    return (c.get("media") or {}).get("kind") == "image" and bool(collected and shown) and collected != shown


def deliverable(project, items, retired=None, log_event: str | None = "deliver_skipped"):
    """(deliverable clips in manifest order, skipped ones with the reason): the predicate of `deliver`.

    A clip whose `shot` is a retired beat (`"retired": true`, written by the script
    sync) is left out and, when `retired` is a list, goes into it with the reason. The file
    in `brolls/` stays as it is.

    Left out: a clip without `output.path`, a clip that no approval in force covers (rejected, or its range,
    narration or source changed after the decision: the file stays collected), a clip with the key `output.verified`
    present with a falsy value (`False`, `0`, `None`: a sha256 check that failed or never ran), a photo that is not the
    one that was approved. `reject` already clears `output`; the check here is an extra defense. An item without the key
    `verified` (old manifest) is still delivered as usual, by the same rule that `STAGE_TESTS["verified"]` uses in
    `summaries.py`. `log_event` names the log event of each skip (`deliver_skipped` in `deliver`, `export_skipped` in
    the export; `None` for `status`, which skips nothing and only asks).
    """
    collected, skipped = [], []
    for c in items:
        output = c.get("output") or {}
        if not output.get("path"):
            continue
        reason, why = _undecided(c)
        if reason:
            skipped.append({"id": c["id"], "reason": reason})
            _log_skip(log_event, c, why)
            continue
        if "verified" in output and not output["verified"]:
            skipped.append(
                {
                    "id": c["id"],
                    "reason": (
                        "the clip in the project is missing or is no longer the file that was collected: run "
                        f"`fetch --candidate {delivery_slot.id_arg(c)}` to bring it back (a changed file is kept "
                        "under another name), or put the original file back in its place and run `verify`."
                    ),
                }
            )
            _log_skip(log_event, c, "unverified")
            continue
        if of_another_file(c):
            name = output["path"].rpartition("/")[2]
            reason = OTHER_FILE_REASON.format(name=name, id=delivery_slot.id_arg(c))
            skipped.append({"id": c["id"], "reason": reason})
            _log_skip(log_event, c, "other_file")
            continue
        collected.append(c)
    return _drop_retired(project, collected, retired, log_event), skipped


def _plan_group_order(project, collected, rules=None):
    """Order of the beats (from the brief, plus the extra shots that are not in it) and their metadata."""
    beats = brief_beats(project, rules)
    order = [b["id"] for b in beats]
    meta = {b["id"]: b for b in beats}
    for c in collected:
        shot = c.get("shot")
        if shot and shot not in order:
            order.append(shot)
    return order, meta


def _plan_beat_group(position, beat_id, beat, collected):
    """Group of one beat: members, target and folder; None if empty."""
    members = [c for c in collected if c.get("shot") == beat_id]
    if not members:
        return None
    target = beat.get("target") or members[0].get("title") or beat_id
    # The README table takes the target already inert, by the rules of who wrote it: the brief, or the source of the
    # title. It shows the title as people see it; the folder still comes from the recorded one, so that an earlier
    # delivery keeps its names.
    from_title = not beat.get("target") and members[0].get("title")
    return {
        "beat": beat_id,
        "narration": beat.get("narration"),
        "target": target,
        "target_label": inert(shown_title(members[0]), plugin_label(members[0])) if from_title else inert(target, None),
        # The target is human text (from the brief, or the candidate's title when the beat
        # has no target): "AC/DC live" has a slash and is not a path. The folder comes from the
        # slug; the real text stays in `target` and in ORIGEM.md.
        "dir": beat_dir_name(position, beat_id, slug(target)),
        "items": members,
    }


def plan(project, items, retired=None, rules=None, log_event: str | None = "deliver_skipped"):
    """One group per beat, in brief order; without a brief, in manifest order.

    `deliverable` decides who goes in (the same predicate as the export).
    """
    collected, skipped = deliverable(project, items, retired, log_event)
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


def places(groups):
    """`{id: <beat folder>/<file>}`: where the plan puts the clip of each item."""
    return {
        c["id"]: f"{group['dir']}/{names(group['dir'], index, media_suffix(c), '')['media']}"
        for group in groups
        for index, c in enumerate(group["items"], start=1)
    }


def media_suffix(c):
    """The extension of the clip of this item in `entrega/`."""
    return PurePath(c["output"]["path"]).suffix or ".mp4"


def names(group_dir, index, source_suffix, sheet_suffix):
    """The names of the files of the clip number `index` of a beat, inside the folder of the beat."""
    tail = "" if index == 1 else f"-{index}"
    return {
        "media": f"{group_dir}{tail}{source_suffix}",
        "sheet": f"{SHEET}{tail}{sheet_suffix}",
        "origin": ORIGIN if index == 1 else f"ORIGEM{tail}.md",
    }
