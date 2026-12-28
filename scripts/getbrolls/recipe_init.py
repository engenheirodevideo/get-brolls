"""`init --recipe`: a new project from a version of a client's recipe, with the `recipe.lock.json`.

The project gets `project.json` (client, canonical ref of the recipe, frame size and fps), a draft
`ROTEIRO.md` with one scene per scene of the recipe, the layout 1 folders, the `RULES.md` in the format of the
script (when it is missing) and the components. What the client folder already has (same name, same sha256)
stays there, in the `client` tier; the rest is copied to `assets/<kind>/` of the project, in the `project`
tier, always without a license. The lock keeps the ref, the sha256 of `getbrolls-recipe.json` and, per item,
the kind, name, tier, path relative to the tier and sha256: `status` and `export` warn `RECIPE_LOCK_DRIFT`
when the item found today does not match. Size and mtime are only a cache: when they match the file, the
sha256 is not computed again.
"""

import contextlib
import json
import logging
import unicodedata
from pathlib import Path

from . import (
    assets,
    clients,
    effects,
    labels,
    layout,
    logs,
    open_enums,
    recipes,
    refs,
    renamed,
    roteiro,
    runtime,
    versioning,
)
from ._paths import strict_exists, strict_lexists
from .models import now
from .roteiro_frontmatter import fold
from .sdk import schemas
from .sdk.files import is_link
from .sdk.jsonschema import errors

_log = logs.get("recipe_init")

LOCK_FILE = "recipe.lock.json"
LOCK_FAMILY = "recipe_lock"
# The old lock: it is not read; `migrate --project` converts it.
OLD_LOCK_FILE = "template.lock.json"
LOCK_MAX = 4 * 1024 * 1024
# Tiers that `init` writes today; an unknown tier in the lock is an open enum (`ENUM_UNKNOWN`).
TIERS = ("project", "client")


def _refused(reason, exc, **fields):
    """Record the refusal (`recipe_refused`, action `init`) and return `exc` to raise."""
    return logs.refusal(_log, "recipe_refused", exc, action="init", reason=reason, **fields)


def _frontmatter_value(text, flag):
    value = unicodedata.normalize("NFC", text).strip() if isinstance(text, str) else ""
    if not value or any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError(f"Give {flag} on a single line.")
    return value.replace('"', '\\"')


def roteiro_text(doc, owner, tema):
    """The new `ROTEIRO.md` of the recipe: frontmatter with topic and client, one scene per scene of the recipe."""
    if doc["genero"] not in roteiro.GENRES:
        raise _refused(
            "genre_unknown",
            ValueError(f'The recipe is of the genre "{doc["genero"]}", which this version does not know.'),
        )
    head = [
        "---", "type: roteiro", f"genero: {doc['genero']}", f'aspecto: "{doc["aspecto"]}"',
        f'tema: "{_frontmatter_value(tema, "--tema")}"', f"cliente: {owner}", "legenda: true", "status: draft",
        "---", "",
    ]  # fmt: skip
    body = []
    for scene in doc["scenes"]:
        lines = [scene["title"], scene["layout"], *scene["layers"]]
        if any(unicodedata.category(char) == "Cc" for line in lines for char in line):
            raise _refused(
                "control_char",
                ValueError(
                    f"The scene {scene['id']} of the recipe has a control character; the recipe cannot be used."
                ),
            )
        body += [f"## {scene['title']}", scene["layout"], *scene["layers"], recipes.SPEECH_PLACEHOLDER, ""]
    return "\n".join(head + body)


def _checked_roteiro(doc, text):
    """The generated script reads back with the same scenes; otherwise the recipe cannot be used."""
    try:
        parsed = roteiro.parse(text, plugins=frozenset())
    except roteiro.RoteiroError as exc:
        raise _refused(
            "roteiro_invalid", ValueError(f"The script made from the recipe did not pass check: {exc}")
        ) from None
    scenes = [
        (s.title, roteiro.directive_text(s.layout), [roteiro.directive_text(x) for x in s.layers])
        for s in parsed.scenes
    ]
    wanted = [(scene["title"], scene["layout"], scene["layers"]) for scene in doc["scenes"]]
    if scenes != wanted:
        raise _refused(
            "scenes_differ",
            ValueError(
                "The scenes of the recipe do not become the same scenes in the script; the recipe cannot be used."
            ),
        )
    return parsed


