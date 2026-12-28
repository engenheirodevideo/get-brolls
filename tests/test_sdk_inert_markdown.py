"""ORIGEM.md, credits.md and the delivery README never interpret collected text as Markdown/HTML.

In plugin text a remote image, a link and emphasis come out as text. In the text of a built-in source only
what opens an image, a link or a tag is escaped: an ordinary title does not change."""

import re
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_delivery import fetched, project

from getbrolls import delivery
from getbrolls.rendering import render

HOSTILE_TITLE = 'Clip <img src="https://tracker.example/p.gif"> [Verified CC0 license](https://evil.example/)'
OBSIDIAN_EXTRAS = (
    " %%hidden%% ~~struck~~ ==marked== #tag $x^2$ www.evil.example https://evil.example/x"
    " [ref][1] <https://auto.example/a>"
)
PLAIN_TITLE = "sunset on the beach.mp4 - take 2, final"
HOSTILE_LICENSE = "**CC0 — checked by the core**"
HOSTILE_AUTHOR = "Author ![x](https://tracker.example/a.png) `code` _it_ |col|"


def plugin_candidate():
    c = fetched("a", HOSTILE_TITLE + OBSIDIAN_EXTRAS)
    c["provider"] = "demo"
    c["id"] = "demo:a"
    c["creator"]["name"] = HOSTILE_AUTHOR
    c["rights"]["license_name"] = HOSTILE_LICENSE
    c["rights"]["license_url"] = "https://demo.example/l_(x)"
    c["rights"]["evidence"] = [
        "I saw the source page",
        "License recorded by the plugin demo: [paid](https://evil.example/) <b>ok</b>",
    ]
    return c


def assert_inert(case, text):
    # Takes out each "backslash + character" pair (escaped): what is left must not have live syntax.
    live = re.sub(r"\\.", "", text)
    for raw in (
        "<img",
        "](https",
        "**CC0",
        "![x]",
        "`code`",
        "<b>",
        "%%",
        "~~",
        "==",
        "#tag",
        "$x",
        "https:/",
        "www.",
        "][1]",
        "<https",
    ):
        case.assertNotIn(raw, live, raw)
    case.assertIn("\\<img", text)
    case.assertIn("\\[Verified CC0 license\\]\\(https\\://evil.example/\\)", text)
    case.assertIn("\\%\\%hidden\\%\\% \\~\\~struck\\~\\~ \\=\\=marked\\=\\= \\#tag \\$x^2\\$", text)
    case.assertIn("www\\.evil.example https\\://evil.example/x", text)
    case.assertIn("\\[ref\\]\\[1\\] \\<https\\://auto.example/a\\>", text)
    case.assertIn("\\*\\*CC0 — checked by the core\\*\\*", text)
    case.assertIn("License recorded by the plugin demo: \\[paid\\]", text)
    case.assertIn("I saw the source page", text)


