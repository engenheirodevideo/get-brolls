"""Component routes: where each thing that the script names lives.

`[SFX: whoosh]` looks for `whoosh.*` in the project's `assets/sfx/`, then, when
`project.json` has a registered client, in `<client folder>/assets/sfx/`, and
finally in `~/.getbrolls/assets/sfx/`. A-ROLL is only from the project. A client in `project.json`
that is not registered gives the `CLIENT_UNREGISTERED` warning and is skipped; a client's
component folder that is a link is skipped too. Only the top level of the folder, no recursion, only regular files
(a symlink to a file works if it does not leave the folder). The ambiguity decision comes from the
listing of the folder (and not from the file system), so it gives the same result on
Linux, macOS and Windows. The personal library does not transfer a license: each file
carries its own, in `<name>.licenca.json`.
"""

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import versioning, vocab
from ._paths import strict_is_dir, strict_is_file
from .roteiro import fold
from .rules import home_dir

LICENSE_SUFFIX = ".licenca.json"
LICENSE_FIELDS = ("origem", "licenca", "credito")
# The `.licenca.json` is the person's own file, outside `schemas/`: version 1 is read (optional field).
LICENSE_SUPPORTED = 1
# Old spelling, in English: refused, and the message gives the key in Portuguese (no alias).
_ENGLISH_KEYS = {"source": "origem", "license_name": "licenca", "attribution": "credito"}
_NAME = re.compile(r"^[\w][\w \-]{0,79}$")
VIDEO = vocab.VIDEO_EXTENSIONS
AUDIO = vocab.AUDIO_EXTENSIONS
IMAGE = vocab.IMAGE_EXTENSIONS


@dataclass(frozen=True)
class AssetKind:
    """Component type: the folder where it lives, the accepted extensions and the license/personal rules."""

    name: str
    folder: str
    extensions: tuple[str, ...]
    licensed: bool
    personal: bool


ASSET_KINDS = {
    "aroll": AssetKind("aroll", "aroll", VIDEO, licensed=False, personal=False),
    "marca": AssetKind("marca", "assets/marca", (*IMAGE, *VIDEO[:2]), licensed=True, personal=True),
    "lettering": AssetKind("lettering", "assets/lettering", (".json", ".html"), licensed=False, personal=True),
    "sfx": AssetKind("sfx", "assets/sfx", AUDIO, licensed=True, personal=True),
    "musica": AssetKind("musica", "assets/musica", AUDIO, licensed=True, personal=True),
    "imagem": AssetKind("imagem", "assets/imagem", IMAGE, licensed=True, personal=True),
    "composicao": AssetKind("composicao", "assets/composicao", (".html", ".json"), licensed=False, personal=True),
}

# Old folders of the project's `assets/`, which the code does not read.
OLD_PROJECT_FOLDERS = {"composicao": "assets/composicoes"}


def _kind(kind):
    if kind not in ASSET_KINDS:
        raise ValueError(f'Unknown component type "{kind}"; use one of: {", ".join(ASSET_KINDS)}.')
    return ASSET_KINDS[kind]


def valid_name(name):
    """Usable component name: letters, numbers, space, - or _; never a path."""
    if not isinstance(name, str):
        return False
    name = unicodedata.normalize("NFC", name).strip()
    return ".." not in name and _NAME.match(name) is not None


_WARNED_CLIENTS = set()


def reset_client_warnings():
    """Forget which unregistered clients were already warned about in this process."""
    _WARNED_CLIENTS.clear()


def project_client(project):
    """`(slug, registered folder)` of the client in `project.json`; `(None, None)` without a usable client.

    A client outside the registry (or with a broken folder) becomes the `CLIENT_UNREGISTERED` warning,
    once per process and client, and the project goes on without it.
    """
    from . import clients, labels, layout, runtime  # local: clients imports ledger and runtime

    doc = layout.info(project).doc
    slug = doc.get("client") if doc else None
    if not slug:
        return None, None
    try:
        root = clients.client_root(slug)
        if root is not None:
            clients.load_client(slug)
    except ValueError as exc:
        root, problem = None, str(exc)
    else:
        problem = f'The client "{slug}" in project.json is not registered.'
    if root is None:
        if slug not in _WARNED_CLIENTS:
            _WARNED_CLIENTS.add(slug)
            runtime.record_warning(
                "CLIENT_UNREGISTERED",
                labels.text(
                    f"{problem} The client's components were ignored (client --action add registers the client)."
                ),
            )
        return slug, None
    clients.warn_old_shape(slug, root)
    return slug, root


def _client_folder(project, spec):
    """`<client folder>/assets/<type>/` of the project's client (see `client_components`)."""
    _, root = project_client(project)
    return None if root is None else _components_of(root, spec)


def client_components(slug, spec):
    """`<client folder>/assets/<type>/` of the registered client `slug`, or `None`."""
    from . import clients

    try:
        clients.load_client(slug)
        root = clients.client_root(slug)
    except ValueError:
        return None
    return None if root is None else _components_of(root, spec)


def _components_of(root, spec):
    """The folder of the type in `root/assets/`, when it exists and no folder of the path is a link."""
    from .sdk.files import is_link

    shelf = root / "assets"
    folder = shelf / spec.folder.removeprefix("assets/")
    if is_link(shelf) or is_link(folder) or not strict_is_dir(folder):
        return None
    return folder


