"""Pastas de export numeradas: `exports/<exporter>/001/`, `002/`… e `LATEST`.

Cada `getbrolls export` grava uma pasta nova. O core nunca apaga, substitui nem mescla uma
pasta numerada: render, transcrição, Studio e edição à mão dentro dela são da pessoa.
A escrita acontece em `exports/<exporter>/.staging-<uuid8>/` (mesmo volume), com o
marcador do core como primeiro arquivo e o plano entregue ao exporter
(`getbrolls-plan.json`) logo depois; no fim, `os.rename` para o próximo número e
`LATEST` passa a apontar para ela. Falha no meio remove só o staging desta execução.
"""

import contextlib
import errno
import json
import os
import re
import stat
import time
import uuid
from pathlib import Path, PurePosixPath

from . import delivery_files, delivery_sweep, effects, export_place, versioning
from ._paths import strict_exists, strict_is_dir, strict_is_file, strict_lexists
from .sdk import loader, schemas

EXPORTS_DIR = "exports"
MARKER = ".getbrolls-export.json"
MARKER_ID = "getbrolls-export"
# O plano exato entregue ao exporter, gravado pelo core em toda pasta numerada.
PLAN_FILE = "getbrolls-plan.json"
LATEST = "LATEST"
STAGING_PREFIX = ".staging-"
NUMBER_RE = re.compile(r"[0-9]{3,}")
LATEST_TMP_RE = re.compile(r"LATEST\.tmp-[0-9a-f]{8}")
RESERVED_NAMES = (MARKER.casefold(), f"{MARKER}.tmp".casefold(), PLAN_FILE.casefold())
RENAME_ATTEMPTS = 5
# Pasta em uso (preview, antivírus, indexador): tenta o mesmo número de novo antes de desistir.
BUSY_ATTEMPTS = 3
BUSY_WAIT_S = 0.5
BUSY_MESSAGE = (
    "Could not rename the export folder: another program is using it. "
    "Close the preview or the antivirus that is using the folder, then run the export again."
)
MARKER_MAX_BYTES = 1024 * 1024
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def folder_name(number):
    """O número do export com 3 dígitos, com zero à esquerda (`1` -> `"001"`)."""
    return f"{number:03d}"


def exporter_root(project, exporter):
    """`<projeto>/exports/<exporter>`, sem criar; `exports/` e a pasta do exporter nunca são link nem arquivo."""
    base = Path(project).expanduser().resolve() / EXPORTS_DIR
    root = base / exporter
    for path, label in ((base, "exports/"), (root, f"exports/{exporter}/")):
        if loader._is_link(path):  # pylint: disable=protected-access  # cross: helper privado do sdk (fora do escopo)
            raise ValueError(
                f"{label} is a link: the export only writes to a real folder of the project. "
                "Replace the link with a folder and try again."
            )
        if strict_exists(path) and not strict_is_dir(path):
            raise ValueError(f"{label} is a file, not a folder. Rename this file and try again.")
    return root


def _latest_number(root):
    """Número em `LATEST` quando ele é um arquivo regular com um número; None no resto."""
    path = root / LATEST
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        text = path.read_text(encoding="utf-8").strip()
    # lenient: LATEST it cannot read gives no number; folder numbers still apply, never reused
    except (OSError, UnicodeDecodeError):
        return None
    return int(text) if NUMBER_RE.fullmatch(text) else None


def next_number(root):
    """Maior entre as pastas numeradas e o `LATEST` válido, mais um: nunca reaproveita um número."""
    numbers = [0]
    if strict_is_dir(root):
        numbers += [int(p.name) for p in root.iterdir() if NUMBER_RE.fullmatch(p.name)]
    latest = _latest_number(root)
    if latest is not None:
        numbers.append(latest)
    return max(numbers) + 1


