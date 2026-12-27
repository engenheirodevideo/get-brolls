"""Contract of the media analysis files (`analysis/`): a strict reader and a validator.

Two parts that do not mix:

- **Reader** (`read_json`, `parse`, `relative`): opens `analysis/<rel>` without following a link
  in any component and returns the raw JSON. It refuses a repeated key, NaN and infinity,
  nesting above `MAX_DEPTH`, a key that looks like a secret (refused, not deleted), text that
  looks like an absolute path (POSIX, `C:\\`, UNC, `~/`) and a file above `MAX_FILE`. It does
  not know any schema.
- **Validator** (`declared_schema`, `check_doc`, `check_times`): checks a document already
  in memory against `schemas/<name>.schema.json` (the subset of `sdk.jsonschema`) and
  the rules between fields that this subset does not express. It does not touch the disk, so
  it works the same for what the core reads and for what a plugin delivers.

It follows an external ingest contract: the same reading rules, and the same error codes
where the rule is the same. Map between the two sides:

- `asset_id` (in the ingest contract) and `media_id` (here) are derived the same way: the first
  16 hex digits of the sha256 of the media bytes. The same media has the same id in both; the
  whole sha256 is in `media.json`.
- Time: the ingest contract normalizes to whole milliseconds
  (`start_ms = round(s * 1000)`); here the time stays in seconds, a finite number `>= 0`,
  with `time_unit: "s"` in the file. The conversion is the same `round(s * 1000)`.
- The word of the transcript is in `text` (the convention of the HyperFrames sidecar), not in
  `word` as in the ingest contract.
- The component states and the rule that requires `reason` are the ones of the ingest contract
  (`vocab.ANALYSIS_STATUSES`, `vocab.ANALYSIS_STATUSES_WITH_REASON`).

Reading without following a link: on macOS and Linux, it goes down component by component with
`dir_fd` and `O_NOFOLLOW`. Where `os.open` does not accept `dir_fd` (Windows), it runs `lstat` on
each component (a link, a junction or a folder replaced by a file is refused), opens the
file and checks with `fstat` that it is the same one that `lstat` saw, and at the end checks that
no folder of the path changed during the read.
"""

import errno
import json
import math
import os
import re
import stat
from pathlib import Path, PurePosixPath

from . import versioning, vocab
from .sdk import jsonschema, schemas

COMPONENTS = ("media", "transcript", "scenes", "silence", "speakers", "visual")
FAILURE_STATUSES = vocab.ANALYSIS_STATUSES_WITH_REASON
DOCUMENTS = (*COMPONENTS, "analysis_index", "markers")
NAMESPACE = "getbrolls"

MAX_FILE = 16 * 1024 * 1024
MAX_TEXT = 1024 * 1024
MAX_DEPTH = 32
SECRET_KEYS = ("password", "secret", "token", "credential", "api_key", "authorization")

_SCHEMA_RE = re.compile(r"([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)/([1-9][0-9]{0,5})")
# Text that looks like an absolute path: POSIX (`/x`, not a lone slash), `//host`, UNC
# (`\\host`), a Windows drive (`C:\`, `C:/`) and the home folder (`~/`).
_ABSOLUTE_RE = re.compile(r"(?:/[^\s/]|//|\\\\|[A-Za-z]:[\\/]|~[\\/])")
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: symbolic link or junction on Windows
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_READ_FLAGS = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_DIR_FLAGS = _READ_FLAGS | getattr(os, "O_DIRECTORY", 0)


# The same name as the exception of the external ingest contract, where the rules come from.
class Invalid(ValueError):  # noqa: N818
    """File or document outside the contract: a stable `code` and `where` (path or field)."""

    def __init__(self, code: str, where: str):
        self.code, self.where = code, where
        super().__init__(f"{code} at {where}")

    def as_dict(self) -> dict:
        """The problem as `{code, where}`, the form that `check_doc` returns."""
        return {"code": self.code, "where": self.where}


