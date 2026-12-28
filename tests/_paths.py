"""Paths shared by the tests: the repository root, the CLI and the pair of SKILL.md files.

It also chooses *which* CLI the subprocess tests exercise:

- `GB_TEST_CLI=checkout` (default): `python scripts/gb.py`, straight from the repository.
- `GB_TEST_CLI=wheel`: `GB_TEST_WHEEL_PYTHON -P -m getbrolls`, the package installed
  from a wheel in a venv outside the repository (`-P` keeps the current folder out of
  `sys.path`; `_isolation` also removes `PYTHONPATH` in this mode).

Only the subprocesses change. The in-process tests (`cli.main`, imports of
`getbrolls`) always exercise the checkout, in any mode.

Importing this module has the side effect of inserting `scripts/` into
`sys.path`, exactly as each test file does today at its own
beginning; here it happens only once, on import.
"""

import functools
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "gb.py"
SKILLS = (ROOT / "SKILL.md", ROOT / "skills" / "get-brolls" / "SKILL.md")
# The two folders of the official origin (pinned by the core): bridges to external tools and getbrolls plugins.
OFFICIAL_ROOTS = (ROOT / "plugins" / "bridges", ROOT / "plugins" / "getbrolls")

sys.path.insert(0, str(ROOT / "scripts"))

MODE = os.environ.get("GB_TEST_CLI", "checkout")
if MODE not in {"checkout", "wheel"}:
    raise RuntimeError(f"GB_TEST_CLI must be 'checkout' or 'wheel', not {MODE!r}.")
WHEEL_MODE = MODE == "wheel"
WHEEL_PYTHON = os.environ.get("GB_TEST_WHEEL_PYTHON")
if WHEEL_MODE and not WHEEL_PYTHON:
    raise RuntimeError("GB_TEST_CLI=wheel needs GB_TEST_WHEEL_PYTHON: the python of the venv with the wheel installed.")

# What every subprocess test uses instead of `[sys.executable, CLI]`.
CLI_ARGV: tuple[str, ...] = (str(WHEEL_PYTHON), "-P", "-m", "getbrolls") if WHEEL_MODE else (sys.executable, str(CLI))


def pinned_version(name: str) -> str:
    """The version `name` is pinned to in `requirements.txt` (or `requirements-bootstrap.txt`, for `pip`).

    Read straight from the files with a pattern of its own, not through `venv_check.pinned_versions`, so a test that
    compares against the product's reading of the pins still has an independent source of truth.
    """
    for filename in ("requirements.txt", "requirements-bootstrap.txt"):
        text = (ROOT / filename).read_text(encoding="utf-8")
        found = re.search(rf"^{re.escape(name)}==([^\s\\;]+)", text, re.MULTILINE)
        if found:
            return found.group(1)
    raise LookupError(f"{name} is not pinned in requirements.txt or requirements-bootstrap.txt")


def cli(*args) -> list[str]:
    """Full argv of a call to the CLI under test."""
    return [*CLI_ARGV, *map(str, args)]


def wheel_origin(version_output: str) -> str | None:
    """Origin of the data that `--version` reports ("wheel" or "checkout"); None when it reports none."""
    found = re.search(r"\b(wheel|checkout)\b", version_output, re.IGNORECASE)
    return found.group(1).lower() if found else None


@functools.cache
def _wheel_cli_command() -> tuple[str, ...]:
    """Prefix that the installed package puts on the suggested commands (asked of the package, once)."""
    probe = "import json; from getbrolls import _paths; print(json.dumps(_paths.cli_command()))"
    done = subprocess.run(
        [str(WHEEL_PYTHON), "-P", "-c", probe], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return tuple(json.loads(done.stdout))


def _install():
    # Late import: `_isolation` must come before any `getbrolls`.
    return importlib.import_module("getbrolls._paths")


def command_text(*args: str, os_name: str | None = None) -> str:
    """Full CLI command of this installation, as `status` would write it."""
    install = _install()
    return " ".join([install.cli_prefix_text(os_name), *(install.quote_arg(arg, os_name) for arg in args)])


def _nt_backslashes(text: str, start: int) -> tuple[str, int]:
    """Backslashes from `start` on: (literal text, next index)."""
    end = start
    while end < len(text) and text[end] == "\\":
        end += 1
    count = end - start
    if end < len(text) and text[end] == '"':
        if count % 2:
            return "\\" * (count // 2) + '"', end + 1
        return "\\" * (count // 2), end
    return "\\" * count, end


def _nt_token(text: str, start: int) -> tuple[str, int]:
    """One argument by the rules of CommandLineToArgvW, from `start` on."""
    out: list[str] = []
    quoted = False
    index = start
    while index < len(text):
        char = text[index]
        if char in " \t" and not quoted:
            break
        if char == "\\":
            literal, index = _nt_backslashes(text, index)
            out.append(literal)
        elif char == '"':
            if quoted and text[index + 1 : index + 2] == '"':
                out.append('"')
                index += 2
            else:
                quoted = not quoted
                index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out), index


def _split_nt(text: str) -> Iterator[str]:
    index = 0
    while True:
        while index < len(text) and text[index] in " \t":
            index += 1
        if index >= len(text):
            return
        token, index = _nt_token(text, index)
        yield token


def split_command(text: str, os_name: str | None = None) -> list[str]:
    """Inverse of `command_text`: the argv that the system terminal would see (without an OS, the installation's)."""
    system = os_name if os_name is not None else _install()._os_name()  # pylint: disable=protected-access
    return list(_split_nt(text)) if system == "nt" else shlex.split(text)


def suggested_argv(command: str) -> list[str]:
    """Remove the CLI prefix from a suggested command (status/brief), in the format of the OS.

    A command generated in process (`command_for`, `next_action`) carries the prefix of the checkout
    that runs the tests. In wheel mode, what comes out of a subprocess carries the prefix of the installed
    package; then one of the two is valid, and no other.
    """
    install = _install()
    tokens = split_command(command)
    prefixes = [install.cli_command()]
    if WHEEL_MODE:
        prefixes.append(list(_wheel_cli_command()))
    for prefix in prefixes:
        if tokens[: len(prefix)] == prefix:
            return tokens[len(prefix) :]
    raise AssertionError((tokens, prefixes))
