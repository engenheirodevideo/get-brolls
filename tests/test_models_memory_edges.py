"""Refusals of `models.approve`/`require_fetch` and of `memory` that had no test."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import memory
from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate, require_fetch, set_segment


def segmented():
    c = candidate("local", "m", "Model")
    set_segment(c, 1.0, 3.0)
    return c


class SetSegmentTests(unittest.TestCase):
    def test_interval_past_the_video_duration_is_refused_and_keeps_the_segment(self):
        c = candidate("local", "dur", "Duration")
        c["media"]["duration_s"] = 5.0
        set_segment(c, 1.0, 5.05)  # up to 0.1 s of slack
        with self.assertRaisesRegex(ValueError, "goes past the end of the video"):
            set_segment(c, 1.0, 5.2)
        self.assertEqual((1.0, 5.05), (c["segment"]["start_s"], c["segment"]["end_s"]))

    def test_non_finite_negative_or_reversed_interval_is_refused(self):
        for start, end in ((float("nan"), 2.0), (0.0, float("inf")), (-1.0, 2.0), (3.0, 3.0), (4.0, 2.0)):
            with self.subTest(start=start, end=end):
                c = candidate("local", "iv", "Range")
                with self.assertRaisesRegex(ValueError, "The range is not valid"):
                    set_segment(c, start, end)
                self.assertIsNone(c["segment"]["start_s"])

    def test_a_range_shorter_than_two_frames_is_refused_with_the_shortest_length(self):
        for fps, shortest in ((25.0, 0.08), (30, 0.07), (60000 / 1001, 0.04), (None, 0.09), (0.4, 0.2), ("30", 0.09)):
            with self.subTest(fps=fps):
                c = candidate("local", "short", "Short range")
                c["media"].update({"fps": fps, "duration_s": 6.0})
                for length in (1e-9, shortest / 3):
                    with self.assertRaisesRegex(ValueError, f"too short: the shortest for this video is {shortest} s"):
                        set_segment(c, 5.0, 5.0 + length)
                self.assertIsNone(c["segment"]["start_s"])
                set_segment(c, 5.0, 5.0 + shortest)
                self.assertEqual(1, c["segment"]["revision"])

    def test_a_short_range_that_is_already_recorded_stays_with_its_approval(self):
        c = candidate("local", "old", "Recorded before the limit")
        c["media"]["fps"] = 25.0
        c["segment"] = {"start_s": 1.0, "end_s": 1.04, "revision": 1}
        approve(c, "reviewer")
        set_segment(c, 1.0, 1.04)
        self.assertEqual("approved", c["approval"]["status"])


class ApproveRefusalTests(unittest.TestCase):
    def test_video_without_a_chosen_interval_cannot_be_approved(self):
        c = candidate("local", "no-range", "No range")
        with self.assertRaisesRegex(ValueError, "select a range before you approve"):
            approve(c, "reviewer")
        self.assertEqual("pending", c["approval"]["status"])
        self.assertEqual("candidate", c["state"])

    def test_image_needs_no_interval_to_be_approved(self):
        c = candidate("local", "image", "Image")
        c["media"]["kind"] = "image"
        approve(c, "reviewer")
        self.assertEqual(("approved", "approved"), (c["approval"]["status"], c["state"]))

    def test_blank_approver_is_refused_and_nothing_changes(self):
        c = segmented()
        with self.assertRaisesRegex(ValueError, "Say who approved"):
            approve(c, "   ")
        self.assertEqual("pending", c["approval"]["status"])
        self.assertEqual("awaiting_approval", c["state"])

    def test_unknown_channel_is_refused(self):
        c = segmented()
        with self.assertRaisesRegex(ValueError, "The approval channel is not valid"):
            approve(c, "reviewer", channel="email")
        self.assertEqual("pending", c["approval"]["status"])

    def test_non_string_statement_is_refused(self):
        c = segmented()
        with self.assertRaisesRegex(ValueError, "The approval statement is not valid"):
            approve(c, "reviewer", channel="chat", statement=42)
        self.assertEqual("pending", c["approval"]["status"])

    def test_chat_approval_needs_a_non_blank_statement(self):
        for statement in (None, "   "):
            with self.subTest(statement=statement):
                c = segmented()
                with self.assertRaisesRegex(ValueError, "needs --statement"):
                    approve(c, "reviewer", channel="chat", statement=statement)
                self.assertEqual("pending", c["approval"]["status"])

    def test_chat_approval_with_statement_is_recorded(self):
        c = approve(segmented(), "reviewer", channel="chat", statement="you can use it")
        self.assertEqual("approved", c["state"])
        self.assertEqual("you can use it", c["approval"]["statement"])
        self.assertEqual("chat", c["approval"]["channel"])


class RequireFetchTests(unittest.TestCase):
    def test_pending_approval_is_refused(self):
        with self.assertRaisesRegex(ValueError, "There is no valid human approval"):
            require_fetch(segmented())

    def test_stale_signature_is_refused_after_the_segment_moves(self):
        c = approve(segmented(), "reviewer")
        c["segment"]["end_s"] = 9.0
        with self.assertRaisesRegex(ValueError, "There is no valid human approval"):
            require_fetch(c)

    def test_rights_without_evidence_are_refused(self):
        c = approve(segmented(), "reviewer")
        c["rights"]["status"] = "permitted"
        with self.assertRaisesRegex(ValueError, "Record the authorization"):
            require_fetch(c)

    def test_reference_only_source_is_refused(self):
        c = approve(segmented(), "reviewer")
        c["rights"].update(status="permitted", evidence=["CC0 license"])
        with self.assertRaisesRegex(ValueError, "view only"):
            require_fetch(c)

    def test_available_permitted_approved_source_passes(self):
        c = approve(segmented(), "reviewer")
        c["rights"].update(status="permitted", evidence=["CC0 license"])
        c["acquisition"]["status"] = "available"
        require_fetch(c)


class MemoryRefusalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-memory-edges-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ledger = Ledger(self.tmp)
        self.c = candidate("local", "mem", "Memory")
        self.ledger.add(self.c)
        self.path = self.ledger.root / "references.json"

    def test_non_object_references_file_is_refused_and_left_untouched(self):
        self.path.write_text("[1, 2]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "references.json is not valid or not compatible"):
            memory.load_references(self.ledger.root)
        with self.assertRaisesRegex(ValueError, "Keep the file and restore a valid copy"):
            memory.remember(self.ledger, self.c, "rejected", "does not work", "reviewer")
        self.assertEqual("[1, 2]", self.path.read_text(encoding="utf-8"))

    def test_blank_reason_or_owner_is_refused_and_nothing_is_written(self):
        for reason, by in (("  ", "reviewer"), ("does not work", ""), ("", "  ")):
            with self.subTest(reason=reason, by=by):
                with self.assertRaisesRegex(ValueError, "needs a reason and the person responsible"):
                    memory.remember(self.ledger, self.c, "rejected", reason, by)
                self.assertFalse(self.path.exists())

    def test_positive_reference_needs_a_valid_approval(self):
        with self.assertRaisesRegex(ValueError, "Approve this shot"):
            memory.remember(self.ledger, self.c, "approved", "good", "reviewer")
        self.assertFalse(self.path.exists())

    def test_rejected_reference_is_recorded_without_approval(self):
        entry = memory.remember(self.ledger, self.c, "rejected", "does not work", "reviewer")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([entry], data["items"])
        self.assertEqual("rejected", entry["decision"])


if __name__ == "__main__":
    unittest.main()
