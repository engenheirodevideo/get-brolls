# pylint: disable=missing-module-docstring,missing-function-docstring,too-many-arguments
# pylint: disable=too-many-positional-arguments,too-many-locals
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import contextlib
import errno
import hashlib
import itertools
import json
import logging
import math
import os
import re
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

from . import _paths, effects, logs, redaction
from .config import CAP_EPSILON, cache_root, tool_path
from .errors import PrerequisiteError
from .file_type import (  # pylint: disable=unused-import
    SNIFFED_IMAGE_SUFFIXES,  # noqa: F401 -- reexported: the SDK documents it here
    UNSUPPORTED_PHOTO,
    container,
    cut_short,
    ends_in_zeros,
    file_kind,
    image_suffix,  # noqa: F401 -- reexported: the SDK documents it here
    sniff_suffix,
)
from .runtime import record_warning, stderr_tail

_logger = logs.get("media")

# What FFmpeg prints, at the end of a line, when the system refuses to open or to write a file.
_REFUSED = (
    (": Permission denied", errno.EACCES),
    (": Operation not permitted", errno.EPERM),
    (": Read-only file system", errno.EROFS),
)
_FULL = (": No space left on device", ": Disk quota exceeded")


def _system_error(args, stderr):
    """The `OSError` behind a failure of FFmpeg (disk full, no permission), or `None` when the media is the problem."""
    lines = [line.strip() for line in str(stderr or "").splitlines()]
    # The output comes last. It is often a provisional file: the person looks at its folder.
    last = Path(args[-1])
    if any(line.endswith(_FULL) for line in lines):
        return OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(last.parent))
    code = next((code for text, code in _REFUSED if any(line.endswith(text) for line in lines)), None)
    if code is None:
        return None
    # FFmpeg names the file that it could not open: an input (after `-i`, or the only file of ffprobe) or the output.
    inputs = [Path(args[at + 1]) for at, arg in enumerate(args[:-1]) if arg == "-i"]
    if last.is_absolute() and any(str(last) in line for line in lines):
        return OSError(code, os.strerror(code), str(last.parent if inputs else last))
    named = next((path for path in inputs if any(str(path) in line for line in lines)), None)
    return OSError(code, os.strerror(code), str(named)) if named else None


def run(args, *, op=None):
    name = args[0]
    label = op or name
    args = [tool_path(name), *args[1:]]
    started = time.monotonic()
    try:
        result = effects.run(
            args, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180
        )
        logs.event(
            _logger,
            logging.INFO,
            "subprocess",
            tool=name,
            op=label,
            ms=round((time.monotonic() - started) * 1000),
            status="ok",
            exit=result.returncode,
        )
        return result.stdout
    except FileNotFoundError as e:
        logs.event(
            _logger,
            logging.WARNING,
            "subprocess",
            tool=name,
            op=label,
            ms=round((time.monotonic() - started) * 1000),
            status="error",
            exit=None,
        )
        # A missing executable is a different problem from an invalid file or range.
        raise PrerequisiteError(
            f"{name} not found: install FFmpeg/ffprobe or set GB_FFMPEG_PATH/GB_FFPROBE_PATH; "
            f"check with {_paths.cli_hint('doctor')}."
        ) from e
    except subprocess.TimeoutExpired as e:
        logs.event(
            _logger,
            logging.WARNING,
            "subprocess",
            tool=name,
            op=label,
            ms=round((time.monotonic() - started) * 1000),
            status="error",
            exit=None,
        )
        raise ValueError(f"{name} passed its time limit (180 s); check the file and the range, or try again.") from e
    except subprocess.CalledProcessError as e:
        logs.event(
            _logger,
            logging.WARNING,
            "subprocess",
            tool=name,
            op=label,
            ms=round((time.monotonic() - started) * 1000),
            status="error",
            exit=e.returncode,
        )
        refused = _system_error(args, e.stderr)
        if refused is not None:
            raise refused from e
        tail = stderr_tail(e.stderr)
        raise ValueError(
            f"{name} failed (exit {e.returncode}); check with {_paths.cli_hint('doctor')}."
            + (f" stderr: {tail}" if tail else "")
        ) from e
    except (subprocess.SubprocessError, OSError) as e:
        logs.event(
            _logger,
            logging.WARNING,
            "subprocess",
            tool=name,
            op=label,
            ms=round((time.monotonic() - started) * 1000),
            status="error",
            exit=None,
        )
        raise ValueError(
            f"Media failure: confirm the file and the range; check with {_paths.cli_hint('doctor')}."
        ) from e


_DRAWTEXT = {}


def _cache_dir():
    return cache_root()


def _drawtext_cache_path(ffmpeg_path):
    """Keyed by ffmpeg path + mtime so a replaced binary invalidates the cache."""
    # Without a pin the name is only `ffmpeg`: the key needs the file that it resolves to on the PATH.
    ffmpeg_path = _paths.which(ffmpeg_path) or ffmpeg_path
    try:
        mtime = Path(ffmpeg_path).stat().st_mtime
    # lenient: cache key only: an ffmpeg it cannot stat gets mtime 0 and a fresh probe
    except OSError:
        mtime = 0
    key = hashlib.sha256(f"{ffmpeg_path}:{mtime}".encode()).hexdigest()
    return _cache_dir() / f"drawtext-{key}.json"


