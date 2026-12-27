"""Commands that act on one candidate: approve, reject, permit, preview and fetch, and the log of each one."""

import logging

from . import logs
from .config import CAP_EPSILON
from .fetch_commands import _apply_fetch, preview_files, reference_poster, warn_missing_creator
from .inspect_commands import _validate_scan_flags, scan_candidate
from .models import approve, change_asked, now, pending_approval, rejected_output, set_segment, signature
from .rendering import render
from .runtime import record_warning
from .summaries import (
    _has_preview,
    _is_plugin_candidate,
    _plugin_nothing_seen,
    _refuse_blind_plugin_approval,
    _stage_status,
)

_log = logs.get("commands")


# One-word names that identify nobody. "teste" is left out on purpose: as a second word
# (`reviewer teste`) it passes the two-word rule. The list only bites when the word
# comes alone.
GENERIC_NAMES = (
    "usuário",
    "usuario",
    "eu",
    "user",
    "cliente",
    "me",
    "admin",
    "você",
    "voce",
    "pessoa",
    "responsável",
    "responsavel",
    "client",
    "customer",
    "person",
    "someone",
    "you",
    "i",
    "owner",
    "responsible",
)


def _check_declared_by(name):
    """Whoever signs the declaration has to be identifiable: first and last name.

    Two refusals, with different messages because the fix is different: a generic
    word ("eu", "cliente") asks for the name of the person; a single word, even
    when it is a real name, asks for the last name. "teste" is still valid as a
    second word (`reviewer teste`), which already meets the two-word rule.
    """
    if not name:
        raise ValueError("In --declared-by, give the real name of the person who takes responsibility.")
    parts = [part for part in name.split() if part.strip(".")]
    if len(parts) == 1 and parts[0].lower() in GENERIC_NAMES:
        raise ValueError(
            f"--declared-by refuses {parts[0]!r}: it does not identify anyone. "
            "Write the first and last name of the person who takes responsibility."
        )
    if len(parts) < 2:  # noqa: PLR2004 - first name + surname, the minimum the message below asks for
        raise ValueError(
            "--declared-by needs at least two words (first and last name, or first name "
            f"and initial). {name!r} has only one: the person who signs must be identifiable later."
        )


def mark_rejected(c, reason=None):
    """Drop the candidate and keep the reason, when the person gave one.

    The reason lives in `rejection`, not in `approval`: `approval` is the record of the
    human decision and its format is read by the review. With no reason, nothing is written:
    making up a text here would put words in the mouth of whoever dropped it.
    """
    c["approval"]["status"] = "rejected"
    c["state"] = "rejected"
    # There is only a review to invalidate when the item already had one; a freshly found
    # candidate had no step at all, and saying that it was undone alarms the person for no reason.
    had_review = c.pop("review", None) is not None
    # A candidate already collected cannot go on counting as delivered/verified
    # after it is rejected: clear `output`, without touching the clip in brolls/ or `segment.revision`.
    c["output"] = rejected_output(c)
    c["rejection"] = {
        "reason": (reason or "").strip() or None,
        "at": now(),
        "invalidated_review": had_review,
    }
    return c


def reject_all(ledger, only, reason=None):
    """Reject several items at once, as `approve` does with the IDs shown.

    It validates before it writes: one unknown ID brings down the whole batch, and the changes
    go in a single transaction only after that. There is no `--all` here: rejecting
    in bulk what nobody looked at would drop good candidates without anyone seeing it.
    """
    known = {c["id"]: c for c in ledger.data["items"]}
    missing = [i for i in only if i not in known]
    if missing:
        raise ValueError("Candidate not recorded in the project: " + ", ".join(missing) + ".")
    # The person's order, without repeating the same item twice in the transaction.
    chosen, seen = [], set()
    for ident in only:
        if ident in seen:
            continue
        seen.add(ident)
        chosen.append(known[ident])
    for c in chosen:
        mark_rejected(c, reason)
    ledger.save_many("reject", chosen)
    render(ledger)
    try:
        for c in chosen:
            rejection = c.get("rejection") or {}
            logs.event(
                _log,
                logging.INFO,
                "reject",
                candidate=c["id"],
                had_review=bool(rejection.get("invalidated_review")),
                reason_present=bool(rejection.get("reason")),
                output_cleared=True,
            )
    except Exception:  # noqa: BLE001, S110 -- pylint: disable=broad-exception-caught
        # Legacy: occurrence that already existed (body identical to the code before 2.6.0); logging must
        # never break a command.
        pass
    return {
        "rejected": [c["id"] for c in chosen],
        "reason": (reason or "").strip() or None,
        "invalidated_review": any(c["rejection"]["invalidated_review"] for c in chosen),
    }