def supported() -> dict[str, int]:
    """Highest version (`getbrolls.<name>/<N>`) that this reader understands, per document, read from the schema."""
    return {name: schemas.version(name) for name in DOCUMENTS}


def _schema_string(name: str, version: int) -> str:
    """`getbrolls.<name>/<N>`, through the shared version helper."""
    return versioning.schema_name(name, version)


# -- reader -------------------------------------------------------------------


def _no_dupes(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("DUPLICATE_KEY", key)
        result[key] = value
    return result


def _bad_constant(value):
    raise Invalid("NONFINITE_NUMBER", value)


def _walk(value, where: str, depth: int = 1) -> None:
    """Refuse too much nesting, a secret, an absolute path, huge text and a number that is not finite."""
    if isinstance(value, (dict, list)) and depth > MAX_DEPTH:
        raise Invalid("TOO_DEEP", where)
    if isinstance(value, dict):
        for key, item in value.items():
            if any(part in str(key).lower() for part in SECRET_KEYS):
                raise Invalid("SECRET_FIELD", f"{where}.{key}")
            _walk(item, f"{where}.{key}", depth + 1)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{where}[{index}]", depth + 1)
    else:
        _check_scalar(value, where)


def _check_scalar(value, where: str) -> None:
    if isinstance(value, str):
        if len(value) > MAX_TEXT:
            raise Invalid("TEXT_TOO_LONG", where)
        if _ABSOLUTE_RE.match(value):
            raise Invalid("ABSOLUTE_PATH", where)
    elif type(value) is float and not math.isfinite(value):
        raise Invalid("NONFINITE_NUMBER", where)


def parse(raw: bytes, where: str) -> dict:
    """UTF-8 JSON of an object, by the rules of the reader; `Invalid` when it does not pass."""
    try:
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_dupes, parse_constant=_bad_constant)
    except RecursionError as exc:
        raise Invalid("TOO_DEEP", where) from exc
    except Invalid:
        raise  # a repeated key or a number that is not finite, with its own code
    except ValueError as exc:  # not UTF-8, not JSON, or a number with more digits than Python reads
        raise Invalid("INVALID_JSON", where) from exc
    if not isinstance(obj, dict):
        raise Invalid("EXPECTED_OBJECT", where)
    _walk(obj, "$")
    return obj


def relative(name) -> tuple[str, ...]:
    """Parts of a safe relative path (with `/`, without `.`, `..`, `\\`, `:` or NUL)."""
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or "\x00" in name:
        raise Invalid("UNSAFE_PATH", str(name))
    if PurePosixPath(name).is_absolute() or any(part in (".", "..", "") for part in name.split("/")):
        raise Invalid("UNSAFE_PATH", name)
    return tuple(name.split("/"))


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _read_fd(fd: int, rel: str, expected: tuple[int, int] | None = None) -> bytes:
    """Bytes of the file open in `fd`, checking type, identity, hardlink and size."""
    info = os.fstat(fd)
    if expected is not None and (info.st_dev, info.st_ino) != expected:
        raise Invalid("UNSAFE_LINK", rel)
    if not stat.S_ISREG(info.st_mode):
        raise Invalid("NOT_REGULAR_FILE", rel)
    if info.st_nlink != 1:
        raise Invalid("UNSAFE_LINK", rel)
    if info.st_size > MAX_FILE:
        raise Invalid("FILE_TOO_LARGE", rel)
    with os.fdopen(fd, "rb", closefd=False) as stream:
        raw = stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise Invalid("FILE_TOO_LARGE", rel)
    return raw


def _refusal(exc: OSError, lstat_now, rel: str) -> Invalid:
    """Translate the open failure: a link is `UNSAFE_LINK`, a file in the middle is `UNSAFE_PATH`."""
    try:
        info = lstat_now()
    except OSError:
        return Invalid("FILE_UNAVAILABLE", rel)
    if _is_link(info) or exc.errno == errno.ELOOP:
        return Invalid("UNSAFE_LINK", rel)
    if exc.errno == errno.ENOTDIR:
        return Invalid("UNSAFE_PATH", rel)
    return Invalid("FILE_UNAVAILABLE", rel)


