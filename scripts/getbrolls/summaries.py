"""Summary and next-step sentences of the commands, and the stage rules that they read."""

from . import labels
from .models import approval_in_force
from .queue import summary_line as queue_summary_line
from .review import _has_preview, _is_plugin_candidate, _plugin_nothing_seen

# Stages of the flow, in the order collection → review → delivery, with singular and plural.
STATUS_STAGES = (
    ("candidates", "candidate found", "candidates found"),
    ("previews", "preview generated", "previews generated"),
    ("pending", "decision pending", "decisions pending"),
    ("approved", "decision approved", "decisions approved"),
    ("rejected", "decision rejected", "decisions rejected"),
    ("permitted", "item with a recorded permit", "items with a recorded permit"),
    ("delivered", "item delivered", "items delivered"),
    ("verified", "item verified", "items verified"),
)


# Storyboard published with no preview at all: the page opens, but there is nothing to decide.
EMPTY_STORYBOARD = (
    "Empty Storyboard: there are no previews. The page opens, but there is nothing to decide. "
    "Generate the previews with `preview` before you send the address to anyone."
)


def _count(value, singular, plural):
    return f"{value} {singular if value == 1 else plural}"


def _identifier(result):
    return result.get("id") or "candidate"


def _skipped_note(result):
    """End of the `import-review` line: the shots left out. Without it, a refused decision reads as imported."""
    known = [row["id"] for row in result.get("skipped") or [] if row["reason"] == "already_imported"]
    skipped = [row["id"] for row in result.get("skipped") or [] if row["reason"] != "already_imported"]
    note = f" {_count(len(skipped), 'shot skipped', 'shots skipped')}: {', '.join(skipped)}." if skipped else ""
    return note + (f" Already on record, and not recorded again: {', '.join(known)}." if known else "")


def _import_review_line(result):
    """The `import-review` line: how many decisions the person made, and what they asked for, in their words.

    A shot left pending is not a decision, and neither is a comment written on a shot that was already decided.
    """
    from .guidance_shots import change_request_text

    applied = result.get("applied") or []
    back = [row["id"] for row in applied if row["decision"] and row["state"] == "pending"]
    noted = [row["id"] for row in applied if not row["decision"] and row["state"] not in ("changes", "alternative")]
    decided = (result.get("imported") or 0) - len(back) - len(noted)
    line = f"Imported {_count(decided, 'decision', 'decisions')} signed by {result.get('by')}."
    if not decided:
        line = "No new decision in this file."
    if not applied and not decided:
        line += " Every shot is as the page got it, so nothing changed in the project."
    for row in applied:
        if row["state"] in ("changes", "alternative"):
            what = "Change asked for in" if row["state"] == "changes" else "Another video asked for instead of"
            line += f" {what} {row['id']}: {change_request_text(row)}."
    if back:
        line += f" Back to pending: {', '.join(back)}."
    if noted:
        line += f" Only the comment changed, not the decision: {', '.join(noted)}."
    return line + _skipped_note(result)


def _rejection_note(result):
    """End of the `reject` line: the reason given, and "review invalidated" only when there was a review.

    A candidate that was just found never went through any review. Saying that its review
    was invalidated made up a step that did not exist and scared people who had only
    dropped a bad candidate.
    """
    reason = (result.get("rejection") or {}).get("reason") or result.get("reason")
    tail = f": {reason}" if reason else ""
    # `review` disappears from the candidate on reject, so what knows whether there was one is the
    # result itself: `invalidated` comes from the batches, `review` from the route of a single item.
    had_review = bool(result.get("invalidated_review") or (result.get("rejection") or {}).get("invalidated_review"))
    return (tail + "; review invalidated." if had_review else tail + ".") if (tail or had_review) else "."


def _note(result):
    """The provider's note, when there is one, at the end of the human line."""
    note = result.get("note")
    return f" {note}" if note else ""


def _status_line(result):
    counts = result.get("counts") or {}
    stages = ", ".join(_count(counts.get(key, 0), singular, plural) for key, singular, plural in STATUS_STAGES)
    return f"Summarized the project: {stages}."


