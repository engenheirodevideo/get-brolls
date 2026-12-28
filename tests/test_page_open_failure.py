"""`resolve --url` of a page that does not open: the message says why, in plain words, and what to check."""

import http.client
import socket
import ssl
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import queue
from getbrolls.cli import main
from getbrolls.runtime import OperationError

PAGE = "https://page.example/offer"
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def bad_certificate(code=None):
    """The error of OpenSSL, with a text that names a host and a file of the Python installation."""
    error = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] login.page.example (_ssl.c:1032)")
    if code is not None:
        error.verify_code = code
    return error


class PageOpenFailureTests(unittest.TestCase):
    def message(self, url, *options):
        """What the person reads when `resolve` of `url` fails."""
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(OperationError) as caught:
            main(["resolve", "--url", url, *options, "--project", tmp])
        return caught.exception.payload["message"]

    def test_the_message_says_why_the_page_did_not_open(self):
        untrusted = "the certificate of the site is not one that this Python trusts"
        for raised, why in (
            (bad_certificate(10), "the certificate of the site has expired"),
            (bad_certificate(62), "the certificate of the site is for another address"),
            (bad_certificate(20), untrusted),
            (bad_certificate(), untrusted),
            (ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER]"), "the secure connection failed"),
            (ConnectionRefusedError(61, "Connection refused"), "the site refused the connection"),
            (ConnectionResetError(54, "Connection reset by peer"), "the connection was dropped"),
            (TimeoutError("timed out"), "the site took too long to answer"),
            (http.client.BadStatusLine("garbage login"), "the answer of the site is not complete or not valid"),
            (OSError(65, "No route to host"), "the connection failed, OSError"),
        ):
            # `urllib` wraps the failure of the connection; the one that comes in the middle of the answer arrives bare.
            for error in (urllib.error.URLError(raised), *(() if isinstance(raised, ValueError) else (raised,))):
                with (
                    self.subTest(why, error=type(error).__name__),
                    patch.object(socket, "getaddrinfo", return_value=PUBLIC),
                    patch.object(urllib.request.OpenerDirector, "open", side_effect=error),
                ):
                    told = self.message(PAGE)
                    self.assertIn(f"could not read the page (Could not open the page: {why}).", told)
                    self.assertIn("Check the link and your connection.", told)
                    for leaked in ("_ssl.c", "page.example", "login", "RULES.md"):
                        self.assertNotIn(leaked, told)
                    self.assertIsNone(queue.failure_kind(told), "a network failure is not an access refusal")

    def test_an_address_that_does_not_resolve_says_what_to_check(self):
        missing = socket.gaierror(8, "nodename nor servname provided, or not known")
        for url, options in (
            ("https://cdn.videos.example/lesson/master.m3u8", ("--referer", "https://videos.example/lesson")),
            (PAGE, ()),
        ):
            with self.subTest(url), patch.object(socket, "getaddrinfo", side_effect=missing):
                told = self.message(url, *options)
                self.assertIn("Could not resolve the address of the source", told)
                self.assertIn("Check the link and your connection.", told)
                self.assertNotIn("RULES.md", told)


if __name__ == "__main__":
    unittest.main()
