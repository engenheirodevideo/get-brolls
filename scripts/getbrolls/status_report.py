"""State of the flow of a project: `status`, `deliver`, the state of the `brief` and what comes next."""

import logging
from pathlib import PurePath, PurePosixPath

from . import _paths, json_read, labels, layout, logs
from .delivery_sweep import Pristine
from .empty_searches import tried_searches
from .guidance import next_action
from .guidance_shots import same_video
from .ledger import digest
from .models import approval_in_force, change_asked, shown_review, shown_title
from .shot_source import clip_lost, limit_to_raise, read_sources
from .summaries import (
    EMPTY_STORYBOARD,
    ROTEIRO_NO_BROLL,
    STAGE_TESTS,
    STATUS_STAGES,
    _count,
    _has_preview,
    _is_plugin_candidate,
    _plugin_nothing_seen,
    _status_line,
    summary_next,
)

_log = logs.get("commands")


def status_journal(root):
    """Read the append-only journal: how many events and which one was the last."""
    path = root / "events.jsonl"
    if not _paths.strict_is_file(path):
        return {"events": 0, "last": None}
    lines = [line for line in path.read_bytes().split(b"\n") if line.strip()]
    try:
        last = json_read.loads(lines[-1]) if lines else None
    except json_read.JsonReadError:
        # Reporting the state cannot fail because of a corrupted log.
        return {
            "events": len(lines),
            "last": None,
            "error": "The last record of events.jsonl is not valid JSON. Keep the history and restore the log.",
        }
    return {"events": len(lines), "last": last}


def status_references(root):
    """How many saved references the project has, without breaking the report."""
    from .memory import REFERENCES_FILE, load_references

    if not _paths.strict_is_file(root / REFERENCES_FILE):
        return 0, None
    try:
        with logs.handled():  # it goes into the report, it does not refuse the command
            return len(load_references(root)["items"]), None
    except ValueError as exc:
        return 0, str(exc)


def _format_pending(c, rules):
    """True when the target format of the current rules would undo the decision or the preview of the item.

    A rejected item is left out: `sync_formats` only realigns its format, without invalidating
    anything, so `status` cannot announce an invalidated approval or ask for a decision.
    """
    if rules is None:
        return None
    if (c.get("approval") or {}).get("status") == "rejected":
        return False
    from getbrolls.rules import format_report

    return c.get("format", {}).get("target", "native") != format_report(c, rules)["target"]


def blocked_entries(beats):
    """Blocked beats, in the order of the brief: `{id, reason, target}` for the ladder to read.

    A single reading for the two routes of `brief` and for `status`: the difference between
    them was what made one command ask for the fact and the other say to search.
    """
    return [
        {
            "id": beat["id"],
            "reason": beat["resolved"]["blocked_reason"],
            "target": beat["resolved"].get("target"),
        }
        for beat in beats
        if beat["resolved"].get("blocked_reason")
    ]


def retired_beat_message(shot):
    """Refusal sentence for a beat retired by the script, the same in search, resolve and brief."""
    return (
        f'The beat "{shot}" was retired by the script ("retired": true in BRIEF.md): the scene '
        "left ROTEIRO.md, so there is no footage to look for. If the scene came back, update "
        "ROTEIRO.md and run `roteiro --action sync --project PROJECT`; `status --project PROJECT` "
        "shows the active beats."
    )


def missing_beat_entry(beat_id, resolved, commands, plan):
    """Beat without a candidate as the ladder reads it, the same in `status` and in `brief`."""
    state = plan["state"]
    return {
        "id": beat_id,
        "search": commands.get("search"),
        # All the sources and searches already came back empty: a question for the person.
        "exhausted": plan["sources"] if state == "exhausted" else [],
        "queries": plan["queries"] if state == "exhausted" else [],
        # Ready sentence with the reason (exhausted, missing key): the ladder passes it on as it came.
        "note": plan["note"],
        # The sentence for the person changes when the beat has no literal target: to promise a
        # search there contradicts the guard "literal first, no filler".
        "intent": resolved.get("intent"),
        "target": resolved.get("target"),
        # Every source that is left depends on a key that is missing here: the step becomes a
        # request for configuration, not a question about the content of the shot.
        "unavailable": plan["needs_keys"] if state in ("unavailable", "needs_keys") else [],
        "unavailable_note": plan["note"] if state == "needs_keys" else None,
        # No source with a search API: the step is for the person to bring the link or the file.
        "resolve": commands.get("resolve") if state == "resolve_only" else None,
        "allowed_sources": list(resolved.get("allowed_sources") or []),
    }


