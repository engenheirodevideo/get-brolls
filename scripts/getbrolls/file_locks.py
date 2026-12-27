"""The advisory file locks: one byte on Windows, `flock` elsewhere, and the two ways to hold one.

`exclusive_lock` waits and raises `LockedError` when the lock stays busy; `try_lock` is quiet and yields whether
it got the lock (the installation log takes it around every line, so it never logs). A busy lock is reported
by `lock_busy`, which writes the `lock_busy` line through `logs`, imported late: `logs` imports this module."""

# pylint: disable=import-error,cyclic-import,broad-exception-caught
# `import-error`: `fcntl`/`msvcrt` are imported by platform inside `_acquire_lock`/`_release_lock`.
# `cyclic-import`: `logs` <-> `file_locks`; the `logs` import in `lock_busy` sits inside the function.
# `broad-exception-caught`: logging a busy lock must never break the command.

import contextlib
import errno
import os
import sys
import time
from pathlib import Path

from . import labels
from .errors import LockedError


def _acquire_lock(stream, platform=None, windows=None):
    """Acquire a non-blocking, one-byte lock on Windows or a flock elsewhere."""
    platform = platform or os.name
    if platform == "nt":
        if windows is None:
            import msvcrt as windows

        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write("\0")
            stream.flush()
        stream.seek(0)
        try:
            windows.locking(stream.fileno(), windows.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
        except OSError as exc:
            raise BlockingIOError from exc
        return
    if sys.platform == "win32":  # pragma: no cover - there the `nt` branch above always runs
        raise OSError(errno.ENOSYS, "no flock on Windows")
    import fcntl

    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_lock(stream, platform=None, windows=None):
    platform = platform or os.name
    if platform == "nt":
        if windows is None:
            import msvcrt as windows

        stream.seek(0)
        windows.locking(stream.fileno(), windows.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
        return
    if sys.platform == "win32":  # pragma: no cover
        raise OSError(errno.ENOSYS, "no flock on Windows")
    import fcntl

    fcntl.flock(stream, fcntl.LOCK_UN)


_LOCK_POLL_S = 0.05


_LOCK_FLAGS = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)


def _open_lock_file(path):
    refusal = ValueError(
        f"{path.name} in {labels.shown(path.parent)} is a link. Delete the link and run the command again."
    )
    # lenient: link refusal where O_NOFOLLOW is missing; the open below raises on a locked folder
    if not getattr(os, "O_NOFOLLOW", 0) and path.is_symlink():
        raise refusal
    try:
        # effect-exempt: lock file of exclusive_lock/try_lock; the log takes try_lock per line, logging here recurses
        fd = os.open(path, _LOCK_FLAGS, 0o644)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            raise refusal from None
        raise
    # effect-exempt: lock file of exclusive_lock/try_lock; the log takes try_lock per line, logging here recurses
    return os.fdopen(fd, "a+", encoding="utf-8", newline="\n")


def lock_busy(name, started, error):
    """Log `lock_busy` (WARNING, with the `error_code` of the error) and return `error` to be raised.

    It says which lock was busy and how long the wait was: only the name of the lock file
    (`.plugins.lock`, `.command.lock`…), never the path. `started` is the `time.monotonic()` of
    when the wait began. Logging never breaks the command.
    """
    try:
        from . import logs  # local: logs imports this module

        waited_ms = round((time.monotonic() - started) * 1000)
        logs.refusal(logs.get("runtime"), "lock_busy", error, lock=name, waited_ms=waited_ms)
    except Exception:  # noqa: BLE001, S110 - logging must never break a command
        pass
    return error


@contextlib.contextmanager
def exclusive_lock(path, busy_message, wait_s=0.0):
    """Exclusive lock on the file `path` (created if missing); the folder must exist.

    The file is opened without following a link (`O_NOFOLLOW`; where that does not exist, an `lstat` first):
    a lock swapped for a link never creates or locks a file out of place.
    It tries again for up to `wait_s` seconds, then raises `LockedError(busy_message)` (code `LOCKED`).
    """
    with _open_lock_file(Path(path)) as lock:
        started = time.monotonic()
        deadline = started + wait_s
        while True:
            try:
                _acquire_lock(lock)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise lock_busy(Path(path).name, started, LockedError(busy_message)) from None
                time.sleep(_LOCK_POLL_S)
        try:
            yield
        finally:
            _release_lock(lock)


_QUIET_LOCK_POLL_S = 0.005


@contextlib.contextmanager
def try_lock(path, wait_s):
    """Exclusive lock on `path`, like `exclusive_lock`, but quiet: it yields `False` instead of raising.

    `False` when the lock is still busy after `wait_s` seconds or does not open (a link in its
    place, a folder without permission); `True` while it is held. It never logs: the app's own log
    takes it around every line of the installation log, and logging here would be recursion.
    """
    try:
        stream = _open_lock_file(Path(path))
    except (OSError, ValueError):
        stream = None
    if stream is None:
        yield False
        return
    with stream:
        held = _acquire_within(stream, wait_s)
        try:
            yield held
        finally:
            if held:
                with contextlib.suppress(OSError):
                    _release_lock(stream)


def _acquire_within(stream, wait_s):
    deadline = time.monotonic() + wait_s
    while True:
        try:
            _acquire_lock(stream)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_QUIET_LOCK_POLL_S)
        except OSError:
            return False
