"""Operational diagnostics. Never log command arguments or tokens; tracebacks are stored redacted."""

# pylint: disable=missing-function-docstring,broad-exception-caught,use-sequence-for-iteration,missing-class-docstring,cyclic-import
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).
# `cyclic-import`: for `runtime` -> `config` and `runtime` -> `layout`, the import back is inside a function (the `.env`
# of `config` and the `audited` that shows the layout); they are accepted pairs in `tests/import_rules/`.
# What moved out of here lives in `redaction`, `private_files`, `file_locks`, `error_codes`, `command_policy` and
# `diagnostics`; the names are still reachable in `runtime` (the bindings right below the imports).

import contextlib
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import TextIO, cast

from . import (
    _paths,
    command_policy,
    config,
    diagnostics,
    effects,
    error_codes,
    file_locks,
    labels,
    logs,
    private_files,
    redaction,
)
from .errors import ProviderError, Refusal, RouteRefusal, UnreachableError, UsageError
from .models import now

# Moved to `command_policy`; bound here so every importer of `runtime` keeps working (the same objects).
ACTIVE = command_policy.ACTIVE
READ_ONLY_COMMANDS = command_policy.READ_ONLY_COMMANDS
READ_ONLY_ACTIONS = command_policy.READ_ONLY_ACTIONS
OWN_LOCK_ACTIONS = command_policy.OWN_LOCK_ACTIONS
SELF_LOCKED_COMMANDS = command_policy.SELF_LOCKED_COMMANDS
STAGE_COMMANDS = command_policy.STAGE_COMMANDS
LAYOUT_TOLERANT = command_policy.LAYOUT_TOLERANT
INSTALLATION_WRITES = command_policy.INSTALLATION_WRITES
QUIET_ERROR_COMMANDS = command_policy.QUIET_ERROR_COMMANDS
writes_installation = command_policy.writes_installation

# Moved to `error_codes`.
ERROR_EXIT = error_codes.ERROR_EXIT
EXIT_FOR_OTHER_ERRORS = error_codes.EXIT_FOR_OTHER_ERRORS
exit_code_for = error_codes.exit_code_for
error_code_for = error_codes.error_code_for

# Moved to `diagnostics`.
STDERR_TAIL_MAX_CHARS = diagnostics.STDERR_TAIL_MAX_CHARS
redact_diagnostic = diagnostics.redact_diagnostic
diagnostic_line = diagnostics.diagnostic_line
redacted_traceback = diagnostics.redacted_traceback
stderr_tail = diagnostics.stderr_tail
diagnostics_path = diagnostics.diagnostics_path

# Moved to `file_locks`.
_acquire_lock = file_locks._acquire_lock  # pylint: disable=protected-access
_release_lock = file_locks._release_lock  # pylint: disable=protected-access
lock_busy = file_locks.lock_busy
exclusive_lock = file_locks.exclusive_lock
try_lock = file_locks.try_lock

# Moved to `private_files`.
make_private = private_files.make_private
force_rmtree = private_files.force_rmtree
_ensure_private_file = private_files._ensure_private_file  # pylint: disable=protected-access
_owner_only_acl = private_files._owner_only_acl  # pylint: disable=protected-access

# Moved to `redaction`.
SECRET_NAME_RE = redaction.SECRET_NAME_RE
REDACT_LIMIT = redaction.REDACT_LIMIT
secret_name = redaction.secret_name
one_line = redaction.one_line
scrub_home = redaction.scrub_home
redact = redaction.redact
_HEADER_PATTERN = redaction._HEADER_PATTERN  # pylint: disable=protected-access
_BEARER_PATTERN = redaction._BEARER_PATTERN  # pylint: disable=protected-access


def record_warning(code, message):
    """Add the warning `code`/`message` to the running command's event and log only its code."""
    current = ACTIVE.get()
    if current is not None:
        current["warnings"].append({"code": code, "message": message})
    # Only the code: warning messages are prose written for the person and may
    # quote what they typed (an approver's name, a reason). The full message is
    # already in the command's JSON output; the log only needs to correlate.
    with contextlib.suppress(Exception):  # logging must never break a command
        logs.event(logs.get("runtime"), logging.WARNING, "warning", code=code)


def record_commit():
    """Mark the running command's event as having committed project state."""
    current = ACTIVE.get()
    if current is not None:
        current["state_committed"] = True


