#!/usr/bin/env python3
"""getbrolls CLI. Run from any working directory.

The version guard runs before importing the package, which needs Python 3.11+: keep this
file syntax-trivial (no f-strings, walrus, match or new typing) so an older Python can
parse it and print the friendly message instead of a traceback.
"""

import sys

MIN_PYTHON = (3, 11)
EXIT_PREREQUISITE = 4


def python_too_old(version_info=None):
    """Friendly message when the interpreter is older than MIN_PYTHON, else None."""
    version = sys.version_info if version_info is None else version_info
    if tuple(version[:2]) >= MIN_PYTHON:
        return None
    # `%` on purpose: without an f-string, any Python 3 can still read this file.
    return "getbrolls needs Python %d.%d or newer; you have %d.%d." % (  # noqa: UP031  # pylint: disable=consider-using-f-string
        MIN_PYTHON[0],
        MIN_PYTHON[1],
        version[0],
        version[1],
    )


def main():
    """Guard the interpreter version, then run the real CLI."""
    msg = python_too_old()
    if msg:
        if sys.stderr is not None:  # closed by the caller (`2>&-`): the exit code still tells
            sys.stderr.write(msg + "\n")
        return EXIT_PREREQUISITE
    from getbrolls.cli import entrypoint  # pylint: disable=import-outside-toplevel  # only after the guard

    return entrypoint()


if __name__ == "__main__":
    raise SystemExit(main())
