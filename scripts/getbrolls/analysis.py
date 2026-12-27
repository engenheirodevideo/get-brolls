"""`analysis/`: index of the project media by content, and the analysis files of each one.

Each registered media file gets a `media_id` (the first 16 hex digits of the sha256 of ALL the
bytes) and a folder `analysis/media/<media_id>/` with `media.json` (from the core) and the
components (`transcript`, `scenes`, ...), written by the core or by plugins with
permission. `analysis/index.json` links path, role, `media_id` and a quick key
(`quick_key`: size, mtime in ns and sha256 of a sample of 1 MiB from the start + 1 MiB
from the end). The quick key is only a cache: equal size AND mtime skip the full hash;
a change in either one calculates the whole sha256 again (the sample never proves that the
content is the same: an edit in the middle of the file is outside it). When the content
changed, the folder `media/<old media_id>/` stays where it is and `check` reports it as an
orphan (`ORPHAN_MEDIA`); nothing is deleted.

Integrity rules:

- Writing never follows a link: it goes down `analysis/`, `media/` and `<media_id>/` part
  by part without following a link (the same care as the reader, `analysis_contract`) and
  replaces the file in one step (temporary file + `replace`). A folder that is a link is refused.
- Every write goes through the validator (`analysis_contract.check_doc`) and through the
  separate lock `analysis/.lock`, never the project lock: the full hash of a large media
  file runs outside any lock, and only the replacement of the files happens inside it.
- `media.json` belongs to the core: only `ensure_media` writes it.
"""

import contextlib
import errno
import hashlib
import json
import logging
import math
import os
import re
import stat
import sys
import time
from pathlib import Path

from . import analysis_contract as contract
from . import effects, labels, ledger, logs, media, runtime, versioning, vocab
from ._paths import strict_is_dir, strict_lexists
from .errors import PrerequisiteError
from .models import now
from .sdk import files, schemas

_log = logs.get("analysis")

ANALYSIS_DIR = "analysis"
INDEX_FILE = "index.json"
MARKERS_FILE = "markers.json"
MEDIA_DIR = "media"
LOCK_FILE = ".lock"
SAMPLE_BYTES = 1024 * 1024
LOCK_WAIT_S = 2.0
# Below this the hash is fast and the registration writes no progress to stderr.
PROGRESS_MIN_BYTES = 64 * 1024 * 1024
CORE_PRODUCER = "getbrolls"
BUSY_MESSAGE = "Another write to analysis/ is in progress. Try again in a moment."
MEDIA_ID_RE = re.compile(r"[0-9a-f]{16}")
# Role inferred from the folder; outside these folders, the role comes from `--role`.
ROLE_BY_FOLDER = (
    ("aroll/", "aroll"),
    ("broll/", "broll"),
    ("brolls/clips/", "broll"),
    ("assets/musica/", "music"),
    ("assets/sfx/", "sfx"),
)
# Extensions that `register` accepts as media; a `.txt` or a `.json` is refused before the hash.
MEDIA_EXTENSIONS = frozenset(
    (
        *vocab.VIDEO_EXTENSIONS,
        *vocab.AUDIO_EXTENSIONS,
        *vocab.IMAGE_EXTENSIONS,
        ".mkv",
        ".webm",
        ".avi",
        ".mxf",
        ".mts",
        ".flac",
        ".gif",
    )
)
# Header fields that the core always sets when it writes a component.
_FORCED = ("schema", "media_id", "producer", "created", "time_unit")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)
_DIR_FLAGS = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_DIRECTORY", 0)
_READ_FLAGS = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | _BINARY
_NEW_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | _BINARY


def _root(project) -> Path:
    return Path(project).expanduser().resolve()


def _version():
    from . import __version__

    return __version__


def _refused(reason: str, exc: ValueError, **fields) -> ValueError:
    """Log the refusal (`analysis_refused`: reason and `error_code`) and return `exc` to raise.

    Never the path of the media, the text of the error or a key of the document: only the reason and counts.
    """
    logs.refusal(_log, "analysis_refused", exc, reason=reason, **fields)
    return exc


def _link_refusal(rel: str) -> ValueError:
    return _refused(
        "link",
        ValueError(
            f"{rel} is a link or is not a regular folder; analysis/ only writes to regular folders of the project."
        ),
    )


def _contract_refusal(rel: str, problems: list[dict]) -> ValueError:
    """The document about to be written did not match the contract: the code of the first problem goes to the log."""
    return _refused(
        "contract", ValueError(_problem_text(rel, problems)), code=problems[0]["code"], problems=len(problems)
    )


