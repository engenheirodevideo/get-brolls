"""Rodar um exportador de plugin e conferir o que ele devolveu.

O exportador é uma função pura: recebe cópias do plano e das opções e devolve texto
(`files`) e pedidos de mídia (`media`). Nada aqui escreve em disco nem resolve id de
mídia — isso é do comando que exporta. O que sai daqui só tem tipos do core.
"""

import json
import logging
import re
from pathlib import Path
from typing import NamedTuple

from .. import __version__, _paths, logs
from . import guard
from .contracts import CORE, NAME_RE, ExportResult, MediaRequest
from .files import bad_file_name, walk_leaves

_log = logs.get("sdk")

FILE_EXTENSIONS = (".html", ".json", ".css", ".js", ".md", ".txt", ".csv")
PATH_MAX_CHARS = 240
PATH_MAX_SEGMENTS = 6
FILES_MAX = 200
FILE_MAX_BYTES = 2 * 1024 * 1024
TOTAL_MAX_BYTES = 8 * 1024 * 1024
MEDIA_MAX = 500
MEDIA_ID_MAX_CHARS = 200
NOTES_MAX = 50
ASSETS_DIR = "assets"

# Plano de exemplo que `sdk.testing.check_exporter` entrega ao exportador: cenas de
# vários layouts, mídia de clipe, A-ROLL e componente, legenda e camadas, válido pelo
# `schemas/export_plan.schema.json`. É o mesmo arquivo que a doc mostra a quem escreve plugin.


def sample_plan_path() -> Path:
    """Onde mora o plano de exemplo dentro dos dados do pacote."""
    return _paths.data_path("examples", "plans", "reels.plan.json")


def sample_plan():
    """Cópia nova do plano de exemplo, com a versão instalada em `getbrolls_version`."""
    path = sample_plan_path()  # sem os dados, `DataRootError` sobe como está
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        root = _paths.data_root()
        shown = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        raise ValueError(f"Could not read the sample plan {shown} of getbrolls. {_paths.data_repair_hint()}") from None
    return {**plan, "getbrolls_version": __version__}


class ValidatedExport(NamedTuple):
    """Resultado do exportador já conferido, só com tipos do core."""

    files: dict[str, str]
    media: tuple[tuple[str, str], ...]  # (media_id, dest)
    notes: tuple[str, ...]


class ExportValidationError(ValueError):
    """O `ExportResult` quebra uma regra; o texto é do core e diz qual."""


def _shown(text):
    return repr(guard.plain_line(text, limit=120))


def _check_path(path, where):
    """Caminho POSIX relativo, curto, com cada pedaço sendo um nome de arquivo simples."""
    if type(path) is not str or not path:
        raise ExportValidationError(f"{where}: the path must be non-empty text.")
    if len(path) > PATH_MAX_CHARS:
        raise ExportValidationError(f"{where}: the path has more than {PATH_MAX_CHARS} characters.")
    if "\\" in path or path.startswith("/"):
        raise ExportValidationError(f"{where}: {_shown(path)} must be relative, with / as the separator.")
    segments = path.split("/")
    if len(segments) > PATH_MAX_SEGMENTS:
        raise ExportValidationError(f"{where}: {_shown(path)} has more than {PATH_MAX_SEGMENTS} levels.")
    if any(bad_file_name(segment) for segment in segments):
        raise ExportValidationError(
            f"{where}: {_shown(path)} has a name that is not valid; each part uses letters, numbers, '.', '_' or '-', "
            "not starting with '.', without '..', not ending in '.' and not a name reserved by Windows."
        )
    return segments


def _check_text(text, where):
    if "\x00" in text:
        raise ExportValidationError(f"{where}: the text has the NUL character.")
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise ExportValidationError(f"{where}: the text is not valid UTF-8.") from None


def _snapshot(value, copy):
    """Cópia rasa (`dict(...)`/`list(...)`) antes de conferir: o que for conferido é o
    que segue adiante, mesmo que o plugin ainda mexa no objeto dele."""
    try:
        return copy(value)
    except (RuntimeError, TypeError):
        raise ExportValidationError("the result changed while it was being checked; return finished values.") from None


