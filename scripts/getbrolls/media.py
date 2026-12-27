# pylint: disable=missing-module-docstring,missing-function-docstring,too-many-arguments
# pylint: disable=too-many-positional-arguments,too-many-locals
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import hashlib
import json
import logging
import math
import os
import re
import subprocess
import time
from pathlib import Path

from . import _paths, effects, logs, redaction
from .config import CAP_EPSILON, cache_root, tool_path
from .errors import PrerequisiteError
from .runtime import record_warning, stderr_tail

_logger = logs.get("media")

# `acquisition` reads it: for a post of a social page, it says what to do.
NO_VIDEO = "The file has no video."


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


def frame_times(start, end, n):
    """Source timestamps sampled by fps=n/(end-start) with start_time=0: bin starts."""
    step = (end - start) / n
    return [round(start + i * step, 3) for i in range(n)]


# Transfer functions of HDR video: PQ (HDR10, HDR10+, Dolby Vision) and HLG.
HDR_TRANSFERS = ("smpte2084", "arib-std-b67")


# Photos in these formats carry the orientation in EXIF, which ffprobe reports on the frame and not on the stream.
_EXIF_SUFFIXES = (".jpg", ".jpeg")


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
    d = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            op="probe",
        )
    )
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise ValueError(NO_VIDEO)
    if not (v.get("width") and v.get("height")):
        # ffprobe goes by the extension: for a broken picture it answers 0x0 instead of failing.
        raise ValueError("The picture or video cannot be read. Check that the file opens, or use another one.")
    a, b = v.get("avg_frame_rate", "0/1").split("/")
    fps = float(a) / float(b) if float(b) else None
    photo = Path(path).suffix.lower() in _EXIF_SUFFIXES
    width, height = displayed_size(v, _first_frame(path) if photo else None)
    return {
        "duration_s": float(d["format"].get("duration", v.get("duration", 0))),
        "width": width,
        "height": height,
        "fps": fps,
        # Only for HDR: the previews and the cut do not convert its colors.
        **({"color_transfer": v["color_transfer"]} if v.get("color_transfer") in HDR_TRANSFERS else {}),
    }


# H.264 in 4:2:0 refuses an odd width or height, which VP9 and AV1 accept: drop the last line or column, no scaling.
EVEN_SIZE = "crop=trunc(iw/2)*2:trunc(ih/2)*2"


# MPEG streams (TS and PS), as cameras and DVDs record: a seek at the input lands after the keyframe and loses the
# start of the range.
_MPEG_SUFFIXES = (".ts", ".mts", ".m2ts", ".m2t", ".tod", ".mpg", ".mpeg", ".vob", ".mod")
# So it seeks this much earlier and decodes the rest up to `start`, frame-accurate.
SEEK_MARGIN_S = 30.0


def _coarse_start(src, start):
    """Where to seek at the input of FFmpeg: near `start`, or earlier when the container does not seek well."""
    return max(0.0, start - SEEK_MARGIN_S) if Path(src).suffix.lower() in _MPEG_SUFFIXES else start


def _range_input(src, start, span):
    """(input arguments, first video filters) that give a picture filter exactly `[start, start + span]`."""
    coarse = _coarse_start(src, start)
    skipped = start - coarse
    trim = f"trim=start={skipped}:duration={span},setpts=PTS-STARTPTS," if skipped else ""
    return ["-ss", str(coarse), "-t", str(skipped + span), "-i", str(src)], trim


def cut(src, dst, start, end):
    dst = Path(dst)
    if _paths.strict_exists(dst):
        raise ValueError("The final file already exists; no file was overwritten.")
    tmp = dst.with_suffix(".part.mp4")
    coarse = _coarse_start(src, start)
    rest = ["-ss", str(start - coarse)] if coarse != start else []
    try:
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                # Input seek: ffmpeg jumps near `start` instead of decoding the source from
                # its first frame (a cut near the end of a long source outran the 180 s
                # budget of `run`). With the re-encode below it stays frame-accurate.
                "-ss",
                str(coarse),
                "-i",
                str(src),
                *rest,
                "-t",
                str(end - start),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-vf",
                EVEN_SIZE,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(tmp),
            ],
            op="cut",
        )
        info = probe(tmp)
        if abs(info["duration_s"] - (end - start)) > max(0.25, 2 / (info["fps"] or 10)):
            raise ValueError("The duration of the cut does not match the approved range.")
        run(["ffmpeg", "-v", "error", "-i", str(tmp), "-f", "null", "-"], op="decode_check")
        effects.replace(tmp, dst)
    finally:
        effects.unlink(tmp, missing_ok=True)


def preview(src, dst, start, end):
    source, trim = _range_input(src, start, end - start)
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *source,
            "-vf",
            f"{trim}fps=4/{end - start},scale=480:-2,tile=2x2",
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
        source, trim = _range_input(src, start, end - start)
        base = ["ffmpeg", "-v", "error", "-y", *source]
        scale = f"{trim}scale='min(360,iw)':-2:flags=lanczos"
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
                    f"{trim}fps={n / (end - start)}:start_time=0,scale=480:-2:flags=lanczos,{cell}"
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
            filt = (
                f"{trim}fps={fps},scale='min({w},iw)':-2:flags=lanczos,split[a][b];"
                f"[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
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
    source, trim = _range_input(src, start, span)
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
                    f"{trim}fps={n / span}:start_time=0,scale=240:-2:flags=lanczos,"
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


# Extensions that already say that the file is a still image.
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif")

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
                "scale='min(720,iw)':-2",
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
        run(["ffmpeg", "-v", "error", "-i", str(tmp), "-f", "null", "-"], op="decode_check")
        from .ledger import digest

        if digest(src) != digest(tmp):
            raise ValueError("The copy of the image does not match the original.")
        effects.replace(tmp, dst)
