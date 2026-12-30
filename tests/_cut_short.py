"""Stop a run of the package in the middle, as a SIGKILL or a power cut does.

An audit hook sees every change of a file before it happens. From the chosen change on, each one is refused with an
exception that no `except` of the package takes: the code that puts things back can do nothing either.
"""

import os
import sys

_CHANGES = {
    *("os.rename", "os.link", "os.symlink", "os.remove", "os.mkdir", "os.rmdir", "os.chmod"),
    *("open", "shutil.copyfile"),
}


class CutShortError(BaseException):
    """The process is gone."""


class _Watch:
    """What the hook looks at. A hook stays until the process ends, so there is one, and it is asleep between runs."""

    root: str | None = None
    left = 0
    installed = False

    @classmethod
    def hook(cls, event, args):
        if cls.root is None or event not in _CHANGES or not cls._writes(event, args):
            return
        if any(cls.root in os.fsdecode(arg) for arg in args if isinstance(arg, (str, bytes, os.PathLike))):
            cls.left -= 1
            if cls.left <= 0:
                raise CutShortError

    @staticmethod
    def _writes(event, args):
        flags = args[2] if event == "open" else os.O_WRONLY
        return bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))


def cut_short(root, change, run):
    """Call `run`, which dies right before its `change`-th change of a file under `root`. Returns whether it did."""
    if not _Watch.installed:
        sys.addaudithook(_Watch.hook)
        _Watch.installed = True
    _Watch.root, _Watch.left = str(root), change
    try:
        run()
    except CutShortError:
        return True
    finally:
        _Watch.root = None
    return False