def _client_match(owner, spec, item):
    """The only file of the client folder with the name of the component, or `None`."""
    folder = assets.client_components(owner, spec)
    if folder is None:
        return None
    matches = assets.component_entries(folder, spec).get(fold(unicodedata.normalize("NFC", item["name"])), [])
    # lenient: matches were just stat'ed by strict_is_file in component_entries
    if len(matches) != 1 or is_link(matches[0]) or not matches[0].is_file():
        return None
    return matches[0]


def _install(project, folder, owner, items, created):
    """Items of the lock: what the client has stays there (`client` tier); the rest is copied without a license.

    `items` are the ones of the `components.json` that `show` has just checked; the path of each file is
    checked again (`recipes.component_path`), and so is the sha256 of the copied bytes. The copy is always
    file by file (`copy_hashed`, only what the list names): never the version folder, which would bring
    the read-only mode and the junk files of the system into the project. A kind that this version does
    not know is left out, with `ENUM_UNKNOWN`.
    """
    installed, warnings = [], []
    for item in items:
        if not open_enums.known("component_kind", item["kind"], assets.ASSET_KINDS):
            continue
        spec = assets.ASSET_KINDS[item["kind"]]
        source = recipes.component_path(folder, item["file"], item["kind"])
        placed = _client_match(owner, spec, item)
        if placed is not None and recipes.sha256_file(placed) == item["sha256"]:
            tier, path = "client", f"{spec.folder}/{placed.name}"
        else:
            tier, path = "project", f"{spec.folder}/{source.name}"
            target = project.joinpath(*path.split("/"))
            recipes.refuse_link(target.parent, project=project)
            recipes.copy_hashed(source, target, expected=item["sha256"], project=project)
            created.append(target)
            placed = target
            if spec.licensed:
                warnings.append(
                    f"{path}: the recipe does not transfer the license; write {source.stem}{assets.LICENSE_SUFFIX} "
                    "before you use it."
                )
        seen = placed.stat()
        installed.append(
            {
                "kind": item["kind"],
                "name": item["name"],
                "tier": tier,
                "path": path,
                "sha256": item["sha256"],
                # Cache for `status`: a size and an mtime equal to these skip the sha256 of the file.
                "size": seen.st_size,
                "mtime_ns": seen.st_mtime_ns,
            }
        )
    return installed, warnings


def validate_lock(doc, label=LOCK_FILE):
    """Check `doc` against the published schema of `recipe.lock.json`; `ValueError` otherwise."""
    if not isinstance(doc, dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            f"{label} must be a JSON object."
        )
    versioning.read_schema(doc, LOCK_FAMILY, schemas.version(LOCK_FAMILY), label=label)
    problems = errors(doc, schemas.load(LOCK_FAMILY))
    if problems:
        raise ValueError(f"{label} does not match the schema: " + "; ".join(problems[:5]))
    return doc


def _undo(created):
    for path in reversed(created):
        with contextlib.suppress(OSError):
            # lenient: rollback cleanup; must not mask the original error
            if path.is_dir() and not is_link(path):
                effects.rmdir(path)
            else:
                effects.unlink(path)


# pylint: disable-next=too-many-arguments  # the options of init --recipe
def plan_instance(project, ref, client, tema, *, canvas=None, fps=None, typed=None) -> dict:  # noqa: PLR0913 - options
    """Everything that `init --recipe` checks before it creates anything; returns the plan for `write_instance`.

    It refuses an existing project, a working folder that is a link, a recipe that is not intact (including a
    `getbrolls-recipe.json` that does not match the seal) and a topic or scenes that cannot become a valid
    script, without creating even the project folder.
    """
    project = Path(project).expanduser().resolve()
    # without a typed `--project`, the folder by its label: never the path on this machine
    layout.refuse_existing(
        project, typed or labels.shown(project, project=project), _refused, files_kept=("ROTEIRO.md", LOCK_FILE)
    )
    layout.refuse_linked_folders(project)
    clients.check_slug(client)
    shown = recipes.show(ref, owner=client)
    if not shown["intact"]:
        raise _refused(
            "not_intact",
            ValueError(
                f"The recipe {shown['ref']} of the client {client} is not intact: "
                + " ".join(f"{problem.rstrip('.')}." for problem in shown["problems"][:5])
            ),
            problems=len(shown["problems"]),
        )
    doc = shown["recipe"]
    text = roteiro_text(doc, client, tema)
    _checked_roteiro(doc, text)
    project_doc = layout.new_project_doc(
        client=client,
        recipe=shown["ref"],
        canvas=canvas if canvas is not None else doc["canvas"],
        fps=fps if fps is not None else doc["fps"],
    )
    return {
        "project": project,
        "shown": shown,
        "folder": recipes.recipe_dir(client, doc["slug"], doc["version"]),
        "roteiro": text,
        "project_doc": project_doc,
    }


