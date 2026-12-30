# pylint: disable=missing-module-docstring,missing-function-docstring
# Legacy: occurrences that already existed in `now`, `candidate`, `signature` and
# `id_stem` (body identical to the code before 2.6.0); the module already had no docstring.

import hashlib
import json
import math
import re
from datetime import UTC, datetime

from . import vocab
from .sdk import schemas

# Re-export: the candidate states live in the shared vocabulary.
CANDIDATE_STATES = vocab.CANDIDATE_STATES


def now():
    return datetime.now(UTC).isoformat()


def pending_approval(at=None):
    """Return the blank `approval` block, waiting for a human decision.

    `at` is the moment of a change that kept the range, and so the revision: only this time tells the pages and the
    decision files from before the change apart from the later ones, even if the change is undone."""
    return {"status": "pending", "by": None, "at": at, "revision": None}


def reject(c, by=None):
    """Record the rejection in a whole new `approval` block; return its time.

    Nothing of the block that was there stays: not the name, the words or the signature of an approval, and not the
    time of an earlier rejection, which would let a file saved before this one still count."""
    at = now()
    if c["approval"].get("status") != "rejected":
        c.pop("rejection", None)  # the reason of a rejection that something undid (up to 2.6.5 it could stay)
    c["approval"] = {"status": "rejected", "by": by, "at": at, "revision": None}
    c["state"] = "rejected"
    # A candidate already collected cannot go on counting as delivered/verified after it is rejected: clear
    # `output`, without touching the clip in brolls/ or `segment.revision`.
    c["output"] = rejected_output(c)
    return at


def withdraw_decision(c):
    """What the person saw changed inside the same range: nobody has decided about this version of the shot yet."""
    c["approval"] = pending_approval(now())
    c.pop("review", None)
    c.pop("rejection", None)


def candidate(provider, source_id, title, source_url=None):
    return {
        "schema_version": schemas.version("candidate"),
        "id": f"{provider}:{source_id}",
        "provider": provider,
        "source_id": str(source_id),
        "source_url": source_url,
        "title": title,
        "creator": {"name": None, "url": None},
        "query": None,
        "collected_at": now(),
        "match": {"kind": "literal", "reason": None},
        "media": {"duration_s": None, "width": None, "height": None, "fps": None},
        "preview": {
            "poster_path": None,
            "contact_sheet_path": None,
            "embed_url": None,
            "seek_mode": "unknown",
        },
        "segment": {"start_s": None, "end_s": None, "revision": 0},
        "rights": {
            "status": "unknown",
            "license_name": None,
            "license_url": None,
            "evidence": [],
            "attribution": None,
        },
        "acquisition": {"status": "unavailable", "method": None, "evidence": []},
        "approval": {"status": "pending", "by": None, "at": None, "revision": None},
        "output": {"path": None, "sha256": None, "verified": False},
        "state": "candidate",
        "errors": [],
    }


