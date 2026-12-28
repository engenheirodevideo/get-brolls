"""Hardening of the reader of open web pages.

The total time limit (deadline) of `web_text` against a server that sends one byte at a time, the NAT64 prefixes
as a destination that is not public, and the patterns of the embedded player reader in ASCII only. All offline:
`socketpair` in place of the network, synthetic DNS.
"""

import socket
import ssl
import threading
import time
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_open_web_video import PAGE, PLAYER, PLAYER_JS, PLAYER_TAG, fake_get_text, public_dns

from getbrolls import http, providers, web_text
from getbrolls.http import ProviderError

# Floor of the timeout per operation on the test wire: well above the 0.6 s deadline and the 2 s limit of the assertion.
WIRE_TIMEOUT_S = 5


class TrickleSocket(socket.socket):
    """One end of a `socketpair` in place of the TCP socket: already connected, and the HTTP of urllib runs for real."""

    def connect(self, address):
        pass

    def setsockopt(self, *args):
        pass

    def settimeout(self, value):
        # The client limits the timeout per operation to what is left of the deadline; at the second hop it is
        # close to the interval between bytes and would expire together with the deadline timer, and which one
        # comes first depends on the clock of the runner. With the floor, only the deadline timer cuts the read.
        super().settimeout(None if value is None else max(value, WIRE_TIMEOUT_S))


class TotalDeadlineOnTheWireTests(unittest.TestCase):
    """A server that sends a byte at a time, always within the socket timeout, cannot hold a read past the deadline."""

    def serve(self, head, trickle, tail=b""):
        """One conversation: after the request, `head` at once, `trickle` one byte every 0.1 s, `tail` at once."""
        self.serve_all([(head, trickle, tail)])

    def serve_all(self, conversations):
        """One connection per conversation, in the order in which the client opens the sockets."""
        done = threading.Event()
        self.addCleanup(done.set)
        clients = []
        for head, trickle, tail in conversations:
            client, server = socket.socketpair()
            self.addCleanup(server.close)
            clients.append(TrickleSocket(fileno=client.detach()))

            def talk(server=server, head=head, trickle=trickle, tail=tail):
                try:
                    server.recv(65536)  # the request; the response only starts after it, as on a real server
                    server.sendall(head)
                    for byte in trickle:
                        if done.wait(0.1):
                            return
                        server.sendall(bytes([byte]))
                    server.sendall(tail)
                except OSError:
                    return

            threading.Thread(target=talk, daemon=True).start()
        sockets = iter(clients)

        def wrap(context, sock, *, server_hostname=None, **kwargs):
            return sock

        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=public_dns))
        self.enterContext(patch.object(socket, "socket", side_effect=lambda *a, **k: next(sockets)))
        self.enterContext(patch.object(ssl.SSLContext, "wrap_socket", wrap))
        self.enterContext(patch.object(web_text, "TEXT_TIMEOUT_S", 1))
        self.enterContext(patch.object(web_text, "TEXT_DEADLINE_S", 0.6))

    def assert_cut_at_the_deadline(self):
        started = time.monotonic()
        with self.assertRaisesRegex(ProviderError, "within the time limit"):
            web_text.get_text("https://page.example/slow", 1024)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_a_body_without_length_is_not_taken_as_complete_when_cut(self):
        self.serve(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n", b"x" * 200)
        self.assert_cut_at_the_deadline()

    def test_a_body_sent_one_byte_at_a_time_is_cut_at_the_deadline(self):
        self.serve(b"HTTP/1.1 200 OK\r\nContent-Length: 200\r\n\r\n", b"x" * 200)
        self.assert_cut_at_the_deadline()

    def test_headers_sent_one_byte_at_a_time_are_cut_at_the_deadline(self):
        self.serve(b"HTTP/1.1 200 OK\r\n", b"X-Slow: " + b"y" * 200)
        self.assert_cut_at_the_deadline()

    def test_the_deadline_spans_the_redirects(self):
        # Each hop takes 0.4 s, within the 0.6 s deadline; the two together go past it.
        self.serve_all(
            [
                (b"HTTP/1.1 302 Found\r\nX-A: ", b"abcd", b"\r\nLocation: /final\r\nContent-Length: 0\r\n\r\n"),
                (b"HTTP/1.1 200 OK\r\nX-B: ", b"abcd", b"\r\nContent-Length: 2\r\n\r\nok"),
            ]
        )
        self.assert_cut_at_the_deadline()

    def test_a_redirect_cut_in_the_headers_is_not_followed(self):
        # The deadline cuts the headers of the 302: the truncated response becomes neither a redirect nor an HTTP error.
        self.serve(b"HTTP/1.1 302 Found\r\nX-A: ", b"a" * 200, b"\r\nLocation: /final\r\n\r\n")
        self.assert_cut_at_the_deadline()

    def test_a_prompt_answer_still_reads_whole(self):
        self.serve(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok", b"")
        self.assertEqual(("https://page.example/slow", "ok"), web_text.get_text("https://page.example/slow", 1024))


class Nat64Tests(unittest.TestCase):
    """The NAT64 prefix (RFC 6052 and RFC 8215) leads to any IPv4, internal ones included: not a public destination."""

    ADDRESSES = ("64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::a00:1", "64:ff9b::5db8:d822")

    def test_a_nat64_literal_is_not_a_public_url(self):
        for ip in self.ADDRESSES:
            with self.subTest(ip=ip):
                self.assertIsNone(http.public_url(f"https://[{ip}]/a.mp4"))

    def test_a_name_that_resolves_to_nat64_is_refused(self):
        for ip in self.ADDRESSES:
            answer = [(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443, 0, 0))]
            with (
                self.subTest(ip=ip),
                patch.object(socket, "getaddrinfo", return_value=answer),
                self.assertRaisesRegex(ProviderError, "Network destination"),
            ):
                http.public_destination("https://videos.example/a.mp4")

    def test_an_ordinary_global_ipv6_still_passes(self):
        self.assertEqual(
            "https://[2001:4860:4860::8888]/a.mp4", http.public_url("https://[2001:4860:4860::8888]/a.mp4")
        )


class AsciiOnlyPatternsTests(unittest.TestCase):
    """`ſ` (U+017F) and `K` (U+212A) match `s` and `k` with `IGNORECASE`; the reader patterns accept only ASCII."""

    def setUp(self):
        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=public_dns))

    def test_look_alike_letters_do_not_make_a_player(self):
        for script in (
            PLAYER_JS.replace("//static", "//\u017ftatic"),
            PLAYER_JS.replace(PLAYER, PLAYER[:-1] + "\u212a"),
        ):
            html = f'<{PLAYER_TAG} id="player-{PLAYER}"></{PLAYER_TAG}><script src="{script}"></script>'
            get_text, calls = fake_get_text({PAGE: html})
            with self.subTest(script=script):
                with (
                    patch.object(web_text, "get_text", side_effect=get_text),
                    self.assertRaisesRegex(ProviderError, "m3u8"),
                ):
                    providers.resolve(PAGE)
                self.assertEqual([PAGE], [call["url"] for call in calls])


if __name__ == "__main__":
    unittest.main()