# Usual TrueType fonts per system; GB_FONT_FILE always wins.
DEFAULT_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)


def drawtext_available():
    """True when the resolved ffmpeg was built with the drawtext filter (libfreetype).

    Persisted per-process (`_DRAWTEXT`) and on disk under `GB_CACHE_DIR` (falls back to
    `GETBROLLS_CACHE_DIR`), keyed by the resolved ffmpeg path + mtime, so every CLI process
    doesn't rerun `ffmpeg -filters`.
    """
    try:
        name = tool_path("ffmpeg")
    except ValueError:
        # An invalid pin is reported by doctor as a missing item, not here.
        return False
    if name in _DRAWTEXT:
        return _DRAWTEXT[name]
    cache_path = _drawtext_cache_path(name)
    try:
        # lenient: optional drawtext probe cache: absent means probe again
        if cache_path.is_file():
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            _DRAWTEXT[name] = bool(cached.get("available"))
            logs.event(_logger, logging.DEBUG, "drawtext_probe", available=_DRAWTEXT[name], source="cache")
            return _DRAWTEXT[name]
    except (OSError, ValueError):
        pass
    try:
        listing = run(["ffmpeg", "-hide_banner", "-filters"], op="drawtext_probe")
    except ValueError:
        # The probe itself failed (missing/broken ffmpeg) — different from a working ffmpeg
        # that simply lacks the filter; the caller should know the probe failed. This
        # process-level False is NOT persisted to disk: a real determination (probe ran and
        # found no filter) must not be confused with "we couldn't even ask". record_warning
        # already mirrors a WARNING line into getbrolls.log, so no separate event here.
        record_warning(
            "FFMPEG_PROBE_FAILED",
            "Could not probe the ffmpeg filters; drawtext is treated as not available.",
        )
        return False
    available = " drawtext " in listing
    _DRAWTEXT[name] = available
    logs.event(_logger, logging.INFO, "drawtext_probe", available=available, source="probe")
    try:
        effects.mkdir(cache_path.parent, parents=True, exist_ok=True, mode=0o700)
        temp = cache_path.with_suffix(".tmp")
        with effects.op("fs.write", cache_path):
            temp.write_text(
                json.dumps({"available": available, "checked_at": time.time()}), encoding="utf-8", newline="\n"
            )
            temp.replace(cache_path)
    except OSError:
        pass
    return available


def find_font():
    """Absolute TrueType font for sheet labels, or None; GB_FONT_FILE must exist when set."""
    pinned = os.environ.get("GB_FONT_FILE", "").strip()
    if pinned:
        path = Path(pinned).expanduser()
        if not _paths.strict_is_file(path):
            raise ValueError(f"GB_FONT_FILE does not point to an existing font: {pinned}")
        logs.event(_logger, logging.DEBUG, "font", found=True, source="env")
        return str(path.resolve())
    for candidate in DEFAULT_FONTS:
        # lenient: system font discovery: try the next candidate font
        if Path(candidate).is_file():
            logs.event(_logger, logging.DEBUG, "font", found=True, source="system")
            return str(Path(candidate).resolve())
    logs.event(_logger, logging.DEBUG, "font", found=False, source="system")
    return None


# ffmpeg unescapes a filter option twice: first the filtergraph parser (`[],;` split the
# graph; a quoted run is literal there), then the filter's own option parser (`:` splits
# options; `\\` escapes). See ffmpeg-filters, "Notes on filtergraph escaping".
_OPTION_SPECIAL = re.compile(r"([\\':])")


def _filter_path(path, platform=None):
    """Quote a path as one ffmpeg filter option value, escaped at both levels.

    On Windows, backslashes become `/` first (ffmpeg accepts `C:/...`); elsewhere a
    backslash is part of a file name and stays, escaped like any other `\\`. Level 1
    escapes `\\`, `'` and `:` for the option parser; level 2 wraps it in quotes for the
    filtergraph, where a quote cannot be quoted: it closes the run, goes escaped, and
    a new run opens. A path without a quote comes out as before: `'C\\:/dir/file'`."""
    text = str(path)
    if (platform or os.name) == "nt":
        text = text.replace("\\", "/")
    option = _OPTION_SPECIAL.sub(r"\\\1", text)
    return "'" + option.replace("'", "'\\''") + "'"


# Control characters never reach the banner: a `\n` in the title would break the line
# of the id and of the cut, and a NUL truncates the file that ffmpeg reads.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _banner_text(value):
    """Text of one line of the contact sheet banner, without control characters or characters that nobody sees.

    `:`, `'` and `%` stay as they are on purpose: the text goes through `textfile=` and the
    banner is drawn with `expansion=none`, so ffmpeg treats everything as literal.
    That was exactly where the header disappeared: a title with `%` made drawtext
    try to expand `%{...}` and give up on the whole filter.
    """
    return _CONTROL.sub(" ", redaction.visible(str(value or ""))).strip()