# -- writing without following a link ------------------------------------------


def _dir_fd_available() -> bool:
    # effect-exempt(3): only a membership test in os.supports_dir_fd; none of them is called here
    return all(fn in os.supports_dir_fd for fn in (os.open, os.mkdir, os.rename, os.unlink))


def _open_child(parent_fd: int, name: str, rel: str) -> int:
    with contextlib.suppress(FileExistsError):
        # effect-exempt: called only inside the fs.write op of _write_with_dir_fd, which logs the write
        os.mkdir(name, 0o755, dir_fd=parent_fd)
    try:
        child = os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            raise _link_refusal(rel) from None
        raise
    if not stat.S_ISDIR(os.fstat(child).st_mode):
        os.close(child)
        raise _link_refusal(rel)
    return child


def _write_with_dir_fd(root: Path, parts: tuple[str, ...], data: bytes) -> None:
    with effects.op("fs.write", root.joinpath(*parts)):
        fd = os.open(root, _DIR_FLAGS)
        try:
            walked = []
            for name in parts[:-1]:
                walked.append(name)
                child = _open_child(fd, name, "/".join(walked))
                os.close(fd)
                fd = child
            temp = f".{parts[-1]}.{os.getpid()}.tmp"
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp, dir_fd=fd)
            out = os.open(temp, _NEW_FLAGS, 0o644, dir_fd=fd)
            try:
                with os.fdopen(out, "wb", closefd=False) as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(out)
            finally:
                os.close(out)
            try:
                # The POSIX `rename` replaces the target in one step (and replaces a link, without following it).
                os.rename(temp, parts[-1], src_dir_fd=fd, dst_dir_fd=fd)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(temp, dir_fd=fd)
                raise
        finally:
            os.close(fd)


def _checked_dir(path: Path, rel: str, create: bool) -> tuple[int, int]:
    if create:
        with contextlib.suppress(FileExistsError):
            effects.mkdir(path)
    info = os.lstat(path)
    if files.is_link(path) or not stat.S_ISDIR(info.st_mode):
        raise _link_refusal(rel)
    return info.st_dev, info.st_ino


def _write_by_lstat(root: Path, parts: tuple[str, ...], data: bytes) -> None:
    """Without `dir_fd` (Windows): `lstat` of each folder, the write and an identity check."""
    with effects.op("fs.write", root.joinpath(*parts)):
        seen = []
        current = root
        for index, name in enumerate(parts[:-1]):
            current = current / name
            seen.append((current, _checked_dir(current, "/".join(parts[: index + 1]), create=True)))
        leaf = current / parts[-1]
        temp = leaf.with_name(f".{parts[-1]}.{os.getpid()}.tmp")
        temp.unlink(missing_ok=True)
        out = os.open(temp, _NEW_FLAGS, 0o644)
        try:
            with os.fdopen(out, "wb", closefd=False) as stream:
                stream.write(data)
                stream.flush()
                os.fsync(out)
        finally:
            os.close(out)
        try:
            for path, identity in seen:
                if _checked_dir(path, path.name, create=False) != identity:
                    raise _link_refusal(path.name)
            temp.replace(leaf)
        finally:
            temp.unlink(missing_ok=True)


