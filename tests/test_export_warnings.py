"""The warnings of an export: each clip that it leaves out."""

import unittest
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_export_plan import ExportPlanTestCase, build, fake_resolver, full_project

from getbrolls import delivery


class LeftOutTests(ExportPlanTestCase):
    """The same clips that `deliver` leaves out, with the same reasons."""

    def warnings_with(self, change):
        """The warnings about clips that were left out, after `change` in the items of the project; and the plan."""

        def maker(root):
            plan, items = full_project(root)
            change(items)
            return plan, items

        result, _ = build(self.root, maker, resolve_media=fake_resolver([]))
        return [text for text in result["warnings"] if "left out of the export" in text], result

    def assert_left_out(self, ident, reason, change):
        found, result = self.warnings_with(change)
        self.assertEqual(1, len([text for text in found if f"clip {ident} " in text]), found)
        self.assertIn(f"c02: clip {ident} left out of the export ({reason}", " ".join(found))
        self.assertNotIn(f"clip:{ident}", result["media"])

    def test_a_rejected_clip_and_one_that_changed_are_named(self):
        found, result = self.warnings_with(lambda _items: None)
        self.assertEqual(2, len(found), found)
        self.assertIn("clip pexels:3 left out of the export (the candidate was rejected", found[0])
        self.assertIn("clip pexels:4 left out of the export (the clip in the project is missing", found[1])
        self.assertEqual({"clip:pexels:1", "clip:pixabay:2"}, {ref for ref in result["media"] if ref[:5] == "clip:"})

    def test_a_clip_that_nobody_approved_is_named(self):
        self.assert_left_out(
            "pexels:1",
            "no approval covers this shot",
            lambda items: items[0].update(approval={"status": "pending"}),
        )

    def test_a_photo_that_is_not_the_approved_one_is_named(self):
        def another_photo(items):
            items[0].update(media={"kind": "image"}, local_sha256="1" * 64)
            items[0]["output"]["sha256"] = "2" * 64

        self.assert_left_out("pexels:1", "the collected photo `c02-a.mp4` is not the one", another_photo)

    def test_a_clip_of_a_beat_that_the_script_retired_is_named(self):
        with mock.patch("getbrolls.brief.retired_beat_ids", return_value={"c02"}):
            self.assert_left_out("pexels:1", delivery.RETIRED_REASON, lambda _items: None)


if __name__ == "__main__":
    unittest.main()
