"""Local HTTP server that opens the Storyboard (brolls/review.html) in the browser.

Serves `<project>/brolls/` read-only, bound to 127.0.0.1 (never 0.0.0.0), and accepts a single
write over HTTP, `POST /__save`, restricted to the session token, which writes the decisions of the
review inside the project. The page also receives the decisions of the last save, so that two browsers, or two
addresses, never drop what the other one saved. No cache: the Storyboard and its previews can change on any local
review. It does not create the project tree or take the exclusive lock; if `brolls/review.html` does
not exist, it fails early with a clear message instead of serving an empty directory.
"""

# pylint: disable=missing-function-docstring,invalid-name,too-many-return-statements
# pylint: disable=redefined-builtin,too-many-locals,consider-using-with
# Legacy: occurrences that already existed (body identical to the code before 2.6.0); `invalid-name`
# and `redefined-builtin` come from the API of `http.server` (`do_POST`, `log_message(...,
# format, ...)`), which does not change.

from __future__ import annotations

import atexit
import contextlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

from . import _paths, effects, json_read, labels, logs, runtime
from .config import SECRET_ENV_SUFFIXES as _SECRET_ENV_SUFFIXES
from .config import SERVE_CHILD_ENV, SERVE_CHILD_TOKEN
from .file_locks import exclusive_lock
from .saved_decisions import MAX_SAVE_BYTES, check_save, last_save, save_review, unseen_save
from .sdk.files import refuse_link
from .serve_port import MAX_PORT, answers, last_port, remember_port
from .serve_port import payload_in as _payload_in

DEFAULT_PORT = 8767

# Header of the session token: without it (or with the wrong token) the POST is refused.
TOKEN_HEADER = "X-GetBrolls-Token"  # noqa: S105 - header name, not a secret value
SAVE_PATH = "/__save"
# Identity of the server: whoever asks finds out whether the PID in the file is still ours.
PING_PATH = "/__ping"
DRAIN_DEADLINE_S = 5.0  # time limit to discard the body of a refused request
# What the page shows when the body of a save is JSON that `import-review` would not read, by the reason of the reader.
_UNREADABLE_BODY = {
    "encoding": "A text has a broken character, such as half of an emoji, and does not fit in JSON. "
    "Delete that character and save again.",
}
PID_FILE = ".serve.pid"
# Held while `serve --background` starts: of two starts at the same time, the second waits and finds the first server.
START_LOCK = ".serve.lock"
LOG_FILE = ".serve.log"
# The log of the previous run is kept in `.serve.log.1`, cut to its last 1 MB:
# losing the reason for the previous crash is worse than one more file, and letting the
# log grow without a limit fills the user's project folder.
LOG_ROTATE_FILE = ".serve.log.1"
LOG_KEEP_BYTES = 1024 * 1024
# Time limit of the identity ping in `status`, which is a cheap read: when the PID is
# dead the ping is not even sent, and when it is alive the local server answers in
# milliseconds; one retry covers a process that has just started and is still slow. At
# worst `status` answers "not running", and nobody loses anything by that.
PING_TIMEOUT_S = 0.25
PING_RETRIES = 1
# Whoever is going to *act* on the process (stop it, or decide that another one has to
# start) pays more to be sure: a live but busy server (a cold machine, a large GIF
# being served) takes longer than 0.25 s to answer, and classifying it as dead
# would delete the PID file without ever sending the SIGTERM, leaving the process orphaned.
PING_TIMEOUT_ACT_S = 1.0
# Wait for the background server: generous on purpose, because a cold CI machine
# takes seconds to start the interpreter and a dead child fails right away.
BACKGROUND_TIMEOUT = 60.0
# What `review.html` actually references (see `rendering.safe_preview_url` and
# `storyboard.render_page`): posters, contact sheets, GIFs and the final clip. Everything
# else in `brolls/` (manifest.json, .serve.pid, .serve.log, diagnostics.jsonl,
# reviews/*.json, a directory listing, hidden files) answers 404.
ALLOWED_GET_FOLDERS = ("previews", "clips")
# NUL and the other control characters never belong in a served file name. They are
# refused by name, not by waiting for `Path.resolve()` or `open()` to raise: whether
# those raise for an embedded NUL depends on the platform and the Python version.
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


_logger = logs.get("serve")


