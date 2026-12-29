"""Next human step: one step of the ladder becomes a ready-to-run command, with no guessing.

`status`, `brief` and `deliver` read the same ladder, so the person hears the
same sentence in any command. Nothing here writes: the function gets the state already read and
returns text and a command. When only the person has the value (the name of the person who approves,
the words they said, the real evidence), the command has a place in UPPERCASE for them to fill in.
"""

# pylint: disable=too-many-arguments,too-many-positional-arguments
# Legacy: occurrences that already existed in `_action` (body identical to the code before 2.6.0).

from . import _paths, labels
from .guidance_shots import (
    BROKEN_CLIP_TEXTS,
    copy_texts,
    deliver_texts,
    link_for_command,
    newer_texts,
    nothing_left_texts,
    request_how,
    same_footage,
    shot_name,
    stopped_texts,
)
from .runtime import one_line

# Steps with a command of their own, from the top of the ladder to the bottom.
STEPS = (
    "init-brief",
    "brief-invalid",
    "format",
    "search",
    "inspect",
    "preview",
    "approve",
    "serve-board",
    "import-review",
    "permit",
    "fetch",
    "verify",
    "deliver",
)

# One command per step. `command_for` puts every value in at once, each one already quoted: to replace a word of a
# ready command would also find that word inside a value, and open its quotes.
TEMPLATES = {
    "init-brief": "init-brief --project {project}",
    "brief-invalid": "brief --validate --project {project}",
    "format": "review --project {project}",
    # The same step when approvals would be lost: without the flag, the command stops and names them. The step is a
    # question to the person, and this is what runs after their yes.
    "format-confirmed": "review --project {project} --confirm-format-change",
    "search": "search --project {project} --query SEARCH_TERMS --intent literal",
    "inspect": ("inspect --project {project} --candidate {candidate} {query}"),
    # The range is where to start looking: the first seconds, or the one that this video really has.
    "preview": ("preview --project {project} --candidate {candidate} --start {start} --end {end}"),
    # A source with no file for the preview (a plugin route that delivers it only in `fetch`, or view only):
    # the preview is for reference only.
    "preview-reference": (
        "preview --project {project} --candidate {candidate} --start {start} --end {end} --reference-only"
    ),
    # The same reference preview for a photo: an image has no range.
    "preview-image-reference": "preview --project {project} --candidate {candidate} --reference-only",
    # A photo has no range: the still preview takes none.
    "preview-image": "preview --project {project} --candidate {candidate}",
    # Explicit ids, never `--all`: "I approved them all" means "the ones you showed
    # me", and only whoever showed them knows which ones. Repeat `--candidate` for each shot.
    "approve": (
        'approve --project {project} --candidate {candidate} --by NAME --channel chat --statement "THEIR EXACT WORDS"'
    ),
    # Board route: it starts the server by itself and returns the URL; the import that follows
    # needs no file path, because the page writes inside the project.
    "serve-board": "serve --project {project} --background",
    "import-review": "import-review --project {project} --by NAME",
    "permit": "permit --project {project} --candidate {candidate} --evidence REAL_EVIDENCE",
    # The same step when RULES.md already has the declaration of the person who answers for the use.
    "permit-declaration": "permit --project {project} --candidate {candidate} --declaration",
    "fetch": "fetch --project {project} --candidate {candidate}",
    "verify": "verify --project {project}",
    "deliver": "deliver --project {project}",
    # Outside STEPS: it only shows while BRIEF.md still has the example text of the template.
    "brief-template": "brief --validate --project {project}",
    # Outside STEPS: it only shows when a getbrolls ROTEIRO.md is out of sync with BRIEF.md.
    "roteiro-sync": "roteiro --action sync --project {project}",
    # Script without a valid review: the check shows the review.sha256 that `review` asks for.
    "roteiro-check": "roteiro --action check --project {project}",
    # Outside STEPS: the shot whose replacement, asked for in the Storyboard, is already on record with a preview.
    "reject": "reject --project {project} --candidate {candidate}",
    # The other video that the person asked for in the Storyboard, by the link that they gave.
    "resolve": "resolve --project {project} --url {url}",
}


# What a command shows where nobody gave the value: the word to replace, or the first seconds of the video.
PLACES = {"query": "--query NARRATION_OR_TARGET", "url": "PUBLIC_URL", "start": "0", "end": "5"}


def command_for(  # noqa: PLR0913 - one argument per value that a template takes
    step, project, candidate=None, *, query=None, url=None, span=None
):
    """Absolute command of this step: the CLI of the skill and the same `--project` that the caller uses.

    The path goes as it came (already absolute in `status`), without `resolve()`: that way
    `do.command` and `payload["project"]` match even with a symbolic link in between. `span` is `(start, end)`.
    """
    template = TEMPLATES.get(step)
    if template is None:
        return None
    values = dict(PLACES)
    if query:
        values["query"] = _paths.option_arg("--query", query, words=True)
    if url:
        values["url"] = _paths.quote_arg(url)
    if span:
        values["start"], values["end"] = (_paths.quote_arg(str(second)) for second in span)
    values["project"] = _paths.quote_arg(str(project))
    values["candidate"] = _paths.quote_arg(candidate) if candidate else "ID"
    return _paths.cli_prefix_text() + " " + template.format(**values)


