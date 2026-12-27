"""Open and copy the person's file without following a link: the core uses this, a plugin never calls it.

`api.local_file` (plugin route) and the copy of media found by a resolver go through
here. Everything is checked on the open DESCRIPTOR (`fstat`), not on the path: a link
swapped in between the check and the open is not followed, a FIFO does not block and the
limit is counted on the bytes actually read.

The functions raise `UnsafeFileError` with a short `reason`; the caller writes the
message for the person (each use names the file in its own way).
"""

import os
import stat
from pathlib import Path

from .. import effects
from .files import is_link

CHUNK_BYTES = 1024 * 1024

# `reason` values of `UnsafeFileError`.
OPEN_FAILED = "open"
NOT_REGULAR = "not_regular"
LINKED = "linked"  # more than one name on disk (hardlink): it may be a file from outside the root
TOO_BIG = "too_big"
TARGET_EXISTS = "exists"
TARGET_FAILED = "create"
CHANGED = "changed"
OUTSIDE = "outside"


class UnsafeFileError(Exception):
    """Refusal by the core to open, check or copy; `type_name` is the type of the original `OSError`."""

    # The code that `event=op` gives the refusal (`logs.error_code`): refused data, not a bug.
    error_code = "INVALID_DATA"

    def __init__(self, reason, type_name=None):
        super().__init__(reason)
        self.reason = reason
        self.type_name = type_name


_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


def _check_fd(fd, single_link):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise UnsafeFileError(NOT_REGULAR)
    if single_link and info.st_nlink != 1:
        raise UnsafeFileError(LINKED)
    return info


def open_regular(path, *, single_link=True):
    """`(fd, stat)` of a regular file opened for reading only, without following a link.

    `O_NOFOLLOW` refuses a link in the last component and `O_NONBLOCK` does not let a
    FIFO block; the type is checked on the descriptor itself. With `single_link`, a
    file with more than one name (`st_nlink != 1`) is refused: a hardlink inside the
    root may point at a file outside it. On Windows, where `O_NOFOLLOW` does not
    exist, a symbolic link or junction is refused before the open. Whoever receives
    the descriptor closes it; on a refusal it is already closed.
    """
    if not hasattr(os, "O_NOFOLLOW") and is_link(Path(path)):
        raise UnsafeFileError(OPEN_FAILED, "OSError")
    try:
        fd = os.open(path, _READ_FLAGS)
    except OSError as exc:
        raise UnsafeFileError(OPEN_FAILED, type(exc).__name__) from None
    try:
        info = _check_fd(fd, single_link)
    except BaseException:
        os.close(fd)
        raise
    return fd, info


def _same(a, b):
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def within_roots(path, roots):
    """Is `path` (already resolved) inside one of the roots? Compared by the real file
    (device + inode of each folder above it), not by the text: on a case-insensitive
    disk, `.../SOUNDS/a.wav` is inside the root `.../Sounds`."""
    parents = []
    for parent in Path(path).parents:
        try:
            parents.append(parent.stat())
        # lenient: an ancestor it cannot stat matches no root, so the path is refused as outside
        except OSError:
            continue
    for root in roots:
        try:
            root_info = Path(root).stat()
        # lenient: a root it cannot stat contains nothing, so the path is refused as outside
        except OSError:
            continue
        if any(_same(root_info, parent) for parent in parents):
            return True
    return False


