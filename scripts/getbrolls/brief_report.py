"""Report of the `brief` command: validation of BRIEF.md and the list of beats with the next command for each one."""

from pathlib import Path

from .empty_searches import tried_searches
from .guidance import blocked_beats_question, next_action
from .ledger import Ledger
from .status_report import (
    _flow_state,
    _format_pending,
    _roteiro_flags,
    blocked_entries,
    missing_beat_entry,
    retired_beat_message,
    roteiro_sync_needed,
)
from .summaries import (
    ROTEIRO_DRIFT_PROBLEM,
    ROTEIRO_NO_BROLL,
    ROTEIRO_NO_BROLL_NEXT,
    ROTEIRO_SYNC_NEXT,
    ROTEIRO_SYNC_PROBLEM,
    _count,
)


class _BriefContext:
    # pylint: disable=too-few-public-methods,too-many-arguments,too-many-positional-arguments
    # pylint: disable=too-many-instance-attributes
    # A simple state container, not an object with behavior.
    """State of BRIEF.md already loaded and validated, shared by the two routes of `brief`."""

    def __init__(  # noqa: PLR0913, PLR0917
        self, data, conflicts, problems, path, stalled, rules, awaiting_sync, no_broll, sync_problem, rules_error
    ):
        self.data = data
        self.conflicts = conflicts
        self.problems = problems
        self.path = path
        self.stalled = stalled
        self.rules = rules
        self.awaiting_sync = awaiting_sync
        self.no_broll = no_broll
        self.sync_problem = sync_problem
        self.rules_error = rules_error


def _load_brief_rules(args):
    """Read RULES.md for the brief; return (rules, error message or None)."""
    from getbrolls.rules import load_rules

    try:
        return load_rules(args.project), None
    except (ValueError, OSError) as exc:
        return None, str(exc)


def _brief_sync_flags(project, beats):
    """State of the sync with ROTEIRO.md: waiting, with no active beat, and the text of the problem."""
    # Only with a getbrolls ROTEIRO.md: out of sync, the beats come from the sync of the script;
    # in sync and with no active beat, the script simply asks for no B-roll.
    sync_needed = roteiro_sync_needed(project, beats)
    awaiting_sync = bool(sync_needed)
    no_broll = sync_needed is False and not beats
    sync_problem = ROTEIRO_SYNC_PROBLEM if not beats else ROTEIRO_DRIFT_PROBLEM
    return awaiting_sync, no_broll, sync_problem


def _load_brief_context(args):
    """Load and validate BRIEF.md; build the list of problems that both routes of `brief` share."""
    from getbrolls.brief import brief_path, load_brief, template_leftovers, validate_brief

    rules, rules_error = _load_brief_rules(args)
    data, conflicts = validate_brief(load_brief(args.project), rules, project=args.project)
    problems = list(conflicts)
    if rules_error:
        problems.append(f"RULES.md could not be read, so the format was not checked: {rules_error}")
    path = str(brief_path(args.project))
    # Blocked beats count in both routes: `--validate` said "You can search" for a
    # brief with all six beats waiting for a fact from the person.
    stalled = blocked_entries(data["beats"])
    problems += [f'The beat "{entry["id"]}" is blocked, waiting for you: {entry["reason"]}' for entry in stalled]
    # An untouched template passes the format validation, but it is not a finished brief.
    problems += template_leftovers(data)
    awaiting_sync, no_broll, sync_problem = _brief_sync_flags(args.project, data["beats"])
    if awaiting_sync:
        problems.append(sync_problem)
    return _BriefContext(
        data, conflicts, problems, path, stalled, rules, awaiting_sync, no_broll, sync_problem, rules_error
    )


def _brief_validate_report(ctx):
    """Answer of `brief --validate`: only the verdict and the points to resolve, with no commands."""
    from getbrolls.brief import provider_warnings

    data, problems, stalled = ctx.data, ctx.problems, ctx.stalled
    beat_count = _count(len(data["beats"]), "beat", "beats")
    # A valid brief that only waits for the sync: that is not a "point" to resolve in the brief.
    only_sync = ctx.awaiting_sync and problems == [ctx.sync_problem]
    title = data["video"]["title"]
    return {
        "summary": {
            # "valid" only when nothing is left for the person to resolve: a format
            # conflict or an unreadable RULES.md is not a brief that is ready to search.
            "line": (
                (
                    f'The brief for "{title}" is valid, but still has no beats: they come from ROTEIRO.md.'
                    if not data["beats"]
                    else f'The brief for "{title}" is valid, with {beat_count}, but ROTEIRO.md changed '
                    "after the last sync."
                )
                if only_sync
                else f'Read the brief for "{title}", with {beat_count}, but '
                + _count(len(problems), "point", "points")
                + " must be resolved before you search."
                if problems
                else f'The brief for "{title}" is valid, with no active beats: {ROTEIRO_NO_BROLL}.'
                if ctx.no_broll
                else f'The brief for "{title}" is valid: {beat_count}.'
            ),
            "problems": problems,
            "next": (
                # The same sentence that `status.summary.do` would give: a blocked beat is
                # a question for the person, and neither command can say
                # "You can search" until the person answers.
                blocked_beats_question(stalled)
                if stalled
                else ROTEIRO_SYNC_NEXT
                if only_sync
                else "Resolve the points above and run `brief --validate --project PROJECT` again."
                if problems
                else ROTEIRO_NO_BROLL_NEXT
                if ctx.no_broll
                else "You can search: `brief --project PROJECT` shows the command to run for each beat."
            ),
        },
        "brief": ctx.path,
        "valid": True,
        "beats": len(data["beats"]),
        "conflicts": ctx.conflicts,
        # Environment, not content: the brief is still valid without the key of the provider.
        "warnings": provider_warnings(data["beats"]),
    }