def _brief_or_none(project, rules):
    """Load and validate BRIEF.md; return (data, conflicts, early result or None)."""
    from getbrolls.brief import brief_path, load_brief, validate_brief

    try:
        data, conflicts = validate_brief(load_brief(project), rules, project=project)
    except (ValueError, OSError) as exc:
        # Nothing in the brief breaks `status`. A missing file is "write the brief"; a file that
        # is there and wrong is "fix the brief": different steps and commands.
        try:
            # lenient: inside except (ValueError, OSError), which maps any error to False
            exists = brief_path(project).exists()
        except (ValueError, OSError):
            exists = False
        return None, None, ({"error": str(exc)} if exists else None)
    return data, conflicts, None


def _missing_beat_entries(project, beats, manifest, stuck, progress):
    """Beats with no recorded candidate yet (except the retired/blocked ones), with their commands."""
    from getbrolls.brief import beat_commands, search_plan

    missing = []
    for b in beats:
        if b["id"] not in progress or b["id"] in stuck or progress[b["id"]]:
            # Outside `progress` = retired beat: it does not become a search step.
            continue
        tried = tried_searches(manifest, b["id"])
        commands = beat_commands(project, b["resolved"], tried)
        missing.append(missing_beat_entry(b["id"], b["resolved"], commands, search_plan(b["resolved"], tried)))
    return missing


def brief_state(project, rules, items, data=None):
    """Coverage of the beats for the guidance ladder, without writing anything in the project.

    Returns `None` when there is no readable BRIEF.md: that is the step at the top of the ladder.
    `data` is the manifest, for the search step to skip the source that already came back empty.
    """
    from getbrolls.brief import beat_progress, beat_query, template_leftovers

    manifest = data
    data, conflicts, early = _brief_or_none(project, rules)
    if data is None:
        return early
    beats = data["beats"]
    progress = beat_progress(beats, items)
    # A blocked beat leaves both counts: it is not covered, and it is not "still to be searched"
    # either. It is an open question for the person, and it gets its own step in the ladder.
    blocked = blocked_entries(beats)
    stuck = {entry["id"] for entry in blocked}
    missing = _missing_beat_entries(project, beats, manifest, stuck, progress)
    return {
        "beats": len(beats),
        "covered": len(beats) - len(missing) - len(blocked),
        "missing": missing,
        "blocked": blocked,
        "conflicts": conflicts,
        # The same check as `brief --validate`: a field with the example text of the template.
        "template": template_leftovers(data),
        # What `inspect` of a candidate of the beat looks for: the narration, or the target.
        "beat_queries": {b["id"]: beat_query(b["resolved"]) for b in beats},
        # Only with a getbrolls ROTEIRO.md: out of sync, the ladder sends the person to sync;
        # in sync and with no active beat, `status` says that the script asks for no b-roll and goes on.
        **_roteiro_flags(roteiro_sync_needed(project, beats), beats, project),
    }


def roteiro_sync_needed(project, beats):
    """None without a getbrolls ROTEIRO.md; otherwise, whether the brief does not reflect the script yet. Only reads."""
    from getbrolls import roteiro, roteiro_sync

    if not roteiro.is_roteiro(project):
        return None
    return roteiro_sync.out_of_sync(project, [b["id"] for b in beats])


def _roteiro_reviewed(project):
    """Does the current script have a valid review? Only reads; a script that does not open counts as not reviewed."""
    from getbrolls import roteiro, roteiro_review

    try:
        return roteiro_review.review_state(project, roteiro.parse(roteiro.load_text(project)))["reviewed"]
    except (ValueError, OSError):
        return False


def _roteiro_skeleton(project):
    """Labels of the scenes with starter text of `roteiro new`; only reads, a script that does not open gives []."""
    from getbrolls import roteiro

    try:
        return [label for label, _ in roteiro.skeleton_scenes(roteiro.parse(roteiro.load_text(project)))]
    except (ValueError, OSError):
        return []


def _roteiro_flags(sync_needed, beats, project):
    if sync_needed:
        skeleton = _roteiro_skeleton(project)
        if skeleton:
            # Review and sync refuse starter text: the step is to edit the script.
            return {"roteiro_sync": True, "roteiro_skeleton": skeleton}
        # Without a review, sync refuses: the step is `check`, which shows the hash for `review`.
        return {"roteiro_sync": True, **({} if _roteiro_reviewed(project) else {"roteiro_unreviewed": True})}
    if sync_needed is False and not beats:
        return {"roteiro_no_broll": True}
    return {}


def _rights_mode(rules):
    return ((rules or {}).get("copyright") or {}).get("mode", "per_item_evidence")


def _approved_step(c, refused):
    """What an approved shot still misses: `permit`, `fetch`, `verify`, or None when it has a checked clip.

    `stopped` when the command of that step would refuse it (`refused`: RULES.md blocks the source now), or when the
    source only lets people watch and has no file to give.
    """
    output = c.get("output") or {}
    if STAGE_TESTS["permitted"](c) and output.get("path"):
        return None if output.get("verified") else "verify"
    if refused or not _gives_a_file(c):
        return "stopped"
    return "fetch" if STAGE_TESTS["permitted"](c) else "permit"


