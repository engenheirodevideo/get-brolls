"""getbrolls recipes: seal a project into an immutable version, show and list the versions.

A recipe lives in the client's folder, in `recipes/<slug>/<N>/`:

- `getbrolls-recipe.json` (`schema` `getbrolls.recipe/1`): scenes, tracks, step templates,
  rules, identity, style, frame size and fps, provenance and the list `files`;
- `getbrolls-recipe.sha256`: the sha256 of the json, outside it, in the format of `sha256sum`;
- `components.json` (`schema` `getbrolls.components/1`): kind, name, file and sha256 of each component;
- `assets/<kind>/<file>`: the bytes of the components.

The canonical ref is `cat:getbrolls/recipe/<owner>.<slug>@<N>`; the owner is the client's slug.

- **Immutable.** `seal_project` builds everything in a `.staging-<id>` folder next to it, gives it the name `<N>`
  in a single `rename` (under `recipes/.lock`) and only then makes the files read-only (after the
  rename, because Windows does not rename a folder with a read-only file opened by another
  process): first the files, then the folders (`0555`; to delete a version, make it writable first).
  A version is never rewritten: to change it, seal `N+1`.
- **Structure only.** The recipe carries titles, layout directives and layers; the script line becomes the marker
  `{line of the scene}` and all text between quotes becomes `{text}`. A plugin directive stays out.
- **Licenses and approvals never go along.** `.licenca.json`, `brolls/`, `broll/`, `aroll/`,
  clips and reviews never go in; the recipe and the components come out with `licence: "not_transferred"`.
- **Every extra item is an error.** `files` lists each file of the version (except the json and the seal), and only
  `components.json` and the components: an extra file, an extra folder (even an empty one), any link (listed
  or not), a listed file that is missing or that is neither `components.json` nor a component leave the
  version not intact. A folder that the system does not let anyone open is an I/O error, not an absence: `show`
  raises, `list` marks the version with a `problem` (and a `problem_code`).
  Exception: macOS clutter (`.DS_Store`, the `._<name>` of a file of the version) is a warning, never opened or hashed.

This version of the CLI does not seal a recipe yet (`recipe` only has `list` and `show`); `seal_project` is the
sealing that the future step will use.
"""

import dataclasses
import errno
import hashlib
import json
import logging
import os
import posixpath
import uuid
from pathlib import Path

from . import (
    __version__,
    _paths,
    assets,
    clients,
    effects,
    labels,
    layout,
    logs,
    open_enums,
    refs,
    roteiro,
    runtime,
    versioning,
)
from ._paths import strict_is_dir, strict_is_file
from .errors import UsageError
from .ledger import existing_project_id
from .models import now
from .recipe_files import (  # noqa: F401 -- reexported: recipe_init and tests keep reading these here; pylint: disable=unused-import
    ASSETS,
    TEXT_MAX,
    _check_text,
    _file_name,
    _kind_folder,
    _nfc,
    _refused,
    _shown,
    check_slug,
    component_path,
    copy_hashed,
    refuse_link,
    safe_relative,
    sha256_file,
)
from .roteiro_frontmatter import fold, roteiro_path
from .roteiro_plan import full_role
from .sdk import schemas
from .sdk.files import is_link
from .sdk.jsonschema import errors

_log = logs.get("recipes")

RECIPE_FILE = "getbrolls-recipe.json"
# The sha256 of the json lives OUTSIDE it, next to it, in the format of `sha256sum`: whoever edits the json by
# hand cannot keep the version "intact" without changing this file too.
SEAL_FILE = "getbrolls-recipe.sha256"
COMPONENTS_FILE = "components.json"
FIXED_FILES = (RECIPE_FILE, SEAL_FILE)
FAMILY = "recipe"
COMPONENTS_FAMILY = "components"
SEAL_MAX = 256
LOCK = ".lock"
STAGING_PREFIX = ".staging-"
SPEECH_PLACEHOLDER = "{line of the scene}"
TEXT_PLACEHOLDER = "{text}"
NOT_TRANSFERRED = "not_transferred"
# Where the recipe came from: `project` (a getbrolls project); `migrate` is kept for converting the old shape.
PROVENANCE_KIND = "project"
STEPS = ("briefing", "roteiro", "storyboard", "frame", "checklist", "plano")
RENAME_ATTEMPTS = 5
LOCK_WAIT_S = 5.0
READ_ONLY = 0o444
# Folders of the sealed version: read and traverse, no write (Finder, a zip or a sync tool does not drop clutter
# inside). Windows does not delete a folder marked read-only, so there the folder stays writable.
READ_ONLY_DIR = 0o555 if os.name != "nt" else 0o755
APPLEDOUBLE = "._"
DS_STORE = ".DS_Store"
RECIPE_MAX = 4 * 1024 * 1024
_LAYER_KIND = {"LETTERING": "lettering", "SFX": "sfx", "MUSICA": "musica", "COMP": "composicao"}
_BUSY = "Another command is changing the recipes of this client. Wait for it to finish, then try again."


