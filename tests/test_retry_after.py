"""`Retry-After`: how it is read, how long the tool waits, and what it says when it stops.

A source that asks for a pause is never asked again before that pause is over, and never more times than without it.
"""

import email.message
import io
import tempfile
import unittest
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path
from test_http_edges import FakeResponse, ScriptedOpener

from getbrolls import http, http_quota, web_text
from getbrolls.http import ProviderError

NOW = datetime(2026, 11, 6, 8, 49, 37, tzinfo=UTC)
PAGE = b"<html><title>Error</title></html>"


def refusal(code, body=PAGE, **headers):
    """An HTTP refusal; `retry_after` and `date` become its headers."""
    sent = email.message.Message()
    for name, value in headers.items():
        sent[{"retry_after": "Retry-After", "date": "Date"}[name]] = value
    return urllib.error.HTTPError("https://api.example.org/v1", code, "error", sent, io.BytesIO(body))


class ReadingTests(unittest.TestCase):
    def seconds(self, value, sent=None):
        return http_quota.asked_seconds(value, NOW, sent)

    def test_seconds_are_only_the_digits_0_to_9(self):
        for text, expected in {"0": 0, "7": 7, " 120\t": 120, "0060": 60, "0" * 5000 + "7": 7}.items():
            with self.subTest(text=text[:12]):
                self.assertEqual(expected, self.seconds(text))
        for text in ("\u00b2", "\u0663", "\xa03", "1.5", "+5", "-5", "1e3", "5 s", "5, 7", "", "  "):
            with self.subTest(text=text):
                self.assertIsNone(self.seconds(text))
        self.assertIsNone(self.seconds(None))

    def test_a_number_that_is_too_long_is_a_very_long_wait(self):
        self.assertGreater(self.seconds("9" * 5000) or 0, 10**9)

    def test_the_three_forms_of_a_date_are_read(self):
        for text in ("Fri, 06 Nov 2026 08:50:37 GMT", "Friday, 06-Nov-26 08:50:37 GMT", "Fri Nov  6 08:50:37 2026"):
            with self.subTest(text=text):
                self.assertEqual(60, self.seconds(text))
        for zone in ("UTC", "+0000", "-0000"):
            with self.subTest(zone=zone):
                self.assertEqual(60, self.seconds(f"Fri, 06 Nov 2026 08:50:37 {zone}"))

    def test_a_date_that_does_not_exist_is_not_read_as_a_date_in_the_past(self):
        for text in (
            "Sat, 31 Feb 2026 08:50:37 GMT",
            "Fri, 06 Nov 0000 08:50:37 GMT",
            "Mon, 06 Nov 2026 08:50:37 GMT",
            "Fri, 06 Nov 2026 24:50:37 GMT",
            "Fri, 06 Nov 2026 08:50:60 GMT",
            "Fri, 31 Dec 9999 23:59:60 GMT",
            "Fri, 06 Nov 2026 08:50 GMT",
            "Fri, 06 Nov 2026 08:50:37 +0060",
            "Fri, 06 Nov 2026 08:50:37",
            "Fri, 06 Nov 2026 08:50:37 GMT later",
            "Fri, 06 Nov 2026 08:50:37 GMT, Fri, 06 Nov 2026 09:50:37 GMT",
            "6 November 2026",
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.seconds(text))

    def test_a_year_of_two_digits_is_at_most_50_years_ahead(self):
        self.assertGreater(self.seconds("Wednesday, 06-Nov-69 08:49:37 GMT") or 0, 10**9)
        self.assertEqual(0, self.seconds("Sunday, 06-Nov-94 08:49:37 GMT"))

    def test_a_leap_second_is_the_next_minute(self):
        self.assertEqual(
            self.seconds("Fri, 01 Jan 2027 00:00:00 GMT"),
            self.seconds("Thu, 31 Dec 2026 23:59:60 GMT"),
        )

    def test_a_date_is_rounded_up_to_whole_seconds(self):
        moment = NOW + timedelta(seconds=30)
        text = f"{moment:%a, %d %b %Y %H:%M:%S} GMT"
        for before, expected in ((timedelta(0), 30), (timedelta(microseconds=1), 31), (timedelta(seconds=-31), 0)):
            with self.subTest(before=before):
                self.assertEqual(expected, http_quota.asked_seconds(text, NOW - before))

    def test_a_clock_that_is_ahead_does_not_make_the_wait_shorter(self):
        until = "Fri, 06 Nov 2026 08:45:00 GMT"
        self.assertEqual(0, self.seconds(until))
        self.assertEqual(60, self.seconds(until, "Fri, 06 Nov 2026 08:44:00 GMT"))
        self.assertEqual(83, self.seconds("Fri, 06 Nov 2026 08:51:00 GMT", "Fri, 06 Nov 2026 08:50:50 GMT"))
        self.assertEqual(0, self.seconds(until, "yesterday"))
        self.assertEqual(5, self.seconds("5", "Fri, 06 Nov 2026 08:44:00 GMT"))

    def test_the_wait_is_said_in_a_unit_that_a_person_reads(self):
        for wait, expected in {
            45: "45 s",
            119: "119 s",
            120: "120 s (about 2 minutes)",
            601: "601 s (about 11 minutes)",
            7200: "7200 s (about 2 hours)",
            172800: "172800 s (about 2 days)",
            400 * 86400: "more than a year",
            10**18: "more than a year",
        }.items():
            with self.subTest(wait=wait):
                self.assertEqual(expected, http_quota.wait_text(wait))


