"""Read a public page, script or playlist as text, and peek at the start of a file.

The transport is the one in `http`: the IP of each request is checked and pinned (`_PinnedHTTPSHandler`),
with no proxy from the environment and no cookie. The difference is the redirect: here it is followed,
up to `TEXT_MAX_REDIRECTS` times, and each destination goes through the same rules again before
connecting. The read has a byte limit and a total time limit, not only the socket timeout: when the
time is up, a timer drops the connection (`_Deadline`), at any stage of the response.
"""

import contextlib
import http.client
import logging
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NamedTuple

from . import __version__, effects, http_quota, logs
from .errors import ProviderError, UnreachableError
from .http import _asked_pause, _declared_length, _host_of, _network_url, _PinnedHTTPSHandler, public_url

_logger = logs.get("http")


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    """Does not follow a redirect: the 3xx comes back as `HTTPError`, and `get_text` validates the destination again."""

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # fixed urllib signature
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002, PLR0913, PLR0917
        return None


REDIRECT_CODES = (301, 302, 303, 307, 308)
TEXT_MAX_REDIRECTS = 3
TEXT_TIMEOUT_S = 15
# Total time limit of a text read: the socket timeout applies per operation, not to the whole response.
TEXT_DEADLINE_S = 30
TEXT_CHUNK = 64 * 1024


def _text_target(url, allowed_hosts):
    """Check the destination of `get_text` before connecting: public HTTPS, no credential, in the allowlist."""
    host = (_host_of(url) or "-").lower()
    if not public_url(url):
        logs.event(_logger, logging.WARNING, "request_refused", host=host, reason="not_public_url")
        raise ProviderError("The page must be public HTTPS, without credentials and outside the local network")
    if allowed_hosts is not None and host not in allowed_hosts:
        logs.event(_logger, logging.WARNING, "request_refused", host=host, reason="host_not_allowed")
        raise ProviderError("The address led to a host outside the ones allowed for this read")
    _network_url(url)


# `verify_code` of OpenSSL → what is wrong with the certificate; any other code: this Python cannot check the chain.
_CERTIFICATE = {10: "has expired", 62: "is for another address"}


def _open_failure(error):
    """Why the page did not open, in words of getbrolls: the text of the system and of the server stays out."""
    cause = getattr(error, "reason", None)
    cause = cause if isinstance(cause, Exception) else error
    if isinstance(cause, ssl.SSLCertVerificationError):
        code = getattr(cause, "verify_code", 0)
        return f"the certificate of the site {_CERTIFICATE.get(code, 'is not one that this Python trusts')}"
    for kind, text in (
        (ssl.SSLError, "the secure connection failed"),
        (ConnectionRefusedError, "the site refused the connection"),
        (ConnectionError, "the connection was dropped"),
        (TimeoutError, "the site took too long to answer"),
        (http.client.HTTPException, "the answer of the site is not complete or not valid"),
    ):
        if isinstance(cause, kind):
            return text
    return f"the connection failed, {type(cause).__name__}"


def _late():
    return ProviderError(
        f"The response did not arrive complete within the time limit of {TEXT_DEADLINE_S} s; try again later"
    )


class _Deadline:
    """Time limit of a request (`at`, in `time.monotonic`): when it is up, a timer drops the socket with `shutdown`.

    The socket timeout applies per operation, and the `read`/`readline` of `http.client` repeat the `recv`
    until they have the whole block or line: a server that sends one byte every 14 s would hold the headers
    or the body forever. The `shutdown` wakes the stuck `recv` at any stage; the TLS handshake already has
    a time limit of its own (the socket timeout applies to all of it).
    """

    def __init__(self, at):
        self.at = at
        self._lock = threading.Lock()
        self._sockets = []
        self._fired = False
        self._timer = threading.Timer(self.remaining(), self._fire)
        self._timer.daemon = True

    def expired(self):
        """The time is up (the timer already fired or the clock went past `at`)."""
        return self._fired or time.monotonic() >= self.at

    def remaining(self):
        """Seconds until `at`; zero when the time is already up."""
        return max(0.0, self.at - time.monotonic())

    def watch(self, sock):
        """Start watching `sock` (the `on_connect` of `_PinnedHTTPSHandler`); if the time is up, drop it at once."""
        with self._lock:
            self._sockets.append(sock)
            fired = self._fired
        if fired:
            _shutdown(sock)

    def _fire(self):
        with self._lock:
            self._fired = True
            sockets = list(self._sockets)
        for sock in sockets:
            _shutdown(sock)

    def __enter__(self):
        self._timer.start()
        return self

    def __exit__(self, *_exc):
        self._timer.cancel()
        with self._lock:
            self._sockets.clear()


