"""Single reader of files from outside the core state (PRD §5, "Single reader").

Everything that getbrolls reads from a folder that another person or another program wrote (what comes back
from a bridge in `handoffs/<bridge>/NNN/`, the file that a command copies into the project, the
`--project-dir` folder) goes through here, with the same rules:

1. it goes down from the root that the core chose, one name at a time: a link or a junction in any part is a refusal;
2. it opens without following a link, regular files only; on POSIX, folder by folder through the descriptor
   (`dir_fd` + `O_NOFOLLOW`); on Windows, `lstat` of each part (a junction counts as a link), the
   identity of the file checked on the open descriptor and that of the folders checked again at the end;
3. text requires a single name on disk (`st_nlink == 1`); media may have more (`deliver` makes hardlinks);
4. limits per file, per listing and of depth; it never reads one byte past the limit;
5. text only in UTF-8 without NUL; JSON without a repeated key, without NaN and without deep nesting.

Three errors that the caller never confuses: `Refused` (data refused: `INVALID_DATA`, `reason_code`
`UNSAFE_INPUT` and a short `reason`), `UnreadableError` (I/O: a folder without permission, a faulty disk:
`IO_ERROR`) and `MissingError` (it is not there; the caller decides whether that is a refusal or a wait). A
folder without read permission is never reported as absent. The messages carry only the path relative to the root.
"""

import hashlib
import json
import math
import os
import re
import stat
import unicodedata
from errno import EACCES, EIO, ELOOP, EMFILE, EMLINK, ENFILE, ENODEV, ENXIO, EPERM
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, NamedTuple

from . import _tokens, effects, labels, runtime
from .errors import Refusal, UsageError
from .sdk import safe_copy
from .sdk.files import RESERVED_STEMS
from .sdk.guard import plain_line
from .sdk.names import NAME_RE

MAX_TEXT_BYTES = 256 * 1024  # a .md or a text that goes to the AI (PRD §5)
MAX_JSON_BYTES = 64 * 1024  # a small outside JSON (hyperframes.json, a sidecar)
MAX_COMPONENT_BYTES = 5 * 1024 * 1024  # a component copied to the shelf (logo, whoosh)
MAX_ENTRIES = 5000  # items of a listing
MAX_DEPTH = 8  # folder levels of a listing
MAX_PARTS = 16  # parts of a relative path
MAX_NAME_BYTES = 255  # a file name, in UTF-8 bytes (the common limit of file systems)
UNTRUSTED_LIMIT = 4096  # UTF-8 bytes of `untrusted_text`
JSON_MAX_DEPTH = 32
_CHUNK = 1024 * 1024
_SURROGATE_RE = re.compile("[\ud800-\udfff]")

PHRASES = {
    "bad_name": "path refused (absolute, with '..', '\\', ':', a control character, not in NFC, or a name "
    "reserved by Windows)",
    "link": "is a link or a junction, and getbrolls does not follow links in files that come from outside",
    "not_dir": "a part of the path is not a folder",
    "not_regular": "is not a regular file",
    "hardlinked": "has more than one name on disk (hardlink); copy the file instead of linking it",
    "too_big": "is over the size limit",
    "changed": "changed while it was being read; try again",
    "not_text": "is not UTF-8 text (or has the NUL character)",
    "bad_json": "is not a valid JSON object (a repeated key, NaN or deep nesting also makes it not valid)",
}

# The hint of `UnreadableError` follows the errno of the original failure; no errno, or one not listed: the generic one.
_HINTS: dict[int | None, str] = {
    **dict.fromkeys((EACCES, EPERM), "check the permissions of the folder"),
    **dict.fromkeys((EMFILE, ENFILE), "close other programs or raise the limit of open files"),
    **dict.fromkeys((EIO, ENXIO, ENODEV), "check the disk or the drive"),
    **dict.fromkeys((ELOOP, EMLINK), "there is a link in the path"),
}
_GENERIC_HINT = "check the folder"