def still_under(path, roots, fd):
    """After `path` is opened: the file that the descriptor holds is still the one the
    path points at, and the path, resolved again, is still inside a root.

    `O_NOFOLLOW` only covers the last part of the path; a folder in the middle swapped
    for a link between the check of the root and the open would lead to a file
    outside. Here that becomes `OUTSIDE` (the path now leaves the root) or `CHANGED` (the
    path points at a file other than the open one). It is the check of
    `open_under` where `os.open` does not take `dir_fd` (Windows); it still leaves
    a window for someone who swaps the folder more than once during the check."""
    try:
        resolved = Path(path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise UnsafeFileError(CHANGED) from None
    if not within_roots(resolved, roots):
        raise UnsafeFileError(OUTSIDE)
    try:
        held = os.stat(fd)  # noqa: PTH116 - stat of the open descriptor (the same as fstat)
        current = resolved.stat()
        again = Path(path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise UnsafeFileError(CHANGED) from None
    if not _same(held, current) or again != resolved:
        raise UnsafeFileError(CHANGED)
    return resolved


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
_WALK_FLAGS = _DIR_FLAGS | getattr(os, "O_NOFOLLOW", 0)
# Going down from the root folder by folder needs `os.open`/`os.stat` with `dir_fd` and the flags
# `O_DIRECTORY`/`O_NOFOLLOW` (POSIX). Without that (Windows), `still_under` applies.
_BY_COMPONENT = (
    os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
)


# Folders above the root (and the root itself): opened for search only when the system allows it
# (`O_PATH` on Linux, `O_SEARCH` on macOS), so a folder with pass-through permission only
# (`--x`) on the way still works; without that, for reading.
_SEARCH_FLAGS = (
    (getattr(os, "O_PATH", 0) or getattr(os, "O_SEARCH", 0) or os.O_RDONLY)
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


def _open_at(name, flags, dir_fd=None):
    """`os.open` of `name` relative to the folder `dir_fd` (or of the path `name`, without it)."""
    # effect-exempt: read-only opens of the descriptor walk (walk, search, read flags); copy_from_fd logs writes
    return os.open(name, flags, dir_fd=dir_fd)


def _root_and_parts(path, roots):
    """`(root, stat of the root, parts of the path below it)` for `path`.

    It resolves only the folder of `path` (a link in the last part is still refused at
    the open, as with `O_NOFOLLOW`) and picks the root that contains it by comparing
    device + inode of each folder above it, like `within_roots`. The root is read
    with `lstat`: it was already resolved at registration, so a root that is now a link
    (swapped later) does not count and the path is `OUTSIDE`."""
    target = Path(path)
    try:
        resolved = target.parent.resolve(strict=True) / target.name
    except (OSError, RuntimeError, ValueError) as exc:
        raise UnsafeFileError(OPEN_FAILED, type(exc).__name__) from None
    ancestors = []
    for parent in resolved.parents:
        try:
            ancestors.append((parent, parent.stat()))
        # lenient: an ancestor it cannot stat matches no root, so the file is refused as outside
        except OSError:
            continue
    for root in roots:
        try:
            root_info = os.lstat(root)
        # lenient: a root it cannot lstat contains nothing, so the file is refused as outside
        except OSError:
            continue
        if stat.S_ISLNK(root_info.st_mode):
            continue
        for parent, info in ancestors:
            if _same(root_info, info):
                return root, root_info, resolved.relative_to(parent).parts
    raise UnsafeFileError(OUTSIDE)


def _refused_folder(dir_fd, name, exc):
    """Refusal of a folder (the root or one in the middle) that did not open: a link in its place is
    `OUTSIDE` (the path would leave the root there); any other failure is `OPEN_FAILED`."""
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return UnsafeFileError(OPEN_FAILED, type(exc).__name__)
    if stat.S_ISLNK(info.st_mode):
        return UnsafeFileError(OUTSIDE)
    return UnsafeFileError(OPEN_FAILED, type(exc).__name__)


def _open_folder_at(dir_fd, name):
    """Descriptor of the folder `name` inside `dir_fd` (or of the path `name`, without it),
    with `O_DIRECTORY|O_NOFOLLOW`."""
    try:
        return _open_at(name, _WALK_FLAGS, dir_fd)
    except OSError as exc:
        raise _refused_folder(dir_fd, name, exc) from None


def _refused_root_part(dir_fd, name, exc):
    """Refusal of a folder on the path of the root that did not open: a link, a folder that is gone or something
    that is not a folder is `OUTSIDE` (the already resolved path changed); the rest is `OPEN_FAILED`."""
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return UnsafeFileError(OUTSIDE)
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return UnsafeFileError(OPEN_FAILED, type(exc).__name__)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return UnsafeFileError(OUTSIDE)
    return UnsafeFileError(OPEN_FAILED, type(exc).__name__)


def open_root(root):
    """Descriptor of the folder `root`, going down from the anchor (`/` or the drive) one name at a time.

    `root` is an already resolved path (without links by construction): each name is opened with
    `O_DIRECTORY|O_NOFOLLOW` relative to the previous folder, so a folder above the root,
    or the root itself, swapped for a link after it was resolved is `OUTSIDE`, like a name
    that is gone or is no longer a folder. POSIX only (`dir_fd`); whoever receives the descriptor
    closes it, and on a refusal the folders opened on the way are already closed.

    Args:
        root: absolute and already resolved path of the root.

    Returns:
        The descriptor of the root.

    Raises:
        UnsafeFileError: `OUTSIDE` (a link, a name that is gone, not a folder, a relative path)
            or `OPEN_FAILED` (another failure to open, with the type of the error).
    """
    path = Path(root)
    if not path.is_absolute():
        raise UnsafeFileError(OUTSIDE)
    try:
        dir_fd = _open_at(path.anchor, _SEARCH_FLAGS)
    except OSError as exc:
        raise UnsafeFileError(OPEN_FAILED, type(exc).__name__) from None
    try:
        for name in path.parts[1:]:
            try:
                child_fd = _open_at(name, _SEARCH_FLAGS, dir_fd)
            except OSError as exc:
                raise _refused_root_part(dir_fd, name, exc) from None
            os.close(dir_fd)
            dir_fd = child_fd
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd


def _open_file_at(dir_fd, name):
    """Descriptor of the file `name` inside `dir_fd`, with the flags of `open_regular`."""
    try:
        return _open_at(name, _READ_FLAGS, dir_fd)
    except OSError as exc:
        raise UnsafeFileError(OPEN_FAILED, type(exc).__name__) from None


def _open_by_component(path, roots, single_link):
    """`open_under` on POSIX: goes down from the root one folder at a time, by the descriptor.

    The root is opened by `open_root`, going down from the anchor one name at a time without following a link
    (it was already resolved: if it or a folder above it is now a link, it is `OUTSIDE`),
    and checked by the descriptor (same device + inode as the `lstat` of the chosen root);
    each folder in the middle is opened with `O_DIRECTORY|O_NOFOLLOW` relative to the previous one, and
    the file with the flags of `open_regular` relative to the last one. No link is followed
    after the root is chosen: swapping a folder in the middle, the root or a folder above it
    for a link, once or many times, before or during the open, never leads to a
    file outside it. Every folder opened on the way down is closed; on a refusal the
    file is closed too."""
    root, root_info, parts = _root_and_parts(path, roots)
    dir_fd = open_root(root)
    try:
        if not _same(os.stat(dir_fd), root_info):  # noqa: PTH116 - stat of the open descriptor (the same as fstat)
            raise UnsafeFileError(CHANGED)
        for name in parts[:-1]:
            child_fd = _open_folder_at(dir_fd, name)
            os.close(dir_fd)
            dir_fd = child_fd
        fd = _open_file_at(dir_fd, parts[-1])
    finally:
        os.close(dir_fd)
    try:
        info = _check_fd(fd, single_link)
    except BaseException:
        os.close(fd)
        raise
    return fd, info


def open_under(path, roots, *, single_link=True):
    """`(fd, stat)` of a regular file inside one of the `roots`, without following a link.

    On POSIX, the open goes down from the root folder by folder (`_open_by_component`): the
    open file is inside the root by construction, not by a check made
    afterwards. Where `os.open` does not take `dir_fd` (Windows), it is `open_regular` +
    `still_under`. On a refusal the descriptor is already closed."""
    if _BY_COMPONENT:
        return _open_by_component(path, roots, single_link)
    fd, info = open_regular(path, single_link=single_link)
    try:
        still_under(path, roots, fd)
    except BaseException:
        os.close(fd)
        raise
    return fd, info


def copy_from_fd(fd, target, cap, *, mode=0o600, hasher=None):
    """Copy from the already checked descriptor to `target`, created exclusively and without following
    a link, with a limit on the bytes actually read; delete the partial target on a failure. With
    `hasher` (a `hashlib` one), each chunk written also goes into it, in the same pass."""
    target = Path(target)
    with effects.op("fs.copy", target) as copying:
        # Where `O_NOFOLLOW` is missing (Windows) `O_EXCL` does not stop a dangling link: the
        # open would create the file at its end. The link is refused as an existing name, on
        # every system, so the answer is the one `O_EXCL` already gives a link on POSIX. A link planted between
        # this check and the open is the window `open_regular` also accepts on Windows.
        if is_link(target):
            raise UnsafeFileError(TARGET_EXISTS)
        try:
            target_fd = os.open(target, _WRITE_FLAGS, mode)
        except FileExistsError:
            raise UnsafeFileError(TARGET_EXISTS) from None
        except OSError as exc:
            raise UnsafeFileError(TARGET_FAILED, type(exc).__name__) from None
        copied = 0
        try:
            with os.fdopen(target_fd, "wb") as out:
                if not mode & 0o077:  # a private copy (the default 0600) gets the private ACL on Windows too
                    effects.make_private(target)
                while chunk := os.read(fd, CHUNK_BYTES):
                    copied += len(chunk)
                    if copied > cap:
                        raise UnsafeFileError(TOO_BIG)
                    out.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
        except BaseException:
            effects.unlink(target, missing_ok=True)
            raise
        copying.set(bytes=copied)
        return copied


def recheck(fd_or_path, st_dev, st_ino, st_size, roots=None):
    """Check, at copy time, that the file is still the same one that was found before.

    With a path, it opens again and returns `(fd, stat)`: the caller copies from that
    descriptor and closes it; with `roots`, the open is the one of `open_under` (the path
    is still inside a root). With a descriptor, it only checks and returns
    `(fd, stat)`, without closing it. A file that was swapped (another `st_dev`/`st_ino`), has
    another size, is no longer regular or got another name on disk is refused.
    """
    if type(fd_or_path) is int:
        fd, info = fd_or_path, _check_fd(fd_or_path, single_link=True)
        owned = False
    elif roots is not None:
        fd, info = open_under(fd_or_path, roots)
        owned = True
    else:
        fd, info = open_regular(fd_or_path)
        owned = True
    if (info.st_dev, info.st_ino, info.st_size) != (st_dev, st_ino, st_size):
        if owned:
            os.close(fd)
        raise UnsafeFileError(CHANGED)
    return fd, info