def roteiro_check_step(project):
    """`summary.do` for whoever just created the script (`roteiro --action new`, `init --recipe`): the `check`."""
    return {
        "step": "roteiro-check",
        "why": "The script was just created: the check goes through the scenes and shows the review hash.",
        "command": command_for("roteiro-check", project),
        "url": None,
        "for_human": "Write the line of each scene in ROTEIRO.md. Then I will check the script and show it to you.",
        "blocking_human": False,
    }


def _counts(state):
    keys = (
        "candidates",
        "previews",
        "pending",
        "rejected",
        "approved",
        "permitted",
        "delivered",
        "verified",
    )
    return {key: (state.get("counts") or {}).get(key, 0) for key in keys}


def _lacking(state, counts):
    """`{permit, fetch, verify}`: how many approved shots wait for each step.

    Whoever reads the state counts them one by one. Without that (an old state), only the totals are left, and
    they cannot tell the permit of a rejected shot from the one that an approved shot needs.
    """
    given = state.get("lacking")
    if given is not None:
        return given
    approved, permitted, delivered = counts["approved"], counts["permitted"], counts["delivered"]
    if not approved:
        return {"permit": 0, "fetch": 0, "verify": 0}
    return {
        "permit": max(0, approved - permitted),
        "fetch": max(0, min(approved, permitted) - delivered),
        "verify": max(0, delivered - counts["verified"]),
    }


def flow_complete(state, counts):
    """Did every approved shot become a checked file, and is it already in `entrega/`?

    This is the state that the person calls "finished". A candidate without a preview that nobody
    decided does not count: it is the agent's draft, not an open item for the person. A shot
    **with a preview** and without a decision does count, and it blocks: the person saw that frame and
    has not said anything about it yet. Calling that "all done" would erase the mandatory stop
    of the human review, which is the central guard of this skill.
    """
    return bool(counts["approved"]) and not counts["pending"] and not _approved_work(state, counts)


def leftovers(state, counts):
    """Candidates without a preview and without a decision: they become an aside, never a next step.

    A candidate with a preview that is not decided yet stays **out** of this count: that is a
    pending human decision, and it gets a step of its own, never an "ignore it if you want".
    """
    val = state.get("undecided")
    if val is None:
        val = counts["candidates"] - counts["approved"] - counts["rejected"] - counts["pending"]
    return max(0, int(val))


def leftover_aside(count):
    """Sentence of the aside: what was left over does not become a task, only a footnote."""
    if not count:
        return ""
    noun = "candidate" if count == 1 else "candidates"
    verb = "was" if count == 1 else "were"
    return (
        f" {count} {noun} {verb} left without a decision. Use `reject` on what you will not use, "
        "or ignore it: it does not block anything."
    )


def _pending_preview(state, counts):
    """How many shots still in play have no frame; a rejected one does not count."""
    val = state.get("pending_preview")
    if val is None:
        return counts["candidates"] - counts["previews"]
    return int(val)


def step_candidate(state, step):
    """The shot that this step may name: never one from another stage, never a rejected one.

    Whoever reads the state gives `candidates` with one id per step, or None when no shot is at it. Only
    without that map (an old state) does the single `candidate` of before count.
    """
    chosen = state.get("candidates")
    return state.get("candidate") if chosen is None else chosen.get(step)


def _action(  # noqa: PLR0913, PLR0917 - existing size; one field per key of the returned guidance-step dict
    step,
    why,
    for_human,
    state,
    url=None,
    blocking_human=False,
    command=None,
):
    return {
        "step": step,
        "why": why,
        "command": command if command is not None else command_for(step, state["project"], step_candidate(state, step)),
        "url": url,
        "for_human": for_human,
        "blocking_human": blocking_human,
    }


def _inspect_command(state):
    """`inspect` of the step; when the beat is known, `--query` already comes with its line."""
    return command_for(
        "inspect",
        state["project"],
        state.get("inspect_candidate") or step_candidate(state, "inspect"),
        query=state.get("inspect_query"),
    )


def _library_hint():
    """Reminder of the library only when it really exists; it never changes the command."""
    from . import library

    try:
        # lenient: hint text only, inside try/except OSError
        if library.enabled() and library.index_path().exists():
            return " I will check the library (`library --search`) for what already worked in other videos."
    except OSError:
        pass
    return ""