def recipes_root(owner):
    """`<client folder>/recipes/` of the registered client, checked (never a link)."""
    clients.load_client(owner)
    root = clients.client_root(owner)
    if root is None:  # load_client already refused; only for pyright
        raise ValueError(f'The client "{owner}" is not registered.')
    clients.warn_old_shape(owner, root)
    return refuse_link(root / clients.RECIPES, client_root=root)


def recipe_dir(owner, slug, number) -> Path:
    """`<client folder>/recipes/<slug>/<N>/` (whether it exists or not)."""
    refs.recipe_ref(owner, slug, number)
    return recipes_root(owner) / slug / str(number)


def _is_version_name(name):
    """Is the name a canonical version number (no leading zero, from 1 to `refs._VERSION_MAX`)?"""
    if not (name.isascii() and name.isdigit() and not name.startswith("0")):
        return False
    return int(name) <= refs._VERSION_MAX  # pylint: disable=protected-access


def _versions(slug_dir):
    """The version numbers of the folders of `slug_dir`, in order; what is not a version folder is ignored.

    A link with a version name is not a version (`show` does not open it either): it does not count for the next number.
    """
    if not strict_is_dir(slug_dir):
        return []
    return sorted(
        int(entry.name)
        for entry in slug_dir.iterdir()
        if _is_version_name(entry.name) and not is_link(entry) and strict_is_dir(entry)
    )


def next_version(owner, slug) -> int:
    """Next free number of `slug` in the client: the highest that exists + 1 (1 when there is none)."""
    check_slug(slug)
    versions = _versions(recipes_root(owner) / slug)
    return versions[-1] + 1 if versions else 1


def latest_version(owner, slug) -> int | None:
    """The highest version number of `slug` in the client, or `None` without any."""
    check_slug(slug)
    versions = _versions(recipes_root(owner) / slug)
    return versions[-1] if versions else None


def resolve_ref(text, owner=None):
    """`(owner, slug, version)` of a recipe ref: the owner comes from the ref or from `owner`; no `@N`, the last one.

    An owner in the ref that differs from `owner` is refused; no owner at all is a usage error; `pessoal` does
    not have a folder yet.
    """
    found, slug, number = refs.recipe_parts(text)
    if found and owner and found != owner:
        raise _refused(
            "lookup",
            "owner_mismatch",
            ValueError(
                f'The recipe "{text}" belongs to the client "{found}", not to "{owner}"; '
                "use a recipe of the same client."
            ),
        )
    owner = found or owner
    if not owner:
        raise _refused("lookup", "owner_missing", UsageError(f"Say whose recipe it is: --ref CLIENT.{slug}[@N]."))
    if owner == refs.PERSONAL_OWNER:
        raise _refused(
            "lookup",
            "personal_owner",
            ValueError('Recipe "pessoal.<slug>": for now, recipes exist only in the folder of a registered client.'),
        )
    clients.check_slug(owner)
    if number is None:
        number = latest_version(owner, slug)
        if number is None:
            raise _refused("lookup", "not_found", ValueError(f'The client {owner} does not have the recipe "{slug}".'))
    return owner, slug, number


def _seal_owner(project, client):
    declared = layout.info(project).doc
    declared = declared.get("client") if declared else None
    if client and declared and client != declared:
        raise _refused(
            "seal",
            "client_mismatch",
            ValueError(f"--client {client} is not the client in project.json ({declared}); use the same one."),
        )
    owner = client or declared
    if not owner:
        raise _refused(
            "seal",
            "client_missing",
            ValueError("Say which client the recipe belongs to: --client SLUG (or client in project.json)."),
        )
    clients.check_slug(owner)
    clients.load_client(owner)
    return owner


