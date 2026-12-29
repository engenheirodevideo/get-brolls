"""Is the file that `fetch` or `preview` would read still there, as it was recorded? `status` asks it before it names
one of them."""

import hashlib
import math
import os
import re
import stat
from collections import namedtuple
from datetime import datetime
from pathlib import Path

from . import delivery_plan, layout
from .config import CAP_EPSILON, settings
from .models import approval_in_force
from .summaries import STAGE_TESTS

# How many bytes `status` reads at most in the files that wait their turn. The one that `fetch` would collect next is
# read whatever its size, when anything touched it since it was recorded.
READ_AT_MOST = 128 * 1024 * 1024
_BLOCK = 1024 * 1024
_WINDOWS_DISK = re.compile(r"[A-Za-z]:[\\/](?![\\/])")
# `O_NONBLOCK`: a FIFO that takes the place of the file at the last moment never makes `status` wait.
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_MISSING, _NO_FILE = "missing", "not a file"
# Some disks keep the time of a file in steps of two seconds.
_CLOCK_STEP_S = 2
# A file that is only in the cloud (macOS): reading it would download it.
_ONLY_IN_THE_CLOUD = 0x40000000
# On Windows `st_ctime` is when the file was created: an older file moved to the place of this one has no newer time.
_TIMES_SHOW_A_MOVE = os.name != "nt"

# `lost`: {id: reason} of the approved shots that `fetch` would refuse because the file that it needs is gone.
# `drafts`: the same of the shots that `preview` would refuse: nobody has seen them, or the person asked for a change.
# `now`: {id: sha256} of what the file of each of them has now.
Sources = namedtuple("Sources", "lost drafts now")

# The steps of `turn_of` whose command is `preview`: what a request of the person needs, a shot of a beat that waits for
# one first, or any other.
_DRAFT_TURNS = ("requested preview", "first preview", "preview")


def clip_lost(project, c):
    """Is the clip that was collected for this shot no longer in the project as it was approved?"""
    output = c.get("output") or {}
    if not output.get("path"):
        return False
    if delivery_plan.of_another_file(c):
        return True
    return layout.clip_state(project, output, compare=not output.get("verified")) in ("missing", "changed")


def approved_clip_lost(project, c):
    """`clip_lost` of an approved shot, which `fetch` can bring back."""
    return approval_in_force(c) and STAGE_TESTS["permitted"](c) and clip_lost(project, c)


def read_sources(ledger, turn_of):
    """`Sources` of the shots of the project.

    The reasons of `lost` are `original_missing`, `original_edited` and `original_changed` (another shot has the new
    version) for a file of the person; `copy_missing` and `copy_changed` for the one that `preview` brought from a
    source.

    `turn_of(c)` names the step that this shot waits for, or None. The first shot of each step that can go on is read
    until there is no doubt, because the command comes out with its id. The others are read up to `READ_AT_MOST`.
    """
    recorded, files, found, sure = _recorded(ledger.data["items"]), _Files(), Sources({}, {}, {}), set()
    for c in ledger.data["items"]:
        turn = turn_of(c) if _file(c) else None
        draft = turn in _DRAFT_TURNS
        if not draft and not (_file(c) and approval_in_force(c)):
            continue
        if not draft and (c.get("output") or {}).get("path") and not clip_lost(ledger.root.parent, c):
            continue
        versions = recorded[c["local_path"]]
        now = files.now(c["local_path"], versions[-1], bool(turn) and turn not in sure)
        reason = _reason(c, versions, now)
        if _goes_on(ledger, c, reason, draft):
            sure.add(turn)
        else:
            (found.drafts if draft else found.lost)[c["id"]], found.now[c["id"]] = reason, now
    return found


def _goes_on(ledger, c, reason, draft):
    """Does the step of `c` work with what is in the place of its file (`reason`)?"""
    from .fetch_commands import reads_the_source

    if draft:
        return reason in (None, "copy_missing")  # `preview` downloads a working copy that is gone
    return not (reason and reads_the_source(ledger, c))


