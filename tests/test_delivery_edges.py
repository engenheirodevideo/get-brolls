"""Edges of `deliver`: swept record, the person's symlink, a dry run that sees the emptied folder, thaw on a link."""

import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _delivery_modes import SYMLINK, delivery_mode
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _portable import link_target, unlink_frozen
from _symlink import needs_symlink
from test_delivery_safety import fetched, project

from getbrolls import delivery, delivery_sweep
from getbrolls.ledger import Ledger, digest


def media_of(tmp):
    """The media file of the only delivered beat."""
    return next(p for p in (Path(tmp) / delivery.DELIVERY_DIR).rglob("*.mp4"))


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gb-dedges-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class SweptItemForgetsItsRecordTests(TempCase):
    def test_item_that_stops_being_deliverable_loses_its_record_with_its_files(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening"), fetched("b", "Table", shot="closing")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        self.assertTrue(all("delivery" in c for c in Ledger(self.tmp).data["items"]))
        gone = Ledger(self.tmp)
        victim = next(c for c in gone.data["items"] if c["shot"] == "opening")
        victim["output"]["verified"] = False
        gone.save_many("test", [victim])
        report = delivery.build_delivery(self.tmp)
        self.assertTrue(any("opening" in rel for rel in report["removed"]))
        items = {c["shot"]: c for c in Ledger(self.tmp).data["items"]}
        self.assertNotIn("delivery", items["opening"])
        self.assertIn("delivery", items["closing"])

    def test_item_whose_edited_file_is_kept_keeps_its_record(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        media = media_of(self.tmp)
        unlink_frozen(media)
        media.write_bytes(b"edit by the person")
        again = Ledger(self.tmp)
        item = again.data["items"][0]
        item["output"]["verified"] = False
        again.save_many("test", [item])
        with self.assertRaises(ValueError):
            delivery.build_delivery(self.tmp)
        self.assertEqual(b"edit by the person", media.read_bytes())
        self.assertIn("delivery", Ledger(self.tmp).data["items"][0])

    def test_dry_run_never_touches_the_record(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        again = Ledger(self.tmp)
        item = again.data["items"][0]
        item["output"]["verified"] = False
        again.save_many("test", [item])
        delivery.build_delivery(self.tmp, dry_run=True)
        self.assertIn("delivery", Ledger(self.tmp).data["items"][0])


class DryRunSeesTheEmptiedFolderTests(TempCase):
    def unverify_first(self):
        again = Ledger(self.tmp)
        item = next(c for c in again.data["items"] if c["shot"] == "opening")
        item["output"]["verified"] = False
        again.save_many("test", [item])

    def test_dry_run_removed_equals_the_real_run_removed(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening"), fetched("b", "Table", shot="closing")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        self.unverify_first()
        planned = delivery.build_delivery(self.tmp, dry_run=True)
        real = delivery.build_delivery(self.tmp)
        self.assertEqual(sorted(real["removed"]), sorted(planned["removed"]))
        self.assertTrue(any("/" not in rel and "opening" in rel for rel in real["removed"]), real["removed"])

    def test_dry_run_keeps_a_folder_that_still_holds_the_persons_file(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        folder = media_of(self.tmp).parent
        (folder / "note.txt").write_text("mine", encoding="utf-8")
        self.unverify_first()
        planned = delivery.build_delivery(self.tmp, dry_run=True)
        real = delivery.build_delivery(self.tmp)
        self.assertNotIn(folder.name, planned["removed"])
        self.assertEqual(sorted(real["removed"]), sorted(planned["removed"]))


@needs_symlink
class UserSymlinkInAPlannedSlotTests(TempCase):
    def user_link(self):
        ledger = project(self.tmp, [fetched("a", "Stage", shot="opening")])
        delivery.build_delivery(self.tmp, ledger=ledger)
        media = media_of(self.tmp)
        mine = Path(self.tmp) / "my-edit.mp4"
        mine.write_bytes(b"my edit")
        unlink_frozen(media)
        media.symlink_to(mine)
        return media, mine, ledger

    def test_deliver_refuses_to_replace_a_link_to_the_persons_own_file(self):
        media, mine, _ = self.user_link()
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(self.tmp)
        self.assertIn("it looks like your edit", str(caught.exception))
        self.assertTrue(media.is_symlink())
        self.assertEqual(mine.resolve(), media.resolve())
        self.assertEqual(b"my edit", mine.read_bytes())

    def test_dry_run_reports_the_same_conflict_without_touching_the_link(self):
        media, _, _ = self.user_link()
        planned = delivery.build_delivery(self.tmp, dry_run=True)
        self.assertTrue(any("it looks like your edit" in c for c in planned["conflicts"]), planned.get("conflicts"))
        self.assertTrue(media.is_symlink())

    def test_the_link_that_deliver_made_gives_way_to_the_new_cut(self):
        """Also when the earlier cut is no longer there, and the link leads nowhere."""
        for gone in (False, True):
            with self.subTest(gone=gone), delivery_mode(SYMLINK):
                self.setUp()
                ledger = project(self.tmp, [fetched("a", "Stage", shot="opening")])
                delivery.build_delivery(self.tmp)
                media, older = media_of(self.tmp), ledger.root / "clips" / "x.mp4"
                self.assertEqual(older, link_target(media))
                newer = older.with_name("x-r2.mp4")
                newer.write_bytes(b"the new cut")
                ledger = Ledger(self.tmp)
                ledger.data["items"][0]["output"].update(path="clips/x-r2.mp4", sha256=digest(newer))
                ledger.save_many("test", ledger.data["items"])
                if gone:
                    unlink_frozen(older)
                delivery.build_delivery(self.tmp)
                self.assertEqual(newer, link_target(media))
                self.assertEqual(gone, not older.exists())

    def test_a_link_to_another_clip_or_to_no_clip_is_the_persons_in_a_delivery_of_hardlinks(self):
        media, _, ledger = self.user_link()
        older = ledger.root / "clips" / "old.mp4"
        older.write_bytes(b"old revision")
        for target in (older, ledger.root / "clips" / "gone.mp4"):
            with self.subTest(target=target.name):
                media.unlink()
                media.symlink_to(target)
                with self.assertRaises(ValueError) as caught:
                    delivery.build_delivery(self.tmp)
                self.assertIn(media.name, str(caught.exception))
                self.assertEqual(target, link_target(media))

    def test_a_link_to_a_file_that_is_not_there_now_is_still_the_persons(self):
        """The media of the person may be on a disk that is not connected: in the plan and out of it, the link stays."""
        media, _, ledger = self.user_link()
        media.unlink()
        media.symlink_to(Path(self.tmp) / "disk" / "cut.mp4")
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(self.tmp)
        self.assertIn("it looks like your edit", str(caught.exception))
        self.assertTrue(media.is_symlink())
        item = ledger.data["items"][0]
        item["output"]["verified"] = False
        ledger.save_many("test", [item])
        with self.assertRaises(ValueError) as caught:
            delivery.build_delivery(self.tmp)
        self.assertIn(media.name, str(caught.exception))
        self.assertTrue(media.is_symlink())

    def test_a_link_to_a_file_with_the_same_bytes_is_the_persons_too(self):
        media, mine, _ = self.user_link()
        mine.write_bytes(b"content of clips/y.mp4")
        (Path(self.tmp) / "brolls" / "clips" / "y.mp4").write_bytes(b"content of clips/y.mp4")
        with self.assertRaises(ValueError):
            delivery.build_delivery(self.tmp)
        self.assertEqual(mine.resolve(), media.resolve())


@needs_symlink
@unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder it cannot write to")
class ThawUnlinkNeverFollowsALinkTests(TempCase):
    def test_a_failed_unlink_of_a_link_leaves_the_clip_mode_alone(self):
        clip = Path(self.tmp) / "clip.mp4"
        clip.write_bytes(b"clip")
        clip.chmod(0o444)
        folder = Path(self.tmp) / "folder"
        folder.mkdir()
        link = folder / "link.mp4"
        link.symlink_to(clip)
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        with self.assertRaises(PermissionError):
            delivery_sweep.thaw_unlink(link)
        self.assertEqual(0o444, stat.S_IMODE(clip.stat().st_mode))
        self.assertTrue(link.is_symlink())


@needs_symlink
@unittest.skipUnless(os.chmod in os.supports_follow_symlinks, "needs to change the mode of the link itself (lchmod)")
class ThawUnlinkOfAReadOnlyLinkTests(TempCase):
    """On Windows the link has a read-only attribute of its own (the `chmod` before 3.13 sets it there), and it blocks
    the `unlink`. Simulated with the mode of the link itself (`lstat`) and an `unlink` that refuses while the link is
    not writable."""

    def test_a_read_only_link_is_thawed_on_itself_and_removed_and_the_clip_stays_frozen(self):
        clip = Path(self.tmp) / "clip.mp4"
        clip.write_bytes(b"clip")
        clip.chmod(0o444)
        self.addCleanup(clip.chmod, 0o644)
        link = Path(self.tmp) / "link.mp4"
        link.symlink_to(clip)
        link.chmod(0o444, follow_symlinks=False)
        real_unlink = Path.unlink
        refused = []

        def windows_unlink(path, *args, **kwargs):
            if not os.lstat(path).st_mode & stat.S_IWRITE:
                refused.append(path.name)
                raise PermissionError(13, "Access is denied", str(path))
            return real_unlink(path, *args, **kwargs)

        with (
            patch.object(delivery_sweep, "LINK_ATTRIBUTES", True),
            patch.object(Path, "unlink", autospec=True, side_effect=windows_unlink),
        ):
            delivery_sweep.thaw_unlink(link)
        self.assertEqual(["link.mp4"], refused)
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(0o444, stat.S_IMODE(clip.stat().st_mode))


if __name__ == "__main__":
    unittest.main()
