"""Raw reading of BRIEF.md: path, json block and retired ids.

Leaf module: it does not import `.brief` or anything from `.sdk`, only (late)
`.roteiro_frontmatter` for `is_roteiro`, and never `.roteiro` directly, which imports
`sdk.loader` (through `enabled_plugins`) and would reopen the cycle. It exists so that
`sdk.contracts` reads the brief without reopening the cycle `brief <-> sdk.contracts`
(contracts used to import `.brief` directly). `brief.py` re-exports everything from here to
keep the usual import path.
"""

import os
import re
from pathlib import Path
from typing import Any

from . import json_read, labels
from ._paths import strict_exists

# The beat id is also a value of `--shot`, so it uses a narrower alphabet than that flag.
BEAT_ID_RE = re.compile(r"[a-z0-9-]{1,40}")

_FENCE = "```json"
_CLOSE = "\n```"
_SPACES = re.compile(r"\s*")


def json_block_spans(raw):
    """`[(start, end)]` of the inside of each ```json block of `raw`, in linear time.

    Same reading as `re.findall(r"```json\\s*\\n(.*?)\\n```", raw, re.DOTALL)`: the inside starts
    after the last line break of the whitespace that follows ```json and goes up to the first `\\n```` that
    comes after it. The regex backtracked at every line break and became quadratic on a fence that never closes.
    """
    spans, pos = [], 0
    while (start := raw.find(_FENCE, pos)) != -1:
        after = start + len(_FENCE)
        spaces = _SPACES.match(raw, after)  # `\s*` always matches (even empty)
        end_space = spaces.end() if spaces else after
        last = raw.rfind("\n", after, end_space)
        if last == -1:
            pos = start + 1
            continue
        close = raw.find(_CLOSE, last + 1)
        if close != -1:
            spans.append((last + 1, close))
            pos = close + len(_CLOSE)
            continue
        # No closing ahead: all that is left is the fence right after the last break (inside = whitespace before it).
        before = raw.rfind("\n", after, last)
        if before != -1 and raw.startswith("```", last + 1):
            spans.append((before + 1, last))
            pos = last + len(_CLOSE)
            continue
        break  # no `\n```` from here on: no other block closes
    return spans


def read_utf8(path):
    """Text of `path` in UTF-8; in any other encoding, a refusal that names the file.

    A file saved in cp1252/latin-1 (an old Windows editor): the codec's own text does not
    tell the person what to do.
    """
    try:
        return Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError(
            f"{labels.typed_file(path) or labels.shown(path)} is not in UTF-8. Save the file as UTF-8 and try again."
        ) from None


def read_json_block(path, missing, repeated, syntax, not_object=None) -> Any:
    """Read `path` and return the only ```json block in it, already decoded (`json_block`)."""
    return json_block(read_utf8(path), missing, repeated, syntax, not_object)[1]


def json_block(raw, missing, repeated, syntax, not_object=None) -> tuple[str, Any]:
    """The only ```json block of the document `raw`: its text, and its value already decoded.

    `missing`, `repeated` and `syntax` are the messages (ready to show) for no block, for more
    than one and for malformed JSON, respectively. `syntax` has `{where}`, which gets the line of the file.
    If `not_object` is given, the result must also be an object (dict); otherwise that message is raised.
    """
    spans = json_block_spans(raw)
    if len(spans) != 1:
        raise ValueError(repeated if spans else missing)
    begin, end = spans[0]
    try:
        val = json_read.loads(raw[begin:end].encode("utf-8"))
    except json_read.JsonReadError as exc:
        where = "" if exc.line is None else f" near line {raw.count(chr(10), 0, begin) + exc.line}"
        raise ValueError(syntax.replace("{where}", where)) from None
    if not_object is not None and not isinstance(val, dict):
        raise ValueError(not_object)
    return raw[begin:end], val


def brief_path(project):
    """File that applies to this project: GB_BRIEF_FILE wins over the BRIEF.md of the folder."""
    override = os.environ.get("GB_BRIEF_FILE")
    if override:
        labels.note_typed_file(override)
    # Absolute path: the answer is read from a folder other than the project's.
    return labels.real_path(override or Path(project) / "BRIEF.md")


def load_brief(project):
    """Read the project's BRIEF.md and return the raw JSON, without validating the content."""
    path = brief_path(project)
    if not strict_exists(path):
        if os.environ.get("GB_BRIEF_FILE"):
            raise ValueError(
                "GB_BRIEF_FILE points to a file that does not exist. Fix the path, "
                "or delete the variable to use the BRIEF.md in the project folder."
            )
        raise ValueError(
            "This project has no BRIEF.md yet. Run `/get-brolls:get-brolls-brief` to do the "
            "interview, or `init-brief --project PROJECT` to create the template and fill it in."
        )
    return read_json_block(
        path,
        missing=(
            "BRIEF.md has no ```json block, or the block is not closed with ```. The plan of the video goes in it: "
            "put the block back, or rename the file and run `init-brief --project PROJECT` to start from the template."
        ),
        repeated=(
            "BRIEF.md must have exactly one ```json block. Delete the extra blocks, "
            "or run `init-brief` in a clean folder to start from a template."
        ),
        syntax=(
            "The json block in BRIEF.md has a typing mistake{where} (an extra comma or quote, or one that is missing). "
            "Fix it and run `brief --validate` again."
        ),
    )


def retired_beat_ids(project):
    """Ids of the retired beats (`"retired": true`) read from the raw json block of BRIEF.md.

    It does not depend on the full validation or on RULES.md: a brief that the rights
    stance makes invalid still keeps its retired beats out of `entrega/`, of the search and
    of `resolve`. Empty when the brief is missing or the json is not readable; an id that
    does not have the beat format does not count. `deliver` and `status` use this to leave
    those clips out of `entrega/` without treating them as an open item. Without a getbrolls
    ROTEIRO.md (`type: roteiro`), nothing is retired: empty.
    """
    from .roteiro_frontmatter import is_roteiro

    if project is None or not is_roteiro(project):
        return frozenset()
    try:
        raw = load_brief(project)
    except (ValueError, OSError):
        return frozenset()
    beats = raw.get("beats") if isinstance(raw, dict) else None
    if not isinstance(beats, list):
        return frozenset()
    return frozenset(
        b["id"]
        for b in beats
        if isinstance(b, dict)
        and b.get("retired") is True
        and isinstance(b.get("id"), str)
        and BEAT_ID_RE.fullmatch(b["id"])
    )