# One line per command of the flow: verb + object + result, always in English.
FLOW_SUMMARIES = {
    "search": lambda r: (
        f"Searched for candidates: "
        f"{_count(len(r.get('items') or []), 'recorded', 'recorded')}, "
        f"{_count(r.get('excluded_by_rules') or 0, 'left out by the rules', 'left out by the rules')}, "
        f"{_count(len(r.get('errors') or []), 'source with errors', 'sources with errors')}."
        f"{_note(r)}"
        f"{' ' + str(len(r.get('errors') or [])) + ' source(s) failed.' if r.get('errors') else ''}"
    ),
    "resolve": lambda r: f"Recorded the candidate {_identifier(r)}: state {r.get('state')}.",
    "preview": lambda r: (
        f"Generated only the still reference of {_identifier(r)}: "
        f"state {r.get('state')}, approval {(r.get('approval') or {}).get('status')}." + _plugin_reference_note(r)
        if r.get("state") == "reference_only"
        else f"Generated the preview of {_identifier(r)}: "
        f"state {r.get('state')}, approval {(r.get('approval') or {}).get('status')}."
    ),
    "approve": lambda r: (
        f"Recorded the human approval by {r.get('by')} in {r.get('channel')} for "
        f"{_count(len(r['approved']), 'shot', 'shots')}; "
        f"{_count(len(r.get('skipped') or []), 'shot skipped', 'shots skipped')}."
        if isinstance(r.get("approved"), list)
        else f"Recorded the human approval of {_identifier(r)}: "
        f"state {r.get('state')}, by {(r.get('approval') or {}).get('by')}."
    ),
    "reject": lambda r: (
        f"Rejected {_count(len(r['rejected']), 'shot', 'shots')}: " + ", ".join(r["rejected"]) + _rejection_note(r)
        if isinstance(r.get("rejected"), list)
        else f"Rejected {_identifier(r)}: state {r.get('state')}" + _rejection_note(r)
    ),
    "review": lambda r: f"Generated the Storyboard in {labels.shown(r.get('review'))}.",
    "import-review": _import_review_line,
    "permit": lambda r: (
        f"Recorded the conditions of use of {_identifier(r)}: rights {(r.get('rights') or {}).get('status')}."
    ),
    "fetch": lambda r: f"Collected the final cut of {_identifier(r)} in {(r.get('output') or {}).get('path')}.",
    "verify": lambda r: (
        "Nothing was collected yet: there is no file to check. Collect the approved shots with fetch."
        if not r.get("count")
        else f"Checked "
        f"{_count(r['count'], 'collected file', 'collected files')}: "
        f"{'intact and playable' if r['count'] == 1 else 'all intact and playable'}."
    ),
    "status": _status_line,
    "queue": queue_summary_line,
}


def with_summary(command, result):
    """Add the human line to the JSON of the command without touching the existing keys."""
    formatter = FLOW_SUMMARIES.get(command)
    if formatter is None or not isinstance(result, dict) or "summary" in result:
        return result
    line = formatter(result)
    # `summary` is always an object with `line`. Some commands used to return the bare sentence
    # as a string, and whoever read the JSON had to know by heart which command speaks in which
    # way: the same reading (`summary.line`) has to work for all of them.
    return {**result, "summary": line if isinstance(line, dict) else {"line": line}}


# Ladder of the flow: the first true condition names the real next step.
# An approved item goes on to permit/fetch/verify/deliver before a new preview: what
# was left without a frame is a draft (see `guidance.flow_complete`), it does not block the approved one.
# Text for the agent on each step: the `summary.next` of `status` comes from here, from the
# same step as `summary.do` (see `summary_next`).
SEARCH_NEXT = "No candidates yet: record sources with search or resolve."


PERMIT_NEXT = "Record the real conditions of use of the approved shots with permit."


FETCH_NEXT = "Collect the approved and permitted cuts with fetch."


VERIFY_NEXT = "Check the collected files with verify."


DELIVER_NEXT = "Organize the checked clips in entrega/ with deliver."


PREVIEW_NEXT = "Generate previews with preview for the candidates that still have no frame."


INSPECT_NEXT = (
    "Use inspect to analyze the source of the candidate with no known duration before you generate "
    "previews for the candidates that still have no frame."
)


APPROVE_NEXT = (
    "Ask for the human decision: in the Storyboard (review + import-review) or with the person's "
    "words in the chat (approve --candidate ID --by NAME --channel chat --statement "
    '"exact words"), with the IDs that you showed.'
)


PENDING_DECISION_NEXT = (
    "Ask for the human decision: a preview is waiting for someone to decide, in the Storyboard "
    "(review + import-review) or with their words in the chat (approve --candidate ID --by "
    'NAME --channel chat --statement "exact words").'
)


NOTHING_LEFT_NEXT = (
    "No candidate is left to decide: record others with search, or with resolve and a link or file that the person "
    "gives."
)


FLOW_COMPLETE_NEXT = "All done: the approved shots are collected, checked and organized in entrega/."


