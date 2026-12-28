"""Social acquisition using the existing yt-dlp/FFmpeg engine, without API keys."""

# pylint: disable=invalid-name,missing-function-docstring,global-statement,too-many-locals,cyclic-import
# Legacy: occurrences that already existed (body identical to the code before 2.6.0); `_sleep_logged`
# is private to the module (guard for a single log per process), not a real constant. The
# cycle (getbrolls.providers <-> getbrolls.social) already existed before 2.6.0: what
# breaks the cycle at run time is the late import in `providers._youtube`.

import contextlib
import contextvars
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import _paths, effects, egress_proxy, labels, logs
from .config import PinError, executable_override, venv_override
from .errors import PrerequisiteError
from .http import ProviderError, public_url
from .runtime import REDACT_LIMIT, record_warning, redact, stderr_tail

_log = logs.get("social")

# The checked egress proxy (`egress_proxy`) of this call to yt-dlp, when the source is an open link, and the
# empty folder that yt-dlp receives as `--ffmpeg-location`. A context variable, not an argument of
# `run`: whoever replaces `run` in the tests keeps the same signature.
_EGRESS: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("getbrolls_egress", default=None)

# The proxy only sees HTTP and `CONNECT`. The `rtmp`, `rtmps` and `ftp` protocols ignore `http_proxy`/`https_proxy`,
# and FFmpeg's HLS accepts a segment and a key at `httpproxy://HOST:PORT/...`, which opens direct TCP to `HOST:PORT`.
# That is why, on the open route, the selector only accepts an `https` or HLS format (`HTTP_PROTOCOL_FILTER`,
# anchored at both ends with `\A` and `\Z`: yt-dlp's `~=` is `re.search`, and `$` would match before a final `\n`;
# never plain-text `http` and never a DASH segment, which the route does not use), without joining
# tracks, and yt-dlp runs without any FFmpeg: it downloads with the native downloader (each fragment and the key go
# through the proxy, and an unknown scheme fails). The cut comes later, local (`cut_local`), with `LOCAL_PROTOCOLS`
# and `LOCAL_FORMATS`: FFmpeg does not open the network or read a playlist.
HTTP_PROTOCOL_FILTER = r"[protocol~='\A(https|m3u8_native|m3u8)\Z']"
OPEN_WEB_FORMAT = "/".join(part + HTTP_PROTOCOL_FILTER for part in ("b[ext=mp4]", "b", "bv*"))
LOCAL_PROTOCOLS = "file"
LOCAL_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,mpegts,matroska,webm"
# The open link downloads the whole video before the cut: a longer time limit than the usual yt-dlp call.
OPEN_WEB_TIMEOUT_S = 900
SEGMENT_FORMAT = "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b"
# The size limit is in the order (`-S`), not in the selectors: `[height<=1080]` measures the long side of a vertical
# video and refuses its 1080x1920. yt-dlp's `res` is the short side: `res:1080` takes the largest up to 1080, or the
# smallest above it when the source has only larger ones. `lang` stays first, as in the default order of yt-dlp: a
# dubbed version never wins by its size. `hdr:SDR` comes last: with the same size in both, SDR wins (the previews and
# the cut do not convert HDR colors), and a source that exists only in HDR still comes.
FORMAT_SORT = "lang,res:1080,hdr:SDR"

LAYOUTS = ("Scripts/yt-dlp.exe", "Scripts/yt-dlp", "bin/yt-dlp")
# Pauses between yt-dlp requests: (--sleep-requests, --sleep-interval, --max-sleep-interval).
DEFAULT_SLEEP = (1, 3, 8)
# `ytdlp_sleep` is logged once per process, not once per invocation, to avoid drowning
# the log in an identical DEBUG line for every one of possibly hundreds of yt-dlp calls.
_sleep_logged = False


def sleep_settings():
    """GB_YTDLP_SLEEP as "requests,min,max" seconds; defaults keep the source unhurried."""
    raw = (os.environ.get("GB_YTDLP_SLEEP") or "").strip()
    if not raw:
        return DEFAULT_SLEEP
    parts = raw.split(",")
    try:
        values = tuple(int(part.strip()) for part in parts)
    except ValueError:
        values = ()
    bad_count = len(values) != 3  # noqa: PLR2004 - "requests,min,max": exactly 3 fields
    if bad_count or any(v < 0 for v in values) or values[1] > values[2]:
        raise ValueError('GB_YTDLP_SLEEP: use "requests,min,max" in whole seconds, with min <= max.')
    return values


class MissingToolError(ProviderError, PrerequisiteError):
    """External tool missing (yt-dlp): it is a provider failure and a missing prerequisite at the same time."""


def _from_checkout():
    return _paths.origin() == "checkout"


