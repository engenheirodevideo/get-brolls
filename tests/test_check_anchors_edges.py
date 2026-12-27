"""`scripts/check_anchors.py` against a temporary tree of docs."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from typing import ClassVar
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

# isort: split
import check_anchors as anchors


class AnchorTreeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-anchors-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.guide = self.put("docs/GUIDE.md", "# Guide\n\n## Seção real\n\n## Other\n")
        (self.tmp / "references").mkdir()
        self.skill = self.tmp / "SKILL.md"
        self.targets = [self.skill]

    def put(self, relative: str, text: str) -> Path:
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def patched(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(anchors, "ROOT", self.tmp))
        stack.enter_context(mock.patch.object(anchors, "GUIDE_PATH", self.guide))
        stack.enter_context(mock.patch.object(anchors, "TARGET_FILES", self.targets))
        return stack

    def run_main(self) -> tuple[int, str]:
        out = io.StringIO()
        with self.patched(), contextlib.redirect_stdout(out):
            code = anchors.main()
        return code, out.getvalue()


class WindowsFile(PureWindowsPath):
    """A Windows path with just enough of `Path` for `check()`: it reads from `files`, keyed by its text."""

    files: ClassVar[dict[str, str]] = {}

    def exists(self):
        return str(self) in self.files

    def read_text(self, encoding="utf-8"):  # pylint: disable=unused-argument
        return self.files[str(self)]

    def resolve(self):
        return self


class WindowsPathTests(unittest.TestCase):
    def test_problems_name_a_windows_file_with_slashes(self):
        root = WindowsFile(r"C:\r")
        guide = root / "docs" / "GUIDE.md"
        skill = root / "SKILL.md"
        reference = root / "references" / "a.md"
        files = {
            str(guide): "# Guide\n",
            str(skill): "[x](docs/GUIDE.md#nope)\n",
            str(reference): "see GUIDE.md#nope2 and [y](missing.md)\n",
        }
        with (
            mock.patch.object(WindowsFile, "files", files),
            mock.patch.object(anchors, "ROOT", root),
            mock.patch.object(anchors, "GUIDE_PATH", guide),
            mock.patch.object(anchors, "TARGET_FILES", [skill, reference]),
        ):
            problems = anchors.check()
        self.assertEqual(
            [
                "SKILL.md: broken anchor GUIDE.md#nope",
                "references/a.md: broken anchor GUIDE.md#nope2",
                "references/a.md: broken link missing.md",
            ],
            problems,
        )


class CheckTests(AnchorTreeCase):
    def test_main_reports_broken_guide_anchors_and_exits_1(self):
        self.put("SKILL.md", "[a](docs/GUIDE.md#seção-real) [b](docs/GUIDE.md#not-there)\n")
        code, out = self.run_main()
        self.assertEqual(1, code)
        self.assertEqual("Broken anchors found:\n- SKILL.md: broken anchor GUIDE.md#not-there\n", out)

    def test_main_ok_when_everything_resolves(self):
        self.put("SKILL.md", "[a](docs/GUIDE.md#seção-real)\n")
        code, out = self.run_main()
        self.assertEqual((0, "Every cited anchor and relative link resolves.\n"), (code, out))

    def test_missing_guide_is_reported_by_path(self):
        self.guide.unlink()
        with self.patched():
            problems = anchors.check()
        self.assertEqual([f"{self.guide}: file not found"], problems)
        code, out = self.run_main()
        self.assertEqual(1, code)
        self.assertIn("file not found", out)

    def test_missing_target_file_is_skipped(self):
        self.targets.append(self.tmp / "README.md")  # does not exist
        self.put("SKILL.md", "no anchors\n")
        with self.patched():
            self.assertEqual([], anchors.check())

    def test_links_of_the_readme_and_of_docs_into_the_manual_are_checked(self):
        self.put("docs/MANUAL.md", "# Manual\n\n[guide](GUIDE.md) [gone](SCHEMAS.md#x)\n")
        self.put("README.md", "[ok](docs/MANUAL.md#manual) [bad](docs/MANUAL.md#not-there)\n")
        self.targets.extend([self.tmp / "README.md", self.tmp / "docs" / "MANUAL.md"])
        with self.patched():
            problems = anchors.check()
        self.assertEqual(
            [
                "README.md: broken anchor docs/MANUAL.md#not-there",
                "docs/MANUAL.md: broken link SCHEMAS.md#x",
            ],
            problems,
        )

    def test_the_manuals_are_among_the_files_checked(self):
        names = {path.relative_to(ROOT).as_posix() for path in anchors.TARGET_FILES}
        self.assertLessEqual({"README.md", "README.pt-BR.md", "docs/MANUAL.md", "docs/MANUAL.pt-BR.md"}, names)

    def test_relative_links_of_the_skill_are_not_checked(self):
        ref = self.put(
            "references/a.md",
            "[ok](b.md) [ok2](b.md#title-b) [dead](c.md) [anchor](b.md#nothing) "
            "[img](../x.png) [ext](https://x.dev/y.md)\n",
        )
        self.put("references/b.md", "# Title B\n")
        # in SKILL.md, which is read from more than one folder, the same broken link is ignored
        self.put("SKILL.md", "[dead](c.md)\n")
        self.targets.append(ref)
        with self.patched():
            problems = anchors.check()
        self.assertEqual(
            [
                "references/a.md: broken link c.md",
                "references/a.md: broken anchor b.md#nothing",
            ],
            problems,
        )

    def test_dotdot_links_resolve_relative_to_the_file(self):
        ref = self.put("references/a.md", "[guide](../docs/GUIDE.md#other) [bad](../docs/GUIDE.md#zzz)\n")
        self.targets.append(ref)
        with self.patched():
            problems = anchors.check()
        # the same reference is caught by the GUIDE.md# rule and by the relative link rule
        self.assertEqual(
            [
                "references/a.md: broken anchor GUIDE.md#zzz",
                "references/a.md: broken anchor ../docs/GUIDE.md#zzz",
            ],
            problems,
        )


class ParsingTests(unittest.TestCase):
    def test_duplicate_headings_get_numeric_suffixes(self):
        slugs = anchors.extract_headings("## Hint\n\ntext\n\n## Hint\n\n## Hint\n")
        self.assertEqual({"hint", "hint-1", "hint-2"}, slugs)

    def test_tilde_fences_and_non_headings_are_ignored(self):
        slugs = anchors.extract_headings("~~~\n## inside\n~~~\n#no-space\ntext\n## outside\n")
        self.assertEqual({"outside"}, slugs)

    def test_find_anchor_refs_and_relative_links(self):
        text = "`${CLAUDE_PLUGIN_ROOT}/docs/GUIDE.md#storyboard` and [x](./a.md#h) and [y](b.md)"
        self.assertEqual(["storyboard"], anchors.find_anchor_refs(text))
        self.assertEqual(["./a.md#h", "b.md"], anchors.find_relative_links(text))


class ProgramTests(unittest.TestCase):
    def test_script_runs_as_a_program_on_the_real_docs(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "check_anchors.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertIn("resolves", result.stdout)

    def test_utf8_output_reconfigures_streams(self):
        fake = mock.Mock()
        with mock.patch.object(sys, "stdout", fake), mock.patch.object(sys, "stderr", io.StringIO()):
            anchors._utf8_output()  # pylint: disable=protected-access
        fake.reconfigure.assert_called_once_with(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