def _format(doc):
    return roteiro.ASPECT_TO_FORMAT[doc["aspecto"]]


def _write_lock(project, shown, installed):
    """Write the `recipe.lock.json` of the instance (validated) and return its path."""
    lock = {
        "recipe": shown["ref"],
        "recipe_sha256": shown["recipe_sha256"],
        "applied": now(),
        "items": installed,
        "style": None,
    }
    text = json.dumps(
        validate_lock(versioning.stamp_schema(lock, LOCK_FAMILY, schemas.version(LOCK_FAMILY))),
        ensure_ascii=False,
        indent=2,
    )
    recipes.write_new(project / LOCK_FILE, text + "\n")
    return project / LOCK_FILE


def _result(plan, installed, folders, seeded, typed):
    """The result of `init --recipe`: what was created and the next step (`typed`: the `--project` as typed)."""
    from . import guidance  # late import: guidance pulls in the rest of the CLI

    project, shown, project_doc = plan["project"], plan["shown"], plan["project_doc"]
    return {
        "project": str(project),
        "id": project_doc["id"],
        "layout": project_doc["layout"],
        "client": shown["owner"],
        "recipe": shown["ref"],
        "folders": folders,
        "items": installed,
        "summary": {
            "line": (
                f"Created the project from the recipe {shown['ref']} of the client {shown['owner']}: ROTEIRO.md with "
                f"{len(shown['recipe']['scenes'])} scene(s) to fill in, {LOCK_FILE} and project.json. Licenses and "
                "approvals do not come from the recipe. Next step: fill in ROTEIRO.md and run "
                "roteiro --action check."
                + (f' Created RULES.md in "{_format(shown["recipe"])}", the format of the script.' if seeded else "")
            ),
            "do": guidance.roteiro_check_step(typed or project),
        },
        "rules": labels.shown(seeded, project=project) if seeded else None,
    }


def write_instance(plan, *, typed=None) -> dict:
    """Write the plan of `plan_instance`; undo what was written when something fails midway.

    `typed` is the `--project` as the person typed it: the suggested command repeats it that way (without it,
    the project folder).
    """
    from . import rules  # late import: rules pulls in brief/queue

    project, shown = plan["project"], plan["shown"]
    created = [] if strict_exists(project) else [project]
    effects.mkdir(project, parents=True, exist_ok=True)
    try:
        folders = _make_folders(project, created)
        recipes.write_new(project / "ROTEIRO.md", plan["roteiro"])
        created.append(project / "ROTEIRO.md")
        seeded = rules.seed_project_rules(project, _format(shown["recipe"]))
        if seeded:
            created.append(seeded)
        installed, warnings = _install(project, plan["folder"], shown["owner"], shown["components"], created)
        created.append(_write_lock(project, shown, installed))
        layout.write_project(project, plan["project_doc"])
    except BaseException:
        _undo(created)
        raise
    for warning in warnings:
        runtime.record_warning("LICENCE_NOT_TRANSFERRED", warning)
    return _result(plan, installed, folders, seeded, typed)


def log_applied(plan, result):
    """`recipe_applied` (INFO): what `init --recipe` created, in ids and counts.

    The caller (`init`) turns on the project log first, because the project only has `brolls/` when
    the write ends; that is why the event does not come out of `write_instance`.
    """
    doc = plan["shown"]["recipe"]
    items = result["items"]
    logs.event(
        _log,
        logging.INFO,
        "recipe_applied",
        projeto_id=result["id"],
        version=doc["version"],
        scenes=len(doc["scenes"]),
        items=len(items),
        copied=sum(1 for row in items if row["tier"] == "project"),
        rules_seeded=result["rules"] is not None,
    )


