"""File and path checks that several parts of the SDK share.

Leaf module: it only uses the standard library. `loader`, `api`, `safe_copy`,
`resolvers`, `install`, `exporters` and (outside the SDK) `export` import from here without
creating a cycle between them. Nothing here is a public contract: `getbrolls.sdk` does not
export these names.
"""

import errno
import os
import re
import stat
from pathlib import Path

from .._paths import strict_is_file

# Operating system junk file that appears on its own (Finder/Explorer opened the folder): counting
# it in the hash would suspend the plugin over a file that nobody wrote on purpose. It stays
# outside the hash, and that is why `install` never materializes it: the code of the plugin
# can neither read nor run these names, nor the top-level `.git` (docs/SDK.md).
JUNK_FILENAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
# Only the TOP-LEVEL `.git` (the one from a `git pull`/clone of the plugin folder itself) stays outside
# the hash: it is version control metadata, not content that the loader runs.
TOP_LEVEL_VCS = ".git"


# Git LFS pointer: a small text file in place of the real content, which only the
# `smudge` of LFS (never run by `install`) would replace with the binary. A plugin
# like that would arrive with the pointer, not with the file: refused at install.
LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1\n"
LFS_POINTER_MAX_BYTES = 1024


def is_lfs_pointer(head, size):
    """Is `head` (the first bytes of a file of `size` bytes) a Git LFS pointer?"""
    return size <= LFS_POINTER_MAX_BYTES and head.startswith(LFS_POINTER_PREFIX)


def counted_files(folder):
    """(relative path, path) of each file that goes into the hash, in a stable order.

    It sorts by `rel.parts` (a tuple of `str`, component by component), not by the
    `Path` itself: in the real `WindowsPath`, `Path.__lt__` compares without telling
    uppercase from lowercase, which would change the order (and therefore the hash) between
    Windows and POSIX for the same content. `.parts` is plain text on any operating
    system, so the tuple comparison is already by code point, and it gives the
    SAME order that the old `sorted(Path...)` already gave on POSIX (`sub/x.py`
    before `sub.py`, because the tuple compares `"sub"` with `"sub.py"` before it
    looks at the rest of the path): no plugin pin on POSIX changes with this
    fix. Sorting by the whole string (`rel.as_posix()`) was tried before and
    dropped: it inverts that pair (`.` comes before `/` in the comparison of the whole
    string), which would change pins on POSIX too, not only on Windows."""
    candidates = []
    for path in folder.rglob("*"):
        rel = path.relative_to(folder)
        # Filter before the `stat`: what the hash drops (operating system junk, the top-level `.git`) is never
        # checked, and a file of it that does not open does not bring down the list.
        if rel.name in JUNK_FILENAMES or rel.parts[0] == TOP_LEVEL_VCS:
            continue
        if not strict_is_file(path):
            continue
        candidates.append((rel, path))
    candidates.sort(key=lambda item: item[0].parts)
    yield from candidates


# Reparse points that are a "name surrogate": they point to another path, like a
# link: the junction (MOUNT_POINT) and the NTFS symbolic link. The other reparse
# points (OneDrive on-demand file, deduplication) hold their own content and take
# nothing out of the hash; treating them as a link would make every plugin in a
# synced folder `invalid`. The constants only exist in the `stat` of Windows.
_NAME_SURROGATE_TAGS = frozenset(
    {
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
    }
)


def is_link(path, windows=None):
    """Symbolic link, or NTFS junction (which is not `is_symlink()`).

    On Windows, besides `is_symlink()` and `Path.is_junction()` (3.12+), it checks the
    `st_reparse_tag` of the `lstat`, which finds the junction on 3.11 too. Only the
    "name surrogate" tags count; the `FILE_ATTRIBUTE_REPARSE_POINT` bit alone does not.
    On POSIX, `is_symlink()` is enough."""
    # lenient: shared link test; callers stat the path with the strict helpers next
    if path.is_symlink():
        return True
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return False
    # lenient: Path.is_junction exists only on 3.12+; this getattr is the version probe
    is_junction = getattr(path, "is_junction", None)
    if is_junction is not None and is_junction():
        return True
    try:
        tag = getattr(os.lstat(path), "st_reparse_tag", 0)
    # lenient: reparse-tag probe on Windows: a path it cannot lstat is no junction
    except OSError:
        return False
    return tag in _NAME_SURROGATE_TAGS


