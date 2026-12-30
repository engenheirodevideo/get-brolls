"""Media inside an export folder: placed by the core, by logical id, without ever changing the source.

How each source is placed:

- **frozen** clip (`broll/` in layout 1, `brolls/clips/` in 0), read-only as `deliver`
  leaves it: hardlink, with a copy as the alternative (`delivery_files.link_or_copy`, without
  symlink and without chmod);
- clip (`broll/` in layout 1, `brolls/clips/` in 0) that is still **writable**: clone or copy,
  the same path as A-ROLL and components; never a hardlink, so that the original is never exposed
  to a write through the export;
- the person's media (`aroll/`, `assets/`, personal library): clone (`cp -c` on macOS,
  `cp --reflink=auto` on Linux) or `shutil.copy2`; never a hardlink;
- media from a plugin resolver: copy through the descriptor, by the function
  `copy_plugin(source, dest)` that the caller injects.

Before placing, the source is checked again (`lstat`): same `st_dev`/`st_ino`/size
(and date, when the plan has it), a regular file and not a link. After placing, the source and
the destination are checked again (hardlink = same inode; copy = same size): if something
changed in between, the destination is removed and the export stops with "changed during the export".

The plan decides "frozen" at the moment the plan is built; between the plan and `place`
someone can unlock the clip (`chmod u+w`, a macOS ACL). That is why `place` checks
"frozen" again right when it links, with the same `lstat` already read: if the clip is no longer
frozen, it falls back to clone/copy instead of linking the original to a writable name inside
the export.
"""

import contextlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath

from . import delivery_files, effects

# Method that certainly does not duplicate bytes on disk: the copied MB in the summary leave it out.
# The clone (`cp -c`, `cp --reflink=auto`) counts the whole size: on a disk that does not clone
# (exFAT, HFS+, SMB) `cp` makes a full copy and still exits with 0, so the summary says "up to N MB".
SHARED_METHODS = ("hardlink",)


def check_requests(requests, media, sources):
    """Check the exporter's media requests against the plan: return `[(media_id, dest)]` or raise.

    Each id exists in the core's map and is available; the suffix of the destination is the
    extension of the source (ignoring case: the camera's `.MOV` is already `.mov` in the plan); no
    destination repeats another after `casefold`.
    """
    seen = {}
    checked = []
    for media_id, dest in requests:
        row = media.get(media_id)
        if row is None:
            raise ValueError(f"The exporter asked for the media {media_id!r}, which is not in the plan.")
        if not row["available"] or media_id not in sources:
            raise ValueError(f"The exporter asked for the media {media_id!r}, which is not available.")
        if any(part in ("", ".", "..") for part in dest.split("/")):
            raise ValueError(f"The media destination has an empty part, '.' or '..': {dest!r}.")
        path = PurePosixPath(dest)
        if path.parts[:1] != ("assets",) or len(path.parts) < 2:  # noqa: PLR2004 - "assets/<name>" at least
            raise ValueError(f"The media destination is outside assets/: {dest!r}.")
        if path.suffix.casefold() != (row["ext"] or "").casefold():
            raise ValueError(
                f"The destination {dest!r} does not have the extension of the media {media_id!r} ({row['ext']})."
            )
        key = dest.casefold()
        if key in seen:
            raise ValueError(f"Two media requests for the same destination: {seen[key]!r} and {dest!r}.")
        seen[key] = dest
        checked.append((media_id, dest))
    return checked


def _changed(path):
    return ValueError(f"{Path(path).name} changed during the export. Try again.")


def verify_source(source):
    """The source is still the file seen in the plan: regular, not a link, same `st_dev`/`st_ino`/size.

    The date (`st_mtime_ns`) also counts when the plan recorded it: the same size with
    another date is other content.
    """
    path = Path(source["path"])
    try:
        info = path.lstat()
    except OSError:
        raise ValueError(f"{path.name} disappeared during the export. Try again.") from None
    same = (info.st_dev, info.st_ino, info.st_size) == (source["st_dev"], source["st_ino"], source["st_size"])
    mtime = source.get("st_mtime_ns")
    if mtime is not None and info.st_mtime_ns != mtime:
        same = False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or not same:
        raise _changed(path)
    return info


def _frozen(path, info):
    """Frozen now: no write bit for anyone in the mode and no real write access.

    The two conditions together cover a macOS ACL and a group with write access, which a `mode`
    alone does not see (`chmod +a` gives write access without changing `st_mode`).
    """
    return not stat.S_IMODE(info.st_mode) & 0o222 and not os.access(path, os.W_OK)


def _clone_platform():
    """The `cp` that can clone: `/bin/cp` on macOS, the `cp` found on Linux, or None (Windows, no `cp`)."""
    if sys.platform == "darwin":
        return "/bin/cp"
    if sys.platform.startswith("linux"):
        return shutil.which("cp")
    return None