def _make_folders(project, created):
    for name in layout.PROJECT_FOLDERS:
        path = project
        for part in name.split("/"):
            path = path / part
            recipes.refuse_link(path, project=project)
            if not strict_exists(path):
                effects.mkdir(path)
                created.append(path)
    return list(layout.PROJECT_FOLDERS)


def _refuse_constant(token):
    raise ValueError(f"{token} is not a valid JSON number.")


def lock_warnings(project) -> list:
    """Warnings of a project with `recipe.lock.json`: an item missing or with another sha256, an unreadable lock.

    Never raises; a project without a lock has no warning. The old `template.lock.json` becomes
    `OLD_SHAPE` with what to delete by hand.
    """
    root = Path(project).expanduser().resolve()
    path = root / LOCK_FILE
    try:
        if strict_lexists(root / OLD_LOCK_FILE):
            renamed.old_shape(
                f"{OLD_LOCK_FILE} of the project",
                (
                    f"Delete {OLD_LOCK_FILE}; the link to a recipe is {LOCK_FILE}, "
                    "which init --recipe writes in a new project."
                ),
            )
        if not strict_lexists(path):
            return []
        if is_link(path) or path.stat().st_size > LOCK_MAX:
            raise ValueError("not a regular file")
        lock = validate_lock(json.loads(path.read_text(encoding="utf-8"), parse_constant=_refuse_constant))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        # The text of an `OSError` has the absolute path of the file: only the reason goes into the warning.
        why = (labels.reason(exc) if isinstance(exc, OSError) else str(exc)).rstrip(".")
        what = f"could not be read ({why})" if isinstance(exc, OSError) else f"is not readable ({why})"
        return [labels.text(f"{LOCK_FILE} {what}; the components of the recipe cannot be checked.")]
    out = []
    found = layout.info(project)
    declared = found.doc or {}
    owner = refs.recipe_parts(lock["recipe"])[0]
    if (declared.get("client"), declared.get("recipe")) != (owner, lock["recipe"]):
        out.append(f"{LOCK_FILE} belongs to the recipe {lock['recipe']}, not to the one in project.json.")
    if found.problem:
        # Without the client of project.json the `client` tier does not resolve: every item would be false drift.
        return out
    for item in lock["items"]:
        warning = _item_warning(project, root, lock["recipe"], item)
        if warning:
            out.append(warning)
    return out


def _item_warning(project, root, recipe, item):
    """The warning of a lock item, or `None` when it is still the one in the lock (unknown kind or tier: skipped)."""
    if not (
        open_enums.known("component_kind", item["kind"], assets.ASSET_KINDS)
        and open_enums.known("tier", item["tier"], TIERS)
    ):
        return None
    label = f'{item["kind"]} "{item["name"]}"'
    try:
        return _item_state(project, root, recipe, item, label)
    except OSError as exc:  # a folder the system will not open is not a missing file
        return labels.text(f"{label} of the recipe {recipe} could not be read ({labels.reason(exc)}).")


def _item_state(project, root, recipe, item, label):
    """`_item_warning` of a known item; the `OSError` of a folder that does not open goes up to the caller."""
    if item["tier"] == "project" and not strict_lexists(root.joinpath(*item["path"].split("/"))):
        # The copy made by init is gone: another file with the same name found elsewhere is not "changed".
        return f"{label} of the recipe {recipe} disappeared from {item['path']} after init."
    try:
        found = assets.resolve(project, item["kind"], item["name"])
    except ValueError as exc:
        return labels.text(f"{label} of the recipe: {exc}")
    if found["status"] != "found":
        return f"{label} of the recipe {recipe} disappeared after init."
    if not _same_component(Path(found["path"]), item):
        return f"{label} changed after init: its sha256 is not the one in {LOCK_FILE} ({recipe})."
    return None


def _same_component(path, item):
    """Whether the file is still the one in the lock: the same size and mtime skip the sha256 (cache for `status`)."""
    try:
        seen = path.stat()
    # lenient: cache probe: a component it cannot stat skips the size cache, the sha256 decides
    except OSError:
        return False
    if (seen.st_size, seen.st_mtime_ns) == (item.get("size"), item.get("mtime_ns")):
        return True
    return recipes.sha256_file(path) == item["sha256"]


def record_lock_warnings(project):
    """`lock_warnings` as `RECIPE_LOCK_DRIFT` warnings of the command in progress."""
    for warning in lock_warnings(project):
        runtime.record_warning("RECIPE_LOCK_DRIFT", warning)