def _missing_beat_phrase(beat):
    """What to say about a beat without a candidate, without promising what the guard forbids.

    A literal beat has a named target: searching is the right step. An illustrative beat has
    no literal source at all, and offering "I will search for footage" there pushes toward
    filling the gap; the whole skill exists so that this does not happen. In that case the real
    step is human: a fact is missing (entity, date, link), or the person's own footage is.
    """
    name = beat["id"]
    unavailable = list(beat.get("unavailable") or [])
    if unavailable and beat.get("unavailable_note"):
        # The sources without a key are the only ones left after the empty searches.
        return f'The beat "{name}" is on hold because of the configuration. ' + beat["unavailable_note"]
    if unavailable:
        # Nothing here is a doubt about the shot: an API key is missing on this machine. Asking for
        # "the company, the date" would make the person answer a question that is not theirs.
        from .brief import unavailable_phrase

        return (
            f'The beat "{name}" is on hold because of the configuration, not because information is missing. '
            + unavailable_phrase(unavailable)
        )
    if (beat.get("intent") or "literal") == "literal":
        return f'The beat "{name}" has no footage yet. I will search for it now and show you the options.'
    return (
        f'The beat "{name}" does not name anything that I can look for in a real source, and I '
        "will not use an approximate image to fill the gap. Tell me what is missing (the "
        "company, the date, the link, the person), or send me your own footage for this "
        "shot. If none of that exists, this beat stays on record as having no source."
    )


# How many blocked beats go into the list before it becomes "(+N)". The rest of the text
# takes three lines, so this limit keeps the whole message within eight lines.
MAX_BLOCKED_LISTED = 5


def _blocked_closing(many):
    fact = "those facts" if many else "that fact"
    files = "your own files for those shots" if many else "your own file for that shot"
    them = "those shots" if many else "that shot"
    return (
        f"Tell me {fact} (the name, the date, the company, the link to the page), or send me "
        f"{files}. Until then I will not search for footage for {them}, because any image that I "
        "chose would be my own approximation, not what you meant."
    )


def blocked_beats_question(beats):
    """All the blocked beats in a single question, never a promise to search.

    `blocked_reason` exists exactly because a fact is missing that the skill cannot
    make up. Answering "I will search" there is the gap filling that this skill does not do.
    And naming only the first blocked one makes the person answer one question, come back, and
    find out about the next: the whole list comes at once, so that they can solve it at once.
    """
    listed = list(beats)[:MAX_BLOCKED_LISTED]
    rest = len(beats) - len(listed)
    lines = [f'- "{beat["id"]}": {beat["reason"]}'.rstrip() for beat in listed]
    if rest:
        lines.append(f"- (+{rest} more blocked beat(s) in BRIEF.md)")
    head = (
        f'The beat "{listed[0]["id"]}" is blocked, waiting for you:'
        if len(beats) == 1
        else f"{len(beats)} beats of the brief are blocked, waiting for you:"
    )
    if len(beats) == 1:
        # A single one does not become a list: the running sentence reads better and says the same thing.
        return f"{head} {listed[0]['reason']} {_blocked_closing(False)}"
    return "\n".join([head, *lines, _blocked_closing(True)])


def blocked_beats_reason(beats):
    """`why` of the step: how many are blocked and which ones, without repeating the reasons."""
    names = ", ".join(f'"{beat["id"]}"' for beat in list(beats)[:MAX_BLOCKED_LISTED])
    rest = len(beats) - min(len(beats), MAX_BLOCKED_LISTED)
    if len(beats) == 1:
        return f"The beat {names} is blocked, waiting for a fact that only you have: {beats[0]['reason']}"
    return (
        f"{len(beats)} beats of the brief are blocked, waiting for facts that only you have: "
        + names
        + (f" and {rest} more." if rest else ".")
    )


def board_url(state):
    """Real address of the Storyboard, and only when the server of this session is up.

    `serve --background` falls back to a free port when the default one is busy, so
    a fixed address would lie. Without a server up there is no port to promise: `serve`
    itself prints the right address. Whoever reads the state fills in
    `board_url`; nothing is queried or written here.
    """
    url = state.get("board_url")
    return url if isinstance(url, str) and url else None


def _board_phrase(url):
    """How to speak of the board: with the live address, or promising the one that `serve` prints."""
    if url:
        return f"the Storyboard is already up at {url}"
    return (
        "I will start the Storyboard with `serve --background` and send you the address that "
        "this command prints (the port changes when the default one is busy)"
    )


def change_request_text(row):
    """What the person asked for in the Storyboard about one shot, in their own words and on one line."""
    link = f", with the link {one_line(row['suggestion'])}" if row.get("suggestion") else ""
    return f"“{one_line(row['comment'])}”{link}"


def _request_line(row):
    kind = ", another video" if row["state"] == "alternative" else ""
    return f"{shot_name(row)}{kind}: {change_request_text(row)}"


def _preview_of(state, row):
    """The `preview` command of one shot, with its range; a photo has none."""
    step = ("preview-image" if row.get("image") else "preview") + ("-reference" if row.get("fetch_only") else "")
    span = None if row.get("start_s") is None else (row["start_s"], row["end_s"])
    return command_for(step, state["project"], row["id"], span=span) or ""