def record_delivery_conflicts():
    """`deliver` already delivered what it could and is about to fail, naming the files in conflict.

    This is what picks the conflict hint (`_error_hint`): a `deliver` that wrote the state
    (the format change, which comes first) and refused for another reason gets the `review` one.
    Internal mark, only in the event: it does not go into the error JSON."""
    current = ACTIVE.get()
    if current is not None:
        current["delivery_conflicts"] = True


def record_skipped(rows):
    """The command is about to fail because it skipped every item: `rows` is the `skipped` list of its result.

    The error JSON carries the list whole, because the message, which says the same, has a limit. Only the response:
    `diagnostics.jsonl` keeps the message."""
    current = ACTIVE.get()
    if current is not None:
        current["skipped"] = rows


def record_recovered():
    """Before it ran, the command finished the interrupted write of an earlier command.

    It is not a write of this command: it does not turn on `state_committed` (nor the `review` hint) if
    this one fails later; it turns on `recovered` in the event and in the error JSON."""
    current = ACTIVE.get()
    if current is not None:
        current["recovered"] = True


@contextlib.contextmanager
def usage_errors():
    """Every `ValueError` raised inside comes out as `UsageError` (exit 2): a wrong flag format
    is a usage error, not a content error. The exception is `Refusal`: a data refusal with a `reason_code`
    goes on as it is (`INVALID_DATA`, exit 1), so that the reason reaches whoever automates.

    A refusal logged inside (`logs.refusal`) already goes out with `USAGE_ERROR`, the code that the CLI
    will give to the converted error (`INVALID_DATA` for `Refusal`): the log line and the error JSON
    never disagree.
    """
    with logs.refused_as("USAGE_ERROR"):
        try:
            yield
        except (UsageError, Refusal):
            raise
        except ValueError as exc:
            raise UsageError(str(exc)) from None


COMMAND_LOCK = ".command.lock"


@contextlib.contextmanager
def project_lock(project, wait_s=None):
    """Exclusive lock of the project. `wait_s`: seconds to wait for a busy project; `None` means
    `GB_LOCK_WAIT_S` (default 0). At the end of the wait, `LOCKED`, as always."""
    if not project:
        yield
        return
    if wait_s is None:
        wait_s = config.lock_wait_s()

    root = Path(project).resolve() / "brolls"
    effects.mkdir(root, parents=True, exist_ok=True)
    with exclusive_lock(
        root / COMMAND_LOCK,
        "Another command is using this project. Wait for it to finish, then try again.",
        wait_s=wait_s,
    ):
        yield


def is_folder(path):
    """Is `path` a folder? Never raises.

    On Python 3.11 and 3.12, `Path.is_dir()` raises the EACCES of a folder without permission; here a
    folder that cannot be seen counts as absent, and whoever really uses it gets the `OSError`
    inside the audit (`IO_ERROR`), never a traceback in the error path."""
    try:
        # lenient: documented never-raise view: the audit that uses the folder raises IO_ERROR
        return Path(path).is_dir()
    except OSError:
        return False


def _visible(path):
    """Does `path` exist? Never raises: what cannot be seen (EACCES) counts as absent."""
    try:
        # lenient: documented never-raise view: what it cannot see counts as absent
        return Path(path).exists()
    except OSError:
        return False


def _absent(path):
    """Is `path` proven not to exist? Never raises.

    Only ENOENT and ENOTDIR count: a folder that cannot be seen (EACCES) is not a typo, and whoever
    uses it gets the `OSError` inside the audit (`IO_ERROR`)."""
    try:
        Path(path).stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    # lenient: documented never-raise: what it cannot see is not proven absent (False)
    except OSError:
        return False
    return False


def _surface_layout_shape(command, project, typed):
    """Give the running command the `OLD_SHAPE` warning of a `project.json` in an old shape, whatever the command.

    Reading the layout here, once per command, is what keeps a reader that only glances at `project.json`
    (`assets`, `roteiro`, `verify`…) from silently degrading the project to layout 0. The command is refused when
    `--project` exists and is not a folder, or when the system cannot open `project.json` (`status`, `init` and
    `migrate` have their own refusal).
    """
    if not project:
        return
    from . import layout  # local: layout imports renamed, which imports this module

    folder = Path(project).expanduser()
    # strict_*: a folder that cannot be seen is an I/O error of the command, never "is not a folder"
    if command not in LAYOUT_TOLERANT and _paths.strict_exists(folder) and not _paths.strict_is_dir(folder):
        raise ValueError(f"{typed or project} is not a folder. Point --project to the project folder.")
    layout.surface(project, strict=command not in LAYOUT_TOLERANT)