class SearchTests(unittest.TestCase):
    """`get_json`: a short pause is respected and the source is asked again; a long one ends the command."""

    def ask(self, *steps):
        """Return `(answer or refusal text, requests, pauses)`."""
        opener = ScriptedOpener(*steps)
        with patch.object(http, "_opener", return_value=opener), patch.object(http.time, "sleep") as sleep:
            try:
                answer = http.get_json("https://api.example.org/v1/search")
            except ProviderError as error:
                answer = str(error)
        return answer, opener.calls, [call.args[0] for call in sleep.call_args_list]

    def test_a_source_that_is_not_available_waits_as_long_as_it_asks(self):
        for code in (500, 502, 503, 504):
            with self.subTest(code=code):
                found = self.ask(refusal(code, retry_after="30"), FakeResponse(b'{"ok": 1}'))
                self.assertEqual(({"ok": 1}, 2, [30]), found)

    def test_the_usual_pause_is_the_shortest_one(self):
        steps = (refusal(503, retry_after="0"), refusal(503, retry_after="0"), FakeResponse(b"{}"))
        self.assertEqual(({}, 3, [0.5, 1.0]), self.ask(*steps))

    def test_without_a_pause_asked_for_nothing_changes(self):
        self.assertEqual(({}, 3, [0.5, 1.0]), self.ask(refusal(503), refusal(503), FakeResponse(b"{}")))
        text, requests, pauses = self.ask(*(refusal(503, body=b"busy") for _ in range(3)))
        self.assertEqual(("The source returned HTTP 503: busy", 3, [0.5, 1.0]), (text, requests, pauses))

    def test_a_long_pause_ends_the_command_and_says_how_long(self):
        for code, start in ((429, "Quota reached (HTTP 429)"), (503, "The source is not available now (HTTP 503)")):
            with self.subTest(code=code):
                text, requests, pauses = self.ask(refusal(code, retry_after="600"))
                self.assertEqual((1, []), (requests, pauses))
                self.assertEqual(
                    f"{start}; the source asks you to wait 600 s (about 10 minutes) before you try again", text
                )

    def test_the_pauses_of_one_request_add_up_to_60_seconds_at_most(self):
        text, requests, pauses = self.ask(refusal(503, retry_after="40"), refusal(503, retry_after="40"))
        self.assertEqual((2, [40]), (requests, pauses))
        self.assertIn("wait 40 s before you try again", text)

    def test_a_pause_that_cannot_be_read_is_not_taken_for_no_pause(self):
        for value in ("\u00b2", "Fri, 31 Feb 2026 08:49:37 GMT", "soon"):
            for code in (429, 503):
                with self.subTest(value=value, code=code):
                    text, requests, pauses = self.ask(refusal(code, retry_after=value))
                    self.assertEqual((1, []), (requests, pauses))
                    self.assertRegex(text, rf"^[^;]+\(HTTP {code}\); (wait for the source's limit|try again later)")

    def test_a_number_that_is_too_long_ends_in_a_sentence(self):
        text, requests, _pauses = self.ask(refusal(429, retry_after="9" * 5000))
        self.assertEqual(1, requests)
        self.assertIn("wait more than a year before you try again", text)

    def test_nobody_waits_when_no_attempt_is_left(self):
        text, requests, pauses = self.ask(refusal(500), refusal(500), refusal(429, retry_after="9"))
        self.assertEqual((3, [0.5, 1.0]), (requests, pauses))
        self.assertIn("Quota reached (HTTP 429); the source asks you to wait 9 s", text)

    def test_a_limit_is_waited_for_once(self):
        for second in (refusal(429, retry_after="0"), refusal(429, retry_after="3"), refusal(503, retry_after="3")):
            with self.subTest(second=second.code):
                _text, requests, pauses = self.ask(refusal(429, retry_after="0"), second)
                self.assertEqual((2, [0]), (requests, pauses))

    def test_the_date_of_the_answer_corrects_a_clock_that_is_ahead(self):
        until = refusal(503, retry_after="Wed, 21 Oct 2015 07:28:20 GMT", date="Wed, 21 Oct 2015 07:28:00 GMT")
        self.assertEqual(({}, 2, [20]), self.ask(until, FakeResponse(b"{}")))