def _change_request_command(state, row):
    """The command that starts the work on this request; the agent changes in it what the person asked for."""
    if same_footage(row):
        return _preview_of(state, row)
    answer = row.get("answer")
    if answer:
        ready = command_for("reject", state["project"], row["id"]) or ""
        return ready if answer["preview"] else _preview_of(state, answer)
    link = link_for_command(row["suggestion"]) if row.get("suggestion") else None
    url = link if link and _paths.quotes_keep(link) else None
    command = command_for("resolve" if row.get("suggestion") else "search", state["project"], url=url) or ""
    return command + (f" --shot {_paths.quote_arg(row['shot'])}" if row.get("shot") and not row.get("retired") else "")


def _change_request_action(state, requests, waiting):
    """Step of the shots that the person sent back: the work is of the agent, and it comes before any new question."""
    first, listed = requests[0], requests[:MAX_BLOCKED_LISTED]
    rest = len(requests) - len(listed)
    if len(requests) == 1:
        asked = f"You asked for a change in the shot {_request_line(first)}. I will do it and show you the result."
    else:
        asked = "\n".join(
            [
                f"You asked for changes in {len(requests)} shots:",
                *(f"- {_request_line(row)}" for row in listed),
                *([f"- (+{rest} more, in `change_requests` of `status`)"] if rest else []),
                "I will do them and show you the result.",
            ]
        )
    return _action(
        "change-request",
        f"The person asked for a change in {len(requests)} shot(s), and that comes before any new question to them. "
        f"For {first['id']}, {change_request_text(first)}: {request_how(first)}.",
        asked + (f" {waiting} more shot(s) still wait for your decision." if waiting else ""),
        state,
        command=_change_request_command(state, first),
    )


def _approve_action(state, pending=0):
    """Step of the human decision: the board when the page exists, the chat always."""
    board = bool(state.get("review_page"))
    url = board_url(state) if board else None
    return _action(
        "approve",
        (
            f"{pending} shot(s) with a preview are waiting for a person's decision."
            if pending
            else "No shot is approved: a person's explicit decision is missing."
        ),
        (
            f"Now it is your turn: {_board_phrase(url)}. Decide there and click “Save "
            "decisions”. Your decisions stay inside the project: come back here, say “saved”, "
            "and I will run `import-review --by YOUR NAME`. If you prefer the chat, tell me who "
            "approves and the exact words. Without that I will not collect anything."
            if board
            else "Now it is your turn: open the Storyboard and save the decisions, or tell "
            "me here in the chat who approves and the exact words of the approval. Without "
            "that I will not collect anything."
        ),
        state,
        url=url,
        blocking_human=True,
        # The command has to do what the step says. Handing out `serve` under the step
        # `approve` made the agent start a server thinking that it was approving; the route
        # of the board stays in the sentence and in `url`, which is where it really happens.
        command=None,
    )


def _approved_work(state, counts):
    """Does an approved shot still miss something on its way to `entrega/` (permit, fetch, verify, deliver)?"""
    return any(_lacking(state, counts).values()) or any(
        state.get(key) for key in ("undelivered", "outdated", "left_behind", "broken_clip", "stopped", "lost_copy")
    )


def _exhausted_action(state, beat):
    """Beat with every searchable source searched and empty: a question for the person, without a command."""
    from .brief import exhausted_phrase

    sources = list(beat["exhausted"])
    phrase = beat.get("note") or exhausted_phrase(
        {"id": beat["id"], "allowed_sources": beat.get("allowed_sources") or sources},
        sources,
        beat.get("queries") or [],
    )
    return _action(
        "brief-exhausted",
        f'The beat "{beat["id"]}" was already searched for in every source that can be searched '
        f"({', '.join(sources)}), with no result.",
        phrase,
        state,
        blocking_human=True,
        command=None,
    )


def _resolve_action(state, beat):
    """Beat with no source that has an API search: the person brings the link or the file, and I record it."""
    from .brief import WAY_OUT, resolve_routes

    sources = ", ".join(beat.get("allowed_sources") or [])
    routes = resolve_routes(beat["id"], beat.get("allowed_sources") or [])
    ask = f'The beat "{beat["id"]}" only accepts footage that I cannot search for ({sources}). {routes}'
    return _action(
        "brief-resolve",
        f'The beat "{beat["id"]}" has no source with an API search; the footage comes in by link or file.',
        f"{ask} {WAY_OUT}",
        state,
        blocking_human=True,
        command=beat["resolve"],
    )


def _unavailable_action(state, beat):
    """Beat left only with sources that have no API key: it says which key, without a command that would fail."""
    from .brief import WAY_OUT

    keys = ", ".join(dict.fromkeys(entry["env_key"] for entry in beat["unavailable"]))
    return _action(
        "brief-unavailable",
        f'The beat "{beat["id"]}" can only be searched for now in a source whose API key is missing: {keys}.',
        f"{_missing_beat_phrase(beat)} {WAY_OUT}",
        state,
        blocking_human=True,
        command=None,
    )