def _recipe_directive(directive):
    """The directive without the content of the project: every argument between quotes becomes `{text}`."""
    quoted = directive.quoted or (False,) * len(directive.args)
    args = tuple(TEXT_PLACEHOLDER if flag else text for text, flag in zip(directive.args, quoted, strict=True))
    return roteiro.directive_text(dataclasses.replace(directive, args=args))


def _wanted(project, scene):
    """(kind, name) of the components that the scene names: the brand of `[FULL]` and the layers."""
    found = []
    if full_role(project, scene.layout) == "marca":
        found.append(("marca", scene.layout.args[0]))
    for layer in scene.layers:
        if layer.kind == "LETTERING":
            if len(layer.args) > 1:
                found.append(("lettering", layer.args[1]))
            continue
        found.append((_LAYER_KIND[layer.kind], layer.args[0]))
    return found


def _scenes(project, parsed):
    """(recipe scenes, requested components): one scene per scene of the script, without the script line."""
    scenes, wanted = [], []
    for index, scene in enumerate(parsed.scenes, start=1):
        scenes.append(
            {
                "id": f"s{index:02d}",
                "title": scene.title,
                "role": None,
                "layout_id": None,
                "layout": _recipe_directive(scene.layout),
                "layers": [_recipe_directive(layer) for layer in scene.layers],
            }
        )
        wanted.extend(_wanted(project, scene))
    return scenes, wanted


def _collect(project, wanted, warnings):
    """[(kind, name, file)] of the components found, without repeats; a pending one becomes a warning."""
    rows, seen = [], set()
    for kind, name in wanted:
        key = (kind, fold(_nfc(name)))
        if key in seen:
            continue
        seen.add(key)
        try:
            found = assets.resolve(project, kind, name)
        except ValueError as exc:
            raise _refused(
                "seal", "component_error", ValueError(f'Component {kind} "{name}": {exc}'), kind=kind
            ) from None
        if found["status"] != "found":
            warnings.append(f'{kind} "{name}" was not found: the recipe does not carry this component.')
            continue
        rows.append((kind, name, Path(found["path"])))
    return rows


def _stage_components(staging, rows):
    items = []
    for kind, name, path in rows:
        rel = f"{ASSETS}/{_kind_folder(kind)}/{_file_name(name, path)}"
        safe_relative(rel, kind)
        target = staging.joinpath(*rel.split("/"))
        effects.mkdir(target.parent, parents=True, exist_ok=True)
        # `staging` is `<client>/recipes/<slug>/.staging-…`.
        sha = copy_hashed(path, target, client_root=staging.parent.parent.parent)
        items.append({"kind": kind, "name": name, "file": rel, "sha256": sha, "licence": NOT_TRANSFERRED})
    return items


def _dump(doc):
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _validated(doc, family, label):
    """Check `doc` against the published schema of the family; return `doc` itself or `ValueError`."""
    if not isinstance(doc, dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is ValueError (INVALID_DATA)
            f"{label} must be a JSON object."
        )
    versioning.read_schema(doc, family, schemas.version(family), label=label)
    problems = errors(doc, schemas.load(family))
    if problems:
        raise ValueError(f"{label} does not match the schema: " + "; ".join(problems[:5]))
    return doc


def validate_recipe(doc, label=RECIPE_FILE):
    """`getbrolls-recipe.json` checked against `getbrolls.recipe/1`; `ValueError` otherwise."""
    return _validated(doc, FAMILY, label)


def validate_components(doc, label=COMPONENTS_FILE):
    """`components.json` checked against `getbrolls.components/1`; `ValueError` otherwise."""
    return _validated(doc, COMPONENTS_FAMILY, label)