def _shutdown(sock):
    """Drop the connection: the stuck `recv` in the other thread returns with end of file or an error.

    A socket that is already closed raises `OSError` (nothing to drop). In `SSLSocket`, the read after the
    drop raises `ValueError`, which `_read_body` and `_text_once` also treat as the time being up.
    """
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _read_body(response, max_bytes, deadline, head_only=False) -> bytes:
    """Body of the response in blocks, with a limit of `max_bytes` and the total time limit of `deadline` (`_Deadline`).

    A block cut by the time limit (the timer dropped the socket) does not pass for a whole response: it ends
    in the time limit refusal. Neither does a body shorter than the length that the response gives. With `head_only`
    (`peek`), it reads only up to `max_bytes` and stops, without refusing.
    """
    too_big = ProviderError(f"The page is over the read limit of {max_bytes // 1024} KB")
    length = None if head_only else _declared_length(response)
    if length is not None and length > max_bytes:
        raise too_big
    wanted = max_bytes if head_only else max_bytes + 1
    chunks, size = [], 0
    while size < wanted:
        try:
            chunk = response.read(min(TEXT_CHUNK, wanted - size))
        except (OSError, ValueError, http.client.HTTPException):
            if deadline.expired():
                raise _late() from None
            raise
        if deadline.expired():
            raise _late()
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    raw = b"".join(chunks)
    if not head_only and len(raw) > max_bytes:
        raise too_big
    if length is not None and len(raw) < length:
        raise http.client.IncompleteRead(raw, length - len(raw))
    return raw


def _decode(raw, charset):
    """The body as text in the charset of the response; a charset that Python does not know, or cannot use (`idna`
    refuses `errors="replace"`, and a name with a NUL is a `ValueError`), falls back to UTF-8 with replacement."""
    try:
        return raw.decode(charset or "utf-8", errors="replace")
    except (LookupError, ValueError):
        return raw.decode("utf-8", errors="replace")


class _Answer(NamedTuple):
    """A response of `_text_once`: body, type and charset, or the destination of a redirect."""

    body: bytes
    content_type: str
    charset: str | None
    location: str | None


def _request(url, max_bytes, head_only):
    """The GET request; with `head_only`, only the first `max_bytes` (`Range`)."""
    headers = {
        "User-Agent": f"Get-Brolls/{__version__} (video research; contact: local operator)",
        "Accept": "*/*" if head_only else "text/html,application/javascript,text/javascript,*/*;q=0.5",
    }
    if head_only:
        headers["Range"] = f"bytes=0-{max_bytes - 1}"
    # The opener checks the destination in `https_open` (`_safe_network`), before connecting.
    return urllib.request.Request(url, headers=headers)  # noqa: S310


def _status_refusal(error):
    """The refusal of a page that answered with an HTTP error, with the pause that it asks for."""
    _asked, wait = _asked_pause(error)
    pause = f" and asks you to wait {http_quota.wait_text(wait)} before you try again" if wait else ""
    return ProviderError(f"The page answered HTTP {error.code}{pause}")


