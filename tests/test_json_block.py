"""Characterization test for `read_json_block` and the two callers it serves.

`getbrolls.brief.load_brief` and `getbrolls.rules.read_rules_block` share the same
extraction of "exactly one ```json block", but with different error texts. This
test pins the exception type and the message, character by character, for both callers
in the failure modes (no block, more than one, invalid JSON and, only in `rules`, a block that is
not an object) and for the success path, to make sure that extracting the shared
helper did not change any observable behavior.
"""

import os
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import brief as brief_module
from getbrolls import commands
from getbrolls import rules as rules_module

BRIEF_MISSING = (
    "BRIEF.md has no ```json block, or the block is not closed with ```. The plan of the video goes in it: "
    "put the block back, or rename the file and run `init-brief --project PROJECT` to start from the template."
)
BRIEF_REPEATED = (
    "BRIEF.md must have exactly one ```json block. Delete the extra blocks, "
    "or run `init-brief` in a clean folder to start from a template."
)
BRIEF_SYNTAX = (
    "The json block in BRIEF.md has a typing mistake{where} (an extra comma or quote, or one that is missing). "
    "Fix it and run `brief --validate` again."
)
RULES_MISSING = (
    "RULES.md has no ```json block, or the block is not closed with ```. The rules go in it: put the block back, "
    "or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
RULES_REPEATED = (
    "RULES.md must have exactly one ```json block. Delete the extra blocks, "
    "or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
RULES_SYNTAX = (
    "The json block in RULES.md has a typing mistake{where} (an extra comma or quote, or one that is missing). "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
RULES_NOT_OBJECT = (
    "The json block in RULES.md must be an object in braces. "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class LoadBriefJsonBlockTests(unittest.TestCase):
    """`getbrolls.brief.load_brief`, apart from the check that the file exists."""

    def setUp(self):

        # The lifetime covers the whole test (or class); the cleanup is already done through addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "BRIEF.md"

    def _load(self):
        # load_brief() reads `brief_path(project)`; GB_BRIEF_FILE points straight to the
        # file of the test, so the project layout does not matter.

        old = os.environ.get("GB_BRIEF_FILE")
        os.environ["GB_BRIEF_FILE"] = str(self.path)
        try:
            return brief_module.load_brief(str(self.path.parent))
        finally:
            if old is None:
                os.environ.pop("GB_BRIEF_FILE", None)
            else:
                os.environ["GB_BRIEF_FILE"] = old

    def test_no_block_raises_missing_message(self):
        write(self.path, "# Brief\n\nNo block at all.\n")
        with self.assertRaises(ValueError) as context:
            self._load()
        self.assertEqual(BRIEF_MISSING, str(context.exception))

    def test_two_blocks_raises_repeated_message(self):
        write(
            self.path,
            '# Brief\n\n```json\n{"a": 1}\n```\n\nAnother one:\n\n```json\n{"b": 2}\n```\n',
        )
        with self.assertRaises(ValueError) as context:
            self._load()
        self.assertEqual(BRIEF_REPEATED, str(context.exception))

    def test_an_empty_file_and_an_open_block_count_as_no_block(self):
        for text in ("", "plain text", '```json\n{"a": 1}\n'):
            write(self.path, text)
            with self.subTest(text=text), self.assertRaises(ValueError) as context:
                self._load()
            self.assertEqual(BRIEF_MISSING, str(context.exception))

    def test_json_that_python_alone_refuses_raises_the_syntax_message(self):
        plain = BRIEF_SYNTAX.replace("{where}", "")
        # Python 3.14 may read a deep block to its end, where the brackets that close it are missing: it knows the line.
        with_line = BRIEF_SYNTAX.replace("{where}", " near line 2")
        for text, messages in (
            ("[" * 100_000, (plain, with_line)),
            ("1" * 5000, (plain,)),
            ('{"a": NaN}', (plain,)),
            ('{"a": "\\ud800"}', (plain,)),
        ):
            write(self.path, f"```json\n{text}\n```\n")
            with self.subTest(text=text[:12]), self.assertRaises(ValueError) as context:
                self._load()
            self.assertIn(str(context.exception), messages)

    def test_invalid_json_raises_syntax_message(self):
        """With the line of the file, not the one inside the block."""
        for text, line in (('{"a": 1,}', 4), ('{\n  "a": 1\n  "b": 2\n}', 6)):
            write(self.path, f"# Brief\n\n```json\n{text}\n```\n")
            with self.subTest(line=line), self.assertRaises(ValueError) as context:
                self._load()
            self.assertEqual(BRIEF_SYNTAX.replace("{where}", f" near line {line}"), str(context.exception))

    def test_success_returns_the_decoded_value(self):
        write(self.path, '# Brief\n\n```json\n{"a": 1, "b": [1, 2]}\n```\n')
        self.assertEqual({"a": 1, "b": [1, 2]}, self._load())


class ReadRulesBlockTests(unittest.TestCase):
    """`getbrolls.rules.read_rules_block` takes the path directly, with no extra steps."""

    def setUp(self):

        # The lifetime covers the whole test (or class); the cleanup is already done through addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "RULES.md"

    def test_no_block_raises_missing_message(self):
        write(self.path, "# Rules\n\nNo block at all.\n")
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_MISSING, str(context.exception))

    def test_two_blocks_raises_repeated_message(self):
        write(
            self.path,
            '# Rules\n\n```json\n{"a": 1}\n```\n\nAnother one:\n\n```json\n{"b": 2}\n```\n',
        )
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_REPEATED, str(context.exception))

    def test_invalid_json_raises_syntax_message(self):
        write(self.path, '# Rules\n\n```json\n{"a": 1,}\n```\n')
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_SYNTAX.replace("{where}", " near line 4"), str(context.exception))

    def test_init_rules_force_says_the_same(self):
        for text, message in (
            ("# Rules\n", RULES_MISSING),
            ("```json\n{}\n```\n" * 2, RULES_REPEATED),
            ('```json\n{"a": 1,}\n```\n', RULES_SYNTAX.replace("{where}", " near line 2")),
            ("```json\n[]\n```\n", RULES_NOT_OBJECT),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError) as context:
                commands.rules_from_flags(text, "per_item_evidence", None, None)
            self.assertEqual(message, str(context.exception))

    def test_non_object_raises_not_object_message(self):
        write(self.path, "# Rules\n\n```json\n[1, 2, 3]\n```\n")
        with self.assertRaises(ValueError) as context:
            rules_module.read_rules_block(self.path)
        self.assertEqual(RULES_NOT_OBJECT, str(context.exception))

    def test_success_returns_the_decoded_object(self):
        write(self.path, '# Rules\n\n```json\n{"a": 1, "b": [1, 2]}\n```\n')
        self.assertEqual({"a": 1, "b": [1, 2]}, rules_module.read_rules_block(self.path))


if __name__ == "__main__":
    unittest.main()
