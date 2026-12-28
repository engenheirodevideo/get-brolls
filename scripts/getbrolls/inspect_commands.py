"""`inspect` and `preview --scan`: what the source says about itself, the candidate windows and the scan for ranges."""

import copy
import logging
import re
from pathlib import Path

from . import logs
from .acquisition import candidate_arg
from .config import CAP_EPSILON
from .fetch_commands import preview_files
from .file_type import refuse_photo_as_video
from .media import probe
from .models import id_stem
from .rendering import render
from .runtime import record_warning
from .summaries import _count

_log = logs.get("commands")


def _inspect_windows_source(windows):
    """Which kind of source data produced the candidate windows, for the `inspect` event."""
    sources = {(w or {}).get("source") for w in windows}
    if "subtitle" in sources:
        return "subtitles"
    if "chapter" in sources:
        return "chapters"
    if "description_timestamp" in sources:
        return "description"
    return "none"


def _validate_scan_flags(cmd, args):
    """`preview --scan` does not combine with --start/--end or --reference-only."""
    if not (cmd == "preview" and args.scan):
        return
    if args.start is not None or args.end is not None:
        raise ValueError(
            "--scan covers the whole video: do not combine it with --start/--end. "
            "Choose the range later, by looking at the scan."
        )
    if args.reference_only:
        raise ValueError("--scan needs the working media; do not use it with --reference-only.")


# A source above this is already a video of a whole event or livestream: the range exists, but
# finding where it is costs a lot, and it is worth a warning before asking for media.
LONG_SOURCE_S = 1800


# Floating-point slack when comparing media times (start/end/duration) in seconds.
TIME_TOLERANCE_S = 0.1


# "360" on its own in the title or the tags of the video; `360p` and `1360` do not count.
_THREE_SIXTY = re.compile(r"(?<![0-9a-zA-Z])360(?![0-9a-zA-Z])", re.IGNORECASE)


def clamp_windows(windows, cap):
    """Shorten the suggested window to the preview limit: one that `preview` refuses is worse than a shorter one.

    It changes only the end, and in place: the window still starts where the source said that the
    subject starts, and the key contract of `candidate_windows` stays the same.
    """
    if not cap or cap <= 0:
        return windows
    for window in windows:
        if window["end_s"] - window["start_s"] > cap + CAP_EPSILON:
            window["end_s"] = round(window["start_s"] + cap, 3)
    return windows


LANGUAGE_NAMES = {"pt": "PT", "en": "EN", "es": "ES", "fr": "FR", "de": "DE", "it": "IT", "ja": "JA"}


def language_warning(probe, query):  # pylint: disable=redefined-outer-name
    # Legacy: occurrence that already existed (body identical to the code before 2.6.0).
    """Language warning: the person's phrase and the captions of the source are in different languages."""
    from .inspecting import language_mismatch

    found = language_mismatch(probe, query)
    if not found:
        return None
    spoken, asked = found
    return (
        f"captions in {LANGUAGE_NAMES.get(spoken, spoken.upper())}, your --query is in "
        f"{LANGUAGE_NAMES.get(asked, asked.upper())}: translate the line into the language of the source"
    )


def _byte_size(size):
    """MB with one decimal; below 0.1 MB, whole KB: "0.0 MB" says nothing."""
    megabytes = size / (1024 * 1024)
    if megabytes >= 0.1:  # noqa: PLR2004 - 0.1 MB: below that it would be "0.0 MB"
        return f"{megabytes:.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def inspect_warnings(probe_data, query=None):
    """Warnings about the source itself, `{code, message}`: what usually becomes rework after the preview."""
    found = []
    language = language_warning(probe_data, query)
    if language:
        found.append({"code": "CAPTIONS_LANGUAGE", "message": language})
    duration = probe_data.get("duration_s")
    if duration and float(duration) > LONG_SOURCE_S:
        found.append({"code": "LONG_SOURCE", "message": f"long source: {round(float(duration) / 60)} min"})
    haystack = " ".join([str(probe_data.get("title") or ""), *(probe_data.get("tags") or [])])
    if _THREE_SIXTY.search(haystack):
        found.append({"code": "VIDEO_360", "message": "360° video"})
    downloaded = probe_data.get("downloaded_bytes")
    if downloaded and probe_data.get("local_copy"):
        # Plugin route: the file arrived through the route (a local copy or the plugin's own
        # download), not through a download by the core; "download ... (0.0 MB)" was confusing.
        text = (
            f"this source has no public metadata, so the analysis used the local copy of the file "
            f"({_byte_size(downloaded)}) that the route {probe_data['local_copy']} brought to the private cache"
        )
        found.append({"code": "LOCAL_COPY_READ", "message": text})
    elif downloaded:
        # This source has no metadata page: the analysis only exists because the whole
        # file came. Stating the price avoids paying it again without noticing.
        text = (
            f"this source has no public metadata, so the analysis had to download the "
            f"whole file ({downloaded / (1024 * 1024):.1f} MB) to the private cache"
        )
        found.append({"code": "WHOLE_FILE_DOWNLOADED", "message": text})
    return found


