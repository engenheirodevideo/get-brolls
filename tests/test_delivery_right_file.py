"""`entrega/` when a clip leaves a beat, when the original is the damaged file, and the index that tells the person so.

Nothing that `deliver` left counts as an edit of the person, `ORIGEM.md` describes the media next to it,
and no message suggests deleting what may be the only good copy.
"""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _logs import Rows
from _portable import unlink_frozen
from test_delivery_safety import SUGGESTS_DELETING, _brief_with_target, _change_item, fetched, project

from getbrolls import delivery
from getbrolls.commands import mark_rejected
from getbrolls.layout import ClipConflictError
from getbrolls.ledger import Ledger, digest
from getbrolls.models import approve
from getbrolls.status_report import deliver_report, status_report

COPIES = {"GB_DELIVERY_COPY": "1"}
NAMES = ("a", "b", "c")


def clip(name):
    return f"clips/{name}.mp4"


class DeliveryCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gb-right-")  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()

    def same_beat(self, *names):
        """The delivered clips `names`, all in the only beat of BRIEF.md: the folder name never changes."""
        beat = _brief_with_target(self.tmp, "Main stage")
        items = [
            fetched(name, f"Title {name}", shot=beat, clip=clip(name), sheet=f"previews/{name}.jpg") for name in names
        ]
        project(self.tmp, items)
        return delivery.build_delivery(self.tmp)

    def folder(self):
        """The beat folder. Next to the one of an earlier target, which stays when it has notes, it is the last one."""
        return max(path for path in (self.tmp / "entrega").iterdir() if path.is_dir())

    def left_behind(self):
        """{number of the name: (media, sheet, title in ORIGEM.md)} of the beat folder."""
        found = {}
        for path in sorted(self.folder().glob("*.mp4")):
            tail = path.stem[len(self.folder().name) :]
            origin = (self.folder() / f"ORIGEM{tail}.md").read_text(encoding="utf-8")
            title = re.search(r"^- Title at the source: (.*)$", origin, re.MULTILINE)
            sheet = self.folder() / f"contact-sheet{tail}.jpg"
            found[tail] = (path.read_bytes(), sheet.read_bytes(), title and title[1])
        return found

    def expected(self, *names):
        return {
            "" if number == 1 else f"-{number}": (
                f"content of {clip(name)}".encode(),
                f"content of previews/{name}.jpg".encode(),
                f"Title {name}",
            )
            for number, name in enumerate(names, start=1)
        }

    def index(self):
        return (self.tmp / "entrega" / "README.md").read_text(encoding="utf-8")

    def refused(self):
        """The message of a `deliver` that fails, the same as the one of the dry run."""
        planned = delivery.build_delivery(self.tmp, dry_run=True)
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(self.tmp)
        self.assertEqual([str(caught.exception)], planned["conflicts"])
        return str(caught.exception)