def _ytdlp_missing_text():
    if _from_checkout():
        return (
            "yt-dlp is missing: run bash scripts/install.sh (or install.ps1) in the root of the skill/plugin "
            f"({_paths.cli_hint('setup')} does the same); the runtime lives in $GB_HOME/runtime and survives "
            f"a /plugin update. Check with {_paths.cli_hint('doctor')}."
        )
    return f"yt-dlp is missing: {_paths.installer_hint()}. Check with {_paths.cli_hint('doctor')}."


def _tool_not_found_text(name):
    if _from_checkout():
        return f"{name} not found: run bash scripts/install.sh (or install.ps1) in the root of the skill/plugin."
    return f"{name} not found: {_paths.installer_hint()}."


def _instagram_pairs_command():
    """The pair collector: the script in the checkout; in the package, through the same Python that runs the CLI."""
    if _from_checkout():
        return "scripts/getbrolls/instagram_pairs.py"
    return (
        "Use the Python given in install.cli.argv[0], in quotes, followed by "
        "-P -m getbrolls.instagram_pairs (in PowerShell, start with &)."
    )


def local_ytdlp(root=None):
    pinned = executable_override("GB_YTDLP_PATH")
    if pinned:
        return Path(pinned)
    base = venv_override()
    explicit = base is not None
    if not explicit:
        base = Path(root) / ".venv" if root is not None else _paths.venv_dir().path
    for relative in LAYOUTS:
        candidate = base / relative
        # lenient: tool discovery: try the next yt-dlp layout
        if candidate.is_file():
            return candidate
    if explicit:
        # An explicit pin is a promise: without yt-dlp in it, there is no falling back to PATH.
        looked = ", ".join(LAYOUTS)
        reason = f"does not contain yt-dlp (looked in {looked}). Install yt-dlp in that venv or remove the variable."
        raise PinError("GB_VENV_PATH", base, reason)
    return None


def _log_tool_path(source):
    logs.event(_log, logging.DEBUG, "tool_path", tool="yt-dlp", source=source)


def _log_sleep_settings_once(requests, low, high):
    """`ytdlp_sleep` once per process: every `command()` call would repeat the same line."""
    global _sleep_logged  # noqa: PLW0603 - module-level once-per-process cache, intentional
    if _sleep_logged:
        return
    _sleep_logged = True
    logs.event(_log, logging.DEBUG, "ytdlp_sleep", requests=requests, min=low, max=high)


def ytdlp_in_use():
    """The yt-dlp that `command()` uses and where it came from: `(Path, "env" | "venv" | "path")`.

    A single order: the pin `GB_YTDLP_PATH` (`env`), the venv of the runtime or of `GB_VENV_PATH`
    (`venv`), the `PATH` (`path`); `(None, None)` without any. A broken pin raises
    `ValueError`. `doctor` and `setup --check` judge this same executable.
    """
    pinned = executable_override("GB_YTDLP_PATH")
    if pinned:
        return Path(pinned), "env"
    local = local_ytdlp()
    if local:
        return Path(local), "venv"
    found = _paths.which("yt-dlp")
    return (Path(found), "path") if found else (None, None)


def command():
    exe, source = ytdlp_in_use()
    if exe is None:
        raise MissingToolError(_ytdlp_missing_text())
    exe = str(exe)
    _log_tool_path(source)
    requests, low, high = sleep_settings()
    _log_sleep_settings_once(requests, low, high)
    # --no-warnings would hide exactly the rate-limit/PO-token/fallback warnings we want to surface.
    args = [
        exe,
        "--ignore-config",
        "--no-playlist",
        "--no-progress",
        "--socket-timeout",
        "20",
        "--retries",
        "1",
        "--fragment-retries",
        "1",
        "--sleep-requests",
        str(requests),
        "--sleep-interval",
        str(low),
        "--max-sleep-interval",
        str(high),
    ]
    # yt-dlp enables Deno by default and prefers it when it supports that version; Node has to be enabled.
    if _paths.which("node"):
        args += ["--js-runtimes", "node"]
    return args


# yt-dlp paints part of its text even when nobody reads it in a terminal (the stack of its JavaScript runtime).
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# YouTube hands every player a JavaScript puzzle (yt-dlp says "n challenge"), and only a current yt-dlp solves it.
_PUZZLE_RE = re.compile(r"\b(?:n|sig) challenge\b", re.IGNORECASE)
# What yt-dlp advises to whoever runs it by hand, never passed on: this skill does not hand the person's session or
# password to a program, does not go around a region block, and updates yt-dlp by its own command (`_update_advice`).
_ADVICE_RE = re.compile(
    r"cookie|--(?:username|password|netrc|twofactor|video-password|proxy)\b|\bvpn\b|report this issue|yt-dlp -U\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+")


def _without_advice(line):
    """`line` without the sentences of `_ADVICE_RE`; empty when nothing else is left in it."""
    if not _ADVICE_RE.search(line):
        return line
    kept = " ".join(part for part in _SENTENCE_END.split(line) if not _ADVICE_RE.search(part)).rstrip(" ;")
    return "" if kept.upper() in ("ERROR:", "WARNING:") else kept


