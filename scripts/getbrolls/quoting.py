"""Quotes for the arguments of a command that getbrolls suggests, for whoever pastes it in a terminal.

The value may come from a project that somebody else made (a line of BRIEF.md, an id of the manifest, a folder name).
On macOS and Linux single quotes keep every character. On Windows the same line may go to PowerShell, to cmd or to
Git Bash, and no quotes keep every character in the three: a `"` or a `$(...)` could end the value and run the rest.
There, what one of them would read as its own never goes into the command.
"""

import os
import re
import shlex

# On Windows, only what no shell (Git Bash, PowerShell, cmd) reinterprets goes without quotes.
_NT_SAFE = frozenset("_-.:/=+")

# What means something inside double quotes to at least one of the three: a quote (PowerShell takes the curly ones as
# the same), a backtick, `$` before a name or `(`, `!` before a word (history of Git Bash) and a control character
# (a line break ends the command in cmd). A `$` or a `!` that ends a word is only text.
_NT_READS = re.compile('["`\u201c\u201d\u201e\u0000-\u001f\u007f-\u009f\u2028\u2029]|[$!](?![\\s.,;)%=]|$)')
# `%NAME%` and `%NAME:~0,3%` in cmd. The name is looked at without taking the second `%`, which may open another one.
_NT_VARIABLE = re.compile(r"%(?=([A-Za-z_][\w().-]*)(?::[^%]*)?%)")
_HEX_PAIR = re.compile(r"[0-9A-Fa-f]{2}")
# Control characters do nothing good in a line to paste. A line break and a tab are safe between single quotes.
_POSIX_READS = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f]")


def _names_a_variable(name: str) -> bool:
    """Would cmd put a value in place of `%name%`? The `%C3%A9` of a link is one only when that name exists."""
    if not _HEX_PAIR.fullmatch(name):
        return True
    return name.upper() == "CD" or name.upper() in {key.upper() for key in os.environ}


def without_active(value: str, instead: str, *, windows: bool) -> str:
    """`value` with `instead` in place of each character that a terminal of that system could read as its own."""
    if not windows:
        return _POSIX_READS.sub(lambda _: instead, value)
    value = _NT_VARIABLE.sub(lambda found: instead if _names_a_variable(found[1]) else "%", value)
    return _NT_READS.sub(lambda _: instead, value)


def _in_double_quotes(value: str) -> str:
    """`value` between double quotes, with the backslashes before the closing one doubled (`C:\\folder\\`)."""
    ending = len(value) - len(value.rstrip("\\"))
    return f'"{value}{chr(92) * ending}"'


def quote(value: str, *, windows: bool) -> str:
    """One argument, quoted. What cannot be kept becomes `?`: the command then fails with that name, and runs nothing
    that was hidden in the value."""
    value = without_active(value, "?", windows=windows)
    if not windows:
        return shlex.quote(value)
    if value and all(char.isalnum() or char in _NT_SAFE for char in value):
        return value
    return _in_double_quotes(value)