def _recorded(warnings):
    """The same list, with each warning also in the event of the command."""
    for warning in warnings:
        record_warning(warning["code"], warning["message"])
    return warnings


def _inspect_target(ledger, args):
    """Resolve the target of `inspect`: the candidate (or `None`), the URL and the source that will be read."""
    from .acquisition import direct_media

    c = None
    if args.candidate:
        c = ledger.get(args.candidate)
        if (c.get("media") or {}).get("kind") == "image":
            raise ValueError(
                "A still image has no duration or range to analyze: generate its preview "
                f"directly with `preview --candidate {candidate_arg(c)}`, without `--start` and `--end`."
            )
        url = c.get("source_url")
        if not url and c["provider"] == "local":
            raise ValueError(
                "This candidate is a local file, with no public page to analyze. To look through it, run "
                f"`preview --candidate {candidate_arg(c)} --scan`; then choose the range with `--start` and `--end`."
            )
        if not url and not direct_media(c):
            raise ValueError(
                "This candidate has no public URL to analyze; use `inspect --url` "
                "or import the local original with `resolve --file`."
            )
        source = c
    else:
        url = args.url
        if not (url or "").strip():
            raise ValueError("--url cannot be empty: give the public URL of the source.")
        # `probe_remote` would resolve the same URL just below: resolving it here costs no
        # extra request and reveals a direct-file source before yt-dlp is called.
        from getbrolls import providers

        source = providers.resolve(url)
        if (source.get("media") or {}).get("kind") == "image":
            raise ValueError(
                "This URL is a still image, with no range to analyze: record it with "
                "`resolve --url` and generate the preview with `preview --candidate ID`, without `--start` and `--end`."
            )
    return c, url, source


def remote_target(source, url):
    """`(url, kwargs)` that yt-dlp reads: the video found on a page goes with that page as the referer.

    Without a referer (YouTube, TikTok, direct link), the requested URL goes as always, with no
    extra argument. With one (embedded player), yt-dlp reads the HLS, not the page.
    """
    referer = (source.get("acquisition") or {}).get("referer")
    if referer and source.get("source_url"):
        return source["source_url"], {"referer": referer}
    return url, {}


def inspect_source(ledger, args, config=None):
    """What the source already says about itself, before a range is chosen.

    On the normal route (a page that yt-dlp reads) no media is requested: only metadata and
    captions. For a direct-file source (NASA, Commons, stock libraries), the duration that the
    source itself published is used and nothing is downloaded. Without it (NASA video), the duration
    only comes from the file, so `inspect` **downloads the whole file** once to the
    private cache, and says so, with the size, in the summary and in `warnings[]`. A local file
    is analyzed from what `resolve` read of it: the page of its origin is not requested.

    Read-only over decision and range on any route: with `--candidate`, the
    only field that starts to exist in the project is `media.duration_s` (or `media.inspected`, when
    the source does not say its duration); no approval, segment, preview or file in `clips/`.
    """
    from .acquisition import direct_media
    from .inspecting import candidate_windows
    from .social import probe_remote

    max_windows = args.max_windows
    if max_windows is not None and not 1 <= max_windows <= 20:  # noqa: PLR2004 - ints of the message below
        raise ValueError("Use a --max-windows from 1 to 20.")
    c, url, source = _inspect_target(ledger, args)
    if direct_media(source) or source.get("provider") == "local":
        # NASA, Commons and the stock libraries publish the file; `source_url` is the page of the
        # item, and yt-dlp answers "Unsupported URL" for it. The duration comes from the
        # ffprobe of the file itself, and captions do not exist on this route. The same goes for a
        # local file: the page of its origin can have another duration, which would replace the real one.
        probe_data = probe_direct(ledger, source, url)
    else:
        remote_url, via = remote_target(source, url)
        probe_data = probe_remote(remote_url, cache=ledger.root.parent / ".getbrolls-sources", **via)
    cap = float((config or {}).get("max_seconds") or 0)
    windows = clamp_windows(candidate_windows(probe_data, args.query, args.max_windows or 3), cap)
    if c is not None and probe_data["duration_s"]:
        # The only effect on the project: now `set_segment` can refuse what does not fit.
        c["media"]["duration_s"] = probe_data["duration_s"]
        ledger.save("inspect", c)
    elif c is not None and not c["media"].get("duration_s") and not c["media"].get("inspected"):
        # The source does not say how long it is (a live stream): without this, `status` would ask for the same
        # `inspect` forever.
        c["media"]["inspected"] = True
        ledger.save("inspect", c)
    logs.event(
        _log,
        logging.INFO,
        "inspect",
        candidate=c["id"] if c is not None else None,
        windows=len(windows),
        source=_inspect_windows_source(windows),
    )
    return {
        # Verdict first, as in the other commands: how many windows and which is the best.
        "summary": inspect_summary(windows, probe_data, cap, args.query),
        "warnings": _recorded(inspect_warnings(probe_data, args.query)),
        "candidate": c["id"] if c is not None else None,
        "url": url,
        "title": probe_data.get("title"),
        "duration_s": probe_data["duration_s"],
        "chapters": probe_data["chapters"],
        "subtitle_langs": probe_data["subtitle_langs"],
        "subtitle_langs_total": probe_data.get("subtitle_langs_total", len(probe_data["subtitle_langs"])),
        "candidate_windows": windows,
    }