def _own_words(stderr):
    """What yt-dlp says about the failure: no color code, no secret, no stack of the puzzle and no advice of its own.

    Redacted whole before any cut: a sentence that goes away must not leave half a secret behind."""
    lines, stack = [], False
    for line in redact(_ANSI_RE.sub("", stderr or ""), limit=None).splitlines():
        if stack and line[:1].isspace():
            continue
        stack = line.startswith("WARNING") and _PUZZLE_RE.search(line) is not None
        if not stack:
            lines.append(_without_advice(line))
    return "\n".join(lines)


def _with_tail(message, stderr):
    tail = stderr_tail(_own_words(stderr))
    return f"{message}; stderr: {tail}" if tail else message


def _update_advice():
    """How to update the yt-dlp in use, as an instruction. `setup --upgrade` only reaches the one that `setup` made."""
    pinned = False
    try:
        _exe, source = ytdlp_in_use()
        pinned = venv_override() is not None
    except ValueError:
        source = None  # a pin that points nowhere: whoever runs yt-dlp already says so
    if source == "env":
        return "update the yt-dlp that GB_YTDLP_PATH points to"
    if source == "path":
        return (
            "update the yt-dlp of your PATH the way you installed it, "
            f"or run `{_paths.cli_hint('setup')}` to install the one of getbrolls"
        )
    if pinned:
        return "update the yt-dlp of the venv in GB_VENV_PATH"
    return f"run `{_paths.cli_hint('setup', '--upgrade', 'ytdlp')}`"


def _puzzle_text():
    """yt-dlp did not solve YouTube's puzzle: why that matters, and what makes it solve the next one."""
    if not (_paths.which("deno") or _paths.which("node")):
        fix = "it needs a JavaScript runtime: install Node.js 22 or newer"
    else:
        fix = f"it is probably out of date: {_update_advice()}"
    return f"yt-dlp could not run YouTube's player code, so formats may be missing or refused; {fix}."


# The page of the login itself, before the rate limit: "redirected to the login page. You have exceeded the
# rate-limit for accessing posts anonymously" is a wall, and waiting does not open it.
_LOGIN_PAGE_RE = re.compile(r"redirected to the login page", re.IGNORECASE)
# "login"/"sign in" alone is too broad (matches unrelated text); only these phrases mean auth is required.
_LOGIN_RE = re.compile(
    r"sign in to confirm|please sign in|login required|requir(?:es|ing) login|\blog in (?:to|for)\b|"
    r"\blog into an account\b|without being logged.in|only available (?:for|to) registered users|"
    r"\brestricted video\b|join this channel to get access",
    re.IGNORECASE,
)
# yt-dlp closes the error of any other login wall with this advice (a warning may have it too, and is no wall).
_LOGIN_ADVICE_RE = re.compile(r"^ERROR.*--cookies", re.IGNORECASE | re.MULTILINE)
# Anchored to real HTTP 429 context, not any standalone "429" (e.g. an ffmpeg "fps= 429" counter).
_RATE_RE = re.compile(r"http error 429|429[:\s]+too many requests|rate.?limit", re.IGNORECASE)
_GEO_RE = re.compile(r"available (?:in|from) your (?:country|location)|geo.?restrict", re.IGNORECASE)
_FORBIDDEN_RE = re.compile(r"http error 403|\b403[:\s]+forbidden", re.IGNORECASE)
# Sentences about the post itself: the bare words are also in a path (macOS has a `/private` folder), in "Service
# Unavailable" and in yt-dlp's own "removed temporary file".
_UNAVAILABLE_RE = re.compile(
    r"\bprivate video\b|\b(?:video|post|account|content) (?:(?:is|was|has been|currently) )*"
    r"(?:private|unavailable|not available|no longer available|removed|deleted)\b",
    re.IGNORECASE,
)
LOGIN_REQUIRED = (
    "The source requires a signed-in session, and getbrolls stops there. What you can do by hand: open the post in "
    "your own browser to see if it still exists; bring your own copy of it with `resolve --file FILE --source-url URL "
    "--creator NAME`; or choose another post or another source."
)


