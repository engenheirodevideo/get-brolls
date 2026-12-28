"""`ctx.brief()` and `ctx.retired_beat_ids()` with a beat whose id is not text: nothing fails, nothing disappears."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.sdk import CommandContext

BRIEF = {
    "version": 1,
    "video": {"title": "T", "objective": "O", "audience": None,
              "delivery": {"format": "native", "duration_s": 45, "platform": None}},
    "rights": {"posture": "per_item_evidence", "stock_allowed": False, "notes": None},
    "defaults": {"allowed_sources": ["youtube"], "intent": "literal", "duration_hint_s": 4, "stock": False},
    "beats": [
        {"id": "c01", "target": "table"},
        {"id": ["c02"], "target": "list in place of the id"},
        {"id": {"x": 1}, "target": "object in place of the id", "retired": True},
        {"id": 7, "target": "number in place of the id"},
        {"id": "c03", "target": "street", "retired": True},
        "beat that is not even an object",
    ],
}  # fmt: skip


def write_project(project, data):
    body = "# Brief\n\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n```\n"
    (project / "BRIEF.md").write_text(body, encoding="utf-8")
    (project / "ROTEIRO.md").write_text('---\ntype: roteiro\ngenero: reels\ntema: "t"\n---\n', encoding="utf-8")


class UnhashableBeatIdTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-sdk-ids-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        write_project(self.project, BRIEF)

    def test_brief_keeps_every_beat_without_a_text_id(self):
        data = CommandContext("demo", self.project).brief()
        assert data is not None
        expected = copy.deepcopy(BRIEF["beats"])
        del expected[4]  # only c03 (text, retired) leaves
        self.assertEqual(expected, data["beats"])

    def test_retired_ids_list_only_text_ids(self):
        self.assertEqual(["c03"], CommandContext("demo", self.project).retired_beat_ids())

    def test_file_is_untouched_and_copies_are_independent(self):
        before = (self.project / "BRIEF.md").read_bytes()
        ctx = CommandContext("demo", self.project)
        first = ctx.brief()
        assert first is not None
        first["beats"][1]["id"].append("changed")
        again = ctx.brief()
        assert again is not None
        self.assertEqual(["c02"], again["beats"][1]["id"])
        self.assertEqual(before, (self.project / "BRIEF.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