def write_new(path, text):
    """Create `path` with `text` (UTF-8, `\\n`), never overwriting, and force it to disk."""
    with effects.op("fs.write", path), path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _write_components(staging, owner, items):
    """Write `components.json` in the version being built; return the pointer `{file, sha256}` of the recipe."""
    doc = validate_components(
        versioning.stamp_schema(
            {"scope": "recipe", "owner": owner, "items": items}, COMPONENTS_FAMILY, schemas.version(COMPONENTS_FAMILY)
        )
    )
    text = _dump(doc)
    write_new(staging / COMPONENTS_FILE, text)
    return {"file": COMPONENTS_FILE, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _seal_text(digest):
    return f"{digest}  {RECIPE_FILE}\n"


def _publish(staging, slug_dir, doc):
    """Give the name `<N>` to the staging folder, trying `N+1` when the number already exists."""
    number = doc["version"]
    for _ in range(RENAME_ATTEMPTS):
        target = slug_dir / str(number)
        # lenient: os.path.lexists is lenient on every Python; the rename below raises on a locked folder
        if not os.path.lexists(target):
            doc = {**doc, "version": number, "ref": refs.recipe_ref(doc["owner"], doc["slug"], number)}
            validate_recipe(doc)
            text = _dump(doc)
            for name in FIXED_FILES:
                effects.unlink(staging / name, missing_ok=True)
            write_new(staging / RECIPE_FILE, text)
            write_new(staging / SEAL_FILE, _seal_text(hashlib.sha256(text.encode("utf-8")).hexdigest()))
            try:
                # Number already taken by another seal: the next one is tried, it is not an error.
                effects.rename(staging, target, fallback=(FileExistsError, errno.EEXIST, errno.ENOTEMPTY))
            except OSError:
                # lenient: os.path.lexists is lenient on every Python; the rename below raises on a locked folder
                if not os.path.lexists(target):
                    raise
            else:
                return target, doc
        number += 1
    raise _refused(
        "seal",
        "no_free_number",
        ValueError(f"Could not find a free number for the recipe {doc['slug']} after {RENAME_ATTEMPTS} attempts."),
    )


def _freeze_files(folder, warnings):
    """Make each file of the version read-only and then each folder (the deepest first), the one of the version
    last; a failure becomes a warning (the version is already published), one per path.

    Folders after the files and from the bottom up: closing a folder first would stop the traversal to what is inside.
    A path that already failed in the pass over the files (not even its kind can be seen) is not tried again in the
    one over the folders.
    """
    paths = sorted(folder.rglob("*"))
    failed = {path for path in paths if not _freeze(path, folder, warnings, READ_ONLY, strict_is_file)}
    for path in [*reversed(paths), folder]:
        if path not in failed:
            _freeze(path, folder, warnings, READ_ONLY_DIR, strict_is_dir)


def _freeze(path, folder, warnings, mode, is_kind):
    """`chmod` of `path` to `mode` if it is of the kind `is_kind` (file or folder, never a link); failure is a warning.

    Return `False` when it failed.
    """
    try:
        # lenient: link test; the strict test on the same line raises inside the try
        if not path.is_symlink() and is_kind(path):
            path.chmod(mode)
    except OSError:
        name = path.relative_to(folder).as_posix() if path != folder else "<version>"
        warnings.append(f"{name}: could not make it read-only.")
        return False
    return True


def _draft(project, slug, owner, parsed, extra):
    """`getbrolls-recipe.json` still without number, scenes, components or `files`; `extra` brings title and by."""
    declared = layout.info(project).doc or {}
    return versioning.stamp_schema(
        {
            "ref": refs.recipe_ref(owner, slug, 1),
            "owner": owner,
            "slug": slug,
            "version": 1,
            "title": extra["title"],
            "genero": parsed.meta["genero"],
            "aspecto": parsed.meta["aspecto"],
            "canvas": declared.get("canvas"),
            "fps": declared.get("fps"),
            "scenes": [],
            "tracks": [],
            "steps": dict.fromkeys(STEPS),
            "rules": None,
            "components": None,
            "identity": None,
            "style": None,
            "provenance": {
                "from": {"kind": PROVENANCE_KIND, "foreign": False},
                "project_id": existing_project_id(project),
                "sealed_at": now(),
                "getbrolls_version": __version__,
                "roteiro_sha256": hashlib.sha256(roteiro_path(project).read_bytes()).hexdigest(),
                "by": extra["by"],
            },
            "files": [],
            "licence": NOT_TRANSFERRED,
        },
        FAMILY,
        schemas.version(FAMILY),
    )


def _write_version(doc, rows):
    """Build the version in staging and publish it as `<N>` under `recipes/.lock`; return (folder, doc, items)."""
    root = recipes_root(doc["owner"])
    effects.mkdir(root, exist_ok=True)
    slug_dir = refuse_link(root / doc["slug"], client_root=root.parent)
    with runtime.exclusive_lock(root / LOCK, _BUSY, wait_s=LOCK_WAIT_S):
        effects.mkdir(slug_dir, exist_ok=True)
        refuse_link(slug_dir, client_root=root.parent)
        doc = {**doc, "version": next_version(doc["owner"], doc["slug"])}
        staging = slug_dir / f"{STAGING_PREFIX}{uuid.uuid4().hex[:8]}"
        effects.mkdir(staging)
        try:
            items = _stage_components(staging, rows)
            pointer = _write_components(staging, doc["owner"], items)
            files = sorted([COMPONENTS_FILE, *(item["file"] for item in items)])
            folder, doc = _publish(staging, slug_dir, {**doc, "components": pointer, "files": files})
        except BaseException:
            effects.rmtree(staging, ignore_errors=True)
            raise
    return folder, doc, items


# pylint: disable-next=too-many-locals  # one name per step of the seal
def seal_project(project, slug, *, client=None, title=None, by=None) -> dict:
    """Seal the script and the components of `project` into `recipes/<slug>/<N>/` of the client."""
    project = Path(project).expanduser().resolve()
    check_slug(slug)
    extra = {"title": _check_text(title, "--title"), "by": _check_text(by, "--by")}
    owner = _seal_owner(project, client)
    parsed = roteiro.parse(roteiro.load_text(project))
    warnings = []
    scenes, wanted = _scenes(project, parsed)
    rows = _collect(project, wanted, warnings)
    folder, doc, items = _write_version({**_draft(project, slug, owner, parsed, extra), "scenes": scenes}, rows)
    _freeze_files(folder, warnings)
    for warning in warnings:
        runtime.record_warning("RECIPE_FREEZE", warning)
    logs.event(
        _log,
        logging.INFO,
        "recipe_sealed",
        projeto_id=existing_project_id(project),
        version=doc["version"],
        scenes=len(doc["scenes"]),
        components=len(items),
        warnings=len(warnings),
    )
    count = f"{len(doc['scenes'])} scene(s), {len(items)} component(s)"
    use = _paths.cli_hint(
        "init",
        "--client",
        owner,
        "--recipe",
        f"{slug}@{doc['version']}",
        "--slug",
        "PROJECT_SLUG",
        "--tema",
        "TOPIC",
    )
    return {
        "ref": doc["ref"],
        "owner": owner,
        "version": doc["version"],
        "path": _shown(folder),
        "scenes": len(doc["scenes"]),
        "components": [{key: item[key] for key in ("kind", "name", "file", "sha256")} for item in items],
        "licences_transferred": False,
        "summary": {
            "line": (
                f"Sealed the recipe {doc['ref']} for the client {owner}: {count}, without script lines, licenses or "
                f"approvals. To use it: {use}."
            )
        },
    }


def _refuse_constant(token):
    raise ValueError(f"{token} is not a valid JSON number.")


def _read_json(path, label, family):
    """(doc, bytes, code, problem) of a JSON of the version, without following a link.

    The code of the problem is `unreadable` (not a regular file, too large, not JSON) or `schema` (JSON outside the
    schema or from another version). It only raises (`OSError`) when a folder of the path does not let the system
    look: that is an I/O error, not an absence.
    """
    if is_link(path) or not strict_is_file(path):  # a folder that cannot be read raises: it is not "absent"
        return None, None, "unreadable", f"{label} is not a regular file."
    try:
        if path.stat().st_size > RECIPE_MAX:
            return None, None, "unreadable", f"{label} is too large."
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8"), parse_constant=_refuse_constant)
        _validated(doc, family, label)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None, "unreadable", f"{label} is not readable JSON."
    except ValueError as exc:
        return None, None, "schema", str(exc)
    return doc, raw, None, None


def _seal_check(folder, raw):
    """`(state, problem)` of the seal of the version: `ok`, `missing`, `unreadable` or `mismatch`."""
    path = folder / SEAL_FILE
    unproven = f"it is not possible to prove that {RECIPE_FILE} is the sealed one."
    if is_link(path) or not strict_is_file(path):
        return "missing", f"{SEAL_FILE} does not exist (or is not a regular file): {unproven}"
    try:
        if path.stat().st_size > SEAL_MAX:
            raise ValueError
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError, ValueError):
        return "unreadable", f"{SEAL_FILE} is not readable: {unproven}"
    if text != _seal_text(hashlib.sha256(raw).hexdigest()):
        return "mismatch", f"{RECIPE_FILE} changed after it was sealed: its sha256 is not the one in {SEAL_FILE}."
    return "ok", None