def hint_for(number: int | None) -> str:
    """The hint for a read failure with this errno (`None` or unknown: the generic one)."""
    return _HINTS.get(number, _GENERIC_HINT)


# Reparse points that point to another path (an NTFS junction or symbolic link), as in
# `sdk.files.is_link`: the others (an on-demand file of OneDrive) hold their own content.
_LINK_TAGS = frozenset(
    {
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
    }
)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_FILE_FLAGS = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_DIR_FLAGS = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_DIRECTORY", 0)
# Going down through the descriptor needs `dir_fd` in `open`/`stat`, `O_DIRECTORY`/`O_NOFOLLOW` and `scandir` of
# a descriptor (POSIX). Without that (Windows), the descent is by `lstat`, with the identity checked.
_BY_FD = (
    os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and os.scandir in os.supports_fd
    and hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
)


class Refused(Refusal):
    """Outside file or folder refused: a short `reason` (`link`, `too_big`…), `rel` relative to the root."""

    def __init__(self, reason: str, rel: str):
        super().__init__(f"{rel or '.'}: {PHRASES[reason]}.", reason_code="UNSAFE_INPUT")
        self.reason = reason
        self.rel = rel

    def __reduce__(self) -> tuple[Any, ...]:
        # `errors.Refusal.__reduce__` rebuilds from the message; here the state is `reason` and `rel` (pickle, copy).
        return (type(self), (self.reason, self.rel))


class UnreadableError(OSError):
    """The file or folder exists and could not be read (permission, disk): `IO_ERROR`, never "absent".

    `errno` is that of the original failure (`None` when there was none) and chooses the hint of the message.

    `own_message`: the message already names `rel` (a label relative to the root, without a machine path) and has
    the hint chosen by the errno; whoever builds the error text of a command keeps it, instead of replacing it
    with the generic sentence of the errno (`runtime._classify_audited_error`)."""

    own_message = True

    def __init__(self, rel: str, type_name: str, errno: int | None = None):
        super().__init__(f"{rel or '.'}: could not read it ({type_name}); {hint_for(errno)}.")
        self.rel = rel
        self.type_name = type_name
        self.errno = errno  # a single argument in `OSError` leaves `errno` empty and `str` equal to the message

    def __reduce__(self) -> tuple[Any, ...]:
        # `OSError` would rebuild from the message; here the state is `rel`, `type_name` and `errno` (pickle, copy).
        return (type(self), (self.rel, self.type_name, self.errno))


class MissingError(ValueError):
    """There is nothing at `rel` (or a folder of the path is missing)."""

    def __init__(self, rel: str):
        super().__init__(f"{rel or '.'}: it is not there.")
        self.rel = rel


class Entry(NamedTuple):
    """An item of `list_under`: `kind` is `file`, `dir`, `link` or `other`; `size` only for `file`.

    `name_ok` is false when the name on disk does not pass the rules of `parts_of`: `rel` then has the
    name with each control character replaced by U+FFFD, and a folder like that is not opened."""

    rel: str
    kind: str
    size: int | None
    name_ok: bool


class Listing(NamedTuple):
    """`entries` in name order, folder by folder; `complete` is false when a limit cut the list."""

    entries: tuple[Entry, ...]
    complete: bool


class Copied(NamedTuple):
    """What `copy_under` wrote: sha256 of the bytes read (the same ones written) and how many there were."""

    sha256: str
    bytes: int


def name_problem(name: str) -> bool:
    """`True` when `name` is not usable as one part of an outside path."""
    return (
        name in ("", ".", "..")
        or len(name.encode("utf-8", "surrogatepass")) > MAX_NAME_BYTES
        or "\\" in name
        or ":" in name
        or name != unicodedata.normalize("NFC", name)
        or any(unicodedata.category(char)[0] == "C" for char in name)
        or name.endswith((".", " "))
        or name.split(".", 1)[0].upper() in RESERVED_STEMS
    )


