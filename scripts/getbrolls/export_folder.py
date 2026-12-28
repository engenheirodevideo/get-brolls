"""Numbered export folders: `exports/<exporter>/001/`, `002/`… and `LATEST`.

Each `getbrolls export` writes a new folder. The core never deletes, replaces or merges a
numbered folder: render, transcription, Studio and hand edits inside it belong to the person.
The writing happens in `exports/<exporter>/.staging-<uuid8>/` (same volume), with the
core's marker as the first file and the plan handed to the exporter
(`getbrolls-plan.json`) right after it; at the end, `os.rename` to the next number and
`LATEST` then points to it. A failure in the middle removes only the staging of this run.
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
# The exact plan handed to the exporter, written by the core in every numbered folder.
PLAN_FILE = "getbrolls-plan.json"
LATEST = "LATEST"
STAGING_PREFIX = ".staging-"
NUMBER_RE = re.compile(r"[0-9]{3,}")
LATEST_TMP_RE = re.compile(r"LATEST\.tmp-[0-9a-f]{8}")
RESERVED_NAMES = (MARKER.casefold(), f"{MARKER}.tmp".casefold(), PLAN_FILE.casefold())
RENAME_ATTEMPTS = 5
# Folder in use (preview, antivirus, indexer): try the same number again before giving up.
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
    """The export number with 3 digits, padded with zeros on the left (`1` -> `"001"`)."""
    return f"{number:03d}"


def exporter_root(project, exporter):
    """`<project>/exports/<exporter>`, not created; `exports/` and the exporter's folder are never a link or a file."""
    base = Path(project).expanduser().resolve() / EXPORTS_DIR
    root = base / exporter
    for path, label in ((base, "exports/"), (root, f"exports/{exporter}/")):
        if loader._is_link(path):  # pylint: disable=protected-access  # cross: private helper of the sdk (out of scope)
            raise ValueError(
                f"{label} is a link: the export only writes to a real folder of the project. "
                "Replace the link with a folder and try again."
            )
        if strict_exists(path) and not strict_is_dir(path):
            raise ValueError(f"{label} is a file, not a folder. Rename this file and try again.")
    return root


def _latest_number(root):
    """Number in `LATEST` when it is a regular file with a number; None otherwise."""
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
    """Highest of the numbered folders and a valid `LATEST`, plus one: it never reuses a number."""
    numbers = [0]
    if strict_is_dir(root):
        numbers += [int(p.name) for p in root.iterdir() if NUMBER_RE.fullmatch(p.name)]
    latest = _latest_number(root)
    if latest is not None:
        numbers.append(latest)
    return max(numbers) + 1


def _read_marker(path):
    """The core's marker as a dict: small regular file, `"marker": "getbrolls-export"` and a version the core reads."""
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
    # Marker of a newer version (or with an invalid version): the core does not read it or delete its staging. The rest
    # of the format is up to whoever reads it (markers made by hand or incomplete still count as they do today);
    # the schema binds what the core writes.
    try:
        versioning.read_version(data, MARKER, schemas.version("export_marker"))
    except ValueError:
        return None
    return data


def latest_marker(root):
    """`complete` marker of the folder that `LATEST` points to; None without a readable earlier export."""
    number = _latest_number(root)
    if number is None:
        return None
    marker = _read_marker(root / folder_name(number) / MARKER)
    return marker if marker and marker.get("state") == "complete" else None


def changed_sources(marker, sources, project, number=None):
    """Warnings about a source that changed since the export that `LATEST` points to; it never blocks.

    `number` is the planned number of the new export, named in the warning when given.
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
    """Delete a file of the staging; a frozen hardlink (Windows) becomes read-only again at the source.

    The refreezing runs even when the `unlink` fails again after the thaw. A hardlink that the
    marker did not record (`source` None) is never thawed: the inode may belong to a file outside
    the staging, and the error leaves the staging marked, with a warning, to delete by hand.
    """
    try:
        # A frozen hardlink that the marker recorded (Windows): the thaw below deletes it, it is not an error.
        effects.unlink(path, fallback=(PermissionError,) if source is not None else ())
    except PermissionError:
        if source is None and path.lstat().st_nlink > 1:
            raise
        try:
            delivery_sweep.thaw_unlink(path)
        finally:
            if source is not None:
                delivery_files._freeze(source, "hardlink")  # pylint: disable=protected-access  # cross: same as above


def remove_staging(staging, sources_by_rel=None):
    """Remove a staging of the core without ever leaving a linked clip writable; it never follows a link.

    The marker is removed last, right before the folder: if something fails in the middle, what is
    left is still marked and the next export sweeps it.
    """
    staging = Path(staging)
    sources_by_rel = sources_by_rel or {}
    marker = staging / MARKER
    # One `fs.rmtree` line for the whole staging: each deleted file counts in `count`.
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
    """`base/relative` for a clean POSIX relative path (no `..`, not absolute); None otherwise."""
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
    """`{destination: absolute source}` of the hardlinks that the staging marker recorded.

    Only a source inside the project that is still the same inode as the file in the staging counts: a
    marker edited by hand never makes the sweep freeze another file.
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
    """Short reason of an OSError, without the absolute path that `str(exc)` includes."""
    return exc.strerror or type(exc).__name__


