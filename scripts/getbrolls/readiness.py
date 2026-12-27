"""What `doctor` and `setup --check` probe: required and optional executables, pins, installation data
and the human verdict. There is only one probe (`readiness_probe`), so that both give the same `ready`."""

import os
import re
import subprocess
import sys
from pathlib import Path

from . import _paths, effects, venv_state
from .bootstrap_messages import (
    MIN_NODE_MAJOR,
    NODE_TOO_OLD,
    PYTHON_FOR_PATH,
    PYTHON_ON_PATH,
    PYTHON_OUT_OF_RANGE,
    PYTHON_REINSTALL,
    STEP_TIMEOUT_S,
)
from .bootstrap_steps import _install_env
from .errors import DataRootError

# Real root of the skill/plugin: the suggested command cannot depend on the current folder.
INSTALLER = _paths.installer_hint()
# The fix when the data files exist but do not open: reinstalling never solves it.
DATA_PERMISSION_FIX = "Check the permissions of the getbrolls data folder (`install.data_root`) and try again."
SYSTEM_TOOLS = "install it with the package manager of your system; see docs/GUIDE.md#installation"

# Required executable → (command that solves it, real impact of its absence).
REQUIRED_EXECUTABLES = {
    "ffmpeg": (SYSTEM_TOOLS, "Preview, cut and verification are not available without it"),
    "ffprobe": (SYSTEM_TOOLS, "Preview, cut and verification are not available without it"),
    "curl": (SYSTEM_TOOLS, "The download of the Instagram CDN pairs is not available without it"),
    "node": (SYSTEM_TOOLS, "The Playwright CLI and the EJS runtime of yt-dlp are not available without it"),
    "npx": (SYSTEM_TOOLS, "The Playwright CLI cannot be installed or run without it"),
    "yt-dlp": (INSTALLER, "YouTube and TikTok are not available without it"),
    "playwright-cli": (INSTALLER, "Instagram is not available without it"),
}

# Absence expected in some environments: it does not block the main flow.
OPTIONAL_EXECUTABLES = {
    "deno": "Alternative to Node for the EJS runtime only",
    "bash": "Only for the optional YouTube helpers; the CLI does not depend on it",
}

OPTIONAL_KEYS = {
    "PEXELS_API_KEY": "Pexels search is off; set the key in the environment or in .env",
    "PIXABAY_API_KEY": "Pixabay search is off; set the key in the environment or in .env",
}


# Every executable that the doctor probes: the required ones plus the optional ones, without duplicates.
PROBED_EXECUTABLES = tuple(sorted(set(REQUIRED_EXECUTABLES) | set(OPTIONAL_EXECUTABLES)))


def _pin_problem(exc):
    """A wrong `GB_*_PATH` in `summary.missing`: the installer cannot repair a variable of the person."""
    return {"item": exc.key, "fix": f"correct {exc.key} or remove the variable", "note": exc.note}


def doctor_overrides():
    """Valid pins and invalid pins: a broken pin does not bring down the diagnosis."""
    from getbrolls.config import PATH_KEYS, PinError, pin_override

    active = {}
    problems = []
    for key in PATH_KEYS:
        try:
            val = pin_override(key)
        except PinError as exc:
            problems.append(_pin_problem(exc))
            continue
        if val:
            active[key] = str(val)
    return active, problems


def doctor_resolved(overrides):
    """Absolute executable actually used for each tool, or None when it is missing."""
    from getbrolls.config import TOOL_PATH_KEYS

    resolved = {}
    for name in PROBED_EXECUTABLES:
        if name == "yt-dlp":
            # What `social.command()` would use (pin, venv, PATH), never the PATH ahead of the venv.
            from .social import ytdlp_in_use

            try:
                found = ytdlp_in_use()[0]
            except ValueError:
                found = None
            resolved[name] = str(Path(found).resolve()) if found else None
            continue
        if name == "playwright-cli":
            found = playwright_in_use()[0]
        else:
            found = overrides.get(TOOL_PATH_KEYS.get(name) or "") or _paths.which(name)
        resolved[name] = str(Path(found).resolve()) if found else None
    return resolved


def data_fix():
    """How to put the data files back, in words: the copy of the tag in a checkout (the installer does not restore a
    file of the repository), a reinstall in the package."""
    return _paths.CHECKOUT_RESTORE if _paths.origin() == "checkout" else _paths.REINSTALL_HINT + "."


def data_commands():
    """The command that puts the data files back, ready to run as it is; in a checkout the choice is the person's
    (clone again or reinstall the plugin) and stays only in the text of `data_fix`."""
    return [] if _paths.origin() == "checkout" else [_paths.REINSTALL_COMMAND]


