"""Client folders: `<root>/<client>/client.json` and the registry `$GB_HOME/clients.json`.

The person chooses where the folder of each client lives; the registry only keeps the path. The
folder has `client.json`, `assets/<type>/` (the shelf that the client reuses across
projects), `recipes/` (the sealed recipes) and `projetos/` (where `init --client --slug` creates
the client's projects).
Unregistering never deletes a file.

Safety of the root: an absolute path, an existing folder, never a link (neither the client
folder nor the subfolders that `add` creates), never too broad (a disk root, the home
folder or one that contains it), never inside the getbrolls installation or the plugin and
runtime folders of `$GB_HOME`, and never a folder that contains `$GB_HOME` itself.

The registry is written in one step (temporary file + replace) under `$GB_HOME/.clients.lock`. In
the output, the home folder appears as `~`.
"""

import json
import logging
import os
import unicodedata
from pathlib import Path

from . import _paths, effects, labels, logs, runtime, versioning
from .errors import UsageError
from .layout import ASSET_FOLDERS
from .ledger import atomic_write
from .models import now
from .roteiro_frontmatter import SLUG_MAX, SLUG_RE
from .sdk import jsonschema, schemas
from .sdk.files import _too_broad, is_link

_log = logs.get("clients")

REGISTRY = "clients.json"
LOCK = ".clients.lock"
CLIENT_FILE = "client.json"
ASSETS = "assets"
RECIPES = "recipes"
PROJECTS = "projetos"
# The `assets/` folders of a project, with the same spelling: `assets/<type>/` in the client folder too.
COMPONENT_FOLDERS = ASSET_FOLDERS
# Old folders that the code does not read; they are converted by hand (`_OLD_FOLDER_FIX`).
OLD_FOLDERS = ("components", "templates")
# What to do by hand with each old folder: `migrate` only adopts layout 1 and does not move folders.
_OLD_FOLDER_FIX = {
    "components": (
        "Move each folder from `components/<type>/` to `assets/<type>/` inside the client folder "
        "and remove the empty `components/`."
    ),
    "templates": (
        "It has no direct equivalent: recipes live in `recipes/` and are sealed by a step that this version "
        "of the CLI does not have yet (today only recipe --action list and recipe --action show exist). "
        "Leave `templates/` where it is, or keep it outside the client folder."
    ),
}
# Never a client slug: `pessoal` is the owner of the personal recipes in the refs (`pessoal.<slug>`),
# `personal` is the personal level and `core` is the owner of the built-in ones.
RESERVED_SLUGS = ("pessoal", "personal", "core")
CLIENT_SCHEMA = "client"
REGISTRY_SCHEMA = "clients"
NAME_MAX = 120
LOCK_WAIT_S = 5.0
_CLIENT_FILE_MAX = 1024 * 1024
_REGISTRY_MAX = 16 * 1024 * 1024
# Folders of `$GB_HOME` where a client folder can never live.
_HOME_RESERVED = ("plugins", "plugin-data", "runtime")
_BUSY = "Another command is changing the client registry. Wait for it to finish, then try again."


def _refused(action, reason, exc):
    """Log the refusal (`client_refused`: action, reason and `error_code`) and return `exc` to be raised.

    Never the slug, the name or the folder of the client: the name of a client is the client's data.
    """
    return logs.refusal(_log, "client_refused", exc, action=action, reason=reason)


def _schema_tag(name):
    """The value of the `schema` field of the family `name` (`client` or `clients`), with the schema version."""
    return versioning.schema_name(name, schemas.version(name))


def _schema_problems(doc, name):
    """What `doc` (with the default of a missing field already applied) has outside the published schema of `name`."""
    return jsonschema.errors(doc, schemas.load(name))


def registry_path() -> Path:
    """`$GB_HOME/clients.json`."""
    return _paths.gb_home() / REGISTRY


def _shown(path):
    """A path that getbrolls took from the registry or built, for the output: the mark of the folder
    (`$GB_HOME/…`, `~/…`, `<folder outside the project>/…`; `labels.shown`), never the absolute one.

    The `--root` that the person typed in `add` comes back as typed: that one does not go through here."""
    return labels.shown(path)


