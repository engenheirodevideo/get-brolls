"""Project layout: `project.json`, the version of the layout and the identity of the project.

The project layout lives here, never in `_paths` (which is only the installation).

- **Layout 0**: project without `project.json`. It is inferred from the absence of the file and
  is never written; everything stays under `brolls/` as always.
- **Layout 1**: project with `project.json` (`schema` `getbrolls.project/1`), which
  declares `layout: 1`, the id of the project and, when there are any, client, recipe, frame size and fps.

The `id` of `project.json` is the same `project_id` as in `brolls/manifest.json`: a project
has only one identity, and whoever reads it prefers the one in `project.json`.
"""

import fnmatch
import hashlib
import json
import math
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import effects, labels, logs, renamed, versioning
from ._paths import plain_name, strict_exists, strict_is_dir, strict_is_file, strict_lexists
from .models import now
from .roteiro_frontmatter import SLUG_MAX, SLUG_RE
from .sdk import files, schemas
from .sdk.jsonschema import errors

_log = logs.get("layout")

# Folders of `assets/`, frozen in Portuguese: each one is the folder of one kind of
# component (`assets.ASSET_KINDS`), except `outros`, which is only a folder and is never resolved.
ASSET_FOLDERS = ("marca", "lettering", "sfx", "musica", "imagem", "composicao", "outros")
# Working folders that `init` creates in a layout 1 project.
PROJECT_FOLDERS = ("aroll", *(f"assets/{name}" for name in ASSET_FOLDERS), "broll", "analysis")
PROJECT_FILE = "project.json"
PROJECT_FAMILY = "project"
_CANVAS = re.compile(r"([0-9]+)x([0-9]+)")
_FPS = re.compile(r"([0-9]+)(?:/([0-9]+))?")


@dataclass(frozen=True)
class Layout:
    """Layout of a project: `version` 0 or 1, where it came from and, when possible, the document.

    `source` is `"project.json"` (read and valid) or `"inferred"` (no file, or a file
    that could not be used: then `problem` gives the reason and `version` stays 0).
    """

    version: int
    source: str
    doc: dict | None
    problem: str | None


def _refused(action, reason, exc, **fields):
    """Record the refusal (`layout_refused`: action, reason and `error_code`) and return `exc` to raise."""
    return logs.refusal(_log, "layout_refused", exc, action=action, reason=reason, **fields)


class TemplateKeyError(ValueError):
    """`project.json` with the old key `"template"` and no way to read it.

    `found` and `fix` are what the `OLD_SHAPE` warning says (`info` gives it to every reader); the message is the
    same text for whoever refuses. The fix is a manual step: `migrate` does not convert this file.
    """

    def __init__(self, *, recipe_key, recipe_set):
        self.found = f'{PROJECT_FILE} ("template" key)'
        if recipe_set:
            self.fix = 'Delete the "template" key: the project already has "recipe".'
        elif recipe_key:
            self.fix = (
                'Delete the "template" key ("recipe" is null: the project stays without a recipe), or write the recipe '
                'in "recipe" in the form cat:getbrolls/recipe/<owner>.<slug>@<N> and delete "template".'
            )
        else:
            self.fix = (
                'Fix it by hand: replace "template" with "recipe" and write the recipe in the form '
                "cat:getbrolls/recipe/<owner>.<slug>@<N>, or delete the key (the project stays without a recipe)."
            )
        super().__init__(f'{PROJECT_FILE} has the "template" key, from the old shape, and is not read. ' + self.fix)


def _without_null_template(doc):
    """`(doc, True)` when `doc` only has the `"template": null` of the old shape.

    With no data at all, it becomes the `"recipe": null` of today's format; with a value, or next to `"recipe"`, the
    document goes on as it came and `validate_project` refuses it.
    """
    if isinstance(doc, dict) and "template" in doc and doc["template"] is None and "recipe" not in doc:
        return {**{k: v for k, v in doc.items() if k != "template"}, "recipe": None}, True
    return doc, False


def _refuse_constant(token):
    raise ValueError(f"{PROJECT_FILE} is not compatible: {token} is not a valid JSON number.")


def _positive_int(value, where):
    # `type(...) is int`: `True`, `30.0` and NaN never pass as a whole number.
    if type(value) is not int or value < 1:
        raise ValueError(
            f"{PROJECT_FILE} is not compatible: {where} must be a whole number of 1 or more (got {value!r})."
        )


