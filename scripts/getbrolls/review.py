"""Storyboard review exchange. Human decisions never grant media usage rights."""

# pylint: disable=missing-function-docstring,too-many-locals,broad-exception-caught
# pylint: disable=too-many-branches,too-many-statements
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import copy
import errno
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from . import _paths, json_read, labels, logs
from .models import approve, change_asked, now, pending_approval, reject, shown_review, signature
from .redaction import one_line, visible
from .sdk import jsonschema, schemas

_log = logs.get(__name__.rsplit(".", 1)[-1])


# Fields of the decision that define the epoch: keys added later (channel, statement)
# must not invalidate a board already exported.
EPOCH_FIELDS = ("status", "by", "at", "revision")


# What the page can say about a shot.
DECISION_STATES = ("pending", "approved", "changes", "alternative", "rejected")


PREVIEW_ARTIFACTS = ("gif_path", "contact_sheet_path", "poster_path")


def _has_preview(c):
    return any((c.get("preview") or {}).get(key) for key in PREVIEW_ARTIFACTS)


def _is_plugin_candidate(c):
    from .providers import BUILTIN_CAPABILITIES

    return c.get("provider") not in BUILTIN_CAPABILITIES


def _plugin_nothing_seen(c):
    """Plugin candidate with nothing that the person could have seen: no local
    preview, no `poster_url` and no `embed_url`. A built-in source never gets here."""
    preview = c.get("preview") or {}
    return _is_plugin_candidate(c) and not (_has_preview(c) or preview.get("poster_url") or preview.get("embed_url"))