def _check_files(files):
    if type(files) is not dict:
        raise ExportValidationError("files must be a dict of path to text.")
    files = _snapshot(files, dict)
    if len(files) > FILES_MAX:
        raise ExportValidationError(f"files has more than {FILES_MAX} files.")
    total = 0
    checked = {}
    for path, text in files.items():
        segments = _check_path(path, "files")
        if segments[0].casefold() == ASSETS_DIR:
            raise ExportValidationError(f"files: {_shown(path)} is in assets/, which is reserved for the media.")
        suffix = Path(segments[-1]).suffix
        if suffix not in FILE_EXTENSIONS:
            raise ExportValidationError(
                f"files: {_shown(path)} has an extension that is not one of {', '.join(FILE_EXTENSIONS)} "
                "(in lowercase)."
            )
        if type(text) is not str:
            raise ExportValidationError(f"files: the content of {_shown(path)} must be text.")
        size = _check_text(text, f"files: {_shown(path)}")
        if size > FILE_MAX_BYTES:
            raise ExportValidationError(
                f"files: {_shown(path)} is over the limit of {FILE_MAX_BYTES // (1024 * 1024)} MB."
            )
        total += size
        if total > TOTAL_MAX_BYTES:
            raise ExportValidationError(f"files is over the limit of {TOTAL_MAX_BYTES // (1024 * 1024)} MB in total.")
        checked[path] = text
    return checked


def _check_media(media):
    if type(media) is not list:
        raise ExportValidationError("media must be a list of MediaRequest.")
    media = _snapshot(media, list)
    if len(media) > MEDIA_MAX:
        raise ExportValidationError(f"media has more than {MEDIA_MAX} requests.")
    checked = []
    for request in media:
        if type(request) is not MediaRequest:
            raise ExportValidationError("media: each item must be MediaRequest(media_id, dest).")
        media_id, dest = request.media_id, request.dest
        if type(media_id) is not str or not media_id or len(media_id) > MEDIA_ID_MAX_CHARS:
            raise ExportValidationError(f"media: media_id must be text of 1 to {MEDIA_ID_MAX_CHARS} characters.")
        _check_text(media_id, "media: media_id")
        segments = _check_path(dest, "media")
        if segments[0] != ASSETS_DIR or len(segments) < 2:  # noqa: PLR2004 - "assets/<arquivo>" no mínimo
            raise ExportValidationError(f"media: {_shown(dest)} must be inside assets/.")
        checked.append((media_id, dest))
    return tuple(checked)


def _check_notes(notes, owner):
    if type(notes) is not list:
        raise ExportValidationError("notes must be a list of text.")
    notes = _snapshot(notes, list)
    if len(notes) > NOTES_MAX:
        raise ExportValidationError(f"notes has more than {NOTES_MAX} items.")
    if any(type(note) is not str for note in notes):
        raise ExportValidationError("notes: each item must be text.")
    return tuple(guard.sanitize_text(owner, note) for note in notes)


def _check_collisions(paths):
    """Sem dois caminhos iguais ignorando caixa, e nenhum arquivo servindo de pasta
    para outro (`a.html` e `a.html/b.css`) — em `files`, em `media` e entre os dois."""
    folded = {}
    for path in paths:
        key = path.casefold()
        if key in folded:
            raise ExportValidationError(
                f"{_shown(path)} and {_shown(folded[key])} are the same path on a disk that ignores case."
            )
        folded[key] = path
    for path in paths:
        parts = path.casefold().split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            if parent in folded:
                raise ExportValidationError(
                    f"{_shown(folded[parent])} is a file and also the folder of {_shown(path)}."
                )


def validate_export_result(result, owner=CORE):
    """`ValidatedExport` com só tipos do core, ou `ExportValidationError` com a regra quebrada.

    Tipos exatos (`type(...) is`), cada atributo lido uma vez: conferir nunca roda
    código do plugin. O conteúdo dos arquivos não é saneado — escapar o texto do
    plano no formato de saída é trabalho do exportador."""
    if type(result) is not ExportResult:
        raise ExportValidationError("the exporter must return ExportResult(files, media, notes).")
    files, media, notes = result.files, result.media, result.notes
    checked_files = _check_files(files)
    checked_media = _check_media(media)
    checked_notes = _check_notes(notes, owner)
    _check_collisions([*checked_files, *(dest for _, dest in checked_media)])
    return ValidatedExport(checked_files, checked_media, checked_notes)


NOTE_LABEL = "Note from the plugin"


def note_line(owner, text):
    """Uma nota do exportador pronta para mostrar: uma linha, sem marcação ativa
    (link, imagem e ênfase saem escapados) e com o prefixo que diz de qual plugin veio.
    `ValidatedExport.notes` já vem numa linha, mas com a marcação como o plugin escreveu."""
    from ..delivery_render import inert

    clean = guard.sanitize_text(owner, str(text))
    return f"{NOTE_LABEL} {owner}: {inert(clean, plugin=owner)}"