def _classify_ytdlp_error(exc):  # noqa: C901, PLR0912 - one branch per kind of failure, in order of precedence
    # pylint: disable=too-many-branches
    stderr = _ANSI_RE.sub("", exc.stderr or "")
    detail = stderr.lower()
    if _LOGIN_PAGE_RE.search(detail):
        category, message = "login_required", LOGIN_REQUIRED
    elif _RATE_RE.search(detail):
        category = "rate_limit"
        message = "the source's request limit (429); wait and try again"
    elif "ip address is blocked" in detail:
        category = "ip_blocked"
        message = "The source blocked the IP of this network for this post; the download did not finish."
    elif _GEO_RE.search(detail):
        category = "geo_block"
        message = "The video is blocked in this region (geo-block)."
    elif "unsupported url" in detail:
        category = "unsupported_url"
        message = "yt-dlp does not support this URL."
    elif _LOGIN_RE.search(detail):
        category, message = "login_required", LOGIN_REQUIRED
    elif _UNAVAILABLE_RE.search(detail):
        category = "unavailable"
        message = "The video is not available, is private or was removed."
    elif _LOGIN_ADVICE_RE.search(stderr):
        category, message = "login_required", LOGIN_REQUIRED
    elif _PUZZLE_RE.search(detail):
        category = "outdated"
        message = f"The download did not finish: {_puzzle_text()} Then try again."
    elif _FORBIDDEN_RE.search(detail):
        category = "forbidden"
        message = (
            "The source refused the download (HTTP 403). With a public video, this usually means that yt-dlp is out "
            f"of date: {_update_advice()} and try once more. If it is refused again, choose another video."
        )
    elif "requested format is not available" in detail:
        category = "format_unavailable"
        message = "The requested format is not available for this source."
    else:
        category = "unknown"
        message = (
            "yt-dlp did not finish the extraction; check that the post is available "
            "and follow the guide for this platform."
        )
        if "yt-dlp -u" in detail:  # its closing line for a page that it no longer knows how to read
            message += f" If the post opens in your browser, yt-dlp may be out of date: {_update_advice()}."
    error = ProviderError(_with_tail(message, stderr))
    # Category returned alongside the error (not attached to it — ProviderError is owned
    # by http.py) so `run()` can log it as `class=` without re-parsing stderr or changing
    # the exception's message/type.
    return error, category


def _extract_warnings(stderr):
    """WARNING lines, with indented continuation lines folded into the warning they wrap.

    The ones about YouTube's puzzle (up to 2 KB of JavaScript stack each) become a single line with the way out."""
    warnings = []
    for raw_line in _ANSI_RE.sub("", stderr or "").splitlines():
        if raw_line.strip().upper().startswith("WARNING"):
            warnings.append(raw_line.strip())
        elif raw_line[:1].isspace() and raw_line.strip() and warnings:
            # An indented line with no "WARNING" prefix of its own is a continuation of
            # the previous warning (yt-dlp wraps long warnings this way), not a new one.
            warnings[-1] = f"{warnings[-1]} {raw_line.strip()}"
    kept = []
    for w in warnings:
        # Redact and label the whole text, then cut.
        text = _puzzle_text() if _PUZZLE_RE.search(w) else labels.for_log(_without_advice(redact(w, limit=None)))
        if text and text not in kept:
            kept.append(text)
    return [text[:REDACT_LIMIT] for text in kept]


def _log_subprocess(op, started, *, status, exit_code):
    logs.event(
        _log,
        logging.INFO if status == "ok" else logging.WARNING,
        "subprocess",
        tool="yt-dlp",
        op=op,
        ms=round((time.monotonic() - started) * 1000),
        status=status,
        exit=exit_code,
    )


def run(arguments, timeout=180, *, op=None):
    """Run one yt-dlp invocation. `op` is an optional short label (e.g. "search",
    "metadata") used only for the `event=subprocess` log line; omitting it changes
    nothing about how the command runs."""
    egress = _EGRESS.get()
    # Open link: every connection of yt-dlp goes through the proxy that checks the destination, and it finds no FFmpeg
    # (the empty folder), so no FFmpeg reads a remote playlist or segment (`HTTP_PROTOCOL_FILTER`).
    guarded = ["--proxy", egress[0], "--ffmpeg-location", egress[1]] if egress else []
    cmd = command() + guarded + arguments
    # Without a proxy, the usual call (the process environment); with it, the same environment pointing to the proxy.
    env: dict[str, Any] = {"env": egress_proxy.environment(os.environ, egress[0])} if egress else {}
    started = time.monotonic()
    try:
        proc = effects.run(cmd, check=True, timeout=timeout, **effects.TEXT_OUTPUT, **env)
    except subprocess.TimeoutExpired as exc:
        _log_subprocess(op, started, status="error", exit_code=None)
        raise ProviderError(f"yt-dlp took more than {timeout} s; the source may be slow or blocking.") from exc
    except subprocess.CalledProcessError as exc:
        classified, category = _classify_ytdlp_error(exc)
        logs.event(
            _log,
            logging.WARNING,
            "ytdlp_error",
            **{"class": category},
            provider="yt-dlp",
        )
        _log_subprocess(op, started, status="error", exit_code=exc.returncode)
        raise classified from exc
    except FileNotFoundError as exc:
        _log_subprocess(op, started, status="error", exit_code=None)
        name = exc.filename or (cmd[0] if cmd else "yt-dlp")
        raise MissingToolError(_tool_not_found_text(name)) from exc
    except PermissionError as exc:
        _log_subprocess(op, started, status="error", exit_code=None)
        name = exc.filename or (cmd[0] if cmd else "yt-dlp")
        raise ProviderError(f"Permission denied while running {name}.") from exc
    except (subprocess.SubprocessError, OSError) as exc:
        _log_subprocess(op, started, status="error", exit_code=None)
        raise ProviderError(
            "yt-dlp did not finish: check the dependencies, the availability of the video and the session that "
            "the source requires. For Instagram, use the browser → CDN pairs flow described in docs/GUIDE.md."
        ) from exc
    _log_subprocess(op, started, status="ok", exit_code=proc.returncode)
    return proc.stdout, _extract_warnings(proc.stderr)