def clock(seconds):
    """Seconds → M:SS.s for banners and captions (59 → 0:59.0, 122.4 → 2:02.4)."""
    minutes, rest = divmod(float(seconds), 60)
    return f"{int(minutes)}:{rest:04.1f}"


def frame_times(start, end, n, first=0.0):
    """Source timestamps of the `n` frames of a sheet: bin starts, and never before `first`, the time from `start` to
    the first picture of the range."""
    step = (end - start) / n
    return [round(start + max(i * step, first), 3) for i in range(n)]


# Transfer functions of HDR video: PQ (HDR10, HDR10+, Dolby Vision) and HLG.
HDR_TRANSFERS = ("smpte2084", "arib-std-b67")


UNREADABLE = "The picture or video cannot be read. Check that the file opens, or use another one."


class NoVideoError(ValueError):
    """The file opens and has no picture: only sound, or nothing."""


def displayed_size(stream, frame=None):
    """(width, height) as people see them: a phone stores a vertical picture lying down, with a rotation mark that
    FFmpeg and the players apply. `stream` is a video stream of ffprobe; `frame`, its first frame."""
    sides = [*(stream.get("side_data_list") or ()), *((frame or {}).get("side_data_list") or ())]
    width, height = stream.get("width"), stream.get("height")
    turned = any(side.get("rotation", 0) % 180 == 90 for side in sides)  # noqa: PLR2004 - degrees
    return (height, width) if turned else (width, height)


def _first_frame(path):
    """The first frame of a photo, for its orientation; `None` when ffprobe does not say."""
    try:
        entries = "frame=width:frame_side_data=rotation"
        args = ["ffprobe", "-v", "error", "-read_intervals", "%+#1", "-show_entries", entries, "-of", "json", str(path)]
        return (json.loads(run(args, op="probe_frame")).get("frames") or [None])[0]
    # Only the orientation is missing: the size of the stream is still right for a photo without the mark.
    except ValueError:
        return None


def probe(path):
    try:
        answer = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], op="probe")
    except ValueError as exc:
        # ffprobe ran and refused the file: the problem is the file, and `doctor` finds nothing wrong.
        if isinstance(exc.__cause__, subprocess.CalledProcessError):
            raise ValueError(UNREADABLE) from exc  # noqa: TRY004 - the message of the person, not a wrong type
        raise
    d = json.loads(answer)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise NoVideoError("The file has no video.")
    if not (v.get("width") and v.get("height")):
        # ffprobe goes by the extension: for a broken picture it answers 0x0 instead of failing.
        raise ValueError(UNREADABLE)
    a, b = v.get("avg_frame_rate", "0/1").split("/")
    fps = float(a) / float(b) if float(b) else None
    # A JPEG carries the orientation in EXIF, which ffprobe reports on the frame and not on the stream.
    photo = sniff_suffix(path, None) == ".jpg"
    width, height = displayed_size(v, _first_frame(path) if photo else None)
    return {
        "duration_s": float(d["format"].get("duration", v.get("duration", 0))),
        "width": width,
        "height": height,
        "fps": fps,
        # Only for HDR: the previews and the cut do not convert its colors.
        **({"color_transfer": v["color_transfer"]} if v.get("color_transfer") in HDR_TRANSFERS else {}),
    }


# A DVD or an older camera stores 16:9 in a 4:3 picture, with pixels that are not square. A player stretches the clip,
# but a browser shows the JPG and the GIF of a preview pixel by pixel: they get the proportion that people see.
SQUARE_PIXELS = "scale='trunc(iw*if(gt(sar,0),sar,1)/2)*2':ih,setsar=1"


# H.264 in 4:2:0 refuses an odd width or height, which VP9 and AV1 accept: drop the last line or column, no scaling.
EVEN_SIZE = "crop=trunc(iw/2)*2:trunc(ih/2)*2"


# In a `loose` container (MPEG-TS and PS, AVI, FLV, Ogg...) a seek may land after the keyframe and lose the start of the
# range: it seeks this much earlier, or more when there is no keyframe in between, and decodes the rest up to `start`.
SEEK_MARGIN_S = 30.0
# The times of `frame_times` have three decimals: a frame that begins less than this after one is the one of that time.
_LABEL_ROUNDING_S = 0.0005
# Two times closer than this are the same frame: the containers round them.
_SAME_FRAME_S = 0.001
# A frame that stays longer than this on screen (screen recordings, slides) is held: without that, the clip starts
# without a picture until the next frame, or ends before the range does.
_HELD_FRAME_S = 0.1
_HOLD_RATES = (10, 60)
_HOLD_RATE = "30"
# A picture that starts up to this much after the sound is normal; more than that is a piece of the video missing.
_LATE_PICTURE_S = 0.5
_END_SLACK_S = 0.25
# In these containers (MPEG-TS, MPEG-PS, Ogg) FFmpeg counts from the first stream that the command uses. A preview uses
# only the picture, and a clip also the sound, which may start before: they would not show the same moment.
_MOVING_ZERO = ("mpegts", "mpeg", "ogg")


class _Packets(NamedTuple):
    """What a file has from a seek on, in seconds of the file: `pictures` are (time, keyframe) in time order, and
    `origin` is the first time written in a file of `_MOVING_ZERO`."""

    pictures: list[tuple[float, bool]]
    data_end: float
    rate: str
    origin: float | None


