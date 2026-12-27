"""A beat without `target` uses the title of the candidate as the folder name, without breaking the delivery.

A real YouTube title such as "AC/DC live" has a slash: passed raw to the path guard, it
brought down the `deliver` of the whole project. The folder name comes from the slug of the
title; the real title stays in ORIGEM.md.
"""

import json
import re
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_delivery import ROOT, fetched, project

from getbrolls import delivery


class TitleWithSlashBecomesASafeFolder(unittest.TestCase):
    def test_a_title_with_a_slash_is_slugged_and_kept_in_origem(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("acdc", "AC/DC live", shot="show", clip="clips/acdc.mp4", sheet="previews/a.jpg")])
            report = delivery.build_delivery(tmp)
            root = Path(tmp) / "entrega"
            folders = [p.name for p in root.iterdir() if p.is_dir()]
            self.assertEqual(["01-show-ac-dc-live"], folders)
            origin = (root / folders[0] / "ORIGEM.md").read_text(encoding="utf-8")
            self.assertIn("AC/DC live", origin)
            self.assertEqual(1, len(report["items"]))

    def test_a_title_with_parent_refs_is_slugged_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(
                tmp, [fetched("dots", "../ saída .. final", shot="end", clip="clips/d.mp4", sheet="previews/d.jpg")]
            )
            delivery.build_delivery(tmp)
            folders = [p.name for p in (Path(tmp) / "entrega").iterdir() if p.is_dir()]
        self.assertEqual(["01-end-saida-final"], folders)

    def test_a_plain_title_keeps_the_same_folder_name_as_before(self):
        self.assertEqual(
            delivery.beat_dir_name(1, "show", "Main stage"),
            delivery.beat_dir_name(1, "show", delivery.slug("Main stage")),
        )

    def test_a_brief_target_with_a_slash_is_slugged_without_error(self):
        # The `target` of the BRIEF ("before/after") is free text too.
        with tempfile.TemporaryDirectory() as tmp:
            raw = (ROOT / "docs" / "BRIEF.md").read_text(encoding="utf-8")
            block = re.findall(r"```json\s*\n(.*?)\n```", raw, re.DOTALL)[0]
            data = json.loads(block)
            data["beats"] = [dict(data["beats"][0], id="opening", target="before/after")]
            Path(tmp, "BRIEF.md").write_text(
                raw.replace(block, json.dumps(data, ensure_ascii=False, indent=2), 1), encoding="utf-8"
            )
            project(tmp, [fetched("ad", "Anything", shot="opening", clip="clips/ad.mp4", sheet="previews/ad.jpg")])
            report = delivery.build_delivery(tmp)
            folders = [p.name for p in (Path(tmp) / "entrega").iterdir() if p.is_dir()]
        self.assertEqual(["01-opening-before-after"], folders)
        self.assertEqual(1, len(report["items"]))


if __name__ == "__main__":
    unittest.main()
