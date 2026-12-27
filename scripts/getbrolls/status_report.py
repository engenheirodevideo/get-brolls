"""State of the flow of a project: `status`, `deliver`, the state of the `brief` and what comes next."""

import logging

from . import _paths, json_read, labels, layout, logs
from .guidance import next_action
from .models import change_asked, now, shown_review
from .summaries import (
    EMPTY_STORYBOARD,
    ROTEIRO_NO_BROLL,
    STAGE_TESTS,
    STATUS_STAGES,
    _count,
    _has_preview,
    _stage_status,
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


# Limit of the record of empty searches: it is memory for guidance, not history.
MAX_EMPTY_SEARCHES = 500


def _empty_log(data):
    """`empty_searches` of the manifest, only with readable entries; garbage becomes an empty list."""
    log = (data or {}).get("empty_searches") if isinstance(data, dict) else None
    if not isinstance(log, list):
        return []
    return [e for e in log if isinstance(e, dict)]


def record_empty_searches(ledger, shot, empty):
    """Keep in the manifest that `search --shot` came back empty in this source, with this query.

    This is what takes the `brief-search` step out of the loop: without the record, the ladder
    suggested the same source and the same query forever, and never tried the next allowed one.
    An unreadable record (edited by hand) is made again; it never breaks the search.
    """
    log = _empty_log(ledger.data)
    for provider, query in empty:
        entry = {"shot": shot, "provider": provider, "query": query}
        if not any({k: e.get(k) for k in entry} == entry for e in log):
            log.append({**entry, "at": now()})
    ledger.data["empty_searches"] = log[-MAX_EMPTY_SEARCHES:]
    ledger.save("search-empty")


def tried_searches(data, shot):
    """Pairs (source, query) in which the search for this beat already came back empty."""
    return {
        (e.get("provider"), e.get("query"))
        for e in _empty_log(data)
        if e.get("shot") == shot and isinstance(e.get("provider"), str) and isinstance(e.get("query"), str)
    }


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


# Step → (does the item still lack this stage?, has it passed the stage that must come before?).
_PENDING_STAGES = (
    (lambda c: not STAGE_TESTS["previews"](c), lambda _c: True),
    (lambda c: not STAGE_TESTS["permitted"](c), STAGE_TESTS["approved"]),
    (lambda c: not STAGE_TESTS["delivered"](c), STAGE_TESTS["permitted"]),
)


def _pending_candidate(items):
    """First item that the next command would touch: the command comes out with a real id, not `ID`."""
    for pending, ready in _PENDING_STAGES:
        for c in items:
            if ready(c) and pending(c):
                return c["id"]
    return None


def _step_candidates(items):
    """One id per step, always of an item that really is at that stage.

    A single "next candidate" for the whole ladder named the first item in the order of the
    manifest, and in a project with a rejected one in front the `permit` step came out with
    the id of that rejected one: the command came ready and the CLI refused it right in front
    of the person. Each step filters by its own stage, and a rejected item does not go into
    any of them.
    """
    alive = [c for c in items if _stage_status(c, "approval") != "rejected"]

    def first(pool, test):
        return next((c["id"] for c in pool if test(c)), None)

    return {
        "inspect": first(_uninspected(items), lambda _c: True),
        "preview": first(_needs_preview(items), lambda _c: True),
        "approve": first(alive, lambda c: STAGE_TESTS["pending"](c) and not change_asked(c)),
        "permit": first(alive, lambda c: STAGE_TESTS["approved"](c) and not STAGE_TESTS["permitted"](c)),
        "fetch": first(alive, lambda c: STAGE_TESTS["permitted"](c) and not STAGE_TESTS["delivered"](c)),
        "verify": first(alive, lambda c: STAGE_TESTS["delivered"](c) and not STAGE_TESTS["verified"](c)),
    }


def _change_requests(items):
    """What the person asked for in the Storyboard and nobody answered yet: the shot, their words and their link."""
    return [
        {
            "id": c["id"],
            "title": c.get("title"),
            "shot": c.get("shot"),
            **{key: c["review"].get(key) for key in ("state", "comment", "suggestion", "by", "at")},
        }
        for c in items
        if change_asked(c)
    ]


def _requests_to_answer(items, retired):
    """`_change_requests` with what the command of the step needs to know about each shot."""
    from .acquisition import fetch_only

    by_id = {c["id"]: c for c in items}
    rows = []
    for row in _change_requests(items):
        c = by_id[row["id"]]
        rows.append(
            {
                **row,
                "start_s": c["segment"]["start_s"],
                "end_s": c["segment"]["end_s"],
                "image": (c.get("media") or {}).get("kind") == "image",
                "fetch_only": fetch_only(c),
                "preview": STAGE_TESTS["pending"](c),
                "retired": c.get("shot") in retired,
            }
        )
    return rows


def _uninspected(items):
    """Candidates with no known duration and no preview yet, with a public URL to analyze.

    This is what separates the `inspect` step from the `preview` step: without a duration, any
    `--start/--end` is a guess, and the guess costs a request to the source. A rejected item
    is left out: nobody spends a request to the source on a shot already discarded. A photo
    too: it has no duration or range to find out, and it goes straight to the still preview.
    """
    from .acquisition import fetch_only

    return [
        c
        for c in items
        if not (c.get("media") or {}).get("duration_s")
        and (c.get("media") or {}).get("kind") != "image"
        and c.get("source_url")
        and not _has_preview(c)
        and _stage_status(c, "approval") != "rejected"
        # A source that only delivers in `fetch`: `inspect` is refused before the plugin runs.
        and not fetch_only(c)
    ]


def _reference_only(items):
    """Ids of the items with no frame whose source delivers the file only in `fetch` (plugin
    route `stage="fetch"`): their preview is `--reference-only`, never with media."""
    from .acquisition import fetch_only

    return [c["id"] for c in _needs_preview(items) if fetch_only(c)]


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
    delivered = sum(1 for c in items if (c.get("delivery") or {}).get("path"))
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


def _broken_clip(ledger):
    """First clip that `fetch` has to bring back, `{id, file, state}`: `missing`, or `changed` after `verify` said so.

    A clip still marked as verified is only looked for on disk; the bytes are read only for the ones that did not
    pass, so `status` stays quick. A clip whose original file is back gives nothing: the step is `verify`.
    """
    project = ledger.root.parent
    for c in ledger.data["items"]:
        output = c.get("output") or {}
        if not (output.get("path") and STAGE_TESTS["approved"](c) and STAGE_TESTS["permitted"](c)):
            continue
        state = layout.clip_state(project, output, compare=not output.get("verified"))
        if state in ("missing", "changed"):
            return {"id": c["id"], "file": layout.clip_shown(project, output["path"]), "state": state}
    return None


def _preview_is_image(items):
    """Is the item that the `preview` step names a photo? Then the command goes without a range."""
    chosen = _step_candidates(items)["preview"]
    return any(c["id"] == chosen and (c.get("media") or {}).get("kind") == "image" for c in items)


def _needs_preview(items):
    """Items still in play and with no frame at all: a rejected item does not block the flow."""
    return [c for c in items if not _has_preview(c) and _stage_status(c, "approval") != "rejected"]


def _undelivered(items, retired=frozenset()):
    """Files already verified that have not appeared in `entrega/` yet, or that were collected again after it.

    A record without a `method` is from before the clip that is in the project now (`fetch` clears it).
    A clip that no approval covers as it is now waits for the decision first: `deliver` leaves it out.
    A clip of a retired beat (`retired`, ids from BRIEF.md) stays out of `entrega/` on
    purpose: to count it here would leave the flow asking for `deliver` forever.
    """
    return [
        c
        for c in items
        if STAGE_TESTS["verified"](c)
        and STAGE_TESTS["approved"](c)
        and not ((c.get("delivery") or {}).get("path") and (c.get("delivery") or {}).get("method"))
        and not (retired and c.get("shot") in retired)
    ]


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


def _flow_state(ledger, rules, counts=None, format_pending=0, brief=_UNSET):
    """State that the `guidance` ladder reads: the same reading in status, brief and deliver."""
    items = ledger.data["items"]
    review_page = _paths.strict_is_file(ledger.root / "review.html")
    brief_value = brief_state(ledger.root.parent, rules, items, ledger.data) if brief is _UNSET else brief
    return {
        "project": str(ledger.root.parent),
        "counts": counts or {key: sum(1 for c in items if test(c)) for key, test in STAGE_TESTS.items()},
        "format_pending": format_pending,
        "brief": brief_value,
        "review_page": review_page,
        # We only ask the server when there is a page for it to serve.
        "board_url": _live_board_url(ledger.root.parent) if review_page else None,
        "rights_mode": _rights_mode(rules),
        "candidate": _pending_candidate(items),
        # One id per step: the ready command never names an item from another stage.
        "candidates": _step_candidates(items),
        "duration_unknown": len(_uninspected(items)),
        "inspect_candidate": next((c["id"] for c in _uninspected(items)), None),
        "reference_only": _reference_only(items),
        "inspect_query": _inspect_query(items, brief_value),
        "undelivered": len(_undelivered(items, _retired_shots(ledger.root.parent))),
        "broken_clip": _broken_clip(ledger),
        "pending_preview": len(_needs_preview(items)),
        "preview_image": _preview_is_image(items),
        "change_requests": _requests_to_answer(items, _retired_shots(ledger.root.parent)),
    }


def _inspect_query(items, brief):
    """Ready `--query` for the `inspect` of the step: the narration (or the target) of the beat of the candidate.

    Without a beat in the brief, or with the example text of the template, the place stays in UPPERCASE for whoever
    knows the line to fill in.
    """
    first = next(iter(_uninspected(items)), None)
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


def _status_summary(ctx, queue, review_page, brief):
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
        counts=counts,
        format_pending=format_pending,
        brief=brief,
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
            "title": c.get("title"),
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
        "summary": _status_summary(ctx, queue, review_page, brief),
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