def _read_marker(path):
    """Marcador do core como dict: arquivo regular pequeno, `"marker": "getbrolls-export"` e versão que o core lê."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MARKER_MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    # lenient: a staging marker it cannot read leaves the folder in place, with the no-marker warning
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("marker") != MARKER_ID:
        return None
    # Marcador de versão mais nova (ou com versão inválida): o core não o lê nem apaga o staging dele. O resto
    # do formato fica por conta de quem lê (marcadores feitos à mão ou incompletos seguem valendo como hoje);
    # o schema amarra o que o core grava.
    try:
        versioning.read_version(data, MARKER, schemas.version("export_marker"))
    except ValueError:
        return None
    return data


def latest_marker(root):
    """Marcador `complete` da pasta que `LATEST` aponta; None sem export anterior legível."""
    number = _latest_number(root)
    if number is None:
        return None
    marker = _read_marker(root / folder_name(number) / MARKER)
    return marker if marker and marker.get("state") == "complete" else None


def changed_sources(marker, sources, project, number=None):
    """Avisos de fonte que mudou desde o export que `LATEST` aponta; nunca bloqueia.

    `number` é o número planejado do export novo, citado no aviso quando vem.
    """
    if not marker:
        return []
    project = Path(project).expanduser().resolve()
    by_id = {row.get("media_id"): row for row in (marker.get("media") or {}).values() if isinstance(row, dict)}
    now = f"export {folder_name(number)}" if number is not None else "this export"
    warnings = []
    for media_id, source in sources.items():
        before = by_id.get(media_id)
        if before is None or source.get("method") == "plugin" or export_place.same_as_before(source, before):
            continue
        path = Path(source["path"])
        shown = path.relative_to(project).as_posix() if path.is_relative_to(project) else path.name
        warnings.append(f"{shown} changed after export {marker.get('number')}: {now} uses the current version")
    return warnings


def _remove_file(path, source):
    """Apaga um arquivo do staging; hardlink congelado (Windows) volta a ser somente-leitura na origem.

    O recongelamento roda mesmo quando o `unlink` falha de novo depois do degelo. Hardlink que o
    marcador não registrou (`source` None) nunca é degelado: o inode pode ser de um arquivo de fora
    do staging, e o erro deixa o staging marcado, com aviso, para apagar à mão.
    """
    try:
        # Hardlink congelado que o marcador registrou (Windows): o degelo abaixo apaga, não é erro.
        effects.unlink(path, fallback=(PermissionError,) if source is not None else ())
    except PermissionError:
        if source is None and path.lstat().st_nlink > 1:
            raise
        try:
            delivery_sweep.thaw_unlink(path)
        finally:
            if source is not None:
                delivery_files._freeze(source, "hardlink")  # pylint: disable=protected-access  # cross: idem


def remove_staging(staging, sources_by_rel=None):
    """Remove um staging do core sem nunca deixar um clipe ligado com escrita; nunca segue link.

    O marcador sai por último, logo antes da pasta: se algo falhar no meio, o que sobra
    continua marcado e o próximo export o varre.
    """
    staging = Path(staging)
    sources_by_rel = sources_by_rel or {}
    marker = staging / MARKER
    # Uma linha `fs.rmtree` para o staging inteiro: cada arquivo apagado conta no `count`.
    with effects.batch("fs.rmtree", staging):
        for current, dirs, files in os.walk(staging, topdown=False):
            folder = Path(current)
            for name in files:
                path = folder / name
                if path == marker:
                    continue
                _remove_file(path, sources_by_rel.get(path.relative_to(staging).as_posix()))
            for name in dirs:
                path = folder / name
                # lenient: a link inside our own staging is unlinked, never followed
                if path.is_symlink():
                    effects.unlink(path)
                else:
                    effects.rmdir(path)
        effects.unlink(marker, missing_ok=True)
        effects.rmdir(staging)


def _relative_path(base, relative):
    """`base/relative` para um relativo POSIX limpo (sem `..`, sem absoluto); None no resto."""
    if not isinstance(relative, str) or not relative.isprintable() or "\\" in relative:
        return None
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        return None
    return base.joinpath(*pure.parts)


def _same_file(a, b):
    try:
        first, second = a.lstat(), b.lstat()
    # lenient: an inode it cannot stat is not proven ours: the sweep never refreezes that file
    except OSError:
        return False
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def _recorded_sources(root, staging, marker):
    """`{destino: fonte absoluta}` dos hardlinks que o marcador do staging registrou.

    Só vale fonte dentro do projeto que ainda é o mesmo inode do arquivo no staging: um
    marcador editado à mão nunca faz a varredura congelar outro arquivo.
    """
    project = root.parent.parent
    found = {}
    media = marker.get("media")
    for dest, row in media.items() if isinstance(media, dict) else ():
        source = _relative_path(project, row.get("refreeze_source") if isinstance(row, dict) else None)
        placed = _relative_path(staging, dest)
        if source is not None and placed is not None and _same_file(source, placed):
            found[dest] = str(source)
    return found


def _reason(exc):
    """Motivo curto de um OSError, sem o caminho absoluto que `str(exc)` traz."""
    return exc.strerror or type(exc).__name__


def sweep_abandoned(root):
    """Remove `.staging-*` abandonado que tem o marcador do core e `LATEST.tmp-*` perdido; o resto fica, com aviso."""
    warnings = []
    # lenient: sweep of abandoned staging; best effort
    if not root.is_dir():
        return warnings
    for path in sorted(root.iterdir()):
        shown = f"{EXPORTS_DIR}/{root.name}/{path.name}"
        if LATEST_TMP_RE.fullmatch(path.name):
            try:
                # lenient: link test; strict_is_file on the same line raises inside the try
                if path.is_symlink() or strict_is_file(path):
                    effects.unlink(path)
            except OSError as exc:
                warnings.append(
                    f"{shown} was left over from an earlier export and could not be deleted ({_reason(exc)})"
                )
            continue
        if not path.name.startswith(STAGING_PREFIX):
            continue
        is_link = loader._is_link(path)  # pylint: disable=protected-access  # cross: helper privado do sdk
        # lenient: an entry it cannot stat gets the no-marker warning below and stays in place
        marker = None if is_link or not path.is_dir() else _read_marker(path / MARKER)
        if marker is None:
            warnings.append(
                f"{shown} does not have the getbrolls marker: it stayed where it is (delete it if it is yours)"
            )
            continue
        try:
            remove_staging(path, _recorded_sources(root, path, marker))
        except OSError as exc:
            warnings.append(
                f"{shown} is an abandoned getbrolls export, but it could not be deleted ({_reason(exc)}): "
                "it is still marked, delete it by hand when you can"
            )
    return warnings


def _write_new(path, data):
    """Cria o arquivo (nunca sobrescreve, nunca segue link, nunca cria pasta) e grava tudo até o disco."""
    with effects.op("fs.write", path):
        # Sem `O_NOFOLLOW` (Windows) o `O_EXCL` não barra um link pendente: o link é recusado
        # como um nome que já existe, em todo sistema, como o `O_EXCL` do POSIX já faz. Entre esta
        # conferência e a criação resta a janela que `open_regular` também aceita.
        if loader._is_link(Path(path)):  # pylint: disable=protected-access  # cross: helper privado do sdk
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY, 0o644)
        with effects.owned_stream(fd) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


def _utf8(text, where):
    """Bytes UTF-8 do texto; surrogate solto (transcrição quebrada) vira erro claro, nunca UnicodeEncodeError."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(
            f"{where} has a character that does not exist in UTF-8 (a lone surrogate). "
            "Fix the source of the text and try again."
        ) from None