def missing_project_tree(command, project):
    """Is it a stage command, and does the `project` folder not exist (a typo in `--project`)?"""
    return command in STAGE_COMMANDS and bool(project) and _absent(project)


def _refuse_missing_project(project):
    # The folder as the person typed it: once resolved, a link in the path would change the spelling.
    raise ValueError(
        f"Project not found at {project} (the folder does not exist); no file was created. "
        "Check --project, or start the project with search or resolve."
    )


# Error that came from a plugin: "Plugin <id>: …" (every core error about plugin code uses
# this prefix) or "Source X belongs to the plugin Y, …" (source of a plugin that is down, which
# already brings its own hint). RULES.md has nothing to do with either of them.
_PLUGIN_ERROR_RE = re.compile(r"Plugin [A-Za-z0-9_-]+: |Source \S+ belongs to the plugin ")
PLUGIN_ERROR_HINT = "See plugins --action list / doctor and docs/SDK.md."


_RECOVERY_HINT = "There is a pending write (recovery_pending=true): the next command resumes it first."
_REVIEW_HINT = "The state was already written (state_committed=true): run review to generate the page again."
# A `deliver` that writes the good items and refuses the ones in conflict (`delivery_conflicts`): generating
# the Storyboard again solves nothing; what is left is to resolve the files that the message names.
_DELIVER_HINT = (
    "The items without a conflict were already delivered (state_committed=true). Resolve the files in "
    "conflict that the message names and run deliver again."
)
# `verify` writes which clips did not pass; the message names the clip and how to bring it back, and the Storyboard
# has no part in that.
_VERIFY_HINT = "The result of the check was already written (state_committed=true): run status for the next step."
# Only without `state_committed`: it says that the project state (the manifest) was not written, not that
# nothing went to disk (previews and GIFs are written before the journal).
_RECOVERED_HINT = (
    "An interrupted write of an earlier command was finished before this one (recovered=true). "
    "This one failed without writing the state of the project (state_committed=false). Fix the problem and try again."
)


def _error_hint(command, event):
    """Hint of the error, only when there is something to do besides fixing and trying again; otherwise `None`.

    `roteiro` never gets the `review` one: that hint is about the B-roll Storyboard and gets confused
    with `roteiro --action review`. Neither does the `deliver` that failed naming files in conflict:
    it already wrote the items without a conflict, and its hint is about the conflict. Nor `verify`:
    a page generated again does not bring a clip back.
    A `deliver` refused earlier (invalid BRIEF.md) after writing the format change gets the
    `review` one, like the others. A command that wrote its own state never gets the
    `recovered` one, not even when it also finished the write of another command.
    """
    if event.get("recovery_pending"):
        return _RECOVERY_HINT
    if event.get("state_committed"):
        if command == "deliver" and event.get("delivery_conflicts"):
            return _DELIVER_HINT
        if command == "verify":
            return _VERIFY_HINT
        return None if command == "roteiro" else _REVIEW_HINT
    if event.get("recovered"):
        return _RECOVERED_HINT
    return None


def provider_error_message(text, hint=""):
    """`ProviderError` message for the person, with the sentence closed before the `hint` of the error, if it has one;
    a plugin error gets a plugin hint (or none, when it already brings its own)."""
    if text.startswith("Source ") and _PLUGIN_ERROR_RE.match(text):
        return text
    hint = PLUGIN_ERROR_HINT if _PLUGIN_ERROR_RE.match(text) else hint
    closed = text if text.rstrip().endswith((".", "!", "?")) else text.rstrip() + "."
    return f"{closed} {hint}".rstrip()


def internal_error_text(kind, log):
    """Message of an internal error of the type `kind`: what to report and what to take out first.

    `log` is the diagnostics.jsonl that keeps the event, or `None`. The file holds text of the project (names of
    people, titles, lines of the script), and an issue is public: never ask for the whole file."""
    clean = "names, titles and other text of the project"
    if not log:
        return (
            f"Unexpected internal error (bug) [type: {kind}]. Could not write diagnostics.jsonl. To report it, send "
            f"the type and the command, without {clean}."
        )
    return (
        f"Unexpected internal error (bug) [type: {kind}]. To report it, copy only the `type` and the `traceback` of "
        f"this run, never the whole file, and take out {clean} first ({labels.shown(log)})."
    )