def approval_gate(c, rules, *, bulk, by_id):
    """Why this candidate cannot be approved now, or None if it can.

    A single gate for `approve --candidate ID` and for the batch (`--all`, several IDs): with
    nothing that the person has seen, with no preview, blocked by the rules or with no range, the
    approval is not valid on any path. `bulk` says whether the item comes in a batch; `by_id`, whether
    the person named it by ID (`--candidate`, once or several times). Three differences are there
    on purpose:

    - in a batch only the preview written to disk counts; with a single ID, the thumbnail or the
      embed that a plugin source showed counts too (`docs/SDK.md`);
    - an approved item is left out of the batch, so that the batch does not sign again what is already valid;
    - a rejected item, or one with a change request that nobody answered yet, is left out only of `--all`: the
      explicit ID, one or several, can approve it, and the batch without IDs never approves what the person
      dropped or sent back.
    """
    from .rules import allowed

    checks = [
        (_plugin_nothing_seen(c), "the plugin's source has nothing to show (no preview, poster_url or embed_url)"),
        (
            not _has_preview(c) and (bulk or not _is_plugin_candidate(c)),
            "it has no preview; run preview first",
        ),
        (not allowed(c, rules), "it is blocked by your current rules"),
    ]
    if not by_id:
        checks.append((_stage_status(c, "approval") == "rejected", "it was rejected by a human decision"))
        checks.append(
            (change_asked(c), "the person asked for a change in it; make the change, or approve it by its ID")
        )
    if bulk:
        checks.append(
            (
                _stage_status(c, "approval") == "approved" and c["approval"].get("signature") == signature(c),
                "it already has a valid approval for this range",
            )
        )
    checks.append(
        (
            c["segment"]["start_s"] is None and c.get("media", {}).get("kind") != "image",
            "it has no chosen range; run preview --start and --end",
        )
    )
    for skip, reason in checks:
        if skip:
            return reason
    return None


def _refuse_ungated_approval(c, rules):
    """`approve --candidate ID`: refuses for the same reason that would take the item out of the batch."""
    _refuse_blind_plugin_approval(c)
    reason = approval_gate(c, rules, bulk=False, by_id=True)
    if reason is not None:
        raise ValueError(f"The approval of {c['id']} was not recorded: {reason}.")


def _log_approve_all(args, approved, skipped):
    """Log each approval of the batch and the summary; never let a log failure bring down the command."""
    try:
        for c in approved:
            logs.event(
                _log,
                logging.INFO,
                "approve",
                candidate=c["id"],
                channel=args.channel,
                revision=c["segment"]["revision"],
                by_present=bool((args.by or "").strip()),
                statement_present=bool((args.statement or "").strip()),
            )
        logs.event(_log, logging.INFO, "approve_all", approved=len(approved), skipped=len(skipped))
    except Exception:  # noqa: BLE001, S110 -- pylint: disable=broad-exception-caught
        # logging must never break a command
        pass