def can_clone():
    """True where `clone_or_copy` tries the clone (macOS; Linux with `cp`); on Windows it is always a copy."""
    return _clone_platform() is not None


def _clone_command(src, dest):
    """(argv, method) of the system's clone, or None where there is none (Windows, no `cp`)."""
    cp = _clone_platform()
    if cp is None:
        return None
    if sys.platform == "darwin":
        return [cp, "-c", "--", str(src), str(dest)], "clone"
    return [cp, "--reflink=auto", "--", str(src), str(dest)], "reflink-auto"


def clone_or_copy(src, dest):
    """Clone when the disk allows it (APFS, Btrfs, XFS); otherwise `shutil.copy2`. Never a hardlink, never chmod.

    No time limit: the full copy of a large A-ROLL can take long, and killing `cp` to
    start over with `copy2` would double the time.
    """
    src, dest = Path(src), Path(dest)
    if not (src.is_absolute() and dest.is_absolute()):
        raise ValueError(f"Cloning media needs absolute paths: {src} → {dest}.")
    command = _clone_command(src, dest)
    if command is not None:
        argv, method = command
        try:
            # Fixed cp argv, absolute paths after "--", never a shell.
            done = effects.run(argv, check=False, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            done = None
        # lenient(2): post-condition of our own clone or copy into the staging folder
        if done is not None and done.returncode == 0 and dest.is_file() and not dest.is_symlink():
            effects.unlock_copy(dest)
            return method
        effects.unlink(dest, missing_ok=True)
    effects.copy_file(src, dest, metadata=True)
    return "copy"


def _undo(dest):
    """Remove the refused destination (only the name in the staging; with a hardlink, the source stays intact)."""
    with contextlib.suppress(OSError):
        effects.unlink(dest, missing_ok=True)


def _confirm(source, dest, method):
    """After placing: the source is still the one in the plan and the destination matches it (inode or size)."""
    try:
        if method != "plugin":
            verify_source(source)
        placed = dest.lstat()
    except (OSError, ValueError):
        _undo(dest)
        raise _changed(source["path"]) from None
    if method == "hardlink":
        same = (placed.st_dev, placed.st_ino) == (source["st_dev"], source["st_ino"])
    else:
        same = stat.S_ISREG(placed.st_mode) and placed.st_size == source["st_size"]
    if not same:
        _undo(dest)
        raise _changed(source["path"])


def place(source, dest, copy_plugin=None):
    """Place the source at `dest` (absolute, inside the staging) and return `(method, bytes copied)`.

    `copy_plugin(source, dest)` receives the whole row of the plan (`path`, `st_dev`,
    `st_ino`, `st_size`, `store`); what it returns is ignored, and the destination has to
    end up with the size in the plan.
    """
    dest = Path(dest)
    # lenient: the staging folder was just created by this export; a name already there is refused
    if os.path.lexists(dest):
        raise ValueError(
            f"{dest.name} already exists in the export being assembled. It was not overwritten and no link was "
            "followed. Run the export again."
        )
    effects.mkdir(dest.parent, parents=True, exist_ok=True)
    with effects.op("export.place", dest) as placing:
        method, copied = _place(source, dest, copy_plugin)
        placing.set(bytes=copied)
        return method, copied


def _place(source, dest, copy_plugin):
    """The body of `place`, inside the `export.place` line."""
    kind = source["method"]
    if kind == "plugin":
        if copy_plugin is None:
            raise ValueError("Media from a plugin resolver must be copied through the SDK file descriptor.")
        copy_plugin(source, dest)
        _confirm(source, dest, "plugin")
        return "copy", source["st_size"]
    if kind not in ("hardlink", "clone"):
        raise ValueError(f"Unknown media method: {kind!r}.")
    info = verify_source(source)
    if kind == "hardlink" and not _frozen(source["path"], info):
        # The plan decided on a hardlink with the clip frozen; it was unlocked between the plan and
        # `place` (chmod, ACL). Check again right when linking and fall back to clone/copy: the
        # original is never exposed to a write through the name in the export.
        kind = "clone"
    if kind == "hardlink":
        method = delivery_files.link_or_copy(
            source["path"], dest, read_only=False, allow_symlink=False, editable_copy=False
        )
    else:
        method = clone_or_copy(source["path"], dest)
    _confirm(source, dest, method)
    return method, 0 if method in SHARED_METHODS else info.st_size


def same_as_before(source, marker_row):
    """False when the source of media in the previous export changed (inode, date or size): only for warnings."""
    try:
        info = os.lstat(source["path"])
    # lenient: warning probe only: a source it cannot stat is reported as changed
    except OSError:
        return False
    return (info.st_ino, info.st_mtime_ns, info.st_size) == (
        marker_row.get("source_ino"),
        marker_row.get("source_mtime_ns"),
        marker_row.get("source_size"),
    )