def _check_pair(doc, field, keys):
    value = doc.get(field)
    if value is None:
        return
    if not isinstance(value, dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            f"{PROJECT_FILE} is not compatible: {field} must be an object or null."
        )
    for key in keys:
        found = value.get(key)
        if isinstance(found, float) and not math.isfinite(found):
            raise ValueError(f"{PROJECT_FILE} is not compatible: {field}.{key} is not a finite number.")
        _positive_int(found, f"{field}.{key}")


def validate_project(doc):
    """Check `doc` against the published schema and the rules that the schema does not express.

    Return `doc` itself; `ValueError` with the reason when it cannot be used.
    """
    if not isinstance(doc, dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            f"{PROJECT_FILE} is not compatible: it must be a JSON object."
        )
    versioning.read_schema(doc, PROJECT_FAMILY, schemas.version(PROJECT_FAMILY), label=PROJECT_FILE)
    if "template" in doc:
        raise TemplateKeyError(recipe_key="recipe" in doc, recipe_set=doc.get("recipe") is not None)
    _check_pair(doc, "canvas", ("width", "height"))
    _check_pair(doc, "fps", ("num", "den"))
    problems = errors(doc, schemas.load(PROJECT_FAMILY))
    if problems:
        raise ValueError(f"{PROJECT_FILE} does not match the schema: " + "; ".join(problems[:5]))
    ident = doc["id"]
    try:
        canonical = str(uuid.UUID(ident))
    except ValueError:
        canonical = None
    if canonical != ident:
        raise ValueError(f"{PROJECT_FILE} is not compatible: id must be a uuid in lowercase.")
    return doc


def _path(project):
    return Path(project).expanduser().resolve() / PROJECT_FILE


def load_project(project):
    """The validated `project.json`, or `None` without a file; `ValueError` when it cannot be used."""
    path = _path(project)
    if files.is_link(path):
        raise ValueError(f"{PROJECT_FILE} is a link; the project file must be a regular file.")
    if not strict_exists(path):
        return None
    try:
        text = path.read_text(encoding="utf-8-sig")  # with or without the BOM of a Windows editor
    except UnicodeDecodeError:
        raise ValueError(f"{PROJECT_FILE} is not in UTF-8.") from None
    try:
        doc = json.loads(text, parse_constant=_refuse_constant)
    except json.JSONDecodeError:
        raise ValueError(f"{PROJECT_FILE} is not valid JSON. Keep the file and restore a valid copy.") from None
    doc, leftover = _without_null_template(doc)
    validated = validate_project(doc)
    if leftover:
        renamed.old_shape(
            f'{PROJECT_FILE} (empty "template" key)',
            'Delete the "template" key from project.json: it is empty and does nothing.',
            where=str(path.parent),
            text=(
                f'{PROJECT_FILE} has an empty "template" key, left over from an earlier format; the project is read '
                'and the key is ignored. Delete the "template" key from project.json.'
            ),
        )
    return validated


def info(project):
    """`Layout` of the project; it never raises (a bad file becomes version 0 with `problem`)."""
    try:
        doc = load_project(project)
    except TemplateKeyError as exc:
        # Every reader of the layout goes through here: none lets the project fall back to layout 0 in silence.
        _report_template_key(exc, project)
        return Layout(0, "inferred", None, labels.reason(exc))
    except (OSError, ValueError) as exc:
        return Layout(
            0,
            "inferred",
            None,
            labels.reason(exc) if isinstance(exc, ValueError) else f"{PROJECT_FILE}: {labels.reason(exc)}",
        )
    if doc is None:
        return Layout(0, "inferred", None, None)
    return Layout(doc["layout"], PROJECT_FILE, doc, None)


def _report_template_key(exc, project):
    renamed.old_shape(exc.found, exc.fix, where=str(_path(project).parent))


def surface(project, *, strict):
    """Read the `project.json` of `project` to give the `OLD_SHAPE` warning to the current command (once per project).

    A caller that only wants the warning (`strict=False`) never gets an error; with `strict=True`, a `project.json`
    that the system does not let it open raises the `OSError` (the command exits with `IO_ERROR`, never as a project
    without components). Invalid content does not raise here: each command refuses it, or `status` shows it, in its
    own way.
    """
    try:
        load_project(project)
    except TemplateKeyError as exc:
        _report_template_key(exc, project)
    except OSError:
        if strict:
            raise
    except ValueError:
        pass


def project_id(project):
    """The `id` of `project.json`, or `None` without a file; `ValueError` when the file is not valid."""
    doc = load_project(project)
    return None if doc is None else doc["id"]