STATUS_LADDER = (
    (lambda c: not c["candidates"], SEARCH_NEXT),
    (lambda c: c["permitted"] < c["approved"], PERMIT_NEXT),
    (lambda c: c["approved"] and c["delivered"] < c["permitted"], FETCH_NEXT),
    (lambda c: c["approved"] and c["verified"] < c["delivered"], VERIFY_NEXT),
    (lambda c: c["approved"] and c["undelivered"] > 0, DELIVER_NEXT),
    (lambda c: c["pending_preview"] > 0, PREVIEW_NEXT),
    (lambda c: not c["approved"] and c["rejected"] >= c["candidates"], NOTHING_LEFT_NEXT),
    (lambda c: not c["approved"], APPROVE_NEXT),
)


def provider_error_text(name, error):
    """`<source>: <error>`, without repeating the name when the plugin error already starts with
    "Plugin <source>: …" or "Source <source> belongs to the plugin …" (it used to give "pasta_local:
    Plugin pasta_local: …" and "pasta_local: Source pasta_local …")."""
    text = str(error)
    return text if text.startswith((f"Plugin {name}:", f"Source {name} ")) else f"{name}: {text}"


def status_next(counts, format_pending=0, pending_preview=None, undelivered=0):
    """Real next step of the flow, derived from the counts per stage.

    `pending_preview` and `undelivered` complete the same ladder that `guidance.STEPS`
    walks through: without them, `summary.next` and `summary.do` would name different stages.
    """
    counts = {
        **counts,
        "pending_preview": (counts["candidates"] - counts["previews"]) if pending_preview is None else pending_preview,
        "undelivered": undelivered,
    }
    if format_pending:
        return _format_next(min(format_pending, counts["approved"]))
    from .guidance import flow_complete, leftover_aside, leftovers

    state = {"undelivered": counts["undelivered"]}
    counts = {"pending": 0, "rejected": 0, **counts}
    # Same order as `guidance.next_action`: a pending human decision wins over everything,
    # including the verdict that the flow is over. Only after it does the finished delivery become
    # "All done", and then the leftover without a preview is an aside, not the next step.
    if counts.get("pending"):
        return PENDING_DECISION_NEXT
    if flow_complete(state, counts):
        return FLOW_COMPLETE_NEXT + leftover_aside(leftovers(state, counts))
    for matches, step in STATUS_LADDER:
        if matches(counts):
            return step
    return FLOW_COMPLETE_NEXT


def _format_next(lost):
    """`lost`: how many approvals the new format takes away; a shot that nobody approved has none to lose."""
    if not lost:
        return (
            "The editorial rules changed the target format, and no approval is lost. "
            "Generate the review again before the decision."
        )
    return (
        "The editorial rules changed: the next command will invalidate "
        + _count(lost, "approval", "approvals")
        + ". Generate the preview and the review again before you collect."
    )


def summary_next(do, state):
    """`summary.next` of `status`: the text for the agent of the same step as `summary.do`.

    `summary.next` used to come from a ladder of its own, only from counts: with a brief beat
    that had no footage, it said "All done" while `summary.do` said to search.
    A step without a text of its own here uses its `why`.
    """
    from .guidance import _counts, _lacking, approvals_lost, leftover_aside, leftovers

    step = do.get("step")
    counts = {"pending": 0, "rejected": 0, **(state.get("counts") or {})}
    if _reference_only_step(do):
        return REFERENCE_ONLY_NEXT
    if step == "format" and state.get("format_pending"):
        return _format_next(approvals_lost(state, _counts(state)))
    if step == "approve":
        return PENDING_DECISION_NEXT if counts["pending"] else APPROVE_NEXT
    if step == "done":
        return FLOW_COMPLETE_NEXT + leftover_aside(leftovers(state, counts))
    # Three steps whose generic text would be wrong: a clip that was already collected (the text speaks of a first
    # collection), a file that has to be downloaded again (it speaks of a shot that nobody saw), and a `deliver`
    # that would fail again (what is in the way comes first).
    again = step == "fetch" and state.get("broken_clip") and not _lacking(state, _counts(state))["fetch"]
    again = again or (step == "preview" and state.get("lost_copy"))
    if again or (step == "deliver" and state.get("delivery_stopped")):
        return do.get("why")
    by_step = {
        "search": NOTHING_LEFT_NEXT if counts.get("candidates") else SEARCH_NEXT,
        "inspect": INSPECT_NEXT,
        "preview": PREVIEW_NEXT,
        "permit": PERMIT_NEXT,
        "fetch": FETCH_NEXT,
        "verify": VERIFY_NEXT,
        "deliver": DELIVER_NEXT,
        "roteiro-sync": ROTEIRO_SYNC_NEXT,
        "roteiro-check": ROTEIRO_CHECK_NEXT,
    }
    return by_step.get(step) or do.get("why")


