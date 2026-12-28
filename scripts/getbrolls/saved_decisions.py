"""The decisions that the Storyboard page saves in the project: `brolls/reviews/<timestamp>.json`.

`serve` writes one file per click on “Save decisions”, and `import-review` reads only the newest one. So the page also
receives what the newest file says (`last_save`), and a save that does not know it is not written (`unseen_save`): two
browsers, or two addresses of the server, never drop what the other one saved.
"""

import contextlib
import json
import os
import time
from pathlib import Path

from . import effects, json_read, labels, redaction
from .review import MAX_REVIEW_BYTES, MAX_SAVE_BYTES, latest_review_file, review_items

REVIEWS_DIR = "reviews"
# Start of the data that `review.enhance` puts in the page. No title can repeat it: `<` is escaped everywhere else.
PAGE_DATA = "<script>window.GETBROLLS_REVIEW="


def _rows(data):
    """The shots of a page or of a decisions file, by id; what is not a shot is left out."""
    items = data.get("items") if isinstance(data, dict) else None
    rows = items if isinstance(items, list) else []
    return {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}


def _version(row):
    """The version of the shot that a row speaks about."""
    return {key: row.get(key) for key in ("signature", "reviewEpoch")}


def _decision(row):
    """What a row decides about its shot. The link only counts in a request for another video."""
    state = row.get("state") or "pending"
    link = row.get("suggestion") if state == "alternative" else None
    return {"state": state, "comment": redaction.visible(row.get("comment") or ""), "suggestion": link or ""}


def _page_data(page):
    """The data that `review.html` embeds for `review.js`; `{}` when it has none."""
    try:
        data = json.loads(page.partition(PAGE_DATA)[2].partition(";</script>")[0])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def last_save(directory, page):
    """What the newest decisions file of the project says about the shots of `page`: `{"name", "items": {id: row}}`.

    A shot that changed after that save (an import, another range) is left out: the file no longer speaks about it.
    So is a shot that the file only repeats as the page already shows it, because nobody decided it there."""
    nothing = {"name": "", "items": {}}
    try:
        newest = latest_review_file(directory)
        data = json_read.read(newest, max_bytes=MAX_REVIEW_BYTES) if newest else None
    except (OSError, ValueError):  # unreadable: `import-review` is what says so
        return nothing
    shown = _page_data(page)
    if not newest or not isinstance(data, dict) or data.get("project") != shown.get("project"):
        return nothing
    items = {}
    cards = _rows(shown)
    for shot, row in _rows(data).items():
        card = cards.get(shot)
        if not card or _version(row) != _version(card):
            continue
        # Before 2.6.6 the page forgot the time of a decision when it was loaded again.
        decided = row.get("updatedAt")
        if not decided and _decision(row) != _decision(card.get("review") or {}):
            decided = data.get("exportedAt") or "unknown"
        if decided:
            items[shot] = {**_version(row), **_decision(row), "updatedAt": decided}
    return {"name": newest.name, "items": items}


def _page(directory):
    """The page on disk, or an empty text when it cannot be read."""
    try:
        return (Path(directory) / "review.html").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def check_save(directory, data):
    """Refuse (`ValueError`) now, with the person still on the page, a file that `import-review` would refuse whole."""
    review_items(data, _page_data(_page(directory)).get("project") or data.get("project"))


def unseen_save(directory, seen, data):
    """The last save of the project, when `data` would drop some decision of it without knowing; else `None`.

    `seen` is the name of the last file that the page took in. A page made before 2.6.6 does not say it (`None`)."""
    if seen is None:
        return None
    last = last_save(directory, _page(directory))
    rows = _rows(data)
    dropped = any(
        {**_version(ours), **_decision(ours)} != {**_version(theirs), **_decision(theirs)}
        for shot, theirs in last["items"].items()
        for ours in (rows.get(shot, {}),)
    )
    return last if dropped and last["name"] != seen else None


def save_review(directory, data):
    """Write the decisions to `brolls/reviews/<timestamp>.json` and return the path.

    The name comes from the clock (`%Y%m%d-%H%M%S`, with a numeric suffix on a tie):
    nothing from the body that was sent goes into the path, so there is no way to escape the folder.
    """
    reviews = Path(directory) / REVIEWS_DIR
    # lenient: link refusal; the open, copy or mkdir that follows raises the EACCES of a locked folder
    if reviews.is_symlink():
        raise ValueError(
            f"{reviews} is a symbolic link; the decisions folder must be a real folder inside the project."
        )
    effects.mkdir(reviews, parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_SAVE_BYTES:
        raise ValueError("The decisions are over the limit of 2 MB.")
    with effects.op("server.save", reviews, bytes=len(body)) as saving:
        # O_EXCL never follows an existing file and O_NOFOLLOW refuses a link planted in
        # place of the name: the write creates the file or fails, it never writes through.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        extra = 0
        while True:
            path = reviews / (f"{stamp}.json" if not extra else f"{stamp}-{extra}.json")
            # `O_NOFOLLOW` does not exist on Windows (it is 0 there), so the planted link is
            # refused before the `open`, with `lstat`, the same way on every system.
            # lenient: link refusal; the open, copy or mkdir that follows raises the EACCES of a locked folder
            if path.is_symlink():
                raise ValueError(
                    f"{labels.shown(path)} is a symbolic link. Delete that link before you save the "
                    "decisions; the file must stay inside the project."
                )
            try:
                handle = os.open(path, flags, 0o600)
            except FileExistsError:
                # lenient: link refusal; the open, copy or mkdir that follows raises the EACCES of a locked folder
                if path.is_symlink():
                    # Someone planted a link at the name about to be used: never write
                    # through it, and never pick another name as if this were normal.
                    raise ValueError(
                        f"{labels.shown(path)} is a symbolic link. Delete that link before you save the "
                        "decisions; the file must stay inside the project."
                    ) from None
                extra += 1
                if extra > 50:  # noqa: PLR2004 - cap on alternative-name attempts before giving up
                    raise
                continue
            except OSError as exc:
                raise ValueError(
                    f"Could not write the decisions in {labels.shown(path)}: {exc.strerror}. "
                    "Check that there is no symbolic link in place of the file."
                ) from exc
            try:
                with effects.owned_stream(handle) as stream:
                    effects.make_private(path)  # inside: Ctrl-C during the wait closes it and removes it
                    stream.write(body)
            except BaseException:
                # Disk full or interrupted mid-write: no truncated decisions file is left behind, and a
                # cleanup that fails (an antivirus holding the file on Windows) must not hide the error.
                with contextlib.suppress(OSError):
                    effects.unlink(path, missing_ok=True)
                raise
            saving.target = path
            return path