class _Window(NamedTuple):
    """How FFmpeg gives a range: `seek` at the input, `skip` to decode and drop, and `hold`, the filters that keep a
    still frame on screen. `late` is how much the picture of the source itself starts after the range, and `longest` is
    the longest time that one frame of it stays on screen, when it is known. With an `origin` (see `_MOVING_ZERO`),
    FFmpeg uses the times written in the file."""

    seek: float
    skip: float
    span: float
    hold: str = ""
    late: float = 0.0
    longest: float | None = None
    origin: float | None = None

    def clock(self):
        """(options for the input, when the range starts in the times that they give)."""
        seek = ["-ss", _seconds(self.seek)] if self.seek else []
        if self.origin is None:
            return seek, self.skip
        return ["-copyts", *seek], self.origin + self.seek + self.skip


def _seconds(value):
    """A time for FFmpeg, which does not read the `1e-07` that Python writes for a very small number."""
    text = str(value)
    return f"{value:.9f}" if "e" in text else text


def _packets(src, seek, end, limits=()):
    """List the packets of `src` from `seek` to a little after `end`, without decoding anything."""
    entries = (
        "format=start_time,format_name:stream=index,codec_type,r_frame_rate:"
        "packet=stream_index,pts_time,dts_time,duration_time,flags"
    )
    asked = ["-show_entries", entries, "-of", "json", str(src)]

    def listing(origin):
        interval = f"{_seconds(origin + seek)}%{_seconds(origin + end + 1)}"
        return json.loads(
            run(["ffprobe", "-v", "error", *limits, "-read_intervals", interval, *asked], op="probe_packets")
        )

    # FFmpeg counts from the first time of the file, and `-read_intervals` uses the times written in it: they are the
    # same in almost every file, but not in MPEG.
    data = listing(0.0)
    origin = float(data["format"]["start_time"])
    if abs(origin) > _SAME_FRAME_S:
        data = listing(origin)
    video = next(stream for stream in data["streams"] if stream.get("codec_type") == "video")
    pictures, data_end = [], 0.0
    for packet in data.get("packets") or ():
        time_s = packet.get("pts_time", packet.get("dts_time"))
        # `D`: a packet that the file itself marks to be decoded and not shown.
        if time_s is None or "D" in packet.get("flags", ""):
            continue
        at = float(time_s) - origin
        data_end = max(data_end, at + float(packet.get("duration_time") or 0))
        if packet.get("stream_index") == video["index"]:
            pictures.append((at, "K" in packet.get("flags", "")))
    fixed = data["format"].get("format_name") not in _MOVING_ZERO
    return _Packets(sorted(pictures), data_end, video.get("r_frame_rate") or "", None if fixed else origin)


def _reach(src, start, end, limits=(), margin=SEEK_MARGIN_S):
    """(where to seek at the input, packets from there to `end`, or `None` when ffprobe cannot list them)."""
    kind = container(src)
    if kind is None:
        return start, None
    if kind == "raw":
        return 0.0, None
    margin = 0.0 if kind == "indexed" else margin
    while True:
        seek = max(0.0, start - margin)
        try:
            found = _packets(src, seek, end, limits)
        except PrerequisiteError:
            raise
        except (ValueError, KeyError, StopIteration):
            return (start if kind == "indexed" else 0.0), None
        if not seek or kind == "indexed" or any(key and at <= start for at, key in found.pictures):
            return seek, found
        margin *= 4


def _reach_closer(src, start, end, limits):
    """Like `_reach`, from nearer: one wrong time in the file ends the listing there, and what comes later is good."""
    for part in (3, 10, 30):
        seek, found = _reach(src, start, end, limits, SEEK_MARGIN_S / part)
        if found is not None and found.pictures and end <= found.data_end + _END_SLACK_S:
            return seek, found
    return None


def _hold_filters(rate, length):
    """Filters that repeat the frame on screen at a constant rate, for `length` seconds after the last frame."""
    try:
        above, below = rate.split("/")
        known = _HOLD_RATES[0] <= int(above) / int(below) <= _HOLD_RATES[1]
    except (ValueError, ZeroDivisionError):
        known = False
    # `round=up` gives each output frame what the source shows at its time: by default `fps` may show the next picture
    # half a frame early, after the end of the range. With `settb` the range begins and ends at its exact times.
    return (
        f"setpts=PTS-{_LABEL_ROUNDING_S}/TB,fps={rate if known else _HOLD_RATE}:round=up,"
        f"tpad=stop_mode=clone:stop_duration={_seconds(length)},settb=AVTB,"
    )