def _done_action(state, counts):
    """End of the flow: what was left without a decision goes in as an aside, never as a task."""
    beats = state.get("open_beats") or []
    names = ", ".join(f"`{labels.text(beat)}`" for beat in beats)
    aside = f" No shot was approved for {names} of BRIEF.md." if beats else ""
    aside += leftover_aside(leftovers(state, counts))
    return _action(
        "done",
        "Every approved shot is collected, permitted and checked." + aside,
        "All done: every approved shot is collected, permitted, checked and organized in `entrega/`." + aside,
        state,
        command=None,
    )


def _brief_still_helps(counts):
    """Without BRIEF.md, the plan is the next step only before the first preview.

    Until then the brief changes what to search for. With a preview on the table, the rule of the
    rest of the ladder applies: the pending human decision wins, and after it the real flow (approve,
    permit, collect) goes on without asking for a plan that no longer changes the choice.
    """
    return not counts["previews"] and not counts["approved"]


def _init_brief_action(state, counts):
    """Step of the missing brief, with the right sentence for an empty project or one already under way."""
    if not counts["candidates"]:
        for_human = (
            "Before I search for anything, we need the plan of the video. Run "
            "`/get-brolls:get-brolls-brief` and I will ask you the questions, or run `init-brief` to "
            "create the template and fill it in by hand."
        )
    else:
        for_human = (
            "The project already has candidates, but it does not have the plan of the video "
            "(BRIEF.md) yet, which says what each shot must show. Run `/get-brolls:get-brolls-brief` and "
            "I will ask you the questions, or run `init-brief` to create the template and fill it in by hand."
        )
    return _action(
        "init-brief",
        "The project does not have a BRIEF.md yet, so nothing defines what to search for.",
        for_human,
        state,
    )


def _rules_error_action(state):
    """An unreadable RULES.md comes before everything: every command that works on the shots refuses the project."""
    return _action(
        "rules-invalid",
        f"RULES.md did not pass validation, and no command goes on without it: {labels.text(state['rules_error'])}",
        "The project's RULES.md has a problem that has to be solved before I go on: "
        f"{one_line(labels.text(state['rules_error']))}",
        state,
        blocking_human=True,
    )


def _brief_status(state, counts):
    """Resolve the brief of the state: return (brief, conflicts, early action or None)."""
    brief = state.get("brief")
    conflicts = list((brief or {}).get("conflicts") or [])
    if brief is None:
        # What the person asked for in the Storyboard comes before the plan too: they already chose the shots.
        if _brief_still_helps(counts) and not state.get("change_requests"):
            return {}, conflicts, _init_brief_action(state, counts)
        # No brief and the choice already made: the plan no longer changes anything, and repeating
        # "Before I search for anything" after the delivery would tell the person that nothing happened.
        # The ladder goes on from the real state, with no beats to cover.
        return {}, conflicts, None
    if brief.get("error"):
        # The file exists and is wrong: fixing it is different from starting from zero.
        action = _action(
            "brief-invalid",
            f"BRIEF.md exists but did not pass validation: {labels.text(brief['error'])}",
            "The project's BRIEF.md has a problem that I need you to solve before I search. "
            "I will run the validation and tell you exactly what to fix.",
            state,
        )
        return brief, conflicts, action
    return brief, conflicts, None


def approvals_lost(state, counts):
    """How many approvals the change of format takes away; an old state has only the totals."""
    lost = state.get("approvals_lost")
    return min(state.get("format_pending") or 0, counts["approved"]) if lost is None else lost


def _format_pending_action(state, counts, conflicts):
    """`format` step: the target format of the shots changed, or a conflict of the brief waits with shots approved.

    Only a change of format takes an approval away, and only from who has one: the text says which case it is.
    """
    # `review` only makes sense when something already decided can be reviewed again; in an
    # empty project the format conflict becomes a warning attached to the search step.
    if not (state.get("format_pending") or (conflicts and counts["approved"])):
        return None
    detail = f" Also: {conflicts[0]}" if conflicts else ""
    lost = approvals_lost(state, counts)
    if not state.get("format_pending"):
        why = "BRIEF.md has a conflict to settle, inside it or with RULES.md, and there are shots already approved."
        for_human = (
            "The approvals already given are still valid, but the brief has a conflict to settle before I collect "
            f"anything: {conflicts[0]}"
        )
    elif lost:
        why = "The editorial rules (or the brief) changed the target format of shots that were already decided."
        for_human = (
            "The target format changed, so the old approvals are no longer valid for the new cut: if I go on, these "
            "shots go back to you for a new decision. Shall I generate the Storyboard again in the new format? If "
            "not, put back the old `video_format` in RULES.md, and the approvals stay as they are." + detail
        )
    else:
        why = "The editorial rules (or the brief) changed the target format of shots that nobody approved yet."
        for_human = (
            "The target format changed. None of these shots was approved, so no approval is lost. The Storyboard has "
            "to be generated again in the new format before you decide: shall I go ahead?" + detail
        )
    return _action(
        "format",
        why,
        for_human,
        state,
        blocking_human=True,
        command=command_for("format-confirmed" if lost else "format", state["project"]),
    )