def sweep_abandoned(root):
    """Remove abandoned `.staging-*` with the core's marker and stray `LATEST.tmp-*`; the rest stays, with a warning."""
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
        is_link = loader._is_link(path)  # pylint: disable=protected-access  # cross: private helper of the sdk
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
    """Create the file (never overwrite, never follow a link, never create a folder) and write it through to disk."""
    with effects.op("fs.write", path):
        # Without `O_NOFOLLOW` (Windows), `O_EXCL` does not stop a dangling link: the link is refused
        # like a name that already exists, on every system, as the `O_EXCL` of POSIX already does. Between this
        # check and the creation there is still the window that `open_regular` also accepts.
        if loader._is_link(Path(path)):  # pylint: disable=protected-access  # cross: private helper of the sdk
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY, 0o644)
        with effects.owned_stream(fd) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


def _utf8(text, where):
    """UTF-8 bytes of the text; a lone surrogate (broken transcription) is a clear error, never UnicodeEncodeError."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(
            f"{where} has a character that does not exist in UTF-8 (a lone surrogate). "
            "Fix the source of the text and try again."
        ) from None


def _inside(staging, relative):
    """Path inside the staging; POSIX relative without `..` (the SDK validator already checks the rest)."""
    pure = PurePosixPath(relative)
    # `isprintable()` refuses NUL, control characters and a lone surrogate (which `os.open` does not encode).
    bad = pure.is_absolute() or ".." in pure.parts or "\\" in relative or not relative.isprintable()
    if bad or not pure.parts:
        raise ValueError(f"The export path is not valid: {relative!r}.")
    if len(pure.parts) == 1 and relative.casefold() in RESERVED_NAMES:
        raise ValueError(f"{relative!r} is a name reserved by getbrolls in the export folder. Use another name.")
    return staging.joinpath(*pure.parts)


def _marker_bytes(base, state, number, media):
    # The identity of the marker comes after the base: `marker_base` never overwrites it.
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
    """Replace the marker in one step (temporary file + `os.replace`); never recreate a staging that is gone."""
    tmp = staging / f"{MARKER}.tmp"
    _write_new(tmp, _marker_bytes(base, state, number, media))
    effects.replace(tmp, staging / MARKER)


def _refreeze_source(root, source):
    """Path of the source relative to the project, so the sweep can refreeze a hardlink; None outside the project."""
    if source["method"] != "hardlink":
        return None
    path, project = Path(source["path"]), root.parent.parent
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else None


def _moved(wanted, number):
    """Warning when another folder took the planned number: EXPORT.md names the old number."""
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
    """True when the staging became `target`; False when the number is already taken.

    Only a real collision (`FileExistsError`, EEXIST, ENOTEMPTY or a target that now exists)
    moves on to the next number. A folder in use (`PermissionError`) tries the same number
    again and then stops with an honest message; any other error stops with the reason.
    """
    for _ in range(BUSY_ATTEMPTS):
        if _taken(target):
            return False
        try:
            # Number already taken (another export at the same time): the next one is tried, it is not an error.
            effects.rename(staging, target, fallback=(FileExistsError, errno.EEXIST, errno.ENOTEMPTY))
        except OSError as exc:
            if isinstance(exc, FileExistsError) or exc.errno in (errno.EEXIST, errno.ENOTEMPTY) or _taken(target):
                return False
            if not isinstance(exc, PermissionError):
                raise ValueError(  # noqa: TRY004 - it classifies the I/O error; the failure is ValueError (exit 1)
                    f"Could not rename the export folder ({_reason(exc)}). Run the export again."
                ) from None
            time.sleep(BUSY_WAIT_S)
        else:
            return True
    raise ValueError(BUSY_MESSAGE)


def _promote(root, staging, number, marker):
    """Rename the staging to the next free number (up to 5 attempts); return (number, warnings)."""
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
    """Point `LATEST` to the new export; a failure here is a warning (the export is already in the numbered folder)."""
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
    """Write each text file of the export inside the staging, creating the subfolders that are missing."""
    for relative, text in files.items():
        target = _inside(staging, relative)
        data = _utf8(text, f"The text of {relative}")
        effects.mkdir(target.parent, parents=True, exist_ok=True)
        _write_new(target, data)


def _place_media(spec, placements, sources_by_rel):
    """Place each media file of the plan in the staging (hardlink/clone/copy), writing the marker before linking."""
    media, placed, copied = {}, [], 0
    for media_id, dest, source in placements:
        target = _inside(spec["staging"], dest)
        refreeze = _refreeze_source(spec["root"], source)
        if source["method"] == "hardlink":
            sources_by_rel[dest] = source["path"]
            # Recorded before linking: the sweep finds the source even if this process dies.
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
    """Write a new export and return `{"number", "media", "copied_bytes", "warnings", "latest"}`.

    `latest` says whether `LATEST` now points to it (a failure there is only a warning).

    `content` = `{"files": {relpath: text}, "plan": text | None, "placements": [(media_id, dest, source)]}`;
    `plan` becomes `getbrolls-plan.json`, right after the marker;
    `place(source, absolute_destination) -> (method, bytes copied)` places each media file.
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
            # If even that fails, the staging keeps the marker and the next real export sweeps it.
            with contextlib.suppress(OSError):
                remove_staging(staging, sources_by_rel)
    latest = _write_latest(root, number)
    warnings += moved + latest
    return {
        "number": folder_name(number), "media": placed, "copied_bytes": copied, "warnings": warnings,
        "latest": not latest,
    }  # fmt: skip
