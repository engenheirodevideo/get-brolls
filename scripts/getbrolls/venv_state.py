"""State of the `.venv` and of the yt-dlp in use: the probes of each part of the runtime, the health of the venv and
the rule that `doctor` and `setup --check` use to accept that yt-dlp or not. It only reads; `bootstrap` builds."""

import logging
import os
import time
from pathlib import Path

from . import _paths, bootstrap_steps, logs, venv_check
from .bootstrap_messages import (
    _VENV_PINS,
    HEALTH_LABEL,
    STEP_TIMEOUT_S,
    VENV_BROKEN,
    VENV_EXPECTED,
    VENV_PIN_BROKEN,
)
from .bootstrap_steps import StepResult, _install_env, _is_link, _refused
from .errors import UsageError
from .social import LAYOUTS

_log = logs.get("bootstrap")


def _venv_ytdlp(folder: Path) -> Path | None:
    # lenient: tool discovery in the runtime: not found sends the user to setup
    return next((folder / relative for relative in LAYOUTS if (folder / relative).is_file()), None)


def _tools_cli(folder: Path) -> Path | None:
    """The Playwright CLI that `npm ci` leaves in `node_modules/.bin` (the `.cmd` on Windows)."""
    names = ("playwright-cli.cmd", "playwright-cli") if os.name == "nt" else ("playwright-cli",)
    bin_dir = folder / "node_modules" / ".bin"
    # lenient: tool discovery in the runtime: not found sends the user to setup
    return next((bin_dir / name for name in names if (bin_dir / name).is_file()), None)


# File that proves that the part works: the executable that the rest of getbrolls uses.
_PROBES = {"venv": _venv_ytdlp, "tools": _tools_cli}


def venv_health(folder: Path) -> StepResult:
    """Run `<venv python> -I -c "import yt_dlp"` (short timeout, no shell, no secrets).

    `-I` isolates the interpreter: neither `PYTHONPATH`, nor the user's site, nor the current
    folder decides the import. A Python that is missing or does not run (broken link, "bad
    interpreter") exits with a code other than 0, like an import that fails.
    """
    python = _paths.venv_python(folder)
    started = time.monotonic()
    result = bootstrap_steps.run_step(
        [str(python), "-I", "-c", "import yt_dlp"],
        # lenient: working folder of the health probe only: None runs it from the current folder
        cwd=folder if folder.is_dir() else None,
        env=_install_env(),
        timeout=STEP_TIMEOUT_S["health"],
        label=HEALTH_LABEL,
    )
    logs.event(
        _log,
        logging.DEBUG,
        "setup_health",
        status="ok" if result.returncode == 0 else "error",
        exit=result.returncode,
        ms=round((time.monotonic() - started) * 1000),
    )
    return result


def ytdlp_problem(source: str | None, executable: str | None) -> str | None:
    """Why the yt-dlp in use is not accepted, or `None`: the rule of `doctor` and `setup --check`.

    From the venv (`source == "venv"`): its Python has to import yt_dlp. From PATH: it is accepted,
    except when the managed venv was left half built (a marker without `ready`), which PATH
    does not replace.
    """
    fix = _paths.cli_prefix_text() + " setup"
    if source == "venv" and executable:
        folder = Path(executable).parent.parent  # bin/yt-dlp → .venv
        healthy = venv_health(folder).returncode == 0
        root = folder.parent
        marker = _paths.read_marker("venv", root)
        if marker is not None and not _paths.marker_supported(marker):
            return _paths.newer_marker_message("venv", root)
        if healthy and (marker is None or _paths.part_ready("venv", root)):
            return None
        if healthy:  # managed venv that `setup` rebuilds: half built or without its base Python
            status = marker.get("status") if marker else None
            return VENV_EXPECTED.format(status=status, fix=fix) if status != "ready" else VENV_BROKEN.format(fix=fix)
        return VENV_PIN_BROKEN if os.environ.get("GB_VENV_PATH") else VENV_BROKEN.format(fix=fix)
    if source == "path" and not _pinned_key():
        root = _paths.runtime_target("venv").path.parent
        marker = _paths.read_marker("venv", root)
        # The marker of a newer version is not a half-built venv of this one: the yt-dlp from PATH is accepted.
        if marker is not None and _paths.marker_supported(marker) and not _paths.part_ready("venv", root):
            return VENV_EXPECTED.format(status=marker.get("status"), fix=fix)
    return None


def _part_state(part: str, root: Path) -> str:
    """`ready` | `owned` (our marker, any other state) | `foreign_ok` | `foreign_broken` | `absent`.

    The `.venv` is only `ready` if, besides the files, its Python imports yt_dlp.
    """
    folder = root / _paths.RUNTIME_PARTS[part]
    probe = _PROBES[part]
    marker = _paths.read_marker(part, root)
    if marker is not None and not _paths.marker_supported(marker):
        # Marker of a newer version: it does not belong to this one, neither to adopt nor to build on top of.
        raise _refused("runtime_conflict", UsageError(_paths.newer_marker_message(part, root)))
    if marker is not None:
        intact = _paths.part_ready(part, root) and not _is_link(folder) and probe(folder) is not None
        if not intact:
            return "owned"
        if part == "venv":
            if venv_health(folder).returncode:
                return "owned"
            # Under the lock, setup restores the pins that doctor marked as divergent.
            if venv_check.venv_report(folder)["status"] == "stale":
                return "owned"
        return "ready"
    # lenient: part absent: nothing to remove, and installing it there raises on a locked folder
    if not os.path.lexists(folder):
        return "absent"
    return "foreign_ok" if probe(folder) is not None else "foreign_broken"


def _pinned_key() -> str | None:
    return next((key for key in _VENV_PINS if os.environ.get(key)), None)
