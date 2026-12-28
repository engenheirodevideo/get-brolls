"""`scripts/gen_skill_mirror.py` on a temporary root (never the real mirror)."""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  # pylint: disable=unused-import

# isort: split
import gen_skill_mirror as gen

SKILL = "---\nname: demo\n---\n" + gen.ROOT_SYNC_COMMENT + "\nSee docs/GUIDE.md and BRIEF.md and scripts/run.py.\n"


class MirrorTreeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-mirror-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs" / "GUIDE.md").write_text("# g\n", encoding="utf-8")
        (self.tmp / "scripts").mkdir()
        (self.tmp / "scripts" / "run.py").write_text("x = 1\n", encoding="utf-8")
        self.root_skill = self.tmp / "SKILL.md"
        self.mirror = self.tmp / "skills" / "get-brolls" / "SKILL.md"
        self.root_skill.write_text(SKILL, encoding="utf-8")

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(gen, "ROOT", self.tmp),
            mock.patch.object(gen, "ROOT_SKILL", self.root_skill),
            mock.patch.object(gen, "MIRROR_SKILL", self.mirror),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = gen.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class MirrorTests(MirrorTreeCase):
    def test_write_mode_creates_the_mirror_with_prefixes_and_fixed_comment(self):
        code, out, _ = self.run_main()
        self.assertEqual(0, code)
        self.assertEqual("skills/get-brolls/SKILL.md was generated from SKILL.md.\n", out)
        self.assertEqual(
            "---\nname: demo\n---\n" + gen.MIRROR_SYNC_COMMENT + "\n"
            "See ${CLAUDE_PLUGIN_ROOT}/docs/GUIDE.md and BRIEF.md and ${CLAUDE_PLUGIN_ROOT}/scripts/run.py.\n",
            self.mirror.read_text(encoding="utf-8"),
        )
        self.assertEqual(SKILL, self.root_skill.read_text(encoding="utf-8"))  # the root is untouched

    def test_check_passes_after_write_and_does_not_touch_the_mirror(self):
        self.run_main()
        before = self.mirror.read_text(encoding="utf-8")
        code, out, _ = self.run_main("--check")
        self.assertEqual((0, "skills/get-brolls/SKILL.md is in sync with SKILL.md.\n"), (code, out))
        self.assertEqual(before, self.mirror.read_text(encoding="utf-8"))

    def test_check_out_of_sync_prints_a_diff_and_exits_1_without_writing(self):
        self.run_main()
        edited = self.mirror.read_text(encoding="utf-8").replace("See", "Read")
        self.mirror.write_text(edited, encoding="utf-8")
        code, out, _ = self.run_main("--check")
        self.assertEqual(1, code)
        self.assertIn("--- skills/get-brolls/SKILL.md\n", out)
        self.assertIn("+++ skills/get-brolls/SKILL.md (generated)\n", out)
        self.assertIn("-Read docs", out.replace("${CLAUDE_PLUGIN_ROOT}/", ""))
        self.assertIn("+See", out)
        self.assertEqual(edited, self.mirror.read_text(encoding="utf-8"))

    def test_check_with_missing_mirror_is_out_of_sync_and_creates_nothing(self):
        code, out, _ = self.run_main("--check")
        self.assertEqual(1, code)
        self.assertIn("+See", out)
        self.assertFalse(self.mirror.exists())

    def test_broken_repo_path_aborts_with_exit_1_and_writes_nothing(self):
        self.root_skill.write_text(SKILL.replace("scripts/run.py", "scripts/gone.py"), encoding="utf-8")
        for argv in ((), ("--check",)):
            code, out, err = self.run_main(*argv)
            self.assertEqual((1, ""), (code, out))
            self.assertIn('SKILL.md: the path "scripts/gone.py" seems to point to the repository', err)
        self.assertFalse(self.mirror.exists())

    def test_existing_directory_and_prefixed_path_are_left_alone(self):
        (self.tmp / "assets" / "pack.v2").mkdir(parents=True)
        body = "see assets/pack.v2 and ${CLAUDE_PLUGIN_ROOT}/docs/GUIDE.md and other.txt\n"
        with mock.patch.object(gen, "ROOT", self.tmp):
            self.assertEqual(body, gen.add_plugin_prefix(body))

    def test_display_falls_back_to_absolute_path_outside_the_root(self):
        with mock.patch.object(gen, "ROOT", self.tmp):
            self.assertEqual("docs/GUIDE.md", gen.display(self.tmp / "docs" / "GUIDE.md"))
            outside = Path(tempfile.gettempdir()).resolve() / "outside.md"
            self.assertEqual(outside.as_posix(), gen.display(outside))

    def test_display_writes_a_windows_path_with_slashes(self):
        with mock.patch.object(gen, "ROOT", PureWindowsPath(r"C:\r")):
            self.assertEqual("docs/GUIDE.md", gen.display(PureWindowsPath(r"C:\r\docs\GUIDE.md")))
            self.assertEqual("D:/outside/x.md", gen.display(PureWindowsPath(r"D:\outside\x.md")))


class RenderErrorTests(unittest.TestCase):
    def test_text_without_frontmatter_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no recognizable frontmatter"):
            gen.render_mirror("# no frontmatter\n<!-- c -->\n")

    def test_zero_or_two_sync_comments_are_rejected(self):
        line = gen.ROOT_SYNC_COMMENT + "\n"
        for body, count in (("nothing\n", 0), ("<!-- another comment -->\n", 0), (line + line, 2)):
            with self.assertRaisesRegex(ValueError, f"found {count}"):
                gen.replace_sync_comment(body)

    def test_only_the_exact_canonical_line_is_the_sync_comment(self):
        """Another HTML comment, or the canonical text split over lines, is ordinary body text: it is copied as is,
        and only the exact canonical line becomes the mirror line."""
        split = gen.ROOT_SYNC_COMMENT.replace(". ", ".\n", 1)
        self.assertNotIn(gen.ROOT_SYNC_COMMENT, split)
        body = "<!-- note -->\n" + split + "\n" + gen.ROOT_SYNC_COMMENT + "\r\nend\n"
        self.assertEqual(
            "<!-- note -->\n" + split + "\n" + gen.MIRROR_SYNC_COMMENT + "\r\nend\n",
            gen.replace_sync_comment(body),
        )

    def test_sync_line_keeps_its_paths_unprefixed_while_the_rest_is_prefixed(self):
        """The canonical line names `skills/get-brolls/SKILL.md`, a real file: it is replaced whole, never
        prefixed, while a path on any other line still gets `${CLAUDE_PLUGIN_ROOT}/`."""
        text = "---\nname: demo\n---\n" + gen.ROOT_SYNC_COMMENT + "\nSee SKILL.md.\n"
        self.assertEqual(
            "---\nname: demo\n---\n" + gen.MIRROR_SYNC_COMMENT + "\nSee ${CLAUDE_PLUGIN_ROOT}/SKILL.md.\n",
            gen.render_mirror(text),
        )

    def test_split_frontmatter_separates_header_and_body(self):
        self.assertEqual(("---\na: 1\n---\n", "body\n"), gen.split_frontmatter("---\na: 1\n---\nbody\n"))


class ProgramTests(unittest.TestCase):
    def test_utf8_output_reconfigures_streams(self):
        fake = mock.Mock()
        with mock.patch.object(sys, "stdout", fake), mock.patch.object(sys, "stderr", io.StringIO()):
            gen._utf8_output()  # pylint: disable=protected-access
        fake.reconfigure.assert_called_once_with(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
