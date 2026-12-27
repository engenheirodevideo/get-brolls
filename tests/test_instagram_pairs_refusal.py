"""instagram_pairs: a rate limit waits, an expired URL is recaptured, a refusal stops the batch (no network)."""

import contextlib
import errno
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import instagram_pairs as ig
from getbrolls import instagram_queue, queue
from getbrolls.runtime import project_lock

PUBLIC_DNS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
NOW = 1_800_000_000  # 2027-01-15, just a fixed instant for the clock of the test
PAST_OE = f"{NOW - 3600:x}"
FUTURE_OE = f"{NOW + 3600:x}"
CDN = "https://scontent.cdninstagram.com/v/t50/video.mp4"
REFUSED_AT = 2


def signed(oe):
    return f"{CDN}?_nc_ht=scontent.cdninstagram.com&oh=00_abc&oe={oe}" if oe else f"{CDN}?oh=00_abc"


def write_pairs(configs, stems, url=CDN):
    configs.mkdir(parents=True, exist_ok=True)
    for stem in stems:
        (configs / f"{stem}_video.conf").write_text(f'url = "{url}"\n', encoding="utf-8")
        (configs / f"{stem}_audio.conf").write_text(f'url = "{url}"\n', encoding="utf-8")


def curl_failure(status, commands=None):
    def fail(cmd, **_kwargs):
        if commands is not None:
            commands.append(cmd)
        raise subprocess.CalledProcessError(
            22, cmd, stderr=f"curl: (22) The requested URL returned error: {status}".encode()
        )

    return fail


def batch_args(root, *extra):
    return [
        "--config-dir",
        str(root / "configs"),
        "--output-dir",
        str(root / "out"),
        "--parts-dir",
        str(root / "parts"),
        "--config-output-root",
        str(root),
        "--layout",
        "flat",
        "--summary-json",
        str(root / "work/summary.json"),
        "--project",
        str(root),
        "--pace",
        "0",
        *extra,
    ]


def download(conf, root):
    return ig.download_or_reuse(
        cfg_path=conf,
        part_path=root / "p.mp4",
        config_output_root=root,
        force_download=False,
        prefer_config_output=False,
    )


class SignedUrlExpiryTests(unittest.TestCase):
    def test_only_an_oe_well_in_the_past_is_expired(self):
        self.assertTrue(ig.signed_url_expired(signed(PAST_OE), now=NOW))
        self.assertFalse(ig.signed_url_expired(signed(FUTURE_OE), now=NOW))
        self.assertFalse(ig.signed_url_expired(signed(f"{NOW:x}"), now=NOW), "at the exact instant it is still valid")

    def test_the_clock_skew_margin_sends_the_ambiguous_cases_to_the_refusal(self):
        margin = ig.OE_SKEW_S
        self.assertEqual(300, margin)
        self.assertFalse(ig.signed_url_expired(signed(f"{NOW - margin + 1:x}"), now=NOW), "expired 299 s ago: refusal")
        self.assertFalse(ig.signed_url_expired(signed(f"{NOW - margin:x}"), now=NOW), "expired 300 s ago: refusal")
        self.assertTrue(ig.signed_url_expired(signed(f"{NOW - margin - 1:x}"), now=NOW), "expired 301 s ago: expired")

    def test_a_zero_oe_is_treated_as_absent(self):
        for oe in ("0", "00", "0000000000000000"):
            with self.subTest(oe=oe):
                self.assertFalse(ig.signed_url_expired(signed(oe), now=NOW))

    def test_no_oe_or_an_unreadable_one_is_not_a_confirmation(self):
        for url in (signed(None), signed("zzzz"), signed(""), f"{CDN}?oe=", f"{CDN}?oe=0x", "not a url", ""):
            with self.subTest(url=url):
                self.assertFalse(ig.signed_url_expired(url, now=NOW))

    def test_oe_is_read_from_the_query_only(self):
        self.assertFalse(ig.signed_url_expired(f"{CDN}/oe={PAST_OE}/video.mp4", now=NOW))
        self.assertFalse(ig.signed_url_expired(f"{CDN}#oe={PAST_OE}", now=NOW))

    def test_a_repeated_oe_is_ambiguous_and_never_counts_as_expired(self):
        self.assertFalse(ig.signed_url_expired(f"{CDN}?oe={PAST_OE}&oe={FUTURE_OE}", now=NOW))


class DownloadClassificationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(socket, "getaddrinfo", return_value=PUBLIC_DNS))
        self.enterContext(patch.object(time, "time", return_value=NOW))
        self.root = Path(tempfile.mkdtemp(prefix="gb-igrefusal-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def conf(self, url):
        path = self.root / "v.conf"
        path.write_text(f'url = "{url}"\n', encoding="utf-8")
        return path

    def fails(self, url, status):
        with (
            patch.object(subprocess, "run", side_effect=curl_failure(status)),
            self.assertRaises(ig.CollectError) as caught,
        ):
            download(self.conf(url), self.root)
        return caught.exception

    def test_a_429_is_a_rate_limit_with_the_cooldown_and_the_old_wording(self):
        error = self.fails(signed(FUTURE_OE), 429)
        self.assertTrue(error.cooldown)
        self.assertFalse(error.refused)
        self.assertEqual("429", error.http_status)
        self.assertIn("HTTP 429", error.message)
        self.assertIn("wait for the cooldown", error.message)
        self.assertNotIn("recapture", error.message, "a rate limit does not ask for a new URL")

    def test_a_403_with_oe_in_the_past_is_expired_and_recaptured_by_the_same_route(self):
        error = self.fails(signed(PAST_OE), 403)
        self.assertFalse(error.cooldown)
        self.assertFalse(error.refused)
        self.assertIn("Signed URL expired", error.message)
        self.assertIn("recapture it by the same authorized route", error.message)

    def test_the_expired_message_never_carries_the_url_or_a_status_the_queue_would_read_as_a_refusal(self):
        error = self.fails(signed(PAST_OE), 403)
        self.assertNotIn("cdninstagram", error.message)
        self.assertNotIn("oe=", error.message)
        self.assertNotIn("403", error.message)
        self.assertIsNone(queue.failure_kind(error.message))

    def test_a_403_with_oe_in_the_future_or_absent_is_a_refusal_not_a_wait(self):
        for url in (signed(FUTURE_OE), signed(None), signed("zzzz")):
            with self.subTest(url=url):
                error = self.fails(url, 403)
                self.assertTrue(error.refused)
                self.assertFalse(error.cooldown)
                self.assertEqual("403", error.http_status)
                self.assertIn("HTTP 403", error.message)
                self.assertIn("stop the batch", error.message)
                self.assertIn("find the cause", error.message)
                self.assertNotIn("cooldown", error.message)
                self.assertNotIn("wait for", error.message)
                self.assertNotIn("cdninstagram", error.message)

    def test_a_401_is_a_refusal_too(self):
        error = self.fails(signed(FUTURE_OE), 401)
        self.assertTrue(error.refused)
        self.assertFalse(error.cooldown)
        self.assertEqual("401", error.http_status)

    def test_the_refusal_reason_is_read_as_a_refusal_by_the_queue(self):
        self.assertEqual("access_refused", queue.failure_kind(self.fails(signed(None), 403).message))

    def test_other_statuses_stay_plain_failures(self):
        for status in (404, 410, 500):
            with self.subTest(status=status):
                error = self.fails(signed(PAST_OE), status)
                self.assertFalse(error.cooldown)
                self.assertFalse(error.refused)
                self.assertIn("curl failed for the config", error.message)


class BatchStopTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ig, "ensure_tool"))
        self.enterContext(patch.object(time, "sleep"))
        self.enterContext(patch.object(time, "time", return_value=NOW))
        self.enterContext(patch.object(socket, "getaddrinfo", return_value=PUBLIC_DNS))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.root = Path(tempfile.mkdtemp(prefix="gb-igrefusal-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        write_pairs(self.root / "configs", ["01_A", "02_B", "03_C"], url=CDN)
        state = queue.empty_state()
        queue.add(
            state,
            "instagram",
            ["https://www.instagram.com/reel/ABC123xyz/", "https://www.instagram.com/reel/DEF456uvw/"],
        )
        queue.claim_next(state)  # the item that the collector is processing
        queue.save(queue.queue_path(self.root), state)

    def run_batch(self, failing, *extra):
        commands = []
        with patch.object(subprocess, "run", side_effect=failing(commands)):
            code = ig.main(batch_args(self.root, *extra))
        summary = json.loads((self.root / "work/summary.json").read_text(encoding="utf-8"))
        return code, commands, summary

    def assert_ends_through_the_abort_path(self, *extra):
        code, commands, summary = self.run_batch(lambda c: curl_failure(403, c), *extra)
        self.assertEqual(1, code)
        self.assertEqual(1, len(commands), "after the refusal no other request goes out")
        self.assertEqual(["failed", "skipped", "skipped"], [r["status"] for r in summary["results"]])
        self.assertEqual(["aborted", "aborted"], [r["reason"] for r in summary["results"][1:]])
        self.assertIn("HTTP 403", summary["results"][0]["reason"])
        self.assertIsNone(summary["stopped_by"])
        self.assertIn("-- batch stopped", self.err.getvalue())

    def test_a_refusal_ends_the_batch_even_with_continue_on_error(self):
        self.assert_ends_through_the_abort_path("--continue-on-error")

    def test_a_refusal_ends_the_batch_through_the_abort_path(self):
        self.assert_ends_through_the_abort_path()

    def test_a_refusal_records_the_stop_in_the_queue_without_a_cooldown(self):
        self.run_batch(lambda c: curl_failure(403, c), "--continue-on-error")
        saved = queue.load(queue.queue_path(self.root))
        state = saved["providers"]["instagram"]
        self.assertIsNone(state["cooldown_until"])
        self.assertEqual(0, state["cooldown_strikes"])
        self.assertEqual("http_403", state["stopped"]["class"])
        self.assertEqual("failed", saved["items"][0]["status"])
        self.assertIn("stop recorded", self.err.getvalue())
        self.assertNotIn("cooldown recorded", self.err.getvalue())
        with self.assertRaises(ValueError):
            queue.claim_next(saved)

    def test_a_429_still_stops_with_the_cooldown_and_no_stop(self):
        code, commands, summary = self.run_batch(lambda c: curl_failure(429, c), "--continue-on-error")
        self.assertEqual(1, code)
        self.assertEqual(1, len(commands))
        self.assertEqual("cooldown", summary["stopped_by"])
        self.assertEqual(["cooldown", "cooldown"], [r["reason"] for r in summary["results"][1:]])
        state = queue.load(queue.queue_path(self.root))["providers"]["instagram"]
        self.assertTrue(state["cooldown_until"])
        self.assertNotIn("stopped", state)

    def test_an_expired_url_stops_at_the_first_item_so_no_request_goes_out_per_item(self):
        write_pairs(self.root / "configs", ["01_A", "02_B", "03_C"], url=signed(PAST_OE))
        code, commands, summary = self.run_batch(lambda c: curl_failure(403, c), "--continue-on-error")
        self.assertEqual(1, code)
        self.assertEqual(1, len(commands), "URLs captured together expire together: one request, not one per item")
        self.assertEqual(["failed", "skipped", "skipped"], [r["status"] for r in summary["results"]])
        self.assertIn("recapture it by the same authorized route", summary["results"][0]["reason"])
        self.assertEqual(["recapture", "recapture"], [r["reason"] for r in summary["results"][1:]])
        self.assertEqual("recapture", summary["stopped_by"])
        state = queue.load(queue.queue_path(self.root))["providers"].get("instagram", {})
        self.assertFalse(state.get("cooldown_until"))
        self.assertNotIn("stopped", state, "expired is not a refusal: the queue does not stop")

    def test_an_expired_url_without_continue_on_error_ends_like_any_failure(self):
        write_pairs(self.root / "configs", ["01_A", "02_B", "03_C"], url=signed(PAST_OE))
        code, commands, summary = self.run_batch(lambda c: curl_failure(403, c))
        self.assertEqual(1, code)
        self.assertEqual(1, len(commands))
        self.assertEqual(["aborted", "aborted"], [r["reason"] for r in summary["results"][1:]])

    def test_a_stopped_queue_blocks_the_collector_before_any_request(self):
        queue.record_refusal(self.root, "instagram", "The CDN refused with HTTP 403", reason_class="http_403")
        for extra in ((), ("--continue-on-error",)):
            with self.subTest(extra=extra):
                self.err.truncate(0)
                self.err.seek(0)
                code, commands, summary = self.run_batch(lambda c: curl_failure(200, c), *extra)
                self.assertEqual(1, code)
                self.assertEqual([], commands, "no request goes out while the queue is stopped")
                self.assertEqual(["skipped"] * 3, [r["status"] for r in summary["results"]])
                self.assertEqual(["aborted"] * 3, [r["reason"] for r in summary["results"]])
                self.assertIn("-- batch stopped: the instagram queue stopped at", self.err.getvalue())
                self.assertIn("waiting does not allow it to resume", self.err.getvalue())

    def test_the_collector_runs_again_after_a_person_resumes_the_queue(self):
        queue.record_refusal(self.root, "instagram", "The CDN refused with HTTP 403", reason_class="http_403")
        path = queue.queue_path(self.root)
        data = queue.load(path)
        queue.resume(
            data,
            "instagram",
            by="reviewer",
            statement="I signed in again",
            expect=data["providers"]["instagram"]["stopped"]["at"],
        )
        queue.save(path, data)
        _code, commands, _summary = self.run_batch(lambda c: curl_failure(429, c), "--continue-on-error")
        self.assertEqual(1, len(commands), "the resumed queue lets the batch send requests again")

    def test_an_unreadable_queue_also_blocks_the_collector(self):
        queue.queue_path(self.root).write_text("{ not json", encoding="utf-8")
        code, commands, _summary = self.run_batch(lambda c: curl_failure(200, c))
        self.assertEqual(1, code)
        self.assertEqual([], commands)
        self.assertIn("the project queue is not readable", self.err.getvalue())

    def test_a_collector_run_without_a_project_is_outside_the_stop(self):
        args = batch_args(self.root)
        index = args.index("--project")
        del args[index : index + 2]
        commands = []
        with patch.object(subprocess, "run", side_effect=curl_failure(429, commands)):
            self.assertEqual(1, ig.main(args))
        self.assertEqual(1, len(commands))

    def test_without_a_project_the_refusal_still_ends_the_batch_and_warns(self):
        args = batch_args(self.root)
        index = args.index("--project")
        del args[index : index + 2]
        with patch.object(subprocess, "run", side_effect=curl_failure(403)):
            self.assertEqual(1, ig.main(args))
        self.assertIn("stop not recorded (no --project given", self.err.getvalue())

    def test_a_queue_that_cannot_record_the_stop_warns_and_the_batch_still_ends(self):
        with patch("getbrolls.queue.record_refusal", side_effect=ValueError("bad queue")):
            code, commands, _summary = self.run_batch(lambda c: curl_failure(403, c))
        self.assertEqual(1, code)
        self.assertEqual(1, len(commands))
        self.assertIn("stop not recorded (bad queue)", self.err.getvalue())

    def test_a_project_without_a_queue_json_warns(self):
        (self.root / "work" / "queue.json").unlink()
        self.run_batch(lambda c: curl_failure(403, c))
        self.assertIn("stop not recorded (no work/queue.json", self.err.getvalue())


class CollectorQueueTests(unittest.TestCase):
    """The collector against `work/queue.json`: pacing of curl, the lock, the stop and cooldown re-reads."""

    def setUp(self):
        self.enterContext(patch.object(ig, "ensure_tool"))
        self.enterContext(patch.object(time, "sleep"))
        self.enterContext(patch.object(time, "time", return_value=NOW))
        self.enterContext(patch.object(socket, "getaddrinfo", return_value=PUBLIC_DNS))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.root = Path(tempfile.mkdtemp(prefix="gb-igqueue-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        write_pairs(self.root / "configs", ["01_A", "02_B", "03_C"], url=CDN)
        state = queue.empty_state()
        queue.add(state, "instagram", ["https://www.instagram.com/reel/ABC123xyz/"])
        queue.claim_next(state)
        queue.save(queue.queue_path(self.root), state)

    def summary(self):
        return json.loads((self.root / "work/summary.json").read_text(encoding="utf-8"))

    def run_main(self, collect, *extra):
        with patch.object(ig, "_collect_one", side_effect=collect):
            code = ig.main(batch_args(self.root, *extra))
        return code, self.summary()

    @staticmethod
    def done(stem):
        return {"stem": stem, "output": f"{stem}.mp4"}

    def test_curl_never_retries_so_a_429_costs_one_hit_per_item(self):
        commands = []
        with patch.object(subprocess, "run", side_effect=curl_failure(429, commands)):
            ig.main(batch_args(self.root, "--continue-on-error"))
        self.assertEqual(1, len(commands))
        self.assertNotIn("--retry", commands[0])
        self.assertNotIn("--retry-all-errors", commands[0])

    def test_a_refusal_on_a_later_item_stops_the_rest_and_is_recorded(self):
        calls = []

        def collect(stem, *_rest):
            calls.append(stem)
            if len(calls) == REFUSED_AT:
                error = ig.CollectError("The CDN refused the config with HTTP 403", refused=True)
                error.http_status = "403"
                raise error
            return self.done(stem)

        code, summary = self.run_main(lambda *a, **_k: collect(*a), "--continue-on-error")
        self.assertEqual(1, code)
        self.assertEqual(["01_A", "02_B"], calls, "item 3 is never requested")
        self.assertEqual(["done", "failed", "skipped"], [r["status"] for r in summary["results"]])
        self.assertEqual("aborted", summary["results"][2]["reason"])
        stopped = queue.load(queue.queue_path(self.root))["providers"]["instagram"]["stopped"]
        self.assertEqual("http_403", stopped["class"])

    def test_a_refusal_that_could_not_take_the_project_lock_fails_the_batch_and_says_so(self):
        def refuse(*_a, **_k):
            error = ig.CollectError("The CDN refused the config with HTTP 403", refused=True)
            error.http_status = "403"
            raise error

        with (
            patch.object(instagram_queue, "RECORD_LOCK_WAIT_S", 0.05),
            project_lock(self.root),
        ):
            code, summary = self.run_main(refuse)
        self.assertEqual(1, code)
        self.assertIs(True, summary["refusal_not_recorded"])
        self.assertNotIn("stopped", queue.load(queue.queue_path(self.root))["providers"].get("instagram", {}))
        self.assertIn("was NOT recorded", self.err.getvalue())

    def test_a_rate_limit_that_could_not_take_the_project_lock_says_so_too(self):
        def limited(*_a, **_k):
            error = ig.CollectError("The CDN limited the pace with HTTP 429", cooldown=True)
            error.http_status = "429"
            raise error

        with patch.object(instagram_queue, "RECORD_LOCK_WAIT_S", 0.05), project_lock(self.root):
            code, summary = self.run_main(limited, "--continue-on-error")
        self.assertEqual(1, code)
        self.assertIs(True, summary["refusal_not_recorded"])

    def _disk_full(self):
        return OSError(errno.ENOSPC, "No space left on device", str(self.root / "work" / "queue.json"))

    def assert_unrecorded_without_machine_detail(self, code, summary):
        self.assertEqual(1, code)
        self.assertIs(True, summary["refusal_not_recorded"])
        # Only the lines about the record: the `== stem -> output ==` progress line shows the output path on purpose.
        err = "\n".join(line for line in self.err.getvalue().splitlines() if "recorded" in line)
        self.assertIn("was NOT recorded", err)
        self.assertIn("record it by hand", err)
        self.assertNotIn("[Errno", err)
        self.assertNotIn(str(self.root), err)
        self.assertNotIn("Traceback", err)

    def test_a_refusal_that_could_not_be_written_to_disk_fails_the_batch_and_says_so(self):
        def refuse(*_a, **_k):
            error = ig.CollectError("The CDN refused the config with HTTP 403", refused=True)
            error.http_status = "403"
            raise error

        with patch("getbrolls.queue.record_refusal", side_effect=self._disk_full()):
            code, summary = self.run_main(refuse)
        self.assert_unrecorded_without_machine_detail(code, summary)
        self.assertNotIn("stopped", queue.load(queue.queue_path(self.root))["providers"].get("instagram", {}))

    def test_a_rate_limit_that_could_not_be_written_to_disk_fails_the_batch_and_says_so(self):
        def limited(*_a, **_k):
            error = ig.CollectError("The CDN limited the pace with HTTP 429", cooldown=True)
            error.http_status = "429"
            raise error

        with patch("getbrolls.queue.record_cooldown", side_effect=self._disk_full()):
            code, summary = self.run_main(limited, "--continue-on-error")
        self.assert_unrecorded_without_machine_detail(code, summary)
        instagram = queue.load(queue.queue_path(self.root))["providers"].get("instagram", {})
        self.assertFalse(instagram.get("cooldown_until"))

    def test_a_lock_that_cannot_be_opened_counts_as_not_recorded(self):
        def refuse(*_a, **_k):
            raise ig.CollectError("The CDN refused the config with HTTP 403", refused=True)

        with patch(
            "getbrolls.runtime.project_lock", side_effect=PermissionError(errno.EACCES, "denied", str(self.root))
        ):
            code, summary = self.run_main(refuse)
        self.assert_unrecorded_without_machine_detail(code, summary)

    def test_the_flag_is_false_when_the_stop_was_recorded(self):
        def refuse(*_a, **_k):
            raise ig.CollectError("The CDN refused the config with HTTP 403", refused=True)

        code, summary = self.run_main(refuse)
        self.assertEqual(1, code)
        self.assertIs(False, summary["refusal_not_recorded"])
        self.assertIn("stopped", queue.load(queue.queue_path(self.root))["providers"]["instagram"])

    def test_a_short_wait_for_the_lock_still_records_the_stop(self):

        holder = threading.Event()

        def hold():
            with project_lock(self.root):
                holder.set()
                time.sleep(0.2)

        def refuse(*_a, **_k):
            raise ig.CollectError("The CDN refused the config with HTTP 403", refused=True)

        thread = threading.Thread(target=hold)
        thread.start()
        holder.wait(5)
        try:
            code, summary = self.run_main(refuse)
        finally:
            thread.join()
        self.assertEqual(1, code)
        self.assertIs(False, summary["refusal_not_recorded"])
        self.assertIn("stopped", queue.load(queue.queue_path(self.root))["providers"]["instagram"])

    def test_a_stop_written_by_another_process_mid_batch_is_honoured(self):
        calls = []

        def collect(stem, *_rest):
            calls.append(stem)
            if len(calls) == 1:  # "another process" stops the queue while item 1 runs
                queue.record_refusal(self.root, "instagram", "HTTP 403", reason_class="http_403")
            return self.done(stem)

        code, summary = self.run_main(lambda *a, **_k: collect(*a), "--continue-on-error")
        self.assertEqual(1, code)
        self.assertEqual(["01_A"], calls, "no request goes out after the stop")
        self.assertEqual(["done", "skipped", "skipped"], [r["status"] for r in summary["results"]])
        self.assertEqual(["aborted", "aborted"], [r["reason"] for r in summary["results"][1:]])
        self.assertIn("the instagram queue stopped", self.err.getvalue())

    def test_a_cooldown_written_by_another_process_mid_batch_is_honoured(self):
        calls = []

        def collect(stem, *_rest):
            calls.append(stem)
            if len(calls) == 1:
                queue.record_cooldown(self.root, "instagram", "HTTP 429")
            return self.done(stem)

        code, summary = self.run_main(lambda *a, **_k: collect(*a))
        self.assertEqual(1, code)
        self.assertEqual(["01_A"], calls)
        self.assertEqual("cooldown", summary["stopped_by"])
        self.assertEqual(["cooldown", "cooldown"], [r["reason"] for r in summary["results"][1:]])

    def test_an_active_cooldown_in_the_queue_blocks_the_collector_before_any_request(self):
        queue.record_cooldown(self.root, "instagram", "HTTP 429")
        commands = []
        with patch.object(subprocess, "run", side_effect=curl_failure(200, commands)):
            code = ig.main(batch_args(self.root))
        self.assertEqual(1, code)
        self.assertEqual([], commands)
        summary = self.summary()
        self.assertEqual(["skipped"] * 3, [r["status"] for r in summary["results"]])
        self.assertEqual(["cooldown"] * 3, [r["reason"] for r in summary["results"]])
        self.assertEqual("cooldown", summary["stopped_by"])
        self.assertIn("cooldown", self.err.getvalue())

    def test_an_expired_cooldown_lets_the_collector_run(self):
        path = queue.queue_path(self.root)
        data = queue.load(path)
        data["providers"]["instagram"]["cooldown_until"] = "2000-01-01T00:00:00+00:00"
        queue.save(path, data)
        calls = []
        code, _summary = self.run_main(lambda stem, *_r: calls.append(stem) or self.done(stem))
        self.assertEqual(0, code)
        self.assertEqual(["01_A", "02_B", "03_C"], calls)


class FailClosedImportTests(unittest.TestCase):
    """`refuse_when_stopped` with `--project`: a missing queue module refuses like an unreadable queue."""

    def setUp(self):
        self.enterContext(patch.object(ig, "ensure_tool"))
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.root = Path(tempfile.mkdtemp(prefix="gb-igimport-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        write_pairs(self.root / "configs", ["01_A"], url=CDN)

    def args(self, *extra):
        return ig.build_parser().parse_args(batch_args(self.root, *extra))

    def test_an_import_error_with_a_project_refuses_the_batch(self):
        pairs = [("01_A", self.root / "v", self.root / "a")]
        with patch.dict(sys.modules, {"getbrolls.queue": None}), self.assertRaises(ig.CollectError):
            ig.refuse_when_stopped(pairs, self.args())
        summary = json.loads((self.root / "work/summary.json").read_text(encoding="utf-8"))
        self.assertEqual(["skipped"], [r["status"] for r in summary["results"]])
        self.assertIn("the queue was not read", self.err.getvalue())

    def test_the_collector_sends_no_request_when_the_queue_module_is_missing(self):
        commands = []
        with (
            patch.dict(sys.modules, {"getbrolls.queue": None}),
            patch.object(subprocess, "run", side_effect=curl_failure(200, commands)),
        ):
            code = ig.main(batch_args(self.root))
        self.assertEqual(1, code)
        self.assertEqual([], commands)

    def test_without_a_project_there_is_no_queue_to_consult(self):
        args = self.args()
        args.project = None
        with patch.dict(sys.modules, {"getbrolls.queue": None}):
            ig.refuse_when_stopped([("01_A", self.root / "v", self.root / "a")], args)


if __name__ == "__main__":
    unittest.main()
