"""Identity ping of the Storyboard server against a real local HTTP server:
a valid integer port, redirects never followed, error answers closed, a limit on the body and
loopback without going through the proxy of the environment."""

import gc
import json
import os
import socket
import threading
import unittest
import urllib.error
import warnings
from contextlib import contextmanager
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _override import override
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import serve


@contextmanager
def _ping_server(location=None, session="session-id", status=302, padding=0):
    """A local server that answers the ping with `session`, or redirects (or fails) with `status`; counts the requests.

    `padding` adds a field with that many characters to the JSON of the answer (a valid body, just larger)."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        @override
        def do_GET(self):  # pylint: disable=invalid-name  # name fixed by `BaseHTTPRequestHandler`
            hits.append(self.path)
            if location is not None:
                self.send_response(status)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            answer = {"session": session, "pad": "x" * padding} if padding else {"session": session}
            body = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002 - fixed signature  # pylint: disable=redefined-builtin
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_address[1], hits
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


class PingHardeningTests(unittest.TestCase):
    """The ping only accepts a valid integer port and never follows a redirect."""

    def test_a_real_local_server_with_an_int_port_still_answers(self):
        with _ping_server() as (port, hits):
            self.assertTrue(serve._ping(port, "session-id", timeout=2.0))
        self.assertEqual(["/__ping"], hits)

    def test_a_port_that_is_not_an_int_is_refused_without_contacting_the_server(self):
        with _ping_server() as (port, hits):
            for bad in (str(port), float(port), f"{port}/../", True, False, None, [port]):
                with self.subTest(port=bad):
                    self.assertFalse(serve._ping(bad, "session-id", timeout=2.0))
        self.assertEqual([], hits)

    def test_a_port_out_of_range_is_refused(self):
        with patch.object(serve.effects, "op", side_effect=AssertionError("nothing should be opened")):
            for bad in (0, -1, 65536, 70000, True, "x", 8767.0, "1@evil.example"):
                with self.subTest(port=bad):
                    self.assertFalse(serve._ping(bad, "session-id", timeout=0.5))

    def test_a_redirect_is_not_followed(self):
        with _ping_server() as (target_port, target_hits):
            location = f"http://127.0.0.1:{target_port}/__ping"
            with _ping_server(location=location) as (port, hits):
                self.assertFalse(serve._ping(port, "session-id", timeout=2.0))
            self.assertEqual(["/__ping"], hits)
        self.assertEqual([], target_hits)

    def test_an_http_error_answer_leaves_no_unclosed_socket(self):
        # 3xx (not followed) and 4xx become `HTTPError`, which holds the socket: without `close()`, 3.14 warns with
        # `ResourceWarning`.
        for status in (301, 404):
            with self.subTest(status=status), _ping_server(location="/other", status=status) as (port, _hits):
                with warnings.catch_warnings(record=True) as caught:
                    # "always" + `record`: with "error" the warning raises in `__del__` and Python silently swallows it.
                    warnings.simplefilter("always", ResourceWarning)
                    self.assertFalse(serve._ping(port, "session-id", timeout=2.0))
                    gc.collect()
                self.assertEqual([], [str(w.message) for w in caught if w.category is ResourceWarning])

    def test_an_http_error_is_closed_and_gives_false(self):
        err = urllib.error.HTTPError("http://127.0.0.1:1/__ping", 404, "x", Message(), None)
        with patch.object(err, "close") as closer, patch.object(serve, "_open_ping", side_effect=err):
            self.assertFalse(serve._ping(8000, "session-id"))
        closer.assert_called_once_with()


def _dead_port():
    """A local port with nobody listening (opened and closed right away)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class PingBodyAndProxyTests(unittest.TestCase):
    """The body of the ping has a limit, and the loopback ping never goes through a proxy of the environment."""

    def test_a_ping_body_over_the_cap_is_not_ours_even_when_it_is_valid_json(self):
        with _ping_server(padding=8192) as (port, hits):
            self.assertFalse(serve._ping(port, "session-id", timeout=2.0))
        self.assertEqual(["/__ping"], hits)

    def test_a_ping_body_under_the_cap_still_answers(self):
        with _ping_server(padding=1024) as (port, _hits):
            self.assertTrue(serve._ping(port, "session-id", timeout=2.0))

    def test_the_loopback_ping_ignores_http_proxy_from_the_environment(self):
        # A proxy that answers like the server of the session: if the ping went through it, a dead port would look
        # like "ours".
        with _ping_server() as (proxy_port, proxy_hits):
            proxy = f"http://127.0.0.1:{proxy_port}"
            environ = {k: v for k, v in os.environ.items() if k.lower() not in ("no_proxy", "http_proxy", "all_proxy")}
            environ.update({"HTTP_PROXY": proxy, "http_proxy": proxy, "ALL_PROXY": proxy, "all_proxy": proxy})
            with patch.dict(os.environ, environ, clear=True):
                self.assertFalse(serve._ping(_dead_port(), "session-id", timeout=2.0))
        self.assertEqual([], proxy_hits)

    def test_the_loopback_ping_still_reaches_a_live_server_with_a_proxy_set(self):
        with _ping_server() as (proxy_port, proxy_hits), _ping_server() as (port, hits):
            proxy = f"http://127.0.0.1:{proxy_port}"
            environ = {k: v for k, v in os.environ.items() if k.lower() != "no_proxy"}
            environ.update({"HTTP_PROXY": proxy, "http_proxy": proxy})
            with patch.dict(os.environ, environ, clear=True):
                self.assertTrue(serve._ping(port, "session-id", timeout=2.0))
        self.assertEqual([], proxy_hits)
        self.assertEqual(["/__ping"], hits)


if __name__ == "__main__":
    unittest.main()
