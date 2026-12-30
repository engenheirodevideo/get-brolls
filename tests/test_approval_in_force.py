"""Only a shot that an approval covers as it is now is delivered: its range, narration and source.

A change request, or a new narration, leaves the collected file in the project and the shot waiting for the person.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _logs import Rows
from _media import skip_unless_ffmpeg
from test_bring_a_clip_back import _collected, _item, _next_step
from test_delivery_safety import fetched, project
from test_review_loop import exported, save_review

from getbrolls import acquisition, delivery, inspect_commands
from getbrolls.layout import ClipConflictError
from getbrolls.ledger import Ledger, digest
from getbrolls.models import approval_in_force, approve, candidate, shown_review, signature


def _changed(root, change):
    ledger = Ledger(root)
    c = ledger.data["items"][0]
    change(c)
    ledger.save("test", c)
    return c


class PredicateTests(unittest.TestCase):
    def test_the_approval_covers_what_it_signed_and_nothing_else(self):
        c = fetched("a", "Stage", shot="opening")
        approve(c, "reviewer", "chat", "use it")
        self.assertTrue(approval_in_force(c))
        for change in (
            lambda c: c.update(narration="another line"),
            lambda c: c["match"].update(reason="another reason"),
            lambda c: c["segment"].update(end_s=9),
            lambda c: c.update(local_sha256="0" * 64),
            lambda c: c["approval"].update(status="pending"),
            lambda c: c["approval"].update(status="rejected"),
            lambda c: c.pop("approval"),
        ):
            other = copy.deepcopy(c)
            change(other)
            self.assertFalse(approval_in_force(other))

    def test_a_record_without_a_signature_goes_by_its_status(self):
        self.assertTrue(approval_in_force(fetched("a", "Stage")))

    def test_an_item_of_a_hand_written_manifest_does_not_stop_it(self):
        self.assertTrue(approval_in_force({"id": "a", "approval": {"status": "approved"}}))
        self.assertFalse(approval_in_force({"id": "a"}))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        c = fetched("a", "Stage", shot="opening")
        approve(c, "reviewer", "chat", "use it")
        c["state"] = "verified"
        project(self.root, [c])

    def media(self):
        return sorted(path.name for path in (self.root / "entrega").rglob("*.mp4"))

    def test_a_shot_whose_narration_changed_after_the_approval_leaves_the_delivery_and_comes_back(self):
        delivery.build_delivery(self.root)
        self.assertEqual(1, len(self.media()))
        clip = self.root / "brolls" / "clips" / "x.mp4"
        before = clip.read_bytes()
        _changed(self.root, lambda c: c.update(narration="another line"))
        with self.assertLogs("getbrolls.delivery", "INFO") as logged:
            report = delivery.build_delivery(self.root)
        self.assertEqual(["not_approved"], [row["reason"] for row in Rows(logged).all("deliver_skipped")])
        self.assertEqual(([], []), (report["items"], self.media()))
        self.assertIn("no approval covers this shot", report["skipped"][0]["reason"])
        self.assertIn("`review`", report["skipped"][0]["reason"])
        self.assertEqual(before, clip.read_bytes())
        kept = Ledger(self.root).data["items"][0]
        self.assertNotIn("delivery", kept)
        self.assertEqual("clips/x.mp4", kept["output"]["path"])
        _changed(self.root, lambda c: approve(c, "reviewer", "chat", "still good"))
        self.assertEqual(1, len(delivery.build_delivery(self.root)["items"]))
        self.assertEqual(1, len(self.media()))

    def test_status_does_not_count_as_delivered_the_clip_that_deliver_leaves_out(self):
        stages = ("permitted", "delivered", "verified")
        delivery.build_delivery(self.root)
        self.assertEqual([1, 1, 1], [run_cli("status", project=self.root)["counts"][stage] for stage in stages])
        _changed(self.root, lambda c: c.update(narration="another line"))
        delivery.build_delivery(self.root)
        self.assertEqual([], self.media())
        report = run_cli("status", project=self.root)
        # The permit is still on record; no clip of this shot is in the delivery.
        self.assertEqual([1, 0, 0], [report["counts"][stage] for stage in stages])
        self.assertEqual([[], []], [report["stages"][stage] for stage in stages[1:]])
        self.assertIn("0 items delivered, 0 items verified", report["summary"]["line"])

    def test_a_pending_clip_with_two_different_copies_is_only_left_out(self):
        """The conflict of the folders is not the problem of a shot that nobody approved."""
        _changed(self.root, lambda c: c["approval"].update(status="pending"))
        two_copies = ClipConflictError("The clip clips/x.mp4 exists in broll/ and brolls/clips/")
        with patch.object(delivery, "_clip_source", side_effect=two_copies):
            report = delivery.build_delivery(self.root)
        self.assertNotIn("conflicts", report)
        self.assertEqual(1, len(report["skipped"]))


@skip_unless_ffmpeg
class CommandsTests(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "my project"
        self.root.mkdir()

    def delivered(self):
        return [digest(path) for path in (self.root / "entrega").rglob("*.mp4")]

    def assert_withheld(self, cid, clip, step):
        """Not delivered and not exported; the file stays, and `status` asks for the decision, not for `deliver`."""
        report = run_cli("deliver", project=self.root)
        self.assertEqual(([], [cid]), (report["items"], [row["id"] for row in report["skipped"]]))
        self.assertEqual([], self.delivered())
        self.assertEqual(clip, digest(self.root / "brolls" / _item(self.root)["output"]["path"]))
        self.assertEqual(step, _next_step(self.root)["do"]["step"])

    def test_a_change_request_withholds_the_clip(self):
        cid, item = _collected(self.root)
        ledger = Ledger(self.root)
        run_cli("review", project=self.root)
        payload = exported(ledger, "pending")
        payload["items"][0].update(state="changes", comment="pick a different range")
        run_cli("import-review", "--file", save_review(ledger, payload), "--by", "reviewer", project=self.root)
        self.assert_withheld(cid, item["output"]["sha256"], "change-request")

    def test_a_new_narration_withholds_the_clip_until_the_shot_is_approved_again(self):
        cid, item = _collected(self.root)
        clip = item["output"]["sha256"]
        run_cli("preview", "--candidate", cid, "--start", 0, "--end", 1, "--narration", "New line", project=self.root)
        self.assert_withheld(cid, clip, "approve")
        run_cli("approve", "--candidate", cid, "--by", "reviewer", "--statement", "Still good.", project=self.root)
        self.assertEqual("deliver", _next_step(self.root)["do"]["step"])
        run_cli("deliver", project=self.root)
        self.assertEqual([clip], self.delivered())
        self.assertEqual("done", _next_step(self.root)["do"]["step"])


class ScanDecidesNothingTests(unittest.TestCase):
    """The scan of a remote video downloads a working file of its own: the one of the approved range stays recorded."""

    def setUp(self):
        self.c = candidate("nasa", "a", "Launch", "https://example.org/a.mp4")
        self.c.update(local_path="/cache/range.mp4", local_sha256="1" * 64, local_start_s=30, local_duration_s=8)
        self.c["segment"] = {"start_s": 32, "end_s": 34, "revision": 1}

    def scan(self):
        def prepare(_ledger, c, start, _end, **_options):
            c.update(local_path="/cache/whole.mp4", local_sha256="2" * 64, local_start_s=start, local_duration_s=60)
            c["media"].update(width=320, height=240, fps=24)

        with patch.object(acquisition, "prepare_source", prepare):
            # pylint: disable-next=protected-access
            return inspect_commands._scan_prepare_span(None, self.c, {"scan_max_seconds": 900}, 60.0)

    def test_the_approval_and_the_change_request_still_cover_the_shot(self):
        approve(self.c, "reviewer", "chat", "use it")
        before = json.dumps(self.c)
        self.assertEqual(("/cache/whole.mp4", 0, 60.0), tuple(self.scan()[key] for key in ("source", "offset", "span")))
        self.assertEqual(before, json.dumps(self.c))
        self.assertTrue(approval_in_force(self.c))
        self.c["approval"] = {"status": "pending"}
        self.c["review"] = {"state": "changes", "comment": "closer", "signature": signature(self.c)}
        self.scan()
        self.assertEqual("changes", shown_review(self.c)["state"])


if __name__ == "__main__":
    unittest.main()