class DownloadTests(unittest.TestCase):
    """`download`: one request, and the refusal says how long to wait, without the error page of the source."""

    START = "The source returned HTTP {} for the media download"

    def refused(self, error, **kwargs):
        opener = ScriptedOpener(error)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", return_value=opener),
            patch.object(http.time, "sleep", side_effect=AssertionError("a download does not wait")),
            self.assertRaises(ProviderError) as caught,
        ):
            http.download("https://media.example.org/photo.jpg", Path(tmp) / "photo.jpg", **kwargs)
        self.assertEqual(1, opener.calls)
        return str(caught.exception)

    def test_the_refusal_says_how_long_the_source_asks_for(self):
        for code in (429, 503):
            for kwargs in ({}, {"headers": {"X-Key": "value"}}):
                with self.subTest(code=code, kwargs=kwargs):
                    text = self.refused(refusal(code, retry_after="600"), **kwargs)
                    wait = ": it asks you to wait 600 s (about 10 minutes) before you try again"
                    self.assertEqual(self.START.format(code) + wait, text)

    def test_a_limit_without_a_time_says_so(self):
        for error in (refusal(429), refusal(429, retry_after="soon"), refusal(503, retry_after="\u00b2")):
            with self.subTest(code=error.code):
                text = self.refused(error)
                self.assertTrue(text.startswith(self.START.format(error.code)), text)
                self.assertIn("does not say for how long. Wait a few minutes", text)
                self.assertNotIn("html", text)

    def test_the_other_refusals_are_as_they_were(self):
        self.assertEqual(self.START.format(404) + ": gone", self.refused(refusal(404, body=b"gone")))
        self.assertEqual(self.START.format(503) + ": busy", self.refused(refusal(503, body=b"busy")))


class PageTests(unittest.TestCase):
    def refused(self, error):
        opener = ScriptedOpener(error)
        with (
            patch.object(web_text.urllib.request, "build_opener", return_value=opener),
            patch.object(web_text, "_network_url"),
            self.assertRaises(ProviderError) as caught,
        ):
            web_text.get_text("https://www.example.org/post", 1024)
        self.assertEqual(1, opener.calls)
        return str(caught.exception)

    def test_a_page_that_asks_for_a_pause_says_how_long(self):
        text = self.refused(refusal(429, retry_after="120"))
        self.assertEqual(
            "The page answered HTTP 429 and asks you to wait 120 s (about 2 minutes) before you try again", text
        )
        for error in (refusal(429), refusal(503, retry_after="soon"), refusal(403)):
            with self.subTest(code=error.code):
                self.assertEqual(f"The page answered HTTP {error.code}", self.refused(error))


if __name__ == "__main__":
    unittest.main()