def parts_of(rel: str) -> tuple[str, ...]:
    """Parts of `rel` (POSIX, relative to the root; `""` is the root itself) or `Refused("bad_name")`."""
    if type(rel) is not str:
        raise Refused("bad_name", "")
    if rel == "":
        return ()
    parts = tuple(rel.split("/"))
    if len(parts) > MAX_PARTS or any(name_problem(part) for part in parts):
        raise Refused("bad_name", _shown_name(rel))
    return parts


def _shown_name(name: str) -> str:
    return "".join("�" if unicodedata.category(char)[0] == "C" else char for char in name[:240])


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in _LINK_TAGS


def _classify(exc: OSError, dir_fd, name, rel: str, *, want_dir: bool) -> Exception:
    """The right refusal for an open that failed: it looks at the item without following a link."""
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return MissingError(rel)
    except OSError as again:
        return UnreadableError(rel, type(again).__name__, again.errno)
    if _is_link(info):
        return Refused("link", rel)
    if want_dir and not stat.S_ISDIR(info.st_mode):
        return Refused("not_dir", rel)
    return UnreadableError(rel, type(exc).__name__, exc.errno)


def _open_at(name, flags, dir_fd, rel, *, want_dir):
    try:
        # effect-exempt: read-only opens of the walk (folder and read flags only, never a write flag)
        return os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        raise _classify(exc, dir_fd, name, rel, want_dir=want_dir) from None


def _walk_fd(root: Path, parts: tuple[str, ...]) -> int:
    """Descriptor of the folder `root/parts...`, opened part by part without following a link."""
    fd = _open_at(str(root), _DIR_FLAGS, None, "", want_dir=True)
    try:
        for index, name in enumerate(parts):
            child = _open_at(name, _DIR_FLAGS, fd, "/".join(parts[: index + 1]), want_dir=True)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _lstat(path: Path, rel: str) -> os.stat_result:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        raise MissingError(rel) from None
    except OSError as exc:
        raise UnreadableError(rel, type(exc).__name__, exc.errno) from None


def _walk_path(root: Path, parts: tuple[str, ...]) -> list[tuple[Path, tuple[int, int]]]:
    """Without `dir_fd` (Windows): `lstat` of the root and of each folder; returns (folder, identity) of each one."""
    seen = []
    for index in range(len(parts) + 1):
        current = root.joinpath(*parts[:index])
        rel = "/".join(parts[:index])
        info = _lstat(current, rel)
        if _is_link(info):
            raise Refused("link", rel)
        if not stat.S_ISDIR(info.st_mode):
            raise Refused("not_dir", rel)
        seen.append((current, (info.st_dev, info.st_ino)))
    return seen


def _recheck(seen, rel: str) -> None:
    """The folders of the path are the same as at the start (none was replaced by a link midway)."""
    for path, identity in seen:
        info = _lstat(path, rel)
        if _is_link(info) or (info.st_dev, info.st_ino) != identity:
            raise Refused("changed", rel)


def _open_file(root: Path, rel: str):
    """`(fd, folders to check again)` of the file `root/rel`, without following a link in any part."""
    parts = parts_of(rel)
    if not parts:
        raise Refused("not_regular", rel)
    if _BY_FD:
        folder = _walk_fd(root, parts[:-1])
        try:
            return _open_at(parts[-1], _FILE_FLAGS, folder, rel, want_dir=False), []
        finally:
            os.close(folder)
    seen = _walk_path(root, parts[:-1])
    leaf = seen[-1][0] / parts[-1]
    info = _lstat(leaf, rel)
    if _is_link(info):
        raise Refused("link", rel)
    if stat.S_ISDIR(info.st_mode):
        # Windows: `os.open` of a folder fails with EACCES; that means "not a regular file", not "permission denied".
        raise Refused("not_regular", rel)
    try:
        fd = os.open(leaf, _FILE_FLAGS)
    except OSError as exc:
        raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
    try:
        held = os.fstat(fd)
    except OSError as exc:
        os.close(fd)
        raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
    if (held.st_dev, held.st_ino) != (info.st_dev, info.st_ino):
        os.close(fd)
        raise Refused("changed", rel)
    return fd, seen


