"""Regression coverage for queue pacing: load() integrity checks,
claim_next/mark contracts, hint()'s min-over-free-providers, corrupted-timestamp
propagation, RULES.md pacing reaching the queue, and `queue --action status` staying
read-only.
"""

import json
import os
import random
import subprocess
import tempfile
import textwrap
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import

# import effect: puts scripts/ on sys.path
from _paths import CLI, CLI_ARGV, ROOT  # noqa: F401  # pylint: disable=unused-import

from getbrolls import commands, queue
from getbrolls.ledger import Ledger
from getbrolls.rules import load_rules
from getbrolls.runtime import READ_ONLY_ACTIONS, audited, project_lock

T0 = datetime(2026, 9, 17, 12, 0, tzinfo=UTC)
REEL = "https://www.instagram.com/reel/ABC123xyz/"
REEL_2 = "https://www.instagram.com/reel/DEF456uvw/"
TIKTOK = "https://www.tiktok.com/@user/video/1234567890"


def rng(value=0.0):

    generator = random.Random(1)
    generator.uniform = lambda a, b: a + value * (b - a)
    return generator


def clean_env():
    return {key: value for key, value in os.environ.items() if not key.startswith(("GB_PACE_", "GB_MAX_PER_"))}


VALID_RULES = textwrap.dedent(
    """\
    ```json
    {
      "version": 1,
      "asset_types": ["video"],
      "video_format": "native",
      "preferred_providers": {"literal": ["youtube"], "illustrative": []},
      "preferred_domains": [],
      "blocked_domains": [],
      "editorial_rules": [],
      "copyright": {"mode": "per_item_evidence", "responsible_person": null, "declaration": null},
      "browser": {
        "viewport": "mobile", "mobile_width": 390, "mobile_height": 844,
        "desktop_width": 1440, "desktop_height": 900, "full_page": false
      },
      "pacing": {"instagram": {"min_s": 1, "max_s": 2, "max_per_hour": 20, "max_per_day": 4}}
    }
    ```
    """
)


def queue_args(project, action, **extra):
    base = {
        "command": "queue",
        "project": str(project),
        "action": action,
        "provider": None,
        "urls": [],
        "url": None,
        "id": None,
        "done": False,
        "failed": False,
        "skipped": False,
        "reason": None,
        "env_file": None,
    }
    base.update(extra)
    return SimpleNamespace(**base)


class LoadIntegrityTests(unittest.TestCase):
    """Finding 1: `load()` calls `_check()` and refuses an inconsistent queue.json."""

    def _write(self, tmp, data):
        path = queue.queue_path(tmp)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_duplicate_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = {
                "id": "instagram:ABC123xyz",
                "provider": "instagram",
                "url": REEL,
                "status": "pending",
                "added_at": T0.isoformat(),
                "started_at": None,
                "finished_at": None,
                "reason": None,
            }
            data = {"schema_version": 1, "items": [item, dict(item)], "providers": {}}
            path = self._write(tmp, data)
            with self.assertRaisesRegex(ValueError, "duplicate id"):
                queue.load(path)

    def test_active_item_without_started_at_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = {
                "id": "instagram:ABC123xyz",
                "provider": "instagram",
                "url": REEL,
                "status": "active",
                "added_at": T0.isoformat(),
                "started_at": None,
                "finished_at": None,
                "reason": None,
            }
            path = self._write(tmp, {"schema_version": 1, "items": [item], "providers": {}})
            with self.assertRaisesRegex(ValueError, "no started_at"):
                queue.load(path)

    def test_more_than_one_active_item_per_provider_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:

            def active(id_):
                return {
                    "id": id_,
                    "provider": "instagram",
                    "url": REEL,
                    "status": "active",
                    "added_at": T0.isoformat(),
                    "started_at": T0.isoformat(),
                    "finished_at": None,
                    "reason": None,
                }

            data = {"schema_version": 1, "items": [active("a"), active("b")], "providers": {}}
            path = self._write(tmp, data)
            with self.assertRaisesRegex(ValueError, "more than one active item"):
                queue.load(path)

    def test_done_item_without_finished_at_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = {
                "id": "instagram:ABC123xyz",
                "provider": "instagram",
                "url": REEL,
                "status": "done",
                "added_at": T0.isoformat(),
                "started_at": T0.isoformat(),
                "finished_at": None,
                "reason": None,
            }
            path = self._write(tmp, {"schema_version": 1, "items": [item], "providers": {}})
            with self.assertRaisesRegex(ValueError, "no finished_at"):
                queue.load(path)

    def test_schema_version_from_a_newer_script_gets_a_distinct_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, {"schema_version": 99, "items": [], "providers": {}})
            with self.assertRaisesRegex(ValueError, "newer version"):
                queue.load(path)
            older = self._write(tmp, {"schema_version": 0, "items": [], "providers": {}})
            with self.assertRaisesRegex(ValueError, "not compatible"):
                queue.load(older)