def probe_direct(ledger, source, url=None, stage="inspect"):
    """The same contract as `social.probe_remote`, read from the direct file of the source.

    No chapters and no captions: an mp4 served by URL brings neither. What it does
    bring is the real duration, which is what separates a window from a guess. When the
    source already published the duration (Commons, stock libraries), it is used and nothing is downloaded; only a
    source without that metadata (NASA video) costs the download of the whole file. A local file is
    already on disk, with the duration that `resolve` read: it never downloads.
    """
    from .acquisition import cache_direct_media, route_name
    from .providers import shown_title

    known = (source.get("media") or {}).get("duration_s")
    # A plugin route goes through `cache_direct_media`, which refuses the `fetch` route and says
    # the stage: the shortcut of the published duration only applies to the built-in sources.
    published = float(known) if isinstance(known, (int, float)) and not isinstance(known, bool) and known > 0 else None
    if source.get("provider") == "local" or (route_name(source) is None and published):
        # The source already published the duration in the metadata (Commons sends it in `imageinfo`):
        # downloading the whole file only to measure what is already known cost tens of MB
        # before the person confirmed anything.
        return {
            "downloaded_bytes": 0,
            "local_copy": None,
            "url": url or source.get("source_url") or source.get("media_url"),
            "title": shown_title(source),
            "duration_s": published,
            "chapters": [],
            "subtitle_langs": [],
            "subtitle_langs_total": 0,
            "description": "",
            "tags": [],
            "subtitles": {},
        }
    path = cache_direct_media(ledger, source, stage=stage)
    info = probe(path)
    duration = info.get("duration_s")
    try:
        downloaded = Path(path).stat().st_size
    # lenient: size for the report only: zero when the downloaded file cannot be read
    except OSError:
        downloaded = 0
    return {
        # Analyzing this source cost the whole file; whoever reads the summary needs to know.
        "downloaded_bytes": downloaded,
        # Plugin route: name of the route that brought the local copy (the warning uses another sentence).
        "local_copy": route_name(source),
        "url": url or source.get("source_url") or source.get("media_url"),
        "title": shown_title(source),
        "duration_s": float(duration) if duration else None,
        "chapters": [],
        "subtitle_langs": [],
        "subtitle_langs_total": 0,
        "description": "",
        "tags": [],
        "subtitles": {},
    }


def _clock(seconds):
    total = round(float(seconds or 0))
    return f"{total // 60}:{total % 60:02d}"


def _has_cues(probe):  # pylint: disable=redefined-outer-name
    # Legacy: occurrence that already existed (body identical to the code before 2.6.0).
    """Did any captions really arrive, with lines in them? Announcing a language is not having captions."""
    return any((entry or {}).get("cues") for entry in (probe.get("subtitles") or {}).values())