def _window(src, start, end, *, limits=(), whole=True):
    """The `_Window` of `[start, end]` in `src`. With `whole`, a file that does not have the whole range is refused;
    without it, the range ends where the file does."""
    seek, found = _reach(src, start, end, limits)
    if found is None or not found.pictures:
        return _Window(seek, start - seek, end - start, origin=found.origin if found else None)
    if end > found.data_end + _END_SLACK_S:
        # ffprobe stops at the first packet after the end, and with few frames per second the ones before it in time may
        # come later in the file: it looks further before it says that the file ends here.
        found = _packets(src, seek, end + SEEK_MARGIN_S, limits)
    if end > found.data_end + _END_SLACK_S and container(src) != "indexed":
        seek, found = _reach_closer(src, start, end, limits) or (seek, found)
    if end > found.data_end + _END_SLACK_S:
        if not whole:
            end = max(found.data_end, start + _HELD_FRAME_S)
        elif container(src) != "indexed" or cut_short(src):
            raise ValueError(
                f"The file ends {end - found.data_end:.1f} s before the end of the range, although it says that it is "
                "longer. It may be cut short: use a complete copy, or choose an earlier range."
            )
    times = [at for at, _key in found.pictures]
    shown = max((at for at in times if at <= start + _SAME_FRAME_S), default=None)
    late = max(0.0, times[0] - start) if shown is None else 0.0
    if whole and late > _LATE_PICTURE_S:
        raise ValueError(
            f"The picture of the file starts {late:.1f} s after the start of the range. Choose a later start."
        )
    first = times[0] if shown is None else shown
    marks = [first, *(at for at in times if start + _SAME_FRAME_S < at < end - _SAME_FRAME_S), end]
    longest = max(after - before for before, after in itertools.pairwise(marks))
    # A very short range at the end of the video may start after its last frame: that frame is held too.
    begins_inside = any(start <= at < end - _SAME_FRAME_S for at in times)
    if longest <= _HELD_FRAME_S + _SAME_FRAME_S and begins_inside:
        return _Window(seek, start - seek, end - start, late=late, longest=longest, origin=found.origin)
    # The frame on screen at `start` begins before it: a direct seek goes back to it.
    seek = min(seek, max(0.0, first - _HELD_FRAME_S / 2))
    return _Window(
        seek, start - seek, end - start, _hold_filters(found.rate, end - seek + 1), late, origin=found.origin
    )


def _range_input(window, src):
    """(input arguments, first video filters) that give a picture filter exactly the range of `window`."""
    seek, starts = window.clock()
    # Not `PTS-STARTPTS`: a picture that starts a little after the range keeps that time, and the labels are right.
    trim = f"trim=start={_seconds(starts)}:duration={_seconds(window.span)},setpts=round(PTS-{_seconds(starts)}/TB),"
    return (
        [*seek, "-t", _seconds(window.skip + window.span), "-i", str(src)],
        window.hold + (trim if starts or window.hold else ""),
    )


# What `metadata=mode=print` says about the only frame that it prints.
_FIRST_PICTURE = re.compile(r"pts_time:(-?[\d.]+(?:e-?\d+)?)")


def _sampled(window, src, n):
    """(input arguments, video filters) that take `n` frames evenly spread in `window`, each one the frame on screen at
    its time in `frame_times`. The run prints when the first picture begins, for `_first_picture`."""
    seek, starts = window.clock()
    covered = _seconds(window.skip + window.span)
    filters = (
        # The last frame stays on screen when the picture ends before the range does.
        f"tpad=stop_mode=clone:stop_duration={covered}",
        # AVI counts time in frames: too coarse to say what is on screen between two of them.
        "settb=AVTB",
        # With `hold`, the frame on screen at the start begins before it. In the other files the clip opens with the
        # next one, so the sheet does too, and the first label is the time of that frame.
        *([f"trim=start={_seconds(starts)}"] if starts and not window.hold else ()),
        f"setpts=round(PTS-({_seconds(starts)}+{_LABEL_ROUNDING_S})/TB)",
        "metadata=mode=add:key=first:value=1:enable='eq(n,0)'",
        "metadata=mode=print:file=-:enable='eq(n,0)'",
        # `round=up`: by default `fps` takes the frame nearest to the middle of the step, half a step after the label.
        f"fps={n / window.span}:start_time=0:round=up",
        f"trim=end_frame={n}",
    )
    return [*seek, "-t", covered, "-i", str(src)], ",".join(filters)


def _first_picture(printed):
    """From the start of the range to its first picture, in seconds, as the run of `_sampled` printed it."""
    found = _FIRST_PICTURE.search(printed or "")
    return max(0.0, float(found[1]) + _LABEL_ROUNDING_S) if found else 0.0


_PICTURE_LOST = (
    "The picture of the clip does not cover the approved range, so the clip was not saved. "
    "Convert the file to MP4 with H.264 and import it again, or choose another range."
)
_NO_WHOLE_FRAME = "The range has no whole frame of the video. Choose a longer range."
_BROKEN_PHOTO = "The photo is broken or cut short. Use a complete copy of the file."
_DAMAGED = (
    "The video is damaged in this range and cannot be read. Choose another range, or use another copy of the file."
)


def _decodes(src, start, end, limits=()):
    """False when FFmpeg finds an error in the picture of `[start, end]` of `src`, only by reading it."""
    seek = ["-ss", _seconds(start)] if start else []
    asked = ["-t", _seconds(end - start), "-map", "0:v:0", "-f", "null", "-"]
    try:
        run(["ffmpeg", "-v", "error", "-xerror", *seek, *limits, "-i", str(src), *asked], op="decode_check")
    except ValueError as exc:
        if isinstance(exc.__cause__, subprocess.CalledProcessError):
            return False
        raise
    return True