def component_roots(project, spec):
    """(origin, folder) where a component can live: project, the project's client and personal, in that order."""
    root = Path(project).expanduser().resolve()
    old = OLD_PROJECT_FOLDERS.get(spec.name)
    if old and strict_is_dir(root / old):
        from . import renamed  # late: renamed only depends on logs and _paths

        renamed.old_shape(f"{old}/ of the project", f"Rename the folder `{old}/` to `{spec.folder}/`.", where=str(root))
    yield "project", root / spec.folder
    if spec.personal:
        folder = _client_folder(project, spec)
        if folder is not None:
            yield "client", folder
        yield "personal", home_dir() / "assets" / spec.folder.removeprefix("assets/")


def component_entries(root, spec):
    """Candidate files of a folder, grouped by the comparison key.

    Left out: a hidden file (`.x`, `._x` from macOS), a license sidecar,
    an extension outside the table, a folder and a broken symlink.
    """
    groups = {}
    if not strict_is_dir(root):
        return groups
    for path in sorted(root.iterdir()):
        name = unicodedata.normalize("NFC", path.name)
        if name.startswith(".") or name.lower().endswith(LICENSE_SUFFIX):
            continue
        if path.suffix.lower() not in spec.extensions or not strict_is_file(path):
            continue
        groups.setdefault(fold(Path(name).stem), []).append(path)
    return groups


def _license(path):
    """(license, error): no sidecar = (None, None); bad sidecar = (None, reason), never an exception."""
    sidecar = path.with_name(path.stem + LICENSE_SUFFIX)
    # lenient: same folder as a component strict_is_file just stat'ed; documented never-raise
    if not sidecar.is_file():
        return None, None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        from . import labels  # local, as in `_place`

        return None, f"{sidecar.name} could not be read: {labels.reason(exc)}."
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, f"{sidecar.name} is not valid JSON: fix or delete the file."
    return _normalize_license(sidecar.name, data)


def _normalize_license(name, data):
    """(license, error): only the keys in Portuguese; the English spelling is refused, naming the right key."""
    *first, last = LICENSE_FIELDS
    missing = f"{name} needs {', '.join(first)} and {last} filled in, as text."
    if not isinstance(data, dict):
        return None, missing
    english = [
        f"{key} → {portuguese}"
        for english_key, portuguese in _ENGLISH_KEYS.items()
        for key in data
        if key.casefold() == english_key
    ]
    if english:
        return None, f"{name} uses keys in English, which were removed. Replace them: {', '.join(english)}."
    try:
        versioning.read_version(data, name, LICENSE_SUPPORTED)
    except ValueError as exc:
        return None, str(exc)
    fields = {k: v for k, v in data.items() if k != versioning.FIELD}
    if any(not isinstance(v, str) for v in fields.values()) or any(
        not fields.get(k, "").strip() for k in LICENSE_FIELDS
    ):
        return None, missing
    return {
        **{k: fields[k] for k in LICENSE_FIELDS},
        **{k: v for k, v in fields.items() if k not in LICENSE_FIELDS},
    }, None


def _outside(path, root):
    return not path.resolve().is_relative_to(root.resolve())


def _place(project, origin, root):
    """Component folder for a message: `<project>/…`, `<client>/…` or `$GB_HOME/…`.

    The origin says whose folder it is (`component_roots`): the client's is `<client>/assets/<type>`,
    without looking the client up again; nothing here reads a file or replaces the caller's error."""
    from . import labels  # local, as in `project_client`

    extra = [(root.parent.parent, "<client>")] if origin == "client" else []
    return labels.shown(root, project=project, extra=extra)


def resolve(project, kind, name):
    """Find the component by name, check the license and return the status ("found" or "pending")."""
    spec = _kind(kind)
    if not valid_name(name):
        raise ValueError(f'The component name "{name}" is not valid: use letters, numbers, spaces, - or _.')
    key = fold(unicodedata.normalize("NFC", name))
    for origin, root in component_roots(project, spec):
        matches = component_entries(root, spec).get(key, [])
        if len(matches) > 1:
            listed = ", ".join(p.name for p in matches)
            raise ValueError(f'"{name}" is ambiguous in {_place(project, origin, root)}: {listed}. Keep only one.')
        if matches:
            if _outside(matches[0], root):
                where = _place(project, origin, root)
                raise ValueError(f"{matches[0].name} points outside {where}: the component must be in that folder.")
            info, problem = _license(matches[0])
            warnings = [problem] if problem else []
            if spec.licensed and info is None and problem is None:
                warnings.append(f"{matches[0].name}: license not recorded ({matches[0].stem}{LICENSE_SUFFIX})")
            return {
                "kind": kind,
                "name": name,
                "status": "found",
                "path": str(matches[0].resolve()),
                "origin": origin,
                "license": info,
                "license_error": problem,
                "warnings": warnings,
            }
    return {
        "kind": kind,
        "name": name,
        "status": "pending",
        "path": None,
        "origin": None,
        "license": None,
        "license_error": None,
        "warnings": [],
    }


def _row(project, spec, key, path, found):
    """One row of the inventory; `found` is the `(origin, folder)` of `component_roots`."""
    origin, root = found
    info, problem = _license(path)
    return {
        "kind": spec.name,
        "name": key,
        "path": str(path),
        "origin": origin,
        "license": info,
        "license_error": problem,
        "error": f"{path.name} points outside {_place(project, origin, root)}." if _outside(path, root) else None,
    }


def listing(project, kind=None):
    """Inventory by type; a file with a problem becomes a row with the error, it never breaks the list."""
    kinds = [_kind(kind)] if kind else list(ASSET_KINDS.values())
    rows = []
    for spec in kinds:
        for found in component_roots(project, spec):
            for key, paths in sorted(component_entries(found[1], spec).items()):
                rows.extend(_row(project, spec, key, p, found) for p in paths)
    return rows