def _inside(staging, relative):
    """Caminho dentro do staging; relativo POSIX sem `..` (o validador do SDK já confere o resto)."""
    pure = PurePosixPath(relative)
    # `isprintable()` recusa NUL, controle e surrogate solto (que o `os.open` não codifica).
    bad = pure.is_absolute() or ".." in pure.parts or "\\" in relative or not relative.isprintable()
    if bad or not pure.parts:
        raise ValueError(f"The export path is not valid: {relative!r}.")
    if len(pure.parts) == 1 and relative.casefold() in RESERVED_NAMES:
        raise ValueError(f"{relative!r} is a name reserved by getbrolls in the export folder. Use another name.")
    return staging.joinpath(*pure.parts)


def _marker_bytes(base, state, number, media):
    # A identidade do marcador vem depois da base: `marker_base` nunca a sobrescreve.
    body = {
        **base,
        "schema_version": schemas.version("export_marker"),
        "marker": MARKER_ID,
        "state": state,
        "number": folder_name(number),
        "media": media,
    }
    return _utf8(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "The export marker")


def _rewrite_marker(staging, base, state, number, media):
    """Troca o marcador de uma vez (temporário + `os.replace`); nunca recria o staging que sumiu."""
    tmp = staging / f"{MARKER}.tmp"
    _write_new(tmp, _marker_bytes(base, state, number, media))
    effects.replace(tmp, staging / MARKER)


