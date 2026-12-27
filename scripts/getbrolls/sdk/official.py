"""Origem oficial: os plugins do pacote (`plugins/bridges/` e `plugins/getbrolls/`), confiados pelo pin do core.

Um plugin oficial não passa por `enable`, não grava nada no `plugins.json` e não lê o estado de lá: a
confiança é o `folder_digest` da pasta em `official_pins.PINS`, uma constante gerada do core. A pasta é
conferida inteira (manifesto pela porta oficial, link, bytecode além do que o instalador compila, pasta de
VCS, hash) e de novo na borda do `exec`. A ponte só é carregada sob demanda, por `load`, quando
`sdk.bridges.run_package` ou `run_readback` pede o ambiente; nenhum comando desta versão chama essas
funções, então os comandos nunca carregam código oficial. A seleção da sessão (`GB_PLUGINS`, perfil) pode
desligá-la.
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
    """Onde moram os plugins oficiais: `plugins/bridges/` e `plugins/getbrolls/` do checkout ou do `_data/` do wheel."""
    data = _paths.data_root()
    return tuple(data / folder for folder in loader.OFFICIAL_DIRS)


def official_folder(ident):
    """A pasta do plugin oficial `ident`: na primeira pasta oficial que o tem (na primeira, se nenhuma tem)."""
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
    """`(motivo, manifesto)`: por que a pasta oficial não vale (motivo `None` quando vale) e o manifesto."""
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
    """`(linha, pasta, manifesto ou None)` do plugin oficial `ident`, sem rodar código nem ler o `plugins.json`."""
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
    """`(linha, pasta, manifesto ou None)` de cada plugin oficial (`official_pins.PINS`), sem rodar código."""
    selection = loader.env_selection()
    return [_row(ident, selection) for ident in sorted(PINS)]


def load(registry, ident):
    """Carrega a ponte oficial `ident` em `registry` e devolve a linha dela; nada roda se ela não está `enabled`.

    O pin é conferido de novo na borda do `exec` (TOCTOU), como `loader._pin_mismatch_reason` faz com os
    de terceiros; código oficial que falha desliga só a ponte, nunca o processo."""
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