def _brief_template_action(state, count):
    """The brief still has text of the template: a search with it looks for the example, not for the video."""
    points = "1 field" if count == 1 else f"{count} fields"
    return _action(
        "brief-template",
        f"BRIEF.md still has the example text of the template in {points}: fill it in before you search, "
        "because a search with it looks for the example.",
        f"The plan of the video still has the example text of the template in {points} of BRIEF.md, so I do not know "
        "what to search for yet. Run `/get-brolls:get-brolls-brief` and I will ask you the questions, or replace that "
        "text by hand. Then I will check the brief.",
        state,
        blocking_human=True,
    )


def _missing_beat_action(state, missing, busy):
    """First beat of the brief without a candidate (skips the exhausted and, while busy, those that need the person)."""
    for entry in missing:
        # In the order of the brief: an exhausted beat waits for the chain of the approved shots, and a beat
        # that depends on the person (API key, link or file) only goes first while
        # no approved shot is on its way to the delivery.
        waits_for_person = entry.get("unavailable") or entry.get("resolve")
        if entry.get("exhausted") or (waits_for_person and busy):
            continue
        if entry.get("unavailable"):
            return _unavailable_action(state, entry)
        if entry.get("resolve"):
            return _resolve_action(state, entry)
        return _action(
            "brief-search",
            f'The beat "{entry["id"]}" of the brief has no recorded candidate yet.',
            _missing_beat_phrase(entry),
            state,
            command=entry.get("search") or command_for("search", state["project"]),
        )
    return None


def _person_action(state, counts):
    """Steps `change-request`/`approve`: what the person asked for first, and only then a question to them.

    A shot that they sent back already has their answer: the next move there is of the agent.
    """
    requests = list(state.get("change_requests") or [])
    if requests:
        return _change_request_action(state, requests, counts["pending"] - sum(1 for row in requests if row["preview"]))
    return _approve_action(state, counts["pending"]) if counts["pending"] > 0 else None


def _pending_or_blocked_action(state, counts, brief):
    """Steps `approve`/`roteiro-sync`/`brief-blocked`, in the order in which they win over the others."""
    # A pending human decision wins over every work step of the agent, including
    # "beat without a candidate". With a preview on the table waiting for someone to decide,
    # searching for more footage pushes the person toward a bigger pile instead of the mandatory
    # stop of the review, which is the central guard of this skill. Only the format
    # conflict goes first, because it invalidates the very decision that would be made.
    action = _person_action(state, counts)
    if action is not None:
        return action
    if brief.get("roteiro_sync") and brief.get("roteiro_skeleton"):
        # The script still has the text of `roteiro new`: review and sync refuse it, and a search with it has no target.
        scenes = ", ".join(brief["roteiro_skeleton"])
        return _action(
            "roteiro-check",
            f"ROTEIRO.md still has the starter text of `roteiro --action new` (scenes: {scenes}): "
            "review and sync refuse it until it is replaced.",
            "Edit ROTEIRO.md: replace the text in braces with the real B-roll target and the real line of each "
            "scene, then run `roteiro --action check`.",
            state,
        )
    if brief.get("roteiro_sync") and brief.get("roteiro_unreviewed"):
        # Sync refuses a script without a review: first the check (which shows the hash) and the review.
        return _action(
            "roteiro-check",
            "BRIEF.md does not reflect ROTEIRO.md yet, and the person has not reviewed the current script: "
            "sync would refuse it.",
            "Before I search, I will check ROTEIRO.md and show you the text. With your approval, I will "
            "record the review and run the sync that creates the beats.",
            state,
            blocking_human=True,
        )
    if brief.get("roteiro_sync"):
        # With ROTEIRO.md, sync creates the beats: a search for an old beat (or for none) has no target.
        return _action(
            "roteiro-sync",
            "BRIEF.md does not reflect ROTEIRO.md yet (it was never synced, or the script changed after the sync): "
            "the beats come from the sync of the script.",
            "The beats of the brief do not follow the current script yet. Review ROTEIRO.md with me and, with "
            "your approval, I will run the sync that updates the beats before I search for anything.",
            state,
            blocking_human=True,
        )
    blocked = list(brief.get("blocked") or [])
    if blocked:
        return _action(
            "brief-blocked",
            blocked_beats_reason(blocked),
            blocked_beats_question(blocked),
            state,
            blocking_human=True,
            command=None,
        )
    return None