def _write_pending(project):
    """Whether `project` has a write that began and did not finish, which the next command resumes. Never raises:
    in a `brolls/` without permission, the EACCES must not escape from the error path."""
    log = diagnostics_path(project) if project else None
    return bool(log and _visible(log.parent / ".pending-transaction.json"))


def _classify_audited_error(event, exc, log, project=None):
    """Fill the event with the classification of the exception caught by `audited`.

    `log` is the diagnostics.jsonl that will keep the event (the one that the message of the internal
    error names); `project`, the project whose pending write counts for `recovery_pending`."""
    event["status"] = "error"
    event["recovery_pending"] = _write_pending(project)
    # Diagnostics survive regardless of classification, redacted like everything else here.
    event["type"] = type(exc).__name__
    event["repr"] = labels.for_log(scrub_home(redact_diagnostic(repr(exc), limit=None)), REDACT_LIMIT)
    event["traceback"] = redacted_traceback()
    if not isinstance(exc, (ValueError, OSError, OverflowError)):
        # Anything but a data/IO error (KeyError, IndexError, TypeError, AttributeError,
        # RuntimeError…) is a bug signature, not a user-fixable input problem; the
        # traceback is what fixing it needs, not a RULES.md pointer.
        event["error_code"] = "INTERNAL_ERROR"
        event["message"] = internal_error_text(type(exc).__name__, log)
        return
    # `MissingToolError` (yt-dlp/ffmpeg missing) is both a `ProviderError` and a
    # `PrerequisiteError`: it exits with 4, with the usual message and source warning.
    event["error_code"] = error_code_for(exc)
    if isinstance(exc, Refusal):
        event["reason_code"] = exc.reason_code
    message = labels.message_of(exc, REDACT_LIMIT, project=project)  # redact, label, the typed file, then cut
    if (
        isinstance(exc, OSError)
        and exc.errno is not None
        and not isinstance(exc, ProviderError)
        and not getattr(exc, "own_message", False)
    ):
        # The error of the system itself (EACCES, ENAMETOOLONG…): the raw text brings `[Errno N]`, and 3.11 and 3.14
        # raised it from different places. The same message in English always comes out, with the file by its mark.
        # `own_message` (the reader's `UnreadableError`) already brings the finished message: it stays as it is.
        message = redact(labels.os_message(exc, project=project), limit=REDACT_LIMIT)
    if isinstance(exc, ProviderError):
        event["message"] = provider_error_message(message, exc.hint if isinstance(exc, UnreachableError) else "")
        current = ACTIVE.get()
        # `audited` (the only caller) sets ACTIVE before the command and resets it only after this.
        assert current is not None  # noqa: S101 - type narrowing only; see the line above
        current["warnings"].append({"code": "PROVIDER_ERROR", "message": message})
        event["warnings"] = current["warnings"]
    else:
        event["message"] = message


def _audited_error_failure(args, event, log, app_log):
    """Build the `OperationError` of a failure or an interruption, already described in `event`."""
    _say_once(event)
    # Traceback and repr never go to the person, in any command: they stay only in the
    # event that `audited` writes to diagnostics.jsonl.
    payload = {k: v for k, v in event.items() if k not in ("traceback", "repr", "delivery_conflicts")}
    hint = _error_hint(args.command, event)
    if hint:
        payload["hint"] = hint
    payload["log"] = str(log) if log else None
    payload["app_log"] = app_log
    if args.command in QUIET_ERROR_COMMANDS and event["error_code"] != "INTERNAL_ERROR":
        # `plugins`/`x`/`assets`/`client` do not write to the project (or, for `assets`, only read):
        # a usage error there (missing flag, nonexistent plugin) is only the message; the
        # recovery/review hint was noise. `export` writes only to a new folder in
        # exports/ and never to the manifest or the journal (it refuses a pending journal
        # before it starts): the recovery hint does not apply there either. `analysis` writes only
        # to analysis/, under its own lock, never to the manifest.
        payload.pop("hint", None)
    return OperationError(payload)


def _classify_interrupt(event, project):
    """Fill the event with an interruption (Ctrl-C) during `audited`, with the same fields as an error."""
    event["status"] = "interrupted"
    event["recovery_pending"] = _write_pending(project)
    event["error_code"] = "INTERRUPTED"
    event["message"] = "The operation was interrupted. The next command will recover a pending write, if there is one."


