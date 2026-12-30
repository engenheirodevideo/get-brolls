"""Test mechanics that differ between operating systems, in one place."""

import os
import stat
from pathlib import Path

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import


def unlink_frozen(path):
    """Delete a file that the delivery froze (read-only), the way the person would delete it.

    On POSIX a file without the write bit can still be deleted; on Windows the read-only attribute prevents it,
    and the hardlink of the delivery shares it with the clip in `brolls/`. So on Windows the write permission
    is restored first. Of a link, the permission is the one of the link itself: `chmod` changes that one up to
    Python 3.12, and the file that it leads to from 3.13 on."""
    path = Path(path)
    if os.name == "nt" and path.is_symlink() and os.chmod in os.supports_follow_symlinks:
        path.chmod(stat.S_IWRITE | stat.S_IREAD, follow_symlinks=False)
    elif os.name == "nt":
        path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.unlink()


def link_target(path):
    """Where the link `path` leads, as it was written: Windows gives a full path back with `\\\\?\\` before it."""
    return Path(str(Path(path).readlink()).removeprefix("\\\\?\\"))