def _ladder_before_candidates(state, counts, brief, conflicts):
    """Steps that come before any preview: brief, pending approval, search for beats."""
    action = _format_pending_action(state, counts, conflicts)
    if action is not None:
        return action
    missing = list(brief.get("missing") or [])
    action = _pending_or_blocked_action(state, counts, brief)
    if action is not None:
        return action
    # A beat whose sources all came back empty leaves the search queue: suggesting the same
    # command again is the loop that trapped `status` on a beat without a result. The question
    # that it becomes only comes in after the chain of the approved shots (see `_exhausted_action`).
    # The same goes for a beat whose remaining sources only answer with an API key:
    # the generic `search` left there comes back with an error and traps the ladder in the same way.
    busy = _approved_work(state, counts)
    unfilled = len(brief.get("template") or []) if missing else 0
    if not unfilled:
        action = _missing_beat_action(state, missing, busy)
    elif not busy:  # approved shots on their way go first, and nothing searches for the example text
        action = _brief_template_action(state, unfilled)
    if action is not None:
        return action
    exhausted = [entry for entry in missing if entry.get("exhausted")]
    if exhausted and not busy:
        return _exhausted_action(state, exhausted[0])
    if not counts["candidates"]:
        warning = f" Before that, solve this: {conflicts[0]}" if conflicts else ""
        return _action(
            "search",
            "No candidate is recorded in the project yet."
            + (f" Pending conflict: {conflicts[0]}" if conflicts else ""),
            "There is no candidate in the project yet. I will search the sources and "
            "show you what comes up." + _library_hint() + warning,
            state,
        )
    return None


def _named_preview_action(shot, texts, state):
    """`preview` of a shot that is not the one of the usual turn, with its own range and its own `texts`."""
    step = "preview-image" if shot["image"] else "preview"
    command = command_for(step, state["project"], shot["id"], span=(shot["start_s"], shot["end_s"]))
    why, for_human = texts(shot)
    return _action("preview", why, for_human, state, command=command)


def _check_action(state):
    """Step for the collected clips: `verify`, or `fetch` for one that is missing, changed or not the approved one.

    First, the shots whose downloaded file is gone: `fetch` needs it."""
    if state.get("lost_copy"):
        return _named_preview_action(state["lost_copy"], copy_texts, state)
    broken = state.get("broken_clip")
    if not broken:
        return _action(
            "verify",
            "Some collected files have not been checked for integrity yet.",
            "I collected the cuts. Now I will check that every file opens and is intact.",
            state,
        )
    # `verify` has already said it, or would say it, and has nothing else to offer: `fetch` brings the clip back.
    why, for_human = (text.format(name=broken["file"]) for text in BROKEN_CLIP_TEXTS[broken["state"]])
    return _action(
        "fetch",
        why,
        for_human,
        state,
        command=command_for("fetch", state["project"], broken["id"]),
        # A changed file may be the person's work: the choice is theirs.
        blocking_human=broken["state"] == "changed",
    )


def _approved_chain_action(state, counts):
    """Steps permit/fetch/verify/deliver for a project that already has approved shots."""
    lacking = _lacking(state, counts)
    if lacking["permit"]:
        per_item = state.get("rights_mode", "per_item_evidence") == "per_item_evidence"
        return _action(
            "permit",
            "Some approved shots do not have their real conditions of use on record yet.",
            (
                "The right to use each approved shot is not on record yet. Tell me the real "
                "condition of the source (license, authorization, contact) and I will record it."
                if per_item
                else "I will record the conditions of use of the approved shots with the declaration that "
                "is already in RULES.md."
            ),
            state,
            command=command_for(
                "permit" if per_item else "permit-declaration", state["project"], step_candidate(state, "permit")
            ),
            blocking_human=per_item,
        )
    if lacking["fetch"]:
        return _action(
            "fetch",
            "Some approved and permitted shots do not have their final cut collected yet.",
            "Everything is decided and permitted. I will collect the final cuts now.",
            state,
        )
    if state.get("lost_copy") or state.get("broken_clip") or lacking["verify"]:
        return _check_action(state)
    stopped = state.get("delivery_stopped")
    ready = state.get("undelivered") or state.get("outdated") or (state.get("left_behind") and not stopped)
    # Only after what can go on: nothing here is ready to run, the shot waits for an answer.
    if state.get("stopped") and not ready:
        return _stopped_action(state)
    if not ready and not state.get("left_behind"):
        return None
    why, for_human = deliver_texts(state.get("undelivered"), state.get("outdated"), stopped)
    return _action("deliver", why, for_human, state, blocking_human=bool(stopped))


def _drafts_action(state, pending):
    """What comes next for the shots that nobody has seen: a preview, a question about their files, or None."""
    if pending:
        return _pending_preview_action(state)
    if not state.get("stopped_drafts"):
        return None
    why, for_human = stopped_texts(list(state["stopped_drafts"]), MAX_BLOCKED_LISTED, drafts=True)
    return _action("draft-stopped", why, for_human, state, blocking_human=True)


def _stopped_action(state):
    """The question about the approved shots that stopped, after the person has seen the new version of a file."""
    if state.get("newer_version"):
        return _named_preview_action(state["newer_version"], newer_texts, state)
    why, for_human = stopped_texts(list(state["stopped"]), MAX_BLOCKED_LISTED)
    return _action("approved-stopped", why, for_human, state, blocking_human=True)


def _preview_command(step, state):
    """`preview` of the step, with the range that fits the video when whoever reads the state gave it."""
    return command_for(step, state["project"], step_candidate(state, "preview"), span=state.get("preview_range"))