def inspect_summary(windows, probe, cap=0.0, query=None):  # pylint: disable=redefined-outer-name
    # Legacy: occurrence that already existed (body identical to the code before 2.6.0).
    """`{line, next}` in English: how many windows came out, which is the best and what to do with it."""
    # Without this, "None matched the phrase" looks like an answer about the content of the source
    # when what happened is that the phrase and the captions are in different languages.
    mismatch = language_warning(probe, query)
    if not windows:
        return {
            "line": "The source gave no chapters, captions or time marks: there is nowhere to start."
            + (f" Warning: {mismatch}." if mismatch else ""),
            "next": "Run `preview --scan` to see the grid of the whole video and choose the range by looking.",
        }
    best = windows[0]
    found = best["score"] > 0
    # A clock window without a single line read: these are evenly spaced points, and
    # calling them a "starting point" would suggest that someone read the video.
    blind = not found and not _has_cues(probe) and best.get("source") == "even_spacing"
    where = f"{_clock(best['start_s'])}–{_clock(best['end_s'])}"
    if found:
        middle = f"The closest one to what you asked for is at {where}"
    elif blind:
        middle = (
            f"No captions were obtained for this source: no line was read, and {where} is only "
            "an evenly spaced point on the clock, not a range that was found"
        )
    else:
        middle = f"None matched the phrase, so the first one is only a starting point: {where}"
    line = (
        f"Analyzed the source and picked {_count(len(windows), 'window', 'windows')}. "
        + middle
        + (f" ({best['source']})." if best.get("source") else ".")
    )
    if probe.get("duration_s"):
        line += f" The video is {_clock(probe['duration_s'])} long."
    if cap:
        # The window already comes cut to the limit; stating the limit avoids asking for a range
        # that `preview` would refuse right after.
        line += f" A preview accepts up to {cap:g} s at a time (GB_PREVIEW_MAX_SECONDS)."
    for warning in inspect_warnings(probe, query):
        line += f" Warning: {warning['message']}."
    return {
        "line": line,
        "next": (
            f"Look at it to confirm: `preview --start {best['start_s']} --end {best['end_s']}`"
            if found
            else "Confirm before you download: `preview --scan` shows the grid of the whole "
            f"video, or generate the preview of {where} and look at the contact sheet."
        ),
    }


def _scan_note(start, end, duration, ceiling, has_segment=False):
    """Sentence in English saying which range of the source went into the grid, and why.

    `start`/`end` are source time, the same numbers as the labels: saying "the
    first N s" when the working media starts at minute 2 would send the person
    to look in the wrong place.
    """
    span = end - start
    ignored = (
        " The scan ignores the range already chosen for this candidate: it is "
        "exploratory and does not set or invalidate a range."
        if has_segment
        else ""
    )
    if end >= duration - TIME_TOLERANCE_S and start <= TIME_TOLERANCE_S:
        return f"Downloaded and scanned the whole video ({span:.0f} s) to build the grid." + ignored
    if span >= float(ceiling) - 0.1 and duration > float(ceiling):
        return (
            f"Scanned from {_clock(start)} to {_clock(end)} ({span:.0f} s) of a video of "
            f"{duration:.0f} s: the GB_SCAN_MAX_SECONDS limit is {int(ceiling)} s. To see "
            "the rest, raise the limit or scan the candidate again after you choose "
            "a range." + ignored
        )
    return (
        f"Scanned from {_clock(start)} to {_clock(end)} ({span:.0f} s) of a video of "
        f"{duration:.0f} s: the working media available here does not cover the rest. The "
        "labels of the grid show the time in the source, not in the downloaded file." + ignored
    )


def _scan_known_duration(ledger, c):
    """Known duration of the candidate, asking the source if it was not inspected yet."""
    duration = c["media"].get("duration_s")
    if c["provider"] == "local":
        refuse_photo_as_video(c, c["local_path"])
        # An earlier version did not measure a file that does not say its length.
        return duration or probe(c["local_path"])["duration_s"]
    if duration:
        return duration
    from .acquisition import direct_media

    if direct_media(c):
        # Direct-file source: yt-dlp does not read its page, but ffprobe reads
        # the file, and it is the same file that the scan will use right after.
        probe_data = probe_direct(ledger, c, stage="scan")
    else:
        from .social import probe_remote

        remote_url, via = remote_target(c, c["source_url"])
        probe_data = probe_remote(remote_url, cache=ledger.root.parent / ".getbrolls-sources", **via)
    duration = probe_data["duration_s"]
    if duration:
        c["media"]["duration_s"] = duration
    return duration


