"""Human review of the script: canonical hash, status and append-only record."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import roteiro, roteiro_review
from getbrolls.ledger import Ledger, existing_project_id

DOC = (
    '---\ntype: roteiro\ngenero: reels\ntema: "t"\n---\n\n'
    "## Problem <!-- c01 -->\n[BROLL: full timeline]\n[SFX: whoosh]\nEveryone stalls.\nIn the same place.\n"
)


def read(text):
    return roteiro.parse(text, plugins=frozenset())


def digest(text):
    # Without [FULL: x] in the text, the project folder does not change the hash: none is read.
    return roteiro_review.review_hash(read(text), "/no-project")


class ReviewHashTests(unittest.TestCase):
    def test_formatting_only_edits_keep_the_hash(self):
        base = digest(DOC)
        same = {
            "no id": DOC.replace(" <!-- c01 -->", ""),
            "status": roteiro_review.set_status(DOC, "revisado"),
            "blank lines": DOC.replace("Everyone stalls.\n", "\n\nEveryone stalls.\n\n"),
            "spaces": DOC.replace("Everyone stalls.", "Everyone   stalls.   "),
            "line reflowed": DOC.replace("stalls.\nIn the same", "stalls. In the same"),
            "explicit default": DOC.replace('tema: "t"', 'tema: "t"\nlegenda: true\naspecto: "9:16"'),
            "title with spaces": DOC.replace("## Problem", "##   Problem  "),
            "Obsidian property": DOC.replace('tema: "t"', 'tema: "t"\ntags:\n  - reels\nupdated: 2026-09-26'),
        }
        for label, text in same.items():
            with self.subTest(label=label):
                self.assertEqual(base, digest(text))

    def test_content_edits_change_the_hash(self):
        base = digest(DOC)
        changed = {
            "line": DOC.replace("Everyone stalls.", "Everyone stops."),
            "target": DOC.replace("full timeline", "editing desk"),
            "moved layer": DOC.replace("[SFX: whoosh]\nEveryone stalls.\n", "Everyone stalls.\n[SFX: whoosh]\n"),
            "scene note": DOC.replace("In the same place.", "[pause]\nIn the same place."),
            "title": DOC.replace("## Problem", "## Pain"),
            "tema": DOC.replace('tema: "t"', 'tema: "other"'),
            "cliente": DOC.replace('tema: "t"', 'tema: "t"\ncliente: acme'),
            "estilo": DOC.replace('tema: "t"', 'tema: "t"\nestilo: ramp-and-whip'),
        }
        for label, text in changed.items():
            with self.subTest(label=label):
                self.assertNotEqual(base, digest(text))


class StatusTests(unittest.TestCase):
    def test_set_status_replaces_a_status_with_space_before_the_colon(self):
        text = DOC.replace('tema: "t"', 'tema: "t"\nstatus : draft')
        changed = roteiro_review.set_status(text, "revisado")
        self.assertIn("status: revisado", changed)
        self.assertNotIn("status : draft", changed)
        self.assertEqual(1, changed.count("status"))

    def test_set_status_inserts_then_replaces_inside_the_frontmatter(self):
        once = roteiro_review.set_status(DOC, "revisado")
        self.assertIn('tema: "t"\nstatus: revisado\n---', once)
        twice = roteiro_review.set_status(once, "draft")
        self.assertEqual(twice.count("status:"), 1)
        self.assertEqual(read(twice).meta["status"], "draft")
        body_status = DOC + "status: a spoken line, not frontmatter\n"
        self.assertTrue(
            roteiro_review.set_status(body_status, "revisado").endswith("status: a spoken line, not frontmatter\n")
        )

    def test_set_status_tolerates_trailing_spaces_on_the_fence(self):
        text = DOC.replace('tema: "t"\n---\n', 'tema: "t"\n---   \n')
        self.assertIn("status: revisado\n---   \n", roteiro_review.set_status(text, "revisado"))

    def test_set_status_refuses_broken_frontmatter(self):
        with self.assertRaises(ValueError):
            roteiro_review.set_status("## no frontmatter\n", "revisado")


class ReviewRecordTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-rev-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def test_review_requires_name_chat_and_statement(self):
        doc = read(DOC)
        for by, channel, statement in (
            (" ", "chat", "ok"),
            ("reviewer", "storyboard", "ok"),
            ("reviewer", "chat", ""),
            ("reviewer", "chat", None),
        ):
            with self.subTest(by=by, channel=channel, statement=statement), self.assertRaises(ValueError):
                roteiro_review.record_review(self.project, doc, by, channel, statement)
        self.assertFalse((self.project / "brolls").exists())

    def test_review_is_bound_to_content(self):
        doc = read(DOC)
        self.assertFalse(roteiro_review.review_state(self.project, doc)["reviewed"])
        self.assertFalse((self.project / "brolls").exists())
        roteiro_review.record_review(self.project, doc, "reviewer", "chat", "go ahead")
        state = roteiro_review.review_state(self.project, read(DOC.replace(" <!-- c01 -->", "")))
        self.assertEqual((state["reviewed"], state["by"]), (True, "reviewer"))
        self.assertFalse(roteiro_review.review_state(self.project, read(DOC.replace("stalls.", "stops.")))["reviewed"])
        path = self.project / "brolls" / roteiro_review.REVIEWS_FILE
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["statement"], "go ahead")
        path.write_text("garbage\n" + lines[0] + "\n", encoding="utf-8")
        self.assertTrue(roteiro_review.review_state(self.project, doc)["reviewed"])

    def test_a_corrupted_manifest_does_not_undo_a_written_review(self):
        """The log (with `projeto_id`) never undoes a review that is already written."""
        doc = read(DOC)
        brolls = self.project / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "manifest.json").write_text("{corrupted", encoding="utf-8")
        entry = roteiro_review.record_review(self.project, doc, "reviewer", "chat", "go ahead")
        path = brolls / roteiro_review.REVIEWS_FILE
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(1, len(lines))
        self.assertEqual(entry, json.loads(lines[0]))


class ExistingProjectIdTests(unittest.TestCase):
    """`existing_project_id` never raises and only returns a valid uuid."""

    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-pid-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def test_without_a_manifest_it_is_none(self):
        self.assertIsNone(existing_project_id(self.project))

    def test_a_non_uuid_project_id_is_none(self):
        (self.project / "brolls").mkdir(parents=True)
        ledger = Ledger(self.project, recover=False)
        ledger.data["project_id"] = "id-that-already-existed"
        ledger.save("test")
        self.assertIsNone(existing_project_id(self.project))

    def test_a_uuid_project_id_is_reused(self):
        uid = "3fae8e4a-4d9a-4d2e-8f3b-6a1c9c9d9c11"
        (self.project / "brolls").mkdir(parents=True)
        ledger = Ledger(self.project, recover=False)
        ledger.data["project_id"] = uid
        ledger.save("test")
        self.assertEqual(uid, existing_project_id(self.project))

    def test_a_corrupted_manifest_is_none_not_raised(self):
        brolls = self.project / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "manifest.json").write_text("{corrupted", encoding="utf-8")
        self.assertIsNone(existing_project_id(self.project))


if __name__ == "__main__":
    unittest.main()
