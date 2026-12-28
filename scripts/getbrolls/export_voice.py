"""Voice of each scene in the export: real duration and audio track from ffprobe, and captions from a transcript.

The recorded A-ROLL (`aroll/cNN[-take].<ext>`) sets the duration of the scene. The
word-by-word captions come, in this order:

1. from `aroll/<same name>.transcript.json`, next to the video, in the word format
   of HyperFrames (`[{"text", "start", "end"}]`, seconds relative to the file). The
   sidecar belongs to the person and always wins when it is valid;
2. from the transcript in `analysis/media/<media_id>/transcript.json` of the same media,
   found through the index without hashing the video (the quick key has to match);
3. from the estimate.

Any problem in a source becomes a warning and the scene goes on to the next one; the export
never fails because of them.
"""

import errno
import json
import math
import os
import stat
from pathlib import Path

from . import media

SIDECAR_SUFFIX = ".transcript.json"
SIDECAR_MAX_BYTES = 1024 * 1024
MAX_WORDS = 5000
# Word limit of a transcript in `analysis/` (the file can have up to 16 MiB).
MAX_ANALYSIS_WORDS = 200_000
MAX_WORD_CHARS = 100
# Slack for the end of the last word past the duration of the file (whisper rounding).
END_TOLERANCE_S = 0.05


class ProbeMissingError(ValueError):
    """ffprobe is not installed (executable not found): the problem is the tool, not the file."""


def probe_voice(path):
    """`{"duration_s", "width", "height", "has_audio"}` of the voice video; `ValueError` when ffprobe cannot read it
    and `ProbeMissingError` when there is no ffprobe."""
    try:
        raw = media.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            op="probe_voice",
        )
    except FileNotFoundError as exc:
        raise ProbeMissingError("ffprobe not found") from exc
    except ValueError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):  # `media.run` wraps the missing executable
            raise ProbeMissingError(str(exc)) from exc
        raise
    try:
        data = json.loads(raw)
        streams = data.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        if video is None:
            raise ValueError("the file has no video")
        duration = float((data.get("format") or {}).get("duration") or video.get("duration") or 0)
    except (json.JSONDecodeError, AttributeError, TypeError) as exc:
        raise ValueError("the ffprobe answer is not readable") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("the duration is not readable")
    return {
        "duration_s": round(duration, 3),
        "width": video.get("width"),
        "height": video.get("height"),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def sidecar_path(voice_path):
    """`aroll/c03.mov` → `aroll/c03.transcript.json` (same name, with take and side)."""
    voice_path = Path(voice_path)
    return voice_path.with_name(voice_path.stem + SIDECAR_SUFFIX)


def _time(value):
    """Seconds of a sidecar item, or None: only a finite number (bool and text do not count)."""
    if type(value) not in (int, float):
        return None
    try:
        seconds = float(value)
    except (OverflowError, ValueError):
        return None
    return seconds if math.isfinite(seconds) else None


def _word_problem(word, index, previous_start):
    """Reason why a word is not valid (with the index), or None."""
    if not isinstance(word, dict):
        return f"item {index} is not an object"
    text = word.get("text")
    if not isinstance(text, str) or not text.strip():
        return f"item {index} has no text"
    if len(text) > MAX_WORD_CHARS or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):  # noqa: PLR2004 - control characters  # pylint: disable=line-too-long
        return f"item {index} has text that is too long or on more than one line"
    start, end = _time(word.get("start")), _time(word.get("end"))
    if start is None or end is None or not 0 <= start < end:
        return f"item {index} has a time that is not valid"
    if start < previous_start:
        return f"item {index} starts before the previous one"
    return None


def _info_problem(info):
    """Reason to refuse the sidecar by its `stat` (link, hardlink, folder, too large), or None."""
    if stat.S_ISLNK(info.st_mode):
        return "is a link"
    if not stat.S_ISREG(info.st_mode):
        return "is not a file"
    if info.st_nlink != 1:
        return "is a link"
    if info.st_size > SIDECAR_MAX_BYTES:
        return "is over 1 MiB"
    return None


def _open(sidecar):
    """(fd, reason): refuse based on `lstat`, then open without following a link or hanging on a FIFO."""
    try:
        problem = _info_problem(sidecar.lstat())
    except OSError:
        return None, "could not read it"
    if problem:
        return None, problem
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        return os.open(sidecar, flags), None
    except OSError as exc:
        return None, "is a link" if exc.errno == errno.ELOOP else "could not read it"


