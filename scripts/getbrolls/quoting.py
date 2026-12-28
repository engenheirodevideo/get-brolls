"""Quotes for the arguments of a command that getbrolls suggests, for whoever pastes it in a terminal.

The value may come from a project that somebody else made (a line of BRIEF.md, an id of the manifest, a folder name).
On macOS and Linux single quotes keep every character. On Windows the same line may go to PowerShell, to cmd or to
Git Bash, and no quotes keep every character in the three: a `"` or a `$(...)` could end the value and run the rest.
There, what one of them would read as its own never goes into the command.
"""

import os
import re
import shlex
import unicodedata

# On Windows, only what no shell (Git Bash, PowerShell, cmd) reinterprets goes without quotes.
_NT_SAFE = frozenset("_-.:/=+")

# What means something inside double quotes to at least one of the three, wherever it is: a quote (PowerShell takes the
# curly ones as the same), a backtick and a control character (a line break ends the command in cmd).
_NT_ALWAYS = re.compile('["`\u201c\u201d\u201e\u0000-\u001f\u007f-\u009f\u2028\u2029]')
# `$` before a name or `(`, and `!` before anything but a blank, `=` or the end (the history of Git Bash). Looked at in
# the text that goes out, after the others: a `?` in the place of a line break would complete a `!?` or a `$?`.
_NT_BEFORE = re.compile(r"\$(?![ .,;)%=]|\Z)|!(?![ =]|\Z)")
# `%NAME%` and `%NAME:~0,3%` in cmd. The name is looked at without taking the second `%`, which may open another one.
_NT_VARIABLE = re.compile(r"%(?=([A-Za-z_][\w().-]*)(?::[^%]*)?%)")
_HEX_PAIR = re.compile(r"[0-9A-Fa-f]{2}")


def _posix_reads(char: str) -> bool:
    """Control characters do nothing good in a line to paste. A line break and a tab are safe between single quotes."""
    return unicodedata.category(char) == "Cc" and char not in "\t\n"


def _names_a_variable(name: str) -> bool:
    """Would cmd put a value in place of `%name%`? The `%C3%A9` of a link is one only when that name exists."""
    if not _HEX_PAIR.fullmatch(name):
        return True
    return name.upper() == "CD" or name.upper() in {key.upper() for key in os.environ}


def without_active(value: str, instead: str, *, windows: bool) -> str:
    """`value` with `instead` in place of each character that a terminal of that system could read as its own."""
    if not windows:
        return "".join(instead if _posix_reads(char) else char for char in value)
    value = _NT_VARIABLE.sub(lambda found: instead if _names_a_variable(found[1]) else "%", value)
    return _NT_BEFORE.sub(lambda _: instead, _NT_ALWAYS.sub(lambda _: instead, value))


def _in_double_quotes(value: str) -> str:
    """`value` between double quotes, with the backslashes before the closing one doubled (`C:\\folder\\`)."""
    ending = len(value) - len(value.rstrip("\\"))
    return f'"{value}{chr(92) * ending}"'


def quote(value: str, *, windows: bool) -> str:
    """One argument, quoted. What cannot be kept becomes `?`: the command then fails with that name, and runs nothing
    that was hidden in the value."""
    value = without_active(value, "?", windows=windows)
    if not windows:
        # `=name` without quotes is the path of that program in zsh, the terminal of macOS.
        return f"'{value}'" if value.startswith("=") and shlex.quote(value) == value else shlex.quote(value)
    if value and all(char.isalnum() or char in _NT_SAFE for char in value):
        return value
    return _in_double_quotes(value)


def option(name: str, value: str, *, windows: bool) -> str:
    """`--name value` for a free text. One that starts with a hyphen (a line of dialogue) goes in the same argument
    as the name, or the command would read it as another option."""
    if value.startswith("-"):
        return quote(f"{name}={value}", windows=windows)
    return f"{name} {quote(value, windows=windows)}"