def _gives_a_file(c):
    """False for a source that is view only: `fetch` refuses it, and so does a preview with media."""
    return c.get("provider") == "local" or (c.get("acquisition") or {}).get("status") == "available"


def _refused_by_rules(c, rules):
    from .rules import blocking_rule

    return rules is not None and blocking_rule(c, rules) is not None


def _next_step(c, rules=None):
    """The step that this shot waits for, by the same gates as the commands themselves; None when it waits for nothing.

    One reading for each shot, never a difference between totals. Only the manifest is read here: a clip that is no
    longer on disk is `_broken_clip`, and a file that `fetch` needs and that is gone is in `read_sources`.
    """
    refused = _refused_by_rules(c, rules)
    if approval_in_force(c):
        return _approved_step(c, refused)
    if STAGE_TESTS["rejected"](c) or refused:
        # `preview` and `approve` refuse a shot that RULES.md blocks: it stays as a draft, like one nobody previewed.
        return None
    return "change-request" if change_asked(c) else _undecided_step(c)


def _undecided_step(c):
    """`approve` when the person has what to look at, `preview` when not, None when the source has nothing to show."""
    has_range = c["segment"]["start_s"] is not None or (c.get("media") or {}).get("kind") == "image"
    if _has_preview(c) and has_range:
        return "approve"
    if has_range and c.get("state") == "reference_only" and _is_plugin_candidate(c):
        # The reference left no image file. What the source itself shows can still be approved, by its ID; with
        # nothing to show, `approve` refuses it, and another preview would bring nothing either.
        if _plugin_nothing_seen(c):
            return None
        if (c.get("preview") or {}).get("embed_url"):
            return "approve"
    return "preview"


def _at_step(items, step, rules=None):
    """The shots that wait for this step, in the order of the manifest."""
    return [c for c in items if _next_step(c, rules) == step]


def _step_candidates(items, rules=None, drafts=None, held=()):
    """One id per step, always of a shot that really waits for that step: any other one is refused by the command.

    None when no shot waits for it. `drafts`: the candidates that the `inspect` and `preview` steps look at (all of
    them without it). `held`: the ids of the approved shots that wait for something else first.
    """
    drafts = items if drafts is None else drafts
    free = [c for c in items if c["id"] not in held]
    chosen = {step: _at_step(free, step, rules) for step in ("approve", "permit", "fetch", "verify")}
    chosen["preview"] = _at_step(drafts, "preview", rules)
    chosen["inspect"] = _uninspected(drafts, rules)
    return {step: shots[0]["id"] if shots else None for step, shots in chosen.items()}


def _change_requests(items):
    """What the person asked for in the Storyboard and nobody answered yet: the shot, their words and their link."""
    return [
        {
            "id": c["id"],
            "title": shown_title(c),
            "shot": c.get("shot"),
            **{key: c["review"].get(key) for key in ("state", "comment", "suggestion", "by", "at")},
        }
        for c in items
        if change_asked(c)
    ]


def _to_preview(c):
    """What the `preview` command of this shot needs to know."""
    start, end = _preview_range(c)
    image = (c.get("media") or {}).get("kind") == "image"
    return {"id": c["id"], "start_s": start, "end_s": end, "image": image, "fetch_only": _only_a_reference(c)}


def _requests_to_answer(items, retired, rules=None):
    """`_change_requests` with what the command of the step needs to know about each shot."""
    by_id = {c["id"]: c for c in items}
    rows = []
    for row in _change_requests(items):
        c = by_id[row["id"]]
        other = _the_other_one(items, c, rules)
        rows.append(
            {
                **row,
                **_to_preview(c),
                "refused": _refused_by_rules(c, rules),
                "preview": STAGE_TESTS["pending"](c),
                "retired": c.get("shot") in retired,
                "same_video": bool(row["suggestion"]) and same_video(c, row["suggestion"]),
                "answer": other and {**_to_preview(other), "preview": _has_preview(other) or approval_in_force(other)},
            }
        )
    return rows


def _the_other_one(items, c, rules):
    """The shot of the same beat that already answers the request for another video in the place of `c`, or None.

    It is the one of the link that the person gave, or one that they approved after they asked."""
    link, asked = c["review"].get("suggestion"), c["review"].get("at") or ""
    for other in items:
        if other is c or other.get("shot") != c.get("shot") or _next_step(other, rules) == "change-request":
            continue
        if STAGE_TESTS["rejected"](other) or _refused_by_rules(other, rules):
            continue
        chosen = c.get("shot") and approval_in_force(other) and (other["approval"].get("at") or "") > asked
        if chosen or (link and same_video(other, link)):
            return other
    return None


