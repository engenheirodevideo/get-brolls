"""The `diagnostics.jsonl` line and the text that goes next to it: tracebacks, stderr tails, the log path.

Everything that reaches the audit trail is redacted whole (`redaction.redact_diagnostic`), labelled by known
folder (`labels`) and only then cut, never the other way around. Nothing here writes the file: `runtime`
appends the line `diagnostic_line` builds."""

import json
import traceback
from pathlib import Path

from . import _paths, labels, redaction

# How much of the end of a traceback goes into diagnostics.jsonl: the frame that raised and the
# error line are at the end, so the cut keeps the tail, never the start.
TRACEBACK_TAIL_CHARS = 8000


def redact_diagnostic(text, limit: int | None = redaction.REDACT_LIMIT):
    """`redact` plus one pass for the `repr` and `traceback` of diagnostics.jsonl.

    A secret inside a dict (`{'access_token': '…'}`, or the same in JSON) has no `=` and no
    header name before it: here, the value of every quoted key that looks like a secret
    (`secret_name`) becomes `[REDACTED]`. Only for text that nobody reads as a message: the
    `message` for the person still goes only through `redact`. Idempotent, and it never raises."""
    value = redaction.redact_quoted_pairs(redaction.redact(text, limit=None))
    return value if limit is None else value[:limit]


def _redacted_event(value):
    """`value` (the JSON of an event: dict, list, text) with every text through `redact_diagnostic`, whole and
    only then labelled: a `password=` in a warning or a message the person reads is as secret in the journal as
    one in a `repr`. The text is bounded first (`labels.bounded`): nothing hostile is searched at full size."""
    if isinstance(value, dict):
        return {key: _redacted_event(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redacted_event(item) for item in value]
    if isinstance(value, str):
        bounded = labels.bounded(value)
        return bounded if bounded != value else redact_diagnostic(value, limit=None)
    return value


def diagnostic_line(event):
    """The `diagnostics.jsonl` line of `event`: every text redacted, known folders by label, then home as `~`
    (escaped forms too)."""
    return redaction.scrub_home(json.dumps(labels.labelled(_redacted_event(event)), ensure_ascii=False))


def redacted_traceback():
    """Traceback of the exception being handled, redacted and without the home folder, for diagnostics.jsonl.

    When it is too long, the tail stays (`…` + the last `TRACEBACK_TAIL_CHARS` characters): that is
    where the frame that raised and the error line are."""
    # Redacted whole, then cut.
    text = labels.for_log(redaction.scrub_home(redact_diagnostic(traceback.format_exc(), limit=None)))
    return text if len(text) <= TRACEBACK_TAIL_CHARS else "…" + text[-TRACEBACK_TAIL_CHARS:]


STDERR_TAIL_MAX_CHARS = 600


def stderr_tail(stderr, limit=6):
    """Last `limit` non-empty stderr/detail lines, redacted, with folders by label (a file that the person typed goes
    as typed, `labels.keeping_typed`), joined and capped.

    Shared helper for CLI stderr/detail text (subprocess stderr, HTTP error bodies), so callers cannot drift
    apart on secrets, URLs, machine paths or how much is surfaced; every cut comes after the redaction.
    """
    # Redacted whole, before the split: a private key spans lines, and only its first line says what it is.
    lines = [line.strip() for line in redaction.redact(stderr or "", limit=None).splitlines() if line.strip()]
    joined = " | ".join(
        labels.keeping_typed(line, lambda part: labels.for_log(part, redaction.REDACT_LIMIT)) for line in lines[-limit:]
    )
    return joined[:STDERR_TAIL_MAX_CHARS]


def diagnostics_path(project):
    """`<project>/brolls/diagnostics.jsonl`; without a project, `$GB_HOME/diagnostics.jsonl`.

    `None` only when not even the personal folder can be resolved (no HOME in the environment)."""
    if project:
        return Path(project).resolve() / "brolls/diagnostics.jsonl"
    try:
        return _paths.gb_home() / "diagnostics.jsonl"
    except RuntimeError:
        return None
