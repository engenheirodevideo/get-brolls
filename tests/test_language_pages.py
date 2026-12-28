"""The short README of each language: the same structure, the same commands and links to every other one."""

import re
import unittest

from _paths import ROOT

# isort: split
import bump_version
import check_anchors

from getbrolls import __version__

FULL = ("README.md", "README.pt-BR.md")
SHORT = ("README.es.md", "README.ja.md", "README.ko.md", "README.zh-CN.md", "README.ru.md", "README.vi.md")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
LANGUAGE = re.compile(r'<a href="(README[^"]*)">[^<]+</a>|<strong>([^<]+)</strong>')
PLUGIN = (
    f"/plugin marketplace add engenheirodevideo/get-brolls#v{__version__}\n"
    "/plugin install get-brolls@engenheirodevideo\n"
)
INSTALL = (
    PLUGIN,
    "npx getbrolls --help\n",
    "uv tool install --python 3.13 getbrolls\ngetbrolls setup\ngetbrolls doctor\n",
)
# What each page must say: where it runs, what it answers with and what the clip carries.
FACTS = ("Python 3.11", "3.14", "Node 22", "`drawtext`", "`ORIGEM.md`", "1080p", "H.264", "Pexels", "AGPL-3.0-only")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _outline(text: str) -> list[int]:
    return [len(marks) for marks in re.findall(r"^(#{2,6}) ", FENCE.sub("", text), re.MULTILINE)]


class LanguagePagesTests(unittest.TestCase):
    def test_every_page_links_to_all_the_others_and_marks_itself(self):
        everyone = {*FULL, *SHORT}
        for relative in everyone:
            with self.subTest(relative):
                line = next(line for line in _read(relative).splitlines() if "日本語" in line)
                found = LANGUAGE.findall(line)
                self.assertEqual(everyone - {relative}, {link for link, _ in found if link})
                self.assertEqual(1, sum(1 for _, current in found if current))

    def test_the_install_commands_are_the_ones_of_this_version(self):
        for relative in SHORT:
            with self.subTest(relative):
                self.assertEqual(INSTALL, tuple(FENCE.findall(_read(relative))))

    def test_the_short_pages_have_the_same_sections_and_facts(self):
        expected = _outline(_read(SHORT[0]))
        for relative in SHORT:
            with self.subTest(relative):
                text = _read(relative)
                self.assertEqual(expected, _outline(text))
                self.assertEqual([], [fact for fact in FACTS if fact not in text])

    def test_the_main_page_names_every_language(self):
        section = _read("README.md").split("\n## In other languages\n", 1)[1].split("\n## ", 1)[0]
        for relative in ("README.pt-BR.md", *SHORT):
            self.assertIn(f"]({relative})", section)

    def test_a_new_version_and_the_link_check_cover_every_page(self):
        checked = {path.name for path in check_anchors.TARGET_FILES if path.parent == ROOT}
        for relative in SHORT:
            with self.subTest(relative):
                self.assertEqual(("plugin",), bump_version.REFERENCE_FILES.get(relative))
                self.assertIn(relative, checked)


if __name__ == "__main__":
    unittest.main()
