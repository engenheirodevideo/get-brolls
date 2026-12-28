"""Entry point of the command line: `main`, error rendering and exit codes."""

# pylint: disable=missing-function-docstring,broad-exception-caught
# Legacy: occurrences that already existed in `entrypoint` (body identical to the code before 2.6.0).
# The contract (parser, summaries and exit codes) lives in `cli_parser`, `cli_project_args` and
# `cli_summaries`; this module reexports them, for whoever reads the surface in `getbrolls.cli`.

import contextvars
import errno
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import _paths, labels, logs, redaction
from .cli_parser import _check_filled_in, _check_preset_name, build_parser, parse_args  # noqa: F401 -- build_parser is reexported: tests keep reading it here; pylint: disable=unused-import
from .cli_project_args import FORMAT_GATE_SUBCOMMANDS  # noqa: F401 -- reexported: tests keep reading it here; pylint: disable=unused-import
from .cli_summaries import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    EXIT_CODES,
    EXIT_INTERNAL_ERROR,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_OPERATION_ERROR,
    EXIT_PREREQUISITE,
    EXIT_USAGE_ERROR,
    SUMMARIES,
)
from .errors import EnvReadError, PrerequisiteError, Refusal, UsageError
from .runtime import (
    READ_ONLY_ACTIONS,
    READ_ONLY_COMMANDS,
    SELF_LOCKED_COMMANDS,
    OperationError,
    audited,
    error_code_for,
    exit_code_for,
    is_folder,
    missing_project_tree,
    ready_streams,
    writes_installation,
)

# Only these commands exit 4 with the result in stdout (`"ready": false`); in the others, 4
# is always a prerequisite error as JSON in stderr.
PREREQUISITE_COMMANDS = ("doctor", "setup")
# The options, besides `--project`, with a file or a folder that the person typed (`_note_typed_files`).
_TYPED_FILES = ("file", "context_image", "full_preview_file", "path", "root", "source")
_RESULT_EXIT: contextvars.ContextVar[int] = contextvars.ContextVar("getbrolls_result_exit", default=EXIT_OK)


def _given_option_names(argv, args):
    """Names of the options passed, never their values (values can be URLs or free text).

    A token only counts when the parsed namespace has that option: a free-text value
    that happens to start with `--` must not reach the log as if it were a flag name.
    """
    names = []
    for token in argv:
        if not token.startswith("--"):
            continue
        name = token[2:].split("=", 1)[0]
        if hasattr(args, name.replace("-", "_")) and name not in names:
            names.append(name)
    return ",".join(names) if names else None


def _log_early_refusal(args, error_code, reason):
    """Log `command_refused` when the `.env` or the profile stops the command before the log.

    This error comes out before the log, the lock and the audit: no file is created, not even the app log.
    Only the stderr mirror (`GB_LOG_STDERR=1`) shows the line, before the error JSON. `reason` is
    the reason of the profile (`untrusted`, `changed`, `invalid` or `requires`, or the one of a file in the
    `GB_HOME` of the profile, such as `link`) or the one of the `.env` (`env_missing`, `env_process_only_key`,
    `env_gb_home`, `env_unreadable`, `env_encoding`); a usage error without a reason of its own comes out as
    `usage`, and an I/O error that is not the `.env` (a folder without permission in the path), as `io`.
    """
    logs.configure(None, read_only=True)
    logs.event(
        logs.get("cli"),
        logging.WARNING,
        "command_refused",
        command=args.command,
        error_code=error_code,
        reason=reason,
    )
    logs.shutdown()