def _json_copy(value, what):
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        raise ValueError(f"{what} of the export is not valid JSON.") from None


def _unavailable(registry, name):
    """Mensagem de exportador que não pode rodar agora: inexistente, ou de um plugin
    instalado que não está carregado (com a dica certa, inclusive fora de GB_PLUGINS)."""
    from . import loader

    row = next(
        (row for row in registry.plugins.values() if name in (row.get("contributes") or {}).get("exporters", [])),
        None,
    ) or loader.declared_by(name, "exporters")
    if row is None:
        return f"Exporter {name} does not exist. Run plugins --action list to see the installed plugins."
    hint = loader.status_hint(row, "Run plugins --action list / doctor.")
    return f"Exporter {name} belongs to the plugin {row['id']}, {loader.status_phrase(row)}. {hint}"


def run_exporter(registry, name, plan, options):
    """Roda o exportador `name` sobre cópias de `plan`/`options` e devolve o resultado conferido.

    Qualquer falha — exceção do plugin (inclusive `SystemExit`) ou resultado fora das
    regras — vira `ValueError` com `Plugin <id>: …`: o texto exato de um `PluginError`,
    só o tipo de qualquer outra exceção."""
    if type(name) is not str or not NAME_RE.fullmatch(name):
        raise ValueError("The exporter name is not valid; use 2–32 characters a-z, 0-9 and _.")
    spec = registry.exporter(name)
    owner = registry.owner("exporter", name)
    if spec is None or owner is None:
        raise ValueError(_unavailable(registry, name))
    if owner != CORE and (registry.plugins.get(owner) or {}).get("status") != "enabled":
        raise ValueError(_unavailable(registry, name))
    plan_copy = _json_copy(plan, "The plan")
    options_copy = _json_copy(options, "The options object")
    result = guard.isolated(
        owner,
        spec.export,
        plan_copy,
        options_copy,
        log_fields={"exporter": name},
        on_failure=lambda failure: ValueError(
            guard.prefixed(owner, failure.text)
            if failure.text
            else f"Plugin {owner}: the exporter {name} failed ({failure.type_name})."
        ),
    )
    try:
        validated = validate_export_result(result, owner)
    except ExportValidationError as exc:
        logs.event(_log, logging.WARNING, "plugin_export_refused", plugin=owner, exporter=name)
        raise ValueError(
            f"Plugin {owner}: the exporter {name} returned a result that breaks the rules: {exc}"
        ) from None
    logs.event(
        _log,
        logging.INFO,
        "plugin_export",
        plugin=owner,
        exporter=name,
        files=len(validated.files),
        media=len(validated.media),
    )
    return validated


# Marcas de caminho local: pasta pessoal de macOS/Linux, pastas temporárias, letra de
# unidade do Windows e variáveis que viram a pasta pessoal.
_LOCAL_PATH_RE = re.compile(
    r"(?<![\w.~-])/(?:Users|home|root|private|var/folders|tmp)/"
    r"|(?<![A-Za-z])[A-Za-z]:[\\/]"
    r"|\$HOME\b|%USERPROFILE%"
    r"|(?<![\w.])~[\\/]"
)

# Separador de pasta em qualquer sistema: a pasta pessoal casa escrita com `/` ou com `\`.
_SEPARATORS = re.compile(r"[\\/]")


def find_local_paths(value, where="$"):
    """Onde, dentro de `value` (dict/list/texto, como um plano ou os `files` de um
    export), aparece algo com cara de caminho local absoluto. Devolve a lista de
    posições (`$.files['index.html']`); vazia quando não há nenhum. Export é para
    compartilhar: caminho local vaza nome de usuário e pastas."""
    home_re = None
    try:
        home = str(Path.home()).rstrip("/\\")
    except RuntimeError:
        home = ""
    if len(home) > 1:
        # A pasta pessoal inteira, sem caixa: mesma regra de `_path_re` em export.py (não casa dentro
        # de um nome maior, como `/root` em "rootless"; o ponto final de uma frase logo depois ainda
        # casa). `/` e `\` valem igual: no Windows a pasta vem com `\` e o texto costuma ter `/`.
        body = r"[\\/]".join(re.escape(part) for part in _SEPARATORS.split(home))
        home_re = re.compile(r"(?<![\w~-])" + body + r"(?![\w-]|\.\w)", re.IGNORECASE)
    found = [
        position
        for position, item in walk_leaves(value, where)
        if type(item) is str and (_LOCAL_PATH_RE.search(item) or (home_re and home_re.search(item)))
    ]
    return sorted(found)