def _refreeze_source(root, source):
    """Caminho da fonte relativo ao projeto, para a varredura recongelar um hardlink; None fora do projeto."""
    if source["method"] != "hardlink":
        return None
    path, project = Path(source["path"]), root.parent.parent
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else None


def _moved(wanted, number):
    """Aviso quando outra pasta ocupou o número planejado: o EXPORT.md cita o número antigo."""
    if number == wanted:
        return []
    old, new = folder_name(wanted), folder_name(number)
    return [
        (
            f"the folder {old} appeared during the export, so this one is in {new}; "
            f"in the commands of EXPORT.md, replace {old} with {new}"
        )
    ]


def _taken(target):
    return strict_lexists(target)


def _rename_free(staging, target):
    """True quando o staging virou `target`; False quando o número já está ocupado.

    Só colisão de verdade (`FileExistsError`, EEXIST, ENOTEMPTY ou o alvo agora existe)
    passa ao próximo número. Pasta em uso (`PermissionError`) tenta o mesmo número de
    novo e depois para com uma mensagem honesta; outro erro para com o motivo.
    """
    for _ in range(BUSY_ATTEMPTS):
        if _taken(target):
            return False
        try:
            # Número já tomado (outro export ao mesmo tempo): o seguinte é tentado, não é erro.
            effects.rename(staging, target, fallback=(FileExistsError, errno.EEXIST, errno.ENOTEMPTY))
        except OSError as exc:
            if isinstance(exc, FileExistsError) or exc.errno in (errno.EEXIST, errno.ENOTEMPTY) or _taken(target):
                return False
            if not isinstance(exc, PermissionError):
                raise ValueError(  # noqa: TRY004 - classifica o erro de I/O; a falha é ValueError (saída 1)
                    f"Could not rename the export folder ({_reason(exc)}). Run the export again."
                ) from None
            time.sleep(BUSY_WAIT_S)
        else:
            return True
    raise ValueError(BUSY_MESSAGE)


def _promote(root, staging, number, marker):
    """Renomeia o staging para o próximo número livre (até 5 tentativas); devolve (número, avisos)."""
    base, media = marker
    wanted = number
    for _ in range(RENAME_ATTEMPTS):
        _rewrite_marker(staging, base, "complete", number, media)
        if _rename_free(staging, root / folder_name(number)):
            return number, _moved(wanted, number)
        number += 1
    raise ValueError(
        f"Could not create the export folder: {RENAME_ATTEMPTS} numbers in a row were taken in the meantime. Try again."
    )