@contextlib.contextmanager
def _reading(src, start, end, limits=()):
    """Around the runs of FFmpeg that read `[start, end]` of `src`: when one fails because the file is damaged there,
    the person reads that. Any other failure keeps the text of FFmpeg, and `doctor` is the one that helps."""
    try:
        yield
    except ValueError as exc:
        if isinstance(exc.__cause__, subprocess.CalledProcessError) and not _decodes(src, start, end, limits):
            raise ValueError(_DAMAGED) from exc
        raise


def check_picture(path, window, limits=()):
    """Refuse a clip whose picture starts late, ends early or stops in the middle: the length of the file alone may be
    that of the sound."""
    answer = json.loads(run(["ffprobe", "-v", "error", *limits, "-show_streams", "-of", "json", str(path)], op="probe"))
    video = next(stream for stream in answer["streams"] if stream["codec_type"] == "video")
    above, below = video.get("avg_frame_rate", "0/1").split("/")
    frames = 2 * float(below) / float(above) if float(above) else 0
    begins = float(video.get("start_time") or 0)
    ends = begins + float(video.get("duration") or window.span)
    if begins > window.late + max(_HELD_FRAME_S, frames) or ends < window.span - max(_END_SLACK_S, frames):
        raise ValueError(_PICTURE_LOST)
    if window.longest is None:
        return
    shown = [at for at, _key in _packets(path, 0.0, window.span, limits).pictures]
    still = max((after - before for before, after in itertools.pairwise(shown)), default=0.0)
    if still > window.longest + _LATE_PICTURE_S:
        raise ValueError(
            f"The video is damaged in this range: its picture stops for {still:.1f} s. "
            "Choose another range, or use another copy of the file."
        )


def encode_range(  # noqa: PLR0913 - the range of `cut` plus what a downloaded file needs
    src, dst, start, end, *, limits=(), whole=True, op="cut"
):
    """Encode `[start, end]` of `src` to `dst` (MP4 H.264/AAC), frame-accurate, and check that its picture covers it."""
    window = _window(src, start, end, limits=limits, whole=whole)
    # Input seek: ffmpeg jumps near `start` instead of decoding the source from its first frame (a cut near the end of
    # a long source outran the 180 s budget of `run`). With the re-encode below it stays frame-accurate.
    seek, starts = window.clock()
    skip = ["-ss", _seconds(starts)] if starts else []
    args = [
        *("ffmpeg", "-v", "error", "-y", *seek, *limits, "-i", str(src)),
        *(*skip, "-t", _seconds(window.span), "-map", "0:v:0", "-map", "0:a?"),
        *("-vf", window.hold + EVEN_SIZE, "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p"),
        *("-c:a", "aac", "-movflags", "+faststart", str(dst)),
    ]
    with _reading(src, start, end, limits):
        run(args, op=op)
    return window


def cut(src, dst, start, end):
    dst = Path(dst)
    if _paths.strict_exists(dst):
        raise ValueError("The final file already exists; no file was overwritten.")
    tmp = dst.with_suffix(".part.mp4")
    try:
        window = encode_range(src, tmp, start, end)
        try:
            info = probe(tmp)
        except NoVideoError as exc:
            short = end - start < 2 * _HELD_FRAME_S
            raise ValueError(_NO_WHOLE_FRAME if short else _PICTURE_LOST) from exc
        if abs(info["duration_s"] - (end - start)) > max(0.25, 2 / (info["fps"] or 10)):
            raise ValueError("The duration of the cut does not match the approved range.")
        check_picture(tmp, window)
        run(["ffmpeg", "-v", "error", "-i", str(tmp), "-f", "null", "-"], op="decode_check")
        effects.replace(tmp, dst)
    finally:
        effects.unlink(tmp, missing_ok=True)


def preview(src, dst, start, end):
    source, sampled = _sampled(_window(src, start, end), src, 4)
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *source,
            "-vf",
            f"{sampled},{SQUARE_PIXELS},scale=480:-2,tile=2x2",
            "-frames:v",
            "1",
            str(dst),
        ],
        op="preview",
    )
    # lenient: post-condition of our own ffmpeg write; absent means ffmpeg failed
    if not Path(dst).exists():
        raise ValueError("Could not create the preview.")


