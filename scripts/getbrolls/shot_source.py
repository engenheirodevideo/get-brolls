"""Is the file that `fetch` would collect an approved shot from still there? `status` asks it before it says `fetch`."""

import hashlib
import os
import re
import stat

from . import delivery_plan, layout
from .models import approval_in_force

# Up to this size the bytes are compared, which takes a moment. A larger file is left for `fetch` to read, and
# `status` goes by what the manifest says.
QUICK_TO_READ = 64 * 1024 * 1024
_BLOCK = 1024 * 1024
_WINDOWS_DISK = re.compile(r"[A-Za-z]:[\\/](?![\\/])")
# `O_NONBLOCK`: a FIFO in the place of the file is refused at once, and `status` never waits for one.
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


def clip_lost(project, c):
    """Is the clip that was collected for this shot no longer in the project as it was approved?"""
    output = c.get("output") or {}
    if not output.get("path"):
        return False
    if delivery_plan.of_another_file(c):
        return True
    return layout.clip_state(project, output, compare=not output.get("verified")) in ("missing", "changed")


def lost_sources(ledger):
    """`{id: reason}` of the approved shots that `fetch` would refuse because the file that it needs is gone.

    The reasons are `original_missing`, `original_edited` and `original_changed` (another shot has the new version)
    for a file of the person; `copy_missing` and `copy_changed` for the one that `preview` brought from a source.
    """
    from .fetch_commands import reads_the_source

    recorded, read, lost = _recorded(ledger.data["items"]), {}, {}
    for c in ledger.data["items"]:
        if not (_file(c) and approval_in_force(c)):
            continue
        if (c.get("output") or {}).get("path") and not clip_lost(ledger.root.parent, c):
            continue
        reason = _reason(c, recorded[c["local_path"]], read)
        if reason and reads_the_source(ledger, c):
            lost[c["id"]] = reason
    return lost


def _file(c):
    """The path of the working file of `c`, or None: the manifest may have been edited by hand."""
    path = c.get("local_path")
    return path if isinstance(path, str) and path else None


def _recorded(items):
    """`{path: sha256 of each shot of that file}`, in the order of the manifest."""
    recorded = {}
    for c in items:
        if path := _file(c):
            recorded.setdefault(path, []).append(c.get("local_sha256"))
    return recorded


def _reason(c, versions, read):
    path, approved = c["local_path"], c.get("local_sha256")
    if path not in read:
        read[path] = _now(path)
    # A file that nobody read has the content of the last shot that was recorded from it.
    there = read[path] or versions[-1]
    if there == approved:
        return None
    if there == "missing":
        return "original_missing" if c["provider"] == "local" else "copy_missing"
    if c["provider"] != "local":
        return "copy_changed"
    return "original_changed" if there in versions else "original_edited"


def _on_this_computer(path, windows=os.name == "nt"):
    """Can `path` only lead to a disk of this computer? On Windows that is a letter, a colon and a slash: every other
    form (`\\\\server`, `\\\\?\\UNC`, `\\??\\UNC`, a path with no drive) can make the system sign in to a server."""
    if windows:
        return _WINDOWS_DISK.match(path) is not None
    return not path.replace("\\", "/").startswith(("//", "/??/"))


def _now(path):
    """The sha256 of the file, `missing`, or None for one that `status` does not read.

    That is a file that is large, that is not a regular file, that the system does not let anybody read, or that is on
    another computer (`\\\\server\\folder`): a project that came from somebody else must not make `status` call it.
    """
    if not _on_this_computer(path):
        return None
    try:
        file = os.open(path, _READ_FLAGS)
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except (OSError, ValueError):
        return None
    try:
        return _digest_if_quick(file)
    except OSError:
        return None
    finally:
        os.close(file)


def _digest_if_quick(file):
    """The sha256 of the open `file`, or None when it is not a regular file or has more bytes than `QUICK_TO_READ`."""
    if not stat.S_ISREG(os.fstat(file).st_mode):
        return None
    found, left = hashlib.sha256(), QUICK_TO_READ
    while block := os.read(file, _BLOCK):
        left -= len(block)
        if left < 0:
            return None
        found.update(block)
    return found.hexdigest()