def _open_at(name: str, flags: int, dir_fd: int, rel: str) -> int:
    try:
        # effect-exempt: read-only opens of the descriptor walk (folder and read flags only)
        return os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        raise _refusal(exc, lambda: os.stat(name, dir_fd=dir_fd, follow_symlinks=False), rel) from exc


def _read_with_dir_fd(root: Path, parts: tuple[str, ...], rel: str) -> bytes:
    try:
        fd = os.open(root, _DIR_FLAGS)
    except OSError as exc:
        raise Invalid("FILE_UNAVAILABLE", "root") from exc
    try:
        for component in parts[:-1]:
            nxt = _open_at(component, _DIR_FLAGS, fd, rel)
            os.close(fd)
            fd = nxt
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise Invalid("UNSAFE_PATH", rel)
        leaf = _open_at(parts[-1], _READ_FLAGS, fd, rel)
        try:
            return _read_fd(leaf, rel)
        finally:
            os.close(leaf)
    except OSError as exc:
        raise Invalid("FILE_UNAVAILABLE", rel) from exc
    finally:
        os.close(fd)


def _lstat(path: Path, rel: str) -> os.stat_result:
    try:
        return os.lstat(path)
    except OSError as exc:
        raise Invalid("FILE_UNAVAILABLE", rel) from exc


def _checked_dirs(root: Path, parts: tuple[str, ...], rel: str) -> list[tuple[Path, tuple[int, int]]]:
    """`lstat` of the root and of each folder of the path: none of them may be a link or a file."""
    seen: list[tuple[Path, tuple[int, int]]] = []
    current = root
    for index, component in enumerate(("", *parts[:-1])):
        current = current / component if component else current
        info = _lstat(current, rel)
        if _is_link(info) and index:
            raise Invalid("UNSAFE_LINK", rel)
        if not stat.S_ISDIR(info.st_mode):
            raise Invalid("UNSAFE_PATH", rel)
        seen.append((current, (info.st_dev, info.st_ino)))
    return seen


def _read_by_lstat(root: Path, parts: tuple[str, ...], rel: str) -> bytes:
    """The way without `dir_fd`: `lstat` per component and the identity checked with `fstat`."""
    dirs = _checked_dirs(root, parts, rel)
    leaf = dirs[-1][0] / parts[-1]
    info = _lstat(leaf, rel)
    if _is_link(info):
        raise Invalid("UNSAFE_LINK", rel)
    if not stat.S_ISREG(info.st_mode):
        raise Invalid("NOT_REGULAR_FILE", rel)
    try:
        fd = os.open(leaf, _READ_FLAGS)
    except OSError as exc:
        raise _refusal(exc, lambda: os.lstat(leaf), rel) from exc
    try:
        raw = _read_fd(fd, rel, expected=(info.st_dev, info.st_ino))
    except OSError as exc:
        raise Invalid("FILE_UNAVAILABLE", rel) from exc
    finally:
        os.close(fd)
    for path, identity in dirs:
        now = _lstat(path, rel)
        if (now.st_dev, now.st_ino) != identity or (_is_link(now) and path != root):
            raise Invalid("UNSAFE_LINK", rel)
    return raw


def _dir_fd_available() -> bool:
    return os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd


def read_json(root: Path, rel: str) -> dict:
    """The JSON object of `root/rel`, read without following a link; `Invalid` when it does not pass."""
    parts = relative(rel)
    reader = _read_with_dir_fd if _dir_fd_available() else _read_by_lstat
    return parse(reader(Path(root), parts, rel), rel)


# -- validator ----------------------------------------------------------------


def declared_schema(doc) -> tuple[str, int]:
    """(`name`, `N`) of `"schema": "getbrolls.<name>/<N>"`; refuses another namespace and a newer N."""
    value = doc.get("schema") if isinstance(doc, dict) else None
    match = _SCHEMA_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None or match[1] != NAMESPACE or match[2] not in DOCUMENTS:
        raise Invalid("UNKNOWN_SCHEMA", "$.schema")
    name, version = match[2], int(match[3])
    if version > schemas.version(name):
        raise Invalid("NEWER_SCHEMA", "$.schema")
    return name, version


