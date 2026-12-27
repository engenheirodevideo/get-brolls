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
from pathlib import Path

from . import _paths, json_read, logs
from .models import approve, empty_output, now, pending_approval, signature
from .sdk import jsonschema, schemas

_log = logs.get(__name__.rsplit(".", 1)[-1])


# Fields of the decision that define the epoch: keys added later (channel, statement)
# must not invalidate a board already exported.
EPOCH_FIELDS = ("status", "by", "at", "revision")


def review_epoch(candidate):
    """Bind an exported decision to the approval/review it was based on."""
    approval = candidate["approval"]
    return hashlib.sha256(
        json.dumps(
            [
                {key: approval.get(key) for key in EPOCH_FIELDS},
                candidate.get("review"),
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def legacy_review_epoch(candidate):
    """Epoch as 2.3.x computed it: the whole `approval` dictionary.

    A board exported before 2.4 carries that value; accepting it on import avoids
    discarding human decisions already made only because the formula changed.
    """
    return hashlib.sha256(
        json.dumps([candidate["approval"], candidate.get("review")], sort_keys=True).encode()
    ).hexdigest()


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
    files = [p for p in folder.glob("*.json") if _paths.strict_is_file(p)]
    if not files:
        return None
    return max(files, key=_review_sort_key)


def _import_review_result(review_state):
    """Collapse the five review states into the three audit-trail outcomes."""
    if review_state in ("approved", "rejected"):
        return review_state
    return "pending"


# Limit of the decisions file: the page saves much less than this.
_REVIEW_MAX_BYTES = 2000000
_TOO_LARGE = (
    "This decisions file is over the limit of 2 MB. It does not look like the one the page saved. "
    "Check that you pointed to the right getbrolls-review.json."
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
    path = Path(file)
    if path.stat().st_size > _REVIEW_MAX_BYTES:
        raise ValueError(_TOO_LARGE)
    return path


def _read_review_file(path):
    """The JSON of the decisions file through the single reader (2 MB limit, depth, NaN, surrogates).

    Refused JSON is invalid data (`ValueError`, INVALID_DATA); a folder, FIFO or device in place of the
    file is an I/O problem (`OSError`, IO_ERROR), as the direct read already did for a folder."""
    try:
        return json_read.read(path, max_bytes=_REVIEW_MAX_BYTES)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        if exc.reason == "too_large":
            raise ValueError(_TOO_LARGE) from None
        raise ValueError(
            "This decisions file is not valid JSON. Go back to the Storyboard page, "
            "click “Save decisions” and import the new file."
        ) from None


def _load_review_items(ledger, path):
    """Read and validate the whole decisions file (version, collection, schema); return the items."""
    data = _read_review_file(path)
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
        or data.get("project") != project_id(ledger)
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


def _stale_item_skip(item, c):
    """`(reason, detail)` if the decision no longer holds for the current shot; otherwise `None`."""
    if item.get("signature") != signature(c):
        return (
            "signature_mismatch",
            "Shot " + c["id"] + " changed after you decided (range or source). "
            "Run `review` again and decide this one again.",
        )
    if item.get("reviewEpoch") not in (review_epoch(c), legacy_review_epoch(c)):
        return (
            "stale_epoch",
            "The decision for shot " + c["id"] + " is from an earlier version of the collection: "
            "something changed after you decided. Nothing was lost. "
            "Run `review` again and confirm this shot.",
        )
    return None


def _decision_fields_skip(c, state, comment, suggestion):
    """`(reason, detail)` if the state, comment or link of the item is invalid; otherwise `None`."""
    if state not in ("pending", "approved", "changes", "alternative", "rejected"):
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
    if state in ("changes", "alternative") and not comment.strip():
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


def _left_pending(c, state, comment, suggestion):
    """True if the person did not touch the shot: still pending, with the comment and link already stored."""
    stored = c.get("review") or {}
    return (
        (state, c["approval"]["status"], stored.get("state", "pending")) == ("pending", "pending", "pending")
        and comment == stored.get("comment", "")
        and suggestion == stored.get("suggestion", "")
    )


def _apply_decision(c, state, by, rules):
    """Apply the valid decision to `c`; return `(reason, detail)` if the rules block it, otherwise `None`."""
    if state == "approved":
        from .rules import allowed

        if rules is not None and not allowed(c, rules):
            return ("invalid_item", "Shot " + c["id"] + " is blocked by your current rules.")
        try:
            approve(c, by, "storyboard")
        except ValueError as exc:
            # The page offers Approve on every shot, even on one that was never previewed: only that one waits.
            return (
                "invalid_item",
                "Shot " + c["id"] + f" was not approved. {exc} "
                "Run `preview` on this shot, then `review`, and decide it on the new page.",
            )
    elif state == "rejected":
        # Same transition as the CLI `reject` command, recorded with the reviewer.
        c["approval"] = {"status": "rejected", "by": by, "at": now(), "revision": None}
        c["state"] = "rejected"
        # Same reset as `commands.mark_rejected`: an already-fetched candidate must
        # stop counting as delivered/verified once rejected here too.
        c["output"] = empty_output()
    else:
        c["approval"] = pending_approval()
        c["state"] = "awaiting_approval"
    return None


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
    items = _load_review_items(ledger, path)
    logs.event(_log, logging.INFO, "review_file_selected", name=path.name, candidates=len(items))
    changes = []
    skipped = []
    seen = set()
    item_log = []
    for item in items:
        _check_item_identity(item, seen)
        c = copy.deepcopy(ledger.get(item["id"]))
        state = item.get("state")
        comment = item.get("comment", "")
        suggestion = item.get("suggestion", "")
        skip = _stale_item_skip(item, c) or _decision_fields_skip(c, state, comment, suggestion)
        # An untouched shot stays exactly as it is: a new review would change its epoch, and the page
        # that is still open could not save a decision for it afterwards.
        if skip is None and not _left_pending(c, state, comment, suggestion):
            c["review"] = {
                "state": state,
                "comment": comment,
                "suggestion": suggestion,
                "by": by,
                "at": now(),
                "signature": signature(c),
            }
            skip = _apply_decision(c, state, by, rules)
        if skip is not None:
            skipped.append({"id": c["id"], "reason": skip[0], "detail": skip[1]})
            continue
        item_log.append((c["id"], state))
        changes.append(c)
    if not changes:
        # Nothing applied: the command fails and says, item by item, what stopped each one.
        raise ValueError("No decision could be imported. " + " ".join(entry["detail"] for entry in skipped))
    # Only what passed the whole validation reaches the disk, in a single record.
    updates = {c["id"]: c for c in changes}
    ledger.data["items"] = [updates.get(c["id"], c) for c in ledger.data["items"]]
    ledger.save_many("import-review", changes)
    _log_import_review(file_source, item_log, skipped)
    return {
        "imported": len(changes),
        "skipped": skipped,
        "by": by,
        "file": str(path),
        "review": str(ledger.root / "review.html"),
    }