def _uninspected(items, rules=None):
    """Candidates with no known duration and no preview yet, with a public URL to analyze.

    They go to `inspect` before `preview`: without a duration, any `--start/--end` is a guess, and it costs a request
    to the source. A photo is left out, because it has no duration or range to find out. So is a source that already
    answered without a duration (`media.inspected`): to ask again changes nothing.
    """
    return [
        c
        for c in _at_step(items, "preview", rules)
        if not (c.get("media") or {}).get("duration_s")
        and not (c.get("media") or {}).get("inspected")
        and (c.get("media") or {}).get("kind") != "image"
        and c.get("source_url")
        and not _has_preview(c)
        # A source with no file for the preview: `inspect` is refused before the plugin runs.
        and not _only_a_reference(c)
    ]


def _only_a_reference(c):
    """Is the preview of this shot `--reference-only`, never with media?

    The source delivers the file only in `fetch` (plugin route `stage="fetch"`) or never (view only), or a still
    reference without a range was all that the source gave: the same reference takes the range that is missing.
    A video of the person is on this computer, so its preview can always move.
    """
    from .acquisition import fetch_only

    still = c.get("state") == "reference_only" and _has_preview(c) and c.get("provider") != "local"
    return fetch_only(c) or not _gives_a_file(c) or still


def _reference_only(items, rules=None):
    """Ids of the shots at the `preview` step whose preview is `--reference-only`."""
    return [c["id"] for c in _at_step(items, "preview", rules) if _only_a_reference(c)]


# How many seconds a ready `preview` command shows when nobody has chosen a range yet.
FIRST_LOOK_S = 5


def _preview_range(c):
    """`(start, end)` of a ready `preview` command: the range already chosen, or the first seconds of the video.

    Never past the end of a short video, nor over the limit of the preview: the command would be refused.
    """
    from .config import settings

    segment = c.get("segment") or {}
    if segment.get("start_s") is not None:
        return segment["start_s"], segment["end_s"]
    duration = (c.get("media") or {}).get("duration_s")
    end = min(FIRST_LOOK_S, settings()["max_seconds"])
    if isinstance(duration, (int, float)) and duration > 0:
        end = min(end, duration)
    return 0, round(end, 3)


def serve_state(project):
    """`serve.running` of the report: it never creates or cleans anything in the project."""
    from getbrolls.serve import state

    try:
        return state(project)
    except OSError as exc:
        return {"running": False, "error": str(exc)}


def deliver_report(ledger, rules, dry_run=False):
    """Build `entrega/` again and answer with the human summary first, like the other commands."""
    from getbrolls.delivery import build_delivery

    # The sentence is only worked out after the materialization (`build_delivery` calls this
    # callable at the end); otherwise the index would say to run the command that just ran.
    report = build_delivery(
        ledger.root.parent,
        dry_run=dry_run,
        ledger=ledger,
        for_human=lambda: _delivery_next(ledger, rules),
        rules=rules,
    )
    # A real run raises before returning when any file is in conflict; only the dry
    # run comes back with `conflicts`, which the log line and the summary count.
    conflicts = len(report.get("conflicts", []))
    logs.event(
        _log,
        logging.INFO,
        "deliver",
        delivered=len(report["items"]),
        skipped=len(report["skipped"]),
        conflicts=conflicts,
        dry_run=bool(dry_run),
    )
    verb = "Would organize" if dry_run else "Organized"
    beats = len({item["beat"] for item in report["items"]})
    line = (
        f"{verb} {_count(len(report['items']), 'clip', 'clips')} in "
        + _count(beats, "folder", "folders")
        + f" inside {labels.shown(report['delivery'])}."
    )
    if report["removed"]:
        orphans = _count(len(report["removed"]), "orphan link", "orphan links")
        line += f" Would remove {orphans}." if dry_run else f" {orphans} removed."
    if report["kept"]:
        line += " What you created there was left untouched: " + ", ".join(report["kept"]) + "."
    if conflicts:
        line += (
            " "
            + _count(conflicts, "conflict would make", "conflicts would make")
            + " the real delivery fail (see `conflicts`)."
        )
    # The same ladder as `status` and `brief`: the person hears the same sentence in any command.
    return {"summary": {"line": line, "next": _flow_next(ledger, rules)}, **report}


def _delivery_next(ledger, rules):
    """The "Next step" of `entrega/README.md`, which is not the same as the one in the conversation.

    With a delivery ready and a preview without a decision, the normal ladder would say to start
    the Storyboard. But whoever reads that README is in the folder of files, not in the
    conversation, and the server may not even be up. Here the text says what is ready and
    what was left pending, without promising anything that this file cannot fulfill.
    """
    items = ledger.data["items"]
    late = {c["id"] for c in _undelivered(ledger, _retired_shots(ledger.root.parent))}
    delivered = sum(1 for c in items if (c.get("delivery") or {}).get("method") and c["id"] not in late)
    asked = sum(1 for c in items if change_asked(c))
    pending = sum(1 for c in items if STAGE_TESTS["pending"](c) and not change_asked(c))
    if delivered and (pending or asked):
        return (
            f"The delivery is ready ({_count(delivered, 'clip', 'clips')})."
            + (
                f" The project has {_count(pending, 'preview', 'previews')} without a decision: decide or reject."
                if pending
                else ""
            )
            + (
                f" {_count(asked, 'shot has', 'shots have')} a change that you asked for, still to be made."
                if asked
                else ""
            )
        )
    return _flow_next(ledger, rules)