def _checked(fd: int, rel: str, max_bytes: int, single_link: bool) -> os.stat_result:
    try:
        info = os.fstat(fd)
    except OSError as exc:
        raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
    if not stat.S_ISREG(info.st_mode):
        raise Refused("not_regular", rel)
    if single_link and info.st_nlink != 1:
        raise Refused("hardlinked", rel)
    if info.st_size > max_bytes:
        raise Refused("too_big", rel)
    return info


def _read_capped(fd: int, rel: str, max_bytes: int) -> bytes:
    data = bytearray()
    while len(data) <= max_bytes:
        try:
            chunk = os.read(fd, min(_CHUNK, max_bytes + 1 - len(data)))
        except OSError as exc:
            raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
        if not chunk:
            return bytes(data)
        data += chunk
    raise Refused("too_big", rel)


def open_under(root: Path, rel: str, *, max_bytes: int, single_link: bool = True) -> bytes:
    """The bytes of the file `root/rel`, read without following a link, up to `max_bytes`.

    `root` is an absolute, resolved folder that the core chose (the project, the folder where the person
    saved the file); `rel` is POSIX, relative to it. `single_link=False` only for media."""
    fd, seen = _open_file(Path(root), rel)
    try:
        _checked(fd, rel, max_bytes, single_link)
        data = _read_capped(fd, rel, max_bytes)
    finally:
        os.close(fd)
    _recheck(seen, rel)
    return data


def text_under(root: Path, rel: str, *, max_bytes: int = MAX_TEXT_BYTES) -> str:
    """UTF-8 text (BOM removed) of `root/rel`, without NUL; a single name on disk."""
    raw = open_under(root, rel, max_bytes=max_bytes)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused("not_text", rel) from None
    if "\x00" in text:
        raise Refused("not_text", rel)
    return text


def _no_repeats(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(key)
        found[key] = value
    return found


def _no_constant(name):
    raise ValueError(name)


def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text[:32])
    return number


def _no_surrogates(value) -> None:
    """`ValueError` if a key or a text has a lone surrogate (U+D800..U+DFFF), without recursion."""
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if _SURROGATE_RE.search(current):
                raise ValueError("surrogate")
        elif isinstance(current, dict):
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def _depth(value) -> int:
    deepest, stack = 0, [(value, 1)]
    while stack:
        current, level = stack.pop()
        if isinstance(current, (dict, list)):
            deepest = max(deepest, level)
            stack.extend((item, level + 1) for item in (current.values() if isinstance(current, dict) else current))
    return deepest


def json_under(root: Path, rel: str, *, max_bytes: int = MAX_JSON_BYTES) -> dict:
    """The JSON object of `root/rel`: no repeated key, no NaN/Infinity (`1e999` too),
    no lone surrogate and no more than 32 levels."""
    text = text_under(root, rel, max_bytes=max_bytes)
    try:
        value = json.loads(text, object_pairs_hook=_no_repeats, parse_constant=_no_constant, parse_float=_finite_float)
        _no_surrogates(value)
    except (ValueError, RecursionError):
        raise Refused("bad_json", rel) from None
    if not isinstance(value, dict) or _depth(value) > JSON_MAX_DEPTH:
        raise Refused("bad_json", rel)
    return value


def _entry(rel: str, info: os.stat_result, name_ok: bool) -> Entry:
    if _is_link(info):
        return Entry(rel, "link", None, name_ok)
    if stat.S_ISDIR(info.st_mode):
        return Entry(rel, "dir", None, name_ok)
    if stat.S_ISREG(info.st_mode):
        return Entry(rel, "file", info.st_size, name_ok)
    return Entry(rel, "other", None, name_ok)


