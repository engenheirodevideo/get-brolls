"""`plugins --action remove`: remove an installed plugin, in two steps.

Without `--yes` it only shows what goes: the folder in `plugins/<id>` and what
`plugins.json` keeps about the plugin (pin in `enabled`, last pin in `last_pins`,
origin in `sources`). With `--yes`, it deletes the folder and those three entries. There
is no `--expect`: removing does not approve any content. `plugin-data/<id>` (state and
cache of the plugin) stays, and the answer says where it is.

A folder that is a symbolic link (or a junction) loses only the link; the target is not
touched. A real folder is moved aside (`.removed-<epoch>-<uuid>`) before it is deleted,
so that `plugins/<id>` disappears at once; a leftover of these is deleted by the sweep of
install, never put back in place.
"""

import logging
import os

from .. import effects, labels, logs
from .._paths import strict_lexists
from ..rules import home_dir
from ..runtime import force_rmtree
from . import loader, registry_state
from .contracts import NAME_RE
from .files import is_link
from .staging import new_removed_staging_name

_log = logs.get("sdk")

REMOVE_NOTE = "Show this preview (what will be removed) to the person. If they agree, run it again with --yes."


def _refused(reason, exc, **fields):
    """Record the refusal (`plugin_remove_refused`, with `reason` and the error's `error_code`) and return `exc`."""
    return logs.refusal(_log, "plugin_remove_refused", exc, reason=reason, **fields)


def _plugin_row(plugin_id, folder):
    """`{id, folder, version, status}` of the installed folder (without running code), or `None` without a folder."""
    if not strict_lexists(folder):
        return None
    for row, entry_folder, _manifest in loader.entries():
        if entry_folder.name == plugin_id:
            return {key: row[key] for key in ("id", "folder", "version", "status")}
    return {"id": plugin_id, "folder": plugin_id, "version": None, "status": "invalid"}


def _unlink(folder):
    """Remove only the link `folder` (on Windows, a junction goes with `rmdir`)."""
    try:
        effects.unlink(folder)
    except (PermissionError, IsADirectoryError):
        effects.rmdir(folder)


def _delete_folder(folder):
    """Take `folder` out of `plugins/`; return the name of the `.removed-*` leftover that did not go, or `None`.

    Only the move aside can fail with `OSError` (then nothing changed); after it the folder is no
    longer in `plugins/<id>`, and what `force_rmtree` could not delete stays for the
    sweep of install."""
    if is_link(folder):
        _unlink(folder)
        return None
    retired = folder.with_name(new_removed_staging_name())
    effects.replace(folder, retired)
    force_rmtree(retired)  # never raises: what is left is reported below
    # lenient: report of what force_rmtree left behind (leftover)
    return retired.name if os.path.lexists(retired) else None


def remove(plugin_id, confirm):
    """Preview (without `confirm`) or removal of the plugin `plugin_id`: the folder and the state in `plugins.json`."""
    if not isinstance(plugin_id, str) or not NAME_RE.fullmatch(plugin_id):
        raise _refused("invalid_id", ValueError(f"The plugin id is not valid: {str(plugin_id)[:80]!r}."))
    state = loader.read_state()  # a corrupted plugins.json is refused before any change.
    folder = loader.plugins_root() / plugin_id
    plugin = _plugin_row(plugin_id, folder)
    in_state = {
        "enabled": plugin_id in state.get("enabled", {}),
        "last_pin": plugin_id in state.get("last_pins", {}),
        "source": state.get("sources", {}).get(plugin_id),
    }
    if plugin is None and not (in_state["enabled"] or in_state["last_pin"] or in_state["source"] is not None):
        raise _refused(
            "not_found",
            ValueError(f"Plugin {plugin_id} not found in {labels.shown(loader.plugins_root())} or in plugins.json."),
            plugin=plugin_id,
        )
    data_dir = home_dir() / "plugin-data" / plugin_id
    # lenient: report field: whether plugin-data is kept
    kept = {"plugin_data": labels.shown(data_dir) if os.path.lexists(data_dir) else None}
    if not confirm:
        logs.event(
            _log,
            logging.INFO,
            "plugin_remove_preview",
            plugin=plugin_id,
            status=plugin["status"] if plugin else None,
            enabled=in_state["enabled"],
            last_pin=in_state["last_pin"],
            has_source=in_state["source"] is not None,
        )
        return {"removed": False, "plugin": plugin, "state": in_state, "kept": kept, "note": REMOVE_NOTE}
    with effects.op("plugin.remove", plugin_id):
        leftover = _remove_confirmed(plugin_id, folder, plugin, state)
    logs.event(_log, logging.INFO, "plugin_removed", plugin=plugin_id)
    note = "Done."
    if leftover is not None:
        note = (
            f"Plugin removed: the folder is out of plugins/{plugin_id} and plugins.json keeps nothing more about it, "
            f"but {labels.shown(loader.plugins_root() / leftover)} could not be fully deleted and is still there. The "
            "next sweep of install deletes it, or delete it by hand."
        )
    return {
        "removed": True,
        "plugin": plugin,
        "state": in_state,
        "kept": kept,
        "leftover": leftover,
        "note": note,
    }


def _remove_confirmed(plugin_id, folder, plugin, state):
    """The confirmed removal, inside the `plugin.remove` line: the folder and the state in `plugins.json`."""
    leftover = None
    if plugin is not None:
        try:
            leftover = _delete_folder(folder)
        except OSError as exc:
            raise _refused(
                "io_error",
                ValueError(
                    f"Could not remove {labels.shown(folder)} ({type(exc).__name__}). The folder stays in place "
                    "and nothing was changed in plugins.json."
                ),
                plugin=plugin_id,
                error=type(exc).__name__,
            ) from exc
    for key in ("enabled", "last_pins", "sources"):
        state.get(key, {}).pop(plugin_id, None)
    loader.write_state(state)
    registry_state.forget()
    return leftover