def _broken_clip(ledger, held=()):
    """First clip that `fetch` has to bring back, `{id, file, state}`: `missing`, `changed` after `verify` said so, or
    `another`, a photo as it was collected that is not the approved one.

    A clip still marked as verified is only looked for on disk; the bytes are read only for the ones that did not
    pass, so `status` stays quick. A clip whose original file is back gives nothing: the step is `verify`. `held` has
    the ids of the shots that `fetch` would refuse (`_stopped_shots`, `_lost_copies`).
    """
    project = ledger.root.parent
    for c in ledger.data["items"]:
        if c["id"] not in held and _lost_clip(project, c):
            output = c["output"]
            state = layout.clip_state(project, output, compare=not output.get("verified"))
            state = "another" if state == "intact" else state
            return {"id": c["id"], "file": layout.clip_shown(project, output["path"]), "state": state}
    return None


def _lost_clip(project, c):
    """Was the clip of this approved shot collected, and is it no longer in the project as it was approved?"""
    return approval_in_force(c) and STAGE_TESTS["permitted"](c) and clip_lost(project, c)


def _stopped_shots(ledger, rules, lost):
    """Approved shots that no command can take further: what is missing in them is an answer of the person.

    `lost`: the shots whose file is gone, and why (`shot_source.Sources`)."""
    project = ledger.root.parent
    rows = []
    for c in ledger.data["items"]:
        blocked = _next_step(c, rules) == "stopped" or (_refused_by_rules(c, rules) and _lost_clip(project, c))
        reason = lost.get(c["id"])
        if blocked:
            reason = "rules" if _refused_by_rules(c, rules) else "view_only"
        if reason and reason != "copy_missing":
            file = PurePath(c.get("local_path") or "").name
            rows.append({"id": c["id"], "title": shown_title(c), "shot": c.get("shot"), "reason": reason, "file": file})
    return rows


def _lost_copies(ledger, lost, stopped):
    """The shots whose working copy is gone: `preview` brings it from the source again, and then `fetch` runs."""
    named = {row["id"] for row in stopped}
    items = [c for c in ledger.data["items"] if lost.get(c["id"]) == "copy_missing" and c["id"] not in named]
    return [_named_preview(c) for c in items]


def _named_preview(c):
    """`_to_preview` with what the text says of the shot, and the limit that its range needs when it is a longer one."""
    row = {**_to_preview(c), "title": shown_title(c), "shot": c.get("shot")}
    return {**row, "limit_s": limit_to_raise(row)}


def _newer_version(items, rules, stopped, now):
    """What the file of a changed original has `now`, when nobody has seen it yet: the person decides after that."""
    changed = {row["id"] for row in stopped if row["reason"] == "original_changed"}
    files = {(c["local_path"], now[c["id"]]) for c in items if c["id"] in changed}
    newer = [c for c in _at_step(items, "preview", rules) if (c.get("local_path"), c.get("local_sha256")) in files]
    return _named_preview(newer[-1]) if newer else None


def _beats_to_decide(items, brief, rules=None):
    """`(ids, shots)`: the beats of BRIEF.md with no approved shot, and their candidates that still have no preview.

    Only when another shot is approved: until then every candidate waits in the same way. A candidate without a preview
    is a draft while its beat has a shot; here, it is all that the beat has.
    """
    chosen = {c.get("shot") for c in items if approval_in_force(c)}
    beats = [ident for ident in (brief or {}).get("beat_queries") or {} if chosen and ident not in chosen]
    return beats, [c for c in _at_step(items, "preview", rules) if c.get("shot") in beats]


def _preview_shot(items, rules=None):
    """The shot that the `preview` step names, or None."""
    return next(iter(_at_step(items, "preview", rules)), None)


def _preview_is_image(items, rules=None):
    """Is the item that the `preview` step names a photo? Then the command goes without a range."""
    chosen = _preview_shot(items, rules)
    return chosen is not None and (chosen.get("media") or {}).get("kind") == "image"


def _undelivered(ledger, retired=frozenset()):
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
        if STAGE_TESTS["verified"](c) and not (retired and c.get("shot") in retired) and not _lost_clip(project, c)
    ]
    known = Pristine(_project_clips(project))
    return [c for c in waiting if not _delivered_now(project, c, known)]


