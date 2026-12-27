"""The `error_code` of an exception and the exit code the CLI gives it: the one place that decides both."""

from .errors import LockedError, PrerequisiteError, UsageError

# `error_code` → exit code of the CLI; any other code (INVALID_DATA,
# IO_ERROR, ...) is an operation or data error: 1. The complete table, with 0, is
# in `cli.EXIT_CODES`; this is the only place that decides the exit of an error. `LOCKED`
# (another process holds the lock of the project or of the runtime) exits 1, as an operation error,
# but with its own code, so that an automation knows that trying again later is enough.
ERROR_EXIT = {"USAGE_ERROR": 2, "INTERNAL_ERROR": 3, "PREREQUISITE_MISSING": 4, "LOCKED": 1, "INTERRUPTED": 130}
EXIT_FOR_OTHER_ERRORS = 1


def exit_code_for(error_code):
    """Exit code of an `error_code` of the error JSON."""
    return ERROR_EXIT.get(error_code, EXIT_FOR_OTHER_ERRORS)


def error_code_for(exc):
    """`error_code` of an exception that the person can fix (not a bug).

    A generic `ValueError` after the parse is still a data error (1), even when it is,
    in practice, wrong usage: only an explicit `UsageError` becomes `USAGE_ERROR`.
    """
    if isinstance(exc, UsageError):
        return "USAGE_ERROR"
    if isinstance(exc, PrerequisiteError):
        return "PREREQUISITE_MISSING"
    if isinstance(exc, LockedError):
        return "LOCKED"
    return "IO_ERROR" if isinstance(exc, OSError) else "INVALID_DATA"