def _scan_prepare_span(ledger, c, config, duration):
    """Make sure the working media is there and return {source, offset, local_start, span, duration}."""
    # The limit applies to the real duration: asking for 900 s of a 126 s video makes the source
    # return less than what was asked, and the grid would be labeled with times that do not exist.
    span = min(duration, float(config["scan_max_seconds"]))
    if c["provider"] != "local":
        from .acquisition import prepare_source

        # On a copy: the working file of the chosen range is part of what the approval signs, and a scan decides
        # nothing. The private cache keeps the file, so a `preview` of a range of this video does not download it again.
        c = copy.deepcopy(c)
        # `tolerant`: scanning the whole video cannot fail because the source delivered
        # a few seconds less than it announced.
        prepare_source(ledger, c, 0, span, tolerant=True, stage="scan")
    source = c.get("local_path")
    if not source:
        raise ValueError("The scan needs the working media; this source only allows a still reference.")
    offset = c.get("local_start_s", 0)
    # Time of the working file for ffmpeg; time of the source in the labels.
    local_start = max(0, -offset)
    # The grid is measured by what exists in the working file, not by what was asked for:
    # otherwise the last frames come out empty and the labels point to nothing.
    available = c.get("local_duration_s")
    if available is None:
        from .media import probe as probe_media

        available = probe_media(source).get("duration_s")
    if available:
        span = min(span, max(0.0, float(available) - local_start))
    if span <= 0:
        raise ValueError("The working media has no frames to scan; generate a preview of the range that you want.")
    return {"source": source, "offset": offset, "local_start": local_start, "span": span, "duration": duration}


def _scan_record(ledger, c, config, result, span_info):
    """Write the result of the scan to the candidate and log the preview event."""
    # pylint: disable=duplicate-code
    # The `preview` event repeats the format of `_log_preview`; the fields come from different places.
    offset, local_start, span, duration = (
        span_info["offset"],
        span_info["local_start"],
        span_info["span"],
        span_info["duration"],
    )
    # `scan` stays out of `preview`/`segment`: scanning decides nothing and invalidates nothing.
    # The labels come out in source time, and that is the same range that the note describes.
    covered_start = float(offset) + local_start
    covered_end = covered_start + span
    capped = span < duration - 0.1
    c["scan"] = {
        **result,
        "capped": capped,
        "duration_s": duration,
        # Range of the source that the grid covers, on the same clock as `frame_times_s`.
        "start_s": round(covered_start, 3),
        "end_s": round(covered_end, 3),
        # What really went into the grid, in seconds of downloaded media.
        "downloaded_seconds": round(span, 3),
        "note": _scan_note(
            covered_start,
            covered_end,
            duration,
            config["scan_max_seconds"],
            has_segment=c["segment"]["start_s"] is not None,
        ),
    }
    ledger.save("preview", c)
    render(ledger)
    logs.event(
        _log,
        logging.INFO,
        "preview",
        candidate=c["id"],
        start_s=c["scan"]["start_s"],
        end_s=c["scan"]["end_s"],
        revision=c["segment"]["revision"],
        mode="scan",
    )


def scan_candidate(ledger, c, config):
    """Low-resolution contact sheet of the whole video; it does not choose any range."""
    from .media import scan_sheet

    if c.get("media", {}).get("kind") == "image":
        raise ValueError(
            "A still image has nothing to scan: generate its preview with "
            f"`preview --candidate {candidate_arg(c)}`, without `--start` and `--end`."
        )
    duration = _scan_known_duration(ledger, c)
    if not duration and c["provider"] == "local":
        raise ValueError(
            "The length of this file is not known. Choose a range with `--start` and `--end`, "
            "or convert the file to MP4 and import it again."
        )
    if not duration:
        raise ValueError(
            "The duration is not known: run `inspect --candidate " + candidate_arg(c) + "` before you scan."
        )
    span_info = _scan_prepare_span(ledger, c, config, float(duration))
    stem = id_stem(c["id"])
    result = scan_sheet(
        span_info["source"],
        ledger.root / "previews",
        stem,
        span_info["local_start"],
        span_info["span"],
        source_offset=span_info["offset"],
    )
    _scan_record(ledger, c, config, result, span_info)
    return {
        **c,
        # Same contract as the other routes of `preview`: absolute path of everything there
        # is to look at, not only of the scan that was just generated.
        "files": {**preview_files(ledger, c), "scan": str((ledger.root / result["scan_path"]).resolve())},
    }