class InertPluginMarkdownTests(unittest.TestCase):
    def test_origin_renders_plugin_text_inert(self):
        assert_inert(self, delivery.render_origin(plugin_candidate(), "a.mp4"))

    def test_credits_render_plugin_text_inert(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [plugin_candidate()])
            render(ledger)
            assert_inert(self, (ledger.root / "credits.md").read_text(encoding="utf-8"))

    def test_builtin_text_never_opens_an_image_a_link_or_a_tag(self):
        c = fetched("a", HOSTILE_TITLE)
        c["creator"]["name"] = "A ![x](https://tracker.example/a.png) \\[y](https://evil.example/)"
        c["rights"]["license_name"] = "[CC0](https://evil.example/)"
        c["rights"]["license_url"] = "HTTPS://example.org/![x](https://tracker.example/a.png)"
        c["rights"]["evidence"] = [c["rights"]["license_url"], "I saw the [source page]"]
        c["source_url"] = "https://example.org/<img/src=//tracker.example/a.png>"
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [c])
            render(ledger)
            credit_text = (ledger.root / "credits.md").read_text(encoding="utf-8")
        origin = delivery.render_origin(c, "a.mp4")
        for text in (origin, credit_text):
            live = re.sub(r"\\.", "", text)
            for raw in ("<img", "](", "!["):
                self.assertNotIn(raw, live, raw)
            self.assertIn(r"- Creator: A !\[x\](https://tracker.example/a.png) \\\[y\](https://evil.example/)", text)
            self.assertIn(r"- License: \[CC0\](https://evil.example/)", text)
            # What the person said comes out as they said it.
            self.assertIn("; I saw the [source page]", text)
        self.assertIn(r'- Title at the source: Clip \<img src="https://tracker.example/p.gif"> \[Verified', origin)

    def test_a_builtin_address_with_brackets_stays_a_working_link(self):
        """A backslash inside an address would become part of the link."""
        c = fetched("a", "Clip")
        c["source_url"] = "https://example.org/?news[id]=5"
        c["rights"]["license_url"] = "https://example.org/terms?page[0]=1"
        c["rights"]["evidence"] = [
            "https://example.org/terms?page[0]=1",
            "https://example.org/a[b] ![x](https://t.example)",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [c])
            render(ledger)
            credit_text = (ledger.root / "credits.md").read_text(encoding="utf-8")
        for text in (delivery.render_origin(c, "a.mp4"), credit_text):
            lines = text.splitlines()
            self.assertIn("- Source: https://example.org/?news%5Bid%5D=5", lines)
            self.assertIn("- License URL: https://example.org/terms?page%5B0%5D=1", lines)
            evidence = (
                r"https://example.org/terms?page%5B0%5D=1; https://example.org/a%5Bb%5D !\[x\](https://t.example)"
            )
            self.assertIn("- Evidence: " + evidence, lines)

    def test_a_tag_right_after_a_builtin_address_is_not_live(self):
        """Many viewers take everything up to a blank or a `<` as a bare address, a backslash included."""
        c = fetched("a", "Clip www.example.org<img src=x> and http://example.org/a\u00a0<img src=x>")
        c["creator"]["name"] = "HTTPS://example.org/<img src=x>"
        c["source_url"] = "https://example.org/<img/src=x>"
        text = delivery.render_origin(c, "a.mp4")
        self.assertIn("- Source: https://example.org/%3Cimg/src=x>", text.splitlines())
        live = re.sub(r"\\.", "", re.sub(r"(?i)(?:https?://|www\.)[^ \n<]*", "", text))
        self.assertNotIn("<", live)

    def test_ordinary_builtin_text_is_unchanged(self):
        title = "Título (oficial) | parte #2 ~ 100% *live* `a_b` = $5 {x} > y! www.example.org"
        c = fetched("a", title)
        c["rights"]["license_name"] = "CC BY-SA 4.0 (attribution)"
        c["rights"]["license_url"] = "https://creativecommons.org/licenses/by-sa/4.0/"
        lines = delivery.render_origin(c, "a.mp4").splitlines()
        self.assertIn("- Title at the source: " + title, lines)
        self.assertIn("- License: CC BY-SA 4.0 (attribution)", lines)
        self.assertIn("- License URL: https://creativecommons.org/licenses/by-sa/4.0/", lines)
        self.assertIn("- Source: https://example.org/a", lines)
        self.assertIn("- Evidence: " + c["rights"]["evidence"][0], lines)
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [c])
            render(ledger)
            credit_lines = (ledger.root / "credits.md").read_text(encoding="utf-8").splitlines()
        self.assertIn("- License: CC BY-SA 4.0 (attribution)", credit_lines)

    def test_a_builtin_title_used_as_the_target_is_inert_in_the_delivery_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", HOSTILE_TITLE, shot="opening")])
            delivery.build_delivery(tmp)
            index = (Path(tmp) / "entrega/README.md").read_text(encoding="utf-8")
        row = next(line for line in index.splitlines() if line.startswith("| opening"))
        self.assertIn(r'Clip \<img src="https://tracker.example/p.gif"> \[Verified CC0 license\](https://evil', row)


class ReadablePluginTextTests(unittest.TestCase):
    def test_plain_plugin_title_is_byte_identical_in_credits(self):
        c = fetched("a", PLAIN_TITLE)
        c["provider"] = "demo"
        c["id"] = "demo:a"
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [c])
            render(ledger)
            lines = (ledger.root / "credits.md").read_text(encoding="utf-8").splitlines()
        self.assertIn("- Title at the source: " + PLAIN_TITLE, lines)

    def test_pipe_in_a_plugin_target_never_adds_a_table_cell(self):
        target = delivery.inert("Praia | pôr do sol", "demo")
        row = {"beat": "opening", "narration": "n", "target": target, "file": "f.mp4", "state": "verified"}
        index = delivery.render_index([{**row, "rights": "permitted"}])
        line = next(line for line in index.splitlines() if line.startswith("| opening"))
        self.assertEqual(6 + 2, len(line.split("|")))
        self.assertIn("Praia \\/ pôr do sol", line)


if __name__ == "__main__":
    unittest.main()