def _seconds(value, where: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise Invalid("INVALID_TIME", where)
    return value


def check_times(items, where: str) -> None:
    """Every time is finite and `>= 0`; `end` (when it is not null) does not come before `start`."""
    for index, item in enumerate(items):
        at = f"{where}[{index}]"
        if "time" in item:
            _seconds(item["time"], at)
            continue
        start = _seconds(item.get("start"), at)
        if item.get("end") is not None and _seconds(item["end"], at) < start:
            raise Invalid("INVALID_INTERVAL", at)


def _reason(doc):
    if doc["status"] in FAILURE_STATUSES and not (doc.get("reason") or "").strip():
        raise Invalid("MISSING_REASON", "$.reason")


def _media(doc):
    if doc["media_id"] != doc["sha256"][:16]:
        raise Invalid("IDENTITY_MISMATCH", "$.media_id")
    _path(doc["path"], "$.path")


def _path(value, where):
    try:
        relative(value)
    except Invalid as exc:
        raise Invalid("UNSAFE_PATH", where) from exc


def _transcript(doc):
    if doc["word_count"] != len(doc["words"]):
        raise Invalid("WORD_COUNT_MISMATCH", "$.word_count")
    check_times(doc["words"], "$.words")


def _speakers(doc):
    check_times(doc["turns"], "$.turns")
    known = {speaker["id"] for speaker in doc["speakers"]}
    for index, turn in enumerate(doc["turns"]):
        if turn["speaker"] not in known:
            raise Invalid("UNKNOWN_SPEAKER", f"$.turns[{index}].speaker")


def _unique(items, keys, where):
    seen: set = set()
    for index, item in enumerate(items):
        values = [(key, item[key]) for key in keys]
        if any(value in seen for value in values):
            raise Invalid("DUPLICATE_ID", f"{where}[{index}]")
        seen.update(values)


def _markers(doc):
    check_times(doc["markers"], "$.markers")
    _unique(doc["markers"], ("id",), "$.markers")


def _index(doc):
    for index, entry in enumerate(doc["media"]):
        _path(entry["path"], f"$.media[{index}].path")
    _unique(doc["media"], ("media_id", "path"), "$.media")


def _times_of(field):
    return lambda doc: check_times(doc[field], f"$.{field}")


_RULES = {
    "media": (_reason, _media),
    "transcript": (_reason, _transcript),
    "scenes": (_reason, _times_of("scenes")),
    "silence": (_reason, _times_of("silences")),
    "speakers": (_reason, _speakers),
    "visual": (_reason, _times_of("samples")),
    "markers": (_markers,),
    "analysis_index": (_index,),
}


def check_doc(doc, name: str) -> list[dict]:
    """Problems of `doc` as `analysis/<name>`, in `[{code, where}]`; empty when it passes.

    Order: declared version, rules of the reader (the same as `parse`, for a document that
    did not come from the disk), published schema and, only with a clean schema, the rules between
    fields. A `name` outside `DOCUMENTS` is a programming error (`ValueError`).
    """
    if name not in DOCUMENTS:
        raise ValueError(f"Unknown analysis document: {name}")
    if not isinstance(doc, dict):
        return [Invalid("EXPECTED_OBJECT", "$").as_dict()]
    try:
        found, version = declared_schema(doc)
        if doc["schema"] != _schema_string(name, version) or found != name:
            raise Invalid("SCHEMA_MISMATCH", "$.schema")
        _walk(doc, "$")
    except Invalid as exc:
        return [exc.as_dict()]
    problems = [{"code": "SCHEMA_VIOLATION", "where": text} for text in jsonschema.errors(doc, schemas.load(name))]
    if problems:
        return problems
    for rule in _RULES[name]:
        try:
            rule(doc)
        except Invalid as exc:
            problems.append(exc.as_dict())
    return problems
