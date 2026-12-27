"""Local HTTP CONNECT proxy that checks each connection of yt-dlp on the `open_web` route
(`direct_stream` and `embedded_player`).

`stream_check` reads the playlist first, but yt-dlp fetches it again on its own: it follows
redirects, requests segments, keys and variants, and resolves DNS once more. With this proxy in
between (`--proxy` of yt-dlp and `http_proxy`/`https_proxy` in its environment), every HTTP connection
goes through here before it leaves: only `CONNECT host:443`, with the host resolved right here and all its
addresses public (`http.public_address`, the same rule as the internal transport). The connection goes to
the checked IP, with no second DNS lookup. `http://` (a plaintext request) and any other port are refused.
TLS stays end to end between yt-dlp and the server.

The proxy only sees HTTP; `rtmp`, `rtmps`, `ftp` and the `httpproxy://` of FFmpeg's HLS would ignore it. So
whoever calls yt-dlp (`social.run`) limits the selector to HTTP/HLS formats and takes FFmpeg away from yt-dlp
(the download is native); FFmpeg only cuts the local file afterwards, with no network (`social.cut_local`).

It listens only on `127.0.0.1`, on an ephemeral port, while the command runs. A local process that
found the port would reach only what it already reaches on its own: public HTTPS on 443.
"""

import contextlib
import logging
import re
import selectors
import socket
import socketserver
import sys
import threading
import time
from typing import cast

from . import effects, logs
from .errors import ProviderError
from .http import InvalidTargetError, _safe_network

_log = logs.get("egress_proxy")

ALLOWED_PORT = 443
HEAD_MAX_BYTES = 8 * 1024
HEAD_TIMEOUT_S = 10
CONNECT_TIMEOUT_S = 15
# With no traffic on either side for this long, the tunnel closes (yt-dlp uses `--socket-timeout 20`).
IDLE_TIMEOUT_S = 60
TUNNEL_LIMIT = 16
RELAY_CHUNK = 64 * 1024

# `CONNECT host:port HTTP/1.x`: an ASCII DNS name or an IPv6 address in brackets, and a decimal port.
_CONNECT = re.compile(
    r"CONNECT (\[[0-9A-Fa-f:.]{2,45}\]|[A-Za-z0-9.-]{1,253}):([0-9]{1,5}) HTTP/1\.[01]",
    re.ASCII,
)


class _RefusedError(Exception):
    """Refused destination: `reason` goes to the log and `status` to the response."""

    def __init__(self, reason, status=403):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def _reply(sock, status):
    text = {200: "Connection established", 403: "Forbidden", 400: "Bad Request", 503: "Service Unavailable"}
    with contextlib.suppress(OSError):
        sock.sendall(f"HTTP/1.1 {status} {text.get(status, 'Error')}\r\nContent-Length: 0\r\n\r\n".encode("ascii"))


def _read_head(sock):
    """`(request_line, bytes_that_came_after_the_header)`, with a size limit and a total time limit.

    The time limit covers the whole header, not each `recv`: a client that sends one byte at a
    time, always within the timeout, would hold the slot forever.
    """
    deadline = time.monotonic() + HEAD_TIMEOUT_S
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > HEAD_MAX_BYTES:
            raise _RefusedError("head_too_large", 400)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _RefusedError("head_timeout", 400)
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(4096)
        except TimeoutError:
            raise _RefusedError("head_timeout", 400) from None
        except OSError:
            raise _RefusedError("head_unreadable", 400) from None
        if not chunk:
            raise _RefusedError("head_unreadable", 400)
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    return head.split(b"\r\n", 1)[0].decode("latin-1"), rest


def target(request_line):
    """`(host, port)` of a `CONNECT`; a plaintext request (`GET http://…`) or another port raises `_RefusedError`."""
    found = _CONNECT.fullmatch(request_line)
    if not found:
        raise _RefusedError("not_connect" if not request_line.startswith("CONNECT ") else "bad_target")
    host, port = found.group(1), int(found.group(2))
    if port != ALLOWED_PORT:
        raise _RefusedError("port_not_allowed")
    return host, port


