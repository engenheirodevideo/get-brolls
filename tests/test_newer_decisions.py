"""A decisions file counts only for the version of the shot that its page showed, and never over a newer decision."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_image
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_review_loop import exported, project_with, save_review

from getbrolls import cli
from getbrolls.candidate_commands import approval_gate, mark_rejected
from getbrolls.ledger import Ledger
from getbrolls.models import approve, pending_approval
from getbrolls.review import import_review

WORDS = "the scene is good"
STALE = "from an earlier version of the collection"
BEFORE, REJECTED, AFTER = (f"2026-09-17T12:0{minute}:00+00:00" for minute in range(3))


@skip_unless_ffmpeg
class RealCommandsTests(unittest.TestCase):
    """One photo of the person, taken through the real commands."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gb-media-")  # pylint: disable=consider-using-with
        cls.addClassCleanup(folder.cleanup)
        cls.photo = Path(folder.name) / "own.png"
        synth_image(cls.photo)

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="gb newer ")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.project = Path(folder).resolve() / "video"
        self.saves = 0
        self.run_cli("init")
        self.shot = self.run_cli("resolve", "--file", str(self.photo))["id"]
        self.preview("First")

    def run_cli(self, *args):
        return cli.main([*args, "--project", str(self.project)])

    def item(self):
        return Ledger(self.project).get(self.shot)

    def preview(self, narration):
        self.run_cli("preview", "--candidate", self.shot, "--narration", narration)

    def approve(self):
        self.run_cli("approve", "--candidate", self.shot, "--by", "reviewer", "--statement", WORDS)

    def reject(self, reason="not now"):
        self.run_cli("reject", "--candidate", self.shot, "--reason", reason)

    def saved(self, state="approved"):
        """The file of a page opened now, with this decision."""
        self.run_cli("review")
        self.saves += 1
        ledger = Ledger(self.project)
        return save_review(ledger, exported(ledger, state), f"20260917-12000{self.saves}.json")

    def refused(self, path):
        before = Ledger(self.project).path.read_bytes()
        with self.assertRaisesRegex(cli.OperationError, STALE):
            self.run_cli("import-review", "--file", str(path), "--by", "reviewer")
        self.assertEqual(before, Ledger(self.project).path.read_bytes())

    def test_a_second_rejection_is_newer_than_the_file_saved_after_the_first(self):
        self.reject()
        path = self.saved()
        self.reject("never")
        self.refused(path)
        self.assertEqual("never", self.item()["rejection"]["reason"])
        self.run_cli("import-review", "--file", str(self.saved()), "--by", "reviewer")
        self.assertEqual("approved", self.item()["approval"]["status"])

    def test_a_rejection_in_the_chat_keeps_nothing_of_the_approval_except_in_the_history(self):
        self.approve()
        approval = self.item()["approval"]
        self.reject()
        shot = self.item()
        self.assertEqual(
            {"status": "rejected", "by": None, "at": shot["rejection"]["at"], "revision": None}, shot["approval"]
        )
        events = (self.project / "brolls" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            [approval], [row["replaced_approval"] for row in map(json.loads, events) if "replaced_approval" in row]
        )

    def test_words_that_changed_and_came_back_leave_the_older_file_behind(self):
        """The signature is the same again, so only the time of the change tells the two pages apart."""
        for decide in (lambda: None, self.reject, self.approve):
            path = self.saved()
            decide()
            for narration in ("Other", "First"):
                self.preview(narration)
            shot = self.item()
            self.assertEqual("pending", shot["approval"]["status"])
            self.assertEqual({"rejection", "review"} & set(shot), set())
            self.refused(path)
        self.run_cli("import-review", "--file", str(self.saved()), "--by", "reviewer")
        self.assertEqual("approved", self.item()["approval"]["status"])