def _load_env_early(args):
    """Activate the profile and load the `.env` before the log is configured (GB_LOG_LEVEL can live in it).

    A usage error (`UsageError`: a missing file, `GB_ENV_FILE` or `GB_HOME` where they are not
    allowed, a `getbrolls.toml` that is invalid or not trusted) becomes an `OperationError` right here,
    without touching the project; a `requires` of the profile that does not match becomes `PREREQUISITE_MISSING`,
    and a `.env` that does not open (`EnvReadError`) or another I/O failure (`OSError`: a folder without
    permission in the path of the profile or of `$GB_HOME`) becomes `IO_ERROR`.
    Another error of the `.env` (an unknown key) is left to `execute()`, which raises it inside
    the audit; loading it again there is harmless (`setdefault`, and the activation of the
    profile is reused).
    """
    from .env_loader import load_environment

    try:
        load_environment(args, warn=False)
    except UsageError as exc:
        _log_early_refusal(args, "USAGE_ERROR", exc.reason or "usage")
        raise OperationError(
            {"operation": args.command, "status": "error", "error_code": "USAGE_ERROR", "message": str(exc)}
        ) from None
    except PrerequisiteError as exc:
        _log_early_refusal(args, "PREREQUISITE_MISSING", "requires")
        raise OperationError(
            {"operation": args.command, "status": "error", "error_code": "PREREQUISITE_MISSING", "message": str(exc)}
        ) from None
    except ValueError:
        pass  # `execute()` raises it again, inside the audit
    except OSError as exc:
        # An I/O error that the person can fix (permission), not a bug: it comes out like the other errors of the
        # `.env`, before the log and without touching the project. `env_unreadable` only when it is the `.env` itself.
        _log_early_refusal(args, "IO_ERROR", "env_unreadable" if isinstance(exc, EnvReadError) else "io")
        raise OperationError(
            {"operation": args.command, "status": "error", "error_code": "IO_ERROR", "message": io_error_message(exc)}
        ) from None


def io_error_message(exc):
    """Message for an `OSError` from before the command: the `.env` that does not open, or the
    path (file or folder) that could not be accessed."""
    detail = exc.strerror or str(exc)
    if isinstance(exc, EnvReadError):
        shown = getattr(exc, "shown", None) or labels.shown(exc.filename)
        return f"Could not read {shown} ({detail}). Check the permissions of the file and try again."
    return labels.os_message(exc)


def _expand_project(args):
    """`--project '~/…'` with a raw `~` (in quotes, `--project=~/…`, PowerShell) means the home folder.

    Only once, right after the parse: lock, manifest, rules and log read the same path.
    Without this, `status` and `brief` expanded it on their own and the rest wrote to `./~/…`."""
    project = getattr(args, "project", None)
    labels.forget_typed_project()
    if project:
        # As typed (`~/x` included): the refusals give this back, never the expanded home folder.
        args.project_typed = project
        try:
            expanded = str(Path(project).expanduser())
            if _unknown_tilde_user(project):
                raise RuntimeError(project)
            args.project = expanded
            labels.note_typed_project(project, expanded)
            _refuse_link_loop(project, expanded)
        except RuntimeError:
            # `~other_user/…` of an account that does not exist here (or has no home folder): the typed
            # path is what does not work, it is not a bug, and no command may run with it.
            raise UsageError(
                f"--project {project}: could not expand the `~` (unknown user, or a user without a home "
                "folder). Use the full path of the project folder."
            ) from None


def _note_typed_files(args):
    """An I/O error gives back as typed the file or folder of an option (`labels.as_typed`), as it does `--project`."""
    given = vars(args)
    for name in _TYPED_FILES:
        typed = given.get(name)
        if isinstance(typed, str) and typed.strip():
            labels.note_typed_file(typed)


def _is_link_loop(exc):
    """Windows has no `ELOOP`: a loop is `ERROR_CANT_RESOLVE_FILENAME`, with `errno` 22."""
    return exc.errno == errno.ELOOP or getattr(exc, "winerror", None) == _paths.WINERROR_CANT_RESOLVE_FILENAME


def _refuse_link_loop(typed, path):
    """A `--project` whose path goes through a link loop: a usage error, the same in 3.11 (`RuntimeError`
    of `resolve`) and in 3.14 (`ELOOP`). Any other error of the `stat` is left to the command.

    Windows only says "loop" when the loop is the last name; with the loop in a component in the middle, the
    error of the whole path is another one (path not found). Then the parents are checked from the nearest
    to the farthest, up to the first one that answers without an error: a loop in any of them
    is the loop of the path."""
    path = Path(path)
    try:
        path.stat()
    except OSError as exc:
        if _is_link_loop(exc) or _parent_loops(path):
            raise UsageError(
                f"--project {typed}: the path has a loop of symbolic links or a link that does not resolve. "
                "Point to the real project folder."
            ) from None