def approval_gate(c, rules, *, bulk, by_id):
    """Why this candidate cannot be approved now, or None if it can.

    A single gate for `approve --candidate ID`, for the batch (`--all`, several IDs) and for a decision that comes
    from the Storyboard (`import-review`, which decides shot by shot, like a single ID): with nothing that the
    person has seen, with no preview, blocked by the rules or with no range, the approval is not valid on any
    path. `bulk` says whether the item comes in a batch; `by_id`, whether the person named it by ID (`--candidate`,
    once or several times). Three differences are there on purpose:

    - in a batch only the preview written to disk counts; with a single ID, the thumbnail or the
      embed that a plugin source showed counts too (`docs/SDK.md`);
    - an approved item is left out of the batch, so that the batch does not sign again what is already valid;
    - a rejected item, or one with a change request that nobody answered yet, is left out only of `--all`: the
      explicit ID, one or several, can approve it, and the batch without IDs never approves what the person
      dropped or sent back.
    """
    from .rules import allowed

    status = (c.get("approval") or {}).get("status")
    checks = [
        (_plugin_nothing_seen(c), "the plugin's source has nothing to show (no preview, poster_url or embed_url)"),
        (
            not _has_preview(c) and (bulk or not _is_plugin_candidate(c)),
            "it has no preview; run preview first",
        ),
        (rules is not None and not allowed(c, rules), "it is blocked by your current rules"),
    ]
    if not by_id:
        checks.append((status == "rejected", "it was rejected by a human decision"))
        checks.append(
            (change_asked(c), "the person asked for a change in it; make the change, or approve it by its ID")
        )
    if bulk:
        checks.append(
            (
                status == "approved" and c["approval"].get("signature") == signature(c),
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


def _digest(parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _epoch_parts(candidate):
    approval = candidate["approval"]
    return [{key: approval.get(key) for key in EPOCH_FIELDS}, candidate.get("review")]


def review_epoch(candidate):
    """Bind an exported decision to the approval/review it was based on.

    A page of 2.6.5 showed a shot rejected in the chat as pending, and the browser keeps what a page showed for
    as long as the epoch is the same. That shot has an epoch of its own here, so that the kept "pending" does
    not come back over the rejection.
    """
    parts = _epoch_parts(candidate)
    if candidate["approval"]["status"] == "rejected":
        review = candidate.get("review") or {}
        if (review.get("state"), review.get("signature")) != ("rejected", signature(candidate)):
            parts.append("rejected")
    return _digest(parts)


def legacy_review_epoch(candidate):
    """Epoch as 2.3.x computed it: the whole `approval` dictionary.

    A board exported before 2.4 carries that value; accepting it on import avoids
    discarding human decisions already made only because the formula changed.
    """
    return _digest([candidate["approval"], candidate.get("review")])


def project_id(ledger):
    """Stable id of the project (it survives a copy of the folder to another person or machine).

    With `project.json` (layout 1), its id wins and is copied to a manifest that does not
    have a `project_id` yet: a single identity. Without it, the manifest keeps a uuid
    created the first time. An invalid `project.json` raises `ValueError`.
    """
    from . import layout

    declared = layout.project_id(ledger.root.parent)
    if declared is not None:
        if "project_id" not in ledger.data:
            ledger.data["project_id"] = declared
            ledger.save("project_identity")
        return declared
    if "project_id" not in ledger.data:
        import uuid

        ledger.data["project_id"] = str(uuid.uuid4())
        ledger.save("project_identity")
    return ledger.data["project_id"]


def enhance(page, ledger, records):
    payload = (
        json.dumps(
            {
                "type": "getbrolls-review",
                "templateVersion": schemas.version("review_decisions"),
                "project": project_id(ledger),
                "items": records,
            },
            ensure_ascii=False,
        )
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    css = _paths.data_path("assets", "review.css").read_text(encoding="utf-8")
    js = _paths.data_path("assets", "review.js").read_text(encoding="utf-8")
    return page.replace("</style>", css + "</style>").replace(
        "</body>",
        "<script>window.GETBROLLS_REVIEW=" + payload + ";</script><script>" + js + "</script></body>",
    )


# Name that `serve.py::save_review` writes: a clock stamp, and a numeric `-N`
# when two decisions fall in the same second. No suffix == the first of that
# second (equivalent to `-0`), not the most recent.
_REVIEW_FILENAME = re.compile(r"(?P<stamp>\d{8}-\d{6})(?:-(?P<suffix>\d+))?\.json")


def _review_sort_key(path):
    # The name closes every tie (`x.json` and `x-0.json` are the same second and position):
    # the latest file never depends on the order the file system lists the folder.
    match = _REVIEW_FILENAME.fullmatch(path.name)
    if not match:
        return (path.stat().st_mtime, path.name, -1, path.name)
    return (path.stat().st_mtime, match.group("stamp"), int(match.group("suffix") or 0), path.name)


def latest_review_file(root):
    """Most recent decision saved by the page itself in `brolls/reviews/`.

    The local server writes one file each time the person clicks “Save
    decisions”; the newest is what the person just decided. On file systems
    with a coarse mtime, two decisions of the same second tie on the time: the
    tiebreaker uses the numeric `-N` suffix of the name, not the raw alphabetical order
    (where `-1.json` would come before `.json`, choosing the wrong decision).
    """
    folder = Path(root) / "reviews"
    if not _paths.strict_is_dir(folder):
        return None
    # `iterdir` and not `glob`: `glob` takes a folder that cannot be read for an empty one, and the person would be
    # told to decide again what is already saved there.
    files = [p for p in folder.iterdir() if p.suffix.lower() == ".json" and _paths.strict_is_file(p)]
    if not files:
        return None
    return max(files, key=_review_sort_key)


def _import_review_result(review_state):
    """Collapse the five review states into the three audit-trail outcomes."""
    if review_state in ("approved", "rejected"):
        return review_state
    return "pending"


# What the server takes from the page, and the size of the file that it writes.
MAX_SAVE_BYTES = 2000000
# What is read: the file that the page downloads, and the ones that versions up to 2.6.5 saved, are indented, which
# makes them larger than what the page sent.
MAX_REVIEW_BYTES = 2 * MAX_SAVE_BYTES
_TOO_LARGE = (
    "This decisions file is over the limit of 4 MB. It does not look like the one the page saved. "
    "Check that you pointed to the right getbrolls-review file."
)


def _resolve_review_file(ledger, file):
    """Decisions file to import: the explicit one or the most recent one in the `reviews/` folder."""
    if file is None:
        found = latest_review_file(ledger.root)
        if found is None:
            raise ValueError(
                "No saved decisions were found in "
                + str(Path(ledger.root) / "reviews")
                + ". Open the Storyboard (`serve --background`), click “Save decisions” "
                "and run this command again, or point to the file with --file."
            )
        file = found
    if not str(file).strip():
        raise ValueError(
            "--file cannot be empty: give the path of the decisions file, or leave it out to import the last one saved."
        )
    path = labels.expanded(file)
    if path.stat().st_size > MAX_REVIEW_BYTES:
        raise ValueError(_TOO_LARGE)
    return path


def _read_review_file(path):
    """The JSON of the decisions file through the single reader (4 MB limit, depth, NaN, surrogates).

    Refused JSON is invalid data (`ValueError`, INVALID_DATA); a folder, FIFO or device in place of the
    file is an I/O problem (`OSError`, IO_ERROR), as the direct read already did for a folder."""
    try:
        return json_read.read(path, max_bytes=MAX_REVIEW_BYTES)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        if exc.reason == "too_large":
            raise ValueError(_TOO_LARGE) from None
        raise ValueError(
            "This decisions file is not valid JSON. Go back to the Storyboard page, "
            "click “Save decisions” and import the new file."
        ) from None


def review_items(data, project):
    """Validate a whole decisions file (version, collection, schema, identity of each shot); return the items.

    The server asks the same before it saves: what it accepts can be imported."""
    supported = schemas.version("review_decisions")
    declared = data.get("templateVersion") if isinstance(data, dict) else None
    if (
        isinstance(data, dict)
        and data.get("type") == "getbrolls-review"
        and type(declared) is int
        and declared > supported
    ):
        raise ValueError(
            "This decisions file was written by a newer version of getbrolls "
            f"(templateVersion {declared}); update before you continue."
        )
    # `type(...) is not int` keeps `True` (`== 1`) and a float like `2.0` (`== 2`)
    # from passing as the real int, mirroring `ledger.validate_manifest`'s strictness.
    if (
        not isinstance(data, dict)
        or data.get("type") != "getbrolls-review"
        or type(data.get("templateVersion")) is not int
        or data.get("templateVersion") != supported
        or data.get("project") != project
    ):
        raise ValueError(
            "This decisions file belongs to another collection. Open the page of this folder "
            "with `review`, decide there and save again."
        )
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError(
            "The decisions file is empty. Go back to the page, decide the shots and click “Save decisions”."
        )
    problems = jsonschema.errors(data, schemas.load("review_decisions"))
    if problems:
        raise ValueError("This decisions file does not match the format: " + "; ".join(problems[:5]))
    seen = set()
    for item in items:
        _check_item_identity(item, seen)
    return items


def _check_item_identity(item, seen):
    """Fail the whole file if the shot comes without an id, repeated or without a signature."""
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            "One shot in the decisions file has no identification. "
            "Go back to the page, save again and import the new file."
        )
    if item["id"] in seen:
        raise ValueError(
            "Shot " + item["id"] + " appears twice in the decisions file. "
            "Go back to the page and save again, without joining files."
        )
    seen.add(item["id"])
    if "signature" not in item or "reviewEpoch" not in item:
        # The signature itself is missing: the file did not come from the board of this collection.
        raise ValueError(
            "Shot " + item["id"] + " has no signature in the decisions file: either something "
            "changed after you decided, or the file did not come from this page. "
            "Run `review` again and save the decisions from the new page."
        )


def _on_this_version(item, c):
    """Was the page made after the last decision on record about this shot, as far as its epoch says?"""
    # In the middle, the epoch that a page of 2.6.5 has for a shot rejected in the chat.
    return item.get("reviewEpoch") in (review_epoch(c), _digest(_epoch_parts(c)), legacy_review_epoch(c))


def _instant(value):
    """`value` (an ISO text with its time zone) as a time that can be compared; `None` for anything else."""
    try:
        found = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else None


def _before_a_rejection_of_265(item, c):
    """Can the decision be older than a rejection that the epoch does not show?

    Up to 2.6.5 a rejection made in the chat wrote its time only in `rejection`, so a file saved before a second one
    still has the epoch of the record. There, only the time of the decision tells which one is newer; without that
    time (the page of 2.6.5 forgot it when it was loaded again) the rejection stays, and the person decides again."""
    rejected_at = (c.get("rejection") or {}).get("at")
    if not rejected_at or c["approval"].get("at") == rejected_at:
        return False
    rejected, decided = _instant(rejected_at), _instant(item.get("updatedAt"))
    return rejected is None or decided is None or decided < rejected


def _named(item):
    """What the person decided, for a message that says that it was not recorded."""
    state, comment, _link = _fields(item)
    said = f': "{one_line(comment)}"' if comment.strip() else ""
    return "" if item.get("state") not in DECISION_STATES else f" ({state}{said})"


def _stale_item_skip(item, c):
    """`(reason, detail)` if the decision no longer holds for the current shot; otherwise `None`."""
    if item.get("signature") != signature(c):
        return (
            "signature_mismatch",
            "Shot " + c["id"] + " changed after you decided (range or source). "
            "Run `review` again and decide this one again.",
        )
    if _on_this_version(item, c) and not _before_a_rejection_of_265(item, c):
        return None
    # The same decision, and it was an import that recorded it: this file, or another save of the same page.
    if item.get("state") in DECISION_STATES and _fields(item) == _fields(c.get("review") or {}) == _fields(
        shown_review(c)
    ):
        return (
            "already_imported",
            "Shot " + c["id"] + " already has this decision on record: it was not recorded again, "
            "and nothing has to be confirmed.",
        )
    return (
        "stale_epoch",
        "The decision for shot " + c["id"] + _named(item) + " is from an earlier version of the collection: "
        "something changed after you decided. Nothing was lost. "
        "Run `review` again, reload the page and confirm this shot.",
    )


def _decision_fields_skip(c, state, comment, suggestion):
    """`(reason, detail)` if the state, comment or link of the item is invalid; otherwise `None`."""
    if state not in DECISION_STATES:
        return (
            "invalid_item",
            "Unknown decision for shot " + c["id"] + ". Use the Storyboard page "
            "to decide; do not edit the decisions file by hand.",
        )
    if (
        not isinstance(comment, str)
        or not isinstance(suggestion, str)
        or len(comment) > 10000  # noqa: PLR2004 - character cap of the comment field
        or len(suggestion) > 2000  # noqa: PLR2004 - character cap of the suggestion field
    ):
        return (
            "invalid_item",
            "The comment or the link of shot " + c["id"] + " is too large "
            "(limits of 10,000 and 2,000 characters). Shorten it and save again.",
        )
    if state in ("changes", "alternative") and not visible(comment).strip():
        return (
            "invalid_item",
            "Shot " + c["id"] + " still needs a note on what to change. Open the page, "
            "write one line in the change request and save again.",
        )
    if suggestion:
        from .http import public_url

        if not public_url(suggestion):
            return (
                "invalid_item",
                "The link you pasted in shot " + c["id"] + " must be a public "
                "https address, with no password or access code. "
                "Fix the link or delete it, and save again.",
            )
    return None


def _fields(decision):
    """`(state, comment, link)` of a decision, read as the page reads and saves it.

    The link belongs to the request for another video: the page leaves it out of every other state.
    """
    state, comment, link = (decision.get(key) for key in ("state", "comment", "suggestion"))
    state = state if state in DECISION_STATES else "pending"
    link = link if isinstance(link, str) and state == "alternative" else ""
    return state, visible(comment) if isinstance(comment, str) else "", link


def _given(item, c):
    """What the page was given for this shot; a file without it is compared with what the project holds now.

    Without it, nothing tells a shot left pending from a decision taken back: pending is then never a decision.
    """
    if isinstance(item.get("review"), dict):
        return item["review"]
    return {**shown_review(c), "state": "pending"} if item.get("state") == "pending" else shown_review(c)


def _recorded_over(item, c):
    """Did an import record, after this page was made, a decision that is still the one in force for the same shot?"""
    review = c.get("review") or {}
    return (
        item.get("signature") == signature(c)
        and not _on_this_version(item, c)
        and _fields(review) == _fields(shown_review(c))
        and c["approval"].get("channel") != "chat"
    )


def decided_at(c):
    """When the person made the decision in force: on the page, if an import recorded it; `None` when nobody decided.

    The page needs it to tell a choice that this record already has from one made later, which no import has seen."""
    review, approval = c.get("review") or {}, c["approval"]
    rejected = (c.get("rejection") or {}).get("at")
    in_chat = approval.get("channel") == "chat" or (rejected is not None and rejected == approval.get("at"))
    if review.get("decided_at") and not in_chat and _fields(review) == _fields(shown_review(c)):
        return review["decided_at"]
    return approval.get("at") or review.get("at")


def _untouched(item, c):
    """True if the person decided nothing about this shot on the page: it comes back as the page got it.

    Every saved item carries in `review` what the page was given. A decision made and then taken back in the
    same tab comes back like that too, but with a time (`updatedAt`): if an import recorded it in between, the
    shot is not passed over, so that the person hears that the record still has it. The page says `null` when nobody
    touched the shot. Up to 2.6.5 it forgot the time when it was loaded again: a file with no `updatedAt` at all does
    not say which of the two it is, so the shot is not passed over either when an import decided it meanwhile.
    """
    given = _given(item, c)
    state, comment, link = _fields(given)
    saved = (item.get("state"), visible(item.get("comment", "")), item.get("suggestion", ""))
    # A page of 2.6.5 sends the stored link back in every state.
    if saved not in ((state, comment, link), (state, comment, given.get("suggestion"))):
        return False
    if (state, comment, link) == _fields(shown_review(c)):
        return True
    return not item.get("updatedAt") and ("updatedAt" in item or not _recorded_over(item, c))


def _apply_decision(c, state, by, rules):
    """Apply the valid decision to `c`; return `(reason, detail)` if the rules block it, otherwise `None`."""
    if state == "approved":
        from .rules import allowed

        if rules is not None and not allowed(c, rules):
            return ("invalid_item", "Shot " + c["id"] + " is blocked by your current rules.")
        # The page offers Approve on every shot, even on one that was never previewed: only that one waits.
        reason = approval_gate(c, rules, bulk=False, by_id=True)
        if reason is not None:
            return (
                "invalid_item",
                "Shot " + c["id"] + f" was not approved: {reason}. "
                "After the preview, run `review` and decide this shot on the new page.",
            )
        approve(c, by, "storyboard")
    elif state == "rejected":
        # Same transition as the CLI `reject` command, recorded with the reviewer.
        reject(c, by)
    else:
        c["approval"] = pending_approval()
        # The reason of a rejection goes away with it, as in `invalidate_approval`.
        c.pop("rejection", None)
        c["state"] = "awaiting_approval"
    return None


def _record_item(item, c, by, rules, applied):
    """Record in `c` what the person changed about it; return `(reason, detail)` if it cannot be recorded.

    Only a state chosen on the page is a decision. With just a new comment or link, the approval or the
    rejection stays as it was given: name, words, channel and date.
    """
    decision = item["state"] != _fields(_given(item, c))[0]
    said = {
        "state": item["state"] if decision else shown_review(c)["state"],
        "comment": visible(item.get("comment", "")),
        "suggestion": item.get("suggestion", ""),
    }
    made = {"decided_at": item["updatedAt"]} if _instant(item.get("updatedAt")) else {}
    c["review"] = {**said, "by": by, "at": now(), **made, "signature": signature(c)}
    refused = _apply_decision(c, item["state"], by, rules) if decision else None
    if refused is None:
        applied.append({"id": c["id"], **said, "decision": decision})
    return refused


def _refuse_empty_import(skipped):
    """Nothing was recorded: the command fails and says, item by item, what stopped each one."""
    from .runtime import record_skipped

    record_skipped(skipped)
    refused = [entry["detail"] for entry in skipped if entry["reason"] != "already_imported"]
    known = len(skipped) - len(refused)
    if not refused:
        raise ValueError(
            "There is nothing new to import: the decisions of this file are already on record in the project. "
            "Nothing was recorded twice, and nothing has to be confirmed again. If something else was decided on "
            "the page after that, save the decisions there again and repeat this command."
        )
    tail = f" Another {known} of this file {'was' if known == 1 else 'were'} already on record." if known else ""
    raise ValueError("No decision could be imported. " + " ".join(refused) + tail)


def _log_import_review(file_source, item_log, skipped):
    try:
        for cid, review_state in item_log:
            logs.event(
                _log,
                logging.INFO,
                "import_review_item",
                candidate=cid,
                result=_import_review_result(review_state),
                skip_code=None,
            )
        for entry in skipped:
            logs.event(
                _log,
                logging.WARNING,
                "import_review_item",
                candidate=entry["id"],
                result="skipped",
                skip_code=entry["reason"],
            )
        logs.event(
            _log,
            logging.INFO,
            "import_review",
            file_source=file_source,
            applied=len(item_log),
            skipped=len(skipped),
            rejected_file=any(review_state == "rejected" for _, review_state in item_log),
        )
    except Exception:  # noqa: BLE001, S110 - logging must never break a command
        pass


def import_review(ledger, file, by, rules=None):
    """Import the decisions saved by the review page; return the summary and what was skipped."""
    if not by.strip():
        raise ValueError('Say who reviewed: add --by "your name" to the command.')
    file_source = "explicit" if file is not None else "latest"
    path = _resolve_review_file(ledger, file)
    items = review_items(_read_review_file(path), project_id(ledger))
    logs.event(_log, logging.INFO, "review_file_selected", name=path.name, candidates=len(items))
    changes = []
    skipped = []
    applied = []
    unchanged = 0
    for item in items:
        c = copy.deepcopy(ledger.get(item["id"]))
        # An untouched shot stays exactly as it is, even if it was decided elsewhere in the meantime: what the page
        # was given is not a decision of whoever saves it.
        if _untouched(item, c):
            unchanged += 1
            continue
        skip = (
            _stale_item_skip(item, c)
            or _decision_fields_skip(c, item.get("state"), item.get("comment", ""), item.get("suggestion", ""))
            or _record_item(item, c, by, rules, applied)
        )
        if skip is not None:
            skipped.append({"id": c["id"], "reason": skip[0], "detail": skip[1]})
            continue
        changes.append(c)
    if skipped and not changes:
        _refuse_empty_import(skipped)
    if changes:
        # Only what passed the whole validation reaches the disk, in a single record.
        updates = {c["id"]: c for c in changes}
        ledger.data["items"] = [updates.get(c["id"], c) for c in ledger.data["items"]]
        ledger.save_many("import-review", changes)
    _log_import_review(file_source, [(row["id"], row["state"]) for row in applied], skipped)
    return {
        "imported": len(changes),
        "applied": applied,
        "unchanged": unchanged,
        "skipped": skipped,
        "by": by,
        "file": str(path),
        "review": str(ledger.root / "review.html"),
    }
