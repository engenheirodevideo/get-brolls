"""Old names: each one is refused with a message that gives the new way, without an alias or a second route.

An old name (command, action, flag, key or folder) never works: the message gives the new name and, for what is on
disk, the manual step that converts it (`migrate` only adopts layout 1; it does not move folders). A new command that
this version does not have yet is never mentioned as if it existed. The event `renamed_refused` carries only the
reason, never what the person typed.
"""

from typing import NamedTuple

from . import _paths, logs
from .errors import UsageError

_log = logs.get("renamed")


class Rename(NamedTuple):
    """A name that is gone: the old one, the new one, the log reason and (at parse time) the argparse suggestion.

    It is what the `GbArgumentParser.renamed` hook of a subcommand returns; to record another name that is gone, just
    return one more `Rename` for it.
    """

    old: str
    new: str
    reason: str
    tail: str = ""
    suggestion: str | None = None


def init_template() -> Rename:
    """`init --template` (the old flag) becomes `init --recipe`: the same `Rename` at parse time and at run time."""
    return Rename(
        "init --template",
        "init --recipe RECIPE",
        "init_template",
        tail=(
            " An old template does not become a recipe by itself: see the client's recipes with "
            "`recipe --action list` and create the project with `init --recipe RECIPE`."
        ),
        suggestion="--recipe",
    )


def message(old: str, new: str, tail: str = "") -> str:
    """ "`<old>` was renamed: it is now `<new>`.<tail>": the same message for a refusal at parse and at run time."""
    return f"`{old}` was renamed: it is now `{new}`.{tail}"


def unavailable_message(old: str, tail: str) -> str:
    """ "`<old>` was removed and has no replacement in this version.<tail>"."""
    return f"`{old}` was removed and has no replacement in this version.{tail}"


def message_en(old: str, new: str) -> str:
    """The same refusal without the tail, for the `error_en` that tools read."""
    return f"`{old}` was renamed: it is now `{new}`."


def usage(old: str, new: str, *, reason: str, tail: str = "") -> UsageError:
    """`UsageError` (exit 2) "`<old>` was renamed: it is now `<new>`.<tail>", already recorded in `renamed_refused`."""
    return logs.refusal(_log, "renamed_refused", UsageError(message(old, new, tail)), reason=reason)


def unavailable(old: str, *, reason: str, tail: str) -> UsageError:
    """`UsageError` (exit 2) for a name removed with no replacement in this version, recorded in `renamed_refused`."""
    return logs.refusal(_log, "renamed_refused", UsageError(unavailable_message(old, tail)), reason=reason)


def refuse(found: Rename) -> UsageError:
    """`usage` of a `Rename`, already recorded in `renamed_refused`."""
    return usage(found.old, found.new, reason=found.reason, tail=found.tail)


def refuse_at_parse(found: Rename) -> UsageError:
    """`refuse` before the log opens (the parse): like the `command_refused` of the `.env`, only the stderr mirror.

    No refusal opens the log or creates `$GB_HOME/logs/`; the line only appears with `GB_LOG_STDERR=1`.
    """
    logs.configure(None, read_only=True)
    try:
        return refuse(found)
    finally:
        logs.shutdown()


# (`found`, `where`) already warned about in this process: a command gives the warning once per old form and per
# project or client, not for each component.
_SEEN: set[tuple[str, str]] = set()


def adopt_hint(*scope: str) -> str:
    """The sentence to adopt layout 1: "To adopt layout 1 without moving anything: <migrate --action plan …>."."""
    return "To adopt layout 1 without moving anything: " + _paths.cli_hint("migrate", "--action", "plan", *scope) + "."


def old_shape(found: str, fix: str, *, where: str = "", text: str | None = None) -> None:
    """Warning `OLD_SHAPE`, once per process, per `found` and per `where` (the project's or the client's folder).

    A warning only counts as given when it reached a command in progress: without an active event nothing is recorded
    and the next call still warns. `text` replaces the whole text of the warning (the one for a file that is still
    read, only with a leftover key).
    """
    from . import runtime  # late import: the runtime brings in logs and http

    key = (found, where)
    if key in _SEEN or runtime.ACTIVE.get() is None:
        return
    runtime.record_warning("OLD_SHAPE", text or f"{found} is in an old shape and is not read. {fix}")
    _SEEN.add(key)


def reset_old_shape_warnings() -> None:
    """Forget the `OLD_SHAPE` warnings already given (tests in the same process)."""
    _SEEN.clear()