def _parent_loops(path):
    """Is any parent of `path`, before the first one that answers `stat` without an error, a link loop?"""
    for parent in path.parents:
        try:
            parent.stat()
        # Any other error on a parent (EACCES, ENOENT, ENOTDIR) is walked past: the command refuses the project.
        except OSError as exc:
            if _is_link_loop(exc):
                return True
        else:
            return False
    return False


def _unknown_tilde_user(project):
    """A `~name/…` whose home folder does not exist on this machine?

    On POSIX an unknown user already makes `expanduser` raise; on Windows `ntpath`
    guesses `C:\\Users\\name` without checking, and the command would run in a folder that belongs to nobody.
    `~` alone and `~name` with a real home folder are still expanded as always."""
    if not project.startswith("~"):
        return False
    separators = "".join(sep for sep in (os.sep, os.altsep) if sep)
    head = project[1:]
    for separator in separators:
        head = head.split(separator, 1)[0]
    if not head:
        return False
    profile = Path("~" + head).expanduser()  # RuntimeError (POSIX, unknown user): the caller refuses it
    # lenient: a profile folder that cannot be inspected counts as missing (the refusal names the path)
    return not profile.is_dir()


def _expanded(path):
    """`path` with the leading `~` expanded; without a home folder to resolve it, as it came."""
    try:
        return str(Path(path).expanduser())
    except RuntimeError:
        return path


def _serve_writes(args):
    """Will `serve` write to the project? Then its `event=op` lines go to getbrolls.log.

    `serve` does not take the lock or create the tree (it is read-only for the lock), but the
    server writes `.serve.pid`, `.serve.log` and the decisions in `reviews/`, and `--stop`
    kills a process: the project log records that. Only with the tree ready (the Storyboard
    already generated; for `--stop`, a `.serve.pid`), so that it never creates `brolls/` or a log in a
    `--stop` that has nothing to stop. It never raises.
    """
    project = getattr(args, "project", None)
    if args.command != "serve" or not project:
        return False
    name = ".serve.pid" if getattr(args, "stop", False) else "review.html"
    try:
        return _paths.strict_is_file(Path(project).expanduser() / "brolls" / name)
    except (OSError, RuntimeError, ValueError):
        return False


def _serve_error_payload(exc):
    """The error JSON of a foreground `serve`: `error`, `error_code` and, in a refusal with a reason, `reason_code`."""
    # `OSError` (the `.env` that does not open, the port that the system denies) is IO_ERROR, exit 1.
    message = io_error_message(exc) if isinstance(exc, OSError) else str(exc)
    payload = {"error": message, "error_code": error_code_for(exc)}
    if isinstance(exc, Refusal):
        payload["reason_code"] = exc.reason_code
    return payload