def _outdated(ledger, retired=frozenset()):
    """How many clips of `entrega/` are of a rejected shot, or of a beat that left the script: `deliver` removes them.

    Only while the file is still a clip of the project: one that the person edited stays there, whatever they decide.
    """
    project = ledger.root.parent
    left = [c for c in ledger.data["items"] if STAGE_TESTS["rejected"](c) or (retired and c.get("shot") in retired)]
    known = Pristine(_project_clips(project))
    files = [_delivered_file(project, c.get("delivery") or {}) for c in left]
    return sum(1 for path in files if path and _paths.strict_lexists(path) and known(path))


def _delivery_stopped(ledger, rules=None):
    """What makes `deliver` fail now, in its own words, or None: it would say the same until somebody changes it.

    A dry run looks at the folder and writes nothing: a file of the person in the way, or `entrega/` as a link.
    `deliver` itself asks this for its index before it writes the manifest: the records in memory are what counts.
    """
    from .delivery import build_delivery

    project = ledger.root.parent
    try:
        with logs.handled():
            planned = build_delivery(project, dry_run=True, ledger=ledger, rules=rules)
            return " ".join(planned.get("conflicts") or []) or None
    except ValueError as exc:
        return labels.message_of(exc, project=project)
    except OSError:
        # A folder that cannot be read may open in a minute: `deliver` says it when it runs.
        return None


def _delivery_state(ledger, retired, rules):
    """What `deliver` has to do, and what stops it; the folder is only looked at when there is something to do."""
    undelivered, outdated = len(_undelivered(ledger, retired)), _outdated(ledger, retired)
    stopped = _delivery_stopped(ledger, rules) if undelivered or outdated else None
    return {"undelivered": undelivered, "outdated": outdated, "delivery_stopped": stopped}


def _project_clips(project):
    """Every file of the clip folders, of any revision; the disk is read only when somebody asks for one."""
    for root in layout.clip_roots(project):
        if _paths.strict_is_dir(root):
            yield from root.iterdir()


def _delivered_now(project, c, known):
    """Is the clip that this shot has now the one that its delivery record speaks of?

    The record says so by itself when it holds the sha256 of the clip that went in. One of an earlier version has
    only the path, so the file answers: a clip of an older range (`known`, the clips of the project) is not the
    delivery. A file that is no clip of the project is the person's edit, and it stays as the delivery: `deliver`
    never writes over it.
    """
    record, output = c.get("delivery") or {}, c["output"]
    path = _delivered_file(project, record)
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


def _delivered_file(project, record):
    """The media file of a delivery record; None without a finished one, or with a path outside `entrega/`."""
    from .delivery import DELIVERY_DIR

    path = record.get("path") if record.get("method") else None
    if not isinstance(path, str) or "\\" in path:
        return None
    parts = PurePosixPath(path).parts
    return project.joinpath(*parts) if parts[:1] == (DELIVERY_DIR,) and ".." not in parts else None


def _retired_shots(project):
    from getbrolls.brief import retired_beat_ids

    return retired_beat_ids(project)


_UNSET = object()


def _live_board_url(project):
    """URL of the Storyboard when the server of this session answers; otherwise None.

    Read only: `serve.read_pid` reads the file and `serve.state` confirms the identity
    with a ping. Without `.serve.pid` there is no query at all, and without a server up
    we do not make up a port, because `serve --background` uses any free port when the
    default one is busy.
    """
    from . import serve

    try:
        if not serve.read_pid(project):
            return None
        info = serve.state(project)
    except (OSError, ValueError):
        return None
    if not info.get("running"):
        return None
    urls = [u for u in (info.get("urls") or []) if isinstance(u, str) and u.endswith("review.html")]
    for url in urls:
        if "127.0.0.1" in url:
            return url
    if urls:
        return urls[0]
    port = info.get("port")
    return f"http://127.0.0.1:{port}/review.html" if port else None


def _ladder_counts(items, rules, requests):
    """Totals per stage, with the approvals that hold and the decisions that can really be taken now."""
    counts = {key: sum(1 for c in items if test(c)) for key, test in STAGE_TESTS.items()}
    counts["approved"] = sum(1 for c in items if approval_in_force(c))
    counts["pending"] = len(_at_step(items, "approve", rules)) + sum(1 for row in requests if row["preview"])
    return counts


def _lacking_steps(items, rules, held):
    """How many approved shots wait for each step; one of `held` waits for something else first."""
    free = [c for c in items if c["id"] not in held]
    return {step: len(_at_step(free, step, rules)) for step in ("permit", "fetch", "verify")}


def _review_page(ledger):
    """Whether the Storyboard was generated, and its address: only a page that exists has a server to ask."""
    there = _paths.strict_is_file(ledger.root / "review.html")
    return {"review_page": there, "board_url": _live_board_url(ledger.root.parent) if there else None}


def _turn(project, c, rules):
    """The step whose command may come out with the id of this shot; `clip` when `fetch` has to bring its clip back."""
    if _refused_by_rules(c, rules):
        return None
    return "clip" if _lost_clip(project, c) else _next_step(c, rules)