def _write_json(project: Path, rel: str, doc: dict) -> Path:
    """Write `doc` to `project/rel` in one step, without following a link in any folder of the path."""
    parts = contract.relative(rel)
    data = (json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(data) > contract.MAX_FILE:
        raise _refused(
            "too_large",
            ValueError(
                f"{rel} would be over the limit of {contract.MAX_FILE // (1024 * 1024)} MiB; nothing was written."
            ),
        )
    writer = _write_with_dir_fd if _dir_fd_available() else _write_by_lstat
    writer(project, parts, data)
    return project.joinpath(*parts)


def _ensure_analysis_dir(project: Path) -> Path:
    folder = project / ANALYSIS_DIR
    _checked_dir(folder, ANALYSIS_DIR, create=True)
    return folder


@contextlib.contextmanager
def analysis_lock(project):
    """Exclusive lock `analysis/.lock` (creates `analysis/` if it is missing); a held lock becomes `ValueError`."""
    folder = _ensure_analysis_dir(_root(project))
    lock = folder / LOCK_FILE
    if files.is_link(lock):
        raise _link_refusal(f"{ANALYSIS_DIR}/{LOCK_FILE}")
    with runtime.exclusive_lock(lock, BUSY_MESSAGE, wait_s=LOCK_WAIT_S):
        yield


# -- reading -----------------------------------------------------------------


def _problem_text(rel: str, problems: list[dict]) -> str:
    listed = "; ".join(f"{p['code']} at {p['where']}" for p in problems[:5])
    return f"{rel} does not match the contract ({listed})"


def _read_doc(project: Path, rel: str, name: str) -> dict | None:
    """The validated document at `rel`, or `None` when the file does not exist; `contract.Invalid` when unusable."""
    try:
        doc = contract.read_json(project, rel)
    except contract.Invalid as exc:
        if exc.code == "FILE_UNAVAILABLE" and not strict_lexists(project / rel):
            return None
        raise
    problems = contract.check_doc(doc, name)
    if problems:
        raise contract.Invalid(problems[0]["code"], f"{rel}: {problems[0]['where']}")
    return doc


def _read_index(project: Path) -> dict | None:
    rel = f"{ANALYSIS_DIR}/{INDEX_FILE}"
    try:
        return _read_doc(project, rel, "analysis_index")
    except contract.Invalid as exc:
        if exc.code in ("UNSAFE_LINK", "UNSAFE_PATH"):
            raise _link_refusal(ANALYSIS_DIR) from None
        raise _refused(
            "index_unusable",
            ValueError(f"{rel} cannot be used ({labels.reason(exc)}). Restore a valid copy or delete the file."),
            code=exc.code,
        ) from None


def _new_index() -> dict:
    return versioning.stamp_schema({"updated": now(), "media": []}, "analysis_index", schemas.version("analysis_index"))


def _write_index(project: Path, index: dict) -> None:
    index = {**index, "updated": now(), "media": sorted(index["media"], key=lambda e: e["path"])}
    problems = contract.check_doc(index, "analysis_index")
    if problems:
        raise _contract_refusal(f"{ANALYSIS_DIR}/{INDEX_FILE}", problems)
    _write_json(project, f"{ANALYSIS_DIR}/{INDEX_FILE}", index)


# -- the media on disk ---------------------------------------------------------


def _media_file(project: Path, rel: str) -> tuple[Path, os.stat_result]:
    """Path and `lstat` of the media `rel`: relative, inside the project, a regular file, no link in the path."""
    try:
        parts = contract.relative(rel)
    except contract.Invalid:
        raise _refused(
            "bad_path",
            ValueError(
                f"--path {rel!r} must be relative to the project, with /, without . or .. (example: aroll/c01.mp4)."
            ),
        ) from None
    current = project
    for name in parts:
        current = current / name
        try:
            info = os.lstat(current)
        except OSError:
            raise _refused("media_missing", ValueError(f"{rel} does not exist in the project.")) from None
        if files.is_link(current):
            raise _refused(
                "media_link",
                ValueError(f"{rel} goes through a link. Register the media by its real path, inside the project."),
            )
    if not stat.S_ISREG(info.st_mode):
        raise _refused("not_regular", ValueError(f"{rel} is not a regular file."))
    if current.suffix.lower() not in MEDIA_EXTENSIONS:
        raise _refused(
            "not_media",
            ValueError(
                f"{rel} is not a media file (video, audio or image); analysis/ only registers media. "
                f"Accepted extensions: {', '.join(sorted(MEDIA_EXTENSIONS))}."
            ),
        )
    return current, info


def _read_at(fd: int, offset: int, count: int) -> bytes:
    os.lseek(fd, offset, os.SEEK_SET)
    chunks, left = [], count
    while left > 0:
        chunk = os.read(fd, min(left, SAMPLE_BYTES))
        if not chunk:
            break
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def quick_key(path: Path, info: os.stat_result, rel: str) -> dict:
    """`{size, mtime_ns, sample_sha256}` of the file, reading only the sample (start + end)."""
    try:
        fd = os.open(path, _READ_FLAGS)
    except OSError:
        raise _refused("unreadable", ValueError(f"Could not read {rel}.")) from None
    try:
        now_info = os.fstat(fd)
        if (now_info.st_dev, now_info.st_ino) != (info.st_dev, info.st_ino) or not stat.S_ISREG(now_info.st_mode):
            raise _refused("changed_while_reading", ValueError(f"{rel} changed while it was being read. Try again."))
        size = now_info.st_size
        head = _read_at(fd, 0, min(size, SAMPLE_BYTES))
        tail_start = max(len(head), size - SAMPLE_BYTES)
        tail = _read_at(fd, tail_start, size - tail_start)
    except OSError:
        raise _refused("unreadable", ValueError(f"Could not read {rel}.")) from None
    finally:
        os.close(fd)
    return {
        "size": size,
        "mtime_ns": now_info.st_mtime_ns,
        "sample_sha256": hashlib.sha256(head + tail).hexdigest(),
    }


def media_id_for_bytes(path) -> str:
    """The first 16 hex digits of the sha256 of all the bytes (how the external ingest contract derives `asset_id`)."""
    return ledger.digest(path)[:16]


def _unchanged(info: os.stat_result, saved: dict) -> bool:
    """Size AND mtime equal to the registered ones: the only case in which the full hash is skipped."""
    return (info.st_size, info.st_mtime_ns) == (saved["size"], saved["mtime_ns"])


def _inferred_role(rel: str) -> str | None:
    return next((role for folder, role in ROLE_BY_FOLDER if rel.startswith(folder)), None)


def _fps(value) -> str | None:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,9}/[1-9][0-9]{0,9}", value):
        return None
    return value