def _scan(where: int | Path, rel: str):
    """`[(name, stat without following a link)]` of a folder (descriptor or path), in name order.

    On Windows the `stat` of `scandir` comes without `st_dev`/`st_ino`; for a subfolder `lstat` brings them,
    and that is the identity that its visit checks."""
    try:
        with os.scandir(where) as found:
            items = [(item.name, _scanned(item, where)) for item in found]
    except OSError as exc:
        raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
    return sorted(items, key=lambda pair: pair[0])


def _scanned(item, where: int | Path) -> os.stat_result:
    info = item.stat(follow_symlinks=False)
    if info.st_ino == 0 and stat.S_ISDIR(info.st_mode) and not isinstance(where, int):
        return os.lstat(item.path)
    return info


class _Walk(NamedTuple):
    """What a listing accumulates: the items, the folders to visit and the two limits.

    The queue holds `(parts, rel, level, identity)` of each child folder, never an open descriptor."""

    found: list[Entry]
    queue: list
    max_entries: int
    max_depth: int


def _visit(where: int | Path, parts: tuple[str, ...], prefix: str, level: int, walk: _Walk) -> bool:
    """Put the items of a folder in `walk.found` and the child folders, by name, in `walk.queue`.

    The child does not open here: it enters the queue with the identity that the parent saw and opens on its
    turn (`_open_folder`). Returns whether nothing was cut; with the list full, it stops at once and returns
    `False`."""
    whole = True
    for name, info in _scan(where, prefix):
        if len(walk.found) == walk.max_entries:
            return False
        name_ok = not name_problem(name)
        child = f"{prefix}/{_shown_name(name)}" if prefix else _shown_name(name)
        entry = _entry(child, info, name_ok)
        walk.found.append(entry)
        if entry.kind != "dir":
            continue
        if level >= walk.max_depth or not name_ok:
            whole = False
        else:
            walk.queue.append(((*parts, name), child, level + 1, (info.st_dev, info.st_ino)))
    return whole


def _open_folder(
    root: Path, parts: tuple[str, ...], rel: str, identity: tuple[int, int] | None
) -> tuple[int | Path, list]:
    """`(descriptor or path, folders to check again)` of `root/parts`, without following a link in any part.

    With `identity`, the opened folder must be the one that the parent listed; another is `Refused("changed")`."""
    if _BY_FD:
        fd = _walk_fd(root, parts)
        try:
            held = os.fstat(fd)
        except OSError as exc:
            os.close(fd)
            raise UnreadableError(rel, type(exc).__name__, exc.errno) from None
        if identity is not None and (held.st_dev, held.st_ino) != identity:
            os.close(fd)
            raise Refused("changed", rel)
        return fd, []
    seen = _walk_path(root, parts)
    if identity is not None and seen[-1][1] != identity:
        raise Refused("changed", rel)
    return seen[-1][0], seen


def list_under(root: Path, rel: str = "", *, max_entries: int = MAX_ENTRIES, max_depth: int = MAX_DEPTH) -> Listing:
    """What is in `root/rel`, without following a link: links are listed (`kind: link`), never opened.

    Each folder opens on its turn, from the root, and closes before the next one: at most two open
    descriptors (the folder and the copy that `scandir` makes), however wide or deep the tree is. The opened
    folder must be the one that the parent listed (otherwise `Refused("changed")`). A folder below `max_depth`
    levels is not opened and the list stops at `max_entries`, without opening any other folder; in both cases
    `complete` comes out false. A folder without read permission is `UnreadableError`."""
    root = Path(root)
    walk = _Walk([], [(parts_of(rel), rel, 1, None)], max_entries, max_depth)
    complete = True
    start = None
    while walk.queue:
        parts, prefix, level, identity = walk.queue.pop(0)
        where, seen = _open_folder(root, parts, prefix, identity)
        try:
            start = start or seen
            whole = _visit(where, parts, prefix, level, walk)
        finally:
            if isinstance(where, int):
                os.close(where)
        if seen:
            _recheck(seen, prefix)
        complete = complete and whole
        if not whole and len(walk.found) >= max_entries:
            break
    if start:
        _recheck(start, rel)
    return Listing(tuple(walk.found), complete)