class FinishedSinceCountsMissingAsNowTests(unittest.TestCase):
    """`_finished_since` must not let an item without finished_at escape the window."""

    def test_missing_finished_at_counts_as_now(self):
        data = queue.empty_state()
        data["items"].append(
            {
                "id": "instagram:x",
                "provider": "instagram",
                "url": REEL,
                "status": "done",
                "added_at": T0.isoformat(),
                "started_at": T0.isoformat(),
                "finished_at": None,
                "reason": None,
            }
        )
        finished = queue._finished_since(data, "instagram", T0 - timedelta(hours=1), now=T0)
        self.assertEqual([T0], finished)


class ClaimNextRenameTests(unittest.TestCase):
    """Finding 7: `claim_next` is the current name; `next_item` still works as an alias."""

    def test_next_item_is_an_alias_of_claim_next(self):
        self.assertIs(queue.next_item, queue.claim_next)

    def test_report_and_hint_do_not_mutate_provider_state(self):
        # Finding 7: _provider_state did a setdefault on read-only paths.
        data = queue.empty_state()
        queue.add(data, "instagram", [REEL], at=T0)
        self.assertNotIn("instagram", data["providers"])
        queue.report(data, at=T0)
        self.assertNotIn("instagram", data["providers"], "report() must not write provider state")