def _positive(value) -> int | None:
    return value if type(value) is int and value >= 1 else None


def _codec(stream) -> str | None:
    name = stream.get("codec_name") if stream else None
    return name[:64] if isinstance(name, str) and name else None


def _duration(data, video) -> float | None:
    raw = (data.get("format") or {}).get("duration") or (video or {}).get("duration")
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return round(value, 3) if math.isfinite(value) and value >= 0 else None


_EMPTY_FACTS = {
    "duration_s": None,
    "fps": None,
    "width": None,
    "height": None,
    "has_audio": None,
    "video_codec": None,
    "audio_codec": None,
}


# `status` and `reason` of a media file registered with `probe=False`: ffprobe did not run here.
_UNPROBED = ("not_run_by_this_script", "registered without ffprobe.")


def _probe(path: Path) -> tuple[str, str | None, dict]:
    """(status, reason, technical data) from ffprobe; without ffprobe, `unavailable` with the reason."""
    try:
        raw = media.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], op="analysis_probe"
        )
        data = json.loads(raw)
        streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    except PrerequisiteError:
        return "unavailable", "ffprobe not found; install FFmpeg and register it again.", dict(_EMPTY_FACTS)
    except (ValueError, AttributeError, TypeError):
        return "failed", "the file has no readable audio or video.", dict(_EMPTY_FACTS)
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    width, height = media.displayed_size(video or {})
    facts = {
        "duration_s": _duration(data, video),
        "fps": _fps((video or {}).get("avg_frame_rate")),
        "width": _positive(width),
        "height": _positive(height),
        "has_audio": audio is not None,
        "video_codec": _codec(video),
        "audio_codec": _codec(audio),
    }
    return "done", None, facts


def _media_doc(rel, sha, key, role, probed) -> dict:
    """The validated `media.json` of the media (the core is its only producer)."""
    status, reason, facts = probed
    doc = versioning.stamp_schema(
        {
            "media_id": sha[:16],
            "status": status,
            "reason": reason,
            "producer": {"tool": CORE_PRODUCER, "model": None, "version": _version()},
            "created": now(),
            "time_unit": "s",
            "path": rel,
            "sha256": sha,
            "size_bytes": key["size"],
            "quick_key": key,
            "role": role,
            **facts,
        },
        "media",
        schemas.version("media"),
    )
    problems = contract.check_doc(doc, "media")
    if problems:
        raise _contract_refusal(_media_rel(sha[:16], "media"), problems)
    return doc


def _media_rel(media_id: str, name: str) -> str:
    return f"{ANALYSIS_DIR}/{MEDIA_DIR}/{media_id}/{name}.json"


def _check_media_id(media_id) -> str:
    if not isinstance(media_id, str) or not MEDIA_ID_RE.fullmatch(media_id):
        raise _refused(
            "bad_media_id",
            ValueError("media_id must be 16 lowercase hexadecimal characters (example: 9f86d081884c7d65)."),
        )
    return media_id


def _entry(index: dict | None, *, path=None, media_id=None) -> dict | None:
    for entry in (index or {}).get("media", []):
        if (path is not None and entry["path"] == path) or (media_id is not None and entry["media_id"] == media_id):
            return entry
    return None


def _set_role(project: Path, rel: str, role: str) -> dict:
    """Unchanged media (equal size and mtime) with a new role: replaces only the role, without a full hash."""
    with analysis_lock(project):
        index = _read_index(project) or _new_index()
        entry = _entry(index, path=rel)
        if entry is None:
            return {}
        entry["role"] = role
        try:
            doc = _read_doc(project, _media_rel(entry["media_id"], "media"), "media")
        except contract.Invalid:
            doc = None
        if doc is not None:
            _write_json(project, _media_rel(entry["media_id"], "media"), {**doc, "role": role})
        _write_index(project, index)
        return dict(entry)