def write_project(project, doc):
    """Validate and write `project.json` in one go; refuse to overwrite one that already exists."""
    validate_project(doc)
    path = _path(project)
    if strict_exists(path) or files.is_link(path):
        raise _refused(
            "write",
            "project_json_exists",
            ValueError(f"{PROJECT_FILE} already exists in this project; nothing was overwritten."),
        )
    _write_new(path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return path


def refuse_existing(project, typed, refuse, *, files_kept=()):
    """Refuse to create a project where something already exists; `typed` is the folder as typed in `--project`.

    `refuse(reason, error)` records the refusal of the command and returns the error; `files_kept` are files that
    `init --recipe` does not overwrite either. A broken link counts as something that exists.
    """
    if strict_lexists(project) and not strict_is_dir(project):
        raise refuse(
            "not_a_folder", ValueError(f"{typed} exists and is not a folder; choose another folder for the project.")
        )
    if strict_lexists(project / PROJECT_FILE):
        raise refuse(
            "project_exists", ValueError(f"{PROJECT_FILE} already exists in {typed}; this project was already created.")
        )
    if strict_lexists(project / "brolls" / "manifest.json"):
        then = (
            "init --recipe only creates new projects." if files_kept else renamed.adopt_hint("--project", str(project))
        )
        raise refuse(
            "manifest_exists",
            ValueError(f"{typed} is already a getbrolls project (it has brolls/manifest.json). {then}"),
        )
    for name in files_kept:
        if strict_lexists(project / name):
            raise refuse(
                "file_exists",
                ValueError(f"{name} already exists in {typed}; init --recipe does not overwrite anything."),
            )


def refuse_linked_folders(project):
    """`ValueError` when a working folder of layout 1 (or a part of its path) already exists as a link.

    `init` checks this before it creates anything: following a `broll/` or `analysis/` that is
    a link would write the new project somewhere else.
    """
    root = Path(project).expanduser().resolve()
    for name in PROJECT_FOLDERS:
        here = root
        for part in name.split("/"):
            here = here / part
            if files.is_link(here):
                raise _refused(
                    "init",
                    "linked_folder",
                    ValueError(
                        f"{here.relative_to(root).as_posix()}/ is a link: the project folders must be real folders. "
                        "Replace the link with the real folder (or choose another folder) and run init again."
                    ),
                )


def _write_new(path, text):
    """Create `path` with the whole `text` (UTF-8, `\\n` on every system), without ever overwriting.

    The content goes to a temporary file and only then gets the final name through a hardlink, which
    fails if the name already exists: no half-written `project.json` is left, and none is replaced by
    another. A file system without hardlinks falls back to the ordinary replacement, after the check.
    """
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with effects.op("fs.write", path):
        try:
            with temp.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                raise ValueError(f"{PROJECT_FILE} already exists in this project; nothing was overwritten.") from None
            except OSError:
                temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def check_client(value, label="client"):
    """The client slug as it came (or `None`); `ValueError` when it is not a valid slug."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > SLUG_MAX or not SLUG_RE.fullmatch(value):
        raise ValueError(
            f"{label} must be a slug of up to {SLUG_MAX} characters (lowercase letters, numbers and hyphens, "
            "like acme-corp)."
        )
    return value


# pylint: disable-next=redefined-outer-name  # the keyword names the field it fills
def new_project_doc(*, project_id=None, client=None, recipe=None, canvas=None, fps=None):
    """A new, valid `project.json` document (a new id when `project_id` is `None`)."""
    doc = versioning.stamp_schema(
        {
            "id": project_id or str(uuid.uuid4()),
            "layout": schemas.version(PROJECT_FAMILY, "layout"),
            "client": check_client(client),
            "recipe": recipe,
            "canvas": canvas,
            "fps": fps,
            "created": now(),
            "ext": {},
        },
        PROJECT_FAMILY,
        schemas.version(PROJECT_FAMILY),
    )
    return validate_project(doc)


def parse_canvas(text):
    """`"1080x1920"` → `{"width": 1080, "height": 1920}`; `ValueError` for anything else."""
    found = _CANVAS.fullmatch(text.strip()) if isinstance(text, str) else None
    if found is None or int(found.group(1)) < 1 or int(found.group(2)) < 1:
        raise ValueError(f"The frame size {text!r} is not valid: use WIDTHxHEIGHT in pixels, like 1080x1920.")
    return {"width": int(found.group(1)), "height": int(found.group(2))}


def parse_fps(text):
    """`"30"` → `{"num": 30, "den": 1}`; `"30000/1001"` → `{"num": 30000, "den": 1001}`."""
    found = _FPS.fullmatch(text.strip()) if isinstance(text, str) else None
    num = int(found.group(1)) if found else 0
    den = int(found.group(2) or 1) if found else 0
    if num < 1 or den < 1:
        raise ValueError(f"The fps {text!r} is not valid: use a whole number (30) or a fraction (30000/1001).")
    return {"num": num, "den": den}


# --- final clips -------------------------------------------------------------
#
# The manifest stores the final clip by the logical path `clips/<file>` (relative to
# `brolls/`, as always). Only this module knows in which folder it really is:
#
# - layout 0: `brolls/clips/`, and no other (a `broll/` of the person is never read);
# - layout 1: `broll/`, in the root of the project, and, only for reading, the old
#   `brolls/clips/` when it exists (a project adopted by `migrate` without moving anything).
#
# A `project.json` that cannot be used counts as layout 0, unless there is already a
# `broll/` next to it: then a read looks at both folders and a write refuses, instead of
# guessing which one the clip would go to.

CLIPS_PREFIX = "clips/"
# Mark of the provisional name of the clip (`<name>.staged<ext>`) between the cut and the journal of `fetch`.
STAGED_CLIP_MARK = ".staged"
CLIP_FOLDER = "broll"
LEGACY_CLIPS = ("brolls", "clips")


class ClipConflictError(ValueError):
    """The same clip name in `broll/` and in `brolls/clips/`, without a `sha256` to decide."""


def _project_root(project):
    return Path(project).expanduser().resolve()


def _clip_folders(project):
    """(folder to write to, or `None` when the write is refused; folders to read; reason of the refusal)."""
    root = _project_root(project)
    legacy = root.joinpath(*LEGACY_CLIPS)
    broll = root / CLIP_FOLDER
    found = info(root)
    if found.version == 0 and found.problem is None:
        return legacy, (legacy,), None
    if files.is_link(broll):
        raise _refused(
            "clips",
            "broll_link",
            ValueError(
                f"The folder {CLIP_FOLDER}/ is a link: the final clips need a real folder inside the "
                "project. Replace the link with the real folder and run the command again."
            ),
        )
    if found.version == 0:
        if not strict_is_dir(broll):
            return legacy, (legacy,), None
        # Broken `project.json` next to `broll/`: there is no way to know which folder counts.
        reason = (found.problem or "").rstrip(".")
        refusal = f"{reason}. Fix {PROJECT_FILE} before you write clips: {CLIP_FOLDER}/ already exists here."
        return None, (broll, legacy) if strict_is_dir(legacy) else (broll,), refusal
    return broll, (broll, legacy) if strict_is_dir(legacy) else (broll,), None


def clips_dir(project):
    """Folder where `fetch` writes the final clip; `ValueError` when there is no safe one."""
    write, _, refusal = _clip_folders(project)
    if write is None:
        raise _refused("clips", "project_json_unusable", ValueError(refusal))
    return write


def clip_roots(project):
    """Folders where a final clip may be, in search order (the one for writing first)."""
    return _clip_folders(project)[1]


def _clip_tail(rel):
    """The file name of `rel` (`clips/<file>`): one plain name, so the file is always inside a clip folder."""
    tail = rel.removeprefix(CLIPS_PREFIX) if isinstance(rel, str) and rel.startswith(CLIPS_PREFIX) else ""
    if not plain_name(tail):
        raise ValueError(f"The clip path {rel!r} is not valid: it must be clips/<file>, one file name with no folder.")
    return tail


def staged_clip(final):
    """Provisional name of `final`, in the same folder: `<name>.staged<ext>`."""
    return final.with_name(final.stem + STAGED_CLIP_MARK + final.suffix)


def _digest(path):
    # The same sha256 in blocks as `ledger.digest`, here so that `layout` does not import `ledger`.
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _label(project, path):
    try:
        return path.relative_to(_project_root(project)).as_posix()
    except ValueError:
        return str(path)


def _warn_leftovers(project, rel, chosen, leftovers):
    """`CLIP_LEFTOVER_COPY` warning (once per command) that names the leftover copy with different content."""
    if not leftovers:
        return
    from . import runtime

    names = " and ".join(f"`{_label(project, path)}`" for path in leftovers)
    message = (
        f"The clip {rel} uses `{_label(project, chosen)}`, the copy that matches the recorded sha256. A copy with "
        f"the same name and different content was left over: {names}. Move it out of the clip folder (it is not "
        "delivered or exported)."
    )
    current = runtime.ACTIVE.get()
    if current is not None and any(w.get("message") == message for w in current["warnings"]):
        return
    runtime.record_warning("CLIP_LEFTOVER_COPY", message)


def clip_file(project, rel, *, for_write=False, sha256=None):
    """File of the logical clip `rel` (`clips/<file>`).

    For a write, always in `clips_dir`. For a read, the first folder of `clip_roots` that
    has the file (or the one for writing, when none has it). Found in both folders, only the
    recorded `sha256` breaks the tie; without it, or without a copy that matches, it raises
    `ClipConflictError` naming both, and never chooses in silence.
    """
    tail = _clip_tail(rel)
    if for_write:
        return clips_dir(project) / tail
    roots = clip_roots(project)
    found = [root / tail for root in roots if strict_lexists(root / tail)]
    if not found:
        return roots[0] / tail
    if len(found) == 1:
        return found[0]
    if sha256:
        matching = [path for path in found if strict_is_file(path) and _digest(path) == sha256]
        if matching:
            # More than one copy with the same content: they are the same clip, any of them will do.
            _warn_leftovers(project, rel, matching[0], [path for path in found if path not in matching])
            return matching[0]
    places = " and ".join(f"{_label(project, path.parent)}/" for path in found)
    conflict = ClipConflictError(
        f"The clip {rel} exists in {places}"
        + (", and no copy matches the recorded sha256" if sha256 else "")
        + ": keep only the right copy (you can move the other one out of the project) and run the command again."
    )
    raise logs.refusal(_log, "clip_conflict", conflict, copies=len(found), sha_known=bool(sha256))


def is_linked_file(path):
    """Is `path` a link in the place of a file of the project? What goes to the client or to the editor never is.

    A link may lead to any file of this computer. The folder of the clips may be a link to another disk.
    """
    # lenient: link refusal: whoever asks opens the file afterwards, and that raises if it is locked
    return path.is_symlink()


def output_file(project, rel, *, sha256=None):
    """File of a logical path of the manifest (relative to `brolls/`); `clips/` goes through `clip_file`."""
    if isinstance(rel, str) and rel.startswith(CLIPS_PREFIX):
        return clip_file(project, rel, sha256=sha256)
    return _project_root(project) / "brolls" / rel


def clip_label(project, path):
    """`path` relative to the project (`broll/<file>`), for a message."""
    return _label(project, Path(path))


def clip_shown(project, rel):
    """Where the logical clip `rel` is, or would be, relative to the project, for a message."""
    with logs.handled():
        return clip_label(project, next(iter(clip_copies(project, rel)), clip_roots(project)[0] / _clip_tail(rel)))


def clip_copies(project, rel, *, broken_links=False):
    """The files of the logical clip `rel` that are on disk, one for each clip folder that has it.

    `broken_links`: also a link to a file that is gone, which is no copy of the clip but has its name."""
    tail, there = _clip_tail(rel), strict_lexists if broken_links else strict_exists
    return [root / tail for root in clip_roots(project) if there(root / tail)]


def clip_state(project, output, *, compare=True):
    """`missing`, `changed` or `intact`: the collected file of `output` against its record, only reading.

    `None` when there is nothing to say: no clip recorded, or a file that cannot be read (whoever uses it reports
    the reason). `compare=False` only looks for the file, without reading it: present counts as `intact`. A link in
    the place of the clip is a change, whatever it leads to: `deliver` and `export` take only the file itself.
    """
    rel, sha256 = output.get("path"), output.get("sha256")
    if not isinstance(rel, str) or not rel.startswith(CLIPS_PREFIX):
        return None
    try:
        with logs.handled():  # an unusable clip folder is no answer here, not a refusal
            copies = clip_copies(project, rel)
        if not copies:
            return "missing"
        # A folder in the place of the clip is a change too: there is nothing to read in it.
        own = [path for path in copies if not is_linked_file(path)]
        same = any(not compare or (strict_is_file(path) and _digest(path) == sha256) for path in own)
        return "intact" if same else "changed"
    except (OSError, ValueError):
        return None


def clip_taken(project, rel):
    """Logical path of a copy of `rel` that already exists in any clip folder, or `None`."""
    tail = _clip_tail(rel)
    for root in clip_roots(project):
        if strict_exists(root / tail):
            return rel
    return None


def existing_clips(project, pattern):
    """Logical paths (`clips/<name>`, in order) of the files that match `pattern` in any clip folder."""
    # `iterdir` and not `glob`: `glob` takes a folder that cannot be read for an empty one.
    listed = (path.name for root in clip_roots(project) if strict_is_dir(root) for path in root.iterdir())
    names = {name for name in listed if fnmatch.fnmatch(name, pattern)}
    return [CLIPS_PREFIX + name for name in sorted(names)]
