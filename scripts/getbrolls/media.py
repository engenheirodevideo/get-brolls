# pylint: disable=missing-module-docstring,missing-function-docstring,too-many-arguments
# pylint: disable=too-many-positional-arguments,too-many-locals
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import hashlib
import itertools
import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

from . import _paths, effects, logs
from .config import CAP_EPSILON, cache_root, tool_path
from .errors import PrerequisiteError
from .runtime import record_warning, stderr_tail

_logger = logs.get("media")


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
    ffmpeg_path = shutil.which(ffmpeg_path) or ffmpeg_path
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
    """Text of one line of the contact sheet banner, without control characters.

    `:`, `'` and `%` stay as they are on purpose: the text goes through `textfile=` and the
    banner is drawn with `expansion=none`, so ffmpeg treats everything as literal.
    That was exactly where the header disappeared: a title with `%` made drawtext
    try to expand `%{...}` and give up on the whole filter.
    """
    return _CONTROL.sub(" ", str(value or "")).strip()


def clock(seconds):
    """Seconds → M:SS.s for banners and captions (59 → 0:59.0, 122.4 → 2:02.4)."""
    minutes, rest = divmod(float(seconds), 60)
    return f"{int(minutes)}:{rest:04.1f}"


def frame_times(start, end, n):
    """Source timestamps of the `n` frames that `sampled` takes: bin starts."""
    step = (end - start) / n
    return [round(start + i * step, 3) for i in range(n)]


def sampled(n, span):
    """Filter that takes `n` frames of `span` seconds, each one the frame on screen at its time in `frame_times`.

    `round=up`: by default `fps` takes the frame nearest to the middle of the step, half a step after the label.
    """
    return f"fps={n / span}:start_time=0:round=up"


# Transfer functions of HDR video: PQ (HDR10, HDR10+, Dolby Vision) and HLG.
HDR_TRANSFERS = ("smpte2084", "arib-std-b67")


UNREADABLE = "The picture or video cannot be read. Check that the file opens, or use another one."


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
        raise ValueError("The file has no video.")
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
# but a browser shows the JPG and the GIF of a preview pixel by pixel: they come out with the proportion that people see.
SQUARE_PIXELS = "scale='trunc(iw*if(gt(sar,0),sar,1)/2)*2':ih,setsar=1"


# H.264 in 4:2:0 refuses an odd width or height, which VP9 and AV1 accept: drop the last line or column, no scaling.
EVEN_SIZE = "crop=trunc(iw/2)*2:trunc(ih/2)*2"


# How FFmpeg finds a time in a file, from its first bytes. The name does not count: a camera file named `.mp4` may hold
# MPEG-TS, and a downloaded video may have any name.
# MP4/MOV and Matroska/WebM have an index of their keyframes: a seek at the input is exact.
_INDEXED_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")
_MATROSKA = b"\x1a\x45\xdf\xa3"
# In a raw H.264, HEVC or MPEG video, the code after `00 00 01` is below this one, the first of an MPEG-PS.
_PROGRAM_STREAM = 0xBA
# In the others (MPEG-TS and PS, AVI, FLV, Ogg...) a seek may land after the keyframe and lose the start of the range:
# it seeks this much earlier, or more when there is no keyframe in between, and decodes the rest up to `start`.
SEEK_MARGIN_S = 30.0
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


class _Packets(NamedTuple):
    """What a file has from a seek on, in seconds of the file: `pictures` are (time, keyframe) in time order."""

    pictures: list[tuple[float, bool]]
    data_end: float
    rate: str


class _Window(NamedTuple):
    """How FFmpeg gives a range: `seek` at the input, `skip` to decode and drop, and `hold`, the filters that keep a
    still frame on screen. `late` is how much the picture of the source itself starts after the range."""

    seek: float
    skip: float
    span: float
    hold: str = ""
    late: float = 0.0


def _seconds(value):
    """A time for FFmpeg, which does not read the `1e-07` that Python writes for a very small number."""
    text = str(value)
    return f"{value:.9f}" if "e" in text else text


def _container(src):
    """`indexed`, `raw` (a video stream without times) or `loose`, by content; `None` when the file does not open."""
    try:
        with Path(src).open("rb") as stream:
            head = stream.read(16)
    # FFmpeg opens the same file next, and its error is the one that the person gets.
    except OSError:
        return None
    if head.startswith(_MATROSKA) or head[4:8] in _INDEXED_BOXES:
        return "indexed"
    code = head[1:] if head.startswith(b"\x00\x00\x00\x01") else head
    return "raw" if code[:3] == b"\x00\x00\x01" and code[3] < _PROGRAM_STREAM else "loose"