def _full_hash(path: Path, info: os.stat_result, rel: str, progress) -> str:
    if progress is not None:
        progress(rel, info.st_size)
    try:
        sha = ledger.digest(path)
    except OSError:
        raise _refused("unreadable", ValueError(f"Could not read {rel}.")) from None
    after = os.lstat(path)
    if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
    ):
        raise _refused(
            "changed_while_reading",
            ValueError(f"{rel} changed while it was being read. Register it again when the copy is finished."),
        )
    return sha


def _place(project: Path, index: dict, doc: dict) -> dict:
    """Index entry for the new `media.json`; the same media still present at another path is refused.

    The components already written for the same `media_id` are still valid (the media is the
    same, only the path changed); the old entry of the path, if it was other media, goes away.
    """
    rel, media_id = doc["path"], doc["media_id"]
    twin = _entry(index, media_id=media_id)
    if twin is not None and twin["path"] != rel and strict_lexists(project / twin["path"]):
        raise _refused(
            "twin_exists",
            ValueError(
                f"{rel} has the same bytes as {twin['path']}, which is already registered. "
                "Register only one of the files, or delete the copy."
            ),
        )
    components = dict(twin["components"]) if twin else {}
    components["media"] = doc["status"]
    index["media"] = [e for e in index["media"] if e["path"] != rel and e["media_id"] != media_id]
    entry = {"media_id": media_id, "path": rel, "role": doc["role"], "quick_key": doc["quick_key"]}
    entry["components"] = components
    index["media"].append(entry)
    return entry


def _log_media(entry: dict, started: float, hashed: bool) -> None:
    """`analysis_media` (INFO): the media was registered, as id, role, status and size; never the path."""
    logs.event(
        _log,
        logging.INFO,
        "analysis_media",
        media_id=entry["media_id"],
        role=entry["role"],
        hashed=hashed,
        status=(entry.get("components") or {}).get("media"),
        size=(entry.get("quick_key") or {}).get("size"),
        ms=round((time.monotonic() - started) * 1000),
    )


def ensure_media(project, rel, role=None, *, probe=True, progress=None) -> dict:
    """Register the media `rel` in the index (hash only when the quick key does not match) and return the entry.

    The returned entry has `hashed` (whether the whole sha256 was calculated now). The full
    hash and ffprobe run outside the lock; `progress(rel, bytes)` is called before the hash.
    """
    started = time.monotonic()
    project = _root(project)
    path, info = _media_file(project, rel)
    index = _read_index(project)
    known = _entry(index, path=rel)
    # The stored role (an earlier `--role`) wins over the one inferred from the folder.
    role = role or (known["role"] if known else None) or _inferred_role(rel)
    if role is not None and role not in vocab.MEDIA_ROLES:
        raise _refused(
            "unknown_role", ValueError(f"Unknown role {role!r}; use one of: {', '.join(vocab.MEDIA_ROLES)}.")
        )
    if role is None:
        raise _refused(
            "no_role",
            ValueError(
                f"The folder of {rel} does not say its role. Pass --role (aroll, broll, footage, music, sfx, "
                "narration, title, animation or unknown)."
            ),
        )
    if known is not None and _unchanged(info, known["quick_key"]):
        if known["role"] == role:
            _log_media(known, started, hashed=False)
            return {**known, "hashed": False}
        renewed = _set_role(project, rel, role)
        if renewed:
            _log_media(renewed, started, hashed=False)
            return {**renewed, "hashed": False}
    key = quick_key(path, info, rel)
    sha = _full_hash(path, info, rel, progress)
    doc = _media_doc(rel, sha, key, role, _probe(path) if probe else (*_UNPROBED, dict(_EMPTY_FACTS)))
    with analysis_lock(project):
        index = _read_index(project) or _new_index()
        entry = _place(project, index, doc)
        _write_json(project, _media_rel(entry["media_id"], "media"), doc)
        _write_index(project, index)
    _log_media(entry, started, hashed=True)
    return {**entry, "hashed": True}