def approve_all(ledger, args, rules, only=None):
    """Apply the same human decision to several items at once.

    `only` is the list of IDs that the agent said it showed to the person: it approves
    exactly those, including one that had been rejected, and an unknown id is an
    error, never silence. Without `only` (`--all`), the target is every item with a preview and
    without a valid approval, never a rejected one or one that the person sent back.
    """
    approved, skipped = [], []
    wanted = list(only) if only else None
    if wanted is not None:
        known = {c["id"] for c in ledger.data["items"]}
        missing = [i for i in wanted if i not in known]
        if missing:
            raise ValueError("Candidate not recorded in the project: " + ", ".join(missing) + ".")
    for c in ledger.data["items"]:
        if wanted is not None and c["id"] not in wanted:
            continue
        reason = approval_gate(c, rules, bulk=True, by_id=wanted is not None)
        if reason is None:
            approve(c, args.by, args.channel, args.statement)
            approved.append(c)
            continue
        skipped.append({"id": c["id"], "reason": reason})
    if approved:
        ledger.save_many("approve-chat" if args.channel == "chat" else "approve", approved)
        render(ledger)
    _log_approve_all(args, approved, skipped)
    if wanted is None and approved:
        # `--all` looks at the disk, not at the conversation: the preview of a dropped candidate
        # is still there and goes into the batch. Saying out loud what was approved is what
        # makes it possible to undo it right away, while the person is still there.
        record_warning(
            "APPROVE_ALL_WIDE",
            f"`--all` approved {len(approved)} shot(s) in the name of {args.by}: "
            + ", ".join(c["id"] for c in approved)
            + ". It takes every candidate with a preview on disk, even the ones you "
            "dropped without rejecting. If the person did not see exactly these, reject "
            "the extra ones with `reject`. Next time, approve by the IDs that you "
            "showed: `approve --candidate ID1 --candidate ID2`.",
        )
    return {
        "approved": [c["id"] for c in approved],
        # The audit trail has to say *what* was approved, not only how many: the
        # contact sheet is the image that the person saw and the range is what they
        # accepted. Without that, `--all` becomes a number with no way to check it later.
        "approved_items": [_approved_row(c) for c in approved],
        "skipped": skipped,
        "by": args.by,
        "channel": args.channel,
        "statement": args.statement,
    }


def _approved_row(c):
    """The minimum record to check an approval: id, what was seen, and the range."""
    return {
        "id": c["id"],
        "title": c.get("title"),
        "contact_sheet": (c.get("preview") or {}).get("contact_sheet_path"),
        "segment": {
            "start_s": c["segment"]["start_s"],
            "end_s": c["segment"]["end_s"],
            "revision": c["segment"]["revision"],
        },
    }


def _bulk_approve_result(args, ledger, rules):
    """Resolve `approve --all`/several `--candidate`, or normalize `args.candidate` to a single one."""
    chosen = list(args.candidate or [])
    if args.channel == "chat" and not (args.statement or "").strip():
        raise ValueError("Approval in the chat needs --statement with the person's exact words.")
    if args.all and chosen:
        raise ValueError("Use --all alone or --candidate ID (repeat the flag), never both together.")
    if args.all and (args.start is not None or args.end is not None):
        raise ValueError("--all approves the ranges already chosen; do not use --start/--end.")
    if not args.all and not chosen:
        raise ValueError(
            "Give --candidate ID (repeat the flag for several), or use --all for every candidate with a preview."
        )
    if len(chosen) > 1 and (args.start is not None or args.end is not None):
        raise ValueError("--start/--end apply to one candidate only; approve one at a time to change the range.")
    if args.all:
        return approve_all(ledger, args, rules)
    if len(chosen) > 1:
        return approve_all(ledger, args, rules, only=chosen)
    args.candidate = chosen[0]
    return None


def _bulk_reject_result(args, ledger):
    """Resolve several `--candidate` of `reject` at once, or normalize to a single candidate."""
    # `--candidate` is repeatable: `argparse` delivers a list even with a single ID.
    chosen = list(args.candidate or [])
    if len(chosen) > 1:
        return reject_all(ledger, chosen, getattr(args, "reason", None))
    args.candidate = chosen[0]
    return None


def _bulk_candidate_result(cmd, args, ledger, rules):
    """Resolve `approve --all`/several `--candidate` at once, or normalize to a single candidate."""
    if cmd == "approve":
        return _bulk_approve_result(args, ledger, rules)
    if cmd == "reject":
        return _bulk_reject_result(args, ledger)
    return None


def _validate_candidate_guard(c, rules, cmd):
    """Block preview/approve/permit/fetch on an asset that the current rules do not allow."""
    from getbrolls.rules import allowed

    if not allowed(c, rules) and cmd in ("preview", "approve", "permit", "fetch"):
        raise ValueError("This shot is blocked by your current rules.")


