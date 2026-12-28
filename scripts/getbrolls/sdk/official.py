"""Official origin: the plugins of the package (`plugins/bridges/` and `plugins/getbrolls/`), trusted by the core pin.

An official plugin does not go through `enable`, writes nothing to `plugins.json` and does not read the state there:
the trust is the `folder_digest` of the folder in `official_pins.PINS`, a generated constant of the core. The folder
is checked as a whole (manifest through the official door, link, bytecode beyond what the installer compiles, VCS
folder, hash) and again right at the edge of the `exec`. The bridge is only loaded on demand, by `load`, when
`sdk.bridges.run_package` or `run_readback` asks for the environment; no command of this version calls these
functions, so the commands never load official code. The session's selection (`GB_PLUGINS`, profile) can turn it off.
"""

import logging

from .. import _paths, logs
from ..errors import DataRootError
from . import guard, loader
from .manifest import ManifestError, compatibility_problem, read_manifest
from .official_pins import PINS

_log = logs.get("sdk")

OFFICIAL_BROKEN = "The official bridge {ident} does not match the getbrolls pin ({why}) and does not run. {fix}"


def official_roots():
    """Official plugin folders: `plugins/bridges/` and `plugins/getbrolls/`, in the checkout or the wheel's `_data/`."""
    data = _paths.data_root()
    return tuple(data / folder for folder in loader.OFFICIAL_DIRS)


def official_folder(ident):
    """The folder of official plugin `ident`: in the first official folder that has it (the first, if none has)."""
    roots = official_roots()
    return next((root / ident for root in roots if _paths.strict_is_dir(root / ident)), roots[0] / ident)


def _content_why(folder):
    if loader.nested_vcs(folder) is not None:
        return "there is a version control folder inside it"
    problem = loader.content_problem(folder, loader.installer_bytecode(folder) or frozenset())
    if problem is not None:
        return "it has a link" if problem[0] == "link" else "it has bytecode that the installer does not generate"
    return None


def check_folder(ident, folder):
    """`(reason, manifest)`: why the official folder is not valid (reason `None` when it is valid) and the manifest."""
    if not _paths.strict_is_dir(folder):
        return "the folder is not in the package", None
    try:
        manifest = read_manifest(folder, official=True)
    except ManifestError:
        return "the manifest is not valid", None
    if manifest["id"] != ident or manifest["contributes"]["environments"] != [ident]:
        return "the manifest does not belong to this bridge", None
    why = _content_why(folder) or (None if loader.official_digest(folder) == PINS[ident] else "a file changed")
    return (why, None) if why else (None, manifest)


def _row(ident, selection):
    """`(row, folder, manifest or None)` of official plugin `ident`, without running code or reading `plugins.json`."""
    folder = None
    try:
        folder = official_folder(ident)
        why, manifest = check_folder(ident, folder)
    except DataRootError:
        why, manifest = "the package data is missing", None
    except (OSError, loader.DigestLimitError) as exc:
        why, manifest = f"could not read it: {type(exc).__name__}", None
    if manifest is None:
        reason = OFFICIAL_BROKEN.format(ident=ident, why=why, fix=_paths.data_repair_hint())
        row = {"id": ident, "folder": ident, "version": None, "status": "invalid", "reason": reason, "contributes": {}}
        return {**row, "official": True}, folder, None
    problem = compatibility_problem(manifest)
    if problem:
        status, reason = "incompatible", problem
    elif selection is not None and ident not in selection:
        status, reason = "disabled", loader.selection_reason()
    else:
        status, reason = "enabled", None
    row = {
        "id": ident,
        "folder": ident,
        "version": manifest["version"],
        "status": status,
        "reason": reason,
        "contributes": {k: v for k, v in manifest["contributes"].items() if v},
        "official": True,
    }
    return row, folder, manifest


def entries():
    """`(row, folder, manifest or None)` of each official plugin (`official_pins.PINS`), without running code."""
    selection = loader.env_selection()
    return [_row(ident, selection) for ident in sorted(PINS)]


def load(registry, ident):
    """Load the official bridge `ident` into `registry` and return its row; nothing runs if it is not `enabled`.

    The pin is checked again at the edge of the `exec` (TOCTOU), as `loader._pin_mismatch_reason` does with the
    third-party ones; official code that fails turns off only the bridge, never the process."""
    row, folder, _manifest = _row(ident, loader.env_selection())
    if row["status"] == "enabled" and folder is not None and registry.environment(ident) is None:

        def run():
            why, manifest = check_folder(ident, folder)
            if manifest is None:
                return why
            loader.register_plugin(folder, manifest, registry, official=True)
            return None

        outcome = guard.attempt(ident, run)
        if outcome.failure is not None:
            registry.remove_owner(ident)
            logs.event(_log, logging.WARNING, "plugin_failed", plugin=ident, error=outcome.failure.type_name)
            row = {**row, "status": "failed", "reason": outcome.failure.text or f"The bridge {ident} failed to load."}
        elif outcome.value is not None:
            row = {
                **row,
                "status": "invalid",
                "reason": OFFICIAL_BROKEN.format(ident=ident, why=outcome.value, fix=_paths.data_repair_hint()),
            }
        else:
            logs.event(_log, logging.INFO, "plugin_loaded", plugin=ident, version=row["version"], official=True)
    registry.plugins[ident] = row
    return row