def copy_under(src_root: Path, rel: str, dest: Path, *, max_bytes: int, single_link: bool = False) -> Copied:
    """Copy `src_root/rel` to `dest` (new, never over a file) through the descriptor, with the sha256 in the same pass.

    The bytes written are the bytes read and hashed: there is no second open by path that a link swapped in
    midway could divert. On an error, `dest` does not remain."""
    fd, seen = _open_file(Path(src_root), rel)
    digest = hashlib.sha256()
    try:
        _checked(fd, rel, max_bytes, single_link)
        try:
            copied = safe_copy.copy_from_fd(fd, dest, max_bytes, mode=0o644, hasher=digest)
        except safe_copy.UnsafeFileError as exc:
            if exc.reason == safe_copy.TOO_BIG:
                raise Refused("too_big", rel) from None
            if exc.reason == safe_copy.TARGET_EXISTS:
                raise ValueError(f"{Path(dest).name} already exists: getbrolls does not write over it.") from None
            raise OSError(f"Could not create {Path(dest).name} ({exc.type_name}).") from None
    finally:
        os.close(fd)
    try:
        _recheck(seen, rel)
    except (Refused, MissingError, UnreadableError):
        effects.unlink(dest, missing_ok=True)
        raise
    return Copied(digest.hexdigest(), copied)


def project_dir(project: Path, value: str) -> str:
    """`--project-dir`: a folder INSIDE the project, relative, without a link in any part (spec §3.1).

    Returns the normalized POSIX path. An absolute path, one with `..`, one outside the name rules or one with
    a link or a file on the way is a usage error (`UsageError`, exit 2). A folder that does not exist yet
    passes: whoever reads it decides (the command that waits for a bridge keeps waiting)."""
    typed = plain_line(str(value), limit=120)
    normalized = str(value).strip().replace("\\", "/").rstrip("/")
    if not normalized or PurePosixPath(normalized).is_absolute() or PureWindowsPath(str(value)).drive:
        raise UsageError(f"--project-dir {typed!r}: use a relative folder, inside the project.")
    try:
        parts = parts_of(normalized)
    except Refused:
        raise UsageError(f"--project-dir {typed!r}: {PHRASES['bad_name']}.") from None
    try:
        if _BY_FD:
            os.close(_walk_fd(Path(project), parts))
        else:
            _walk_path(Path(project), parts)
    except MissingError:
        return "/".join(parts)
    except Refused as exc:
        raise UsageError(f"--project-dir {typed!r}: {exc.rel} {PHRASES[exc.reason]}.") from None
    return "/".join(parts)