def _held_shots(ledger, rules):
    """`(ids, items, keys of the state)`: the approved shots that `fetch` cannot collect as they are, and the items
    without the drafts that `preview` would refuse, because their file has another version now."""
    items, sources = ledger.data["items"], read_sources(ledger, lambda c: _turn(ledger.root.parent, c, rules))
    stopped = _stopped_shots(ledger, rules, sources.lost)
    copies = _lost_copies(ledger, sources.lost, stopped)
    held = {row["id"] for row in (*stopped, *copies)}
    state = {
        "broken_clip": _broken_clip(ledger, held),
        "stopped": stopped,
        "newer_version": _newer_version(items, rules, stopped, sources.now),
        "lost_copy": copies[0] if copies else None,
    }
    return held, [c for c in items if c["id"] not in sources.older], state


def _drafts_state(drafts, rules, brief):
    """What `inspect` and `preview` need to know of the shots that nobody has seen yet."""
    from .acquisition import fetch_only

    uninspected = _uninspected(drafts, rules)
    preview = _preview_shot(drafts, rules)
    return {
        "duration_unknown": len(uninspected),
        "inspect_candidate": uninspected[0]["id"] if uninspected else None,
        "inspect_query": _inspect_query(uninspected, brief),
        "preview_image": _preview_is_image(drafts, rules),
        "preview_range": _preview_range(preview) if preview else None,
        "preview_still": bool(preview) and _only_a_reference(preview) and not fetch_only(preview),
    }


def _flow_state(ledger, rules, format_pending=0, brief=_UNSET, rules_error=None):
    """State that the `guidance` ladder reads: the same reading in status, brief and deliver."""
    items = ledger.data["items"]
    held, current, held_state = _held_shots(ledger, rules)
    retired = _retired_shots(ledger.root.parent)
    requests = _requests_to_answer(items, retired, rules)
    brief_value = brief_state(ledger.root.parent, rules, items, ledger.data) if brief is _UNSET else brief
    open_beats, unseen = _beats_to_decide(current, brief_value, rules)
    # What `inspect` and `preview` look at: the drafts of a beat that already has its shot come last.
    drafts = unseen or current
    return {
        "project": str(ledger.root.parent),
        "rules_error": rules_error,
        "counts": _ladder_counts(items, rules, requests),
        # How many approved shots wait for each step: never the difference between two totals.
        "lacking": _lacking_steps(items, rules, held),
        "format_pending": format_pending,
        "approvals_lost": sum(1 for c in items if STAGE_TESTS["approved"](c) and _format_pending(c, rules)),
        "brief": brief_value,
        **_review_page(ledger),
        "rights_mode": _rights_mode(rules),
        # One id per step: the ready command never names an item from another stage.
        "candidates": _step_candidates(items, rules, drafts, held),
        "open_beats": open_beats,
        "unseen_beats": sorted({c["shot"] for c in unseen}),
        **_drafts_state(drafts, rules, brief_value),
        "reference_only": _reference_only(current, rules),
        **_delivery_state(ledger, retired, rules),
        **held_state,
        "pending_preview": len(_at_step(current, "preview", rules)),
        "change_requests": requests,
    }


def _inspect_query(uninspected, brief):
    """Ready `--query` for the `inspect` of the step: the narration (or the target) of the beat of the candidate.

    Without a beat in the brief, or with the example text of the template, the place stays in UPPERCASE for whoever
    knows the line to fill in.
    """
    first = next(iter(uninspected), None)
    queries = (brief or {}).get("beat_queries") or {}
    return queries.get((first or {}).get("shot")) or None


def _flow_next(ledger, rules):
    """The single sentence to pass on to the person, without paraphrasing."""
    try:
        return next_action(_flow_state(ledger, rules))["for_human"]
    except (ValueError, OSError, KeyError):
        return None


class _StatusContext:  # pylint: disable=too-few-public-methods
    # Simple container of derived state, not an object with behavior.
    """State derived from `status`, shared between the spoken summary and the list of items."""

    def __init__(  # noqa: PLR0913, PLR0917 -- pylint: disable=too-many-arguments,too-many-positional-arguments
        self, ledger, rules, items, counts, format_pending, listing, pending_format
    ):
        self.ledger = ledger
        self.rules = rules
        self.items = items
        self.counts = counts
        self.format_pending = format_pending
        self.listing = listing
        self.pending_format = pending_format


