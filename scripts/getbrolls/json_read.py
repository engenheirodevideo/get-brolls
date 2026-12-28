"""The single reader of persisted JSON: size and depth limits, with NaN/Infinity and surrogates refused.

Base module (stdlib only). Every failure is a `JsonReadError` (a `ValueError`), with a fixed `reason` and
without the content of the file; the caller translates it into its own refusal (`INVALID_DATA`,
`store_corrupt`, `None`). So a hostile file never becomes an `INTERNAL_ERROR` or passes on with a `NaN` inside.
"""

from __future__ import annotations

import errno
import json
import math
import os
import re
import stat
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

# Default limit: ample room for a real queue (tens of thousands of items). The worst case, 16 MiB of
# empty lists, still costs hundreds of MiB of memory; code that reads a small file passes its own limit.
MAX_BYTES = 16 * 1024 * 1024
# No getbrolls file goes beyond a few levels; 64 stays far from the recursion limit of `json`.
MAX_DEPTH = 64

REASONS = ("too_large", "encoding", "syntax", "non_finite", "too_deep", "not_regular")
# `O_NONBLOCK` makes the `open` of a FIFO return at once (with no writer it would hang); a regular file is not affected.
# Windows does not have the flag, and opening a folder there is a `PermissionError` (`_open` reports it as
# `not_regular`); `O_BINARY` exists only there.
# `O_NOCTTY`: opening a terminal at the path of the state does not make it the controlling terminal before the refusal.
_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


class JsonReadError(ValueError):
    """A refused persisted JSON document; `reason` is one of `REASONS` and `line`, where a syntax error is, if known."""

    def __init__(self, reason: str, line: int | None = None) -> None:
        super().__init__(f"JSON refused ({reason}).")
        self.reason = reason
        self.line = line


_END = object()
# Half of a UTF-16 pair without the other half: the only `str` that `json` produces and UTF-8 does not encode.
_SURROGATE = re.compile("[\ud800-\udfff]")


class _NonFiniteError(ValueError):
    """Internal signal: `NaN`, `Infinity` or a number that only fits as infinity."""


def _refuse_constant(_name: str) -> float:
    """`parse_constant` of `json`: `NaN`, `Infinity` and `-Infinity` are refused."""
    raise _NonFiniteError


def _finite_float(text: str) -> float:
    """`parse_float` of `json`: `1e400` becomes infinity in `float`, and is refused like `Infinity`."""
    value = float(text)
    if not math.isfinite(value):
        raise _NonFiniteError
    return value


def _encodable(text: str) -> bool:
    """Whether `text` encodes to UTF-8: a lone `\\uD800` escape decodes, but breaks whoever prints it."""
    return text.isascii() or _SURROGATE.search(text) is None


def _children(value: object) -> Iterator[object] | None:
    """The children of a list or an object (keys and values); `None` for a scalar."""
    if isinstance(value, dict):
        return chain.from_iterable(value.items())
    if isinstance(value, list):
        return iter(value)
    return None


def _refusal(value: object, limit: int, *, lone_surrogates: bool = False) -> str | None:
    """`too_deep` above `limit` levels, `encoding` for a string that does not become UTF-8, otherwise `None`.

    `lone_surrogates` skips only the `encoding` check (the depth limit still applies).

    No recursion, and the stack holds one iterator per open level (at most `limit`), not one item per node."""
    if isinstance(value, str):
        return None if lone_surrogates or _encodable(value) else "encoding"
    root = _children(value)
    if root is None:
        return None
    stack = [root]
    while stack:
        child = next(stack[-1], _END)
        if child is _END:
            stack.pop()
        elif isinstance(child, str):
            if not lone_surrogates and not _encodable(child):
                return "encoding"
        else:
            nested = _children(child)
            if nested is not None:
                if len(stack) >= limit:
                    return "too_deep"
                stack.append(nested)
    return None


def loads(
    raw: bytes, *, max_bytes: int | None = None, max_depth: int = MAX_DEPTH, allow_lone_surrogates: bool = False
) -> object:
    """Decode `raw` (strict UTF-8, with or without a BOM) within the limits; any failure is a `JsonReadError`.

    A Windows editor adds the BOM to a file that a person opened and saved: it says nothing about the data.
    `allow_lone_surrogates` accepts lone `\\udcXX` escapes: only for code that writes them on purpose
    (the marker, which serializes a POSIX path with bytes outside UTF-8); the other files refuse them."""
    limit = MAX_BYTES if max_bytes is None else max_bytes
    if len(raw) > limit:
        raise JsonReadError("too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise JsonReadError("encoding") from None
    try:
        value = json.loads(text, parse_constant=_refuse_constant, parse_float=_finite_float)
    except _NonFiniteError:
        raise JsonReadError("non_finite") from None
    except RecursionError:
        raise JsonReadError("too_deep") from None
    except MemoryError:
        raise JsonReadError("too_large") from None
    except ValueError as exc:  # JSONDecodeError and the digit limit of `int`
        raise JsonReadError("syntax", getattr(exc, "lineno", None)) from None
    reason = _refusal(value, max_depth, lone_surrogates=allow_lone_surrogates)
    if reason is not None:
        raise JsonReadError(reason)
    return value


def _is_dir(path: Path) -> bool:
    """Whether `path` is a folder now (following a link, as `open` does); a `stat` error counts as no."""
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    # lenient: only reclassifies an EACCES already raised; a path that does not stat keeps that PermissionError
    except OSError:
        return False


def _open(path: Path) -> int:
    """The descriptor of `path`; a folder that the system refuses to open (`EACCES` on Windows) is `not_regular`.

    Without this, the same folder would be "not a regular file" on POSIX and "no permission" on Windows. A
    regular file without access is still a `PermissionError`: the `stat` only reclassifies what is a folder."""
    try:
        return os.open(path, _OPEN_FLAGS)
    except PermissionError:
        if _is_dir(path):
            raise JsonReadError("not_regular") from None
        raise


def read(
    path: Path, *, max_bytes: int | None = None, max_depth: int = MAX_DEPTH, allow_lone_surrogates: bool = False
) -> object:
    """Read at most the limit + 1 byte of `path` and decode with `loads`; an `OSError` passes to the caller.

    Only a regular file is read: a FIFO, a folder or a device is `not_regular`. The type comes from the `fstat` of
    the descriptor that is already open (no window between the check and the read), and the open does not block on a
    FIFO with no writer. A folder that the system does not even let the program open (Windows) is also `not_regular`,
    with the same message on every system."""
    limit = MAX_BYTES if max_bytes is None else max_bytes
    fd = _open(Path(path))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise JsonReadError("not_regular")
        stream = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        raw = stream.read(limit + 1)
    return loads(raw, max_bytes=limit, max_depth=max_depth, allow_lone_surrogates=allow_lone_surrogates)


def read_document(path: Path, *, max_bytes: int | None = None) -> object:
    """`read` for a file of the project or of the library.

    A folder, a FIFO or a device in the place of the file is an I/O problem (`IO_ERROR`), as in a direct read: the
    file is not a wrong document, and nobody should be told to fix or delete it.
    """
    try:
        return read(path, max_bytes=max_bytes)
    except JsonReadError as exc:
        if exc.reason == "not_regular":
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        raise
