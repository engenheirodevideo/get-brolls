"""What nobody decided on the page: an import neither counts it, nor signs it again, nor takes it back."""

import json
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_review_loop import exported, project_with, save_review

from getbrolls import review
from getbrolls.candidate_commands import mark_rejected
from getbrolls.ledger import Ledger
from getbrolls.models import approve
from getbrolls.review import import_review
from getbrolls.summaries import with_summary

WORDS = "the scene is good"


class UntouchedCase(unittest.TestCase):
    """One project per test, and the page of it with the decisions that the test makes."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.saves = 0

    def page(self, ledger):
        """What a page opened now saves when nobody decides anything: each shot as the page got it."""
        payload = exported(ledger)
        for item in payload["items"]:
            item.update(self.given(item))
        return payload

    @staticmethod
    def given(item):
        return {"state": item["review"]["state"], "comment": item["review"].get("comment", ""), "suggestion": ""}

    @staticmethod
    def decide(payload, **decisions):
        for item in payload["items"]:
            item.update(decisions.get(item["id"].partition(":")[2], {}))
        return payload

    def save(self, ledger, payload):
        self.saves += 1
        return save_review(ledger, payload, f"20260917-12000{self.saves}.json")

    def stored(self, name):
        return json.loads(json.dumps(Ledger(self.folder).get("local:" + name)))


class ChatDecisionTests(UntouchedCase):
    """A decision given in the chat goes through a page where the person decided another shot."""

    def test_a_rejection_made_in_the_chat_is_shown_and_stays(self):
        ledger = project_with(self.folder, "one", "two")
        mark_rejected(ledger.get("local:two"), "wrong colors")
        ledger.save("fixture", ledger.get("local:two"))
        payload = self.page(ledger)
        self.assertEqual("rejected", payload["items"][1]["review"]["state"])
        before = self.stored("two")
        path = self.save(ledger, self.decide(payload, one={"state": "approved"}))
        result = import_review(ledger, path, "reviewer")
        self.assertEqual((1, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
        self.assertEqual(before, self.stored("two"))
        self.assertEqual("wrong colors", before["rejection"]["reason"])

    def test_the_words_of_a_chat_approval_and_a_checked_clip_stay(self):
        ledger = project_with(self.folder, "one", "two")
        shot = ledger.get("local:two")
        approve(shot, "reviewer", "chat", WORDS)
        shot["output"] = {"path": "clips/two-r1.mp4", "sha256": "a" * 64, "verified": True}
        shot["state"] = "verified"
        ledger.save("fixture", shot)
        before = self.stored("two")
        path = self.save(ledger, self.decide(self.page(ledger), one={"state": "approved"}))
        import_review(ledger, path, "reviewer-2")
        self.assertEqual(before, self.stored("two"))
        self.assertEqual((WORDS, "chat"), (before["approval"]["statement"], before["approval"]["channel"]))
        self.assertEqual("reviewer-2", self.stored("one")["approval"]["by"])

    def test_the_next_reviewer_signs_only_what_changed(self):
        ledger = project_with(self.folder, "one", "two", "three")
        first = self.decide(self.page(ledger), one={"state": "approved"}, two={"state": "rejected"})
        import_review(ledger, self.save(ledger, first), "reviewer")
        before = self.stored("one"), self.stored("two")
        second = self.decide(self.page(ledger), three={"state": "approved"})
        result = import_review(ledger, self.save(ledger, second), "reviewer-2")
        self.assertEqual((1, 2), (result["imported"], result["unchanged"]))
        self.assertEqual(before, (self.stored("one"), self.stored("two")))
        self.assertEqual("reviewer-2", self.stored("three")["approval"]["by"])

    def test_a_shot_approved_in_the_chat_while_the_page_was_open_is_not_asked_again(self):
        ledger = project_with(self.folder, "one", "two")
        payload = self.page(ledger)
        approve(ledger.get("local:two"), "reviewer", "chat", WORDS)
        ledger.save("fixture", ledger.get("local:two"))
        before = self.stored("two")
        path = self.save(ledger, self.decide(payload, one={"state": "approved"}))
        result = import_review(ledger, path, "reviewer")
        self.assertEqual((1, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
        self.assertEqual(before, self.stored("two"))

    def test_an_approval_taken_back_on_the_page_is_still_a_decision(self):
        ledger = project_with(self.folder, "one")
        approve(ledger.get("local:one"), "reviewer", "chat", WORDS)
        ledger.save("fixture", ledger.get("local:one"))
        path = self.save(ledger, self.decide(self.page(ledger), one={"state": "pending"}))
        self.assertEqual(1, import_review(ledger, path, "reviewer")["imported"])
        self.assertEqual("pending", self.stored("one")["approval"]["status"])

    def test_taking_back_a_rejection_drops_its_reason_too(self):
        ledger = project_with(self.folder, "one")
        mark_rejected(ledger.get("local:one"), "wrong colors")
        ledger.save("fixture", ledger.get("local:one"))
        path = self.save(ledger, self.decide(self.page(ledger), one={"state": "pending"}))
        import_review(ledger, path, "reviewer")
        self.assertEqual("pending", self.stored("one")["approval"]["status"])
        self.assertNotIn("rejection", self.stored("one"))


class CommentOnlyTests(UntouchedCase):
    def test_a_comment_on_a_decided_shot_does_not_sign_the_decision_again(self):
        ledger = project_with(self.folder, "one", "two")
        approve(ledger.get("local:one"), "reviewer", "chat", WORDS)
        mark_rejected(ledger.get("local:two"), "wrong colors")
        ledger.save_many("fixture", ledger.data["items"])
        before = {name: self.stored(name) for name in ("one", "two")}
        payload = self.decide(self.page(ledger), one={"comment": "Use it at the start"}, two={"comment": "Too dark"})
        result = import_review(ledger, self.save(ledger, payload), "reviewer-2")
        self.assertEqual([False, False], [row["decision"] for row in result["applied"]])
        for name, comment, state in (("one", "Use it at the start", "approved"), ("two", "Too dark", "rejected")):
            with self.subTest(name):
                after = self.stored(name)
                self.assertEqual((state, comment), (after["review"]["state"], after["review"]["comment"]))
                self.assertEqual("reviewer-2", after.pop("review")["by"])
                self.assertEqual(before[name], after)

    def test_the_line_does_not_call_a_comment_a_decision(self):
        ledger = project_with(self.folder, "one", "two")
        payload = self.decide(self.page(ledger), one={"state": "approved"}, two={"comment": "Maybe"})
        result = with_summary("import-review", import_review(ledger, self.save(ledger, payload), "reviewer"))
        self.assertEqual(2, result["imported"])
        line = result["summary"]["line"]
        self.assertIn("Imported 1 decision signed by reviewer.", line)
        self.assertIn("local:two", line)


class CountTests(UntouchedCase):
    def test_a_file_where_nobody_decided_anything_imports_nothing_and_says_so(self):
        ledger = project_with(self.folder, "one", "two", "three")
        path = self.save(ledger, self.page(ledger))
        before = ledger.path.read_bytes()
        result = with_summary("import-review", import_review(ledger, path, "reviewer"))
        self.assertEqual((0, 3, [], []), tuple(result[key] for key in ("imported", "unchanged", "applied", "skipped")))
        self.assertEqual(before, ledger.path.read_bytes())
        self.assertIn("No new decision", result["summary"]["line"])
        self.assertNotIn("signed by", result["summary"]["line"])

    def test_pending_in_a_file_that_does_not_say_what_the_page_got_is_not_a_decision(self):
        """Every page sends `review`; without it, pending could be a shot that nobody touched."""
        ledger = project_with(self.folder, "one", "two", "three")
        approve(ledger.get("local:one"), "reviewer", "chat", WORDS)
        mark_rejected(ledger.get("local:two"), "wrong colors")
        payload = exported(ledger, "pending")
        for item in payload["items"]:
            del item["review"]
        self.decide(payload, two={"comment": "It may work in another video"}, three={"state": "rejected"})
        before = {name: self.stored(name) for name in ("one", "two")}
        result = import_review(ledger, self.save(ledger, payload), "reviewer-2")
        self.assertEqual((2, 1), (result["imported"], result["unchanged"]))
        self.assertEqual(before["one"], self.stored("one"))
        after = self.stored("two")
        self.assertEqual("It may work in another video", after.pop("review")["comment"])
        self.assertEqual(before["two"], after)

    def test_one_decision_among_shots_left_pending_counts_as_one(self):
        ledger = project_with(self.folder, "one", "two", "three")
        path = self.save(ledger, self.decide(self.page(ledger), two={"state": "approved"}))
        result = with_summary("import-review", import_review(ledger, path, "reviewer"))
        self.assertEqual(1, result["imported"])
        self.assertEqual(
            [{"id": "local:two", "state": "approved", "comment": "", "suggestion": "", "decision": True}],
            result["applied"],
        )
        self.assertIn("Imported 1 decision signed by reviewer.", result["summary"]["line"])


class RepeatedImportTests(UntouchedCase):
    def test_the_same_file_again_says_that_it_is_on_record_and_changes_nothing(self):
        ledger = project_with(self.folder, "one", "two")
        path = self.save(ledger, self.decide(self.page(ledger), one={"state": "changes", "comment": "Later"}))
        import_review(ledger, path, "reviewer")
        before = ledger.path.read_bytes()
        with self.assertRaises(ValueError) as caught:
            import_review(ledger, path, "reviewer")
        self.assertIn("already on record", str(caught.exception))
        self.assertIn("nothing has to be confirmed again", str(caught.exception))
        self.assertNotIn("something changed", str(caught.exception))
        self.assertEqual(before, ledger.path.read_bytes())

    def test_another_decision_for_the_same_shot_is_still_refused_as_stale(self):
        ledger = project_with(self.folder, "one", "two")
        page = self.page(ledger)
        import_review(ledger, self.save(ledger, self.decide(page, one={"state": "approved"})), "reviewer")
        second = self.decide(page, one={"state": "rejected"}, two={"state": "approved"})
        result = import_review(ledger, self.save(ledger, second), "reviewer")
        self.assertEqual([("local:one", "stale_epoch")], [(row["id"], row["reason"]) for row in result["skipped"]])
        self.assertEqual("approved", self.stored("one")["approval"]["status"])

    def test_a_decision_taken_back_after_the_import_is_not_passed_over(self):
        """The tab is still the one of the first save: it sends the shot as it got it, but with a time."""
        ledger = project_with(self.folder, "one", "two")
        page = self.page(ledger)
        import_review(ledger, self.save(ledger, self.decide(page, one={"state": "approved"})), "reviewer")
        when = "2026-09-17T12:00:00.000Z"
        second = self.decide(page, one={"state": "pending", "updatedAt": when}, two={"state": "approved"})
        result = import_review(ledger, self.save(ledger, second), "reviewer")
        self.assertEqual([("local:one", "stale_epoch")], [(row["id"], row["reason"]) for row in result["skipped"]])

    def test_a_shot_that_nobody_touched_is_passed_over_when_another_save_decided_it(self):
        ledger = project_with(self.folder, "one", "two")
        page = self.page(ledger)
        import_review(ledger, self.save(ledger, self.decide(page, one={"state": "approved"})), "reviewer")
        other = self.decide(page, one={"state": "pending", "updatedAt": None}, two={"state": "approved"})
        result = import_review(ledger, self.save(ledger, other), "reviewer-2")
        self.assertEqual((1, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
        self.assertEqual("reviewer", self.stored("one")["approval"]["by"])


class PagesOf265Tests(UntouchedCase):
    """A page of 2.6.5 showed a shot rejected in the chat as pending, and may still be open or saved."""

    def old_page(self, ledger):
        payload = self.page(ledger)
        for item in payload["items"]:
            c = ledger.get(item["id"])
            if c["approval"]["status"] == "rejected":
                item.update(review={"state": "pending"}, state="pending", comment="")
                item["reviewEpoch"] = review._digest(review._epoch_parts(c))
        return payload

    def rejected_in_the_chat(self):
        ledger = project_with(self.folder, "one", "two")
        mark_rejected(ledger.get("local:two"), "wrong colors")
        ledger.save("fixture", ledger.get("local:two"))
        return ledger

    def test_the_rejection_that_the_old_page_did_not_show_stays(self):
        for said in ({}, {"comment": "What is this?"}):
            with self.subTest(said), tempfile.TemporaryDirectory() as folder:
                self.folder = folder
                ledger = self.rejected_in_the_chat()
                payload = self.decide(self.old_page(ledger), one={"state": "approved"}, two=said)
                import_review(ledger, self.save(ledger, payload), "reviewer")
                after = self.stored("two")
                self.assertEqual(("rejected", "rejected"), (after["approval"]["status"], after["state"]))
                self.assertEqual("wrong colors", after["rejection"]["reason"])

    def test_an_approval_given_on_the_old_page_is_accepted(self):
        ledger = self.rejected_in_the_chat()
        path = self.save(ledger, self.decide(self.old_page(ledger), two={"state": "approved"}))
        self.assertEqual(1, import_review(ledger, path, "reviewer")["imported"])
        self.assertEqual("approved", self.stored("two")["approval"]["status"])
        self.assertNotIn("rejection", self.stored("two"))

    def test_a_decision_taken_back_without_a_time_is_not_passed_over(self):
        """That page forgot the time when it was loaded again, so the file cannot say that nobody touched the shot."""
        for decided in ({"state": "approved"}, {"state": "changes", "comment": "Later"}):
            with self.subTest(decided), tempfile.TemporaryDirectory() as folder:
                self.folder = folder
                ledger = project_with(folder, "one", "two")
                page = self.page(ledger)
                import_review(ledger, self.save(ledger, self.decide(page, one=decided)), "reviewer")
                before = self.stored("one")
                second = self.decide(page, one={"state": "pending", "comment": ""}, two={"state": "approved"})
                result = import_review(ledger, self.save(ledger, second), "reviewer")
                self.assertEqual(
                    [("local:one", "stale_epoch")], [(row["id"], row["reason"]) for row in result["skipped"]]
                )
                self.assertEqual(before, self.stored("one"))

    def test_the_new_page_does_not_take_the_pending_that_the_browser_kept(self):
        """The browser gives back what it kept only while the epoch is the same."""
        ledger = self.rejected_in_the_chat()
        old = {item["id"]: item["reviewEpoch"] for item in self.old_page(ledger)["items"]}
        new = {item["id"]: item["reviewEpoch"] for item in self.page(ledger)["items"]}
        self.assertEqual({"local:two"}, {ident for ident, epoch in new.items() if old[ident] != epoch})

    def test_the_link_that_the_old_page_sent_back_in_every_state_is_not_a_decision(self):
        ledger = project_with(self.folder, "one")
        asked = {"state": "alternative", "comment": "Another one", "suggestion": "https://example.com/better"}
        import_review(ledger, self.save(ledger, self.decide(self.page(ledger), one=asked)), "reviewer")
        approve(ledger.get("local:one"), "reviewer", "chat", WORDS)
        ledger.save("fixture", ledger.get("local:one"))
        before = self.stored("one")
        payload = self.decide(self.page(ledger), one={"suggestion": asked["suggestion"]})
        result = import_review(ledger, self.save(ledger, payload), "reviewer-2")
        self.assertEqual((0, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
        self.assertEqual(before, self.stored("one"))


class SaveFileTests(UntouchedCase):
    def test_the_file_is_the_one_the_page_saved(self):
        """The baseline comes in the file itself: the page repeats what it was given in `review`."""
        ledger = project_with(self.folder, "one")
        path = self.save(ledger, self.page(ledger))
        saved = json.loads(Path(path).read_text(encoding="utf-8"))["items"][0]
        self.assertEqual({"state": "pending"}, saved["review"])


if __name__ == "__main__":
    unittest.main()