def search(query, limit):
    raw, warnings = run(["--flat-playlist", "--dump-single-json", f"ytsearch{limit}:{query}"], timeout=60, op="search")
    for w in warnings:
        record_warning("YTDLP_WARNING", w)
    try:
        data = json.loads(raw)
        return [r for r in data.get("entries", []) if isinstance(r, dict)]
    except (ValueError, AttributeError):
        raise ProviderError("yt-dlp returned metadata that is not valid.") from None


SUBTITLE_LANGS = ("pt", "en")


def _language_from(name):
    """`probe.pt.vtt` → `pt`; `probe.pt-BR.vtt` → `pt-BR`."""
    parts = Path(name).name.split(".")
    # "name.language.vtt": at least 3 parts (see the example above)
    return parts[-2] if len(parts) >= 3 else "und"  # noqa: PLR2004


# Limit of the language list in the answer: YouTube announces hundreds of automatic
# translations, and dumping all of that drowns the information that matters.
MAX_SUBTITLE_LANGS = 10


def _write_private(path, text):
    """Create the VTT with 0600 from the start and without overwriting anything: `O_CREAT|O_EXCL`, as in the library.

    Writing first and calling `chmod` only later would leave a moment when anyone could read it, and
    would write through a file (or link) planted with that name.
    """
    path = Path(path)
    effects.mkdir(path.parent, parents=True, exist_ok=True)
    effects.unlink(path, missing_ok=True)
    with (
        effects.op("fs.write", path),
        open(  # noqa: PTH123 - wraps an os.open() fd (explicit O_CREAT|O_EXCL flags/mode), no Path equivalent
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8",
            newline="\n",
        ) as stream,
    ):
        effects.make_private(path)
        stream.write(text)


def _original_language(data):
    """The language really spoken: the one that yt-dlp marks as "(Original)" or `<code>-orig`."""
    automatic = data.get("automatic_captions") or {}
    for code in automatic:
        if str(code).endswith("-orig"):
            return code
    for code, tracks in automatic.items():
        for track in tracks or []:
            if "original" in str((track or {}).get("name") or "").lower():
                return code
    return None


def relevant_langs(data, langs):
    """Languages worth listing, and how many the source announces in total.

    The ones asked for in `langs` plus the original; never the hundreds of automatic translations
    that YouTube generates on demand. Without any of those, the first ones of the list serve
    as a sample, so that nobody thinks that the source has no captions.
    """
    manual = set(data.get("subtitles") or {})
    automatic = set(data.get("automatic_captions") or {})
    every = sorted(manual | automatic)
    listed = [code for code in langs if code in manual or code in automatic]
    original = _original_language(data)
    if original and original not in listed:
        listed.append(original)
    if not listed:
        listed = every[:MAX_SUBTITLE_LANGS]
    return listed[:MAX_SUBTITLE_LANGS], len(every)


def page_creator(data):
    """Who posted, `{name, handle, url}`, from the metadata of yt-dlp; what the page does not say is `None`.

    YouTube gives the `@handle` in `uploader_id`. There, TikTok and Instagram give the number of the account: the
    handle is the `uploader` of TikTok and the `channel` of Instagram, which comes without an address."""
    # A list or an object in one of these fields is not a name; a number may be the one of the account.
    data = {field: str(value) for field, value in data.items() if value and isinstance(value, (str, int))}
    source = (data.get("extractor_key") or data.get("extractor") or "").lower()
    url = data.get("uploader_url") or data.get("channel_url")
    handle = data.get("uploader_id") or data.get("channel_id") or ""
    if handle.isdigit():
        account = data.get("channel" if source.startswith("instagram") else "uploader") or ""
        handle = f"@{account}" if re.fullmatch(r"[.-]*\w[\w.-]*", account) else ""
        if handle and source.startswith("instagram"):
            url = url or f"https://www.instagram.com/{account}/"
    name = (data.get("uploader") or data.get("channel") or "").strip()
    return {"name": name or None, "handle": handle or None, "url": public_url(url)}


def _sound_only(data):
    """The page has media and none of it has a picture: a photo post of TikTok gives only its music."""
    formats = [v for v in data.get("formats") or [] if isinstance(v, dict)]
    return any(v.get("acodec") not in (None, "none") for v in formats) and all(
        v.get("vcodec") == "none" for v in formats
    )