def review_preview(  # noqa: PLR0913, PLR0917 - existing size; one field per input the preview/GIF build needs
    src, directory, stem, start, end, config, label=None
):
    """Full selected interval, native aspect, static gallery and bounded GIF.

    The contact sheet follows the original gb_contact.sh: evenly sampled frames tiled
    with padding, and, when ffmpeg has drawtext plus a font, a 1-based index per cell and
    a banner with title, id and window. Without drawtext the sheet is plain and the
    Storyboard prints the per-cell legend from ``frame_times_s`` instead.
    """
    directory = Path(directory)
    if end - start > config["max_seconds"] + CAP_EPSILON:
        raise ValueError(
            "The range is over the preview limit (GB_PREVIEW_MAX_SECONDS); "
            "choose a shorter insert or change the setting."
        )
    # Stage every output before replacing any prior preview.
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=directory) as stage_dir, _reading(src, start, end):
        stage = Path(stage_dir)
        poster, sheet, gif = (stage / name for name in ("poster.jpg", "sheet.jpg", "preview.gif"))
        window = _window(src, start, end)
        source, trim = _range_input(window, src)
        base = ["ffmpeg", "-v", "error", "-y", *source]
        scale = f"{trim}{SQUARE_PIXELS},scale='min(360,iw)':-2:flags=lanczos"
        run([*base, "-vf", scale, "-frames:v", "1", str(poster)])
        n = config["frames"]
        cols = min(4, n)
        rows = math.ceil(n / cols)
        label = label or {}
        # Source-time window for labels: the working file may start mid-source.
        offset = float(label.get("offset") or 0)
        src_start, src_end = start + offset, end + offset
        drawtext_ok = drawtext_available()
        font = find_font() if drawtext_ok else None
        if not font:
            logs.event(
                _logger,
                logging.INFO,
                "fallback",
                kind="plain_sheet",
                reason="no_drawtext" if not drawtext_ok else "no_font",
            )
        cell = ""
        banner = ""
        if font:
            font_opt = _filter_path(font)
            cell = (
                f"drawtext=fontfile={font_opt}:text='%{{eif\\:n+1\\:d}}':x=8:y=8:fontsize=28:"
                "fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=6,"
            )
            title_file = stage / "title.txt"
            title = _banner_text(label.get("title"))
            ident = _banner_text(label.get("id"))
            effects.write_text(
                title_file,
                f"{title}\n[{ident}]  cut {clock(src_start)}–{clock(src_end)}"
                + (f" of {clock(label['duration'])}" if label.get("duration") else "")
                + f"  ·  {n} frames",
                encoding="utf-8",
            )
            banner = (
                f",pad=iw:ih+72:0:72:color=0x0b0b0b,drawtext=fontfile={font_opt}:"
                f"textfile={_filter_path(title_file)}:x=16:y=12:fontsize=26:"
                # `expansion=none`: without it, a title with `%` (or with `\`) makes
                # drawtext try to expand `%{...}`, fail to parse it and take down the
                # whole banner: the header disappeared and the rest of the sheet came out normal.
                "fontcolor=white:line_spacing=8:expansion=none"
            )
        # Sample one frame per bin start across the whole interval, never only its head.
        source, sampled = _sampled(window, src, n)
        printed = run(
            [
                *("ffmpeg", "-v", "error", "-y", *source),
                "-vf",
                (
                    f"{sampled},{SQUARE_PIXELS},scale=480:-2:flags=lanczos,{cell}"
                    f"tile={cols}x{rows}:nb_frames={n}:padding=10:margin=10:color=0x111111{banner}"
                ),
                "-frames:v",
                "1",
                str(sheet),
            ]
        )
        result = {
            "poster_path": "previews/" + stem + "-poster.jpg",
            "contact_sheet_path": "previews/" + stem + "-sheet.jpg",
            "gif_path": None,
            "frame_times_s": frame_times(src_start, src_end, n, _first_picture(printed)),
            "sheet_grid": [cols, rows],
            "sheet_labels": bool(font),
            "config": dict(config),
            "warning": None,
        }
        files = [(poster, result["poster_path"]), (sheet, result["contact_sheet_path"])]
        if config["mode"] == "gif":
            w = config["width"]
            fps = config["fps"]
            colors = config["colors"]
            # `full`: `diff` may leave out the colors of what appears over a still picture, and it does not show.
            filt = (
                # The second `trim`: `fps` repeats the last frame up to the end that the file declares, which may be
                # hours later, and the GIF ends with the range.
                f"{trim}fps={fps},trim=duration={_seconds(end - start)},"
                f"{SQUARE_PIXELS},scale='min({w},iw)':-2:flags=lanczos,split[a][b];"
                f"[a]palettegen=max_colors={colors}:stats_mode=full[p];"
                "[b][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle"
            )
            run([*base, "-filter_complex", filt, "-loop", "0", str(gif)])
            size = gif.stat().st_size
            result["gif_bytes"] = size
            if size <= config["max_mb"] * 1000000:
                result["gif_path"] = "previews/" + stem + ".gif"
                files.append((gif, result["gif_path"]))
            else:
                result["warning"] = (
                    "The GIF is over the size limit; a still preview was delivered. Reduce the "
                    "width/FPS or raise GB_GIF_MAX_MB, and generate it again."
                )
        for source, relative in files:
            effects.replace(source, directory.parent / relative)
    return result