class _ExclusiveServer(ThreadingHTTPServer):
    """One server per port.

    No SO_REUSEADDR on Windows: there it would allow two servers on the same port, and the fallback to a free port would
    never happen. Elsewhere it only lets a restart take back the port that the last server has just left, which the
    system holds for up to a minute; `_listen` checks first that nobody else answers on it."""

    allow_reuse_address = os.name != "nt"
    request_queue_size = 128  # the Storyboard asks for dozens of images at once; the default queue (5) drops the rest
    # Drawn at random in `start()`; declared here because the handler reads them too.
    # `None` on purpose: a `""` would make `compare_digest("", "")` count as the right
    # token, and a server not yet initialized would accept a write without a secret.
    save_token: str | None = None
    session_id: str = ""
    # One save at a time: between the look at the last save and the write, no other one goes in.
    save_lock = threading.Lock()

    def handle_error(self, request, client_address):
        """A client gone in the middle of the response is not a server failure: just one DEBUG line, no traceback."""
        # A closed tab, a `urlopen` that did not read the body. Only the class of the error goes to the log; any other
        # error follows the default report.
        error = sys.exception()
        if isinstance(error, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            logs.event(_logger, logging.DEBUG, "client_gone", error=type(error).__name__)
            return
        super().handle_error(request, client_address)


def _resolve_allowed_target(folder, served_parent, candidate):
    """Resolve an allowed folder and the request's target file inside it for
    `_served_file_allowed`. Returns `(folder, resolved)`, or `None` when the folder
    is a symlink, resolution fails, or the resolved folder is not a direct child of
    the directory it is trusted under (`brolls/` for `previews`/`clips`, the project
    for `broll/` in layout 1; see `_served_file_allowed` for why each check exists).
    """
    # `previews`/`clips`/`broll` resolved THROUGH its own symlink would serve the whole
    # link target tree; only a real folder directly under its trusted directory is
    # trusted as an allowlisted folder.
    # lenient: an allowlisted folder that is a link is not trusted
    if folder.is_symlink():
        return None
    try:
        served_root = served_parent.resolve(strict=False)
        real_folder = folder.resolve(strict=False)
        resolved = candidate.resolve(strict=False)
    except (OSError, ValueError):
        # `ValueError` covers an embedded NUL byte (e.g. a percent-encoded `%00` in
        # the request path), which `Path.resolve()` raises instead of `OSError`.
        return None
    if real_folder.parent != served_root:
        return None
    return real_folder, resolved


def _clip_roots(project, directory):
    """Folders served under `/clips/` and the directory in which each one is trusted.

    `None` in layout 0 (only `brolls/clips/`, as always). In layout 1, `broll/` (a sibling
    of `brolls/`, trusted under the project) and the old `brolls/clips/` when it exists;
    `broll/` as a link serves no clip at all, but the page opens.
    """
    from . import layout

    try:
        with logs.handled():  # `broll/` as a link: the page opens without any clip
            roots = layout.clip_roots(project)
    except ValueError:
        return ()
    if roots == (directory / "clips",):
        return None
    return tuple((root, directory if root.parent == directory else project) for root in roots)


class _NoCacheHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler serving a fixed directory, with no cache and no log in the console.

    It adds a single write endpoint, `POST /__save`, restricted to the session token
    injected into the served HTML: it is how the page writes the decisions inside the
    project instead of sending the person to hunt for the file in the Downloads folder.
    """

    def _send_headers(self, code, content_type, body):
        """Send the status, `Content-Type` and `Content-Length` of the response, without the body."""
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()

    def _head_file(self, code, content_type, body):
        """Headers already sent; the body goes back as a file to the caller of `send_head`:
        GET copies the bytes, HEAD only receives the headers."""
        self._send_headers(code, content_type, body)
        return io.BytesIO(body)

    def _answer(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_headers(code, "application/json; charset=utf-8", body)
        self.wfile.write(body)

    def _refuse(self, code, message):
        self._answer(code, {"error": message})

    def _head_error(self, code, message):
        """Same JSON body as `_refuse`, returned as a file."""
        body = json.dumps({"error": message}, ensure_ascii=False).encode("utf-8")
        return self._head_file(code, "application/json; charset=utf-8", body)

    def __init__(self, *args, clip_roots=None, **kwargs):
        # Before `super().__init__`: the stdlib answers the request inside the constructor.
        self.clip_roots = clip_roots
        super().__init__(*args, **kwargs)

    def _allowed_roots(self, name):
        """(folder, directory in which it is trusted) for the URL folder `name`."""
        base = Path(self.directory)
        if name == "clips" and self.clip_roots is not None:
            return self.clip_roots
        return ((base / name, base),)

    def _pick(self, name, tail):
        """(folder, trusted directory, file) of `/<name>/<tail>`, or `None`.

        With more than one folder (layout 1), the one that has the file is used; the same name in two
        folders is never picked silently: it answers 404, and `verify` says which is which.
        """
        roots = self._allowed_roots(name)
        # lenient: HTTP lookup; absent answers 404 to the browser
        found = [(folder, parent) for folder, parent in roots if os.path.lexists(folder.joinpath(*tail))]
        if len(found) > 1 or not roots:
            return None
        folder, parent = found[0] if found else roots[0]
        return folder, parent, folder.joinpath(*tail)

    def _logical_parts(self, path):
        """Parts of the requested path, relative to `brolls/` and already decoded by the stdlib, or `None`."""
        try:
            return Path(super().translate_path(path)).relative_to(Path(self.directory)).parts
        except ValueError:
            return None

    def translate_path(self, path):
        # Only `/clips/` of layout 1 changes place: the file comes from the clip folder that
        # has it. The rest (and all of layout 0) is the translation of the stdlib, unchanged.
        translated = super().translate_path(path)
        if self.clip_roots is None:
            return translated
        parts = self._logical_parts(path)
        if not parts or parts[0] != "clips" or not parts[1:]:
            return translated
        picked = self._pick("clips", parts[1:])
        return translated if picked is None else str(picked[2])

    def _served_file_allowed(self, path_only):
        """Only files under `previews/` or `clips/` (`/` and `/review.html` are handled apart).

        The decision is made on the path the stdlib will actually open, never on the
        raw URL: `translate_path` percent-decodes and normalizes AFTER any check on the
        request text, so `/previews/%2e%2e/manifest.json` would pass a prefix test on
        the URL and still land on `manifest.json`. The real target must also stay inside
        the allowed folder once symlinks are resolved. In layout 1, `/clips/` maps to
        `broll/` (a sibling of `brolls/`), so each allowed folder is checked against the
        directory it is trusted under, never against `brolls/` alone.
        """
        parts = self._logical_parts(path_only)
        # A folder name alone (`/previews`) is not a file: something must follow it.
        if not parts or not parts[1:] or parts[0] not in ALLOWED_GET_FOLDERS:
            return False
        if any(part.startswith(".") or _CONTROL_CHARACTERS.search(part) for part in parts):
            return False
        picked = self._pick(parts[0], parts[1:])
        if picked is None:
            return False
        target = _resolve_allowed_target(*picked)
        if target is None:
            return False
        folder, resolved = target
        return folder in resolved.parents

    def list_directory(self, path):
        # No served path is a listing: even inside previews/clips, only single files
        # can be reached. `path` comes from the signature of the stdlib.
        del path
        return self._head_error(404, "Not found.")

    def _local_request(self):
        """Accept only requests addressed to this machine, on this port.

        A domain name that resolves to 127.0.0.1 (DNS rebinding) arrives with
        another `Host`; and an `Origin` of another page does not match the local `Host`.
        """
        port = cast("_ExclusiveServer", self.server).server_address[1]
        host = (self.headers.get("Host") or "").strip()
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            return False
        origin = self.headers.get("Origin")
        return not (origin and origin != f"http://{host}")

    def _refuse_unread(self, code, message):
        """`_refuse` after reading and discarding the declared body (with a limit of bytes and of time).

        Closing with the body unread makes the system send RST (`ConnectionAbortedError` on Windows), with no status."""
        try:
            left = min(max(int(self.headers.get("Content-Length") or 0), 0), MAX_SAVE_BYTES * 4)
        except ValueError:  # without a readable size there is nothing to drain
            left = 0
        deadline = time.monotonic() + DRAIN_DEADLINE_S
        with contextlib.suppress(OSError):  # time is up (or the client is gone): stop draining
            while left > 0 and (remaining := deadline - time.monotonic()) > 0:
                self.connection.settimeout(remaining)
                left -= len(self.rfile.read(min(65536, left))) or left  # EOF: nothing more to drain
        if left > 0:  # slow client: close the connection instead of holding the thread
            self.close_connection = True  # pylint: disable=attribute-defined-outside-init
        with contextlib.suppress(OSError):
            self.connection.settimeout(None)  # the response does not inherit the short timeout
        self._refuse(code, message)

    def do_POST(self):  # noqa: PLR0911 - existing size; one early return per refusal/response
        if not self._local_request():
            self._refuse_unread(403, "Request from another origin; this server only answers this computer.")
            return
        if self.path.split("?")[0] != SAVE_PATH:
            self._refuse_unread(404, "Unknown address.")
            return
        token = self.headers.get(TOKEN_HEADER) or ""
        expected = cast("_ExclusiveServer", self.server).save_token
        # `compare_digest` of text blows up with characters outside ASCII: an arbitrary
        # header must not become a 500: it is just one more wrong token.
        if not expected or not token.isascii() or not hmac.compare_digest(token, expected):
            self._refuse_unread(403, "The session token is missing or not valid.")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._refuse(400, "The body size is not valid.")
            return
        if length <= 0 or length > MAX_SAVE_BYTES:
            self._refuse_unread(413, "The body is too large for a decisions file.")
            return
        raw = self.rfile.read(length)
        try:
            data = json_read.loads(raw, max_bytes=MAX_SAVE_BYTES)
        except json_read.JsonReadError as exc:
            self._refuse(400, _UNREADABLE_BODY.get(exc.reason, "The body must be JSON."))
            return
        if not isinstance(data, dict):
            self._refuse(400, "The body must be a JSON object.")
            return
        self._save_and_answer(data)

    def _save_and_answer(self, data):
        """Write the decisions and answer 200 with the path, or a JSON error. What gets a 200 can be imported.

        A write that was refused (a link in place of the folder) or that failed (a full disk) answers
        the page with the reason; without that the connection dropped and the page had nothing to show.
        `import-review` reads only the newest file, so a page that does not know the last save (`seen` in the address)
        and decides something else gets it back, in `newer`, instead of covering it."""
        try:
            with cast("_ExclusiveServer", self.server).save_lock:
                newer = unseen_save(self.directory, self._query("seen"), data)
                if not newer:
                    check_save(self.directory, data)
                path = None if newer else save_review(Path(self.directory), data)
        except ValueError as exc:
            self._refuse(409, str(exc))
        except OSError as exc:
            self._refuse(500, f"Could not write the decisions: {exc.strerror or type(exc).__name__}.")
        else:
            if path:
                self._answer(200, {"path": str(path), "name": path.name})
            else:
                self._answer(409, {"error": "Other decisions were saved after this page last looked.", "newer": newer})

    def _query(self, name):
        """The value of a field of the address, or `None` when the address does not have it."""
        from urllib.parse import parse_qs, urlsplit

        return parse_qs(urlsplit(self.path).query, keep_blank_values=True).get(name, [None])[0]

    def send_head(self):
        if not self._local_request():
            return self._head_error(403, "Request from another origin; this server only answers this computer.")
        if self.path.split("?")[0] == PING_PATH:
            # Identity of the server: this is how `status`/`stop` know that the recorded PID
            # still belongs to this server, and not to a process that reused the number.
            server = cast("_ExclusiveServer", self.server)
            body = json.dumps(
                {"session": server.session_id, "port": server.server_address[1]}, ensure_ascii=False
            ).encode("utf-8")
            return self._head_file(200, "application/json; charset=utf-8", body)
        # The token lives only in the memory of the server and in the page it serves: whoever
        # opens review.html straight from disk still has the download path.
        if self.path.split("?")[0] in ("/review.html", "/"):
            page = Path(self.directory) / "review.html"
            # lenient: HTTP: absent page falls back to the default handler
            if page.is_file():
                text = page.read_text(encoding="utf-8")
                token = cast("_ExclusiveServer", self.server).save_token or ""
                body = _inject_token(text, token, last_save(self.directory, text)).encode("utf-8")
                return self._head_file(200, "text/html; charset=utf-8", body)
        path_only = self.path.split("?")[0]
        if not self._served_file_allowed(path_only):
            return self._head_error(404, "Not found.")
        try:
            return super().send_head()
        except ValueError:
            # The stdlib opens the file before sending any header, so a name it cannot
            # open (embedded NUL on platforms where the check above did not see it)
            # still gets a clean 404 instead of a dropped connection.
            return self._head_error(404, "Not found.")

    def end_headers(self):
        # In every response (page, preview, JSON of an error or of __save): the Storyboard
        # can never be framed by another page, nor have its Content-Type
        # reinterpreted, nor leak where the click that brought someone here came from.
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def log_message(self, format, *args):  # noqa: A002 - signature required by the stdlib
        # Silent: the process reports its state only through the JSON line printed in run().
        pass


# Whoever starts the background server (`start_background`) puts this in the child's environment: what the child
# writes to `.serve.log` (Python's stdout and stderr: the traceback of a failure, a warning, the line with the URLs)
# goes through `filter_output`. The foreground process does not get this: its output goes to the person's terminal.
CHILD_ENV = SERVE_CHILD_ENV


def clean_line(line) -> str:
    """`line` of the server log like every log of getbrolls: secrets, then the folders by their label and what is left
    outside them by its hash (the same order as `logs.RedactingFilter`). It never raises."""
    try:
        return labels.outside(runtime.scrub_home(labels.text(runtime.redact(line, limit=None))))
    # logging must never break the server
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        return "<line omitted>"


class RedactedStream:
    """Text reaches `raw` only in whole lines, each one through `clean_line`: a secret split between two writes does
    not get through. The stream stays available as `raw` for the only line that the parent has to read as it is, the
    URLs. Text with no line break is written when the process ends; past the limit of `labels`, it is omitted."""

    def __init__(self, raw):
        self.raw = raw
        self._pending = ""
        self.encoding = getattr(raw, "encoding", "utf-8")
        self.errors = getattr(raw, "errors", "strict")

    def write(self, text):
        self._pending += str(text)
        *lines, self._pending = self._pending.split("\n")
        if lines:
            self.raw.write("".join(clean_line(line) + "\n" for line in lines))
            self.raw.flush()
        if len(self._pending) > labels.INPUT_MAX:
            self.raw.write(labels.bounded(self._pending) + "\n")
            self.raw.flush()
            self._pending = ""
        return len(text)

    def flush(self):
        self.raw.flush()

    def finish(self):
        """Write what was left without a line break (when the process exits)."""
        if self._pending:
            pending, self._pending = self._pending, ""
            with contextlib.suppress(ValueError, OSError):  # the stream may be closed by now
                self.raw.write(clean_line(pending) + "\n")
                self.raw.flush()

    def isatty(self):
        return False


def filter_output(environ=None):
    """In the background server (`CHILD_ENV`), replace `sys.stdout` and `sys.stderr` with `RedactedStream`. Returns
    `True` when it did. The foreground process is not touched."""
    if not (environ if environ is not None else os.environ).get(CHILD_ENV):
        return False
    if not isinstance(sys.stdout, RedactedStream):
        sys.stdout = RedactedStream(sys.stdout)
        atexit.register(sys.stdout.finish)
    if not isinstance(sys.stderr, RedactedStream):
        sys.stderr = RedactedStream(sys.stderr)
        atexit.register(sys.stderr.finish)
    return True


def _inject_token(page, token, last=None):
    """Hand the address, the token and the last save (`last_save`) to review.js, before it runs."""
    known = json.dumps(last or {"name": "", "items": {}})
    for sign in "<>&":  # a comment that has `</script>` in it stays text
        known = known.replace(sign, f"\\u{ord(sign):04x}")
    script = (
        '<script>window.GETBROLLS_SAVE={"url":'
        + json.dumps(SAVE_PATH)
        + ',"header":'
        + json.dumps(TOKEN_HEADER)
        + ',"token":'
        + json.dumps(token)
        + ',"last":'
        + known
        + "};</script>"
    )
    if "</head>" in page:
        return page.replace("</head>", script + "</head>", 1)
    if "<body" in page:
        return page.replace("<body", script + "<body", 1)
    return script + page


def _write_private_text(path, text):
    """Create or replace `path` with `text`, always 0600 (the owner reads/writes, nobody else).

    It covers both cases: a new file is born with the mode already restricted (the `mode`
    of `os.open` only counts at creation), and one left over from an earlier run,
    perhaps with a looser umask, is tightened again by the explicit `chmod`.
    `.serve.pid`/`.serve.log` hold the session id of the server; neither of them
    needs to be readable by another account on the machine.

    A link in the name is refused before the open (`refuse_link`); where there is no `O_NOFOLLOW` (Windows) there
    remains the window between that check and the open, the same one that `save_review` accepts.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    with effects.op("fs.write", path):
        refuse_link(path)
        handle = os.open(path, flags, 0o600)
        try:
            effects.make_private(path)  # inside: Ctrl-C during the wait still closes the handle
            Path(path).chmod(0o600)
        except BaseException:
            os.close(handle)
            raise
        with effects.owned_stream(handle) as stream:
            stream.write(text.encode("utf-8"))


def _listen(project, port, handler):
    """The server on `port`, or on another one when it is taken. `None`: the last port of this project, then 8767.

    The browser keeps the choices that were not saved by address: on another port the page opens without them. So the
    last port of the project comes before any free one."""
    last = None if port == 0 else last_port(project)
    ports = (last, DEFAULT_PORT) if port is None else (port, last)
    for wanted in dict.fromkeys(ports):
        if wanted and not answers(wanted):
            with contextlib.suppress(OSError):  # taken: try the next one
                return _ExclusiveServer(("127.0.0.1", wanted), handler)
    return _ExclusiveServer(("127.0.0.1", 0), handler)


def start(project, port: int | None = None):
    """Start the server on 127.0.0.1, trying `port` and falling back to another port if it is taken (`_listen`).

    Returns (server, port). The caller decides when to call `serve_forever()`/close.
    """
    directory = _brolls(project)
    review = directory / "review.html"
    if not _paths.strict_is_file(review):
        where = labels.shown(review, project=project)
        raise ValueError(f"Storyboard not found at {where}. Generate it first with the `review` command.")
    handler = partial(
        _NoCacheHandler,
        directory=str(directory),
        clip_roots=_clip_roots(Path(project).expanduser().resolve(), directory),
    )
    server = _listen(project, port, handler)
    remember_port(project, server.server_address[1])
    # One token per session: it is gone when the server goes down, and only the served page knows it.
    server.save_token = secrets.token_urlsafe(32)
    # Random identity: it is what tells "our server" from a reused PID.
    server.session_id = secrets.token_urlsafe(16)
    return server, server.server_address[1]


def run(project, port: int | None = None) -> int:
    """Start the server, print the URL as JSON and serve until Ctrl+C (clean exit, exit 0).

    In getbrolls.log: `server.start` when the port is bound (before the line with the URL) and
    `server.stop` when it stops (`effects.serve`)."""
    with effects.op("server.start", "127.0.0.1") as starting:
        server, bound_port = start(project, port)
        starting.target = f"127.0.0.1:{bound_port}"
        starting.set(port=bound_port)
    directory = _brolls(project)
    payload = {
        "urls": _urls(bound_port),
        "port": bound_port,
        "session": server.session_id,
        "directory": str(directory),
    }
    stream = sys.stdout
    if isinstance(stream, RedactedStream):
        # The one line the parent reads as it is (the URLs); the folder goes by its label.
        payload["directory"] = labels.shown(directory, project=project)
        stream = stream.raw
    print(json.dumps(payload, ensure_ascii=False), file=stream)
    stream.flush()
    try:
        effects.serve(server, address=f"127.0.0.1:{bound_port}")
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _brolls(project):
    """`brolls/` folder of the project, already resolved."""
    return Path(project).expanduser().resolve() / "brolls"


def _urls(port):
    """Local addresses where `review.html` is available on this port."""
    return [
        f"http://localhost:{port}/review.html",
        f"http://127.0.0.1:{port}/review.html",
    ]


def _windows():
    """Is this Windows? It goes through `_paths._os_name()`, the point where the tests simulate the OS."""
    return _paths._os_name() == "nt"  # pylint: disable=protected-access


def _alive(pid):
    """Does the process of the PID file still exist? Read-only, and the same on Windows.

    `os.kill(pid, 0)` on Windows would kill the process (the stdlib maps any signal
    to TerminateProcess), so there the question goes through the system API.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    if _windows():
        import ctypes

        kernel32 = ctypes.windll.kernel32  # pyright: ignore[reportAttributeAccessIssue] - Windows-only attribute
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        # False positive of pylint on 3.11: c_ulong() without args is valid (value=0 by default).
        # pylint: disable-next=no-value-for-parameter
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # noqa: PLR2004 - STILL_ACTIVE, a Windows API constant
    try:
        os.kill(pid, 0)
    except OSError:
        # No process, or a PID of another owner (never our server; the ping is what confirms).
        return False
    return True


def _reap(pid):
    """Reap the child that already ended: a zombie still answers `kill(pid, 0)`."""
    if _windows():
        return
    with contextlib.suppress(ChildProcessError, OSError):
        os.waitpid(pid, getattr(os, "WNOHANG", 0))


def read_pid(project):
    """Content of the PID file, or None when there is none (or it is unreadable)."""
    path = _brolls(project) / PID_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _valid_ping_target(url):
    """Is the target of the ping really `http://` to 127.0.0.1/localhost?

    `_ping` builds the URL from a fixed template with a local integer port, never from
    external input, but the check of scheme/host stays explicit all the same, so as
    not to depend on the caller having built the URL with care.
    """
    import urllib.parse

    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")


def _open_ping(url, *, timeout):
    """Open the ping without following a redirect or a proxy: a 3xx becomes `HTTPError` and the ping says "not ours".

    `ProxyHandler({})` ignores `HTTP_PROXY`/`http_proxy` of the environment: the ping is loopback, and a proxy that
    answered in place of the server would make `status` and `--stop` misjudge who is on the port."""
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        # pylint: disable-next=too-many-arguments,too-many-positional-arguments
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002, PLR0913, PLR0917
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with effects.op("net.get", url):  # `_ping` already pinned scheme+host via `_valid_ping_target`
        return opener.open(url, timeout=timeout)


def _ping(port, session, timeout=1.0):
    """Is the server on this port the one of our session? Only a read, nothing is written.

    Without this, a PID reused by the system would show up as "running", and a
    `--stop` would kill an innocent process.
    """
    # The port is a real `int` (never `bool`, text or float) inside the TCP range: the PID file is read from disk.
    port_ok = not isinstance(port, bool) and isinstance(port, int) and 0 < port <= MAX_PORT
    if not port_ok or not session or not isinstance(session, str):
        return False
    import urllib.error

    url = f"http://127.0.0.1:{port}{PING_PATH}"
    if not _valid_ping_target(url):
        return False
    try:
        with _open_ping(url, timeout=timeout) as response:
            answer = json.loads(response.read(4096).decode("utf-8"))  # the body of the ping is tiny
    except urllib.error.HTTPError as err:
        # 3xx (not followed) and 4xx hold the socket: if it is not closed, 3.14 warns `ResourceWarning`.
        # It comes before `URLError` because `HTTPError` is a subclass of it.
        err.close()
        return False
    except (OSError, ValueError, urllib.error.URLError):
        return False
    if not isinstance(answer, dict):
        return False
    candidate = answer.get("session")
    # Constant-time `compare_digest`, the same as for the token: the session id is not a
    # secret (the answer of the ping is public), but the check follows the same comparison
    # pattern as the rest of the file instead of a stray `==`.
    return isinstance(candidate, str) and hmac.compare_digest(candidate, session)


def _rotate_log(log):
    """Keep the log of the previous run in `.serve.log.1`, with `LOG_KEEP_BYTES` at most.

    It runs in `start_background`, before the new log is emptied. Only the last 1 MB is
    kept: the end of the file is where the error is, and the start of a log that covers
    hours of serving helps nobody. A disk failure here never stops the server from starting.
    """
    try:
        # lenient: log rotation inside try is optional: a log it cannot read is not rotated
        if not log.is_file() or log.stat().st_size == 0:
            return
        with log.open("rb") as stream:
            if log.stat().st_size > LOG_KEEP_BYTES:
                stream.seek(-LOG_KEEP_BYTES, os.SEEK_END)
            kept = stream.read()
        rotated = log.with_name(LOG_ROTATE_FILE)
        # Same discipline as `_write_private_text`: private from the first byte, and
        # `O_NOFOLLOW` refuses a symlink planted at the rotated name instead of
        # writing through it.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        with effects.op("fs.write", rotated):
            refuse_link(rotated)
            handle = os.open(rotated, flags, 0o600)
            with effects.owned_stream(handle) as stream:
                effects.make_private(rotated)
                stream.write(kept)
    # lenient: log rotation is optional: a failure keeps the current log as it is
    except OSError:
        return


def _child_environment(source_env, scripts):
    """Environment of the background server: a copy of `source_env` without any variable
    that looks like a secret (`*_API_KEY`, `*_TOKEN`, `*_SECRET`: it covers PEXELS_API_KEY,
    PIXABAY_API_KEY, YOUTUBE_API_KEY and any other of the same shape).

    `serve` never calls a source; there is no reason for these keys to reach a
    detached process whose stdout/stderr end up in a log inside the project.
    """
    environment = {key: value for key, value in source_env.items() if not key.endswith(_SECRET_ENV_SUFFIXES)}
    if scripts is not None:
        existing = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = str(scripts) + (os.pathsep + existing if existing else "")
    else:
        # An installed package is already in the `sys.path` of the interpreter; an inherited `PYTHONPATH`
        # could only put another `getbrolls` (or a module with the same name) ahead of it.
        environment.pop("PYTHONPATH", None)
    environment["PYTHONIOENCODING"] = "utf-8"
    environment[CHILD_ENV] = SERVE_CHILD_TOKEN
    return environment


def _ours(data, timeout=PING_TIMEOUT_S):
    """Is the recorded PID still our server? Existing is not enough: it has to answer.

    The order matters for the cost: `_reap` clears the zombie of our own child that already
    ended (which would still pass `kill(pid, 0)`), `_alive` answers right away, and only
    a live PID pays for the ping. With the PID dead, `state()` opens no socket at all.

    `timeout` is per attempt. Whoever only reads uses the short limit; whoever is going to act on
    the process passes `PING_TIMEOUT_ACT_S`, because here a false "not ours" costs an
    orphan process, not an outdated status line.
    """
    if not data:
        return False
    pid = data.get("pid")
    if isinstance(pid, int) and pid > 0:
        _reap(pid)
    if not _alive(pid):
        return False
    for attempt in range(PING_RETRIES + 1):
        if _ping(data.get("port"), data.get("session"), timeout=timeout):
            return True
        if attempt < PING_RETRIES and not _alive(pid):
            return False
    return False


def state(project, timeout=PING_TIMEOUT_S):
    """`serve.running` for `status`: reads the PID file and confirms the identity with the ping."""
    data = read_pid(project) or {}
    pid = data.get("pid")
    running = _ours(data, timeout=timeout)
    return {
        "running": running,
        "pid": pid if running else None,
        "port": data.get("port") if running else None,
        "urls": data.get("urls") or [] if running else [],
        "pid_file": str(_brolls(project) / PID_FILE) if data else None,
    }


def _tail(output: str, lines: int = 20) -> str:
    """The end of the log next to the error: without it, the failure of the child is invisible."""
    text = "\n".join(output.splitlines()[-lines:]).strip()
    return f"\n\nLast lines of the log:\n{text}" if text else ""


def start_background(project, port: int | None = None):
    """Start the server in a detached process and return the URLs once it already answers.

    A subprocess (never `fork`) keeps the same behavior on Windows: the child
    writes the JSON line of `run()` to the log and the parent reads from there the port actually used.
    """
    directory = _brolls(project)
    review = directory / "review.html"
    if not _paths.strict_is_file(review):
        where = labels.shown(review, project=project)
        raise ValueError(f"Storyboard not found at {where}. Generate it first with the `review` command.")
    busy = "Another `serve --background` is starting for this project. Wait a moment and run the command again."
    with exclusive_lock(directory / START_LOCK, busy, wait_s=BACKGROUND_TIMEOUT):
        # Before another server is started, the question has to be answered with time to spare: a
        # live and busy server classified as dead would become a second instance.
        current = state(project, timeout=PING_TIMEOUT_ACT_S)
        if current["running"]:
            return {"background": True, "already_running": True, **current}
        return _spawn(project, directory, port)


def _spawn(project, directory, port):
    """The body of `start_background`, with the lock held and no server running."""
    log = directory / LOG_FILE
    _rotate_log(log)
    _write_private_text(log, "")
    command = [*_paths.cli_argv(), "serve", "--project", str(Path(project).expanduser().resolve())]
    if port:
        # Only a real port goes to the child: `--port` accepts 1 to 65535, and without it the child
        # uses the default one (or another, if that is taken).
        command += ["--port", str(port)]
    # The child has to find `getbrolls` and speak UTF-8 even on a legacy console:
    # none of that can depend on the working directory or on the locale of the machine.
    scripts = _paths.install().package_dir.parent if _paths.origin() == "checkout" else None
    environment = _child_environment(os.environ, scripts)
    extra = {}
    if _windows():
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: the server outlives the console.
        extra["creationflags"] = 0x00000008 | 0x00000200
    else:
        extra["start_new_session"] = True
    with effects.op("proc.spawn", command) as spawning, log.open("ab") as stream:
        process = subprocess.Popen(
            command,
            stdout=stream,
            stderr=stream,
            stdin=subprocess.DEVNULL,
            cwd=str(directory),
            env=environment,
            **extra,
        )
        spawning.set(pid=process.pid)
    try:
        payload = _wait_for_urls(process, log)
        record = {
            "pid": process.pid,
            "port": payload["port"],
            # Identity of the process: a PID alone can be reused by the operating system.
            "session": payload.get("session"),
            "executable": sys.executable,
            "urls": payload.get("urls") or _urls(payload["port"]),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        _write_private_text(directory / PID_FILE, json.dumps(record, ensure_ascii=False))
    except BaseException:
        # `--stop` only knows the server of the PID file: a start that fails, or that Ctrl+C cuts, leaves none running.
        _end_child(process, command)
        raise
    return {"background": True, "already_running": False, "log": str(log), **record}


def _wait_for_urls(process, log):
    """The JSON line of the child, once it answers; `ValueError` when it ends or takes too long."""
    # A cold CI machine spends seconds just to start the interpreter; the wait is
    # long because a dead child is detected right away, not by running out the clock.
    deadline = time.monotonic() + BACKGROUND_TIMEOUT
    while time.monotonic() < deadline:
        output = log.read_text(encoding="utf-8", errors="replace")
        payload = _payload_in(output)
        if payload:
            return payload
        if process.poll() is not None:
            raise ValueError(
                "The Storyboard server did not start. Run `serve` without `--background` "
                f"to see the error; the output is in {labels.shown(log)}.{_tail(output)}"
            )
        time.sleep(0.05)
    raise ValueError(
        "The Storyboard server did not answer in time. Run `serve` without "
        f"`--background` to see what happened (output in {labels.shown(log)})."
        f"{_tail(log.read_text(encoding='utf-8', errors='replace'))}"
    )


def _end_child(process, command):
    """End a background server that nobody would be able to find, and wait for it to go."""
    if process.poll() is not None:
        return
    # The caller has the error to show: one here never takes its place.
    with (
        contextlib.suppress(OSError, subprocess.TimeoutExpired),
        effects.op("proc.kill", command, pid=process.pid),
    ):
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def stop(project):
    """Stop the background server through the PID file; with a dead PID it only deletes the file."""
    directory = _brolls(project)
    path = directory / PID_FILE
    data = read_pid(project)
    if not data:
        return {"stopped": False, "reason": "not_running", "pid": None}
    pid = data.get("pid")
    address = f"127.0.0.1:{data.get('port')}"
    with effects.op("server.stop", address) as stopping:
        return _stop(path, data, pid, stopping)


def _stop(path, data, pid, stopping):
    """The body of `stop`, inside the `server.stop` line (`skipped` when the PID is no longer ours)."""
    if not _ours(data, timeout=PING_TIMEOUT_ACT_S):
        # The process may have died or the number may have been reused by another
        # program: only the file is deleted. A PID that did not identify itself is never killed.
        stopping.skip()
        effects.unlink(path, missing_ok=True)
        return {"stopped": False, "reason": "stale_pid", "pid": pid}
    # `_ours` only says yes to a live PID that identified itself: here it is an integer.
    assert isinstance(pid, int)  # noqa: S101 - type narrowing only; `_ours` already guarantees this at runtime
    if _windows():
        effects.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            operation="proc.kill",
            capture_output=True,
            check=False,
        )
    else:
        import signal

        with contextlib.suppress(OSError):
            effects.kill(pid, signal.SIGTERM, target="serve")
        _reap(pid)
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        _reap(pid)
        time.sleep(0.05)
    if _alive(pid) and not _windows():
        import signal

        with contextlib.suppress(OSError):
            effects.kill(pid, getattr(signal, "SIGKILL", 9), target="serve")
        _reap(pid)
        deadline = time.monotonic() + 2
        while _alive(pid) and time.monotonic() < deadline:
            _reap(pid)
            time.sleep(0.05)
    effects.unlink(path, missing_ok=True)
    return {"stopped": not _alive(pid), "reason": None, "pid": pid}