# A post without a picture: `resolve` warns, `preview` refuses.
SOUND_ONLY = "This post has only sound, without a video track, so there is nothing to preview or cut."


def metadata(url):
    """Title, creator and duration of the page, in a single request and without downloading media.

    It is the minimum that C2 needs to list the channel and the duration, and `probe_remote` would be
    too expensive here: it also writes the captions to disk. A failure is not an error (the
    URL can still be recorded), so the caller gets `{}` and goes on.
    """
    # Only recognized pages, never just any URL that came from the chat; an open link is checked and behind the proxy.
    target, open_web = _ytdlp_target(url)
    try:
        with _egress(open_web):
            raw, warnings = run(["--dump-single-json", "--skip-download", "--", target], timeout=60, op="metadata")
    except (ProviderError, OSError) as exc:
        record_warning("YTDLP_WARNING", f"no metadata came from this page: {exc}")
        return {}
    for w in warnings:
        record_warning("YTDLP_WARNING", w)
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        record_warning("YTDLP_WARNING", "no metadata came from this page: yt-dlp returned metadata that is not valid.")
        return {}
    # Without the player code, yt-dlp may list only part of the formats: that says nothing about the post.
    if _sound_only(data) and _puzzle_text() not in warnings:
        record_warning("POST_WITHOUT_VIDEO", f"{SOUND_ONLY} Choose another post.")
    duration = data.get("duration")
    creator = page_creator(data)
    return {
        "title": data.get("title") or data.get("fulltitle") or None,
        "creator": creator["name"],
        "handle": creator["handle"],
        "creator_url": creator["url"],
        "duration_s": float(duration) if isinstance(duration, (int, float)) else None,
    }


def _referer_args(referer):
    """`--referer PAGE` for yt-dlp, only with a public HTTPS page; empty without a referer."""
    if referer is None:
        return []
    if not public_url(referer):
        raise ProviderError("The page the video comes from must be public HTTPS, without credentials.")
    return ["--referer", referer]


# Open sources (direct link and page with an embedded player): what yt-dlp fetches is checked first (`stream_check`).
OPEN_WEB_PROVIDERS = ("direct_stream", "embedded_player")


def _ytdlp_target(url):
    """`(url, open_link)`: the URL that yt-dlp receives, only from a recognized source, and whether it is an open link.

    YouTube, TikTok and Instagram go on as they came. A direct link (`.m3u8`/`.mp4`) goes through
    `stream_check.vet`, which reads the playlist and checks each address; yt-dlp receives the final URL and
    runs behind the checked egress proxy (`_egress`). A page is not opened here (`read_pages=False`).
    """
    from .providers import resolve

    if resolve(url, read_pages=False)["provider"] not in OPEN_WEB_PROVIDERS:
        return url, False
    from .stream_check import vet

    return vet(url), True


@contextlib.contextmanager
def _egress(open_web):
    """With `open_web`, the checked egress proxy up and an empty folder (without FFmpeg) for the calls of `run`."""
    if not open_web:
        yield
        return
    with egress_proxy.GuardedProxy() as proxy, effects.temp_dir() as no_ffmpeg:
        token = _EGRESS.set((proxy.url, str(no_ffmpeg)))
        try:
            yield
        finally:
            _EGRESS.reset(token)


