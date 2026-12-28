"""Snapshot of the installation for `doctor` (version, data, CLI, runtime and `.env`)."""

import os
import platform
from collections.abc import Mapping

from . import _paths
from .errors import DataRootError, UsageError

_ENV_CHECKOUT_NOTE = (
    "This .env is in the installation folder and applies only to it. Prefer $GB_HOME/.env "
    "(default ~/.getbrolls/.env), which applies to any installation."
)


def old_env_names(environ: Mapping[str, str] | None = None) -> list[str]:
    """The `GETBROLLS_X` variables in the environment that are the old name of a `GB_X`: they have no effect.

    Only those with a `GB_X` in the core; `GETBROLLS_CACHE_DIR` (from 2.5) still works and is not listed."""
    from . import config  # late import: config imports the runtime, which is not needed here

    known = config.KEYS | config.PROCESS_ONLY_KEYS
    prefix = "GETBROLLS_"
    environ = os.environ if environ is None else environ
    return sorted(
        name
        for name in environ
        if name.startswith(prefix) and name != "GETBROLLS_CACHE_DIR" and "GB_" + name[len(prefix) :] in known
    )


def build_info() -> dict:
    """Version, Python and origin of this installation."""
    from . import __version__  # late import: avoids a cycle with the package

    inst = _paths.install()
    return {
        "version": __version__,
        "python": platform.python_version(),
        "origin": inst.origin,
        "package_dir": str(inst.package_dir),
        "data_root": str(inst.data_root) if inst.data_root is not None else None,
    }


def env_report(env_flag: str | None) -> dict:
    """Which `.env` is in effect (and what was searched); a usage error becomes `{"error"}`, never raises."""
    try:
        choice = _paths.env_file(env_flag)
    except UsageError as exc:
        return {"error": str(exc)}
    return {
        "path": str(choice.path) if choice.path is not None else None,
        "source": choice.source,
        "ignored": [str(path) for path in choice.ignored],
        "searched": [str(path) for path in choice.searched],
        "note": _ENV_CHECKOUT_NOTE if choice.source == "checkout" else None,
    }


def install_report(env_flag: str | None = None) -> dict:
    """Snapshot of the installation for `doctor`; never raises."""
    try:
        missing, unreadable = _paths.data_inventory()
    except DataRootError:
        missing, unreadable = list(_paths.REQUIRED_DATA), []
    return {
        **build_info(),
        "data_missing": missing,
        "data_unreadable": unreadable,
        "cli": {"argv": _paths.cli_argv(), "command": _paths.cli_command()},
        "runtime": _paths.runtime_info(),
        "env_file": env_report(env_flag),
        "gb_home": str(_paths.gb_home()),
    }