def _identity_problems(doc, owner, slug, number):
    problems = []
    if doc["owner"] != owner:
        problems.append(f'{RECIPE_FILE} belongs to the client "{doc["owner"]}", not to "{owner}".')
    if doc["slug"] != slug:
        problems.append(f'{RECIPE_FILE} belongs to the recipe "{doc["slug"]}", not to "{slug}".')
    if doc["version"] != number:
        problems.append(f"{RECIPE_FILE} says version {doc['version']}, but the folder is {number}.")
    expected = refs.recipe_ref(owner, slug, number)
    if doc["ref"] != expected:
        problems.append(f"{RECIPE_FILE} has the ref {doc['ref']}, not {expected}.")
    return problems


def _components_problems(folder, doc):
    """(items used, files named, problems): the pointer of the recipe, the schema and the sha256 of each file.

    Every file named has its path and sha256 checked, whatever its kind. An item of a kind that this version does not
    know (`ENUM_UNKNOWN`) only stays out of the items used (and gives the warning): the seal covers the whole version,
    and the file still counts as named. The files named are `None` when `components.json` could not
    be read.
    """
    components, raw, _, problem = _read_json(folder / COMPONENTS_FILE, COMPONENTS_FILE, COMPONENTS_FAMILY)
    # `_read_json` returns `raw` and `components` together, or `problem`; the test for `None` is for pyright.
    if components is None or raw is None:
        return [], None, [problem or f"{COMPONENTS_FILE} is not readable JSON."]
    problems, used, listed = [], [], set()
    files = {_nfc(rel) for rel in doc["files"]}
    if hashlib.sha256(raw).hexdigest() != doc["components"]["sha256"]:
        problems.append(f"{COMPONENTS_FILE} changed: its sha256 is not the one in {RECIPE_FILE}.")
    if components["owner"] != doc["owner"]:
        problems.append(f'{COMPONENTS_FILE} belongs to the client "{components["owner"]}", not to "{doc["owner"]}".')
    for item in components["items"]:
        rel = _nfc(item["file"])
        if rel in listed:
            problems.append(f"{rel} appears twice in {COMPONENTS_FILE}.")
            continue
        listed.add(rel)
        if open_enums.known("component_kind", item["kind"], assets.ASSET_KINDS):
            used.append(item)
        if rel not in files:
            problems.append(f"{rel} is not in the files list of {RECIPE_FILE}.")
        try:
            path = component_path(folder, rel, item["kind"])
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if sha256_file(path) != item["sha256"]:
            problems.append(f"{rel} changed: its sha256 is not the one in {COMPONENTS_FILE}.")
    return used, listed, problems