def match(project, rel) -> tuple[str, dict | None]:
    """(`"fresh"` | `"stale"` | `"absent"`, entry) of `rel`, without ever hashing the whole file.

    `stale`: there is an entry, but the file changed (or is gone) since it was registered.
    """
    project = _root(project)
    try:
        index = _read_index(project)
    except ValueError:
        return "absent", None
    entry = _entry(index, path=rel)
    if entry is None:
        return "absent", None
    try:
        path, info = _media_file(project, rel)
    except ValueError:
        return "stale", entry
    del path  # only the `lstat` matters: a different size or mtime is `stale`, without reading the sample
    return ("fresh" if _unchanged(info, entry["quick_key"]) else "stale"), entry


def lookup(project, rel) -> dict | None:
    """The index entry of `rel` when the quick key still matches; it never hashes the whole file."""
    state, entry = match(project, rel)
    return entry if state == "fresh" else None


def read_component(project, media_id, name) -> dict | None:
    """The component `name` of the media, validated; `None` without a file; `contract.Invalid` when unusable."""
    if name not in contract.COMPONENTS:
        raise ValueError(f"Unknown analysis component: {name}.")
    rel = _media_rel(_check_media_id(media_id), name)
    doc = _read_doc(_root(project), rel, name)
    if doc is not None and doc["media_id"] != media_id:
        raise contract.Invalid("MEDIA_ID_MISMATCH", f"{rel}: $.media_id")
    return doc


def _plain(doc, label: str):
    """Copy with JSON types only, by the rules of the reader (NaN, a secret and an absolute path are refused)."""
    try:
        text = json.dumps(doc, allow_nan=True)
        return contract.parse(('{"value":' + text + "}").encode("utf-8"), label)["value"]
    except contract.Invalid as exc:
        raise ValueError(f"{label} was refused ({exc}).") from None
    except (TypeError, ValueError, RecursionError):
        raise ValueError(f"{label} must be a JSON object.") from None


def write_component(project, media_id, name, doc, *, producer) -> Path:
    """Write `analysis/media/<media_id>/<name>.json`: header set by the core, validated, atomic replacement.

    The core sets `schema`, `media_id`, `producer`, `created` and `time_unit`. The media must
    be in the index, and `media.json` does not go through here (only `ensure_media` writes it).

    Raises:
        ValueError: every refusal, including a `doc` that is not a JSON object (wrong type), never
            `TypeError`: `AnalysisAccess.write` (`ctx.analysis.write`) turns `ValueError` into
            `ApiError` for the plugin, and a `TypeError` would come out as INTERNAL_ERROR.
    """
    if name == "media":
        raise _refused(
            "core_component",
            ValueError("media.json belongs to the core: register the media with analysis --action register."),
        )
    if name not in contract.COMPONENTS:
        raise _refused("unknown_component", ValueError(f"Unknown analysis component: {name}."))
    rel = _media_rel(_check_media_id(media_id), name)
    body = _plain(doc, rel)
    if not isinstance(body, dict):
        raise _refused("not_an_object", ValueError(f"{rel} must be a JSON object."))
    header = {"media_id": media_id, "producer": dict(producer), "created": now(), "time_unit": "s"}
    full = versioning.stamp_schema(
        {**{k: v for k, v in body.items() if k not in _FORCED}, **header}, name, schemas.version(name)
    )
    problems = contract.check_doc(full, name)
    if problems:
        raise _contract_refusal(rel, problems)
    project = _root(project)
    with analysis_lock(project):
        index = _read_index(project)
        entry = _entry(index, media_id=media_id)
        if index is None or entry is None:
            raise _refused(
                "media_not_indexed",
                ValueError(
                    f"media_id {media_id} is not in analysis/index.json. First run analysis --action register --path "
                    "MEDIA."
                ),
            )
        written = _write_json(project, rel, full)
        entry["components"][name] = full["status"]
        _write_index(project, index)
    logs.event(
        _log,
        logging.INFO,
        "analysis_component",
        media_id=media_id,
        component=name,
        plugin=producer["tool"],
        status=full["status"],
    )
    return written


def _marker_order(item):
    return item["media_id"], item["start"], item["id"]