def _apply_start_end(cmd, c, args):
    """Check/write the source range for preview/approve, or refuse it when it does not fit."""
    if cmd not in ("preview", "approve"):
        return
    # `--reference-only` asks for no media at all: it is the still poster of a video that
    # the source does not let anyone download. Requiring a range here would mean making one up.
    reference_without_range = cmd == "preview" and args.reference_only and args.start is None and args.end is None
    # `approve --candidate ID` alone confirms the range that the person has just seen
    # in the preview: requiring `--start/--end` again would mean typing again what is
    # already recorded, and a typing mistake would erase the preview that they approved.
    approving_current = cmd == "approve" and args.start is None and args.end is None
    if approving_current:
        pass
    elif c.get("media", {}).get("kind") != "image" and not reference_without_range:
        if args.start is None or args.end is None:
            raise ValueError(
                "A video needs --start and --end. If the source does not give access to the range, "
                "use `--reference-only` alone: it generates only the still poster."
            )
        set_segment(c, args.start, args.end)
    elif args.start is not None or args.end is not None:
        raise ValueError("A still image does not need a source range.")


def _permit_via_preset(c, args, preset):
    """Route `--preset`: generic condition of the source, with an optional check attached."""
    # The preset never becomes a license: it says what the source usually requires and tells
    # the person to check the page of the item. Whoever signs is still responsible, and `fetch`
    # still requires the human approval.
    from getbrolls import presets

    evidence = presets.get(preset)["text"]
    if args.evidence is not None:
        if not args.evidence.strip():
            raise ValueError("The evidence cannot be empty.")
        evidence += " | Checked by the person who asked: " + args.evidence.strip()
    c["rights"]["basis"] = "per_item_evidence"
    return evidence, "preset", preset


def _permit_via_declared_by(c, args):
    """Route `--declared-by`/`--declaration-text`: literal declaration given in the chat."""
    name = (args.declared_by or "").strip()
    text = (args.declaration_text or "").strip()
    _check_declared_by(name)
    if len(text) < 20:  # noqa: PLR2004 - matches the "20 characters or more" message below
        raise ValueError("--declaration-text needs the person's exact words, with 20 characters or more.")
    evidence = "User declaration " + name + ": " + text
    c["rights"]["basis"] = "user_declaration"
    c["rights"]["responsible_person"] = name
    c["rights"]["declaration_channel"] = "chat"
    return evidence, "declaration", None


def _permit_via_rules_declaration(c, rules):
    """Route `--declaration`: uses the declaration already configured in RULES.md."""
    rights = rules["copyright"]
    if rights["mode"] != "user_declaration":
        raise ValueError("The person must first fill in their declaration in RULES.md.")
    evidence = "User declaration " + rights["responsible_person"] + ": " + rights["declaration"]
    c["rights"]["basis"] = "user_declaration"
    c["rights"]["responsible_person"] = rights["responsible_person"]
    return evidence, "declaration", None


def _permit_via_evidence(c, args):
    """Default route: `--evidence` with the literal text of the conditions of use."""
    if args.evidence is None:
        raise ValueError(
            'Give the conditions of use: --evidence TEXT, or --declared-by NAME --declaration-text "EXACT WORDS".'
        )
    if not args.evidence.strip():
        raise ValueError("The evidence cannot be empty.")
    c["rights"]["basis"] = "per_item_evidence"
    return args.evidence, "evidence", None


def _apply_permit(c, args, rules):
    """Apply `permit`: record the evidence/preset/declaration and return (route, preset name)."""
    preset = getattr(args, "preset", None)
    if preset and (args.declaration or args.declared_by or args.declaration_text):
        raise ValueError(
            "--preset records the generic conditions of the source; do not combine it with "
            "a declaration of responsibility. Choose one of the two."
        )
    if preset:
        evidence, permit_route, permit_preset_name = _permit_via_preset(c, args, preset)
    elif args.declared_by or args.declaration_text:
        evidence, permit_route, permit_preset_name = _permit_via_declared_by(c, args)
    elif args.declaration:
        evidence, permit_route, permit_preset_name = _permit_via_rules_declaration(c, rules)
    else:
        evidence, permit_route, permit_preset_name = _permit_via_evidence(c, args)
    c["rights"]["status"] = "permitted"
    # The same `permit` again adds nothing: credits.md and ORIGEM.md would repeat the sentence.
    if evidence not in c["rights"]["evidence"]:
        c["rights"]["evidence"].append(evidence)
    warn_missing_creator(c)
    return permit_route, permit_preset_name


