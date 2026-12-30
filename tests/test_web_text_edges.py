"""Error branches of reading public text: a read failure within and past the deadline, and an invalid limit.

No network: the response and the opener are test doubles; the expired deadline is a `deadline_at` in the past.
"""

import email.message
import io
import time
import unittest
from unittest.mock import MagicMock, patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import web_text
from getbrolls.errors import ProviderError, UnreachableError

URL = "https://cdn.videos.example/page.html"


class _Clock:
    """A fake `_Deadline`: it only answers whether the deadline has expired."""

    def __init__(self, expired):
        self._expired = expired

    def expired(self):
        return self._expired


class _BrokenResponse:
    """A response whose `read` raises `error`."""

    def __init__(self, error):
        self.headers = {}
        self.error = error

    def read(self, _size):
        raise self.error


class ReadBodyTests(unittest.TestCase):
    def read(self, error, expired):
        return web_text._read_body(_BrokenResponse(error), 1024, _Clock(expired))  # pylint: disable=protected-access

    def test_a_read_error_before_the_deadline_goes_up_unchanged(self):
        error = ConnectionResetError("reset")
        with self.assertRaises(ConnectionResetError) as caught:
            self.read(error, expired=False)
        self.assertIs(error, caught.exception)

    def test_a_read_cut_by_the_deadline_is_the_deadline_refusal(self):
        for error in (ConnectionResetError(), ValueError("closed")):
            with self.subTest(error=type(error).__name__), self.assertRaises(ProviderError) as caught:
                self.read(error, expired=True)
            self.assertIn("within the time limit", str(caught.exception))


class _Answer(io.BytesIO):
    """A response with the headers and the body that the test chooses."""

    def __init__(self, body, headers, chunked=False):
        super().__init__(body)
        self.status = 200
        self.chunked = chunked
        self.headers = email.message.Message()
        for name, value in headers.items():
            self.headers[name] = value


class AnswerTests(unittest.TestCase):
    """What the headers of a page say about its length and its characters."""

    LIMIT = 1024

    def page(self, body, *, chunked=False, **headers):
        names = {"length": "Content-Length", "kind": "Content-Type"}
        answer = _Answer(body, {names[key]: value for key, value in headers.items()}, chunked)
        opener = MagicMock()
        opener.open.return_value = answer
        with (
            patch.object(web_text.urllib.request, "build_opener", return_value=opener),
            patch.object(web_text, "_network_url"),
        ):
            return web_text.get_text(URL, self.LIMIT)[1]

    def test_a_page_that_is_cut_short_is_refused_and_not_read_as_a_whole_one(self):
        with self.assertRaisesRegex(UnreachableError, "the answer of the site is not complete or not valid"):
            self.page(b"<html><video", length="500")
        self.assertEqual("<html></html>", self.page(b"<html></html>", length="13"))
        self.assertEqual("<html></html>", self.page(b"<html></html>", length="500", chunked=True))

    def test_the_start_of_a_file_may_be_shorter_than_the_file(self):
        opener = MagicMock()
        opener.open.return_value = _Answer(b"\x00\x00\x00\x18ftyp", {"Content-Length": "500"})
        with (
            patch.object(web_text.urllib.request, "build_opener", return_value=opener),
            patch.object(web_text, "_network_url"),
        ):
            self.assertIn(b"ftyp", web_text._text_once(URL, 64, time.monotonic() + 60, head_only=True).body)  # pylint: disable=protected-access

    def test_a_length_that_is_not_a_number_does_not_count(self):
        for length in ("\u00b2", "\u0663", "1e9", "-5", ""):
            with self.subTest(length=length):
                self.assertEqual("page", self.page(b"page", length=length))

    def test_a_length_of_thousands_of_digits_is_read(self):
        self.assertEqual("page", self.page(b"page", length="0" * 5000 + "4"))
        with self.assertRaisesRegex(ProviderError, "over the read limit of 1 KB"):
            self.page(b"page", length="9" * 5000)

    def test_a_charset_that_python_cannot_use_falls_back_to_utf_8(self):
        for charset in ("nowhere-1", "idna", "utf-8\0", "a\0b", "hex", "\u00e9"):
            with self.subTest(charset=charset):
                self.assertEqual("caf\u00e9", self.page("caf\u00e9".encode(), kind=f'text/html; charset="{charset}"'))
        self.assertEqual("caf\u00e9", self.page(b"caf\xe9", kind="text/html; charset=iso-8859-1"))


class TextOnceTests(unittest.TestCase):
    def text_once(self, error, deadline_at):
        opener = MagicMock()
        opener.open.side_effect = error
        with patch.object(web_text.urllib.request, "build_opener", return_value=opener):
            return web_text._text_once(URL, 1024, deadline_at)  # pylint: disable=protected-access

    def test_a_value_error_after_the_deadline_is_the_deadline_refusal(self):
        with self.assertRaises(ProviderError) as caught:
            self.text_once(ValueError("closed"), time.monotonic() - 1)
        self.assertIn("within the time limit", str(caught.exception))

    def test_a_value_error_before_the_deadline_goes_up_unchanged(self):
        error = ValueError("bad url")
        with self.assertRaises(ValueError) as caught:
            self.text_once(error, time.monotonic() + 60)
        self.assertIs(error, caught.exception)

    def test_a_connection_error_after_the_deadline_is_the_deadline_refusal(self):
        with self.assertRaises(ProviderError) as caught:
            self.text_once(ConnectionResetError(), time.monotonic() - 1)
        self.assertIn("within the time limit", str(caught.exception))

    def test_a_connection_error_before_the_deadline_says_what_happened_without_the_text_of_the_system(self):
        with self.assertRaises(ProviderError) as caught:
            self.text_once(ConnectionResetError("reset by 10.0.0.1"), time.monotonic() + 60)
        self.assertIn("the connection was dropped", str(caught.exception))
        self.assertNotIn("10.0.0.1", str(caught.exception))


class FollowTests(unittest.TestCase):
    def test_a_byte_limit_of_zero_or_less_is_refused_before_any_request(self):
        for limit in (0, -1):
            with (
                self.subTest(limit=limit),
                patch.object(web_text, "_text_once", side_effect=AssertionError("a request was made")),
                self.assertRaises(ProviderError) as caught,
            ):
                web_text.get_text(URL, limit)
            self.assertIn("The byte limit", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