def probe_remote(  # noqa: C901 - existing size; one branch per cache/retry/subtitle-language outcome
    url, langs=SUBTITLE_LANGS, cache=None, referer=None
):
    """What the source says about itself: duration, chapters, captions and description.

    A single request to yt-dlp, without downloading video, with the same `GB_YTDLP_SLEEP` pauses
    as the rest of the skill. The VTT of the captions stays in the private folder
    `.getbrolls-sources/` with 0600, never inside `brolls/`.
    """
    # Only recognized pages, never just any URL that came from the chat.
    via = _referer_args(referer)
    target, open_web = _ytdlp_target(url)
    cache = Path(cache) if cache is not None else None
    if cache is not None:
        effects.mkdir(cache, parents=True, exist_ok=True, mode=0o700)
        cache.chmod(0o700)
    subtitles = {}
    with effects.temp_dir(folder=str(cache) if cache else None) as work, _egress(open_web):
        info = Path(work) / "probe.info.json"
        # `--dump-single-json` would imply `--simulate`, and in simulated mode yt-dlp does not
        # write any file: the `.vtt` files never reached the disk and `inspect` came back
        # without a single line, no matter how many captions the source announced. With `--no-simulate`
        # the files show up and stdout no longer has JSON, so the metadata comes from the
        # `.info.json` written next to the captions.
        _, warnings = run(
            [
                # A track that fails (429 in one language only, a translation that disappeared) cannot
                # bring down the whole analysis: without this, the `pt` already downloaded was thrown away
                # together with the error of `en`. What is missing is handled right below.
                "--ignore-errors",
                "--no-simulate",
                "--skip-download",
                "--write-info-json",
                "--write-auto-subs",
                "--sub-langs",
                ",".join(langs),
                "--sub-format",
                "vtt",
                "-o",
                str(Path(work) / "probe.%(ext)s"),
                "--quiet",
                "--no-warnings",
                *via,
                "--",
                target,
            ],
            timeout=60,
            # No `op=` here: tests/test_inspect.py replaces `social.run` with a spy whose
            # signature is `(arguments, timeout=180)` — passing any extra keyword would
            # break that existing test. The `event=subprocess` line still fires for this
            # call, just with `op=-`.
        )
        for w in warnings:
            record_warning("YTDLP_WARNING", w)
        # lenient: post-condition of yt-dlp in our temp folder
        if info.is_file():
            raw = info.read_text(encoding="utf-8", errors="replace")
        else:
            # `--ignore-errors` swallows the reason together with the error. A second request, only
            # for metadata (simulated, without writing any file), returns the usual
            # classification (private video, 429, session required) instead of a generic
            # "metadata that is not valid", and still saves title, duration and chapters.
            raw, more = run(["--dump-single-json", "--skip-download", *via, "--", target], timeout=60, op="metadata")
            for w in more:
                record_warning("YTDLP_WARNING", w)
        try:
            data = json.loads(raw)
        except ValueError:
            raise ProviderError("yt-dlp returned metadata that is not valid.") from None
        if not isinstance(data, dict):
            raise ProviderError("yt-dlp returned metadata that is not valid.")
        found = {_language_from(v.name): v for v in sorted(Path(work).glob("*.vtt"))}
        # In the order asked for in `langs`: the first language is the preferred one when two
        # have the same times, and that is the order that `candidate_windows` respects.
        ordered = [found.pop(code) for code in langs if code in found]
        ordered += [found[code] for code in sorted(found)]
        for vtt in ordered:
            from .inspecting import parse_vtt, parse_vtt_language

            text = vtt.read_text(encoding="utf-8", errors="replace")
            # The `Language:` header of the file itself is worth more than the suffix of the
            # name when the suffix says nothing.
            language = _language_from(vtt.name)
            if language == "und":
                language = parse_vtt_language(text) or language
            destination = None
            if cache is not None:
                stem = hashlib.sha256(url.encode()).hexdigest()[:16]
                destination = cache / f"{stem}-{language}.vtt"
                logs.event(
                    _log,
                    logging.DEBUG,
                    "cache_reuse",
                    kind="subtitle",
                    # lenient: log field only: cache hit or miss
                    status="hit" if destination.exists() else "miss",
                )
                _write_private(destination, text)
            subtitles[language] = {
                "path": str(destination) if destination else None,
                "cues": parse_vtt(text),
            }
    duration = data.get("duration")
    chapters = []
    for chapter in data.get("chapters") or []:
        if not isinstance(chapter, dict) or chapter.get("start_time") is None:
            continue
        chapters.append(
            {
                "start_s": float(chapter["start_time"]),
                "end_s": float(chapter["end_time"]) if chapter.get("end_time") is not None else None,
                "title": chapter.get("title") or "",
            }
        )
    listed, total = relevant_langs(data, langs)
    # Which track is what is really spoken. The others are automatic translations by YouTube, and
    # comparing `--query` with one of them reversed the language warning: a source in
    # English with a translated `pt` track answered "captions in PT" to a query in EN.
    original = _original_language(data) or data.get("language")
    return {
        "url": url,
        "title": data.get("title"),
        "original_lang": str(original) if original else None,
        "duration_s": float(duration) if isinstance(duration, (int, float)) else None,
        "chapters": chapters,
        "subtitle_langs": listed,
        # How many tracks the source announces in total; `subtitle_langs` shows only the useful ones.
        "subtitle_langs_total": total,
        "description": data.get("description") or "",
        # Only what the source declares: it is used to warn about 360°/VR before the preview.
        "tags": [str(tag) for tag in (data.get("tags") or []) if tag],
        "subtitles": subtitles,
    }


def segment_arguments(start, end, output, open_web=False):
    """The yt-dlp arguments to download `[start, end]` to `output`.

    For an open link, the whole video, in a single-file HTTP/HLS format, by the native downloader and without
    an FFmpeg fixup: the cut of `[start, end]` is local, later (`cut_local`).
    """
    if open_web:
        picked = ["-f", OPEN_WEB_FORMAT, "-S", FORMAT_SORT]
        return [*picked, "--downloader", "native", "--fixup", "never", "-o", str(output)]
    return [
        "-f",
        SEGMENT_FORMAT,
        "-S",
        FORMAT_SORT,
        "--download-sections",
        f"*{start}-{end}",
        "--force-keyframes-at-cuts",
        "--merge-output-format",
        "mp4",
        "--remux-video",
        "mp4",
        "-o",
        str(output),
    ]