def _reference_note(c):
    """Warning of a preview that is only a still reference: how to get the real one from this source."""
    from .acquisition import candidate_arg, fetch_only, route_name

    if not c.get("local_path"):
        if fetch_only(c):
            return (
                "Still reference only: this source gives the file only in `fetch`, after the approval and the permit."
            )
        if route_name(c) is None and c["acquisition"].get("method") not in ("yt-dlp", "https"):
            return "Still reference only; the moving preview needs an authorized local original."
    command = f"preview --candidate {candidate_arg(c)}"
    if (c.get("media") or {}).get("kind") == "image":
        return f"Still reference only: to see the photo itself, run `{command}`."
    start, end = c["segment"]["start_s"], c["segment"]["end_s"]
    span = "--start START --end END" if start is None or end is None else f"--start {start} --end {end}"
    return f"Still reference only: for the moving preview, run `{command} {span}`."


def _apply_preview(c, args, ledger, config):
    """Apply `preview`: generate the media (or reference), update the state, return (mode, approval_invalidated)."""
    context_before = signature(c)
    if not args.reference_only and c["provider"] != "local" and c.get("media", {}).get("kind") == "image":
        # Remote photo (NASA, Commons): no range and no limit in seconds. The preview
        # is the poster of the photo itself, downloaded once to the private cache.
        from .acquisition import prepare_image_source

        prepare_image_source(ledger, c)
    elif not args.reference_only and c["provider"] != "local":
        # A video without --start/--end already stopped earlier, in the guard of `preview`/`approve`.
        asked = args.end - args.start  # pyright: ignore[reportOptionalOperand]
        if asked > float(config["max_seconds"]) + CAP_EPSILON:
            raise ValueError(
                f"A range of {asked:g} s is over the preview limit: GB_PREVIEW_MAX_SECONDS "
                f"is {config['max_seconds']} s. Shorten the range, or raise the variable "
                "if you really need a longer preview."
            )
        from .acquisition import prepare_source

        prepare_source(ledger, c, args.start, args.end)
    if c.get("local_path") and not args.reference_only:
        from .previewing import prepare_preview

        prepare_preview(ledger, c, args.start, args.end, config)
        if c["approval"]["status"] == "approved" and c["approval"].get("signature") == signature(c):
            c["state"] = "verified" if c["output"].get("verified") else "approved"
        else:
            c["state"] = "rejected" if c["approval"]["status"] == "rejected" else "awaiting_approval"
        preview_mode = "image" if c.get("media", {}).get("kind") == "image" else "cut"
    else:
        c["preview"]["warning"] = _reference_note(c)
        c["state"] = "reference_only"
        # Without an image file nobody decides anything, and `status` does not even count the
        # item as having a preview. The public thumbnail of the source is already enough for that.
        reference_poster(ledger, c)
        preview_mode = "reference_only"
    if c["preview"].get("warning"):
        record_warning("PREVIEW_LIMITATION", c["preview"]["warning"])
    if args.narration is not None:
        c["narration"] = args.narration
    if args.reason is not None:
        c["match"]["reason"] = args.reason
    approval_invalidated = False
    if context_before != signature(c):
        c["approval"] = pending_approval()
        c.pop("review", None)
        c["state"] = "awaiting_approval" if c.get("local_path") else "reference_only"
        approval_invalidated = True
    warn_missing_creator(c)
    return preview_mode, approval_invalidated


def _log_approve(args, c):
    """Log the `approve` decision for a candidate."""
    logs.event(
        _log,
        logging.INFO,
        "approve",
        candidate=c["id"],
        channel=args.channel,
        revision=c["segment"]["revision"],
        by_present=bool((args.by or "").strip()),
        statement_present=bool((args.statement or "").strip()),
    )


