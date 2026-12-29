"""`entrega/`: folder names and the link/copy ladder that puts each file in place.

A safe name for a beat folder (`beat_dir_name`) and `link_or_copy`: hardlink, symlink and
copy, in that order, without overwriting what the person edited. The plan and the run of
`deliver` are in `delivery`; the text of `ORIGEM.md` and of `README.md`, in `delivery_render`.
"""

import contextlib
import errno
import functools
import os
import re
import stat
import unicodedata
from pathlib import Path

from . import delivery_sweep, effects, labels
from ._paths import strict_exists, strict_is_dir, strict_is_file
from .runtime import record_warning

# A folder name that still fits in Finder/Explorer without an ellipsis.
MAX_NAME = 60


def slug(text):
    """Turn human text into a piece of a path: ASCII, lowercase, only letters, numbers and hyphens."""
    normal = unicodedata.normalize("NFKD", str(text or ""))
    ascii_only = normal.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", ascii_only)).strip("-")


def _safe(value, field):
    """Refuse anything that would try to leave the delivery folder."""
    text = str(value or "")
    if ".." in text or "/" in text or "\\" in text or os.sep in text:
        raise ValueError(
            f'"{text}" is not valid in the name of a delivery folder ({field}). '
            "Beat ids use only lowercase letters, numbers and hyphens. Fix BRIEF.md or the --shot of the candidate."
        )
    return text


def beat_dir_name(nn, beat_id, target):
    """`NN-<beat.id>-<slug(target)>`: stable between runs and safe as a path."""
    _safe(beat_id, "beat id")
    _safe(target, "beat target")
    prefix = f"{int(nn):02d}"
    parts = [prefix, slug(beat_id), slug(target)]
    name = "-".join(p for p in parts if p)
    name = re.sub(r"-+", "-", name).strip("-")[:MAX_NAME].rstrip("-")
    if not name or name in (".", "..") or not delivery_sweep.BEAT_DIR_RE.match(name):
        raise ValueError(
            f'Could not build a safe folder name for the beat "{beat_id}". '
            "Use an id with lowercase letters, numbers and hyphens."
        )
    return name


class _CompareError(Exception):
    """Raised when a comparison could not complete because of an OSError.

    Kept distinct from a real content difference: `link_or_copy` must never report
    "it looks like your edit" when it simply failed to read one of the two files.
    """


def _same_file(a, b):
    try:
        return os.path.samestat(Path(a).stat(), Path(b).stat())
    except OSError as exc:
        raise _CompareError(labels.reason(exc)) from exc


def _same_bytes(a, b, block=1024 * 1024):
    """Compare in blocks, never loading a whole video into memory."""
    try:
        if Path(a).stat().st_size != Path(b).stat().st_size:
            return False
        with Path(a).open("rb") as left, Path(b).open("rb") as right:
            while True:
                chunk = left.read(block)
                if chunk != right.read(block):
                    return False
                if not chunk:
                    return True
    except OSError as exc:
        raise _CompareError(labels.reason(exc)) from exc


def _compared(compare, dest, src):
    """Run one comparison; an I/O failure is reported as such, never as a user edit."""
    try:
        return compare(dest, src)
    except _CompareError as exc:
        raise ValueError(
            f"Could not compare {labels.shown(dest)} with the collected file ({exc}). Check the permissions "
            "and that the file is available, and run `deliver` again."
        ) from exc