def _local_input(path):
    """`-i path` for FFmpeg only with a local file and a video format: no network and no playlist."""
    return ["-protocol_whitelist", LOCAL_PROTOCOLS, "-format_whitelist", LOCAL_FORMATS, "-i", str(path)]


def cut_local(source, output, start, end):
    """Cut `[start, end]` of the downloaded video `source` to `output` (MP4 H.264/AAC) offline, and check it decodes."""
    from .media import check_picture, checking, encode_range
    from .media import run as media_run

    # Every program that reads the file gets the same limits: a playlist in disguise opens nothing.
    limits = _local_input(source)[:-2]
    window = encode_range(source, output, start, end, limits=limits, whole=False, op="open_web_cut")
    with checking(source, start, end, window, limits):
        check_picture(output, window, limits)
    media_run(["ffmpeg", "-v", "error", *_local_input(output), "-f", "null", "-"], op="decode_check")


def _written_metadata(folder):
    """The metadata that yt-dlp wrote next to the video (`--write-info-json`); empty when it cannot be read."""
    for path in sorted(Path(folder).glob("*.info.json")):
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return data
    return {}


# YouTube puts each visit in experiments of its own, and in some of them a link of the video answers 403 at once, with a
# current yt-dlp. The next visit usually falls in others; a video that is refused in all of these is really refused.
YOUTUBE_VISITS = 3


def _refused(error):
    """Whether `run` failed because the source refused the download (HTTP 403), and for no other reason."""
    cause = error.__cause__
    return isinstance(cause, subprocess.CalledProcessError) and _classify_ytdlp_error(cause)[1] == "forbidden"


def _run_segment(arguments, source, **extra):
    """`run` for the download of `source`; what YouTube refuses is asked again, up to `YOUTUBE_VISITS` in all."""
    from .providers import YOUTUBE_HOSTS

    left = YOUTUBE_VISITS if urlsplit(source).hostname in YOUTUBE_HOSTS else 1
    while True:
        left -= 1
        try:
            return run([*arguments, "--", source], op="segment", **extra)
        except ProviderError as exc:
            if not left or not _refused(exc):
                raise


def download_segment(url, target, start, end, referer=None, *, creator=None):  # noqa: PLR0913  # pylint: disable=too-many-arguments
    """Download `[start, end]` of a social page to `target` (without overwriting).

    `creator`, an empty dictionary, receives what the page says about who posted (`page_creator`), read in the same
    visit as the video.

    The delivered duration is not checked here: the caller (`acquisition`) applies the same
    range rule as for the other sources, including the `tolerant` of the scan."""
    from .media import run as media_run

    # Only recognized social pages, never a user-provided command or arbitrary URL.
    via = _referer_args(referer)
    if creator is not None:
        via += ["--write-info-json", "--no-write-playlist-metafiles"]
    source, open_web = _ytdlp_target(url)
    if not all(math.isfinite(v) for v in (start, end)) or start < 0 or end <= start:
        raise ProviderError("The range is not valid for a social download.")
    target = Path(target)
    if _paths.strict_exists(target):
        raise ProviderError("The destination already exists; it was not overwritten.")
    effects.mkdir(target.parent, parents=True, exist_ok=True)
    with effects.temp_dir(folder=target.parent) as folder:
        output = Path(folder) / "source.mp4"
        # Open link: the whole video in `full.mp4`, and its local cut in `output`.
        fetched = Path(folder) / "full.mp4" if open_web else output
        extra = {"timeout": OPEN_WEB_TIMEOUT_S} if open_web else {}
        with _egress(open_web):
            _, warnings = _run_segment([*segment_arguments(start, end, fetched, open_web), *via], source, **extra)
        for w in warnings:
            record_warning("YTDLP_WARNING", w)
        if creator is not None:
            creator.update(page_creator(_written_metadata(folder)))
        if open_web:
            cut_local(fetched, output, start, end)
        else:
            media_run(["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"])
        # Exclusive publication also protects a target created while downloading.
        with (
            effects.op("fs.copy", target, fallback=(FileExistsError,)),
            output.open("rb") as source,
            target.open("xb") as dest,
        ):
            try:
                shutil.copyfileobj(source, dest)
            except BaseException:
                effects.unlink(target, missing_ok=True)
                raise
    return target


def doctor():
    exe, source = ytdlp_in_use()
    return {
        "engine": "yt-dlp",
        "installed": exe is not None,
        "executable": str(exe) if exe is not None else None,
        "source": source,
        "javascript_runtime": "deno" if _paths.which("deno") else "node" if _paths.which("node") else None,
        "youtube_api_key_required": False,
        "instagram": "Browser/Playwright → video+audio configs → " + _instagram_pairs_command(),
        "scope": "Availability of the executables; it does not prove a live extraction or the EJS version/runtime.",
    }
