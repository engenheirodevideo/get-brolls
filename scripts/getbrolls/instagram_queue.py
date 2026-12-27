"""Instagram queue records: the stop and the cooldown written to `work/queue.json`, and the read before a request.

Loaded as `getbrolls.instagram_queue`, never as a script: only `instagram_pairs` is the entry point.
"""

# pylint: disable=missing-function-docstring,raise-missing-from

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from . import labels
from .runtime import redact

if TYPE_CHECKING:
    from pathlib import Path

# Seconds the collector waits for the project lock to write a refusal into queue.json before it
# gives up and says the refusal was not recorded.
RECORD_LOCK_WAIT_S = 5.0


class QueueNotRecordedError(Exception):
    """A refusal or cooldown that the next run must see was not written to `work/queue.json`.

    `cause` says why, for the person: no errno, no machine path."""

    def __init__(self, not_recorded: str, cause: str):
        super().__init__(not_recorded)
        self.cause = cause


class QueueRecordBusyError(QueueNotRecordedError):
    """The project lock stayed busy for `RECORD_LOCK_WAIT_S`: the refusal was not recorded."""

    def __init__(self, not_recorded: str):
        super().__init__(not_recorded, "another command is using this project")


def _record_in_queue(project: Path | None, reason: str, function: str, not_recorded: str, what: str, **extra: str):
    """Write `function` of `queue.py` to `<project>/work/queue.json`, under the project lock.

    Return the recorded instant (`until` of the cooldown, `at` of the stop) or None when nothing was
    written. `not_recorded` opens the warnings ("cooldown not recorded") and `what` says what is being written.
    """
    if project is None:
        print(
            f"WARNING: {not_recorded} (no --project given; use --project to write {what} to work/queue.json)",
            file=sys.stderr,
        )
        return None
    try:
        from .errors import LockedError
        from .queue import record_cooldown, record_refusal
        from .runtime import project_lock
    except ImportError as exc:
        print(f"WARNING: {not_recorded} (dependencies not available: {redact(exc)})", file=sys.stderr)
        return None
    try:
        with project_lock(project, wait_s=RECORD_LOCK_WAIT_S):
            result = {"record_cooldown": record_cooldown, "record_refusal": record_refusal}[function](
                project, "instagram", reason, **extra
            )
    except LockedError as exc:
        print(f"WARNING: {not_recorded} ({redact(exc)})", file=sys.stderr)
        raise QueueRecordBusyError(not_recorded) from exc
    except OSError as exc:
        # Full disk, read-only folder, a file held by another program on Windows: the queue did not get
        # the stop or the cooldown and the next run would ask again, so the batch fails.
        cause = labels.os_message(exc, project=project)
        print(f"WARNING: {not_recorded}: {cause}", file=sys.stderr)
        raise QueueNotRecordedError(not_recorded, "could not write the file") from exc
    except ValueError as exc:
        # Invalid queue.json: the next run refuses to read the queue and asks for nothing.
        print(f"WARNING: {not_recorded} ({redact(exc)})", file=sys.stderr)
        return None
    if not result:
        print(f"WARNING: {not_recorded} (no work/queue.json in {project})", file=sys.stderr)
        return None
    return result.get("until") or result.get("at")


def record_queue_cooldown(project: Path | None, reason: str) -> str | None:
    """Open a cooldown in `<project>/work/queue.json`, under the project lock; None when it was not recorded."""
    return _record_in_queue(project, reason, "record_cooldown", "cooldown not recorded", "the cooldown")


def record_queue_refusal(project: Path | None, reason: str, reason_class: str) -> str | None:
    """Record the stop (no cooldown) in `<project>/work/queue.json`; None when it was not recorded."""
    return _record_in_queue(
        project, reason, "record_refusal", "stop not recorded", "the stop", reason_class=reason_class
    )


def _queue_hold(args) -> tuple[str, str] | None:
    """What keeps the batch from asking the CDN, read from `work/queue.json` (read-only): `(kind, message)` or None.

    `kind` is "aborted" for a recorded stop, an unreadable queue or a missing queue module (without
    knowing, no request goes out) and "cooldown" for a rate limit still running. Without `--project`
    there is no queue to read: the stop is a record of the project, and the collector without one
    stays outside it (the "stop not recorded" warning already says so).
    """
    project = getattr(args, "project", None)
    if project is None:
        return None
    try:
        from .queue import hold_of

        stopped, cooldown_until = hold_of(project, "instagram")
    except ImportError as exc:
        return (
            "aborted",
            f"the queue was not read (dependencies not available: {redact(exc)}); without it the batch does not start",
        )
    except (OSError, ValueError) as exc:
        return "aborted", f"the project queue is not readable ({redact(exc)}); without it the batch does not start"
    if stopped:
        return "aborted", (
            f"the instagram queue stopped at {stopped['at']}: access was refused, and waiting does not allow it to "
            "resume. Find the cause with the person; only their confirmation, in the chat, clears the stop "
            "(queue --action resume)"
        )
    if cooldown_until:
        return "cooldown", (
            f"the instagram queue is in cooldown until {cooldown_until}; the pace limit still applies. "
            "Wait until that time and go back to the same scope; if the block comes back, stop"
        )
    return None