def _plugin_reference_note(c):
    """Extra sentence in the summary of `preview --reference-only` for a plugin candidate that
    has no image: it says whether the source sent no thumbnail or the thumbnail did not download."""
    preview = c.get("preview") or {}
    if not _is_plugin_candidate(c) or preview.get("poster_path"):
        return ""
    if preview.get("poster_url"):
        return (
            " No reference image: the source's thumbnail (poster_url) could not be downloaded now. "
            "Try the preview again later, before you show it to the person."
        )
    return (
        " No reference image: the plugin's source did not send a thumbnail (poster_url), "
        "so there is nothing to show to the person."
    )


def _refuse_blind_plugin_approval(c):
    if _plugin_nothing_seen(c):
        raise ValueError(
            f"The approval of {c['id']} was not recorded: the plugin's source gave nothing that the person could "
            "have seen (no local preview, no poster_url and no embed_url). With nothing to show, this source "
            "cannot be approved. Ask the author of the plugin for a thumbnail (poster_url) or an embed_url."
        )


def _stage_status(c, field):
    return (c.get(field) or {}).get("status")


# One predicate per stage: the same reading works for the count, the list and the item.
STAGE_TESTS = {
    "candidates": lambda _c: True,
    "previews": _has_preview,
    # A pending decision is a decision that *can* be made: without a preview nobody decides, and
    # counting a candidate that was just found as pending inflated the number and told the
    # person to decide something that they have no way to see yet.
    # An approval of what the shot was before (another range, another narration) decides nothing about it now.
    "pending": lambda c: _has_preview(c) and not approval_in_force(c) and _stage_status(c, "approval") != "rejected",
    "approved": approval_in_force,
    "rejected": lambda c: _stage_status(c, "approval") == "rejected",
    "permitted": lambda c: _stage_status(c, "rights") == "permitted",
    # `deliver` leaves out the clip of a shot that no approval covers as it is now: here it does not count either.
    "delivered": lambda c: approval_in_force(c) and bool((c.get("output") or {}).get("path")),
    "verified": lambda c: approval_in_force(c) and bool((c.get("output") or {}).get("verified")),
}


# `summary.next` when `summary.do` asks for the reference preview (a plugin source
# that only delivers the file in `fetch`): the generic text "Generate previews with preview…"
# contradicted the ready command next to it. Built-in sources never get here.
REFERENCE_ONLY_NEXT = (
    "Record the reference preview (preview --reference-only) of the candidate whose source delivers "
    "the file only in fetch; then approve, permit and fetch."
)


# `summary.next` when BRIEF.md has no beats yet because the project has ROTEIRO.md:
# a search without a beat has no target, and running `brief --validate` again changes nothing.
ROTEIRO_SYNC_NEXT = (
    "Review ROTEIRO.md with the person and run `roteiro --action sync --project PROJECT`: the beats "
    "come from it. Then `brief --project PROJECT` shows the command to run for each beat."
)


# Same step, before the review: the sync would refuse, so the step is to check and show.
ROTEIRO_CHECK_NEXT = (
    "Run `roteiro --action check --project PROJECT`, show the script to the person and record the review "
    'with `roteiro --action review --project PROJECT --by NAME --channel chat --statement "…" --expect REVIEW_SHA256`; '
    "then run `roteiro --action sync`."
)


ROTEIRO_DRIFT_PROBLEM = (
    "ROTEIRO.md changed after the last sync: the beats in BRIEF.md do not match the scenes. Review the "
    "script with the person and run `roteiro --action sync --project PROJECT`."
)


ROTEIRO_NO_BROLL = "the script does not ask for B-roll"


ROTEIRO_NO_BROLL_NEXT = (
    "Nothing to search for: the script does not ask for B-roll. If the person wants it, put a [BROLL: ...] "
    "scene in ROTEIRO.md, review it with them and run `roteiro --action sync --project PROJECT`."
)


ROTEIRO_SYNC_PROBLEM = (
    "BRIEF.md has no beats yet: they come from ROTEIRO.md. Review the script with the person and "
    "run `roteiro --action sync --project PROJECT`."
)


def _reference_only_step(do):
    return do.get("step") == "preview" and "--reference-only" in (do.get("command") or "")