def write_markers(project, producer, markers) -> Path:
    """Replace the markers of `producer["tool"]` in `analysis/markers.json`, keeping those of the others."""
    rel = f"{ANALYSIS_DIR}/{MARKERS_FILE}"
    items = _plain(markers, rel)
    if not isinstance(items, list) or any(not isinstance(m, dict) for m in items):
        raise _refused("not_a_list", ValueError(f"{rel}: the markers must be a list of objects."))
    tool = producer["tool"]
    fresh = [{**item, "producer": dict(producer)} for item in items]
    project = _root(project)
    with analysis_lock(project):
        index = _read_index(project)
        for item in fresh:
            if _entry(index, media_id=item.get("media_id")) is None:
                raise _refused(
                    "media_not_indexed",
                    ValueError(
                        f"{rel}: media_id {item.get('media_id')!r} is not in analysis/index.json. First run analysis "
                        "--action register --path MEDIA."
                    ),
                )
        try:
            current = _read_doc(project, rel, "markers")
        except contract.Invalid as exc:
            raise _refused(
                "index_unusable",
                ValueError(f"{rel} cannot be used ({labels.reason(exc)}). Restore a valid copy or delete the file."),
                code=exc.code,
            ) from None
        kept = [m for m in (current or {}).get("markers", []) if m["producer"]["tool"] != tool]
        doc = versioning.stamp_schema(
            {"updated": now(), "time_unit": "s", "markers": sorted(kept + fresh, key=_marker_order)},
            "markers",
            schemas.version("markers"),
        )
        problems = contract.check_doc(doc, "markers")
        if problems:
            raise _contract_refusal(rel, problems)
        written = _write_json(project, rel, doc)
    logs.event(_log, logging.INFO, "analysis_markers", plugin=tool, markers=len(fresh), total=len(doc["markers"]))
    return written


# -- checking and listing ------------------------------------------------------


def _check_file(project: Path, rel: str, name: str, problems: list, media_id=None) -> dict | None:
    try:
        doc = contract.read_json(project, rel)
    except contract.Invalid as exc:
        problems.append({"path": rel, "code": exc.code, "where": exc.where})
        return None
    found = contract.check_doc(doc, name)
    problems.extend({"path": rel, **p} for p in found)
    if not found and media_id is not None and doc.get("media_id") != media_id:
        problems.append({"path": rel, "code": "MEDIA_ID_MISMATCH", "where": "$.media_id"})
    return None if found else doc


def _scan(folder: Path, rel: str, problems: list) -> list[os.DirEntry]:
    """Entries of `folder` without following a link; a link or an item out of place becomes a problem."""
    with os.scandir(folder) as found:
        entries = sorted(found, key=lambda e: e.name)
    kept = []
    for entry in entries:
        if entry.name == LOCK_FILE or (entry.name.startswith(".") and entry.name.endswith(".tmp")):
            continue
        if files.is_link(Path(entry.path)):
            problems.append({"path": f"{rel}/{entry.name}", "code": "UNSAFE_LINK", "where": "$"})
            continue
        kept.append(entry)
    return kept


def _check_media_dir(project: Path, folder: Path, problems: list) -> tuple[list[str], list[str]]:
    """(checked files, `media_id` of each folder in `media/`)."""
    checked, seen = [], []
    base = f"{ANALYSIS_DIR}/{MEDIA_DIR}"
    for entry in _scan(folder, base, problems):
        rel = f"{base}/{entry.name}"
        # lenient: os.DirEntry from scandir, not pathlib: same answer on every Python
        if not entry.is_dir(follow_symlinks=False) or not MEDIA_ID_RE.fullmatch(entry.name):
            problems.append({"path": rel, "code": "UNKNOWN_FILE", "where": "$"})
            continue
        seen.append(entry.name)
        for item in _scan(Path(entry.path), rel, problems):
            name = item.name.removesuffix(".json")
            item_rel = f"{rel}/{item.name}"
            if not item.name.endswith(".json") or name not in contract.COMPONENTS:
                problems.append({"path": item_rel, "code": "UNKNOWN_FILE", "where": "$"})
                continue
            checked.append(item_rel)
            _check_file(project, item_rel, name, problems, media_id=entry.name)
    return checked, seen


