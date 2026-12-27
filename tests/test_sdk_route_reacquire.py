"""`fetch` route license already consumed and the cache lost: `fetch` refuses without
calling the route; only `fetch --reacquire` (a new license, with the person's ok) runs it again."""

import json
import shutil
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg
from test_sdk_route_fetch import FETCH_PLUGIN, FetchRouteCase

from getbrolls.runtime import OperationError

FIRST_CALL = "        target = workdir / TARGET\n"
RETURN = '        return RouteResult(target, "Standard License #42")\n'


def on_first_call(line, anchor=FIRST_CALL):
    """The `fetch` route that, on the 1st call, has already recorded the call and runs `line` before `anchor`."""
    code = FETCH_PLUGIN.replace(
        anchor,
        '        if len(Path(os.environ["DEMO_CALLS"]).read_text(encoding="utf-8").splitlines()) == 1:\n'
        f"            {line}\n" + anchor,
    )
    assert code != FETCH_PLUGIN
    return code


def failing_first_call(raise_line):
    """The `fetch` route that, on the 1st call, has already recorded the call and then raises `raise_line`."""
    return on_first_call(raise_line)


@skip_unless_ffmpeg
class ReacquireTests(FetchRouteCase):
    def test_lost_cache_refuses_and_reacquire_records_the_new_license(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        self.gb("fetch", "--candidate", ident)
        self.assertEqual(["demo:1"], self.calls_made())
        first = self.manifest_item(ident)["acquisition"]["route_consumed_at"]

        shutil.rmtree(self.project / ".getbrolls-sources")
        self.approve_range(ident, 1, 2)
        with self.assertRaises(OperationError) as caught:
            self.gb("fetch", "--candidate", ident)
        msg = str(caught.exception)
        self.assertIn("was already consumed at " + first, msg)
        self.assertIn("--reacquire", msg)
        self.assertEqual(["demo:1"], self.calls_made())  # the route did not run

        done = self.gb("fetch", "--candidate", ident, "--reacquire")
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1", "demo:1"], self.calls_made())
        stored = self.manifest_item(ident)["acquisition"]
        self.assertEqual(first, stored["route_consumed_at"])
        self.assertEqual(1, len(stored["route_reacquired_at"]))

    def test_cache_present_never_reruns_even_with_reacquire(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        self.gb("fetch", "--candidate", ident)
        self.approve_range(ident, 1, 2)
        self.gb("fetch", "--candidate", ident, "--reacquire")
        self.assertEqual(["demo:1"], self.calls_made())
        self.assertNotIn("route_reacquired_at", self.manifest_item(ident)["acquisition"])

    def test_interrupted_route_is_not_run_again_without_reacquire(self):
        """Ctrl+C after the route ran (license consumed) and before the file reached the cache."""
        self.enable(failing_first_call("raise KeyboardInterrupt"))
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        with self.assertRaises(OperationError) as interrupted:
            self.gb("fetch", "--candidate", ident)
        self.assertIn("interrupted", str(interrupted.exception))
        self.assertEqual(["demo:1"], self.calls_made())

        with self.assertRaises(OperationError) as caught:
            self.gb("fetch", "--candidate", ident)
        msg = str(caught.exception)
        started = self.manifest_item(ident)["acquisition"]["route_started_at"]
        # The file never reached the cache: the sentence does not say to restore the cache folder.
        self.assertIn(f"started at {started} and the file did not reach the project's private cache", msg)
        self.assertNotIn("Restore the project's", msg)
        self.assertIn("--reacquire", msg)
        self.assertEqual(["demo:1"], self.calls_made())  # the route did not run again

        done = self.gb("fetch", "--candidate", ident, "--reacquire")
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1", "demo:1"], self.calls_made())
        self.assertEqual(1, len(self.manifest_item(ident)["acquisition"]["route_reacquired_at"]))

    def assert_returned_route_is_not_run_again(self, code, refusal):
        """The route returned (the license was issued) and the core refused what it returned: the mark stays."""
        self.enable(code)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        with self.assertRaises(OperationError) as refused:
            self.gb("fetch", "--candidate", ident)
        self.assertIn(refusal, str(refused.exception))
        self.assertIn("route_started_at", self.manifest_item(ident)["acquisition"])

        with self.assertRaises(OperationError) as caught:
            self.gb("fetch", "--candidate", ident)
        self.assertIn("--reacquire", str(caught.exception))
        self.assertEqual(["demo:1"], self.calls_made())  # the retry does not pay for the route again

        done = self.gb("fetch", "--candidate", ident, "--reacquire")
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1", "demo:1"], self.calls_made())

    def test_a_route_that_returned_a_file_that_is_not_media_is_not_run_again(self):
        html = 'html = workdir / "error.html"; html.write_text("<p>error</p>"); return RouteResult(html, None)'
        self.assert_returned_route_is_not_run_again(on_first_call(html), "is not a video or an image")

    def test_a_route_that_returned_an_invalid_license_is_not_run_again(self):
        code = on_first_call('return RouteResult(target, "  ")', anchor=RETURN)
        self.assert_returned_route_is_not_run_again(code, "RouteResult.license")

    def test_a_route_that_reports_a_failure_runs_again_on_retry(self):
        """The route failed and said why (no file delivered): the next fetch may call it."""
        self.enable(failing_first_call('raise RuntimeError("out of service")'))
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        with self.assertRaises(OperationError):
            self.gb("fetch", "--candidate", ident)
        self.assertNotIn("route_started_at", self.manifest_item(ident)["acquisition"])
        done = self.gb("fetch", "--candidate", ident)
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1", "demo:1"], self.calls_made())
        self.assertNotIn("route_reacquired_at", self.manifest_item(ident)["acquisition"])

    def test_a_failed_route_leaves_the_state_uncommitted(self):
        """The mark and its undo do not change the page: the error does not say to run `review` for nothing."""
        self.enable(failing_first_call('raise RuntimeError("out of service")'))
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 1)
        events = self.project / "brolls" / "events.jsonl"
        before = len(events.read_text(encoding="utf-8").splitlines())
        with self.assertRaises(OperationError) as caught:
            self.gb("fetch", "--candidate", ident)
        payload = caught.exception.payload
        self.assertFalse(payload["state_committed"])
        self.assertIsNone(payload.get("hint"))
        # The journal records the mark and the undo under their own names, not as a search by the route.
        added = events.read_text(encoding="utf-8").splitlines()[before:]
        self.assertEqual(["fetch-route-start", "fetch-route-undo"], [json.loads(line)["operation"] for line in added])


if __name__ == "__main__":
    unittest.main()
