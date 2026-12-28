"""`init-rules` fills in the JSON block through the chat, without asking anyone to edit the file by hand."""

import errno
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT
from test_brief import VALID

from getbrolls import cli
from getbrolls.brief import validate_brief
from getbrolls.rules import load_rules
from getbrolls.runtime import OperationError

# The accent proves that the declaration comes back as it was typed.
TEXT = "I am responsible for the material I chose for this São Paulo video."


class VideoFormatFlagTests(unittest.TestCase):
    """The brief×rules conflict told people to run `init-rules --force`, which did not change the format."""

    def test_format_sets_video_format_on_a_new_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = run_cli("init-rules", "--project", tmp, "--format", "reels")
            self.assertEqual("reels", out["video_format"])
            self.assertEqual("reels", load_rules(tmp)["video_format"])

    def test_format_on_an_existing_file_requires_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            refused = run_cli("init-rules", "--project", tmp, "--format", "reels", expect=1)
            self.assertIn("--format", json.dumps(refused, ensure_ascii=False))
            run_cli("init-rules", "--project", tmp, "--format", "reels", "--force")
            self.assertEqual("reels", load_rules(tmp)["video_format"])

    def test_format_changes_only_that_field_and_keeps_the_prose(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli(
                "init-rules",
                "--project",
                tmp,
                "--mode",
                "user_declaration",
                "--responsible",
                "reviewer",
                "--declaration",
                TEXT,
            )
            before = load_rules(tmp)
            prose = Path(tmp, "RULES.md").read_text(encoding="utf-8").split("```json")[0]
            run_cli("init-rules", "--project", tmp, "--format", "horizontal", "--force")
            after = load_rules(tmp)
            self.assertEqual("horizontal", after["video_format"])
            self.assertEqual(before["copyright"], after["copyright"])
            self.assertEqual(prose, Path(tmp, "RULES.md").read_text(encoding="utf-8").split("```json")[0])

    def test_force_on_a_rules_file_not_in_utf8_is_refused_naming_the_file(self):
        """RULES.md saved in cp1252: a refusal in plain words that names the file, without writing it again."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "RULES.md"
            # The accents are what makes the cp1252 bytes invalid UTF-8.
            text = (ROOT / "docs" / "RULES.md").read_text(encoding="utf-8") + "\nObservação.\n"
            path.write_text(text, encoding="cp1252", errors="replace")
            before = path.read_bytes()
            failed = run_cli("init-rules", "--project", tmp, "--force", "--format", "reels", expect=1)
            self.assertEqual("INVALID_DATA", failed["error_code"])
            self.assertIn("RULES.md", failed["error"])
            self.assertIn("UTF-8", failed["error"])
            self.assertNotIn("codec", failed["error"])
            self.assertEqual(before, path.read_bytes())

    def test_force_writes_through_a_rules_link(self):
        """RULES.md can be a link to another note: the new text goes to the real file."""
        with tempfile.TemporaryDirectory() as tmp:
            notes = Path(tmp) / "notes"
            notes.mkdir()
            real = notes / "rules.md"
            shutil.copyfile(ROOT / "docs" / "RULES.md", real)
            link = Path(tmp) / "RULES.md"
            try:
                link.symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("this system does not create symbolic links")
            run_cli("init-rules", "--project", tmp, "--format", "reels", "--force")
            self.assertTrue(link.is_symlink())
            self.assertIn('"video_format": "reels"', real.read_text(encoding="utf-8"))
            self.assertEqual("reels", load_rules(tmp)["video_format"])

    def test_the_brief_conflict_points_at_a_command_that_can_fix_it(self):

        payload = json.loads(json.dumps(VALID))
        payload["video"]["delivery"]["format"] = "reels"
        _, conflicts = validate_brief(payload, {"video_format": "horizontal", "copyright": {}})
        self.assertTrue(conflicts)
        self.assertIn("init-rules --format reels --force --project", conflicts[0])


class InitRulesFlagTests(unittest.TestCase):
    def test_without_flags_it_copies_the_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            rules = load_rules(tmp)
            self.assertEqual("per_item_evidence", rules["copyright"]["mode"])
            self.assertIsNone(rules["copyright"]["responsible_person"])
            again = run_cli("init-rules", "--project", tmp, expect=1)
            self.assertIn("already exists", again["error"])

    def test_flags_fill_the_json_block_and_keep_the_prose(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli(
                "init-rules",
                "--mode",
                "user_declaration",
                "--responsible",
                "reviewer",
                "--declaration",
                TEXT,
                "--project",
                tmp,
            )
            raw = (Path(tmp) / "RULES.md").read_text(encoding="utf-8")
            self.assertIn("# User rules", raw)
            self.assertIn("## What you decide", raw)
            self.assertEqual(1, raw.count("```json"))
            rules = load_rules(tmp)
            self.assertEqual("user_declaration", rules["copyright"]["mode"])
            self.assertEqual("reviewer", rules["copyright"]["responsible_person"])
            self.assertEqual(TEXT, rules["copyright"]["declaration"])

    def test_user_declaration_without_name_and_text_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = run_cli(
                "init-rules",
                "--mode",
                "user_declaration",
                "--project",
                tmp,
                expect=1,
            )
            self.assertIn("--responsible", error["error"])
            self.assertFalse((Path(tmp) / "RULES.md").exists())

    def test_force_without_content_flags_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            path = Path(tmp) / "RULES.md"
            path.write_text(
                path.read_text(encoding="utf-8").replace('"blocked_domains": []', '"blocked_domains": ["example.com"]'),
                encoding="utf-8",
            )
            error = run_cli("init-rules", "--force", "--project", tmp, expect=1)
            self.assertIn("--mode", error["error"])
            self.assertEqual(["example.com"], load_rules(tmp)["blocked_domains"])

    def test_force_keeps_the_choices_the_user_already_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            path = Path(tmp) / "RULES.md"
            path.write_text(
                path.read_text(encoding="utf-8")
                .replace('"blocked_domains": []', '"blocked_domains": ["example.com"]')
                .replace('"editorial_rules": []', '"editorial_rules": ["keep the headline"]'),
                encoding="utf-8",
            )
            run_cli(
                "init-rules",
                "--force",
                "--mode",
                "user_declaration",
                "--responsible",
                "reviewer",
                "--declaration",
                TEXT,
                "--project",
                tmp,
            )
            rules = load_rules(tmp)
            self.assertEqual(["example.com"], rules["blocked_domains"])
            self.assertEqual(["keep the headline"], rules["editorial_rules"])
            self.assertEqual("reviewer", rules["copyright"]["responsible_person"])

    def test_force_rewrites_an_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            run_cli(
                "init-rules",
                "--force",
                "--mode",
                "user_declaration",
                "--responsible",
                "reviewer",
                "--declaration",
                TEXT,
                "--project",
                tmp,
            )
            self.assertEqual("reviewer", load_rules(tmp)["copyright"]["responsible_person"])


class PartialRulesFileTests(unittest.TestCase):
    """RULES.md as a layer (only what the project changes over the global one) with `--force`.

    `copyright` never comes from the global file: a project RULES.md without it does not load.
    """

    PARTIAL = '# Rules\n\n```json\n{"video_format": "native"}\n```\n'

    def setUp(self):
        # The complete global file is what makes the partial layer of the project valid.
        home = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(home.cleanup)
        shutil.copyfile(ROOT / "docs" / "RULES.md", Path(home.name) / "RULES.md")
        self.env = {"GB_HOME": home.name}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def block(self, path):
        return json.loads(path.read_text(encoding="utf-8").split("```json")[1].split("```")[0])

    def test_force_format_on_a_file_without_copyright_is_refused(self):
        """`--format` alone does not invent `copyright`, nor report success and leave a file that does not load."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "RULES.md"
            path.write_text(self.PARTIAL, encoding="utf-8")
            failed = run_cli("init-rules", "--project", tmp, "--force", "--format", "reels", expect=1, env=self.env)
            self.assertEqual("INVALID_DATA", failed["error_code"])
            self.assertIn('"copyright"', failed["error"])
            self.assertIn("init-rules --force --mode per_item_evidence --format reels", failed["error"])
            self.assertEqual(self.PARTIAL, path.read_text(encoding="utf-8"))

    def test_force_on_a_block_that_is_not_an_object_is_refused_and_writes_nothing(self):
        flags = (("--format", "reels"), ("--mode", "per_item_evidence"))
        for block, said in (("[1, 2]", "must be an object in braces"), ('{"a": 1,}', "has a typing mistake")):
            for flag in flags:
                with self.subTest(block=block, flag=flag[0]), tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp, "RULES.md")
                    text = f"# Rules\n\n```json\n{block}\n```\n"
                    path.write_text(text, encoding="utf-8")
                    refused = run_cli("init-rules", "--project", tmp, "--force", *flag, expect=1)
                    self.assertEqual("INVALID_DATA", refused["error_code"])
                    self.assertIn(said, refused["error"])
                    self.assertEqual(text, path.read_text(encoding="utf-8"))

    def test_force_format_with_a_mode_on_a_partial_file_loads(self):
        """The command that the refusal suggests leaves a RULES.md that loads, with the prose preserved."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "RULES.md"
            path.write_text(self.PARTIAL, encoding="utf-8")
            out = run_cli(
                "init-rules",
                "--project",
                tmp,
                "--force",
                "--mode",
                "per_item_evidence",
                "--format",
                "reels",
                env=self.env,
            )
            self.assertEqual("reels", out["video_format"])
            self.assertEqual("per_item_evidence", out["copyright"]["mode"])
            self.assertEqual({"video_format", "copyright"}, set(self.block(path)))
            self.assertTrue(path.read_text(encoding="utf-8").startswith("# Rules\n"))
            rules = load_rules(tmp)
            self.assertEqual("reels", rules["video_format"])
            self.assertEqual("per_item_evidence", rules["copyright"]["mode"])

    def test_copyright_flags_on_a_partial_file_start_from_the_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "RULES.md"
            path.write_text(self.PARTIAL, encoding="utf-8")
            out = run_cli(
                "init-rules",
                "--project",
                tmp,
                "--force",
                "--responsible",
                "reviewer",
                "--declaration",
                TEXT,
                env=self.env,
            )
            self.assertEqual("user_declaration", out["copyright"]["mode"])
            block = self.block(path)
            self.assertEqual("native", block["video_format"])
            self.assertEqual("reviewer", block["copyright"]["responsible_person"])
            self.assertEqual(TEXT, load_rules(tmp)["copyright"]["declaration"])

    def test_failed_write_keeps_the_old_rules_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-rules", "--project", tmp)
            path = Path(tmp) / "RULES.md"
            before = path.read_bytes()
            with (
                mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")),
                self.assertRaises(OperationError),
            ):
                cli.main(["init-rules", "--project", tmp, "--force", "--format", "reels"])
            self.assertEqual(before, path.read_bytes())
            self.assertEqual(["RULES.md"], sorted(p.name for p in Path(tmp).iterdir() if p.name != "brolls"))


if __name__ == "__main__":
    unittest.main()