def addresses(host):
    """The checked addresses of `host` (all public), by the same rule as the internal transport."""
    try:
        return _safe_network(f"https://{host}/")
    except InvalidTargetError:
        # A name that is not a destination (empty or long label, refused by `idna`): nothing was looked up.
        raise _RefusedError("bad_target", 400) from None
    except ProviderError:
        raise _RefusedError("not_public") from None


def _connect(host, rows):
    """Connect to the first checked address that answers; no new DNS lookup (`net.get`, only the host)."""
    last_error = None
    with effects.op("net.get", f"https://{host}/"):
        for family, kind, protocol, _, sockaddr in rows:
            upstream = socket.socket(family, kind, protocol)
            try:
                upstream.settimeout(CONNECT_TIMEOUT_S)
                upstream.connect(sockaddr)
                return upstream
            except OSError as error:
                last_error = error
                upstream.close()
        raise last_error or OSError("no address")


def _relay(client, upstream):
    """Copy bytes in both directions until one side closes or the tunnel is idle for `IDLE_TIMEOUT_S`."""
    with selectors.DefaultSelector() as selector:
        selector.register(client, selectors.EVENT_READ, upstream)
        selector.register(upstream, selectors.EVENT_READ, client)
        while True:
            ready = selector.select(IDLE_TIMEOUT_S)
            if not ready:
                return
            for key, _ in ready:
                source = cast("socket.socket", key.fileobj)
                try:
                    data = source.recv(RELAY_CHUNK)
                    if not data:
                        return
                    key.data.sendall(data)
                except OSError:
                    return


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        server = cast("_Server", self.server)
        client = self.request
        if not server.slots.acquire(blocking=False):
            logs.event(_log, logging.WARNING, "egress", host="-", result="refused", reason="too_many_tunnels")
            _reply(client, 503)
            return
        try:
            self._tunnel(client)
        finally:
            server.slots.release()

    def _tunnel(self, client):
        host = "-"
        try:
            line, rest = _read_head(client)
            host, _port = target(line)
            rows = addresses(host)
        except _RefusedError as refused:
            # The log line comes before the response: whoever gets the 403 already finds the refusal in the log.
            logs.event(_log, logging.WARNING, "egress", host=host, result="refused", reason=refused.reason)
            _reply(client, refused.status)
            return
        try:
            upstream = _connect(host, rows)
        except OSError:
            logs.event(_log, logging.WARNING, "egress", host=host, result="error", reason="connect_failed")
            _reply(client, 503)
            return
        with upstream:
            logs.event(_log, logging.INFO, "egress", host=host, result="ok")
            _reply(client, 200)
            client.settimeout(None)
            upstream.settimeout(None)
            if rest:
                with contextlib.suppress(OSError):
                    upstream.sendall(rest)
            _relay(client, upstream)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.slots = threading.BoundedSemaphore(TUNNEL_LIMIT)

    def handle_error(self, request, client_address):
        """Unexpected error in a tunnel: one log line with its type, never the traceback on the CLI's stderr."""
        _ = request, client_address
        kind = type(sys.exc_info()[1]).__name__
        logs.event(_log, logging.WARNING, "egress", host="-", result="error", reason="internal", error=kind)


class GuardedProxy:
    """`with GuardedProxy() as proxy:` starts the proxy; `proxy.url` is the `http://127.0.0.1:<port>` for `--proxy`."""

    def __init__(self):
        self._server = None
        self._thread = None
        self.url = ""

    def __enter__(self):
        with effects.op("server.start", "127.0.0.1") as starting:
            self._server = _Server()
            port = self._server.server_address[1]
            starting.target = f"127.0.0.1:{port}"
            starting.set(port=port)
        self.url = f"http://127.0.0.1:{port}"
        server = self._server
        self._thread = threading.Thread(
            target=effects.serve, args=(server,), kwargs={"address": f"127.0.0.1:{port}"}, daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = self._thread = None


PROXY_VARIABLES = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
BYPASS_VARIABLES = ("no_proxy", "NO_PROXY")


def environment(base, proxy_url):
    """The environment of yt-dlp with everything pointing to the proxy and no exception.

    `no_proxy` is removed: with it, yt-dlp would connect directly to the listed hosts, outside the check.
    """
    env = {key: value for key, value in base.items() if key not in BYPASS_VARIABLES}
    for key in PROXY_VARIABLES:
        env[key] = proxy_url
    return env