def _cut(text: str, limit: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[: limit - 3].decode("utf-8", "ignore").rstrip() + "…"


_WORD_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


_PATH_START = re.compile(r"[A-Za-z]:[\\/]|[A-Za-z][A-Za-z0-9+.-]*://")  # a drive or a scheme: never glued to a word


# The redactor's own patterns, so the guard below cannot drift from them: the keywords it anchors at a word start
# (`password=`, `Token:`, `Cookie:`) and the `Bearer`/`Basic` credential.
_BEARER_PATTERN = runtime._BEARER_PATTERN  # pylint: disable=protected-access
_KEYWORD_PATTERNS = (_tokens._QUERY_SECRET, _tokens._LABEL, runtime._HEADER_PATTERN, _BEARER_PATTERN)  # pylint: disable=protected-access
_KEYWORD_PROBE = 300  # characters after the run that the keyword patterns look at
_LEFT_WORD = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{5,6}\Z")


def _hides_a_keyword(out: list[str], text: str, end: int) -> bool:
    """`True` if deleting the invisible character would hide a keyword from the redactor: the text after it starts
    with one (`password=`, `senha:`, `Cookie:`) and it would lose the word boundary, or the text before it ends in
    `Bearer`/`Basic` and the value would lose the space (or the text after it starts with `Bearer`/`Basic`). The
    invisible characters of the probed part count as a space, as they would later. With a space in its place, the
    redactor sees what it saw before."""
    probe = " " + "".join(" " if _is_invisible(char) else char for char in text[end : end + _KEYWORD_PROBE])
    if any(pattern.match(probe, 1) for pattern in _KEYWORD_PATTERNS):
        return True
    word = _LEFT_WORD.search("".join(out[-7:]))
    return word is not None and _BEARER_PATTERN.fullmatch(word.group() + " x") is not None


def _is_invisible(char: str) -> bool:
    return char == "\x00" or unicodedata.category(char) == "Cf"


def _joined_visible(text: str) -> str:
    """`text` without NUL or a format character (category Cf: zero width, bidi, BOM, soft hyphen) between
    two letters, digits, `_` or `-`: they are deleted, so that a secret split by them comes back whole to the redactor.
    Anywhere else, or before a drive letter (`C:\\`) or a scheme (`https://`), they become a space,
    so that a path or a URL does not stick to the previous word and escape `labels.outside` and the redactor.
    They also become a space before a secret keyword (`password=`, `Token:`) and after `Bearer`/`Basic`:
    without the boundary, the redactor would not recognize them."""
    out: list[str] = []
    index, size = 0, len(text)
    while index < size:
        if not _is_invisible(text[index]):
            out.append(text[index])
            index += 1
            continue
        end = index
        while end < size and _is_invisible(text[end]):
            end += 1
        joins = bool(out) and out[-1] in _WORD_CHARS and end < size and text[end] in _WORD_CHARS
        joins = joins and not _PATH_START.match(text, end) and not _hides_a_keyword(out, text, end)
        if not joins:
            out.append(" ")
        index = end
    return "".join(out)


def untrusted_text(raw: bytes | str, *, origin: str, limit: int = UNTRUSTED_LIMIT) -> dict:
    """Outside text as DATA: `{"origin", "body"}`, one paragraph of up to `limit` UTF-8 bytes.

    It redacts before it cuts: the cleanup and the redactor see a window of `limit * 4` characters and only then
    does the cut in bytes happen, so that no piece of a secret is left at the edge. If the window cut the text,
    its last word goes too (a text of a single word, longer than the window, becomes an empty body):
    the redactor shortens what it matches, and the piece of a secret cut by the window would fall inside the final cut.
    The redactor covers one-word secrets; a secret of several words cut by the window can leave a piece.
    NUL and a format character (zero width, bidi, BOM, soft hyphen) between two letters, digits, `_` or `-`
    are deleted, not replaced by a space: a secret split by one of them still matches; anywhere else they become a
    space, so that a path or a URL does not stick to the previous word. Invalid bytes become U+FFFD; the
    other control characters and the line breaks become a space; a secret (also the one of a quoted key,
    JSON or dict) and a URL are redacted by `runtime.redact_diagnostic`; an absolute path, by `labels.outside`.
    It is never an order: whoever shows it says where it came from (`origin`, an id)."""
    if type(origin) is not str or not NAME_RE.fullmatch(origin):
        raise ValueError("untrusted_text: origin must be an id (a-z, 0-9, _).")
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    window = limit * 4
    clean = plain_line(_joined_visible(text[:window]), limit=window)
    if len(text) > window:
        # the window cut the end of the text, maybe in the middle of a secret: the redactor no longer
        # matches the piece that is left, and it can still shorten the text before it (a URL, a long key) and bring it
        # into the final cut. The last word always goes, whatever the size of what came before.
        clean = clean.rpartition(" ")[0]
    text = labels.outside(runtime.redact_diagnostic(clean, limit=None))
    return {"origin": origin, "body": _cut(text, limit)}
