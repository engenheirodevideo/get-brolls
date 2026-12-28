"""Error branches of reading public text: a read failure within and past the deadline, and an invalid limit.

No network: the response and the opener are test doubles; the expired deadline is a `deadline_at` in the past.
"""

import time
import unittest
from unittest.mock import MagicMock, patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import web_text
from getbrolls.errors import ProviderError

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