def copies_forced():
    """`GB_DELIVERY_COPY=1`: independent copies for whoever wants to edit in `entrega/`."""
    return (os.environ.get("GB_DELIVERY_COPY") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _freeze(path, method):
    """Take write permission away only from what shares bytes with the original.

    A hardlink and a symlink are the same file under another name: editing there would edit
    `brolls/`. A copy is independent: freezing it would break the promise of
    `GB_DELIVERY_COPY=1`, which exists exactly for whoever wants to edit in `entrega/`.

    A failure here is not fatal (the rest of the delivery goes on), but it never disappears:
    it goes to `record_warning`, the same warning channel that the rest of the project uses,
    so that the "read-only" promise does not become false in silence.
    """
    if method not in ("hardlink", "symlink"):
        return
    try:
        mode = Path(path).stat().st_mode
        if mode & 0o222:
            Path(path).chmod(mode & ~0o222)
    except OSError as exc:
        record_warning(
            "DELIVERY_FREEZE_FAILED",
            f"Could not make {labels.shown(path)} read-only ({labels.reason(exc)}): the delivered file shares "
            "the inode with the collected original, but it stayed editable.",
        )


def _writable(path, shown=None):
    """Give a copy its owner's write permission back: `copy2` inherits the mode of the frozen clip.

    A copy is independent (that is the promise of `GB_DELIVERY_COPY=1`); making it
    read-only just because the original in `brolls/` was frozen would leave it
    impossible to edit. A failure becomes a warning, as in `_freeze`, and names `shown` (the
    final name, when `path` is still the `.part`).
    """
    try:
        mode = Path(path).stat().st_mode
        if not mode & stat.S_IWUSR:
            Path(path).chmod(mode | stat.S_IWUSR)
    except OSError as exc:
        record_warning(
            "DELIVERY_COPY_READ_ONLY",
            f"Could not make the copy {labels.shown(shown or path)} editable ({labels.reason(exc)}): "
            "it is independent of the collected original, but it stayed read-only.",
        )


def _single_name(path):
    """`path` is the only name of the file: a real copy, not another name of a clip in `brolls/`."""
    try:
        return Path(path).stat().st_nlink == 1
    # lenient: a file it cannot stat is not proven to be a single name, so it is not made editable
    except OSError:
        return False


def _copy_whole(src, dest, editable=True, linked=None):
    """Copy `src` to `dest` through an unfinished file next to it; only the whole one gets the name.

    A copy cut off halfway (Ctrl+C, full disk) used to leave a truncated file under the
    final name, and the next run took it for the person's edit. Any failure
    deletes the unfinished file, whose name is new each time; the sweep takes the one of a killed run away.
    `editable=False` (`export`) keeps the mode that `copy2` brought. `linked` is the clip
    that `dest` is still a hardlink of: the `.part` takes its place (`_take_name`). A file that somebody saved as
    `dest` while the copy was made stays there, and is a conflict.
    """
    dest = Path(dest)
    part = delivery_sweep.unfinished(dest, delivery_sweep.PART_SUFFIX)
    try:
        effects.copy_file(src, part, metadata=True, target=dest)
        if editable:
            _writable(part, shown=dest)
        if linked is None:
            effects.move_new(part, dest, operation="fs.replace")
        else:
            _take_name(part, dest, linked)
    except BaseException as exc:
        with contextlib.suppress(OSError):
            # lenient: cleanup of our own unfinished file; must not mask the copy error
            if part.exists():
                delivery_sweep.thaw_unlink(part)
        if isinstance(exc, FileExistsError):
            raise edited(dest) from None
        raise


def _take_name(part, dest, linked):
    """Turn `part` into `dest`; on POSIX the replace swaps out, in one step, the hardlink that was there.

    On Windows the replace refuses a read-only destination (the frozen link of `linked`):
    only then does the name go away, without unlocking the clip, and the replace runs again.
    """
    if strict_exists(dest) and not _compared(_same_file, dest, linked):
        raise edited(dest)
    with effects.op("fs.replace", dest) as first:
        try:
            part.replace(dest)
            return
        except PermissionError:
            # lenient: inside except PermissionError; re-raises the original error
            if not dest.exists():
                raise
            # Only now is it known to be the Windows case (the frozen link in the way): the attempt was
            # refused as expected, and the replace runs again after the name is gone.
            first.skip(fallback="eacces")
    delivery_sweep.unlink_keeping_mode(dest, linked)
    effects.replace(part, dest)


def _copy_over_link(src, dest, editable):
    """Replace the hardlink `dest` of `src` with a copy, without removing the link before the copy is whole.

    Deleting first left the item without a file in `entrega/` (and the manifest saying
    "hardlink") when the copy failed halfway. A full disk is a conflict of the item.
    """
    try:
        _copy_whole(src, dest, editable=editable, linked=src)
    except OSError as exc:
        raise ValueError(
            f"Could not replace {labels.shown(dest)} with an independent copy ({labels.reason(exc)}). "
            "Check the disk space and the write permission of the project folder, and run `deliver` again."
        ) from exc


def _links_elsewhere(src, dest):
    """`dest` is a link that does not lead to `src`: it may be the person's work, also when its disk is not there now.

    A link to `src` itself (`forced` replaces it with a copy) is not. A link to another clip in `brolls/` (an old
    revision) passes here too: `deliver` tells it by where it leads.
    """
    # lenient: a link that leads round and round cannot be told from the person's: the RuntimeError/OSError keeps it
    if not dest.is_symlink():
        return False
    try:
        return dest.resolve() != Path(src).resolve()
    except (OSError, RuntimeError):
        return True


def _refuse_foreign_link(src, dest):
    """Raise the edit error when `dest` is a link to another file; `deliver` says which ones are its own."""
    if _links_elsewhere(src, dest):
        raise edited(dest)


def _settle_existing(src, dest, read_only, forced, editable):
    """How to treat a `dest` that already exists: the method it already is, or `None` when it is gone.

    A link to `src` is still the same file, except with `forced` (a copy was asked
    for): then the copy is created in its place (the hardlink only goes away when the copy is
    whole, and the method is already `"copy"`). A copy with the same bytes stays and,
    with `editable`, becomes editable again if an old version left it read-only.
    Different content is the person's work, and the error names the file.
    """
    # lenient: a link in place of the delivered file is judged below; strict_exists after it sees the rest
    if dest.is_symlink():
        try:
            if dest.resolve() == src.resolve() and not forced:
                return "symlink"
        except (OSError, RuntimeError):
            pass
        _refuse_foreign_link(src, dest)
        delivery_sweep.thaw_unlink(dest)
        return None
    if not strict_exists(dest):
        return None
    _refuse_folder(dest)
    if _compared(_same_file, dest, src):
        if not forced:
            if read_only:
                _freeze(dest, "hardlink")
            return "hardlink"
        # Same inode as the clip: just one name less, the original does not change.
        _copy_over_link(src, dest, editable)
        return "copy"
    if _compared(_same_bytes, dest, src):
        # The old version copied the mode of the frozen clip (0444). Only a file with a single
        # name is a real copy: another name of a frozen clip stays frozen.
        if editable and _single_name(dest):
            _writable(dest)
        return "copy"
    raise edited(dest)


class EditedError(ValueError):
    """`dest` already exists with content different from the collected file (maybe the person's edit)."""


def edited(dest):
    """The error for a `dest` that the person changed: the same text in the real run and in the dry run."""
    return EditedError(
        f"{labels.shown(dest)} already exists and differs from the collected file: it looks like your edit, "
        "so it was not overwritten. Rename it, or move it out of `entrega/`, and run `deliver` again."
    )


class LinkInPlaceError(EditedError):
    """`dest` is a link that `deliver` did not make: the person put it in the place of the delivered file."""

    kind = "foreign_file"

    def __init__(self, dest):
        self.note = "it is a link that `deliver` did not make: rename or delete it and run `deliver` again"
        super().__init__(
            f"{labels.shown(dest)} is a link that `deliver` did not make, so it was not replaced. Rename or delete it "
            "and run `deliver` again."
        )


class FolderInPlaceError(ValueError):
    """A folder (or a pipe) has the name of a file that `deliver` writes: it never takes that away."""

    kind = "file_is_folder"

    def __init__(self, path, what):
        self.note = f"`{path.name}` is {what}: move it, or give it another name"
        super().__init__(
            f"{labels.shown(path)} is {what}, and `deliver` needs that name for a file. Move it, or give it another "
            "name, and run `deliver` again."
        )


def _refuse_folder(path):
    # lenient: link test; strict_is_dir raises for a locked folder
    if path.is_symlink():
        return
    if strict_is_dir(path):
        raise FolderInPlaceError(path, "a folder")
    if strict_exists(path) and not strict_is_file(path):
        raise FolderInPlaceError(path, "a pipe or a device, not a file")


def refuse_if_edited(src, dest):
    """The verdict of `link_or_copy` on `dest`, only reading: is `src` already there (`True`) or is the name free?

    A link to `src` and a copy with the same bytes are there. A link to another file and everything else raise the
    same error as the real run.
    """
    src, dest = Path(src), Path(dest)
    # lenient: link test; strict_exists right after it raises for a locked folder
    if dest.is_symlink():
        _refuse_foreign_link(src, dest)
        return True
    if not strict_exists(dest):
        return False
    _refuse_folder(dest)
    if _compared(_same_file, dest, src) or _compared(_same_bytes, dest, src):
        return True
    raise edited(dest)


# A link that did not work (another volume, a system without links, no privilege, the limit of links) falls
# through to the next method: in `event=op` it is `outcome=skipped` with the reason (`fallback=exdev`). Another
# error (EIO, EROFS) goes out as an error, even if the copy works afterwards. The copy is the last one.
_LINK_FALLBACK = (
    NotImplementedError,
    AttributeError,
    errno.EXDEV,
    errno.EPERM,
    errno.EMLINK,
    errno.ENOTSUP,
    errno.EOPNOTSUPP,
    errno.ENOSYS,
    errno.EACCES,
)


class NoPermissionError(PermissionError):
    """Neither a link nor a copy is allowed at `dest`. It is about this folder alone: `deliver` names the file, and
    goes on with the other clips. The text has no path of this computer."""

    def __init__(self, refused, dest, message):
        super().__init__(refused.errno, refused.strerror, str(dest))
        self._message = message

    def __str__(self):
        return self._message


def link_or_copy(src, dest, read_only=False, allow_symlink=True, *, editable_copy=True):
    """Link `dest` to `src` in the cheapest way that the system accepts.

    Hardlink first (it takes no disk space and does not break when the inner folder is moved),
    symlink next (on Windows the privilege may be missing) and copy last. Returns the
    method used. If `dest` is already the same file, it does nothing; if it is a regular file
    with different content, it is the person's work and the error names the file.
    `allow_symlink=False` skips the symlink (hardlink or copy): whoever builds a project
    that goes to another machine cannot depend on a link to outside the folder.
    With `GB_DELIVERY_COPY=1`, a `dest` that is still a link to `src` (from an earlier
    delivery) goes away and becomes a copy: editing there would edit the original. Every copy in
    `entrega/` starts editable; `editable_copy=False` (`export`) keeps the mode as `copy2` brought it.
    """
    src, dest = Path(src), Path(dest)
    forced = copies_forced()
    copy = functools.partial(_copy_whole, editable=editable_copy)
    methods = (
        (("copy", copy),)
        if forced
        else (
            ("hardlink", functools.partial(effects.link, fallback=_LINK_FALLBACK)),
            *(
                (("symlink", functools.partial(effects.link, symbolic=True, fallback=_LINK_FALLBACK)),)
                if allow_symlink
                else ()
            ),
            ("copy", copy),
        )
    )
    settled = _settle_existing(src, dest, read_only, forced, editable_copy)
    if settled is not None:
        return settled
    effects.mkdir(dest.parent, parents=True, exist_ok=True)
    refused = None
    for method, make in methods:
        made = False
        try:
            make(str(src), str(dest))
            made = True
            if read_only:
                _freeze(dest, method)
            return method
        except (OSError, NotImplementedError, AttributeError) as exc:
            refused = exc if isinstance(exc, PermissionError) else None
            # Only what this very step put there: when it failed, a file with this name is one that somebody saved.
            if made:
                delivery_sweep.thaw_unlink(dest)
    message = (
        f"Could not link or copy {labels.shown(src)} to {labels.shown(dest)}. Check the disk space and the "
        "write permission of the project folder."
    )
    if refused:
        raise NoPermissionError(refused, dest, message)
    raise OSError(message)


def copy_sheet(src, dest):
    """Put a copy of `src` at `dest`, never a link: `dest` is free, already has the bytes, or is a hardlink of `src`."""
    src, dest = Path(src), Path(dest)
    if _settle_existing(src, dest, read_only=False, forced=True, editable=True) is None:
        effects.mkdir(dest.parent, parents=True, exist_ok=True)
        _copy_whole(src, dest)
