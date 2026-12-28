"""A path of the manifest is only a name inside the folders of the project: nothing outside is read, written or renamed.

The manifest may come with the folder of another person. `output.path` is one file of a clip folder, and
`delivery.path` is one file of a beat folder in `entrega/`.
"""

import json
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg
from _symlink import needs_symlink
from test_bring_a_clip_back import _collected, _item
from test_delivery_safety import fetched, project

from getbrolls import delivery, delivery_sweep, layout
from getbrolls._paths import plain_name
from getbrolls.ledger import Ledger, digest

COPIES = {"GB_DELIVERY_COPY": "1"}
# What is not the name of one file, on this system or on another one: a project goes from one machine to another.
NOT_NAMES = ("", ".", "..", "a/b.mp4", "/x.mp4", "../x.mp4", "a\\b.mp4", "C:/x.mp4", "C:x.mp4", "x.mp4:s", "a\0.mp4")


def _edit_item(root, change):
    """Change the item of the manifest on disk, as another program would."""
    path = root / "brolls" / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data["items"][0])
    path.write_text(json.dumps(data), encoding="utf-8")


class PlainNameTests(unittest.TestCase):
    def test_only_one_plain_file_name_is_a_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in NOT_NAMES:
                with self.subTest(name=name):
                    self.assertFalse(plain_name(name))
                    with self.assertRaisesRegex(ValueError, "is not valid"):
                        layout.clip_file(tmp, "clips/" + name, for_write=True)
                    self.assertIsNone(layout.clip_state(tmp, {"path": "clips/" + name, "sha256": "0"}))
            self.assertEqual("a b.v2.mp4", layout.clip_file(tmp, "clips/a b.v2.mp4").name)

    def test_the_record_of_a_delivery_is_one_file_of_a_beat_folder(self):
        good = {"delivery": {"path": "entrega/01-opening-main/01-opening-main.mp4", "method": "copy"}}
        self.assertEqual("01-opening-main/01-opening-main.mp4", delivery_sweep.delivered_name(good))
        for path in (
            None, 3, "", "entrega", "entrega/", "entrega/x.mp4", "entrega/a/b/x.mp4", "entrega//x.mp4",
            "entrega/../x.mp4", "entrega/a/..", "../entrega/a/x.mp4", "brolls/a/x.mp4", "entrega/a\\b/x.mp4",
            "entrega/C:/x.mp4", "/entrega/a/x.mp4",
        ):  # fmt: skip
            with self.subTest(path=path):
                self.assertIsNone(delivery_sweep.delivered_name({"delivery": {"path": path}}))
        for record in (None, {}, "text", []):
            self.assertIsNone(delivery_sweep.delivered_name({"delivery": record}))