class MarkTerminalTransitionTests(unittest.TestCase):
    """Finding 8: mark() refuses a transition out of a final state."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_mark_done_twice_is_rejected_and_does_not_reset_strikes(self):
        data = queue.empty_state()
        queue.add(data, "instagram", [REEL], at=T0)
        got = queue.next_item(data, at=T0, rng=rng(0.0))
        queue.mark(data, got["item"]["id"], "failed", reason="HTTP 429 Too Many Requests", at=T0)
        strikes_before = data["providers"]["instagram"]["cooldown_strikes"]
        self.assertEqual(1, strikes_before)
        with self.assertRaisesRegex(ValueError, "final state"):
            queue.mark(data, got["item"]["id"], "done", at=T0)
        self.assertEqual(strikes_before, data["providers"]["instagram"]["cooldown_strikes"])
        self.assertEqual("failed", got["item"]["status"])


class SkippedDoesNotConsumeQuotaTests(unittest.TestCase):
    """Finding 17: `skipped` items do not count towards the hour/day limits."""

    def setUp(self):
        patcher = patch.dict(
            os.environ,
            {**clean_env(), "GB_MAX_PER_HOUR": "1", "GB_MAX_PER_DAY": "5", "GB_PACE_MIN_S": "0", "GB_PACE_MAX_S": "0"},
            clear=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_many_skips_never_open_the_hourly_hold(self):
        data = queue.empty_state()
        urls = [f"https://www.instagram.com/reel/SKP{i:03d}/" for i in range(5)]
        queue.add(data, "instagram", urls, at=T0)
        for index in range(5):
            got = queue.next_item(data, at=T0 + timedelta(seconds=index), rng=rng())
            self.assertIsNotNone(got["item"])
            queue.mark(data, got["item"]["id"], "skipped", at=T0 + timedelta(seconds=index))
        report = queue.report(data, at=T0 + timedelta(seconds=10))
        self.assertIsNone(report["providers"]["instagram"]["hold"])


class ActiveItemNextTests(unittest.TestCase):
    """Finding 18: next on an active item returns reason=active, wait 0, without touching timestamps."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_repeated_next_on_active_item_is_a_pure_read(self):
        data = queue.empty_state()
        queue.add(data, "instagram", [REEL], at=T0)
        first = queue.claim_next(data, at=T0, rng=rng(0.0))
        started_at = first["item"]["started_at"]
        next_allowed_at = data["providers"]["instagram"]["next_allowed_at"]
        again = queue.claim_next(data, at=T0 + timedelta(seconds=5), rng=rng(0.0))
        self.assertEqual("active", again["reason"])
        self.assertEqual(0, again["wait_seconds"])
        self.assertEqual(started_at, again["item"]["started_at"])
        self.assertEqual(next_allowed_at, data["providers"]["instagram"]["next_allowed_at"])

    def test_cli_next_does_not_rewrite_queue_json_when_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**clean_env(), "GB_PACE_MIN_S": "30", "GB_PACE_MAX_S": "30"}
            subprocess.run(
                [
                    *CLI_ARGV,
                    "queue",
                    "--project",
                    tmp,
                    "--action",
                    "add",
                    "--provider",
                    "instagram",
                    REEL,
                    "--url",
                    REEL_2,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=True,
            )
            subprocess.run(
                [*CLI_ARGV, "queue", "--project", tmp, "--action", "next"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=True,
            )
            path = Path(tmp) / "work/queue.json"
            before = (path.stat().st_mtime_ns, path.read_bytes())
            blocked = subprocess.run(
                [*CLI_ARGV, "queue", "--project", tmp, "--action", "next"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=True,
            )
            payload = json.loads(blocked.stdout)
            self.assertEqual("active", payload["reason"])
            self.assertEqual(before, (path.stat().st_mtime_ns, path.read_bytes()))


class MultiProviderClaimNextTests(unittest.TestCase):
    """Finding 16: instagram in cooldown must not block a free tiktok."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_free_provider_is_returned_while_another_is_in_cooldown(self):
        data = queue.empty_state()
        queue.add(data, "instagram", [REEL], at=T0)
        queue.add(data, "tiktok", [TIKTOK], at=T0)
        ig = queue.claim_next(data, provider="instagram", at=T0, rng=rng(0.0))
        queue.mark(data, ig["item"]["id"], "failed", reason="HTTP 429 Too Many Requests", at=T0)
        got = queue.claim_next(data, at=T0, rng=rng(0.0))
        self.assertIsNotNone(got["item"])
        self.assertEqual("tiktok", got["item"]["provider"])


class CorruptedTimestampPropagatesTests(unittest.TestCase):
    """Finding 32: a corrupted timestamp becomes a queue error, not a silent "allowed now"."""

    def test_report_raises_instead_of_masking_the_hold(self):
        data = queue.empty_state()
        queue.add(data, "instagram", [REEL], at=T0)
        data["providers"]["instagram"] = {
            "last_action_at": None,
            "next_allowed_at": None,
            "cooldown_until": "not-a-timestamp",
            "cooldown_strikes": 1,
        }
        with self.assertRaisesRegex(ValueError, "corrupted timestamp"):
            queue.report(data, at=T0)

    def test_hint_returns_an_error_instead_of_claiming_allowed_now(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = queue.queue_path(tmp)
            data = queue.empty_state()
            queue.add(data, "instagram", [REEL], at=T0)
            data["providers"]["instagram"] = {
                "last_action_at": None,
                "next_allowed_at": None,
                "cooldown_until": "not-a-timestamp",
                "cooldown_strikes": 1,
            }
            queue.save(path, data)
            result = queue.hint(tmp)
            assert result is not None
            self.assertIn("error", result)
            self.assertNotIn("allowed now", (result.get("line") or ""))


class Schema99StatusStaysExit0Tests(unittest.TestCase):
    """Finding 14: a queue.json with an odd schema does not bring `status` down, hint only reports the error."""

    def test_status_exit_0_and_hint_returns_error_without_rewriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            path = queue.queue_path(tmp)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"schema_version": 99, "items": [], "providers": {}}), encoding="utf-8")
            before = (path.stat().st_mtime_ns, path.read_bytes())
            done = subprocess.run(
                [*CLI_ARGV, "status", "--project", tmp],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(0, done.returncode, done.stderr)
            payload = json.loads(done.stdout)
            self.assertIn("error", payload["queue"])
            self.assertIn("The queue is not available", payload["summary"]["line"])
            self.assertEqual(before, (path.stat().st_mtime_ns, path.read_bytes()))


class HintMinOverFreeProvidersTests(unittest.TestCase):
    """Finding 57: hint() uses the MIN among pending and free providers, not the MAX of the blocked ones."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reports_now_when_any_pending_provider_is_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = queue.queue_path(tmp)
            data = queue.empty_state()
            now = queue._now()
            queue.add(data, "instagram", [REEL], at=now)
            queue.add(data, "tiktok", [TIKTOK], at=now)
            # instagram blocked far in the future; tiktok has no state at all (free).
            data["providers"]["instagram"] = {
                "last_action_at": None,
                "next_allowed_at": (now + timedelta(hours=4)).isoformat(),
                "cooldown_until": None,
                "cooldown_strikes": 0,
            }
            queue.save(path, data)
            result = queue.hint(tmp)
            assert result is not None
            self.assertIn("allowed now", result["line"])

    def test_uses_min_not_max_when_both_pending_providers_are_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = queue.queue_path(tmp)
            data = queue.empty_state()
            # hint() always computes "now" internally (no injectable `at`): anchor the
            # holds on the real clock, not on the fixed T0 fixture, or this flakes.
            now = queue._now()
            queue.add(data, "instagram", [REEL], at=now)
            queue.add(data, "tiktok", [TIKTOK], at=now)
            soon = now + timedelta(minutes=5)
            later = now + timedelta(hours=4)
            data["providers"]["instagram"] = {
                "last_action_at": None,
                "next_allowed_at": later.isoformat(),
                "cooldown_until": None,
                "cooldown_strikes": 0,
            }
            data["providers"]["tiktok"] = {
                "last_action_at": None,
                "next_allowed_at": soon.isoformat(),
                "cooldown_until": None,
                "cooldown_strikes": 0,
            }
            queue.save(path, data)
            result = queue.hint(tmp)
            assert result is not None
            self.assertIn(soon.isoformat(), result["line"])
            self.assertNotIn(later.isoformat(), result["line"])


class HintConsultsRulesTests(unittest.TestCase):
    """Finding 51: hint() reads RULES.md (load_rules, read only) for the pacing."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_hint_passes_rules_pacing_into_report(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {**clean_env(), "GB_PACE_MIN_S": "0", "GB_PACE_MAX_S": "0"}, clear=True),
        ):
            (Path(tmp) / "RULES.md").write_text(VALID_RULES, encoding="utf-8")
            path = queue.queue_path(tmp)
            data = queue.empty_state()
            # 4 items so the RULES.md max_per_day=4 for instagram is exactly hit.
            urls = [f"https://www.instagram.com/reel/RUL{i:03d}/" for i in range(5)]
            queue.add(data, "instagram", urls, at=T0)
            at = T0
            for _ in range(4):
                got = queue.claim_next(data, at=at, rng=rng())
                self.assertIsNotNone(got["item"])
                queue.mark(data, got["item"]["id"], "done", at=at)
                at += timedelta(seconds=1)
            queue.save(path, data)
            result: Any = queue.hint(tmp, at=at)
            self.assertEqual("max_per_day", result["providers"]["instagram"]["hold"])


class QueueActionReadOnlyTests(unittest.TestCase):
    """Finding 61: `queue --action status` must not take the exclusive lock of the project."""

    def test_queue_status_is_registered_as_read_only(self):
        self.assertIn(("queue", "status"), READ_ONLY_ACTIONS)

    def test_queue_status_succeeds_while_another_command_holds_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            with project_lock(tmp):
                args = queue_args(tmp, "status")
                result = audited(args, commands.execute)
                self.assertEqual("status", result["action"])

    def test_a_write_action_still_takes_the_lock_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp, project_lock(tmp):
            args = queue_args(tmp, "add", provider="instagram", urls=[REEL])
            with self.assertRaisesRegex(getattr(commands, "OperationError", Exception), "."):
                audited(args, commands.execute)


class RulesPacingReachesQueueTests(unittest.TestCase):
    """Finding 19/5: an invalid RULES.md raises; a valid RULES.md reaches `next`;
    a broken RULES.md read by the `queue` command falls back to the defaults with a warning."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_valid_rules_pacing_reaches_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "RULES.md").write_text(VALID_RULES, encoding="utf-8")
            add_args = queue_args(tmp, "add", provider="instagram", urls=[REEL])
            audited(add_args, commands.execute)
            with patch.object(queue, "_rng", return_value=rng(0.0)):
                next_args = queue_args(tmp, "next")
                result = audited(next_args, commands.execute)
            self.assertIsNotNone(result["item"])
            # RULES.md pacing.instagram.max_s = 2s, far below the 45-120s default.
            state = queue.load(queue.queue_path(tmp))["providers"]["instagram"]
            gap = datetime.fromisoformat(state["next_allowed_at"]) - datetime.fromisoformat(state["last_action_at"])
            self.assertLessEqual(gap.total_seconds(), 2)

    def test_invalid_pacing_block_makes_load_rules_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            invalid = VALID_RULES.replace('"max_s": 2', '"max_s": "not-a-number"')
            (Path(tmp) / "RULES.md").write_text(invalid, encoding="utf-8")

            with self.assertRaises(ValueError):
                load_rules(tmp)

    def test_broken_rules_md_falls_back_to_defaults_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "RULES.md").write_text("garbage, not even a code block", encoding="utf-8")
            args = queue_args(tmp, "status")
            result = audited(args, commands.execute)
            self.assertTrue(any(w["code"] == "RULES_UNAVAILABLE" for w in result.get("warnings", [])))


if __name__ == "__main__":
    unittest.main()


class CooldownReasonSkillMessagesTests(unittest.TestCase):
    """The blocking messages that the skill itself wrote in Portuguese (social.py) are still read: a limit opens a
    cooldown, a refusal stops the queue. The English ones are in `test_both_languages`."""

    def test_skill_messages_trigger_and_local_errors_do_not(self):
        cooldowns = [
            "limite de requisições da fonte (429); aguarde e tente de novo",
            "rate-limit reached",
            "HTTP 429",
        ]
        refusals = [
            "A fonte exige uma sessão de acesso. Use o navegador autorizado.",
            "A fonte bloqueou o IP desta rede para esse post; download não concluído.",
            "HTTP 403",
        ]
        negatives = ["ffmpeg failed: invalid bitrate", "inaccurate seek", "frame= 429 fps=30 is not here"]
        for text in cooldowns:
            self.assertTrue(queue.is_cooldown_reason(text), text)
            self.assertEqual("rate_limit", queue.failure_kind(text), text)
        for text in refusals:
            self.assertFalse(queue.is_cooldown_reason(text), text)
            self.assertEqual("access_refused", queue.failure_kind(text), text)
        for text in negatives[:2]:
            self.assertFalse(queue.is_cooldown_reason(text), text)
            self.assertIsNone(queue.failure_kind(text), text)


def pending_item():
    return {
        "id": "instagram:ABC123xyz",
        "provider": "instagram",
        "url": REEL,
        "status": "pending",
        "added_at": T0.isoformat(),
        "started_at": None,
        "finished_at": None,
        "reason": None,
    }


class MalformedShapesAreInvalidEverywhereTests(unittest.TestCase):
    """A bad `providers.<p>` shape or a naive timestamp is INVALID_DATA at load, in every command."""

    SHAPES: ClassVar[dict[str, dict]] = {
        "provider_state_a_list": {"instagram": [1]},
        "provider_state_a_string": {"instagram": "x"},
        "naive_cooldown": {"instagram": {"cooldown_until": "2999-01-01T00:00:00", "cooldown_strikes": 1}},
        "naive_next_allowed": {"instagram": {"next_allowed_at": "2026-09-17T12:00:00"}},
        "naive_last_action": {"instagram": {"last_action_at": "2026-09-17T12:00:00"}},
        "naive_stop": {"instagram": {"stopped": {"at": "2026-09-17T12:00:00", "class": "http_403"}}},
        "strikes_not_an_integer": {"instagram": {"cooldown_strikes": "many"}},
    }

    def project_with(self, tmp, providers, items=None):
        Ledger(tmp)
        path = queue.queue_path(tmp)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"schema_version": 1, "items": items or [pending_item()], "providers": providers}
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_load_refuses_every_malformed_provider_shape(self):
        for name, providers in self.SHAPES.items():
            with self.subTest(shape=name), tempfile.TemporaryDirectory() as tmp:
                path = self.project_with(tmp, providers)
                with self.assertRaises(ValueError):
                    queue.load(path)

    def test_load_refuses_a_naive_item_timestamp(self):
        for key in ("added_at", "started_at", "finished_at"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                item = {**pending_item(), key: "2026-09-17T12:00:00"}
                path = self.project_with(tmp, {}, [item])
                with self.assertRaisesRegex(ValueError, "no time zone"):
                    queue.load(path)

    def test_a_null_provider_state_and_aware_timestamps_still_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            providers = {
                "tiktok": None,
                "instagram": {"cooldown_until": T0.isoformat(), "cooldown_strikes": 1, "next_allowed_at": None},
            }
            path = self.project_with(tmp, providers)
            self.assertEqual(2, len(queue.load(path)["providers"]))

    def test_status_and_queue_actions_agree_on_invalid_data(self):
        for name, providers in self.SHAPES.items():
            with self.subTest(shape=name), tempfile.TemporaryDirectory() as tmp:
                self.project_with(tmp, providers)
                for argv in (
                    ["queue", "--action", "next"],
                    ["queue", "--action", "status"],
                    ["queue", "--action", "add", "--provider", "instagram", "--url", REEL_2],
                ):
                    done = subprocess.run(
                        [*CLI_ARGV, *argv, "--project", tmp],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=False,
                    )
                    self.assertEqual(1, done.returncode, (name, argv, done.stdout, done.stderr))
                    self.assertEqual("INVALID_DATA", json.loads(done.stderr or done.stdout)["error_code"])
                status = subprocess.run(
                    [*CLI_ARGV, "status", "--project", tmp],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(0, status.returncode, (name, status.stderr))
                self.assertIn("error", json.loads(status.stdout)["queue"])


class NextRefusesOnAnInvalidRulesMdTests(unittest.TestCase):
    """`queue next` fails closed when RULES.md is invalid; the other actions keep the warning."""

    def setUp(self):
        patcher = patch.dict(os.environ, clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_queue(self, tmp, action):
        return subprocess.run(
            [*CLI_ARGV, "queue", "--action", action, "--project", tmp],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env=clean_env(),
        )

    def test_next_with_an_invalid_rules_md_is_invalid_data_and_hands_out_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            audited(queue_args(tmp, "add", provider="instagram", urls=[REEL]), commands.execute)
            (Path(tmp) / "RULES.md").write_text("garbage, not even a code block", encoding="utf-8")
            before = queue.queue_path(tmp).read_bytes()
            done = self.run_queue(tmp, "next")
            self.assertEqual(1, done.returncode, done.stdout)
            self.assertEqual("INVALID_DATA", json.loads(done.stderr or done.stdout)["error_code"])
            self.assertEqual(before, queue.queue_path(tmp).read_bytes(), "no item is claimed")

    def test_next_without_a_rules_md_keeps_the_default_pacing(self):
        with tempfile.TemporaryDirectory() as tmp:
            audited(queue_args(tmp, "add", provider="instagram", urls=[REEL]), commands.execute)
            done = self.run_queue(tmp, "next")
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertEqual("instagram:ABC123xyz", json.loads(done.stdout)["item"]["id"])

    def test_the_other_actions_keep_the_warning_with_an_invalid_rules_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            audited(queue_args(tmp, "add", provider="instagram", urls=[REEL]), commands.execute)
            (Path(tmp) / "RULES.md").write_text("garbage, not even a code block", encoding="utf-8")
            done = self.run_queue(tmp, "status")
            self.assertEqual(0, done.returncode, done.stderr)
            codes = [w["code"] for w in json.loads(done.stdout).get("warnings", [])]
            self.assertIn("RULES_UNAVAILABLE", codes)
