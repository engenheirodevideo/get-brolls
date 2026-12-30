"""Import decisions without friction: without `--file` and without losing the whole batch because of one item."""

import json
import re
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate, set_segment, signature
from getbrolls.rendering import render
from getbrolls.review import import_review, latest_review_file, legacy_review_epoch


def _review_payload(page):
    match = re.search(r"window.GETBROLLS_REVIEW=(.*?);</script>", page)
    assert match, "review.html without the embedded payload"
    return match.group(1)


def exported(ledger, state="approved"):
    page = Path(render(ledger)).read_text(encoding="utf-8")
    payload = json.loads(_review_payload(page))
    for item in payload["items"]:
        item["state"] = state
    return payload


def project_with(folder, *names):
    ledger = Ledger(folder)
    for name in names:
        c = candidate("local", name, "Synthetic")
        set_segment(c, 0, 1)
        c["preview"]["poster_path"] = "previews/shot.jpg"
        ledger.add(c)
    return ledger


def save_review(ledger, payload, name="20260917-120000.json"):
    reviews = ledger.root / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    path = reviews / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class AutoDiscoveryTests(unittest.TestCase):
    def test_import_without_file_uses_the_newest_review_saved_by_the_page(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            save_review(ledger, exported(ledger, "rejected"), "20260917-100000.json")
            save_review(ledger, exported(ledger), "20260917-110000.json")
            result = import_review(ledger, None, "reviewer")
            self.assertEqual(1, result["imported"])
            self.assertEqual("approved", ledger.data["items"][0]["review"]["state"])
            self.assertTrue(result["file"].endswith("20260917-110000.json"))

    def test_latest_review_file_is_none_without_any_saved_decision(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            self.assertIsNone(latest_review_file(ledger.root))

    def test_import_without_file_and_without_reviews_explains_what_to_do(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            with self.assertRaisesRegex(ValueError, "Save decisions"):
                import_review(ledger, None, "reviewer")


class PartialImportTests(unittest.TestCase):
    def test_a_stale_item_is_skipped_and_the_valid_ones_are_applied(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            payload = exported(ledger)
            payload["items"][1]["reviewEpoch"] = "0" * 64
            path = save_review(ledger, payload)
            result = import_review(ledger, path, "reviewer")
            self.assertEqual(1, result["imported"])
            self.assertEqual(
                [{"id": payload["items"][1]["id"], "reason": "stale_epoch"}],
                [{"id": s["id"], "reason": s["reason"]} for s in result["skipped"]],
            )
            states = {c["id"]: c["approval"]["status"] for c in ledger.data["items"]}
            self.assertEqual("approved", states[payload["items"][0]["id"]])
            self.assertEqual("pending", states[payload["items"][1]["id"]])

    def test_a_changed_segment_is_skipped_as_signature_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            payload = exported(ledger)
            payload["items"][0]["signature"] = "0" * 64
            path = save_review(ledger, payload)
            result = import_review(ledger, path, "reviewer")
            self.assertEqual(1, result["imported"])
            self.assertEqual("signature_mismatch", result["skipped"][0]["reason"])

    def test_a_legacy_epoch_export_is_refused_once_the_item_moved_on(self):
        """Compatibility with the 2.3.x epoch must not become the replay of an old decision.

        `legacy_review_epoch` is accepted so that a human decision already made is not
        thrown away. But the old board is still a picture of a state that is gone: if the
        item changed after the export, its decision is no longer valid. Here are the two
        ways an item can change, and neither of them is applied.
        """

        # 1) The approval changed (same range): the signature still matches, the epoch does not.
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            target = ledger.data["items"][0]
            payload = exported(ledger)
            payload["items"][0]["reviewEpoch"] = legacy_review_epoch(target)
            approve(target, "reviewer-2", "chat", "I approve now")
            ledger.save("fixture", target)
            result = import_review(ledger, save_review(ledger, payload), "reviewer")
            skipped = {s["id"]: s["reason"] for s in result["skipped"]}
            self.assertEqual("stale_epoch", skipped[payload["items"][0]["id"]])
            self.assertEqual(signature(target), payload["items"][0]["signature"])
            # No replay: the newest decision is still the one that signs.
            fresh = Ledger(folder).get(payload["items"][0]["id"])
            self.assertEqual("reviewer-2", fresh["approval"]["by"])
            self.assertNotIn("review", fresh)

        # 2) The range changed: then not even the signature matches, and the refusal comes earlier.
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            target = ledger.data["items"][0]
            payload = exported(ledger)
            payload["items"][0]["reviewEpoch"] = legacy_review_epoch(target)
            set_segment(target, 3, 9)
            ledger.save("fixture", target)
            result = import_review(ledger, save_review(ledger, payload), "reviewer")
            skipped = {s["id"]: s["reason"] for s in result["skipped"]}
            self.assertEqual("signature_mismatch", skipped[payload["items"][0]["id"]])
            fresh = Ledger(folder).get(payload["items"][0]["id"])
            self.assertEqual("pending", fresh["approval"]["status"])
            self.assertIsNone(fresh["approval"]["by"])

    def test_an_adjustment_without_a_comment_is_skipped_as_invalid_item(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            payload = exported(ledger)
            payload["items"][0]["state"] = "changes"
            payload["items"][0]["comment"] = "  "
            path = save_review(ledger, payload)
            result = import_review(ledger, path, "reviewer")
            self.assertEqual(1, result["imported"])
            self.assertEqual("invalid_item", result["skipped"][0]["reason"])

    def test_nothing_applied_raises_and_leaves_the_ledger_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            payload = exported(ledger)
            payload["items"][0]["reviewEpoch"] = "0" * 64
            path = save_review(ledger, payload)
            before = ledger.path.read_bytes()
            with self.assertRaises(ValueError):
                import_review(ledger, path, "reviewer")
            self.assertEqual(before, ledger.path.read_bytes())


class NothingImportedTests(unittest.TestCase):
    """The message has a limit; the list of the shots that were skipped has none."""

    NAMES = tuple(f"shot-{number:02}" for number in range(20))

    def refused(self, folder, ledger, payload):
        path = save_review(ledger, payload)
        return run_cli("import-review", "--file", path, "--by", "reviewer", project=folder, expect=1)

    def test_the_error_carries_every_skipped_shot_like_the_result_does(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, *self.NAMES)
            payload = exported(ledger)
            for c in ledger.data["items"]:
                c["preview"]["poster_path"] = None  # nothing to look at any more: `approve` refuses it too
            ledger.save_many("fixture", ledger.data["items"])
            error = self.refused(folder, ledger, payload)
            self.assertEqual(("INVALID_DATA", "ValueError"), (error["error_code"], error["type"]))
            self.assertNotIn("shot-19", error["error"])
            self.assertEqual(
                [(f"local:{name}", "invalid_item") for name in self.NAMES],
                [(row["id"], row["reason"]) for row in error["skipped"]],
            )
            self.assertIn("Shot local:shot-19 was not approved: ", error["skipped"][-1]["detail"])
            kept = (Path(folder) / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()[-1]
            self.assertNotIn("skipped", json.loads(kept))

    def test_a_file_imported_twice_says_which_decisions_were_already_on_record(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            payload = exported(ledger)
            path = save_review(ledger, payload)
            run_cli("import-review", "--file", path, "--by", "reviewer", project=folder)
            error = self.refused(folder, ledger, payload)
            self.assertEqual({"already_imported"}, {row["reason"] for row in error["skipped"]})
            self.assertEqual(2, len(error["skipped"]))

    def test_another_error_has_no_list(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            self.assertNotIn("skipped", self.refused(folder, ledger, {"schema_version": 1}))


class SecondSaveFromTheSamePageTests(unittest.TestCase):
    """The page stays open after an import: what was still pending is decided and saved again."""

    def decided(self, payload, **states):
        copied = json.loads(json.dumps(payload))
        for item in copied["items"]:
            item["state"] = states.get(item["id"].partition(":")[2], "pending")
            item.update({"comment": "", "suggestion": ""})
        return copied

    def test_the_shots_left_pending_in_the_first_save_are_imported_from_the_second(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two", "three")
            page = exported(ledger, "pending")
            first = save_review(ledger, self.decided(page, one="approved"), "20260917-120000.json")
            self.assertEqual(1, import_review(ledger, first, "reviewer")["imported"])
            second = save_review(
                ledger, self.decided(page, one="approved", two="approved", three="rejected"), "20260917-130000.json"
            )
            result = import_review(ledger, second, "reviewer")
            self.assertEqual(2, result["imported"])
            self.assertEqual(
                [("local:one", "already_imported")], [(entry["id"], entry["reason"]) for entry in result["skipped"]]
            )
            states = {c["id"]: c["approval"]["status"] for c in Ledger(folder).data["items"]}
            self.assertEqual({"local:one": "approved", "local:two": "approved", "local:three": "rejected"}, states)

    def test_an_untouched_pending_shot_is_left_as_it_is(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            before = json.dumps(ledger.data["items"][0], sort_keys=True)
            path = save_review(ledger, self.decided(exported(ledger)))
            result = import_review(ledger, path, "reviewer")
            self.assertEqual((0, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
            self.assertEqual(before, json.dumps(ledger.data["items"][0], sort_keys=True))

    def test_going_back_to_pending_or_adding_a_comment_is_still_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one", "two")
            asked = exported(ledger, "changes")
            for item in asked["items"]:
                item["comment"] = "Another angle"
            import_review(ledger, save_review(ledger, asked), "reviewer")
            undone = exported(ledger, "pending")
            for item in undone["items"]:
                item.update({"comment": "Another angle", "suggestion": ""})
            undone["items"][1]["comment"] = "No longer needed"
            import_review(ledger, save_review(ledger, undone, "20260917-130000.json"), "reviewer")
            reviews = [(c["review"]["state"], c["review"]["comment"]) for c in ledger.data["items"]]
            self.assertEqual([("pending", "Another angle"), ("pending", "No longer needed")], reviews)

    def test_a_comment_or_a_link_written_on_a_pending_shot_is_recorded(self):
        for field, text in (("comment", "Trim the end"), ("suggestion", "https://example.com/better")):
            with self.subTest(field), tempfile.TemporaryDirectory() as folder:
                ledger = project_with(folder, "one")
                payload = self.decided(exported(ledger))
                payload["items"][0][field] = text
                import_review(ledger, save_review(ledger, payload), "reviewer")
                review = ledger.data["items"][0]["review"]
                self.assertEqual(("pending", text), (review["state"], review[field]))

    def test_taking_back_an_approval_given_in_the_chat_is_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = project_with(folder, "one")
            shot = ledger.data["items"][0]
            approve(shot, "reviewer", "chat", "approve this one")
            self.assertNotIn("review", shot)
            import_review(ledger, save_review(ledger, self.decided(exported(ledger))), "reviewer")
            self.assertEqual("pending", ledger.data["items"][0]["approval"]["status"])


if __name__ == "__main__":
    unittest.main()