def refuse_link(path):
    """`OSError(ELOOP)`, like the POSIX `O_NOFOLLOW`, if `path` is a link: Windows does not have that flag."""
    if is_link(Path(path)):
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path))


# File name that the route can ask for inside the working folder: no slash,
# no `..`, no dot at the start (no hidden file and no path).
FILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

# Names reserved by Windows (case-insensitive): even in a project that runs on
# Linux/macOS, the file can end up synced to or opened on a Windows machine,
# where "CON.mp4"/"con"/"LPT1.txt" are not normal files. `stem` = the part before
# the first dot. The superscript digits (`COM¹`, `LPT³`) are ports there too.
_PORT_DIGITS = (*"0123456789", "¹", "²", "³")
RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{n}" for n in _PORT_DIGITS}
    | {f"LPT{n}" for n in _PORT_DIGITS}
)


def bad_file_name(name):
    """`True` when `name` does not work as a file name inside the workdir of the route."""
    if not isinstance(name, str) or not FILE_NAME_RE.fullmatch(name) or ".." in name or name.endswith("."):
        return True
    stem = name.split(".", 1)[0]
    return stem.upper() in RESERVED_STEMS


def _same(a, b):
    try:
        return Path(a).samefile(b)
    except OSError:
        return False


def _too_broad(root):
    """Is the resolved root the root of a disk (a mount point included, such as
    `/Volumes/Backup`), the home folder or a folder that contains it? It compares the
    real file (`samefile`), not the text: this covers a link, a firmlink and a disk
    that is not case-sensitive."""
    # lenient: mount probe: a root it cannot stat is not taken for a mount; using it later raises
    if root == Path(root.anchor) or os.path.ismount(root):
        return True
    try:
        home = Path.home().resolve()
    except (RuntimeError, OSError):
        return False
    parts = home.parts
    return any(_same(root.joinpath(*parts[i:]), home) for i in range(1, len(parts) + 1))


def walk_leaves(value, where, *, keys_of_any_type=False):
    """Depth-first walk over `value` (dict/list/tuple), yielding (position, leaf) for
    each node that is not a container: dict and list/tuple only open the way, they are never a leaf.

    The key of a dict also gets a position of its own (`<key>`), to find a problem in the
    name of the field, not only in the value; by default only when the key is a `str` (a key that is
    not text is never what the callers look for). `keys_of_any_type=True` removes that guard: it is
    used by whoever already took every key before this function existed, so as not to change
    behavior. Stack order (LIFO): the caller sorts the result if the order matters.
    """
    stack = [(where, value)]
    while stack:
        position, item = stack.pop()
        if type(item) is dict:
            for key, child in item.items():
                label = f"{position}[{key!r}]"
                stack.append((label, child))
                if keys_of_any_type or type(key) is str:
                    stack.append((f"{label}<key>", key))
        elif type(item) in (list, tuple):
            stack.extend((f"{position}[{index}]", child) for index, child in enumerate(item))
        else:
            yield position, item


def resolved_roots(paths):
    """`([(entry as written, resolved root)...], entries ignored for being too broad)`.

    Only an entry that is absolute on THIS system goes in (after expanding `~`)."""
    pairs, ignored = [], []
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            continue
        resolved = path.resolve()
        if _too_broad(resolved):
            ignored.append(raw)
        else:
            pairs.append((raw, resolved))
    return pairs, ignored


def checked_roots(paths):
    """`(resolved roots that count, entries ignored for being too broad)`."""
    pairs, ignored = resolved_roots(paths)
    return [resolved for _raw, resolved in pairs], ignored