def _pending_preview_action(state):
    """`preview` step (or `inspect` before it) for a project that still has a candidate without a preview."""
    if state.get("duration_unknown"):
        # Without knowing the duration, any range is a guess, and downloading the wrong range
        # costs a request to the source. `inspect` answers this for free, before the preview.
        return _action(
            "inspect",
            "A candidate has no known duration: analyzing the source (chapters, captions, "
            "times in the description) shows where to look before asking for media.",
            "Before I generate a preview, I will analyze the source to find the duration and "
            "the minute that shows what you asked for, so that the shot does not come from a guess.",
            state,
            command=_inspect_command(state),
        )
    preview_candidate = step_candidate(state, "preview")
    if preview_candidate and preview_candidate in (state.get("reference_only") or ()):
        still = state.get("preview_still")
        return _action(
            "preview",
            "A candidate that nobody can decide on yet gives no file for a preview (its source is view only, or gave "
            "only a still picture): its preview is for reference only, now with the range."
            if still
            else "A candidate without a preview comes from a source that delivers the file only in "
            "`fetch` (downloading uses a license or quota): its preview is for reference only, "
            "and `inspect` and a preview with media are refused.",
            "This source gives me only a still picture of the shot, with no movement. I will record it with the range, "
            "so that you can decide."
            if still
            else "This source delivers the file only after your approval and the conditions of use. "
            "I will record the reference preview (thumbnail and range) so that you can decide; "
            "then approve, permit and fetch.",
            state,
            command=_preview_command(
                "preview-image-reference" if state.get("preview_image") else "preview-reference", state
            ),
        )
    if state.get("preview_image"):
        # A photo has no duration and no range: neither `inspect` nor `--start/--end`
        # applies here, and sending people to them kept the flow walking in circles.
        return _action(
            "preview",
            "A photo has no preview yet, and without a preview nobody can decide. A still image "
            "has no range: the preview takes no --start/--end and is the poster of the photo itself.",
            "I will generate the preview of the photo that has no frame yet (it is the image "
            "itself, still), so that you can see it before you decide.",
            state,
            command=_preview_command("preview-image", state),
        )
    return _action(
        "preview",
        "Some candidates have no preview yet, and without a preview nobody can decide. The range "
        "in the command is valid only after `inspect`: the real one comes from what the source says "
        "(chapters/captions) and from what the contact sheet shows, never from a guess.",
        "I will generate the preview of the candidates that have no frame yet, so that you can see "
        "them before you decide. Run `inspect` first if you do not know yet where the shot is: the "
        "`--start`/`--end` here is only a starting point, confirmed in the contact sheet of the "
        "source before you approve.",
        state,
        command=_preview_command("preview", state),
    )


def _nothing_left_action(state, counts):
    """Candidates exist, and none of them can still be decided: the step is to look for others, never to approve."""
    why, for_human = nothing_left_texts(counts["rejected"], counts["candidates"] - counts["rejected"])
    return _action("search", why, for_human + _library_hint(), state)


def _ladder_after_candidates(state, counts):
    """Steps that follow once candidates exist: complete delivery, chain of the approved shots, preview."""
    if flow_complete(state, counts):
        # The human state comes before the agent's draft: with the delivery ready and
        # checked, telling the person to inspect a discarded candidate would say that their
        # video is not finished when it is. A beat with no shot is not finished: the person has not seen what it has.
        return _drafts_action(state, state.get("unseen_beats")) or _done_action(state, counts)
    # An approved shot goes on to permit/fetch/verify/deliver before any new
    # preview: what was left without a frame is the agent's draft (see `flow_complete`), and
    # asking for its preview left the approved shot stuck halfway.
    action = _approved_chain_action(state, counts) or _drafts_action(state, _pending_preview(state, counts) > 0)
    if action is not None:
        return action
    if counts["approved"]:
        return _done_action(state, counts)
    # A state with the shots of each step has already answered: with a decision pending, it never gets here. An old
    # state has only the totals, and there what was not rejected still waits for someone.
    waiting = state.get("candidates") is None and counts["candidates"] > counts["rejected"]
    return _approve_action(state) if waiting else _nothing_left_action(state, counts)


def next_action(state):
    """The only step that makes sense now, with the sentence to pass on without paraphrasing.

    `state` is what `status_report._flow_state` reads from the project, which names every key. `project` and `counts`
    are always there; a state without one of the others (made by hand, or for another command) goes by the totals.
    `board_url` only comes filled in when the Storyboard server is up. `brief` is None
    when the file does not even exist, `{"error": "..."}` when it exists but does not pass
    validation, and {beats, covered, missing[{id, search}], conflicts[], template[]} when
    it is valid.
    """
    if state.get("rules_error"):
        return _rules_error_action(state)
    counts = _counts(state)
    brief, conflicts, early = _brief_status(state, counts)
    if early is not None:
        return early
    action = _ladder_before_candidates(state, counts, brief, conflicts)
    if action is not None:
        return action
    return _ladder_after_candidates(state, counts)
