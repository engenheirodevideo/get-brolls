"""`status` when `deliver` cannot finish: it says what is in the way instead of asking for the same command again."""

import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _symlink import needs_symlink
from test_delivery_safety import fetched, project
from test_status import snapshot


class DeliveryStoppedTests(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "video"
        project(
            self.root,
            [
                fetched(name, "Stage", shot="opening", clip=f"clips/{name}.mp4", sheet=f"previews/{name}.jpg")
                for name in ("a", "b")
            ],
        )

    def summary(self):
        return run_cli("status", project=self.root)["summary"]

    def test_a_file_of_the_person_in_the_way_is_the_next_step_until_it_moves(self):
        planned = self.root / run_cli("deliver", "--dry-run", project=self.root)["items"][0]["path"]
        self.assertFalse(self.summary()["do"]["blocking_human"])
        planned.parent.mkdir(parents=True)
        planned.write_bytes(b"an edit of the person")
        refused = run_cli("deliver", project=self.root, expect=1)["error"]
        before = snapshot(self.root)
        summary = self.summary()
        self.assertEqual(before, snapshot(self.root))
        do = summary["do"]
        self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]))
        for text in (do["why"], do["for_human"], summary["next"]):
            self.assertIn(refused, text)
        self.assertIn(" deliver --project ", do["command"])
        planned.rename(planned.with_name("mine.mp4"))
        do = self.summary()["do"]
        self.assertEqual(("deliver", False), (do["step"], do["blocking_human"]))
        self.assertNotIn("already exists", do["why"])
        run_cli("deliver", project=self.root)
        self.assertEqual("done", self.summary()["do"]["step"])

    @needs_symlink
    def test_a_delivery_folder_that_is_a_link_is_said_too(self):
        elsewhere = self.root.parent / "elsewhere"
        elsewhere.mkdir()
        (self.root / "entrega").symlink_to(elsewhere, target_is_directory=True)
        refused = run_cli("deliver", project=self.root, expect=1)["error"]
        do = self.summary()["do"]
        self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]))
        self.assertIn(refused, do["why"])

    def test_a_file_in_the_place_of_a_folder_is_named_until_it_moves(self):
        planned = self.root / run_cli("deliver", "--dry-run", project=self.root)["items"][0]["path"]
        for place in (self.root / "entrega", planned.parent):
            with self.subTest(place=place.name):
                place.parent.mkdir(exist_ok=True)
                place.write_bytes(b"a file of the person")
                refused = run_cli("deliver", project=self.root, expect=1)["error"]
                self.assertIn(f"{place.name} is a file, and `deliver` needs a folder with that name", refused)
                do = self.summary()["do"]
                self.assertEqual(("deliver", True), (do["step"], do["blocking_human"]))
                self.assertIn(refused, do["why"])
                self.assertEqual(1, do["why"].count("needs a folder with that name"))
                self.assertEqual(b"a file of the person", place.read_bytes())
                place.unlink()
        run_cli("deliver", project=self.root)
        self.assertEqual("done", self.summary()["do"]["step"])


if __name__ == "__main__":
    unittest.main()