def _packets(src, seek, end, limits=()):
    """List the packets of `src` from `seek` to a little after `end`, without decoding anything."""
    entries = (
        "format=start_time:stream=index,codec_type,r_frame_rate:"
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
    return _Packets(sorted(pictures), data_end, video.get("r_frame_rate") or "")


def _reach(src, start, end, limits=()):
    """(where to seek at the input, packets from there to `end`, or `None` when ffprobe cannot list them)."""
    kind = _container(src)
    if kind is None:
        return start, None
    if kind == "raw":
        return 0.0, None
    margin = 0.0 if kind == "indexed" else SEEK_MARGIN_S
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


def _hold_filters(rate, length):
    """Filters that repeat the frame on screen at a constant rate, for `length` seconds after the last frame."""
    try:
        above, below = rate.split("/")
        known = _HOLD_RATES[0] <= int(above) / int(below) <= _HOLD_RATES[1]
    except (ValueError, ZeroDivisionError):
        known = False
    return f"fps={rate if known else _HOLD_RATE},tpad=stop_mode=clone:stop_duration={_seconds(length)},"


def _window(src, start, end, *, limits=(), whole=True):
    """The `_Window` of `[start, end]` in `src`. With `whole`, a file that does not have the whole range is refused;
    without it, the range ends where the file does."""
    seek, found = _reach(src, start, end, limits)
    if found is None or not found.pictures:
        return _Window(seek, start - seek, end - start)
    if end > found.data_end + _END_SLACK_S:
        # ffprobe stops at the first packet after the end, and with few frames per second the ones before it in time may
        # come later in the file: it looks further before it says that the file ends here.
        found = _packets(src, seek, end + SEEK_MARGIN_S, limits)
    if end > found.data_end + _END_SLACK_S:
        if not whole:
            end = max(found.data_end, start + _HELD_FRAME_S)
        elif _container(src) != "indexed" or cut_short(src):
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
    if max(after - before for before, after in itertools.pairwise(marks)) <= _HELD_FRAME_S + _SAME_FRAME_S:
        return _Window(seek, start - seek, end - start, late=late)
    # The frame on screen at `start` begins before it: a direct seek goes back to it.
    seek = min(seek, max(0.0, first - _HELD_FRAME_S / 2))
    return _Window(seek, start - seek, end - start, _hold_filters(found.rate, end - seek + 1), late)


def _range_input(window, src):
    """(input arguments, first video filters) that give a picture filter exactly the range of `window`."""
    seek = ["-ss", _seconds(window.seek)] if window.seek else []
    trim = f"trim=start={_seconds(window.skip)}:duration={_seconds(window.span)},setpts=PTS-STARTPTS,"
    return (
        [*seek, "-t", _seconds(window.skip + window.span), "-i", str(src)],
        window.hold + (trim if window.skip or window.hold else ""),
    )


def check_picture(path, window, limits=()):
    """Refuse a clip whose picture starts late or ends early: the length of the file alone may be that of the sound."""
    answer = json.loads(run(["ffprobe", "-v", "error", *limits, "-show_streams", "-of", "json", str(path)], op="probe"))
    video = next(stream for stream in answer["streams"] if stream["codec_type"] == "video")
    above, below = video.get("avg_frame_rate", "0/1").split("/")
    frames = 2 * float(below) / float(above) if float(above) else 0
    begins = float(video.get("start_time") or 0)
    ends = begins + float(video.get("duration") or window.span)
    if begins > window.late + max(_HELD_FRAME_S, frames) or ends < window.span - max(_END_SLACK_S, frames):
        raise ValueError(
            "The picture of the clip does not cover the approved range, so the clip was not saved. "
            "Convert the file to MP4 with H.264 and import it again, or choose another range."
        )


def encode_range(  # noqa: PLR0913 - the range of `cut` plus what a downloaded file needs
    src, dst, start, end, *, limits=(), whole=True, op="cut"
):
    """Encode `[start, end]` of `src` to `dst` (MP4 H.264/AAC), frame-accurate, and check that its picture covers it."""
    window = _window(src, start, end, limits=limits, whole=whole)
    # Input seek: ffmpeg jumps near `start` instead of decoding the source from its first frame (a cut near the end of
    # a long source outran the 180 s budget of `run`). With the re-encode below it stays frame-accurate.
    seek = ["-ss", _seconds(window.seek)] if window.seek else []
    skip = ["-ss", _seconds(window.skip)] if window.skip else []
    run(
        [
            *("ffmpeg", "-v", "error", "-y", *seek, *limits, "-i", str(src)),
            *(*skip, "-t", _seconds(window.span), "-map", "0:v:0", "-map", "0:a?"),
            *("-vf", window.hold + EVEN_SIZE, "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p"),
            *("-c:a", "aac", "-movflags", "+faststart", str(dst)),
        ],
        op=op,
    )
    return window


def cut(src, dst, start, end):
    dst = Path(dst)
    if _paths.strict_exists(dst):
        raise ValueError("The final file already exists; no file was overwritten.")
    tmp = dst.with_suffix(".part.mp4")
    try:
        window = encode_range(src, tmp, start, end)
        info = probe(tmp)
        if abs(info["duration_s"] - (end - start)) > max(0.25, 2 / (info["fps"] or 10)):
            raise ValueError("The duration of the cut does not match the approved range.")
        check_picture(tmp, window)
        run(["ffmpeg", "-v", "error", "-i", str(tmp), "-f", "null", "-"], op="decode_check")
        effects.replace(tmp, dst)
    finally:
        effects.unlink(tmp, missing_ok=True)


def preview(src, dst, start, end):
    source, first = _range_input(_window(src, start, end), src)
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *source,
            "-vf",
            f"{first}{sampled(4, end - start)},{SQUARE_PIXELS},scale=480:-2,tile=2x2",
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
    with effects.temp_dir(folder=directory) as stage_dir:
        stage = Path(stage_dir)
        poster = stage / "poster.jpg"
        sheet = stage / "sheet.jpg"
        gif = stage / "preview.gif"
        source, trim = _range_input(_window(src, start, end), src)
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
        run(
            [
                *base,
                "-vf",
                (
                    f"{trim}{sampled(n, end - start)},{SQUARE_PIXELS},scale=480:-2:flags=lanczos,{cell}"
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
            "frame_times_s": frame_times(src_start, src_end, n),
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
                f"{trim}fps={fps},{SQUARE_PIXELS},scale='min({w},iw)':-2:flags=lanczos,split[a][b];"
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
    window = _Window(0.0, 0.0, span)
    if start:
        # Only the frame on screen at `start`: listing a long video to its end would cost more than the scan itself.
        window = _window(src, start, start + 2 * _HELD_FRAME_S, whole=False)._replace(span=span)
    source, trim = _range_input(window, src)
    with effects.temp_dir(folder=directory) as stage:
        sheet = Path(stage) / "scan.jpg"
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                *source,
                "-vf",
                (
                    f"{trim}{sampled(n, span)},tpad=stop_mode=clone:stop={n},{SQUARE_PIXELS},"
                    "scale=240:-2:flags=lanczos,"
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
        "frame_times_s": frame_times(start + source_offset, start + source_offset + span, n),
    }


def _boxes_end(stream, size):
    """Where the last box of an MP4/MOV says that it ends."""
    at = 0
    while at + 8 <= size:
        stream.seek(at)
        head = stream.read(16)
        length = int.from_bytes(head[:4], "big")
        if length == 1:
            length = int.from_bytes(head[8:16], "big")
        # 0: up to the end of the file. A smaller number is not a box.
        if length < 8:  # noqa: PLR2004 - size of the header of a box
            return size
        at += length
    return at


def _ebml_size(data, at):
    """(size, position after it) of a Matroska element; the size is `None` when the file does not say it."""
    length = 9 - data[at].bit_length()
    value = int.from_bytes(data[at : at + length], "big") & ((1 << 7 * length) - 1)
    return (None if value == (1 << 7 * length) - 1 else value), at + length


def _segment_end(stream, size):
    """Where the segment of a Matroska/WebM says that it ends."""
    stream.seek(0)
    data = stream.read(4096)
    header, at = _ebml_size(data, 4)
    at += header or 0
    if data[at : at + 4] != b"\x18\x53\x80\x67":
        return size
    segment, at = _ebml_size(data, at + 4)
    return size if segment is None else at + segment


def _gif_end(stream, size):
    """Where the last block of a GIF ends: after the end of the file when the last one is not whole."""
    stream.seek(0)
    data = stream.read()

    def table(flags):
        return 3 << (flags & 7) + 1 if flags & 0x80 else 0

    at = 13 + table(data[10])
    while at < size and data[at] in (0x21, 0x2C):
        at += 2 if data[at] == 0x21 else 11 + table(data[at + 9])  # noqa: PLR2004 - extension, or image
        while at < size and data[at]:
            at += data[at] + 1
        at += 1
    return at


def cut_short(path):
    """True when the file itself says that it is longer than what is there: an MP4/MOV, Matroska/WebM, AVI or GIF from
    an incomplete download or copy. The other formats do not say how long they are."""
    size = Path(path).stat().st_size
    with Path(path).open("rb") as stream:
        head = stream.read(16)
        try:
            if head.startswith(_MATROSKA):
                return _segment_end(stream, size) > size
            if head[4:8] in _INDEXED_BOXES:
                return _boxes_end(stream, size) > size
            if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
                return int.from_bytes(head[4:8], "little") + 8 > size
            if head.startswith(b"GIF8"):
                return _gif_end(stream, size) > size
        except IndexError:  # it ends in the middle of a header
            return True
    return False


def check_whole(path, info):
    """Refuse a photo or a video of the person that is broken or cut short; `info` is its `probe`."""
    if file_kind(path) == "image":
        decode_photo(path)
    elif cut_short(path):
        duration = info["duration_s"]
        try:
            found = _packets(path, max(0.0, duration - SEEK_MARGIN_S), duration)
            ends = found.data_end
        except PrerequisiteError:
            raise
        except (ValueError, KeyError, StopIteration):
            ends = 0.0
        # A few bytes missing after the last frame do not change what the person sees.
        if not duration or duration - ends > _END_SLACK_S:
            raise ValueError(
                "The video is cut short: the file ends before the video does. Use a complete copy of the file."
            )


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
            message = "The photo is broken or cut short. Use a complete copy of the file."
            raise ValueError(message) from exc  # noqa: TRY004 - the message of the person, not a wrong type
        raise


# Extensions that already say that the file is a still image.
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".jfif", ".jif", ".jpe", ".webp", ".bmp", ".tif", ".tiff", ".gif")

# Signatures of the formats that the sources publish, read from the start of the file. The
# downloaded file arrives without a useful extension (`source.bin`, `download-….part`), and
# the URL does not always say what the server delivered.
_SIGNATURES = (
    (0, b"\xff\xd8\xff", ".jpg"),
    (0, b"\x89PNG\r\n\x1a\n", ".png"),
    (0, b"GIF87a", ".gif"),
    (0, b"GIF89a", ".gif"),
    (0, b"II*\x00", ".tif"),
    (0, b"MM\x00*", ".tif"),
    (0, b"BM", ".bmp"),
    (0, b"\x1a\x45\xdf\xa3", ".webm"),
    (0, b"OggS", ".ogv"),
    (4, b"ftyp", ".mp4"),
)


def sniff_suffix(path, default):
    """Extension from the real content of the file; `default` when no signature matches."""
    try:
        with Path(path).open("rb") as stream:
            head = stream.read(16)
    except OSError:
        return default
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    for offset, magic, suffix in _SIGNATURES:
        if head[offset : offset + len(magic)] == magic:
            return suffix
    return default


# Photos recognized by their signature: only these get an extension in `clips/`.
SNIFFED_IMAGE_SUFFIXES = (".jpg", ".png", ".webp", ".gif", ".tif", ".bmp")


def file_kind(path):
    """`image` or `video`, from the content. A GIF moves: here it is a video, with a range, like the other clips."""
    found = sniff_suffix(path, None)
    return "image" if found in SNIFFED_IMAGE_SUFFIXES and found != ".gif" else "video"


# Photos of phones and browsers that FFmpeg does not open whole. They start with `ftyp`, like an MP4.
_UNSUPPORTED_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis")


def unsupported_photo(path):
    """True for a HEIC, HEIF or AVIF photo, whatever its name."""
    with Path(path).open("rb") as stream:
        head = stream.read(12)
    return head[4:8] == b"ftyp" and head[8:12] in _UNSUPPORTED_BRANDS


def image_suffix(path):
    """Extension of the photo from its content, only for a known format; the rest is refused.

    The extension of the URL does not count: a PPM served as `.jpg`, or an AVIF/HEIC (which
    starts with `ftyp`, like MP4), would come out with a name that lies about the file.
    """
    found = sniff_suffix(path, None)
    if found not in SNIFFED_IMAGE_SUFFIXES:
        raise ValueError(
            "Unknown image format: the file that the source delivered is not JPG, PNG, "
            "WebP, GIF, TIFF or BMP, and a photo is not saved with a made-up extension. "
            "Choose another file or another candidate from the source."
        )
    return found


def image_preview(src, directory, stem):
    directory = Path(directory)
    rel = "previews/" + stem + "-poster.jpg"
    with effects.temp_dir(folder=directory) as stage:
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
    with effects.temp_dir(folder=dst.parent) as stage:
        tmp = Path(stage) / dst.name
        effects.copy_file(src, tmp)
        probe(tmp)
        decode_photo(tmp)
        from .ledger import digest

        if digest(src) != digest(tmp):
            raise ValueError("The copy of the image does not match the original.")
        effects.replace(tmp, dst)