def main(argv=None):
    """Parse, configure the log and the lock, and run the command with the audit and a start and end log line."""
    from .commands import execute, with_summary

    args = parse_args(argv)
    _expand_project(args)
    _note_typed_files(args)
    logs.set_command(args.command)
    if args.command == "serve" and not (args.background or args.stop):
        # `serve` blocks in serve_forever() and owns its own stdout contract (one JSON
        # line with the URLs, printed by serve.run() itself, then nothing else): it does
        # not go through the JSON-wrapping in entrypoint(), so it exits directly here.
        try:
            from . import serve  # local: only this command needs the server

            serve.filter_output()  # the background child: its own log gets redacted lines only
            # The `.env` and the profile before the log: `GB_LOG_LEVEL=off` can live in them. An error here
            # comes out through the same error JSON as `execute()`, just below.
            from .env_loader import load_environment

            load_environment(args, warn=False)
            if _serve_writes(args):
                logs.configure(args.project, read_only=False)
            raise SystemExit(execute(args))
        except (ValueError, OSError) as exc:
            # `OSError` (the `.env` that does not open, the port that the system denies) is IO_ERROR, exit 1.
            payload = _serve_error_payload(exc)
            print(redaction.visible_json(json.dumps(payload, ensure_ascii=False)))
            raise SystemExit(exit_code_for(payload["error_code"])) from None
        finally:
            logs.shutdown()

    # A `.env` that is missing or that tries to set what it may not is a usage error: it comes out before
    # the log, the lock and the audit, without creating anything in `brolls/`. (A foreground `serve`,
    # above, has its own output contract and gets the error from `execute()`.)
    _load_env_early(args)
    project = getattr(args, "project", None)
    read_only = args.command in READ_ONLY_COMMANDS or (args.command, getattr(args, "action", None)) in READ_ONLY_ACTIONS
    _check_preset_name(args)
    _check_filled_in(args)
    # `init`/`migrate` validate before they create: the app log cannot create `brolls/` before that.
    # A stage command in a folder that does not exist is refused: the log does not create the tree either.
    tree_pending = missing_project_tree(args.command, project) or (
        args.command in SELF_LOCKED_COMMANDS and not (project and is_folder(Path(project, "brolls")))
    )
    # Without a project, a command that changes the installation writes `$GB_HOME/logs/getbrolls.log`; one that
    # only reads creates no file.
    logs.configure(
        project,
        read_only=(read_only or tree_pending) and not _serve_writes(args),
        installation=writes_installation(args),
    )

    try:
        log = logs.get("cli")
        logs.event(
            log,
            logging.INFO,
            "command_start",
            command=args.command,
            read_only=read_only,
            options=_given_option_names(sys.argv[1:] if argv is None else argv, args),
        )
        started = time.monotonic()
        try:
            result = audited(args, lambda parsed: with_summary(parsed.command, execute(parsed)))
        except OperationError as exc:
            # `reason` only when the refusal brought a `reason_code`: the log without it stays as it was.
            reason = {"reason": exc.payload["reason_code"]} if "reason_code" in exc.payload else {}
            logs.event(
                log,
                logging.INFO,
                "command_end",
                command=args.command,
                status="error",
                error_code=exc.payload.get("error_code"),
                **reason,
                ms=round((time.monotonic() - started) * 1000),
                outcome="error",
            )
            raise
        logs.event(
            log,
            logging.INFO,
            "command_end",
            command=args.command,
            status="ok",
            error_code=None,
            ms=round((time.monotonic() - started) * 1000),
            outcome="ok",
        )
        _RESULT_EXIT.set(result_exit(args.command, result, getattr(args, "action", None)))
        return result
    finally:
        logs.shutdown()


def result_exit(command, result, action=None):
    """Exit code of a command that worked: 4 for `doctor`/`setup` with
    `"ready": false`; 1 for `analysis --action check` with `"ok": false` and for a
    `setup --upgrade` whose upgrade failed with the venv rebuilt at the pinned version
    (`upgrade.status: "failed"`, `ready: true`): the result goes to stdout all the same,
    for gates that read the exit code; 0 for the rest."""
    if command in PREREQUISITE_COMMANDS and isinstance(result, dict) and result.get("ready") is False:
        return EXIT_PREREQUISITE
    if (command, action) == ("analysis", "check") and isinstance(result, dict) and result.get("ok") is False:
        return EXIT_OPERATION_ERROR
    if command == "setup" and isinstance(result, dict) and (result.get("upgrade") or {}).get("status") == "failed":
        return EXIT_OPERATION_ERROR
    return EXIT_OK


def _print_error(payload):
    """One JSON error line in stderr, with no traceback or repr (those stay in the diagnostics)."""
    clean = {k: v for k, v in payload.items() if k not in ("traceback", "repr")}
    try:
        print(redaction.visible_json(json.dumps(clean, ensure_ascii=False)), file=sys.stderr, flush=True)
    except OSError:
        _silence(sys.stderr)  # nobody reads the errors, or the disk is full: the exit code still tells what happened


def _closed_pipe(exc):
    """Did the reader of the pipe close before the end of the write to stdout (`| head`), or can stdout not be written
    at all (`1</dev/null`: EBADF)?

    On POSIX a closed pipe is `BrokenPipeError` (EPIPE). On Windows, writing to a pipe without a reader
    fails with ERROR_NO_DATA, which the CRT delivers as an `OSError` EINVAL. That only counts for the
    write of the result, never for an EINVAL that comes from the command itself.
    """
    return isinstance(exc, BrokenPipeError) or exc.errno in (errno.EPIPE, errno.EINVAL, errno.EBADF)