def scan_sheet(  # noqa: PLR0913, PLR0917 - existing size; one field per input the full-video contact sheet needs
    src, directory, stem, start, span, frames=12, source_offset=0
):
    """Scan of the whole video: one frame every span/frames seconds, in low resolution.

    It is not the preview of the shot (that is `review_preview`, bound to GB_PREVIEW_MAX_SECONDS):
    it is the map of the video, to choose where to look. It does not set any range.

    `start` is time in the working file; `source_offset` is where that file starts
    inside the source. `frame_times_s` comes out in source time, as in `review_preview`:
    that is the number the person uses to build the `--start/--end` of `preview`.
    """
    directory = Path(directory)
    effects.mkdir(directory, parents=True, exist_ok=True)
    if span <= 0:
        raise ValueError("The scan needs a known duration greater than zero.")
    n = max(1, int(frames))
    cols = min(4, n)
    rows = math.ceil(n / cols)
    relative = "previews/" + stem + "-scan.jpg"
    # Only the frame on screen at `start`: listing a long video to its end would cost more than the scan itself.
    window = _window(src, start, start + 2 * _HELD_FRAME_S, whole=False)._replace(span=span)
    source, sampled = _sampled(window, src, n)
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=directory) as stage, _reading(src, start, start + span):
        sheet = Path(stage) / "scan.jpg"
        printed = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                *source,
                "-vf",
                (
                    f"{sampled},{SQUARE_PIXELS},scale=240:-2:flags=lanczos,"
                    f"tile={cols}x{rows}:nb_frames={n}:padding=6:margin=6:color=0x111111"
                ),
                "-frames:v",
                "1",
                str(sheet),
            ],
            op="scan",
        )
        # lenient: post-condition of our own ffmpeg write; absent means ffmpeg failed
        if not sheet.exists():
            raise ValueError("Could not scan the video.")
        effects.replace(sheet, directory / (stem + "-scan.jpg"))
    return {
        "scan_path": relative,
        "span_s": round(span, 3),
        "every_s": round(span / n, 3),
        "frames": n,
        "frame_times_s": frame_times(start + source_offset, start + source_offset + span, n, _first_picture(printed)),
    }


def check_whole(path, info):
    """Refuse a photo or a video of the person that is broken or cut short; `info` is its `probe`."""
    if file_kind(path) == "image":
        if cut_short(path):
            raise ValueError(_BROKEN_PHOTO)
        decode_photo(path)
    elif sniff_suffix(path, None) is None and info["duration_s"] <= _STILL_S and _is_other_photo(path):
        raise ValueError(UNSUPPORTED_PHOTO)
    elif _video_cut_short(path, info["duration_s"]):
        raise ValueError(
            "The video is cut short: the file ends before the video does. Use a complete copy of the file."
        )


def _video_cut_short(path, duration):
    if not cut_short(path):
        return ends_in_zeros(path) and not _decodes(path, max(0.0, duration - 1), duration)
    if sniff_suffix(path, None) == ".gif":
        # It does not say how long it should be: what is there would pass for the whole animation.
        return True
    try:
        ends = _packets(path, max(0.0, duration - SEEK_MARGIN_S), duration).data_end
    except PrerequisiteError:
        raise
    except (ValueError, KeyError, StopIteration):
        ends = 0.0
    # A few bytes missing after the last frame do not change what the person sees.
    return not duration or duration - ends > _END_SLACK_S


# FFmpeg gives a still picture no duration, or that of one frame.
_STILL_S = 0.1


def _is_other_photo(path):
    """True for a still picture that FFmpeg opens and the image flow does not take, such as a TGA or a JPEG 2000."""
    asked = ["ffprobe", "-v", "error", "-show_entries", "format=format_name", "-of", "json", str(path)]
    name = json.loads(run(asked, op="probe_format"))["format"]["format_name"]
    return name == "image2" or name.endswith("_pipe")


def decode_photo(path):
    """Decode a photo once: a file cut short still has its size in the header, and only the decoding finds it out."""
    # FFmpeg fills what is missing of a JPEG with grey and goes on, unless it is told to stop at an error. The other
    # formats already stop, and a good TIFF may have an unknown tag that this option refuses.
    strict = ["-err_detect", "explode"] if sniff_suffix(path, None) == ".jpg" else []
    args = ["ffmpeg", "-v", "error", "-xerror", *strict, "-i", str(path), "-frames:v", "1", "-f", "null", "-"]
    try:
        run(args, op="decode_check")
    except ValueError as exc:
        if isinstance(exc.__cause__, subprocess.CalledProcessError):
            raise ValueError(_BROKEN_PHOTO) from exc  # noqa: TRY004 - the message of the person, not a wrong type
        raise


def image_preview(src, directory, stem):
    directory = Path(directory)
    rel = "previews/" + stem + "-poster.jpg"
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=directory) as stage:
        dest = Path(stage) / "poster.jpg"
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-vf",
                # The still poster of a video, and not of a photo: a browser shows the pixels of a photo as they are.
                ("" if file_kind(src) == "image" else SQUARE_PIXELS + ",") + "scale='min(720,iw)':-2",
                "-frames:v",
                "1",
                str(dest),
            ],
            op="poster",
        )
        effects.replace(dest, directory.parent / rel)
    return {
        "poster_path": rel,
        "contact_sheet_path": None,
        "gif_path": None,
        "warning": None,
    }


def copy_image(src, dst):
    dst = Path(dst)
    if _paths.strict_exists(dst):
        raise ValueError("The final file already exists; it was not overwritten.")
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=dst.parent) as stage:
        tmp = Path(stage) / dst.name
        effects.copy_file(src, tmp)
        probe(tmp)
        decode_photo(tmp)
        from .ledger import digest

        if digest(src) != digest(tmp):
            raise ValueError("The copy of the image does not match the original.")
        effects.replace(tmp, dst)
