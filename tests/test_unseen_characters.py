"""Characters that nobody sees, or that turn the text around, never reach what the person reads."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_review_loop import exported, project_with, save_review

from getbrolls import cli, delivery_render, media, redaction
from getbrolls.models import approve
from getbrolls.rendering import render
from getbrolls.review import import_review
from getbrolls.saved_decisions import last_save
from getbrolls.search_commands import search_summary_line

# Direction marks, characters with no width, and the tag characters, which can hide a whole sentence.
UNSEEN = [0x061C, 0x200B, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2060, 0x2070), 0xFEFF]
UNSEEN += [0xE0001, *(0xE0000 + ord(char) for char in "approve")]
ALL = "".join(map(chr, UNSEEN))
TURNED = "Beach \u202egpj.4pm\u202c at dusk\u200b"
READ = "Beach gpj.4pm at dusk"


class SharedFunctionTests(unittest.TestCase):
    def test_each_character_is_taken_out(self):
        for code in UNSEEN:
            with self.subTest(f"U+{code:04X}"):
                self.assertEqual("ab", redaction.visible(f"a{chr(code)}b"))
                self.assertEqual("ab", redaction.one_line(f"a{chr(code)}b"))

    def test_text_that_needs_its_joiners_stays_identical(self):
        flag = "\U0001f3f4" + "".join(chr(0xE0000 + ord(char)) for char in "gbsct") + chr(0xE007F)
        texts = ("می\u200cخواهم", "क्\u200dष", "\U0001f469\u200d\U0001f3a4", "\u2764\ufe0f", flag, "Praia à noite", "")
        for text in texts:
            with self.subTest(ascii(text)):
                self.assertEqual(text, redaction.visible(text))
                self.assertEqual(text, redaction.one_line(text))
                self.assertEqual(text, redaction.visible_json(text))

    def test_only_one_line_joins_the_lines(self):
        self.assertEqual("one\ntwo", redaction.visible("one\n\u200btwo"))
        self.assertEqual("one two", redaction.one_line("one\n\u200b\ntwo"))
        self.assertIsNone(redaction.visible(None))


class OutputTests(unittest.TestCase):
    def assert_readable(self, text):
        self.assertEqual("", "".join(char for char in text if ord(char) in UNSEEN))

    def test_the_result_and_the_error_keep_the_data_and_show_the_character(self):
        data = {"title": TURNED, "other": ALL}
        for show in (cli._write_result, cli._print_error):  # pylint: disable=protected-access
            with self.subTest(show.__name__):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    show(data)
                self.assert_readable(out.getvalue())
                self.assertIn(r"\u202egpj", out.getvalue())
                self.assertEqual(data, json.loads(out.getvalue()))

    def test_the_summary_of_a_search(self):
        self.assertIn(READ, search_summary_line([{"title": TURNED}], 0, [], False))

    def test_the_banner_of_the_contact_sheet(self):
        self.assertEqual(READ, media._banner_text(TURNED))  # pylint: disable=protected-access

    def test_the_documents_of_the_delivery(self):
        with tempfile.TemporaryDirectory() as folder:
            shot = project_with(folder, "one").get("local:one")
        shot.update(title=TURNED, creator={"name": TURNED})
        shot["rights"].update(license_name=TURNED, evidence=[TURNED])
        self.assert_readable(delivery_render.render_origin(shot, "a.mp4"))
        row = {"beat": "c01", "narration": TURNED + "\r| x", "target": TURNED, "file": "a.mp4"}
        index = delivery_render.render_index([row])
        self.assert_readable(index)
        self.assertIn(f"| c01 | {READ} / x | {READ} | a.mp4 |", index)


class StoryboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ledger = project_with(folder.name, "one")

    @property
    def shot(self):
        return self.ledger.get("local:one")

    def page(self):
        return Path(render(self.ledger)).read_text(encoding="utf-8")

    def test_the_text_of_the_source_on_the_page(self):
        shot = self.shot
        shot.update(title=TURNED, creator={"name": TURNED}, narration=TURNED, captured_at=TURNED)
        shot["match"] = {"reason": TURNED}
        shot["rights"]["attribution"] = TURNED
        shot["preview"].update(warning=TURNED, gif_path="previews/shot.gif")
        page = self.page()
        self.assertEqual("", "".join(char for char in page if ord(char) in UNSEEN))
        for escaped in (r"\u202e", r"\u200b", "&#8238;"):
            self.assertNotIn(escaped, page)
        # The record keeps the title that the source gave: the decision signs it.
        self.assertEqual(TURNED, self.shot["title"])
        self.assertEqual(1, self.imported(exported(self.ledger))["imported"])

    def test_a_link_with_such_a_character_still_opens_the_same_address(self):
        self.shot["source_url"] = "https://example.org/a\u200bb"
        self.assertIn('href="https://example.org/a\u200bb"', self.page())

    def imported(self, payload):
        return import_review(self.ledger, save_review(self.ledger, payload), "reviewer")

    def comment(self, text, state="changes"):
        payload = exported(self.ledger, state)
        payload["items"][0].update(comment=text, updatedAt="2026-09-17T12:00:00.000Z")
        return payload

    def test_a_comment_is_recorded_as_it_reads(self):
        payload = self.comment(TURNED)
        self.assertEqual(READ, self.imported(payload)["applied"][0]["comment"])
        self.assertEqual(READ, self.shot["review"]["comment"])
        with self.assertRaisesRegex(ValueError, "already on record"):
            self.imported(payload)

    def test_a_comment_with_nothing_to_read_asks_for_nothing(self):
        with self.assertRaisesRegex(ValueError, "still needs a note on what to change"):
            self.imported(self.comment(ALL))

    def test_a_comment_of_an_older_version_is_not_a_new_decision(self):
        shot = self.shot
        approve(shot, "reviewer", "chat", "yes, use it")
        shot["review"] = {"state": "approved", "comment": TURNED, "suggestion": "", "at": "2026-09-17T12:00:00+00:00"}
        self.ledger.save("fixture", shot)
        page = self.page()
        payload = exported(self.ledger)
        self.assertEqual(READ, payload["items"][0]["review"]["comment"])
        for comment in (READ, TURNED):
            payload["items"][0]["comment"] = comment
            result = self.imported(payload)
            self.assertEqual((0, 1), (result["imported"], result["unchanged"]))
            self.assertEqual({}, last_save(self.ledger.root, page)["items"])


if __name__ == "__main__":
    unittest.main()