def _read_limited(fd):
    """Up to `SIDECAR_MAX_BYTES + 1` bytes of the fd (one more reveals a file that is too large)."""
    chunks, size = [], 0
    while size <= SIDECAR_MAX_BYTES:
        chunk = os.read(fd, SIDECAR_MAX_BYTES + 1 - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def _read_bytes(sidecar):
    """(bytes, mtime_ns, reason): check with `fstat` the same file that it reads."""
    fd, problem = _open(sidecar)
    if fd is None:
        return None, None, problem
    raw = mtime_ns = None
    try:
        info = os.fstat(fd)
        problem = _info_problem(info)
        if problem is None:
            raw, mtime_ns = _read_limited(fd), info.st_mtime_ns
    except OSError:
        problem = "could not read it"
    finally:
        os.close(fd)
    if raw is not None and len(raw) > SIDECAR_MAX_BYTES:
        problem = "is over 1 MiB"
    return (None, None, problem) if problem else (raw, mtime_ns, None)


def _read(sidecar):
    """(raw list, mtime_ns, reason): the file has to be regular, small and JSON in UTF-8."""
    raw, mtime_ns, problem = _read_bytes(sidecar)
    if problem or raw is None:
        return None, None, problem
    try:
        data = json.loads(raw.decode("utf-8-sig"))  # BOM from Notepad/PowerShell
    except (ValueError, RecursionError):  # UnicodeDecodeError and JSONDecodeError are ValueError; so is a huge number
        return None, None, "is not JSON in UTF-8"
    if not isinstance(data, list):
        return None, None, "is not a list of words"
    if len(data) > MAX_WORDS:
        return None, None, f"more than {MAX_WORDS} words"
    return data, mtime_ns, None


def _validated(data, voice_duration_s):
    """(words, reason) after checking each item and the end against the duration of the voice."""
    previous = 0.0
    for index, word in enumerate(data):
        problem = _word_problem(word, index, previous)
        if problem:
            return None, problem
        if word["end"] > voice_duration_s + END_TOLERANCE_S:
            return None, "goes past the end of the video"
        previous = word["start"]
    return data, None


def _shifted(words, start_s, duration_s):
    """Words in global time, cut to the window `[start_s, start_s + duration_s)`; and how many fell outside."""
    limit = round(start_s + duration_s, 3)
    kept, dropped = [], 0
    for word in words:
        start = round(word["start"] + start_s, 3)
        end = min(round(word["end"] + start_s, 3), limit)
        if start >= limit or end <= start:
            dropped += 1
            continue
        kept.append({"text": word["text"].strip(), "start": start, "end": end})
    return kept, dropped


def _sidecar_words(voice_path, voice_duration_s, window, label):
    """(global words or None, warnings) from the person's sidecar; without a sidecar, `(None, [])`."""
    sidecar = sidecar_path(voice_path)
    relative = f"aroll/{sidecar.name}"
    # lenient(2): sidecar in the aroll/ folder whose voice file was just read
    if not sidecar.exists() and not sidecar.is_symlink():
        return None, []
    data, mtime_ns, problem = _read(sidecar)
    if problem is None and mtime_ns is not None:
        try:
            if mtime_ns < voice_path.stat().st_mtime_ns:
                return None, [f"{label}: the transcript is older than the A-ROLL: generate it again ({relative})"]
        # lenient: reported as the problem "could not read it", not as an absent transcript
        except OSError:
            problem = "could not read it"
    if problem is None:
        data, problem = _validated(data, voice_duration_s)
    if problem is not None or data is None:
        return None, [f"{label}: {relative} is not valid ({problem}): the captions are estimated"]
    if not data:
        return None, [f"{label}: the transcript is empty: the captions are estimated ({relative})"]
    words, dropped = _shifted(data, *window)
    warnings = [f"{label}: {dropped} word(s) of {relative} go past the end of the scene"] if dropped else []
    return words, warnings


def _relative_to(voice_path, project):
    try:
        return Path(voice_path).resolve().relative_to(Path(project).expanduser().resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _analysis_transcript(voice_path, label, project):
    """(`done`/`done_partial` transcript of `analysis/` or None, warnings); it never hashes the video."""
    from . import analysis
    from .analysis_contract import Invalid

    rel = _relative_to(voice_path, project)
    state, entry = analysis.match(project, rel) if rel is not None else ("absent", None)
    if state == "stale":
        return None, [f"{label}: analysis/ is from another version of the A-ROLL: run analysis --action register"]
    if entry is None:
        return None, []
    try:
        doc = analysis.read_component(project, entry["media_id"], "transcript")
    except (ValueError, Invalid) as exc:
        code = getattr(exc, "code", "not readable")
        return None, [f"{label}: the transcript in analysis/ is not valid ({code}): the captions are estimated"]
    if doc is None or doc["status"] not in ("done", "done_partial"):
        return None, []
    return doc, [f"{label}: the transcript in analysis/ is partial"] if doc["status"] == "done_partial" else []


def _analysis_words(voice_path, voice_duration_s, window, label, project):
    """(global words or None, warnings) from the transcript of `analysis/` for the same media."""
    doc, warnings = _analysis_transcript(voice_path, label, project)
    if doc is None:
        return None, warnings
    if len(doc["words"]) > MAX_ANALYSIS_WORDS:
        return None, [*warnings, f"{label}: the transcript in analysis/ has more than {MAX_ANALYSIS_WORDS} words"]
    # A word with zero duration (common in whisper) does not become a caption: it is dropped before the check.
    spoken = [{k: w[k] for k in ("text", "start", "end")} for w in doc["words"] if w["end"] > w["start"]]
    data, problem = _validated(spoken, voice_duration_s)
    if problem is not None or data is None:
        return None, [
            *warnings,
            f"{label}: the transcript in analysis/ is not valid ({problem}): the captions are estimated",
        ]
    if not data:
        return None, warnings
    words, dropped = _shifted(data, *window)
    if dropped:
        warnings.append(f"{label}: {dropped} word(s) of the transcript in analysis/ go past the end of the scene")
    return words, warnings


def timed_words(voice_path, voice_duration_s, window, label, project=None):
    """(words in global time or None, warnings) for the voice that plays in the scene.

    `window` = `(start_s, duration_s)` of the scene in the whole video; `label` = id of the scene;
    `project` = root of the project, to find the transcript of `analysis/` (without it, only the
    sidecar counts). Without any transcript: `(None, [])`; the captions are estimated, with no warning.
    """
    voice_path = Path(voice_path)
    words, warnings = _sidecar_words(voice_path, voice_duration_s, window, label)
    if words is not None or project is None:
        return words, warnings
    found, more = _analysis_words(voice_path, voice_duration_s, window, label, project)
    return found, warnings + more