def _text_once(url, max_bytes, deadline_at, head_only=False) -> _Answer:
    """One GET: the body (up to `max_bytes`) or the destination when the response is a redirect.

    `deadline_at` is the end of the time limit of the whole read, redirects included. With `head_only`,
    it asks only for the first `max_bytes` (`Range`) and reads only those.
    """
    started = time.monotonic()
    deadline = _Deadline(deadline_at)
    # Without `HTTPCookieProcessor`: no cookie is kept or sent; no proxy from the environment.
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _PinnedHTTPSHandler(on_connect=deadline.watch), _KeepRedirect()
    )
    line = {"host": _host_of(url), "op": "peek" if head_only else "text", "status": None, "bytes": None}
    try:
        with (
            deadline,
            effects.op("net.get", url) as fetching,
            opener.open(
                _request(url, max_bytes, head_only), timeout=max(0.001, min(TEXT_TIMEOUT_S, deadline.remaining()))
            ) as response,
        ):
            line["status"] = getattr(response, "status", None)
            raw = _read_body(response, max_bytes, deadline, head_only)
            line["bytes"] = len(raw)
            fetching.set(bytes=len(raw))
            content_type = (response.headers.get_content_type() or "").lower()
            return _Answer(raw, content_type, response.headers.get_content_charset(), None)
    except urllib.error.HTTPError as error:
        line["status"] = error.code
        location = (getattr(error, "headers", None) or {}).get("Location")
        error.close()
        if deadline.expired():
            # The timer dropped the connection in the middle of the headers: what arrived is not the whole response.
            raise _late() from None
        if error.code in REDIRECT_CODES and location:
            return _Answer(b"", "", None, urllib.parse.urljoin(url, location.strip()))
        raise _status_refusal(error) from None
    except ProviderError:
        raise
    except ValueError:
        if deadline.expired():
            raise _late() from None
        raise
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        if deadline.expired():
            raise _late() from None
        raise UnreachableError(f"Could not open the page: {_open_failure(error)}") from None
    finally:
        line["ms"] = round((time.monotonic() - started) * 1000)
        logs.event(_logger, logging.INFO, "request", **line, cache="off", attempt=1)


def _follow(url, max_bytes, allowed_hosts, head_only=False) -> tuple[str, _Answer]:
    """Follow up to `TEXT_MAX_REDIRECTS` redirects, checking each destination before connecting."""
    if max_bytes <= 0:
        raise ProviderError("The byte limit is not valid")
    allowed = None if allowed_hosts is None else tuple(h.lower() for h in allowed_hosts)
    deadline_at = time.monotonic() + TEXT_DEADLINE_S
    current = url
    for _hop in range(TEXT_MAX_REDIRECTS + 1):
        _text_target(current, allowed)
        answer = _text_once(current, max_bytes, deadline_at, head_only)
        if answer.location is None:
            return current, answer
        logs.event(_logger, logging.INFO, "redirect", host=_host_of(current), to_host=_host_of(answer.location))
        current = answer.location
    logs.event(_logger, logging.WARNING, "request_refused", host=_host_of(url), reason="too_many_redirects")
    raise ProviderError(f"The page has more than {TEXT_MAX_REDIRECTS} redirects")


def get_text(url, max_bytes, allowed_hosts=None, *, encoding=None) -> tuple[str, str]:
    """Read a public page or script as text; return `(final_url, text)`.

    With `encoding`, the body is read in that encoding, and the charset that the response declares does not count (the
    playlist is read from its bytes, as the native downloader of yt-dlp reads it).

    Limit of `max_bytes`, total time limit of `TEXT_DEADLINE_S` (headers and body, redirects
    included), no cookie and no proxy, with the IP of each request checked (`_PinnedHTTPSHandler`).
    A redirect is followed up to
    `TEXT_MAX_REDIRECTS` times, and each destination goes through the same rules again; with
    `allowed_hosts`, no request goes out to a host outside it, not even through a redirect.
    """
    final, answer = _follow(url, max_bytes, allowed_hosts)
    return final, _decode(answer.body, encoding or answer.charset)


def peek(url, size, allowed_hosts=None) -> tuple[str, str, bytes]:
    """The first `size` bytes of a public file: `(final_url, content_type, bytes)`.

    The same guards as `get_text` (IP checked, redirect validated again, no cookie); it asks only for
    the start (`Range: bytes=0-…`) and reads at most `size` bytes, even if the server sends everything.
    """
    final, answer = _follow(url, size, allowed_hosts, head_only=True)
    return final, answer.content_type, answer.body
