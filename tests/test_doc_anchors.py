"""Makes sure that every `GUIDE.md#...` anchor named in the plugin docs resolves
to a real heading of `docs/GUIDE.md` (a contract of the docs, not of the code)."""

import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

# isort: split
import check_anchors as anchors


class TestDocAnchors(unittest.TestCase):
    def test_no_broken_guide_anchors(self):
        problems = anchors.check()
        self.assertEqual(problems, [], "\n".join(problems))

    def test_slugify_matches_github_style(self):
        self.assertEqual(anchors.slugify("Instalação"), "instalação")
        self.assertEqual(anchors.slugify("Sources and transports"), "sources-and-transports")
        self.assertEqual(
            anchors.slugify("Instagram — browser/Playwright, two streams and MP4"),
            "instagram--browserplaywright-two-streams-and-mp4",
        )
        self.assertEqual(
            anchors.slugify("Stock — search, preview and collection"),
            "stock--search-preview-and-collection",
        )

    def test_extract_headings_ignores_fenced_code(self):
        markdown = "## Real heading\n```text\n## Not a heading\n```\n### Another real heading"
        self.assertEqual(
            anchors.extract_headings(markdown),
            {"real-heading", "another-real-heading"},
        )

    def test_check_reports_broken_anchor_against_a_fake_guide(self):
        """check() must actually flag a bad anchor end-to-end, not just parse it."""

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guide = tmp_path / "GUIDE.md"
            guide.write_text("## Seção real\n", encoding="utf-8")
            target = tmp_path / "SKILL.md"
            target.write_text(
                "see [here](docs/GUIDE.md#section-that-does-not-exist) and [there](docs/GUIDE.md#seção-real)\n",
                encoding="utf-8",
            )

            original = (anchors.ROOT, anchors.GUIDE_PATH, anchors.TARGET_FILES)
            anchors.ROOT = tmp_path
            anchors.GUIDE_PATH = guide
            anchors.TARGET_FILES = [target]
            try:
                problems = anchors.check()
            finally:
                anchors.ROOT, anchors.GUIDE_PATH, anchors.TARGET_FILES = original

            self.assertEqual(len(problems), 1, problems)
            self.assertIn("section-that-does-not-exist", problems[0])


if __name__ == "__main__":
    unittest.main()