def _write_latest(root, number):
    """Aponta `LATEST` para o export novo; falha aqui é aviso (o export já está na pasta numerada)."""
    path = root / LATEST
    shown = f"{EXPORTS_DIR}/{root.name}/{LATEST}"
    # lenient: link test; the strict checks on the same line raise for a locked folder
    if path.is_symlink() or (strict_exists(path) and not strict_is_file(path)):
        return [f"{shown} is not a file: it was not changed"]
    tmp = root / f"{LATEST}.tmp-{uuid.uuid4().hex[:8]}"
    try:
        _write_new(tmp, (folder_name(number) + "\n").encode("utf-8"))
        effects.replace(tmp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            effects.unlink(tmp, missing_ok=True)
        warning = (
            f"could not update {shown} ({_reason(exc)}): the new export is {folder_name(number)}, "
            "and LATEST was not changed"
        )
        return [warning]
    return []


def _write_plain_files(staging, files):
    """Grava cada arquivo de texto do export dentro do staging, criando as subpastas que faltarem."""
    for relative, text in files.items():
        target = _inside(staging, relative)
        data = _utf8(text, f"The text of {relative}")
        effects.mkdir(target.parent, parents=True, exist_ok=True)
        _write_new(target, data)


def _place_media(spec, placements, sources_by_rel):
    """Põe cada mídia do plano no staging (hardlink/clone/cópia), registrando o marcador antes de ligar."""
    media, placed, copied = {}, [], 0
    for media_id, dest, source in placements:
        target = _inside(spec["staging"], dest)
        refreeze = _refreeze_source(spec["root"], source)
        if source["method"] == "hardlink":
            sources_by_rel[dest] = source["path"]
            # Registrado antes de ligar: a varredura acha a fonte mesmo se este processo morrer.
            media[dest] = {"media_id": media_id, "refreeze_source": refreeze}
            _rewrite_marker(spec["staging"], spec["marker_base"], "staging", spec["number"], media)
        method, size = spec["place"](source, target)
        copied += size
        media[dest] = {
            "media_id": media_id, "method": method, "source_ino": source["st_ino"],
            "source_mtime_ns": source.get("st_mtime_ns"), "source_size": source["st_size"],
            "refreeze_source": refreeze,
        }  # fmt: skip
        placed.append({"media_id": media_id, "dest": dest, "method": method})
    return media, placed, copied


def write_export(root, number, content, marker_base, place):
    """Grava um export novo e devolve `{"number", "media", "copied_bytes", "warnings", "latest"}`.

    `latest` diz se `LATEST` passou a apontar para ele (falha ali é só aviso).

    `content` = `{"files": {relpath: texto}, "plan": texto | None, "placements": [(media_id, dest, fonte)]}`;
    `plan` vira `getbrolls-plan.json`, logo depois do marcador;
    `place(fonte, destino_absoluto) -> (método, bytes copiados)` põe cada mídia.
    """
    warnings = sweep_abandoned(root)
    effects.mkdir(root, parents=True, exist_ok=True)
    staging = root / f"{STAGING_PREFIX}{uuid.uuid4().hex[:8]}"
    effects.mkdir(staging)
    sources_by_rel = {}
    try:
        _write_new(staging / MARKER, _marker_bytes(marker_base, "staging", number, {}))
        if content.get("plan") is not None:
            _write_new(staging / PLAN_FILE, _utf8(content["plan"], "The export plan"))
        _write_plain_files(staging, content["files"])
        spec = {"root": root, "staging": staging, "marker_base": marker_base, "number": number, "place": place}
        media, placed, copied = _place_media(spec, content["placements"], sources_by_rel)
        number, moved = _promote(root, staging, number, (marker_base, media))
    finally:
        # lenient: finally: removal of our own staging; must not mask the export error
        if staging.exists():
            # Se nem isso der, o staging fica com o marcador e o próximo export real o varre.
            with contextlib.suppress(OSError):
                remove_staging(staging, sources_by_rel)
    latest = _write_latest(root, number)
    warnings += moved + latest
    return {
        "number": folder_name(number), "media": placed, "copied_bytes": copied, "warnings": warnings,
        "latest": not latest,
    }  # fmt: skip
