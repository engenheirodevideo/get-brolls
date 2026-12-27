"""`plugins --action remove`: tirar um plugin instalado, em dois passos.

Sem `--yes` só mostra o que sai: a pasta em `plugins/<id>` e o que o
`plugins.json` guarda do plugin (pin em `enabled`, último pin em `last_pins`,
origem em `sources`). Com `--yes`, apaga a pasta e essas três entradas. Não há
`--expect`: remover não aprova conteúdo nenhum. `plugin-data/<id>` (estado e
cache do plugin) fica, e a resposta diz onde está.

Uma pasta que é link simbólico (ou junction) perde só o link; o alvo não é
tocado. Uma pasta de verdade é trocada de lugar (`.removed-<epoch>-<uuid>`)
antes de ser apagada, para `plugins/<id>` sumir de uma vez; um resto desses é
apagado pela varredura do install, nunca devolvido ao lugar.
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
    """Registra a recusa (`plugin_remove_refused`, com `reason` e o `error_code` do erro) e devolve `exc`."""
    return logs.refusal(_log, "plugin_remove_refused", exc, reason=reason, **fields)


def _plugin_row(plugin_id, folder):
    """`{id, folder, version, status}` da pasta instalada (sem rodar código), ou `None` sem pasta."""
    if not strict_lexists(folder):
        return None
    for row, entry_folder, _manifest in loader.entries():
        if entry_folder.name == plugin_id:
            return {key: row[key] for key in ("id", "folder", "version", "status")}
    return {"id": plugin_id, "folder": plugin_id, "version": None, "status": "invalid"}


def _unlink(folder):
    """Tira só o link `folder` (no Windows, uma junction sai com `rmdir`)."""
    try:
        effects.unlink(folder)
    except (PermissionError, IsADirectoryError):
        effects.rmdir(folder)


def _delete_folder(folder):
    """Tira `folder` de `plugins/`; devolve o nome do resto `.removed-*` que não saiu, ou `None`.

    Só a troca de lugar pode falhar com `OSError` (aí nada mudou); depois dela a pasta já
    não está em `plugins/<id>`, e o que `force_rmtree` não conseguir apagar fica para a
    varredura do install."""
    if is_link(folder):
        _unlink(folder)
        return None
    retired = folder.with_name(new_removed_staging_name())
    effects.replace(folder, retired)
    force_rmtree(retired)  # nunca levanta: o que sobrar é relatado abaixo
    # lenient: report of what force_rmtree left behind (leftover)
    return retired.name if os.path.lexists(retired) else None


def remove(plugin_id, confirm):
    """Prévia (sem `confirm`) ou remoção do plugin `plugin_id`: pasta e estado em `plugins.json`."""
    if not isinstance(plugin_id, str) or not NAME_RE.fullmatch(plugin_id):
        raise _refused("invalid_id", ValueError(f"The plugin id is not valid: {str(plugin_id)[:80]!r}."))
    state = loader.read_state()  # plugins.json corrompido recusa antes de qualquer mutação.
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
    """A remoção confirmada, dentro da linha `plugin.remove`: a pasta e o estado em `plugins.json`."""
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