class ClipThatLeavesTheBeatTests(DeliveryCase):
    def leaves(self, name):
        _change_item(self.tmp, clip(name), lambda c: mark_rejected(c, "not this one"))

    def test_the_next_clip_takes_its_names_with_its_own_sheet_and_origin(self):
        for env in ({}, COPIES):
            for gone in NAMES:
                with self.subTest(env=env, gone=gone), patch.dict(os.environ, env):
                    self.setUp()
                    self.same_beat(*NAMES)
                    self.leaves(gone)
                    self.assertNotIn("conflicts", delivery.build_delivery(self.tmp, dry_run=True))
                    left = [name for name in NAMES if name != gone]
                    for _ in range(2):  # the second run changes nothing
                        report = delivery.build_delivery(self.tmp)
                        self.assertEqual((2, []), (len(report["items"]), report["kept"]))
                        self.assertEqual(self.expected(*left), self.left_behind())

    def test_a_delivery_that_an_earlier_version_left_halfway_is_put_right(self):
        """Up to 2.6.5: the second clip already has the first name, and the sheet and the ORIGEM.md are of the first."""
        self.same_beat("a", "b")
        self.leaves("a")
        media = self.folder() / f"{self.folder().name}.mp4"
        unlink_frozen(media)
        os.link(self.tmp / "brolls" / clip("b"), media)
        delivery.build_delivery(self.tmp)
        self.assertEqual(self.expected("b"), self.left_behind())

    def test_the_name_taken_is_no_longer_a_delivery_of_the_clip_that_left(self):
        """Approved again, that clip has to be delivered again: its old name in `entrega/` holds another clip."""
        self.same_beat("a", "b")
        ident = self.leaves("a") or next(c["id"] for c in Ledger(self.tmp).data["items"] if c["source_id"] == "a")
        delivery.build_delivery(self.tmp)
        ledger = Ledger(self.tmp)
        c = ledger.get(ident)
        self.assertNotIn("delivery", c)
        approve(c, "reviewer", "chat", "use it after all")
        c["output"].update(path=clip("a"), verified=True)
        ledger.save("fixture", c)
        self.assertEqual("deliver", status_report(ledger)["summary"]["do"]["step"])
        delivery.build_delivery(self.tmp)
        self.assertEqual(self.expected("a", "b"), self.left_behind())

    def test_notes_on_the_sheet_keep_the_clip_and_the_origin_that_are_next_to_it(self):
        """The next clip does not come in beside the sheet of another shot: the earlier set stays, each file of it."""
        for env in ({}, COPIES):
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.setUp()
                self.same_beat("a", "b")
                sheet = self.folder() / "contact-sheet.jpg"
                sheet.unlink()
                sheet.write_bytes(b"NOTES OF THE PERSON")
                before = self.expected("a", "b")
                before[""] = (before[""][0], b"NOTES OF THE PERSON", before[""][2])
                self.leaves("a")
                for _ in range(2):
                    message = self.refused()
                    self.assertIn("contact-sheet.jpg", message)
                    self.assertNotIn(".mp4", message)
                    self.assertEqual(before, self.left_behind())
                table, conflicts = self.index().split("## Conflicts", 1)
                self.assertNotIn(f"{self.folder().name}.mp4", table)
                self.assertIn(f"- `{self.folder().name}/contact-sheet.jpg`", conflicts)
                self.assertNotIn(".mp4", conflicts)
                sheet.rename(self.tmp / "my notes.jpg")
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("b"), self.left_behind())

    def test_notes_on_a_sheet_that_leaves_the_plan_keep_its_clip_and_its_origin(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a", "b")
            sheet = self.folder() / "contact-sheet-2.jpg"
            sheet.write_bytes(b"NOTES OF THE PERSON")
            before = self.left_behind()
            self.leaves("b")
            for _ in range(2):
                message = self.refused()
                self.assertIn("contact-sheet-2.jpg is no longer in the delivery plan", message)
                self.assertEqual(before, self.left_behind())
            sheet.rename(self.tmp / "my notes.jpg")  # what the message says to do
            delivery.build_delivery(self.tmp)
            self.assertEqual(self.expected("a"), self.left_behind())


class DamagedOriginalTests(DeliveryCase):
    """The clip of the project changed, and the file in `entrega/` is the one that is still good."""

    def damage(self, name="a"):
        original = self.tmp / "brolls" / clip(name)
        original.chmod(0o644)
        original.write_bytes(b"cut in half")
        return original

    def delivered_copy(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a")
        return next(self.folder().glob("*.mp4"))

    def test_the_intact_copy_is_kept_and_brings_the_original_back(self):
        media = self.delivered_copy()
        original = self.damage()
        with patch.dict(os.environ, COPIES), self.assertLogs("getbrolls.delivery", "WARNING") as cm:
            message = self.refused()
        # Of the dry run and of the real one.
        self.assertEqual(["clip_changed"] * 2, [row["kind"] for row in Rows(cm).all("deliver_conflict")])
        conflicts = self.index().split("## Conflicts", 1)[1]
        for text in (message, conflicts):
            self.assertIn(media.name, text)
            self.assertIn("brolls/clips/a.mp4", text)
            self.assertIn("is the intact copy", text)
            self.assertNotRegex(text, SUGGESTS_DELETING)
            self.assertNotIn("your edit", text)
        self.assertEqual(b"content of clips/a.mp4", media.read_bytes())
        original.write_bytes(media.read_bytes())  # what the message says to do
        with patch.dict(os.environ, COPIES):
            self.assertEqual(1, len(delivery.build_delivery(self.tmp)["items"]))
        self.assertNotIn("## Conflicts", self.index())

    def test_after_verify_the_copy_that_left_the_plan_gets_the_same_advice(self):
        media = self.delivered_copy()
        self.damage()
        _change_item(self.tmp, clip("a"), lambda c: c["output"].update(verified=False))
        message = self.refused()
        self.assertIn("is the intact copy", message)
        self.assertIn("brolls/clips/a.mp4", message)
        self.assertNotIn("your edit", message)
        self.assertEqual(b"content of clips/a.mp4", media.read_bytes())

    def test_a_name_that_another_clip_takes_may_hold_the_last_good_copy(self):
        """The first clip left the plan with its original damaged or gone: the second one does not call it an edit."""
        for missing in (False, True):
            with self.subTest(missing=missing), patch.dict(os.environ, COPIES):
                self.setUp()
                self.same_beat("a", "b")
                media = self.folder() / f"{self.folder().name}.mp4"
                original = self.damage()
                if missing:
                    original.unlink()
                _change_item(self.tmp, clip("a"), lambda c: c["output"].update(verified=False))
                with self.assertLogs("getbrolls.delivery", "WARNING") as cm:
                    message = self.refused()
                kinds = {row["kind"] for row in Rows(cm).all("deliver_conflict")}
                self.assertEqual({"clip_missing" if missing else "clip_changed"}, kinds)
                self.assertIn("The clip brolls/clips/a.mp4 " + ("is missing" if missing else "changed"), message)
                self.assertIn("is the intact copy", message)
                self.assertNotRegex(message, SUGGESTS_DELETING)
                self.assertEqual(b"content of clips/a.mp4", media.read_bytes())
                original.write_bytes(media.read_bytes())  # what the message says to do
                _change_item(self.tmp, clip("a"), lambda c: c["output"].update(verified=True))
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("a", "b"), self.left_behind())

    def test_an_edited_copy_of_a_damaged_original_is_kept_too(self):
        media = self.delivered_copy()
        media.write_bytes(b"the cut of the person")
        self.damage()
        message = self.refused()
        self.assertIn("may be your edit", message)
        self.assertIn("The clip brolls/clips/a.mp4 changed", message)
        self.assertNotRegex(message, SUGGESTS_DELETING)
        self.assertEqual(b"the cut of the person", media.read_bytes())

    def test_with_an_intact_original_the_edit_is_named_as_before(self):
        media = self.delivered_copy()
        media.write_bytes(b"the cut of the person")
        self.assertIn("it looks like your edit", self.refused())

    def test_a_record_without_a_digest_proves_nothing_and_stays_out(self):
        """A manifest written by hand, or by somebody else: nothing shows that the file is the approved cut."""
        media = self.delivered_copy()
        kept = media.read_bytes()
        self.damage()
        _change_item(self.tmp, clip("a"), lambda c: c["output"].update(sha256=None))
        message = self.refused()
        self.assertIn("has no sha256 in its record", message)
        self.assertIn("run `verify` and then `fetch --candidate", message)
        self.assertEqual(kept, media.read_bytes())


class IndexTests(DeliveryCase):
    def test_a_conflict_is_the_next_step_and_never_all_done(self):
        """And the only clip is not "not collected": it is in conflict."""
        with patch.dict(os.environ, COPIES):
            self.same_beat("a")
            next(self.folder().glob("*.mp4")).write_bytes(b"the cut of the person")
            with self.assertRaises(ValueError):
                deliver_report(Ledger(self.tmp), None)
        index = self.index()
        self.assertIn(delivery.CONFLICT_NEXT, index.split("## Next step", 1)[1])
        self.assertNotIn("All done", index)
        self.assertNotIn("no clip collected", index)

    def test_two_different_copies_of_a_clip_are_in_the_index(self):
        self.same_beat("a")
        two_copies = ClipConflictError("The clip clips/a.mp4 exists in broll/ and brolls/clips/")
        with patch.object(delivery, "_clip_source", side_effect=two_copies):
            _change_item(self.tmp, clip("a"), lambda c: c["output"].update(verified=False))
            with self.assertRaises(ValueError):
                delivery.build_delivery(self.tmp)
        conflicts = self.index().split("## Conflicts", 1)[1]
        self.assertIn("local:a", conflicts)
        self.assertIn("exists in broll/ and brolls/clips/", conflicts)


class RecordedSheetTests(DeliveryCase):
    def test_the_record_still_has_the_digest_of_the_sheet_that_deliver_left(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a")
            sheet = self.folder() / "contact-sheet.jpg"
            left = digest(sheet)
            sheet.write_bytes(b"NOTES OF THE PERSON")
            self.refused()
        record = Ledger(self.tmp).data["items"][0]["delivery"]
        self.assertEqual(("copy", left), (record["method"], record["sheet_sha256"]))


if __name__ == "__main__":
    unittest.main()