def _inside(child, parent):
    """Is `child` the same as `parent`, or inside it? A text comparison of paths already resolved."""
    c, p = os.path.normcase(str(child)), os.path.normcase(str(parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def check_slug(slug):
    """A valid client `slug` (the rule of `cliente` in the script); otherwise `ValueError`."""
    if not isinstance(slug, str) or len(slug) > SLUG_MAX or not SLUG_RE.fullmatch(slug):
        raise ValueError(
            f"The client slug must be lowercase letters, numbers and -, up to {SLUG_MAX} characters "
            "(example: acme-corp)."
        )
    return slug


def _check_name(name):
    text = unicodedata.normalize("NFC", name).strip() if isinstance(name, str) else ""
    if not text or len(text) > NAME_MAX or any(unicodedata.category(char) == "Cc" for char in text):
        raise ValueError(f"--name must be one line of text, from 1 to {NAME_MAX} characters.")
    return text


def _invalid_registry(path, reason):
    return _refused(
        "registry",
        "registry_invalid",
        ValueError(
            f"clients.json is not valid at {_shown(path)}: {reason}. "
            "Fix the file or restore a copy; no client was changed."
        ),
    )


def _valid_entry(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get("slug"), str)
        and len(row["slug"]) <= SLUG_MAX
        and SLUG_RE.fullmatch(row["slug"]) is not None
        and isinstance(row.get("root"), str)
        and Path(row["root"]).is_absolute()
        and isinstance(row.get("root_typed", ""), str)
        and isinstance(row.get("added"), str)
    )


def load_registry() -> dict:
    """The registry; without the file, `{"schema": "getbrolls.clients/1", "clients": []}`."""
    path = registry_path()
    if not _paths.strict_exists(path):
        return {"schema": _schema_tag(REGISTRY_SCHEMA), "clients": []}
    try:
        if path.stat().st_size > _REGISTRY_MAX:
            raise _invalid_registry(path, "the file is too large")
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise _invalid_registry(path, "it is not readable JSON") from None
    if not isinstance(data, dict):
        raise _invalid_registry(path, "the top level must be an object")
    versioning.read_schema(
        data,
        REGISTRY_SCHEMA,
        schemas.version(REGISTRY_SCHEMA),
        label="clients.json",
        invalid=lambda: _invalid_registry(path, f"schema must be {_schema_tag(REGISTRY_SCHEMA)}"),
    )
    rows = data.get("clients")
    if not isinstance(rows, list) or not all(_valid_entry(row) for row in rows):
        raise _invalid_registry(path, "clients must be a list of {slug, root, added}")
    slugs = [row["slug"] for row in rows]
    if len(set(slugs)) != len(slugs):
        raise _invalid_registry(path, "a slug is repeated")
    registry = {"schema": _schema_tag(REGISTRY_SCHEMA), "clients": rows}
    problems = _schema_problems(registry, REGISTRY_SCHEMA)
    if problems:
        raise _invalid_registry(path, "it does not match the schema (" + "; ".join(problems[:3]) + ")")
    return registry


def _write_registry(rows):
    data = {"schema": _schema_tag(REGISTRY_SCHEMA), "clients": sorted(rows, key=lambda row: row["slug"])}
    atomic_write(registry_path(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _locked():
    home = _paths.gb_home()
    effects.mkdir(home, parents=True, exist_ok=True)
    return runtime.exclusive_lock(home / LOCK, _BUSY, wait_s=LOCK_WAIT_S)


def _entry(slug):
    return next((row for row in load_registry()["clients"] if row["slug"] == slug), None)


def client_root(slug) -> Path | None:
    """Registered folder of the client `slug`, as stored; `None` when the client is not registered."""
    entry = _entry(check_slug(slug))
    return Path(entry["root"]) if entry else None


def _bad_client_file(exc):
    return _refused("load", "client_file_invalid", exc)


def _read_client_file(folder, slug, shown=None):
    """`client.json` of `folder`, checked; `ValueError` with the reason. `shown` is the folder as the
    message names it (the typed one, in `add`); without it, the mark of `_shown`."""
    path = folder / CLIENT_FILE
    label = f"{CLIENT_FILE} of the client {slug}"
    if is_link(path) or not _paths.strict_is_file(path):
        where = shown if shown is not None else _shown(folder)
        raise _bad_client_file(ValueError(f"{label} is not a regular file in {where}."))
    try:
        if path.stat().st_size > _CLIENT_FILE_MAX:
            raise ValueError(f"{label} is too large.")
        data = json.loads(path.read_bytes().decode("utf-8-sig"))  # the person may edit it: an editor may add a BOM
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise _bad_client_file(ValueError(f"{label} is not readable JSON: fix the file or restore a copy.")) from None
    if not isinstance(data, dict):
        raise _bad_client_file(ValueError(f"{label} must be a JSON object."))
    version = versioning.read_schema(
        data,
        CLIENT_SCHEMA,
        schemas.version(CLIENT_SCHEMA),
        label=label,
        invalid=f"{label}: schema must be {_schema_tag(CLIENT_SCHEMA)} (got {data.get('schema')!r}).",
    )
    if data.get("slug") != slug:
        raise _bad_client_file(ValueError(f'{label} belongs to the client "{data.get("slug")}", not to "{slug}".'))
    if not isinstance(data.get("name"), str):
        raise _bad_client_file(ValueError(f"{label} needs a name, as text."))
    current = dict(data)  # in memory, the default of the missing field; the file does not change
    current.setdefault(versioning.SCHEMA_FIELD, versioning.schema_name(CLIENT_SCHEMA, version))
    problems = _schema_problems(current, CLIENT_SCHEMA)
    if problems:
        raise _bad_client_file(ValueError(f"{label} does not match the schema: " + "; ".join(problems[:3]) + "."))
    return data


def _checked_folder(folder, slug):
    """The registered folder still works: it exists, it is a folder and it is not a link."""
    if is_link(folder):
        raise _refused(
            "load",
            "folder_link",
            ValueError(
                f"The folder of the client {slug} ({_shown(folder)}) is now a link; "
                "getbrolls does not follow links there."
            ),
        )
    if not _paths.strict_is_dir(folder):
        raise _refused(
            "load",
            "folder_missing",
            ValueError(
                f"The folder of the client {slug} ({_shown(folder)}) no longer exists. Restore the folder or run "
                f"client --action remove --slug {slug}."
            ),
        )
    return folder


def _registered(slug):
    entry = _entry(check_slug(slug))
    if entry is None:
        raise _refused(
            "load",
            "not_registered",
            ValueError(f'The client "{slug}" is not registered. Run client --action add first.'),
        )
    return entry


def _load_entry(entry):
    slug = entry["slug"]
    return _read_client_file(_checked_folder(Path(entry["root"]), slug), slug)


def load_client(slug) -> dict:
    """`client.json` of the registered client `slug`; `ValueError` when it does not work."""
    return _load_entry(_registered(slug))


def _typed_form(value) -> bool:
    """`value` works as `root_typed`: an absolute path or one that starts with `~`."""
    return isinstance(value, str) and bool(value) and (value.startswith("~") or Path(value).is_absolute())


def _checked_typed(value) -> str:
    """`value` to store in `root_typed`; `ValueError` if it is not absolute and does not start with `~`."""
    if not _typed_form(value):
        raise ValueError("The client folder as typed must be absolute or start with ~.")
    return value


def _typed_root(entry):
    """The folder as the person registered it: the `--root` typed in `add` (plus `/<client>`), kept in
    `root_typed`; a registry from before that field (or with a `root_typed` that does not work) only has the
    resolved `root`, which is then what the person registered."""
    typed = entry.get("root_typed")
    return typed if _typed_form(typed) else entry["root"]


def _moved(entry):
    """The problem of a `root_typed` that today leads to another folder (a link in the path changed its target);
    `None` when it still leads to the registered folder, or when there is no `root_typed`."""
    typed = entry.get("root_typed")
    if not _typed_form(typed):
        return None
    try:
        current = Path(os.path.realpath(Path(typed).expanduser()))
        registered = Path(os.path.realpath(entry["root"]))
    except (OSError, RuntimeError, ValueError):
        return None
    if current == registered:
        return None
    return (
        f"The folder typed in client --action add now leads to another folder ({_shown(current)}); the client is still "
        f"registered in {_shown(entry['root'])}. Check the link in the path or register the client again."
    )


def _view(entry, client=None, problem=None, root=None):
    """A client in the output; `root` is the folder as the person typed it (`_typed_root`), otherwise its mark."""
    return {
        "slug": entry["slug"],
        "name": client.get("name") if client else None,
        "root": root if root is not None else _shown(entry["root"]),
        "added": entry["added"],
        "problem": problem or None,
    }


def _describe(entry):
    try:
        client = _load_entry(entry)
    except ValueError as exc:
        return _view(entry, problem=str(exc), root=_typed_root(entry))
    except OSError as exc:
        problem = f"The folder of the client {entry['slug']} could not be read ({labels.reason(exc)})."
        return _view(entry, problem=problem, root=_typed_root(entry))
    return _view(entry, client, problem=_moved(entry), root=_typed_root(entry))


def _checked_base(root):
    """The root chosen by the person, resolved; `ValueError` when it cannot receive a client."""
    if not isinstance(root, str) or not root or not Path(root).is_absolute():
        raise _refused(
            "add",
            "root_not_absolute",
            ValueError("--root must be an absolute path to an existing folder (without ~)."),
        )
    base = Path(root)
    if is_link(base):
        raise _refused("add", "root_link", ValueError("--root is a link; give the real folder."))
    if not _paths.strict_is_dir(base):
        raise _refused("add", "root_missing", ValueError("--root must be an existing folder."))
    resolved = base.resolve()
    if _too_broad(resolved):
        raise _refused(
            "add",
            "root_too_broad",
            ValueError(
                "--root is too broad (a disk root, the home folder or a folder that contains it); choose a subfolder."
            ),
        )
    return resolved


def _check_placement(folder):
    inst = _paths.install()
    home = _paths.gb_home()
    reserved = [inst.package_dir, inst.checkout_root, inst.data_root, *(home / name for name in _HOME_RESERVED)]
    for place in reserved:
        if place is not None and _inside(folder, Path(place).resolve()):
            raise _refused(
                "add",
                "inside_installation",
                ValueError("The client folder cannot be inside the getbrolls installation or a plugin folder."),
            )
    if _inside(home.resolve(), folder):
        raise _refused(
            "add",
            "contains_home",
            ValueError("The client folder cannot contain the getbrolls folder ($GB_HOME)."),
        )


def _ensure_dir(path, shown):
    """Create `path` if missing; refuse a link or a file in its place. `shown` is `path` as the person typed it."""
    if is_link(path):
        raise _refused(
            "add", "folder_link", ValueError(f"{shown} is a link; getbrolls does not create anything through links.")
        )
    if _paths.strict_exists(path) and not _paths.strict_is_dir(path):
        raise _refused("add", "folder_not_dir", ValueError(f"{shown} exists and is not a folder."))
    effects.mkdir(path, exist_ok=True)


def _prepare_folder(folder, slug, name, typed):
    """Create (or check) the client folder; return `(client.json, created now?)`.

    `typed` is `folder` with the spelling of the typed `--root`: the messages name the folders that way."""
    if is_link(folder):
        raise _refused(
            "add",
            "folder_link",
            ValueError(f"{_shown(typed)} is a link; getbrolls does not create anything through links."),
        )
    if _paths.strict_exists(folder) and not _paths.strict_is_dir(folder):
        raise _refused("add", "folder_not_dir", ValueError(f"{_shown(typed)} exists and is not a folder."))
    existing = _paths.strict_is_dir(folder) and _paths.strict_lexists(folder / CLIENT_FILE)
    client = _read_client_file(folder, slug, shown=str(typed)) if existing else None
    subfolders = [(ASSETS,), (PROJECTS,), (RECIPES,), *((ASSETS, sub) for sub in COMPONENT_FOLDERS)]
    for parts in subfolders:
        if is_link(folder.joinpath(*parts)):
            raise _refused(
                "add",
                "subfolder_link",
                ValueError(
                    f"{_shown(typed.joinpath(*parts))} is a link; getbrolls does not create anything through links."
                ),
            )
    _ensure_dir(folder, typed)
    for parts in ((ASSETS,), *((ASSETS, sub) for sub in COMPONENT_FOLDERS), (PROJECTS,), (RECIPES,)):
        _ensure_dir(folder.joinpath(*parts), typed.joinpath(*parts))
    if client is not None:
        return client, False
    client = {
        "schema": _schema_tag(CLIENT_SCHEMA),
        "slug": slug,
        "name": name or slug,
        "created": now(),
        "defaults": {},
    }
    atomic_write(folder / CLIENT_FILE, json.dumps(client, ensure_ascii=False, indent=2) + "\n")
    return client, True


def add(slug, root, name=None) -> dict:
    """Create (or reuse) `<root>/<slug>/` and register the client in `$GB_HOME/clients.json`."""
    check_slug(slug)
    if slug in RESERVED_SLUGS:
        raise _refused(
            "add",
            "reserved_slug",
            ValueError(f'"{slug}" is reserved by getbrolls ({", ".join(RESERVED_SLUGS)}): choose another slug.'),
        )
    name = None if name is None else _check_name(name)
    folder = _checked_base(root) / slug
    typed = Path(root) / slug
    _check_placement(folder)
    load_registry()  # a registry that is unreadable or newer: refuse before creating any folder
    with _locked():
        rows = load_registry()["clients"]
        taken = next((row for row in rows if row["slug"] == slug), None)
        if taken:
            raise _refused(
                "add",
                "already_registered",
                ValueError(
                    f'The client "{slug}" is already registered in {_shown(taken["root"])}. '
                    "Run client --action remove first."
                ),
            )
        client, created = _prepare_folder(folder, slug, name, typed)
        # `root` is resolved (what the machine opens); `root_typed` is as the person typed it (what the output returns).
        entry = {"slug": slug, "root": str(folder), "root_typed": _checked_typed(str(typed)), "added": now()}
        _write_registry([*rows, entry])
    warn_old_shape(slug, folder)
    if not created and name is not None and name != client["name"]:
        runtime.record_warning(
            "CLIENT_NAME_KEPT",
            f"The client folder already had a {CLIENT_FILE}: it was kept as it is, with its own name, and --name was "
            f"not used. To change the name, edit `name` in {CLIENT_FILE}.",
        )
    logs.event(_log, logging.INFO, "client_added", created=created, clients=len(rows) + 1)
    return {"client": _view(entry, client, root=str(typed)), "created": created, "registry": _shown(registry_path())}


def _client_or_none(entry) -> dict | None:
    """`client.json` of a registered client, or `None` when it does not work (the registry only has the folder)."""
    try:
        return _load_entry(entry)
    except (ValueError, OSError):
        return None


def remove(slug) -> dict:
    """Take `slug` out of the registry; the client folder and its files stay."""
    check_slug(slug)
    with _locked():
        rows = load_registry()["clients"]
        entry = next((row for row in rows if row["slug"] == slug), None)
        if entry is None:
            raise _refused("remove", "not_registered", ValueError(f'The client "{slug}" is not registered.'))
        _write_registry([row for row in rows if row["slug"] != slug])
    logs.event(_log, logging.INFO, "client_removed", clients=len(rows) - 1)
    return {
        "removed": _view(entry, _client_or_none(entry)),
        "files_kept": True,
        "message": f"The client {slug} is no longer registered; its folder was not deleted.",
    }


def warn_old_shape(slug, root):
    """`OLD_SHAPE` (once per process) for each old folder still in the client folder."""
    from . import renamed  # late: renamed imports _paths and logs, like this module

    for name in OLD_FOLDERS:
        path = Path(root) / name
        try:
            old = is_link(path) or _paths.strict_is_dir(path)
        except OSError:
            continue  # a locked client folder: loading the client reports it; the hint must never fail a list
        if old:
            renamed.old_shape(f"{name}/ of the client {slug}", _OLD_FOLDER_FIX[name], where=str(root))


def list_clients() -> dict:
    """All the registered clients, with the problem of each folder that no longer works."""
    rows = load_registry()["clients"]
    for row in rows:
        warn_old_shape(row["slug"], Path(row["root"]))
    return {"registry": _shown(registry_path()), "clients": [_describe(row) for row in rows]}


def show(slug) -> dict:
    """A registered client, with its `client.json` checked."""
    entry = _registered(slug)
    client = _load_entry(entry)
    warn_old_shape(entry["slug"], Path(entry["root"]))
    return {
        "client": {
            **_view(entry, client, problem=_moved(entry), root=_typed_root(entry)),
            "created": client.get("created"),
            "defaults": client.get("defaults", {}),
        }
    }


def _required(args, flag):
    # lenient: dynamic getattr over argparse flag names, not an existence check on a path
    value = getattr(args, flag)
    if not value:
        raise UsageError(f"--{flag} is required in client --action {args.action}.")
    return value


def run(args):
    """`client --action add|list|show|remove`."""
    if args.action == "list":
        return list_clients()
    if args.action == "add":
        return add(_required(args, "slug"), _required(args, "root"), name=args.name)
    if args.action == "show":
        return show(_required(args, "slug"))
    return remove(_required(args, "slug"))