def _log_permit(c, permit_route, permit_preset_name):
    """Log the `permit` route (preset/declaration/evidence) used for the candidate."""
    logs.event(_log, logging.INFO, "permit", candidate=c["id"], route=permit_route, preset=permit_preset_name)


def _log_reject(c):
    """Log the rejection of a candidate, with the reason (if there is one) and what was invalidated."""
    rejection = c.get("rejection") or {}
    logs.event(
        _log,
        logging.INFO,
        "reject",
        candidate=c["id"],
        had_review=bool(rejection.get("invalidated_review")),
        reason_present=bool(rejection.get("reason")),
        output_cleared=True,
    )


def _log_preview(c, approval_invalidated, preview_mode):
    """Log the generation of a preview and, if the previous approval was dropped, the matching warning."""
    if approval_invalidated:
        logs.event(
            _log,
            logging.INFO,
            "approval_invalidated",
            candidate=c["id"],
            reason="segment_changed",
            revision=c["segment"]["revision"],
        )
    logs.event(
        _log,
        logging.INFO,
        "preview",
        candidate=c["id"],
        start_s=c["segment"]["start_s"],
        end_s=c["segment"]["end_s"],
        revision=c["segment"]["revision"],
        mode=preview_mode,
    )


def _log_candidate_command(cmd, args, c, extra):
    """Log approve/permit/reject/preview; never let a log failure bring down the command.

    `extra` = {permit_route, permit_preset_name, approval_invalidated, preview_mode}.
    """
    try:
        if cmd == "approve":
            _log_approve(args, c)
        elif cmd == "permit":
            _log_permit(c, extra["permit_route"], extra["permit_preset_name"])
        elif cmd == "reject":
            _log_reject(c)
        elif cmd == "preview":
            _log_preview(c, extra["approval_invalidated"], extra["preview_mode"])
    except Exception:  # noqa: BLE001, S110 -- pylint: disable=broad-exception-caught
        # logging must never break a command
        pass


def _execute_candidate_command(cmd, args, config, rules, ledger):
    """Shared pipeline of preview/approve/permit/reject/fetch/remember for a single candidate."""
    _validate_scan_flags(cmd, args)
    bulk = _bulk_candidate_result(cmd, args, ledger, rules)
    if bulk is not None:
        return bulk
    c = ledger.get(args.candidate)
    _validate_candidate_guard(c, rules, cmd)
    if cmd == "remember":
        from getbrolls.memory import remember

        return remember(ledger, c, args.decision, args.reason, args.by)
    if cmd == "preview" and args.scan:
        return scan_candidate(ledger, c, config)
    _apply_start_end(cmd, c, args)
    # Defaults for the audit-trail fields the elif branches below fill in;
    # only used after the shared save at the end of this function, for logging.
    permit_route = None
    permit_preset_name = None
    preview_mode = None
    approval_invalidated = False
    if cmd == "approve":
        # After `_apply_start_end`: a new range in `approve` drops the
        # preview, and a shot that nobody saw cannot be approved.
        _refuse_ungated_approval(c, rules)
        approve(c, args.by, args.channel, args.statement)
    elif cmd == "permit":
        permit_route, permit_preset_name = _apply_permit(c, args, rules)
    elif cmd == "reject":
        mark_rejected(c, getattr(args, "reason", None))
    elif cmd == "preview":
        preview_mode, approval_invalidated = _apply_preview(c, args, ledger, config)
    elif cmd == "fetch":
        return _apply_fetch(args, ledger, c)
    # The journal tells the decision given in the chat apart from the one that came signed by the Storyboard.
    ledger.save("approve-chat" if cmd == "approve" and args.channel == "chat" else cmd, c)
    render(ledger)
    _log_candidate_command(
        cmd,
        args,
        c,
        {
            "permit_route": permit_route,
            "permit_preset_name": permit_preset_name,
            "approval_invalidated": approval_invalidated,
            "preview_mode": preview_mode,
        },
    )
    if cmd == "preview":
        # Absolute paths for the agent to open the exact files the Storyboard shows.
        # They live only in this response, never in the manifest.
        return {**c, "files": preview_files(ledger, c)}
    return c