def _app_log(project):
    """`app_log` of the error: the `getbrolls.log` that `logs.configure` chose for the command, if it exists.

    The same choice as the log: the project's, or the installation's for a command that changes the
    installation (with `--project` or not). Never raises: a file that cannot be checked is `None`.
    """
    try:
        path = logs.log_path(project)
    except Exception:  # noqa: BLE001 - the error envelope must come out even if this check fails
        return None
    return str(path) if path else None


def _failure_destination(project, fresh_init):
    """`(project, log)` of a failure: the diagnostics.jsonl that will really keep the event.

    The project's only when the `brolls/` tree already exists; otherwise (an `init` in a new folder that
    failed, a read-only command in a folder without `brolls/`, a project that does not exist), the one in
    `$GB_HOME`, without a project: no tree is created just to keep an error, and the message
    never names a file that nobody wrote."""
    if project and not fresh_init:
        log = diagnostics_path(project)
        if log is not None and is_folder(log.parent):
            return project, log
    return None, diagnostics_path(None)


def _audit_log_wanted(event, log, read_only, in_project):
    """Whether the event goes to `log`.

    A read-only command never creates the project tree just to log. Without a
    project, only an error goes to `$GB_HOME/diagnostics.jsonl` (a success leaves
    no trace outside a project)."""
    if not log:
        return False
    if in_project:
        return not read_only or is_folder(log.parent)
    return event.get("status") != "success"


def _append_diagnostic_line(log, line):
    """Append `line` (already redacted and labelled by `diagnostic_line`) to `log`, a private file (0600).

    The one writer of `diagnostics.jsonl`: it never sees the raw event, only the finished line. Raises `OSError`."""
    # effect-exempt: audit log writes diagnostics.jsonl itself; an op line per audit line would log the logger
    log.parent.mkdir(parents=True, exist_ok=True)
    private_files._ensure_private_file(log)  # pylint: disable=protected-access
    # effect-exempt: audit log writes diagnostics.jsonl itself; an op line per audit line would log the logger
    with log.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(line + "\n")


def _say_once(event):
    """Leave one of each warning that a command recorded more than once, in the order they came."""
    event["warnings"] = list({(row["code"], row["message"]): row for row in event["warnings"]}.values())


def _with_recorded(own, recorded):
    """The list that the command returned, followed by the warnings recorded in the event; nothing comes twice."""
    said = {row["message"] for row in recorded}
    listed = own if isinstance(own, list) else []
    return [w for w in listed if (w.get("message") if isinstance(w, dict) else w) not in said] + recorded


def _write_audit_log(event, log, failure, result):
    """Write the JSONL line of the event; if the write fails, attach the warning where there is room."""
    try:
        _append_diagnostic_line(log, diagnostic_line({k: v for k, v in event.items() if k != "skipped"}))
    except OSError:
        warning = {
            "code": "LOG_UNAVAILABLE",
            "message": "Could not write diagnostics.jsonl. Check the disk space and the permissions.",
        }
        if failure is not None:
            failure.payload.setdefault("warnings", []).append(warning)
        elif isinstance(result, dict):
            # The list of `export` is all text (see `warnings_in_result` in `audited`).
            said = warning["message"] if event.get("warnings_in_result") else warning
            result.setdefault("warnings", []).append(said)
        else:
            # `result` isn't a dict (e.g. None, or a non-mapping success value), so
            # the warning has nowhere to live in the response; it must not vanish.
            print(json.dumps(warning, ensure_ascii=False), file=sys.stderr)


def _attach_route(failure, exc, args):
    """The `suggested_route` of a `RouteRefusal` in the response, with the `next_command` ready to run.

    Only in the response: `diagnostics.jsonl` (the `event`) does not keep the link found on the page.
    """
    if isinstance(exc, RouteRefusal):
        typed = getattr(args, "project_typed", None) or getattr(args, "project", None)
        failure.payload["suggested_route"] = exc.route_for(_paths.cli_command(), typed)


def _discard(mode) -> TextIO:
    """A stream on os.devnull, in place of a standard stream that is closed."""
    # effect-exempt: opens os.devnull; nothing is written to any file
    stream = Path(os.devnull).open(mode, encoding="utf-8")  # noqa: SIM115  # pylint: disable=consider-using-with
    with contextlib.suppress(OSError):
        os.set_inheritable(stream.fileno(), True)  # like the stream it replaces, for the child programs
    return cast("TextIO", stream)