def _raise(exc):
    """`onerror` of `os.walk`: a folder that does not open is an I/O error (the default is to skip it in silence).

    Except the one that disappeared in the middle of the scan (`ENOENT`, `ENOTDIR`): that is a race, not an I/O error,
    and what was in it shows up as "is in files but does not exist in the recipe".
    """
    if exc.errno not in (errno.ENOENT, errno.ENOTDIR):
        raise exc


def _listed_folders(listed):
    """The folders on the way to the files of `files` (`assets`, `assets/<kind>`): the only ones a version may have."""
    return {"/".join(rel.split("/")[:end]) for rel in listed for end in range(1, rel.count("/") + 1)}


def _tree_problems(folder, doc, component_files):
    """(problems, warnings) of what the version has beyond or short of `files`: file, folder, link, a listed one that
    is missing or extra. The paths are compared in NFC on both sides.

    `component_files` are the files that `components.json` names (`None` when it could not be read: then
    there is no way to say which listed files are components). System clutter (`_clutter`) is a warning.
    """
    problems, warnings, seen, taken = [], [], set(), set()
    listed = {_nfc(rel) for rel in doc["files"]}
    wanted = _listed_folders(listed)
    for current, dirs, names in os.walk(folder, onerror=_raise):
        for name in [*dirs, *names]:
            path = Path(current) / name
            rel = _nfc(path.relative_to(folder).as_posix())
            if rel in taken:
                problems.append(f"two names are equal in NFC: {rel}")
                continue
            taken.add(rel)
            if is_link(path):
                seen.add(rel)
                problems.append(f"{rel} is a link inside the recipe.")
            elif name in dirs:
                if rel not in wanted:
                    problems.append(f"{rel} is an extra folder, which {RECIPE_FILE} does not list.")
            else:
                seen.add(rel)
                if _clutter(rel, listed):
                    warnings.append(f"{rel} is system clutter; the recipe ignores it.")
                else:
                    problems += _file_problem(rel, listed, component_files)
        dirs[:] = [d for d in dirs if not is_link(Path(current) / d)]
    problems += [f"{rel} is in files but does not exist in the recipe." for rel in sorted(listed - seen)]
    return problems, warnings


