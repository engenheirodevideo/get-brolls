"""Human review of the script, tied to the content and not to the formatting.

`review` writes the sha256 of a canonical JSON of the script that was read: version marker,
meta without `status` and, for each scene, title, directives (with their position in the script line),
script line with normalized spaces, notes and the role of `[FULL: x]` (beat or brand, which
depends on `assets/marca`). A blank line, extra space, an id comment and the
`status` line do not count; changing a word of the script line or a target, or moving a
layer, counts, and then `sync` refuses until the person reviews it again.
"""

import json
import logging
from pathlib import Path

from . import effects, logs
from ._paths import strict_is_file
from .ledger import existing_project_id
from .models import now
from .roteiro import STATUSES, frontmatter_key, parse_frontmatter
from .roteiro_plan import HASH_VERSION, digest, scene_fingerprint
from .runtime import _ensure_private_file

REVIEWS_FILE = "roteiro-reviews.jsonl"
log = logs.get("roteiro_review")


def review_hash(doc, project):
    """sha256 of the document that was read: version + meta without `status` + fingerprint of each scene."""
    meta = {key: value for key, value in doc.meta.items() if key != "status"}
    scenes = [scene_fingerprint(scene, project) for scene in doc.scenes]
    return digest({"v": HASH_VERSION, "meta": meta, "scenes": scenes})


BOM = "\ufeff"


def file_form(path):
    """`(bom, eol)` of the person's file: whether it starts with a BOM and its line ending (`\\r\\n` if most are).

    Only reads. A file that is unreadable or does not exist yet is `(False, "\\n")`, the generator's format.
    """
    try:
        raw = Path(path).read_bytes()
    except OSError:  # no file to imitate: the generator's own format
        return False, "\n"
    crlf = raw.count(b"\r\n")
    return raw.startswith(BOM.encode()), "\r\n" if crlf * 2 > raw.count(b"\n") else "\n"


def in_form(text, form):
    """`text` with the BOM and the line ending of `form` (`file_form`): a rewritten file stays as the person left it."""
    bom, eol = form
    body = text.removeprefix(BOM).replace("\r\n", "\n")
    return (BOM if bom else "") + (body.replace("\n", eol) if eol != "\n" else body)


def set_status(text, status):
    """Replace (or insert) `status:` in the frontmatter; where it starts and ends comes from `parse_frontmatter`."""
    if status not in STATUSES:
        raise ValueError(f'The status "{status}" does not exist; use one of: {", ".join(STATUSES)}.')
    lines = text.split("\n")
    _, body, errors = parse_frontmatter(lines)
    if errors:
        raise ValueError("The frontmatter of ROTEIRO.md is not valid: run `roteiro --action check` and fix it first.")
    closing = body - 1
    for index in range(1, closing):
        if frontmatter_key(lines[index]) == "status":
            lines[index] = f"status: {status}"
            break
    else:
        lines.insert(closing, f"status: {status}")
    return "\n".join(lines)


def reviews_path(project):
    """Absolute path of the project's `brolls/roteiro-reviews.jsonl`."""
    return Path(project).expanduser().resolve() / "brolls" / REVIEWS_FILE


def check_review_args(by, channel, statement):
    """Refuse a `--by`, `--channel` or `--statement` that cannot be used to record a review."""
    if not isinstance(by, str) or not by.strip():
        raise ValueError("Say in --by who reviewed the script.")
    if channel != "chat":
        raise ValueError("For now, the script can only be reviewed in the chat: use --channel chat.")
    if not isinstance(statement, str) or not statement.strip():
        raise ValueError("Review in the chat needs --statement with the person's exact words.")


def record_review(project, doc, by, channel, statement):
    """Add one line to `brolls/roteiro-reviews.jsonl` (append-only) and return the entry."""
    check_review_args(by, channel, statement)
    entry = {
        "at": now(),
        "by": by.strip(),
        "channel": channel,
        "statement": statement,
        "sha256": review_hash(doc, project),
    }
    path = reviews_path(project)
    effects.mkdir(path.parent, parents=True, exist_ok=True)
    # One JSON line ended by `\n` on any system (Windows would turn it into `\r\n` without `newline`).
    with effects.op("fs.write", path):
        _ensure_private_file(path)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    logs.event(
        log,
        logging.INFO,
        "roteiro_review",
        projeto_id=existing_project_id(project),
        sha256=entry["sha256"],
        channel=channel,
    )
    return entry


def review_state(project, doc):
    """The review that counts for the current text (the latest one with the same hash). Only reads."""
    current = review_hash(doc, project)
    path = reviews_path(project)
    if strict_is_file(path):
        # `split("\n")`, not `splitlines()`: the writer saves one line per `\n` with `ensure_ascii=False`, and
        # `splitlines()` would also break at U+2028/U+0085 inside the person's words.
        for raw in reversed(path.read_text(encoding="utf-8").split("\n")):
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("sha256") == current:
                return {"reviewed": True, "by": entry.get("by"), "at": entry.get("at"), "sha256": current}
    return {"reviewed": False, "by": None, "at": None, "sha256": current}