def data_problems():
    """(missing, no read permission) of the data files; all of them are missing without the folder."""
    try:
        return _paths.data_inventory()
    except DataRootError:
        return list(_paths.REQUIRED_DATA), []


def data_problem_notes(missing, unreadable):
    """The sentences of `doctor` and `setup --check` about the data: what is missing and what does not open."""
    notes = ["Missing: " + ", ".join(missing)] if missing else []
    return notes + (["No read permission: " + ", ".join(unreadable)] if unreadable else [])


def node_problem(version, ran=True):
    """Why Node does not work for the Playwright CLI, or `None`: the single rule of `setup` (before it builds `.tools`),
    `setup --check` and `doctor`. `version` is the last line of `node --version`; `ran` says whether it exited 0."""
    match = re.match(r"v?(\d+)\.", version or "") if ran else None
    if match and int(match.group(1)) >= MIN_NODE_MAJOR:
        return None
    return NODE_TOO_OLD.format(major=MIN_NODE_MAJOR, version=version or "unknown")


def _node_version_problem(node):
    """`node_problem` of the Node in `node`, running `node --version` (no shell, short timeout)."""
    try:
        done = effects.run(
            [node, "--version"],
            env=_install_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=STEP_TIMEOUT_S["probe"],
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return node_problem(None, ran=False)
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return node_problem(lines[-1] if lines else None, ran=done.returncode == 0)


def readiness_probe():
    """The probe that decides the `ready` of `doctor` and of `setup --check`: pins, social engine
    and the presence of each probed executable, by the same rule in both.

    The fifth item is `{executable: reason}` for what is in PATH but does not work (a Node below the minimum),
    which also comes out as missing in `executables`."""
    from .config import PinError
    from .social import doctor as social_doctor

    # An invalid pin becomes an item in `missing`; it does not end the diagnosis.
    overrides, pin_problems = doctor_overrides()
    try:
        social = social_doctor()
    except PinError as exc:
        social = {"engine": "yt-dlp", "installed": False, "error": str(exc)}
        # A `GB_VENV_PATH` that exists and has no yt-dlp in it only shows up here.
        if exc.key not in [problem["item"] for problem in pin_problems]:
            pin_problems.append(_pin_problem(exc))
    except ValueError as exc:
        social = {"engine": "yt-dlp", "installed": False, "error": str(exc)}
    _judge_ytdlp(social)
    executables = _doctor_executables(overrides, social)
    problems = {}
    node = _paths.which("node") if executables.get("node") else None
    if node:
        problem = _node_version_problem(node)
        if problem:
            executables["node"] = False
            problems["node"] = problem
    return overrides, pin_problems, social, executables, problems


def _judge_ytdlp(social):
    """The yt-dlp in use only counts if it works: its venv imports `yt_dlp` and, with no venv
    in use, no managed venv was left half done (`venv_state.ytdlp_problem`)."""
    problem = venv_state.ytdlp_problem(social.get("source"), social.get("executable"))
    if problem:
        social["installed"] = False
        social["problem"] = problem


def _pinned_fixes(pins):
    """{executable: fix} where installing changes nothing: with a wrong pin of yt-dlp, the pin still wins."""
    fixes = [pin["fix"] for pin in pins if pin["item"] in ("GB_YTDLP_PATH", "GB_VENV_PATH")]
    return {"yt-dlp": fixes[0]} if fixes else {}


def python_problem():
    """The row of a Python outside 3.11–3.14 (`uv` ignores the upper bound of the package), or None.

    `setup` refuses this Python, so `doctor` and `setup --check` cannot call the installation ready."""
    major, minor = sys.version_info[:2]
    if (3, 11) <= (major, minor) <= (3, 14):
        return None
    in_checkout = _paths.origin() == "checkout"
    command, advice = (PYTHON_FOR_PATH, PYTHON_ON_PATH) if in_checkout else (_paths.REINSTALL_COMMAND, PYTHON_REINSTALL)
    note = PYTHON_OUT_OF_RANGE.format(version=f"{major}.{minor}")
    return {"item": "python", "fix": command, "note": note + advice.format(command=command)}


def doctor_summary(executables, pins=(), data_missing=(), data_unreadable=(), problems=None):
    """Human verdict of the doctor: what works, what is missing and what is optional; `problems` replaces the note of
    an executable that is in PATH but does not work (see `readiness_probe`)."""
    problems = problems or {}
    pinned = _pinned_fixes(pins)
    ok = sorted(name for name, present in executables.items() if present)
    missing = [
        {
            "item": name,
            "fix": pinned.get(name) or REQUIRED_EXECUTABLES[name][0],
            "note": problems.get(name) or REQUIRED_EXECUTABLES[name][1],
        }
        for name in sorted(REQUIRED_EXECUTABLES)
        if not executables.get(name)
    ]
    missing += list(pins)
    # One `item` per line: a missing file and one that does not open have different fixes.
    rows = {
        "Missing": ("installation data", data_fix()),
        "No read permission": ("installation data (no permission)", DATA_PERMISSION_FIX),
    }
    for note in data_problem_notes(data_missing, data_unreadable):
        item, fix = rows[note.partition(":")[0]]
        missing.append({"item": item, "fix": fix, "note": note})
    optional = [
        {"item": name, "note": note} for name, note in sorted(OPTIONAL_EXECUTABLES.items()) if not executables.get(name)
    ]
    optional += [{"item": key, "note": note} for key, note in sorted(OPTIONAL_KEYS.items()) if not os.environ.get(key)]
    return {"ok": ok, "missing": missing, "optional": optional}


PLUGIN_PROBLEM_STATUSES = ("failed", "suspended", "invalid", "incompatible")


def doctor_plugin_problems(rows):
    """One line for the `summary` when some plugin did not load: whoever reads only
    the verdict sees the failure without opening `plugins[]`. `None` when everything is fine."""
    broken = [row for row in rows if row.get("status") in PLUGIN_PROBLEM_STATUSES]
    if not broken:
        return None
    names = ", ".join(f"{row['id']} ({row['status']})" for row in broken)
    label = "plugin with a problem" if len(broken) == 1 else "plugins with problems"
    return (
        f"{len(broken)} {label}: {names}. The reason for each one is in plugins[] of this doctor report. "
        "Fix the plugin folder (or reinstall the plugin) and enable it again with plugins --action enable."
    )


def doctor_contact_sheet(ffmpeg_present):
    """Whether the contact sheet can be numbered by ffmpeg (drawtext + TrueType font)."""
    from .media import drawtext_available, find_font

    status = {"drawtext": False, "font": None, "labels": False}
    optional = []
    if not ffmpeg_present:
        return {"status": status, "optional": optional}
    status["drawtext"] = drawtext_available()
    try:
        status["font"] = find_font()
    except ValueError as exc:
        optional.append({"item": "GB_FONT_FILE", "note": str(exc)})
    status["labels"] = bool(status["drawtext"] and status["font"])
    if not status["drawtext"]:
        optional.append(
            {
                "item": "drawtext",
                "note": (
                    "This FFmpeg does not have the drawtext filter (libfreetype), so the contact sheet has no number "
                    "or timecode in the cells; the Storyboard prints the list of frame times. "
                    "Install an FFmpeg with freetype (Homebrew: brew install ffmpeg-full, then put its bin folder "
                    "first on the PATH; "
                    "Windows: gyan.dev/BtbN build; Ubuntu: apt install ffmpeg)."
                ),
            }
        )
    elif not status["font"]:
        optional.append(
            {
                "item": "font",
                "note": (
                    "No TrueType font was found to label the contact sheet; install "
                    "DejaVu/Liberation/Arial or set GB_FONT_FILE."
                ),
            }
        )
    return {"status": status, "optional": optional}


def _local_playwright(root=None):
    """Playwright CLI installed in `.tools`, or None when there is none."""
    if root is not None:
        bin_dir = Path(root) / ".tools/node_modules/.bin"
    else:
        bin_dir = _paths.tools_dir().path / "node_modules/.bin"
    for name in ("playwright-cli.cmd", "playwright-cli"):
        # lenient: tool discovery: try the next candidate name
        if (bin_dir / name).is_file():
            return bin_dir / name
    return None


def playwright_in_use():
    """The Playwright CLI in use and where it came from: `(Path, source)`, or `(None, None)` without any.

    A single order, as for yt-dlp: the runtime (`gb_home`, `GB_RUNTIME_DIR`, `profile` or `checkout`), then the
    `PATH` (`path`). A shared part that `setup` did not finish does not count: its files can be half written. An
    explicit runtime folder has no such guarantee, and whatever is there is used (see `_paths.runtime_root`).
    """
    part = _paths.tools_dir()
    if part.source != "gb_home" or _paths.part_ready("tools", part.path.parent):
        local = _local_playwright()
        if local:
            return local, part.source
    found = _paths.which("playwright-cli")
    return (Path(found), "path") if found else (None, None)


def _doctor_executables(overrides, social):
    """Presence of each probed executable: pin, `PATH` or the runtime of the installation."""
    from getbrolls.config import TOOL_PATH_KEYS

    executables = {
        name: bool(overrides.get(TOOL_PATH_KEYS.get(name) or "") or _paths.which(name)) for name in PROBED_EXECUTABLES
    }
    executables["yt-dlp"] = social["installed"]
    executables["playwright-cli"] = playwright_in_use()[0] is not None
    return executables