def _silence(stream):
    """After a write to `stream` failed, point it to devnull: the flush when the
    interpreter exits does not raise again (or print "Exception ignored ...")."""
    try:
        target = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return  # a stream without a descriptor (redirected in memory): nothing to flush at the end
    if not isinstance(target, int):
        return
    # effect-exempt: opens os.devnull to silence a broken output pipe; nothing is written to any file
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, target)
    except OSError:
        pass
    finally:
        os.close(devnull)


def _end_quietly():
    """The last flush, here and not when the interpreter shuts down: `--help`, `--version` and a usage error leave
    argparse with their text still in the buffer, and a closed pipe would become exit 120 and a note on stderr."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except OSError as exc:
            if _closed_pipe(exc):
                _silence(stream)


def _write_result(result):
    """Print the result and return the exit code of the command."""
    try:
        print(redaction.visible_json(json.dumps(result, ensure_ascii=False, indent=2)))
        # Flush here, inside the `try`: with `| head` the pipe error arrives now, and not when
        # the interpreter shuts down, where it would become a traceback in stderr.
        sys.stdout.flush()
    except OSError as exc:
        _silence(sys.stdout)
        if not _closed_pipe(exc):
            # The command ended, but its result did not reach stdout (a full disk): an I/O error, not a bug.
            message = f"The command ended, but its result could not be written to the output. {labels.os_message(exc)}"
            _print_error({"error": message, "error_code": "IO_ERROR"})
            return exit_code_for("IO_ERROR")
    return _RESULT_EXIT.get()


def entrypoint():
    ready_streams()
    _RESULT_EXIT.set(EXIT_OK)
    try:
        return _write_result(main())
    except OperationError as exc:
        _print_error({"error": str(exc), **exc.payload})
        return exit_code_for(exc.payload.get("error_code"))
    except (PrerequisiteError, UsageError) as exc:
        # Raised outside `audited` (before the parse finishes, for example).
        code = error_code_for(exc)
        _print_error({"error": str(exc), "error_code": code})
        return exit_code_for(code)
    except KeyboardInterrupt:
        _print_error({"error": "The operation was interrupted.", "error_code": "INTERRUPTED"})
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        # The consumer end of a pipe (e.g. `| head`) closed early; this is an ordinary,
        # expected shutdown, not a bug — do not report it as INTERNAL_ERROR. The command
        # already ran: its exit (4 for `doctor` with `ready: false`) still stands.
        _silence(sys.stdout)
        return _RESULT_EXIT.get()
    except Exception as exc:  # noqa: BLE001 - last-resort CLI boundary, must exit as JSON not a raw traceback
        return _internal_error(exc)
    finally:
        _end_quietly()


def _internal_error(exc):
    """Last resort: write the traceback to the diagnostics and show only the type of the error."""
    # Anything audited() didn't already turn into an OperationError (e.g. an argparse-time
    # bug) must still exit as JSON, not a raw traceback breaking the CLI's output contract.
    from .runtime import REDACT_LIMIT, internal_error_text, redact_diagnostic, redacted_traceback, write_diagnostics_log

    project = _project_from_argv()
    event = {
        "operation": None,
        "status": "error",
        "error_code": "INTERNAL_ERROR",
        "type": type(exc).__name__,
        "repr": labels.for_log(redact_diagnostic(repr(exc), limit=None), REDACT_LIMIT),
        "traceback": redacted_traceback(),
    }
    log = write_diagnostics_log(project, event)
    app_log = logs.log_path(project)  # never raises: a file that cannot be checked is `None`
    _print_error(
        {
            "error": internal_error_text(type(exc).__name__, log),
            "error_code": "INTERNAL_ERROR",
            "type": type(exc).__name__,
            "log": str(log) if log else None,
            "app_log": str(app_log) if app_log else None,
        }
    )
    return EXIT_INTERNAL_ERROR


def _project_from_argv():
    """Best-effort --project value from sys.argv, for diagnostics logging before/around parse_args.

    Expanded like `_expand_project` does after the parse, so both name the same folder."""
    argv = sys.argv[1:]
    value = None
    if "--project" in argv:
        index = argv.index("--project")
        if index + 1 < len(argv):
            value = argv[index + 1]
    if value is None:
        value = next((item.split("=", 1)[1] for item in argv if item.startswith("--project=")), None)
    return _expanded(value) if value else None