def _status_summary(ctx, queue, review_page, brief, rules_error):
    """Build the `summary` block: spoken line, next step and count of the brief."""
    ledger, rules, counts, format_pending = ctx.ledger, ctx.rules, ctx.counts, ctx.format_pending
    line = _status_line({"counts": counts})
    if brief and brief.get("roteiro_no_broll"):
        line += f" No active beats: {ROTEIRO_NO_BROLL}."
    asked = [c["id"] for c in ctx.items if change_asked(c)]
    if asked:
        line += (
            f" The person already asked for a change in {_count(len(asked), 'shot', 'shots')} "
            f"(see `change_requests`): {', '.join(asked)}."
        )
    if ledger.recovered:
        line += " There is an interrupted write in this project; the next command that writes will finish it."
    if queue and queue.get("error"):
        # queue.hint returned {"error": ...} (invalid queue.json/OSError): it stays in the summary.
        line += f" The queue is not available: {queue['error']}"
    elif queue and queue.get("line"):
        # One line of the social queue, read without writing: counts and the next allowed time.
        line += " " + queue["line"]
    state = _flow_state(
        ledger,
        rules,
        format_pending=format_pending,
        brief=brief,
        rules_error=rules_error,
    )
    do = next_action(state)
    # Verdict first, as in doctor: the full JSON is still right below.
    return {
        "line": line,
        "stages": [
            {"stage": plural, "count": counts[key], "items": ctx.listing[key]} for key, _, plural in STATUS_STAGES
        ],
        # The same step as `do`, in the text for the agent: the two keys never
        # name different steps.
        "next": summary_next(do, state),
        # Additive: `line/stages/next` stay the same; `do` brings the same step already as a
        # ready command and `brief` says how many beats still have no footage.
        "do": do,
        # The same warning as in `review`: the page exists but has nothing to review.
        "warnings": ([EMPTY_STORYBOARD] if _paths.strict_is_file(review_page) and not counts["previews"] else []),
        # `None` while there is no valid brief to count (missing or not valid).
        "brief": (
            None
            if brief is None or brief.get("error")
            else {
                "beats": brief["beats"],
                "covered": brief["covered"],
                "missing": len(brief["missing"]),
                # Beats that wait for a fact from the person: neither covered nor to be searched.
                "blocked": len(brief.get("blocked") or []),
            }
        ),
    }


def _board_rejection(c):
    """The comment that the person wrote in the Storyboard when they rejected the shot there."""
    review = shown_review(c)
    return review.get("comment") or None if review["state"] == "rejected" else None


def _status_items(ctx):
    """Short list of items for `status`: only the fields that the person decides from."""
    return [
        {
            "id": c["id"],
            "title": shown_title(c),
            "provider": c.get("provider"),
            "source_url": c.get("source_url"),
            "state": c.get("state"),
            "segment": c.get("segment"),
            "approval": (c.get("approval") or {}).get("status"),
            # Why this one is out: whoever reads the list does not need to open the manifest.
            "rejection_reason": (c.get("rejection") or {}).get("reason") or _board_rejection(c),
            "rights": (c.get("rights") or {}).get("status"),
            "preview": _has_preview(c),
            "format_pending": ctx.pending_format[c["id"]],
            "output": (c.get("output") or {}).get("path"),
        }
        for c in ctx.items
    ]


def _status_layout(project):
    """`{version, source, problem}` of the layout of the project; read only."""
    found = layout.info(project)
    return {"version": found.version, "source": found.source, "problem": found.problem}


def status_report(ledger, rules=None, rules_error=None, queue=None):
    """Where the project is, by stage. Read only: it writes nothing."""
    items = ledger.data["items"]
    listing = {key: [c["id"] for c in items if STAGE_TESTS[key](c)] for key, _, _ in STATUS_STAGES}
    counts = {key: len(listing[key]) for key, _, _ in STATUS_STAGES}
    pending_format = {c["id"]: _format_pending(c, rules) for c in items}
    format_pending = sum(1 for value in pending_format.values() if value)
    ctx = _StatusContext(ledger, rules, items, counts, format_pending, listing, pending_format)
    remembered, references_error = status_references(ledger.root)
    review_page = ledger.root / "review.html"
    brief = brief_state(ledger.root.parent, rules, items, ledger.data)
    app_log = ledger.root / "getbrolls.log"
    return {
        "summary": _status_summary(ctx, queue, review_page, brief, rules_error),
        "project": str(ledger.root),
        "counts": counts,
        "stages": listing,
        "change_requests": _change_requests(items),
        # Additive, next to "review_page": where getbrolls.log is, if it exists.
        # lenient: pointer to the log; logs.log_path is a never-raise view
        "log": str(app_log) if app_log.is_file() else None,
        "items": _status_items(ctx),
        "format_pending": format_pending,
        # Read only: it reads the PID file and asks the system whether the process is alive.
        "serve": serve_state(ledger.root.parent),
        "layout": _status_layout(ledger.root.parent),
        "rules_error": rules_error,
        "references": remembered,
        "references_error": references_error,
        "queue": queue,
        "review_page": str(review_page) if _paths.strict_is_file(review_page) else None,
        "journal": {
            **status_journal(ledger.root),
            "recovered_write": "pending" if ledger.recovered else False,
        },
    }
