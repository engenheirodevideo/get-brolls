"""The file or folder that the person typed in an option comes back in a message as they typed it, never as a hash."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _symlink import needs_symlink
from test_trail_review_cli import exported, project_with, save_review

from getbrolls import diagnostics, labels
from getbrolls.errors import UsageError
from getbrolls.ledger import Ledger
from getbrolls.sdk import scaffold

locked_files = unittest.skipIf(
    os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, "POSIX chmod 000, not as root"
)


class TypedFileCase(unittest.TestCase):
    """The home, the temporary folder and `$GB_HOME` are apart from `self.outside`, which no label names."""

    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="gb-typed-file-")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.person, self.outside, temp = self.tmp / "person", self.tmp / "disk of a client", self.tmp / "temp"
        self.project = self.person / "proj"
        for folder in (self.project, self.outside, temp):
            folder.mkdir(parents=True)
        self.env = {name: str(self.person) for name in ("HOME", "USERPROFILE")}
        self.env.update({name: str(temp) for name in ("TMPDIR", "TEMP", "TMP")}, GB_HOME=str(self.tmp / "gbhome"))
        self.ledger = project_with(str(self.project), "one")

    def refused(self, *argv, expect=1, env=None):
        error = run_cli(*argv, project=str(self.project), expect=expect, env={**self.env, **(env or {})})
        self.assertNotIn("INTERNAL_ERROR", error["error_code"])
        self.assertNotIn("#", error["error"])
        return error["error"]

    def importing(self, file, **options):
        return self.refused("import-review", "--by", "reviewer", "--file", str(file), **options)

    def locked(self, name):
        path = self.outside / name
        path.write_bytes(b"x")
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        return path


class DecisionsFileTests(TypedFileCase):
    def test_a_missing_file_is_named_as_typed(self):
        for typed in (self.outside / "none.json", "none-of-this-name.json", "~/none.json", "~gbnouser_zz/none.json"):
            with self.subTest(typed=str(typed)):
                self.assertTrue(self.importing(typed).startswith(f"Could not access {typed} ("))

    def test_a_folder_is_named_as_typed(self):
        self.assertIn(f"Could not access {self.outside} (not a regular file).", self.importing(self.outside))

    @locked_files
    def test_a_locked_file_is_named_as_typed_and_the_log_does_not_name_it(self):
        path = self.locked("decisions.json")
        self.assertIn(f"Could not access {path} (permission denied).", self.importing(path))
        for log in (self.project / "brolls").glob("*.*l*"):
            if log.name in ("diagnostics.jsonl", "getbrolls.log"):
                with self.subTest(log=log.name):
                    self.assertNotIn(self.outside.name, log.read_text(encoding="utf-8"))

    def test_an_empty_name_is_not_the_current_folder(self):
        for typed in ("", "  "):
            with self.subTest(typed=typed):
                self.assertIn("--file cannot be empty: give the path of the decisions file", self.importing(typed))

    def test_a_file_under_the_home_folder_is_read_with_a_tilde(self):
        saved = save_review(self.ledger, exported(self.ledger))
        shutil.copy(saved, self.person / "saved.json")
        result = run_cli(
            *("import-review", "--by", "reviewer", "--file", "~/saved.json"), project=str(self.project), env=self.env
        )
        self.assertEqual(1, result["imported"])
        self.assertEqual("approved", Ledger(self.project).get("local:one")["approval"]["status"])


class OtherOptionsTests(TypedFileCase):
    @locked_files
    def test_a_locked_file_or_folder_is_named_as_typed(self):
        media = self.person / "still.png"
        media.write_bytes(b"x")
        inside = self.outside / "locked" / "plugins"
        inside.mkdir(parents=True)
        inside.parent.chmod(0)
        self.addCleanup(inside.parent.chmod, 0o700)
        clip = self.locked("clip.mp4")
        for shown, argv in (
            (clip, ("resolve", "--file", str(clip))),
            (inside, ("plugins", "--action", "check", "--path", str(inside))),
            (inside / "sample", ("plugins", "--action", "new", "--id", "sample", "--kind", "route", "--path", inside)),
            (inside, ("plugins", "--action", "install", "--source", str(inside))),
            (inside, ("client", "--action", "add", "--slug", "sample", "--root", str(inside))),
        ):
            with self.subTest(argv=argv[:3]):
                error = run_cli(*map(str, argv), expect=1, env=self.env, **self.project_of(argv[0]))
                self.assertEqual(
                    f"Could not access {shown} (permission denied). Check the permissions and try again.",
                    error["error"],
                )

    def project_of(self, command):
        return {"project": str(self.project)} if command == "resolve" else {}

    @locked_files
    def test_the_files_of_the_variables_are_named_as_typed(self):
        path = self.locked("rules.md")
        for name, command in (("GB_RULES_FILE", "rules"), ("GB_BRIEF_FILE", "brief")):
            with self.subTest(name=name):
                self.assertIn(f"Could not access {path} (", self.refused(command, env={name: str(path)}))

    def test_a_rules_file_with_another_encoding_is_named_as_typed(self):
        path = self.outside / "rules.md"
        path.write_bytes("café".encode("utf-16"))
        self.assertEqual(
            f"{path} is not in UTF-8. Save the file as UTF-8 and try again.",
            self.refused("rules", env={"GB_RULES_FILE": str(path)}),
        )

    def test_a_user_that_does_not_exist_is_a_file_that_is_not_there(self):
        for argv, message in (
            (("resolve", "--file", "~gbnouser_zz/a.mp4"), "The local file does not exist."),
            (("rules",), "GB_RULES_FILE points to a file that does not exist."),
            (("brief",), "GB_BRIEF_FILE points to a file that does not exist."),
        ):
            with self.subTest(argv=argv):
                env = {name: "~gbnouser_zz/a.md" for name in ("GB_RULES_FILE", "GB_BRIEF_FILE") if name in message}
                self.assertIn(message, self.refused(*argv, env=env))

    def test_a_plugin_is_never_created_in_a_folder_called_after_an_unknown_user(self):
        argv = ("plugins", "--action", "new", "--id", "sample", "--kind", "route", "--path", "~gbnouser_zz/x")
        if os.name == "nt":
            self.skipTest("Windows does not say that the user does not exist")
        message = "--path ~gbnouser_zz/x: could not expand the `~`"
        self.assertIn(message, run_cli(*argv, expect=2, env=self.env)["error"])
        with self.assertRaisesRegex(UsageError, message):
            scaffold.new("sample", "route", "~gbnouser_zz/x")
        self.assertFalse(Path("~gbnouser_zz").exists())

    @needs_symlink
    def test_a_loop_of_links_is_a_file_that_is_not_there(self):
        loop = self.outside / "loop.png"
        loop.symlink_to(loop)
        self.assertEqual("The local file does not exist.", self.refused("resolve", "--file", str(loop)))
        self.assertEqual(loop, labels.real_path(loop))
        error = run_cli("plugins", "--action", "check", "--path", str(loop), expect=2, env=self.env)
        self.assertEqual("--path must be the plugin folder.", error["error"])

    def test_a_folder_in_the_place_of_the_profile(self):
        error = run_cli("profile", "--action", "trust", "--path", str(self.outside), expect=2, env=self.env)
        self.assertEqual("getbrolls.toml is not a regular file.", error["error"])


class TypedTextTests(TypedFileCase):
    def setUp(self):
        super().setUp()
        labels.forget_typed_project()
        self.addCleanup(labels.forget_typed_project)

    def test_the_text_of_a_tool_names_the_file_as_typed(self):
        path = self.outside / "clip.mp4"
        labels.note_typed_file(str(path))
        tail = diagnostics.stderr_tail(f"moov atom not found\n{path}: Invalid data found")
        self.assertEqual(f"moov atom not found | {path}: Invalid data found", tail)
        self.assertEqual(f"ffprobe failed: {tail}", labels.message_of(ValueError(f"ffprobe failed: {tail}")))
        # Only the whole path: a file next to it stays without a name.
        self.assertNotIn(str(self.tmp), diagnostics.stderr_tail(f"{path}2: Invalid data found"))
        # The log and the diagnostics never have it.
        self.assertNotIn(str(self.tmp), labels.for_log(tail))
        self.assertNotIn(str(self.tmp), json.loads(diagnostics.diagnostic_line({"message": tail}))["message"])

    def test_a_typed_name_and_the_place_where_it_is(self):
        labels.note_typed_file("clip.mp4")
        tail = diagnostics.stderr_tail(f"{labels.real_path('clip.mp4')}: Invalid data found")
        self.assertEqual("clip.mp4: Invalid data found", tail)
        self.assertEqual("clip.mp4", labels.as_typed(Path("clip.mp4").absolute()))
        self.assertIsNone(labels.as_typed(Path("clip.mp42").absolute()))
        labels.note_typed_file("~gbnouser_zz/clip.mp4")
        self.assertEqual("~gbnouser_zz/clip.mp4", labels.as_typed(labels.expanded("~gbnouser_zz/clip.mp4")))
        labels.forget_typed_project()
        self.assertIsNone(labels.as_typed(Path("clip.mp4").absolute()))

    def test_a_folder_that_holds_the_whole_disk_does_not_name_the_known_ones(self):
        root = Path(self.tmp.anchor)
        labels.note_typed_file(str(root))
        self.assertEqual(str(root), labels.as_typed(root))
        self.assertIsNone(labels.as_typed(Path(os.environ["GB_HOME"]) / "plugins.json"))
        self.assertIsNone(labels.as_typed(self.outside / "a.mp4"))  # in the temporary folder: `$TMPDIR/…`

    def test_a_secret_in_a_typed_name_stays_hidden(self):
        name = "token=" + "a1b2c3d4" * 5 + ".mp4"
        labels.note_typed_file(str(self.outside / name))
        self.assertNotIn("a1b2c3d4", labels.message_of(ValueError(f"cannot read {self.outside / name}")))

    def test_what_is_not_a_path_is_not_noted(self):
        for value in ("bad\0name", "\0"):
            with self.subTest(value=ascii(value)):
                labels.note_typed_file(value)
                self.assertIsNone(labels.as_typed(value))
                # Windows follows the links of such a name without an error.
                with mock.patch.object(labels, "real_path", side_effect=labels.expanded):
                    labels.note_typed_file(value)
                self.assertIsNone(labels.as_typed(value))
        self.assertIsNone(labels.as_typed(None))
        self.assertIsNone(labels.typed_file(""))


if __name__ == "__main__":
    unittest.main()
