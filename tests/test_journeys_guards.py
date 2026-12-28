"""Lock journeys: a project held by another command and a batch queue stopped by a platform refusal.

In both the person gets a refusal and loses nothing: the state stays as it was, the read-only command keeps
answering and, when the cause is gone (the lock released, the resume attested), the same command works again.
"""

import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _journeys import JourneyCase, write_brief
from _media import skip_unless_ffmpeg

from getbrolls.runtime import project_lock

FIRST = "demo:1:shot:abertura"
REEL = "https://www.instagram.com/reel/ABC123xyz/"
REEL_2 = "https://www.instagram.com/reel/DEF456uvw/"
TIKTOK = "https://www.tiktok.com/@user/video/1234567890"


@skip_unless_ffmpeg
class LockedProjectJourney(JourneyCase):
    def setUp(self):
        super().setUp()
        self.enable_demo()
        write_brief(self.project)
        self.search("mar calmo", "abertura")

    def test_every_writing_stage_is_refused_while_another_command_holds_the_project(self):
        snapshot = self.ledger_bytes()
        commands = (
            ("preview", "--candidate", FIRST, "--start", 0, "--end", 2),
            ("approve", "--candidate", FIRST, "--by", "reviewer", "--statement", "I approve"),
            ("permit", "--candidate", FIRST, "--evidence", "Own material."),
            ("fetch", "--candidate", FIRST),
            ("reject", "--candidate", FIRST),
            ("deliver",),
            ("search", "--provider", "demo", "--query", "mar", "--shot", "abertura"),
        )
        with project_lock(self.project):
            for command in commands:
                with self.subTest(command=command[0]):
                    error = self.gb(*command, expect=1)
                    self.assertEqual("LOCKED", error["error_code"])
                    self.assertIn("Another command is using this project", error["error"])
                    self.assertFalse(error["state_committed"])
            self.assertEqual(snapshot, self.ledger_bytes())
            self.assertEqual([], self.calls_made(), "no refusal got as far as asking the source for media")
            self.assertFalse((self.project / "entrega").exists())

    def test_status_keeps_answering_during_the_lock_and_does_not_touch_the_ledger(self):
        snapshot = self.ledger_bytes()
        with project_lock(self.project):
            status = self.gb("status")
        self.assertEqual(
            2, len(next(r["items"] for r in status["summary"]["stages"] if r["stage"] == "candidates found"))
        )
        self.assertEqual(snapshot, self.ledger_bytes())

    def test_the_same_chain_runs_after_the_lock_is_released(self):
        with project_lock(self.project):
            self.gb("preview", "--candidate", FIRST, "--start", 0, "--end", 2, expect=1)
        self.assertEqual("pending", self.item(FIRST)["approval"]["status"])
        fetched = self.collect(FIRST)
        self.assertTrue(fetched["output"]["verified"])
        # A lock in the middle of the chain does not undo what was already written.
        with project_lock(self.project):
            self.gb("deliver", expect=1)
        self.assertEqual("verified", self.item(FIRST)["state"])
        self.assertEqual(1, len(self.gb("deliver")["rows"]))


class StoppedQueueJourney(JourneyCase):
    """The social batch stops at the platform's refusal and only comes back with a resume that a person attests."""

    def queue(self, action, *args, expect=0):
        return self.gb("queue", "--action", action, *args, expect=expect)

    def stop_the_batch(self):
        self.queue("add", "--provider", "instagram", REEL, REEL_2)
        first = self.queue("next")
        marked = self.queue("mark", "--id", first["item"]["id"], "--failed", "--reason", "login page")
        return first["item"]["id"], marked

    def test_a_login_wall_stops_the_batch_and_the_person_resumes_it_with_an_attestation(self):
        first_id, marked = self.stop_the_batch()
        self.assertEqual("instagram:ABC123xyz", first_id)
        self.assertIsNone(marked["cooldown"])
        self.assertEqual("access_refused", marked["stop"]["kind"])
        # A stop: the next item does not come out and the queue does not suggest a time to come back.
        refused = self.queue("next", expect=1)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertIn("--by NAME", refused["message"])
        self.assertNotIn("resume_at", str(refused))
        status = self.queue("status")
        stopped = status["providers"]["instagram"]["stopped"]
        self.assertEqual("login", stopped["class"])
        # The resume: without a name, without the exact words or with an old timestamp, it is refused; the right one
        # releases only the next item.
        base = ("--provider", "instagram")
        phrase = "I signed in again, you can go on"
        for extra in (
            (),
            ("--by", "reviewer"),
            ("--by", "reviewer", "--phrase", phrase),
            ("--by", "reviewer", "--phrase", phrase, "--expect", "2020-01-01T00:00:00+00:00"),
        ):
            with self.subTest(extra=extra):
                failed = self.queue("resume", *base, *extra, expect=1)
                self.assertEqual("INVALID_DATA", failed["error_code"])
        self.queue("next", expect=1)
        resumed = self.queue("resume", *base, "--by", "reviewer", "--phrase", phrase, "--expect", stopped["at"])
        self.assertEqual(("resume", "instagram", "reviewer"), (resumed["action"], resumed["provider"], resumed["by"]))
        self.assertNotIn(phrase, str(resumed), "the exact words stay only in the private queue.json")
        again = self.queue("resume", *base, "--by", "reviewer", "--phrase", phrase, "--expect", stopped["at"], expect=1)
        self.assertEqual("INVALID_DATA", again["error_code"])
        self.assertEqual("instagram:DEF456uvw", self.queue("next")["item"]["id"])

    def test_a_stopped_provider_does_not_hold_the_other_provider_nor_the_project_status(self):
        self.stop_the_batch()
        self.queue("add", "--provider", "tiktok", TIKTOK)
        self.queue("next", "--provider", "instagram", expect=1)
        self.assertEqual("tiktok:1234567890", self.queue("next")["item"]["id"])
        write_brief(self.project)
        self.assertIn("Summarized the project", self.gb("status")["summary"]["line"])

    def test_a_rate_limit_is_only_pacing_and_a_refusal_is_not(self):
        self.queue("add", "--provider", "instagram", REEL, REEL_2)
        first = self.queue("next")
        marked = self.queue("mark", "--id", first["item"]["id"], "--failed", "--reason", "HTTP 429")
        self.assertEqual(1800, marked["cooldown"]["seconds"])
        self.assertIsNone(marked.get("stop"))
        waiting = self.queue("next")
        self.assertEqual("cooldown", waiting["reason"])
        self.assertTrue(waiting["resume_at"])

    def test_a_url_from_the_wrong_provider_is_refused_and_the_queue_stays_empty(self):
        error = self.queue("add", "--provider", "instagram", TIKTOK, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn("The URL belongs to tiktok", error["error"])
        self.assertEqual(
            {"pending": 0, "active": 0, "done": 0, "failed": 0, "skipped": 0}, self.queue("status")["counts"]
        )
        added = self.queue("add", "--provider", "instagram", REEL)
        self.assertEqual(["instagram:ABC123xyz"], added["added"])


if __name__ == "__main__":
    unittest.main()