def _clutter(rel, listed):
    """Is `rel` clutter that macOS drops in a folder: a `.DS_Store`, or the `._<name>` (AppleDouble) of a version file?

    It is never opened and never goes into the sha256; any other extra item is still a problem.
    """
    folder, name = posixpath.split(rel)
    if rel in listed or rel in FIXED_FILES:
        return False
    owner = posixpath.join(folder, name.removeprefix(APPLEDOUBLE))
    return name == DS_STORE or (name.startswith(APPLEDOUBLE) and (owner in listed or owner in FIXED_FILES))


def _file_problem(rel, listed, component_files):
    """The problems of a file of the version: not listed, or listed but neither `components.json` nor a component."""
    if rel not in listed:
        return [] if rel in FIXED_FILES else [f"{rel} is an extra file, which {RECIPE_FILE} does not list."]
    if rel == COMPONENTS_FILE or component_files is None or rel in component_files:
        return []
    return [f"{rel} is in files but is neither {COMPONENTS_FILE} nor a component."]


def _doc_problems(folder, doc, identity):
    """(components used, problems, warnings) of a `getbrolls-recipe.json` read: identity, components, tree."""
    items, cited, problems = _components_problems(folder, doc)
    tree, warnings = _tree_problems(folder, doc, cited)
    return items, _identity_problems(doc, *identity) + problems + tree, warnings


def _seal_problems(folder, raw, number):
    """The problems of the seal of the version (none, or one), recording the result in the log."""
    state, sealed = _seal_check(folder, raw)
    logs.event(
        _log,
        logging.INFO if state == "ok" else logging.WARNING,
        "recipe_seal",
        result=state,
        version=number,
        sha256=hashlib.sha256(raw).hexdigest()[:12],
    )
    return [sealed] if sealed else []


def show(ref, owner=None) -> dict:
    """The version of the recipe, with its integrity checked file by file.

    `ref` is `<owner>.<slug>[@N]`, `<slug>[@N]` with `owner`, or the canonical ref; without `@N`, the last version.
    """
    owner, slug, number = resolve_ref(ref, owner)
    folder = recipe_dir(owner, slug, number)
    for path in (folder.parent, folder):
        # `folder` is `<client>/recipes/<slug>/<N>`.
        refuse_link(path, client_root=folder.parent.parent.parent)
    canonical = refs.recipe_ref(owner, slug, number)
    if not strict_is_dir(folder):
        raise _refused("show", "not_found", ValueError(f"The client {owner} does not have the recipe {canonical}."))
    doc, raw, _, problem = _read_json(folder / RECIPE_FILE, RECIPE_FILE, FAMILY)
    problems = [problem] if problem else []
    if raw is not None:
        problems += _seal_problems(folder, raw, number)
    items, warnings = [], []
    if doc is not None:
        items, found, warnings = _doc_problems(folder, doc, (owner, slug, number))
        problems += found
    for warning in warnings:
        runtime.record_warning("RECIPE_CLUTTER", warning)
    logs.event(
        _log,
        logging.INFO if not problems else logging.WARNING,
        "recipe_check",
        version=number,
        intact=not problems,
        problems=len(problems),
        warnings=len(warnings),
        components=len(items) if doc else None,
    )
    return {
        "ref": canonical,
        "owner": owner,
        "path": _shown(folder),
        "recipe": doc,
        "components": items,
        "recipe_sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
        "intact": not problems,
        "problems": problems,
        "warnings": warnings,
    }