def signature(c):
    return hashlib.sha256(
        json.dumps(
            [
                c["id"],
                c["provider"],
                c["source_id"],
                c["source_url"],
                c.get("local_sha256"),
                c.get("local_start_s", 0),
                c["segment"],
                c.get("narration"),
                c.get("match", {}).get("reason"),
                c.get("asset_type", "video"),
                c.get("format", {}).get("target", "native"),
                c.get("preview_scope", "broll"),
                c.get("context_image_sha256"),
                c.get("full_preview_sha256"),
                c.get("title"),
                c.get("creator", {}).get("name"),
                c.get("captured_at"),
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def id_stem(candidate_id):
    return hashlib.sha256(candidate_id.encode()).hexdigest()[:16]


# What a URL, a Markdown link or a file system of any computer reads as something other than a part of a name.
_UNSAFE_IN_NAME = r'\\%?#;:*<>"|/\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff'
_MEDIA_PATH = re.compile(rf"(?:previews|clips)(?:/(?![. ])[^{_UNSAFE_IN_NAME}]+(?<! ))+")
MEDIA_NAME_RULE = (
    "A name cannot start with a dot or a space, end with a space, or have a line break or any of these characters: "
    '\\ % ? # ; : * < > " |'
)


def is_media_path(value):
    """Can the Storyboard show the file at `value`: named files inside `previews/` or `clips/`, and nothing else?"""
    return isinstance(value, str) and _MEDIA_PATH.fullmatch(value) is not None


def undecided(c):
    """Nobody approved, rejected or commented on this item: what the approval signs may still change."""
    return c["approval"].get("status") == "pending" and not c.get("review")


def empty_output():
    """Shape shared by every path that stops a manifest item pointing at a clip:
    `forget_clip` and `rejected_output` here."""
    return {"path": None, "sha256": None, "verified": False}


def forget_clip(c):
    """Take the clip of `c` out of the record, with the size and the length that `fetch` measured in it.

    The file stays on disk. A rejection keeps both (`rejected_output`): the same clip may come back."""
    c["output"] = empty_output()
    c.pop("output_media", None)


def cut_source(c):
    """What the clip of `c` is cut from: the working file, where it starts in the source, and the range."""
    return {
        "local_sha256": c.get("local_sha256"),
        "local_start_s": c.get("local_start_s", 0),
        "segment": dict(c["segment"]),
    }


def rejected_output(c):
    """`output` of a shot that the person rejected: no clip in the record.

    The sha256 of the clip stays, like the file itself, with what it was cut from: if the same range of the same
    file is approved again, `fetch` uses that clip, and only while it still has these bytes.
    """
    output = c.get("output") or {}
    cut_from = cut_source(c) if output.get("path") else output.get("cut_from")
    return {**empty_output(), "sha256": output.get("sha256"), **({"cut_from": cut_from} if cut_from else {})}


def invalidate_approval(c, bump_revision=False):
    """Shared core of invalidation: the approval goes back to pending, the review is removed,
    the output is cleared and the state becomes awaiting_approval. `bump_revision=True`
    increments `segment.revision` in place, without touching start_s/end_s or
    `preview`: that is what `sync_formats` (rules.py) needs. `set_segment`
    (below) rebuilds `preview` and rewrites the whole `segment` on its
    own, so it calls this with `bump_revision=False`.
    """
    c["approval"] = {"status": "pending", "by": None, "at": None, "revision": None}
    c.pop("review", None)
    # `rejection` exists if and only if the approval was rejected: going back to pending undoes it.
    c.pop("rejection", None)
    forget_clip(c)
    c["state"] = "awaiting_approval"
    if bump_revision:
        c["segment"]["revision"] += 1
    return c


# The frame rates that count for the shortest range: a video with fewer frames per second than this has its frames
# held on screen by the cut, and one that does not say its rate is taken for a film.
_SLOWEST_FPS, _UNKNOWN_FPS = 10, 24
_SAME_TIME_S = 0.001


def shortest_range(c):
    """The shortest range of this video, in seconds: two frames, because one always falls whole inside it."""
    fps = c["media"].get("fps")
    known = isinstance(fps, (int, float)) and fps > 0
    return 2 / max(_SLOWEST_FPS, fps if known else _UNKNOWN_FPS)


def set_segment(c, start, end):
    """Write the chosen range to the candidate, invalidating the approval if the range changed."""
    if not all(math.isfinite(x) for x in (start, end)) or start < 0 or end <= start:
        raise ValueError("The range is not valid: use finite seconds, 0 <= start < end.")
    duration = c["media"].get("duration_s")
    if duration and end > duration + 0.1:
        raise ValueError("The range goes past the end of the video.")
    if (start, end) != (c["segment"]["start_s"], c["segment"]["end_s"]):
        shortest = shortest_range(c)
        if end - start < shortest - _SAME_TIME_S:
            raise ValueError(
                "The range is too short: the shortest for this video is "
                f"{math.ceil(round(shortest * 100, 6)) / 100:g} s."
            )
        # `route_stage` (only in a candidate from a plugin route) is a fact of the source, not of the preview.
        c["preview"] = {
            k: v for k, v in c["preview"].items() if k in ("poster_url", "embed_url", "seek_mode", "route_stage")
        }
        invalidate_approval(c, bump_revision=False)
        c["segment"] = {
            "start_s": start,
            "end_s": end,
            "revision": c["segment"]["revision"] + 1,
        }
    return c


def approval_in_force(c):
    """Does a human approval cover `c` as it is now: this source, range, narration and reason?

    A record with no signature (a manifest written by hand) has nothing to compare: its status decides.
    """
    approval = c.get("approval") or {}
    if approval.get("status") != "approved":
        return False
    return approval.get("signature") is None or approval["signature"] == signature(c)


def shown_review(c):
    """The decision that the project holds for `c`: what the page shows, and what an import compares with.

    `approval` decides the state, whichever channel it came through; the review adds the comment and the link,
    and the state of a shot that is neither approved nor rejected while it is still about this same range.
    """
    review = c.get("review") or {}
    status = c["approval"]["status"]
    if status == "rejected" or (status == "approved" and c["approval"].get("signature") == signature(c)):
        state = status
    else:
        state = review.get("state", "pending") if review.get("signature") == signature(c) else "pending"
    return {**review, "state": state}


def change_asked(c):
    """Did the person ask for a change in this shot, or for another video, with no decision after that?"""
    return shown_review(c)["state"] in ("changes", "alternative")


def approve(c, by, channel="storyboard", statement=None):
    """Record the human decision already received, saying which channel it came through."""
    if c["segment"]["start_s"] is None and c.get("media", {}).get("kind") != "image":
        raise ValueError("Show and select a range before you approve.")
    if not by.strip():
        raise ValueError("Say who approved.")
    if channel not in ("chat", "storyboard"):
        raise ValueError("The approval channel is not valid: use chat or storyboard.")
    if statement is not None and not isinstance(statement, str):
        raise ValueError("The approval statement is not valid.")
    if channel == "chat" and not (statement or "").strip():
        raise ValueError("Approval in the chat needs --statement with the person's exact words.")
    c["approval"] = {
        "status": "approved",
        "by": by,
        "at": now(),
        "revision": c["segment"]["revision"],
        "channel": channel,
        "statement": statement or None,
        "signature": signature(c),
    }
    c["state"] = "approved"
    # A fresh approval supersedes any earlier rejection; keeping the old `rejection`
    # dict around would make the item look rejected and approved at once.
    c.pop("rejection", None)
    return c


def require_fetch(c):
    """Refuse `fetch` without a valid human approval or without recorded conditions of use."""
    if c["approval"]["status"] != "approved" or c["approval"].get("signature") != signature(c):
        raise ValueError("There is no valid human approval for this source and range.")
    if c["rights"]["status"] != "permitted" or not c["rights"]["evidence"]:
        raise ValueError(
            "Record the authorization/conditions of use with permit before you get the media: "
            "--evidence with the real condition of the source, --preset with the generic conditions "
            "of the source (nasa, commons...) or --declared-by/--declaration-text with the "
            "declaration of the person responsible for the use."
        )
    if c["acquisition"]["status"] != "available":
        raise ValueError("This source is view only; provide an authorized local original.")


def commons_title(page):
    """The title for people of a Commons page: the name of its file, without `File:` and without the extension."""
    name = page.removeprefix("File:")
    stem, _dot, extension = name.rpartition(".")
    if name == page or not stem.strip() or not extension.isalnum():
        return name.strip() or page
    return stem.strip()


def shown_title(item):
    """The title of `item` for people. Up to version 2.6.6, a Commons file was recorded with the name of its page,
    and the approval signs that title: it stays in the project, and only what is shown changes."""
    title = item.get("title")
    return commons_title(title) if item.get("provider") == "commons" and isinstance(title, str) else title