class RejectionsOf265Tests(unittest.TestCase):
    """2.6.5 wrote the time of a rejection made in the chat only in `rejection`, which could also outlive it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.ledger = project_with(folder.name, "one")

    @property
    def shot(self):
        return self.ledger.get("local:one")

    def refused(self, approval, decided, state="approved"):
        """Import one decision made at `decided` on a page that shows the record of 2.6.5: was it called old?"""
        shot = self.shot
        shot.update(approval=approval, rejection={"reason": "wrong colors", "at": REJECTED})
        shot.pop("review", None)
        self.ledger.save("fixture", shot)
        payload = exported(self.ledger, state)
        payload["items"][0].update({"updatedAt": decided} if decided else {})
        try:
            self.assertEqual(1, import_review(self.ledger, save_review(self.ledger, payload), "reviewer")["imported"])
        except ValueError as exc:
            self.assertIn(STALE, str(exc))
            return True
        return False

    def test_only_a_decision_made_after_it_counts(self):
        rejected = {**pending_approval(), "status": "rejected"}
        approved_before = {**rejected, "by": "reviewer", "at": "2026-09-17T11:00:00+00:00", "revision": 1}
        for approval in (rejected, approved_before, pending_approval()):
            for decided in (BEFORE, None, "yesterday", AFTER):
                with self.subTest(status=approval["status"], at=approval["at"], decided=decided):
                    refused = self.refused(dict(approval), decided)
                    self.assertEqual(decided != AFTER, refused)
                    self.assertEqual(approval["status"] if refused else "approved", self.shot["approval"]["status"])
                    self.assertEqual(refused, "rejection" in self.shot)

    def test_a_rejection_on_the_page_drops_the_reason_that_was_left(self):
        self.assertFalse(self.refused(pending_approval(), AFTER, "rejected"))
        self.assertEqual("rejected", self.shot["approval"]["status"])
        self.assertNotIn("rejection", self.shot)


class UnseenShotTests(unittest.TestCase):
    """The Storyboard shows every shot, also one with no preview: nobody approves what they could not see."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.ledger = project_with(folder.name, "one", "two")
        self.change(preview={})

    @property
    def unseen(self):
        return self.ledger.get("local:two")

    def change(self, **fields):
        self.unseen.update(fields)
        self.ledger.save("fixture", self.unseen)

    def decided(self, state, **fields):
        payload = exported(self.ledger)
        payload["items"][1].update(state=state, **fields)
        return import_review(self.ledger, save_review(self.ledger, payload), "reviewer")

    def test_the_approval_is_refused_for_the_reason_that_the_chat_gives(self):
        result = self.decided("approved")
        self.assertEqual(["local:one"], [row["id"] for row in result["applied"]])
        self.assertEqual(1, len(result["skipped"]))
        skipped = result["skipped"][0]
        self.assertEqual(("local:two", "invalid_item"), (skipped["id"], skipped["reason"]))
        reason = approval_gate(self.unseen, None, bulk=False, by_id=True)
        self.assertIn("no preview", reason or "")
        self.assertIn(reason, skipped["detail"])
        self.assertEqual(pending_approval(), self.unseen["approval"])
        self.assertNotIn("review", self.unseen)

    def test_a_source_of_a_plugin_that_showed_a_picture_can_be_approved(self):
        for preview, imported in (({}, 1), ({"poster_url": "https://example.org/a.jpg"}, 2)):
            with self.subTest(preview):
                self.setUp()
                self.change(provider="own-source", preview=preview)
                self.assertEqual(imported, self.decided("approved")["imported"])

    def test_the_other_decisions_need_no_preview(self):
        for state, status in (("rejected", "rejected"), ("changes", "pending"), ("alternative", "pending")):
            with self.subTest(state):
                self.setUp()
                self.assertEqual(2, self.decided(state, comment="Another place")["imported"])
                self.assertEqual((status, state), (self.unseen["approval"]["status"], self.unseen["review"]["state"]))


class HistoryTests(unittest.TestCase):
    """`events.jsonl` keeps each approval that a write takes away or replaces, whichever command did it."""

    def test_each_replaced_approval_is_written_once(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            shot = ledger.get("local:one")
            approve(shot, "reviewer", "chat", WORDS)
            ledger.save("approve", shot)
            first = dict(shot["approval"])
            ledger.save("permit", shot)
            approve(shot, "reviewer-2", "chat", WORDS)
            ledger.save("approve", shot)
            second = dict(shot["approval"])
            reopened = Ledger(folder)
            mark_rejected(reopened.get("local:one"), "")
            reopened.save_many("reject", reopened.data["items"])
            rows = [json.loads(row) for row in (ledger.root / "events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(
                [("approve", first), ("reject", second)],
                [(row["operation"], row["replaced_approval"]) for row in rows if "replaced_approval" in row],
            )


if __name__ == "__main__":
    unittest.main()