def ready_streams():
    """Prepare the standard streams of a process that starts: UTF-8 output, and a place that discards for a closed one.

    Python sets a stream that the caller closed (`>&-`, or Windows without a console) to `None`. Then
    `print(…, file=sys.stderr)` writes to stdout, and the next file opened takes the free descriptor: a child
    program that writes to its own output would write into that file."""
    # In this order, each one takes back its own descriptor (0, 1 and 2): the system gives the lowest free one.
    sys.stdin = sys.stdin or _discard("r")
    sys.stdout = sys.stdout or _discard("w")
    sys.stderr = sys.stderr or _discard("w")
    for stream in (sys.stdout, sys.stderr):
        # A Windows pipe defaults to cp1252. TextIO does not declare `reconfigure`; a stream without it stays as it is.
        with contextlib.suppress(AttributeError, OSError):
            stream.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]


def audited(args, execute):
    """Wrap the run of a command with the lock, the audit log and the error/interruption trail."""
    started = time.monotonic()
    event = {
        "at": now(),
        "operation": args.command,
        "status": "running",
        "state_committed": False,
        "recovered": False,
        "warnings": [],
    }
    token = ACTIVE.set(event)
    project = getattr(args, "project", None)
    read_only = (
        args.command in READ_ONLY_COMMANDS
        or (
            args.command,
            getattr(args, "action", None),
        )
        in READ_ONLY_ACTIONS
    )
    own_lock = (args.command, getattr(args, "action", None)) in OWN_LOCK_ACTIONS
    self_locked = args.command in SELF_LOCKED_COMMANDS
    log = diagnostics_path(project)
    # `init` in a folder that does not exist yet: if it fails, the folder goes away and the diagnostic goes to
    # `$GB_HOME/diagnostics.jsonl` (the one used when there is no project), not to a folder that the person
    # never created.
    fresh_init = args.command == "init" and bool(project) and not _visible(Path(project).expanduser())
    result = None
    failure = None
    try:
        if missing_project_tree(args.command, project):
            _refuse_missing_project(getattr(args, "project_typed", None) or project)
        with project_lock(None if read_only or own_lock or self_locked else project):
            if not getattr(args, "project_not_operated", False):
                _surface_layout_shape(args.command, project, getattr(args, "project_typed", None))
            result = execute(args)
            _say_once(event)
            event["status"] = "success"
            # A command that already put the warnings of the event in its own list (`export`) marks the event;
            # the warnings stay in the event, and so in diagnostics.jsonl.
            if event["warnings"] and isinstance(result, dict) and not event.get("warnings_in_result"):
                result = {**result, "warnings": _with_recorded(result.get("warnings"), event["warnings"])}
            return result
    except Exception as exc:  # noqa: BLE001 - every failure leaves one classified event, never a "running" one
        app_log = None if fresh_init else _app_log(project)
        # Outside the project tree (destination in $GB_HOME) there is no `brolls/` and no pending write.
        project, log = _failure_destination(project, fresh_init)
        _classify_audited_error(event, exc, log, project)
        failure = _audited_error_failure(args, event, log, app_log)
        _attach_route(failure, exc, args)
        raise failure from None
    except KeyboardInterrupt:
        app_log = None if fresh_init else _app_log(project)
        project, log = _failure_destination(project, fresh_init)
        _classify_interrupt(event, project)
        failure = _audited_error_failure(args, event, log, app_log)
        raise failure from None
    finally:
        event["duration_ms"] = round((time.monotonic() - started) * 1000)
        if _audit_log_wanted(event, log, read_only or self_locked, in_project=bool(project)):
            _write_audit_log(event, log, failure, result)
        ACTIVE.reset(token)


def write_diagnostics_log(project, event):
    """Append one diagnostics event to `diagnostics_path(project)`; best-effort.

    Used by cli.py's fallback handler for errors that happen outside audited() (e.g.
    before argument parsing finishes). Without a project, or in a folder with no `brolls/`
    yet (no tree is created just to keep an error), the event goes to
    `$GB_HOME/diagnostics.jsonl`. Returns the log path, or None when it could not write.
    """
    _project, log = _failure_destination(project, fresh_init=False)
    if log is None:
        return None
    event = {"at": now(), **event}
    try:
        _append_diagnostic_line(log, diagnostic_line(event))
        return log
    except OSError:
        return None


class OperationError(Exception):
    def __init__(self, payload):
        self.payload = payload
        super().__init__(payload.get("message", "The operation failed."))