def _client_rows(owner):
    """(rows, problems) of the client's versions; each problem is `(text, code)`.

    What cannot be read becomes a problem, it never brings down the list: a locked folder (`io_error`), a recipe that
    is a link (`link`) and a client folder that is broken or unavailable (`unavailable`).
    """
    try:
        root = recipes_root(owner)
    except ValueError as exc:
        return [], [(labels.text(exc), "unavailable")]
    except OSError as exc:  # the client folder itself is locked: `client list` shows it as a problem row too
        return [], [(f"The folder of the client {owner} could not be read: {labels.reason(exc)}.", "io_error")]
    try:
        slug_dirs = sorted(root.iterdir()) if strict_is_dir(root) else []
    except OSError as exc:
        return [], [(f"The folder {clients.RECIPES} could not be read: {labels.reason(exc)}.", "io_error")]
    rows, problems = [], []
    for slug_dir in slug_dirs:
        name = slug_dir.name
        if name.startswith(".") or not _valid_slug(name):
            continue
        if is_link(slug_dir):
            problems.append((f'The recipe "{name}" is a link; getbrolls does not read recipes through links.', "link"))
            continue
        try:
            if not strict_is_dir(slug_dir):
                continue
            numbers = _versions(slug_dir)
            linked = _link_rows(owner, name, slug_dir)
        except OSError as exc:  # one locked recipe is a labelled problem of its own, not the end of the list
            problems.append((f'The recipe "{name}" could not be read: {labels.reason(exc)}.', "io_error"))
            continue
        rows += [_version_row(owner, name, slug_dir, number) for number in numbers]
        rows += linked
    return rows, problems


def _valid_slug(name):
    try:
        check_slug(name)
    except ValueError:
        return False
    return True


def _link_rows(owner, name, slug_dir):
    """The `list` rows of the versions of `slug_dir` that are a link: no title, with the problem `link`."""
    return [
        {
            "owner": owner,
            "slug": name,
            "version": int(entry.name),
            "ref": refs.recipe_ref(owner, name, int(entry.name)),
            "title": None,
            "problem": "The version folder is a link; getbrolls does not read recipes through links.",
            "problem_code": "link",
        }
        for entry in slug_dir.iterdir()
        if _is_version_name(entry.name) and is_link(entry)
    ]


def _version_row(owner, name, slug_dir, number):
    """The `list` row of a version: title and the problem (text and code) of reading `getbrolls-recipe.json`."""
    try:
        doc, _, code, problem = _read_json(slug_dir / str(number) / RECIPE_FILE, RECIPE_FILE, FAMILY)
    except OSError as exc:  # one locked version is a labelled problem of its own, not the end of the list
        doc, code, problem = None, "io_error", f"{RECIPE_FILE} could not be read: {labels.reason(exc)}."
    return {
        "owner": owner,
        "slug": name,
        "version": number,
        "ref": refs.recipe_ref(owner, name, number),
        "title": doc.get("title") if doc else None,
        "problem": problem,
        "problem_code": code,
    }


def list_recipes() -> dict:
    """All the recipe versions of the registered clients, without a rehash (order: client, slug, version).

    `show` is the one that checks the integrity of a version.
    """
    rows, broken = [], []
    for entry in clients.load_registry()["clients"]:
        found, problems = _client_rows(entry["slug"])
        rows.extend(found)
        for code in dict.fromkeys(code for _, code in problems):  # one entry per kind of problem, in order
            text = " ".join(problem for problem, kind in problems if kind == code)
            broken.append({"owner": entry["slug"], "problem": text, "problem_code": code})
    rows.sort(key=lambda row: (row["owner"], row["slug"], row["version"]))
    return {"recipes": rows, "clients_with_problems": broken}


# -- CLI ----------------------------------------------------------------------


def run(args):
    """`recipe --action list|show [--ref R]` (both only read)."""
    if args.action == "list":
        return list_recipes()
    if not getattr(args, "ref", None):
        raise UsageError("--ref is required in recipe --action show.")
    return show(args.ref)
