"""The files of getbrolls recipes: safe component paths, copy with sha256 and refusal of links.

Everything that `recipes` and `recipe_init` read or write of a version goes through here; the module `recipes`
re-exports these names.
"""

import hashlib
import re
import unicodedata

from . import assets, effects, labels, logs, refs, runtime
from ._paths import strict_is_file
from .roteiro_frontmatter import fold
from .sdk.files import is_link

_log = logs.get("recipes")

ASSETS = "assets"
TEXT_MAX = 200
_CHUNK = 1024 * 1024
_COMPONENT_DEPTH = 3  # assets/<kind>/<file>
_KIND_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _shown(path):
    """Path for the output (`path` of `seal_project`/`show`): the home folder becomes `~`."""
    return runtime.scrub_home(str(path))


def _nfc(text):
    """The text in NFC: the seal keeps NFC names, and the disk (HFS+, SMB, zip) may keep NFD."""
    return unicodedata.normalize("NFC", text)


def _place(path, *, project=None, client_root=None):
    """Path for a message: `<project>/…`, `<client>/…` (the folder that the caller already has)
    or another mark of `labels.shown`; never the machine path. It does not read the client registry:
    an error message cannot depend on another file or replace the error with another one."""
    return labels.shown(path, project=project, extra=[(client_root, "<client>")])


def _refused(action, reason, exc, **fields):
    """Log the refusal (`recipe_refused`: action, reason and `error_code`) and return `exc` to raise.

    Never the recipe slug, the client or a path: the name of a recipe often carries the client's name.
    """
    return logs.refusal(_log, "recipe_refused", exc, action=action, reason=reason, **fields)


def _check_text(value, flag):
    """Optional text of one line (`--title`, `--by`); `None` stays `None`."""
    if value is None:
        return None
    text = _nfc(value).strip() if isinstance(value, str) else ""
    if not text or len(text) > TEXT_MAX or any(unicodedata.category(char) == "Cc" for char in text):
        raise ValueError(f"{flag} must be one line of text, from 1 to {TEXT_MAX} characters.")
    return text


def check_slug(slug):
    """A valid recipe slug (the client slug rule, without a period); `ValueError` otherwise."""
    refs.recipe_ref(refs.PERSONAL_OWNER, slug, 1)
    return slug


def refuse_link(path, *, project=None, client_root=None):
    """`path` as it came; `ValueError` when it is a link: getbrolls never follows a link in a recipe."""
    if is_link(path):
        raise _refused(
            "lookup",
            "link",
            ValueError(
                f"{_place(path, project=project, client_root=client_root)} is a link; getbrolls does not read or write "
                "recipes through links."
            ),
        )
    return path


def _file_name(name, path):
    """File name in the recipe: the component's own, so that it is still found by the same name."""
    if fold(_nfc(path.stem)) == fold(_nfc(name)):
        return _nfc(path.name)
    return f"{_nfc(name).strip()}{path.suffix.lower()}"


def copy_hashed(source, target, expected=None, *, project=None, client_root=None):
    """Copy `source` to a new `target` (never overwrites) and return the sha256 of the copied bytes.

    With `expected`, the bytes that went through must have that sha256: otherwise the new file is
    deleted and `ValueError` says which one changed.
    """
    digest = hashlib.sha256()
    try:
        with (
            effects.op("fs.copy", target, fallback=(FileExistsError,)),
            source.open("rb") as reader,
            target.open("xb") as writer,
        ):
            while chunk := reader.read(_CHUNK):
                digest.update(chunk)
                writer.write(chunk)
    except FileExistsError:
        raise _refused(
            "copy",
            "exists",
            ValueError(
                f"{_place(target, project=project, client_root=client_root)} already exists; nothing was overwritten."
            ),
        ) from None
    except BaseException:
        effects.unlink(target, missing_ok=True)
        raise
    value = digest.hexdigest()
    if expected is not None and value != expected:
        effects.unlink(target, missing_ok=True)
        raise _refused(
            "copy",
            "changed_while_copying",
            ValueError(
                f"{source.name} changed during the copy (its sha256 is not the one in the recipe); nothing was copied."
            ),
        )
    return value


def _kind_folder(kind):
    """Folder of the kind in `assets/`: that of the known kind; a kind this version does not know uses its own name."""
    spec = assets.ASSET_KINDS.get(kind)
    return spec.folder.removeprefix("assets/") if spec else kind


def safe_relative(rel, kind=None):
    """Safe relative path of a component (`assets/<kind>/<file>`); `ValueError` otherwise.

    The file never starts with `.` and never ends in `.licenca.json` (a license never travels in the
    recipe). The folder is the one of a kind (`[a-z][a-z0-9_]*`), never the A-ROLL one, which belongs only
    to the project; with `kind`, it must be the folder of that kind (`sfx` only in `assets/sfx/`).
    """
    from .analysis_contract import Invalid, relative

    unsafe = ValueError(f'The component path in the recipe is not safe: "{rel}".')
    try:
        parts = relative(rel)
    except Invalid:
        raise unsafe from None
    if len(parts) != _COMPONENT_DEPTH or parts[0] != ASSETS or not _KIND_RE.fullmatch(parts[1]):
        raise unsafe
    spec = assets.ASSET_KINDS.get(parts[1])
    if spec is not None and not spec.personal:
        raise unsafe
    name = parts[2]
    if name.startswith(".") or name.lower().endswith(assets.LICENSE_SUFFIX):
        raise unsafe
    if kind is not None and parts[1] != _kind_folder(kind):
        raise unsafe
    return parts


def _on_disk(parent, part):
    """`parent/part` with the name as the disk keeps it: the seal says NFC, and HFS+, SMB and zip keep NFD."""
    try:
        names = [entry.name for entry in parent.iterdir()]
    except OSError:  # the strict test that follows says what is wrong with the folder
        names = []
    found = [name for name in names if _nfc(name) == part]
    if len(found) > 1:
        raise ValueError(f"two names are equal in NFC: {part}")
    return parent / (found[0] if found else part)


def component_path(folder, rel, kind=None):
    """The file `rel` of `assets/` inside the version, checked before any read.

    `ValueError` when the path is unsafe (`..`, absolute, `\\`, `:`, outside `assets/<kind>/`),
    when any part of the path is a link or when it is not a file.
    """
    parts = safe_relative(rel, kind)
    here = folder
    for part in parts:
        here = _on_disk(here, part)
        if is_link(here):
            raise ValueError(f"{rel} is a link; a recipe accepts only regular files.")
    if not strict_is_file(here):
        raise ValueError(f"{rel} does not exist in the recipe.")
    return here


def sha256_file(path):
    """sha256 of the bytes of `path`, read in blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