def _brief_select_beats(ctx, args):
    """Filter to the beat asked for with --beat, or refuse if it does not exist or is retired."""
    from getbrolls.brief import retired_beat_ids

    beats = ctx.data["beats"]
    beat_id = getattr(args, "beat", None)
    if not beat_id:
        return beats
    chosen = [b for b in beats if b["id"] == beat_id]
    if chosen:
        return chosen
    if beat_id in retired_beat_ids(args.project):
        # A retired beat has no search command: the sentence says why and lists the active ones.
        raise ValueError(
            retired_beat_message(beat_id) + " The active ids are: " + ", ".join(b["id"] for b in beats) + "."
        )
    raise ValueError(
        f'BRIEF.md does not have the beat "{beat_id}". The available ids are: '
        + ", ".join(b["id"] for b in beats)
        + "."
    )


def _brief_listed_beats(args, beats, manifest):
    """Each beat with its ready command and the candidates already recorded; it skips the retired ones."""
    from getbrolls.brief import beat_commands, beat_progress

    progress = beat_progress(beats, manifest["items"])
    return [
        {
            "id": b["id"],
            "resolved": b["resolved"],
            "commands": beat_commands(args.project, b["resolved"], tried=tried_searches(manifest, b["id"])),
            "candidates": progress[b["id"]],
        }
        for b in beats
        # Not in `progress` = a retired beat: neither listed nor a search step.
        if b["id"] in progress
    ]


def _brief_coverage(ctx, args, manifest):
    """Beats with a candidate, blocked or missing; it adds the missing ones to `ctx.problems`."""
    beats = _brief_select_beats(ctx, args)
    listed = _brief_listed_beats(args, beats, manifest)
    # A blocked beat waits for a fact from the person: it is not "no recorded candidate yet". The list
    # already went into `problems` earlier, together with the one of the `--validate` route.
    blocked = [entry for entry in ctx.stalled if entry["id"] in {b["id"] for b in listed}]
    stuck = {entry["id"] for entry in blocked}
    missing = [entry for entry in listed if entry["id"] not in stuck and not entry["candidates"]]
    covered = len(listed) - len(missing) - len(blocked)
    ctx.problems += [f'The beat "{entry["id"]}" has no recorded candidate yet.' for entry in missing]
    return {"listed": listed, "covered": covered, "missing": missing, "blocked": blocked}


def _brief_next_action_state(ctx, args, ledger, coverage):
    """The same `state` as `status` (`_flow_state`), with the block of beats of this `brief`.

    Building a separate `state` left out what only `_flow_state` reads (what is still to be
    delivered, which shots still need a preview, the pending format, the review of the script):
    `brief` said "All done" while `status` told the person to run `deliver`.
    """
    from getbrolls.brief import search_plan, template_leftovers

    manifest = ledger.data
    beats = ctx.data["beats"]
    block = {
        "beats": len(coverage["listed"]),
        "covered": coverage["covered"],
        "missing": [
            missing_beat_entry(
                entry["id"],
                entry["resolved"],
                entry["commands"],
                search_plan(entry["resolved"], tried_searches(manifest, entry["id"])),
            )
            for entry in coverage["missing"]
        ],
        "blocked": coverage["blocked"],
        "conflicts": ctx.conflicts,
        "template": template_leftovers(ctx.data),
        # The same signals of the script that `status` reads (sync, starter text, review).
        **_roteiro_flags(roteiro_sync_needed(args.project, beats), beats, args.project),
    }
    items = manifest["items"]
    format_pending = sum(1 for c in items if _format_pending(c, ctx.rules))
    return _flow_state(ledger, ctx.rules, format_pending=format_pending, brief=block, rules_error=ctx.rules_error)


def _brief_full_report(ctx, args):
    """Full answer of `brief`: beats with a ready command, the coverage and the next step."""
    # Read-only: without `brolls/`, the manifest is empty and nothing is created.
    ledger = Ledger(Path(args.project).expanduser(), recover=False)
    manifest = ledger.data
    coverage = _brief_coverage(ctx, args, manifest)
    listed, covered, missing, blocked = (
        coverage["listed"],
        coverage["covered"],
        coverage["missing"],
        coverage["blocked"],
    )
    data = ctx.data
    state = _brief_next_action_state(ctx, args, ledger, coverage)
    return {
        "summary": {
            "line": f'Brief for "{data["video"]["title"]}": '
            + _count(len(listed), "beat", "beats")
            + f", {covered} with a candidate and {len(missing)} without"
            + (f", {len(blocked)} blocked, waiting for you." if blocked else ".")
            + (f" No active beats: {ROTEIRO_NO_BROLL}." if ctx.no_broll else ""),
            "problems": ctx.problems,
            # The same ladder as `status`: the person hears the same sentence in both commands.
            "next": next_action(state)["for_human"],
        },
        "brief": ctx.path,
        "video": data["video"],
        "rights": data["rights"],
        "defaults": data["defaults"],
        "beats": listed,
        "coverage": {
            "beats": len(listed),
            "covered": covered,
            "missing": len(missing),
            "blocked": len(blocked),
        },
        "conflicts": ctx.conflicts,
    }


def brief_report(args):
    """Beats of the video with the defaults applied, a ready command and what was already recorded.

    Read-only, like `status`: it does not create the project tree or write to the ledger.
    """
    ctx = _load_brief_context(args)
    if getattr(args, "validate", False):
        return _brief_validate_report(ctx)
    return _brief_full_report(ctx, args)