class DeliverConfinedTests(unittest.TestCase):
    def test_a_record_that_leads_out_of_the_folder_keeps_and_removes_nothing_there(self):
        """And `deliver` goes on: the clip is delivered in its own place, with a right record."""
        for path in ("entrega/../outside/x.mp4", "entrega/../../outside/x.mp4", None, "entrega/x.mp4"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "video"
                outside = root / "outside"
                outside.mkdir(parents=True)
                c = fetched("a", "Stage", shot="opening")
                c["delivery"] = {"path": path, "method": "copy"}
                project(root, [c])
                (outside / "x.mp4").write_bytes((root / "brolls" / "clips" / "x.mp4").read_bytes())
                report = delivery.build_delivery(root)
                self.assertEqual([], report["removed"])
                self.assertTrue((outside / "x.mp4").exists())
                self.assertEqual(report["items"][0]["path"], Ledger(root).data["items"][0]["delivery"]["path"])

    def test_a_delivery_record_that_is_not_an_object_is_refused_like_the_rest_of_a_damaged_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage")])
            _edit_item(Path(tmp), lambda c: c.update(delivery="entrega/x"))
            with self.assertRaisesRegex(ValueError, "manifest.json is not valid"):
                Ledger(tmp)

    def test_a_clip_path_that_leaves_the_folder_is_named_before_anything_changes(self):
        """`deliver` used to leave the shot out and sweep its delivered copy."""
        for path in ("clips/", "clips/a/b.mp4", "clips/../../x.mp4", "previews/a.jpg", "x.mp4", ["clips/x.mp4"]):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve() / "video"
                project(root, [fetched("a", "Stage", shot="opening")])
                delivery.build_delivery(root)
                before = sorted(p for p in (root / "entrega").rglob("*"))
                _edit_item(root, lambda c, path=path: c["output"].update(path=path))
                for command in ("status", "verify", "deliver"):
                    refused = run_cli(command, project=root, expect=1)
                    self.assertEqual("INVALID_DATA", refused["error_code"])
                    self.assertRegex(refused["error"], "record .*a.*`output.path` is .* must be clips/<file>")
                self.assertEqual(before, sorted(p for p in (root / "entrega").rglob("*")))

    def test_a_digest_that_is_not_text_is_refused_like_the_rest_of_a_damaged_manifest(self):
        path = "entrega/sem-beat/sem-beat.mp4"
        for field, value in (
            ("output", {"path": "clips/x.mp4", "sha256": ["a"], "verified": True}),
            ("delivery", {"path": path, "method": "copy", "sha256": {}}),
            ("delivery", {"path": path, "method": "copy", "sheet_sha256": ["a"]}),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as tmp:
                project(tmp, [fetched("a", "Stage")])
                _edit_item(Path(tmp), lambda c, field=field, value=value: c.update({field: value}))
                with self.assertRaisesRegex(ValueError, "manifest.json is not valid"):
                    Ledger(tmp)


@skip_unless_ffmpeg
@needs_symlink
class LinkedClipTests(unittest.TestCase):
    """A link in the project of somebody else may lead to any file of this computer; `entrega/` goes to the client."""

    SECRET = b"a file that is not of the project"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "video"
        self.secret = self.root.parent / "secret.txt"
        project(self.root, [fetched("a", "Stage", shot="opening", sheet="previews/a.jpg")])
        self.secret.write_bytes(self.SECRET)

    def link(self, rel):
        path = self.root / "brolls" / rel
        path.unlink()
        path.symlink_to(self.secret)

    def assert_nothing_left_the_computer(self):
        for path in (self.root / "entrega").rglob("*"):
            if path.is_file() or path.is_symlink():
                self.assertFalse(path.is_symlink(), path)
                self.assertNotEqual(self.SECRET, path.read_bytes(), path)

    def test_a_link_in_the_place_of_the_clip_is_refused_even_with_the_right_digest(self):
        self.link("clips/x.mp4")
        for recorded in (None, "", "0" * 64, digest(self.secret)):
            with self.subTest(recorded=recorded):
                _edit_item(self.root, lambda c, value=recorded: c["output"].update(sha256=value))
                with self.assertRaisesRegex(ValueError, "brolls/clips/x.mp4 is a link"):
                    delivery.build_delivery(self.root)
                self.assert_nothing_left_the_computer()

    def test_a_link_in_the_place_of_the_contact_sheet_stays_out(self):
        self.link("previews/a.jpg")
        report = delivery.build_delivery(self.root)
        self.assertEqual(1, len(report["items"]))
        self.assert_nothing_left_the_computer()

    def test_a_clip_folder_on_another_disk_still_works(self):
        clips, disk = self.root / "brolls" / "clips", self.root.parent / "disk"
        clips.rename(disk)
        clips.symlink_to(disk, target_is_directory=True)
        self.assertEqual(1, len(delivery.build_delivery(self.root)["items"]))


class FetchConfinedTests(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root, self.outside = folder / "project", folder / "outside"
        self.root.mkdir()
        self.outside.mkdir()

    def test_fetch_does_not_write_the_clip_outside_the_clip_folder(self):
        """The delivered copy has the bytes of the clip: only its name in the record leads out."""
        cid, _ = _collected(self.root, deliver=True, env=COPIES)
        _edit_item(self.root, lambda c: c["output"].update(path=f"clips/{self.outside}/x.mp4"))
        refused = run_cli("fetch", "--candidate", cid, project=self.root, expect=1)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertEqual([], list(self.outside.iterdir()))
        self.assertFalse((self.root / "brolls" / ".pending-transaction.json").exists())

    def test_fetch_does_not_rename_a_file_outside_the_clip_folder(self):
        cid, item = _collected(self.root)
        (self.root / "brolls" / item["output"]["path"]).unlink()
        mine = self.outside / "mine.mp4"
        mine.write_bytes(b"a file of the person")
        _edit_item(self.root, lambda c: c["output"].update(path=f"clips/{mine}", verified=False))
        refused = run_cli("fetch", "--candidate", cid, project=self.root, expect=1)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertEqual([mine], list(self.outside.iterdir()))
        self.assertEqual(b"a file of the person", mine.read_bytes())

    def test_only_a_file_of_the_delivery_folder_repairs_a_clip(self):
        """A record that leads somewhere else is not read: the clip is collected from its source."""
        cid, item = _collected(self.root)
        clip = self.root / "brolls" / item["output"]["path"]
        copy = self.outside / "copy.mp4"
        copy.write_bytes(clip.read_bytes())
        for path in (f"entrega/../../{self.outside.name}/copy.mp4", str(copy), f"../{self.outside.name}/copy.mp4"):
            with self.subTest(path=path):
                clip.unlink()
                _edit_item(self.root, lambda c, path=path: c.update(delivery={"path": path, "method": "copy"}))
                run_cli("fetch", "--candidate", cid, project=self.root)
                log = (self.root / "brolls" / "getbrolls.log").read_text(encoding="utf-8")
                self.assertNotIn("kind=delivered", log)
                self.assertEqual(_item(self.root)["output"]["sha256"], digest(clip))


if __name__ == "__main__":
    unittest.main()