def check_all(project) -> dict:
    """Check every file of `analysis/` without writing anything: `{"ok", "files", "problems"}`."""
    project = _root(project)
    folder = project / ANALYSIS_DIR
    problems: list[dict] = []
    checked: list[str] = []
    if not strict_lexists(folder):
        return {"ok": True, "files": [], "problems": []}
    if files.is_link(folder) or not strict_is_dir(folder):
        return {"ok": False, "files": [], "problems": [{"path": ANALYSIS_DIR, "code": "UNSAFE_LINK", "where": "$"}]}
    index = None
    folders: list[str] = []
    for entry in _scan(folder, ANALYSIS_DIR, problems):
        rel = f"{ANALYSIS_DIR}/{entry.name}"
        if entry.name == INDEX_FILE:
            checked.append(rel)
            index = _check_file(project, rel, "analysis_index", problems)
        elif entry.name == MARKERS_FILE:
            checked.append(rel)
            _check_file(project, rel, "markers", problems)
        # lenient: os.DirEntry from scandir, not pathlib: same answer on every Python
        elif entry.name == MEDIA_DIR and entry.is_dir(follow_symlinks=False):
            found, folders = _check_media_dir(project, Path(entry.path), problems)
            checked.extend(found)
        else:
            problems.append({"path": rel, "code": "UNKNOWN_FILE", "where": "$"})
    problems.extend(
        {"path": f"{ANALYSIS_DIR}/{INDEX_FILE}", "code": "MISSING_FILE", "where": f"$.media[{position}]"}
        for position, item in enumerate((index or {}).get("media", []))
        for name in item["components"]
        if _media_rel(item["media_id"], name) not in checked
    )
    if index is not None:
        # Folder of media that left the index (the content changed and got another
        # `media_id`): it stays on disk, but it is reported; only the person deletes it.
        known = {item["media_id"] for item in index["media"]}
        problems.extend(
            {"path": f"{ANALYSIS_DIR}/{MEDIA_DIR}/{media_id}", "code": "ORPHAN_MEDIA", "where": "$"}
            for media_id in folders
            if media_id not in known
        )
    return {"ok": not problems, "files": checked, "problems": problems}


def listing(project) -> list[dict]:
    """The media of the index with the state of each one (`fresh`, `stale`), without hashing or writing."""
    project = _root(project)
    index = _read_index(project)
    rows = []
    for entry in (index or {}).get("media", []):
        state, _ = match(project, entry["path"])
        rows.append(
            {
                "media_id": entry["media_id"],
                "path": entry["path"],
                "role": entry["role"],
                "components": entry["components"],
                "state": state,
            }
        )
    return rows


# -- command -------------------------------------------------------------------


def _progress(rel: str, size: int) -> None:
    """One JSON line on stderr before the hash of a large media file (stdout has only the result)."""
    if size < PROGRESS_MIN_BYTES:
        return
    line = {
        "progress": "analysis_register",
        "path": rel,
        "size_bytes": size,
        "message": f"Calculating the sha256 of {rel} ({size / (1024 * 1024):.0f} MiB). This can take a few minutes.",
    }
    with contextlib.suppress(OSError):  # nobody reads the progress (`2>&1 | head`): the work goes on
        sys.stderr.write(json.dumps(line, ensure_ascii=False) + "\n")
        sys.stderr.flush()


def _refuse_unreadable(project: Path, entry: dict) -> None:
    """Exit with an error when ffprobe did not read the media: the entry stays in the index (`failed`), but
    the person and the agent must not take a `was registered as ...` for success."""
    if (entry.get("components") or {}).get("media") != "failed":
        return
    doc = _read_doc(project, _media_rel(entry["media_id"], "media"), "media") or {}
    reason = str(doc.get("reason") or "no reason given").rstrip(".")
    message = f"The media was registered, but ffprobe could not read it: {reason}. Check the file."
    runtime.record_warning("MEDIA_PROBE_FAILED", message)
    raise _refused("probe_failed", ValueError(message), media_id=entry["media_id"])


def run(args) -> dict:
    """`analysis --action list|check|register`: no output has an absolute path."""
    project = _root(args.project)
    if args.action == "list":
        rows = listing(project)
        line = (
            f"{len(rows)} media file(s) in analysis/index.json."
            if rows
            else "No media registered; run analysis --action register --path aroll/c01.mp4."
        )
        return {"media": rows, "summary": {"line": line}}
    if args.action == "check":
        report = check_all(project)
        logs.event(
            _log,
            logging.INFO if report["ok"] else logging.WARNING,
            "analysis_check",
            ok=report["ok"],
            files=len(report["files"]),
            problems=len(report["problems"]),
            codes=",".join(sorted({row["code"] for row in report["problems"]})) or None,
        )
        line = (
            f"analysis/ passed the check: {len(report['files'])} file(s)."
            if report["ok"]
            else f"analysis/ has {len(report['problems'])} problem(s); see problems."
        )
        return {**report, "summary": {"line": line}}
    if not getattr(args, "path", None):
        from .errors import UsageError

        raise UsageError("analysis --action register needs --path with the media, relative to the project.")
    entry = ensure_media(project, args.path, getattr(args, "role", None), progress=_progress)
    _refuse_unreadable(project, entry)
    verb = "was registered" if entry["hashed"] else "was already registered"
    return {
        **entry,
        "summary": {"line": f"{entry['path']} {verb} as {entry['media_id']} ({entry['role']})."},
    }