def limit_to_raise(shot):
    """The GB_PREVIEW_MAX_SECONDS that `preview` needs for the range of `shot`; None when the one in use is enough."""
    if shot["image"] or None in (shot["start_s"], shot["end_s"]):
        return None
    seconds = shot["end_s"] - shot["start_s"]
    return math.ceil(seconds) if seconds > float(settings()["max_seconds"]) + CAP_EPSILON else None


def _file(c):
    """The path of the working file of `c`, or None: the manifest may have been edited by hand."""
    path = c.get("local_path")
    return path if isinstance(path, str) and path else None


def _recorded(items):
    """`{path: (sha256, time) of each shot of that file}`, in the order of the manifest."""
    recorded = {}
    for c in items:
        if path := _file(c):
            recorded.setdefault(path, []).append((c.get("local_sha256"), c.get("collected_at")))
    return recorded


def _reason(c, versions, there):
    """Why `fetch` would refuse `c` with what is `there` now, or None."""
    if there == c.get("local_sha256"):
        return None
    if c["provider"] != "local":
        return "copy_missing" if there == _MISSING else "copy_changed"
    if there in (_MISSING, _NO_FILE):
        return "original_missing"
    return "original_changed" if any(there == sha for sha, _at in versions) else "original_edited"


def _on_this_computer(path, windows=os.name == "nt"):
    """Can `path` only lead to a disk of this computer? On Windows that is a letter, a colon and a slash: every other
    form (`\\\\server`, `\\\\?\\UNC`, `\\??\\UNC`, a path with no drive) can make the system sign in to a server."""
    if windows:
        return _WINDOWS_DISK.match(path) is not None
    return not path.replace("\\", "/").startswith(("//", "/??/"))


class _Files:  # pylint: disable=too-few-public-methods
    """What each file has now, with as little reading as the answer needs."""

    def __init__(self):
        self._seen, self._left = {}, READ_AT_MOST

    def now(self, path, last, certain):
        """The sha256 of the file, `missing` or `not a file`. `last` is the last record of it: its sha256 and its time.

        A file that was not read has the content of that record: nothing touched it since then, or it is one that
        `status` leaves for `fetch` to read. That is one on another computer (a project that came from somebody else
        must not make `status` call it), one that is only in the cloud, one that the system does not let anybody read
        and, when it does not have to be `certain`, one that is over what is left to read.
        """
        there, settled = self._seen.get(path, (None, False))
        if not settled:
            there, settled = self._look(path, last[1], certain)
            self._seen[path] = there, settled or certain
        return there or last[0]

    def _look(self, path, since, certain):
        """(sha256, `missing`, `not a file` or None; whether there is nothing more to find out)."""
        if not _on_this_computer(path):
            return None, True
        try:
            info = Path(path).stat()
            if not stat.S_ISREG(info.st_mode):
                return _NO_FILE, True
            return self._read(path, info, since, certain)
        except (FileNotFoundError, NotADirectoryError):
            return _MISSING, True
        except (OSError, ValueError):
            return None, True

    def _read(self, path, info, since, certain):
        """`_look` of a file that is there. A small one is read when it is its turn, whatever its times say."""
        small = info.st_size <= (READ_AT_MOST if certain else self._left)
        untouched = _untouched(info, since)
        if getattr(info, "st_flags", 0) & _ONLY_IN_THE_CLOUD:
            return None, True
        if certain and untouched and not small and _TIMES_SHOW_A_MOVE:
            return None, True
        if not certain and (untouched or not small):
            return None, False
        self._left -= info.st_size
        return _digest(path, info.st_size), True


def _untouched(info, since):
    """Did nothing touch the file since that time? The system changes one of the two times in every edit or move
    (`_TIMES_SHOW_A_MOVE`)."""
    try:
        return max(info.st_mtime, info.st_ctime) + _CLOCK_STEP_S < datetime.fromisoformat(since).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def _digest(path, size):
    """The sha256 of the regular file `path`, or None when it is another thing now or grows while it is read."""
    file, found = os.open(path, _READ_FLAGS), hashlib.sha256()
    try:
        if not stat.S_ISREG(os.fstat(file).st_mode):
            return None
        while block := os.read(file, _BLOCK):
            size -= len(block)
            if size < 0:
                return None
            found.update(block)
    finally:
        os.close(file)
    return found.hexdigest()
